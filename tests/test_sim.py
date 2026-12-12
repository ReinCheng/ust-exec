"""Hand-built books with known answers for the FIFO replay."""

from __future__ import annotations

import numpy as np

from ustexec.book import F_LAST
from ustexec.sim import Policy, run

T = 100  # tick in price units
DT = np.dtype(
    [
        ("action", "S1"),
        ("side", "S1"),
        ("order_id", "u8"),
        ("price", "i8"),
        ("size", "u4"),
        ("flags", "u1"),
        ("ts_recv", "u8"),
    ]
)


def recs(rows: list[tuple[str, str, int, int, int]]) -> np.ndarray:
    """Rows (action, side, order_id, price, size); one exchange event per row, 1 ms apart."""
    out = np.zeros(len(rows), dtype=DT)
    for i, (a, s, o, p, q) in enumerate(rows):
        out[i] = (a.encode(), s.encode(), o, p, q, F_LAST, 1_000_000 * (i + 1))
    return out


BASE = [("A", "B", 1, 1000, 10), ("A", "B", 2, 1000, 5), ("A", "A", 3, 1100, 50)]
NEVER = Policy("never-cross", theta=1.01, stop_ticks=1e9)


def test_passive_fill_waits_for_queue_ahead() -> None:
    # Buy 4 joins behind 15 lots. A seller fills 10 then 5 (ahead), then 6 more on a later order -> we fill 4.
    rows = [
        *BASE,
        ("A", "B", 4, 1000, 20),  # joins after us (arrival at 3 ms, join at 4 ms with 1 ms latency)
        ("F", "B", 1, 1000, 10),
        ("C", "B", 1, 1000, 10),
        ("F", "B", 2, 1000, 5),
        ("C", "B", 2, 1000, 5),
        ("F", "B", 4, 1000, 6),
        ("M", "B", 4, 1000, 14),
    ]
    orders = run(recs(rows), T, [(3_000_000, True, 4)], [NEVER], latency_ns=500_000)
    o = orders[0]
    assert o.rem == 0 and o.passive_qty == 4
    assert o.cash / 4 == 10.0  # filled at the bid (1000 / 100)


def test_no_fill_while_orders_ahead_remain() -> None:
    rows = [*BASE, ("F", "B", 1, 1000, 4), ("M", "B", 1, 1000, 6), ("A", "B", 9, 1000, 1)]
    orders = run(
        recs(rows),
        T,
        [(3_000_000, True, 4)],
        [Policy("p", theta=1.01, stop_ticks=1e9, horizon_s=1e9)],
        500_000,
    )
    assert orders[0].rem == 4


def test_size_increase_ahead_loses_priority() -> None:
    # Order 1 (10 lots ahead) grows to 12: it goes behind us, so 5 lots of order 2 then fills to us.
    rows = [
        *BASE,
        ("M", "B", 1, 1000, 12),
        ("F", "B", 2, 1000, 5),
        ("C", "B", 2, 1000, 5),
        ("F", "B", 1, 1000, 3),
        ("M", "B", 1, 1000, 9),
    ]
    orders = run(recs(rows), T, [(3_000_000, True, 3)], [NEVER], 500_000)
    assert orders[0].rem == 0


def test_imbalance_trigger_lifts_ask() -> None:
    # Bid 90 vs ask 5 -> imbalance 0.947 >= 0.8: cross at the ask (1100) for 3 lots.
    rows = [
        ("A", "B", 1, 1000, 90),
        ("A", "A", 3, 1100, 5),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    orders = run(
        recs(rows), T, [(1_000_000, True, 3)], [Policy("imb", theta=0.8, stop_ticks=1e9)], 500_000
    )
    o = orders[0]
    assert o.rem == 0 and o.passive_qty == 0 and o.cash / 3 == 11.0
    assert o.mid0 == 10.5


def test_taken_liquidity_not_reused_by_same_order() -> None:
    # A buy of 8 sweeps the 5-lot ask at 1100 and 3 at 1200; virtual orders do not share the ledger.
    rows = [
        ("A", "B", 1, 1000, 90),
        ("A", "A", 3, 1100, 5),
        ("A", "A", 4, 1200, 50),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    stop_now = Policy("sweep", theta=1.01, stop_ticks=-1.0)
    orders = run(recs(rows), T, [(3_000_000, True, 8), (3_000_000, True, 4)], [stop_now], 500_000)
    assert sorted(o.cash for o in orders) == [44.0, 5 * 11.0 + 3 * 12.0]
