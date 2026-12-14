"""Hand-built books with known answers for the FIFO replay."""

from __future__ import annotations

import numpy as np

from ustexec.book import F_LAST
from ustexec.sim import Policy, k_alloc, next_mid_dir, run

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


def test_last_lots_rule_crosses_on_absolute_size() -> None:
    # Imbalance 100/(100+20) = 0.83 < 0.85, but the ask has only 20 lots <= last_lots 25: cross.
    rows = [
        ("A", "B", 1, 1000, 100),
        ("A", "A", 3, 1100, 20),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    pol = Policy("last", theta=0.85, stop_ticks=1e9, include_own=False, last_lots=25)
    o = run(recs(rows), T, [(2_000_000, True, 5)], [pol], 500_000)[0]
    assert o.rem == 0 and o.passive_qty == 0 and o.cash == 5 * 11.0


def test_limit_far_residual_rests_at_far_price_first_in_line() -> None:
    # Buy 8 against a 5-lot ask: 5 fill at 1100, 3 rest at 1100. A later seller fills them there.
    rows = [
        ("A", "B", 1, 1000, 100),
        ("A", "A", 3, 1100, 5),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("C", "A", 3, 1100, 5),  # the ask level is gone (taken)
        ("A", "B", 7, 1100, 50),  # a later bidder joins behind us at 1100
        ("F", "B", 7, 1100, 3),  # a seller hits 1100: we were first, so we fill 3
    ]
    pol = Policy("lf", theta=0.8, stop_ticks=1e9, limit_far=True)
    o = run(recs(rows), T, [(2_000_000, True, 8)], [pol], 500_000)[0]
    assert o.rem == 0 and o.passive_qty == 3 and o.cash == 8 * 11.0


def test_slicing_shows_only_part_of_the_order() -> None:
    # Slice 10% of a 100-lot queue = 10 lots shown; a 30-lot fill behind us fills only 10.
    rows = [
        *BASE[:0],
        ("A", "B", 1, 1000, 100),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 100),
        ("A", "B", 4, 1000, 40),
        ("F", "B", 4, 1000, 30),
    ]
    pol = Policy("slice", theta=1.01, stop_ticks=1e9, slice_frac=0.1, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 50)], [pol], 500_000)[0]
    assert o.total - o.rem == 10


def test_rest_one_tick_behind_when_own_side_is_thin() -> None:
    # Bid 5 vs ask 95: our share 0.05 <= 0.2, so a buy rests at 900. The bid clears, sellers hit 900:
    # we were first at 900 and fill there (better than the arrival bid).
    rows = [
        ("A", "B", 1, 1000, 5),
        ("A", "A", 3, 1100, 95),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("F", "B", 1, 1000, 5),
        ("C", "B", 1, 1000, 5),
        ("A", "B", 8, 900, 40),
        ("F", "B", 8, 900, 4),
    ]
    pol = Policy("behind", theta=1.01, stop_ticks=1e9, behind_imb=0.2, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 4)], [pol], 500_000)[0]
    assert o.rem == 0 and o.cash == 4 * 9.0


def test_slice_does_not_fill_after_it_is_done() -> None:
    # 10-lot slice; a 30-lot print fills 10. A second print in the same event must not fill more.
    rows = [
        ("A", "B", 1, 1000, 100),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 100),
    ]
    out = np.zeros(len(rows) + 2, dtype=DT)
    out[: len(rows)] = recs(rows)
    out[len(rows)] = (b"F", b"B", 9, 900, 30, 0, 9_000_000)  # trade-through, same event...
    out[len(rows) + 1] = (b"F", b"B", 9, 900, 30, F_LAST, 9_000_000)  # ...second print
    pol = Policy("slice", theta=1.01, stop_ticks=1e9, slice_frac=0.1, horizon_s=1e9)
    o = run(out, T, [(2_000_000, True, 50)], [pol], 500_000)[0]
    assert o.total - o.rem == 10


def test_confirm_delays_the_cross_until_the_trigger_holds() -> None:
    # Imbalance is 0.95 from the start; with confirm 5 ms the cross waits until 5 ms have passed.
    rows = [("A", "B", 1, 1000, 95), ("A", "A", 3, 1100, 5)] + [("N", "N", 0, 0, 0)] * 8
    pol = Policy("c", theta=0.85, stop_ticks=1e9, confirm_ms=5.0)
    o = run(recs(rows), T, [(2_000_000, True, 2)], [pol], 500_000)[0]
    assert o.rem == 0 and o.t_done >= 2_000_000 + 5_000_000


def test_fill_haircut_halves_passive_credit() -> None:
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),
        ("A", "B", 4, 1000, 40),
        ("F", "B", 4, 1000, 8),
    ]
    pol = Policy("h", theta=1.01, stop_ticks=1e9, fill_haircut=0.5, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 10)], [pol], 500_000)[0]
    assert o.total - o.rem == 4


def test_cancels_ahead_do_not_advance_under_stress() -> None:
    # 10 lots ahead are cancelled. Normally a later 4-lot print behind us fills us; under the stress
    # the phantom 10 must be traded through first.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),
        ("A", "B", 4, 1000, 40),
        ("F", "B", 4, 1000, 4),
    ]
    base = Policy("b", theta=1.01, stop_ticks=1e9, horizon_s=1e9)
    stress = Policy("s", theta=1.01, stop_ticks=1e9, horizon_s=1e9, cancel_advances=False)
    o1, o2 = run(recs(rows), T, [(2_000_000, True, 4)], [base, stress], 500_000)
    assert o1.rem == 0 and o2.rem == 4


def test_slice_lots_shows_fixed_size() -> None:
    rows = [
        ("A", "B", 1, 1000, 100),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 100),
        ("A", "B", 4, 1000, 40),
        ("F", "B", 4, 1000, 30),
    ]
    pol = Policy("sl", theta=1.01, stop_ticks=1e9, slice_lots=2, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 50)], [pol], 500_000)[0]
    assert o.total - o.rem == 2


def test_absorb_reprices_hidden_size_to_first_slice_price() -> None:
    # Slice of 2 fills at 1000; the next slice fills at 900, but under absorb the hidden 2 lots are
    # charged at 1000 (they would have filled our whole order there).
    rows = [
        ("A", "B", 1, 1000, 20),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 20),
        ("A", "B", 4, 1000, 40),
        ("F", "B", 4, 1000, 2),
        ("A", "B", 5, 900, 10),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("F", "B", 9, 800, 5),
    ]
    kw = {"theta": 1.01, "stop_ticks": 1e9, "slice_lots": 2, "horizon_s": 1e9}
    o1, o2 = run(
        recs(rows),
        T,
        [(2_000_000, True, 4)],
        [Policy("a", **kw), Policy("b", **kw, absorb=True)],
        500_000,
    )
    assert o1.rem == 0 and o2.rem == 0
    assert o2.cash >= o1.cash  # absorb is never cheaper


def test_book_out_penalty_is_not_a_free_fill() -> None:
    # A market sweep for 10 lots against 3 displayed: 7 lots pay 4 ticks beyond the last level.
    rows = [
        ("A", "B", 1, 1000, 90),
        ("A", "A", 3, 1100, 3),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    pol = Policy("sweep", theta=1.01, stop_ticks=-1.0)
    o = run(recs(rows), T, [(2_000_000, True, 10)], [pol], 500_000)[0]
    assert o.cash == 3 * 11.0 + 7 * 15.0


def test_crossing_add_fills_a_lone_resting_order() -> None:
    # We rest at 1000 after the real bid there is cancelled; a seller then posts an ask at 1000.
    # The real book had no bid there, so in reality that ask trades with our order.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),
        ("A", "A", 7, 1000, 6),
    ]
    pol = Policy("lone", theta=1.01, stop_ticks=1e9, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 4)], [pol], 500_000)[0]
    assert o.rem == 0 and o.passive_qty == 4 and o.cash == 4 * 10.0


def test_pull_takes_effect_after_latency() -> None:
    # A heavy sell burst against our side triggers a pull; a fill inside the latency still counts.
    rows = [
        ("A", "B", 1, 1000, 2),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("F", "B", 1, 1000, 2),
        ("C", "B", 1, 1000, 2),
        ("A", "B", 4, 1000, 50),
    ]
    out = np.zeros(len(rows) + 1, dtype=DT)
    out[: len(rows)] = recs(rows)
    out[len(rows)] = (b"F", b"B", 4, 1000, 3, F_LAST, 6_200_000)  # 0.2 ms after the pull decision
    pol = Policy("pull", theta=1.01, stop_ticks=1e9, pull_k=0.1, horizon_s=1e9)
    o = run(out, T, [(2_000_000, True, 3)], [pol], 500_000)[0]
    assert o.passive_qty == 3


def test_improve_wide_rests_inside_an_open_spread() -> None:
    # Spread 1000/1200 (2 ticks): a buy rests at 1100; a seller then posts at 1100 and trades with us.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1200, 50),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("A", "A", 7, 1100, 5),
    ]
    pol = Policy("w", theta=1.01, stop_ticks=1e9, improve_wide=True, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 2)], [pol], 500_000)[0]
    assert o.rem == 0 and o.cash == 2 * 11.0 and o.src.get("crossadd") == 2


def test_hold_keeps_priority_through_a_brief_move() -> None:
    # Resting at 1000 behind 0; a bid at 1100 appears and vanishes within the hold; a seller hits 1000.
    rows = [
        ("A", "B", 1, 1000, 5),
        ("A", "A", 3, 1200, 50),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 5),
        ("A", "B", 8, 1100, 3),
        ("C", "B", 8, 1100, 3),
        ("A", "B", 9, 1000, 20),
        ("F", "B", 9, 1000, 4),
    ]
    hold = Policy("h", theta=1.01, stop_ticks=1e9, away_hold_ms=20.0, horizon_s=1e9)
    o = run(recs(rows), T, [(2_000_000, True, 4)], [hold], 500_000)[0]
    assert o.rem == 0 and o.cash == 4 * 10.0


BK = {"theta": 1.01, "stop_ticks": 1e9, "horizon_s": 1e9, "backoff_imb": 0.2, "backoff_up": 0.4}


def test_backoff_steps_behind_when_own_side_thins_and_buys_lower() -> None:
    # Bid 1000 shrinks from 50 to 5 against an ask of 50: our share falls to 0.15, so we step back to
    # 900. The 1000 level then clears and sellers reach 900, where we fill one tick cheaper.
    rows = [
        ("A", "B", 1, 1000, 50),
        ("A", "A", 3, 1100, 50),
        ("A", "B", 2, 900, 20),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 45),
        ("N", "N", 0, 0, 0),
        ("F", "B", 1, 1000, 5),
        ("C", "B", 1, 1000, 5),
        ("F", "B", 2, 900, 20),
        ("C", "B", 2, 900, 20),
        ("A", "B", 9, 900, 30),
        ("F", "B", 9, 900, 4),
    ]
    stay = Policy("bk", **BK, backoff_stay=True)
    plain = Policy("never", theta=1.01, stop_ticks=1e9, horizon_s=1e9)
    o_bk, o_plain = run(recs(rows), T, [(3_000_000, True, 4)], [stay, plain], 500_000)
    assert o_bk.rem == 0 and o_bk.n_back == 1 and o_bk.cash == 4 * 9.0
    assert o_plain.rem == 0 and o_plain.cash == 4 * 10.0


def test_backoff_returns_to_the_touch_when_the_queue_recovers() -> None:
    rows = [
        ("A", "B", 1, 1000, 50),
        ("A", "A", 3, 1100, 50),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 45),
        ("N", "N", 0, 0, 0),
        ("A", "B", 5, 1000, 200),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    o = run(recs(rows), T, [(3_000_000, True, 4)], [Policy("bk", **BK)], 500_000)[0]
    assert o.n_back == 1 and o.rest_px == 1000 and o.ahead_qty == 205 and o.rem == 4


def test_taken_debit_is_released_when_the_consumed_orders_leave() -> None:
    # A buy of 30 crosses a 10-lot ask and takes it. Another seller then adds 10 at the same price
    # and the original seller cancels. The 10 new lots are fresh liquidity: a second cross takes them.
    cross = Policy("x", theta=0.5, stop_ticks=1e9, horizon_s=1e9)
    rows = [
        ("A", "B", 1, 1000, 90),
        ("A", "A", 3, 1100, 10),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("A", "A", 4, 1100, 10),
        ("C", "A", 3, 1100, 10),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    o = run(recs(rows), T, [(2_000_000, True, 30)], [cross], 500_000)[0]
    assert o.total - o.rem == 20 and o.cash == 20 * 11.0


def test_rejoin_after_a_cross_is_timed_from_the_cross_not_the_next_event() -> None:
    # The cross is due at 2.5 ms and the re-join 0.5 ms later, at 3.0 ms. The next market event is
    # at 6 ms: the re-joined order must already be in the queue then, ahead of the order added at 6 ms.
    cross = Policy("x", theta=0.5, stop_ticks=1e9, horizon_s=1e9)
    out = np.zeros(5, dtype=DT)
    out[0] = (b"A", b"B", 1, 1000, 90, F_LAST, 1_000_000)
    out[1] = (b"A", b"A", 3, 1100, 10, F_LAST, 2_000_000)
    out[2] = (b"A", b"B", 5, 1000, 40, F_LAST, 6_000_000)  # joins behind us
    out[3] = (b"N", b"N", 0, 0, 0, F_LAST, 7_000_000)
    out[4] = (b"N", b"N", 0, 0, 0, F_LAST, 8_000_000)
    o = run(out, T, [(2_000_000, True, 30)], [cross], 500_000)[0]
    assert o.rest_px == 1000 and o.ahead_qty == 90  # order 5 (40 lots) is behind us, not ahead


def test_lone_quote_fill_follows_the_calibrated_probability() -> None:
    # Same case as the lone-quote test: with kappa = 0 the level "holds" and nothing fills;
    # with kappa = 1 the fill is credited as before.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),
        ("A", "A", 7, 1000, 6),
    ]
    base = {"theta": 1.01, "stop_ticks": 1e9, "horizon_s": 1e9}
    never = Policy("k0", **base, lone_kappa=(0.0,) * 20)
    always = Policy("k1", **base, lone_kappa=(1.0,) * 20)
    o0, o1 = run(recs(rows), T, [(2_000_000, True, 4)], [never, always], 500_000)
    assert o0.rem == 4 and o1.rem == 0


def _event(rows: list[tuple[str, str, int, int, int]], t0: int) -> np.ndarray:
    """Rows of ONE exchange event (only the last record carries F_LAST), all at time t0."""
    out = np.zeros(len(rows), dtype=DT)
    for i, (a, s, o, p, q) in enumerate(rows):
        out[i] = (a.encode(), s.encode(), o, p, q, F_LAST if i == len(rows) - 1 else 0, t0)
    return out


def test_aggressor_residual_is_certain_and_a_passive_add_is_not() -> None:
    # Our buy 4 joins behind 10 lots at 1000. One event: seller 7 (aggressor) trades the 10 real
    # lots and posts its remaining 6 at 1000 -> those 6 were sent as marketable: they fill us even
    # with no credit for passive adds. A later, unrelated offer at 1000 does not.
    head = recs([("A", "B", 1, 1000, 10), ("A", "A", 3, 1100, 500), ("N", "N", 0, 0, 0)])
    sweep = _event(
        [
            ("T", "A", 7, 1000, 10),
            ("F", "B", 1, 1000, 10),
            ("C", "B", 1, 1000, 10),
            ("A", "A", 7, 1000, 6),
        ],
        5_000_000,
    )
    later = recs([("A", "A", 8, 1000, 9)])
    later["ts_recv"] = 6_000_000
    r = np.concatenate([head, sweep, later])
    base = {"theta": 1.01, "stop_ticks": 1e9, "horizon_s": 1e9}
    lower = Policy("r0", **base, resid_sure=True, crossadd_credit=0.0)
    none = Policy("none", **base, crossadd_credit=0.0)
    o_r0, o_none = run(r, T, [(2_000_000, True, 20)], [lower, none], 500_000)
    assert o_r0.total - o_r0.rem == 6 and o_r0.src == {"resid": 6}
    assert o_none.rem == 20


def test_a_credited_crossing_order_cannot_be_taken_again() -> None:
    # The offer that filled our resting buy stays in history's book; a later market completion by the
    # same parent must not buy those lots a second time.
    head = recs([("A", "B", 1, 1000, 10), ("A", "A", 3, 1100, 500), ("N", "N", 0, 0, 0)])
    sweep = _event(
        [
            ("T", "A", 7, 1000, 10),
            ("F", "B", 1, 1000, 10),
            ("C", "B", 1, 1000, 10),
            ("A", "A", 7, 1000, 6),
        ],
        5_000_000,
    )
    r = np.concatenate([head, sweep])
    pol = Policy(
        "r0", theta=1.01, stop_ticks=1e9, horizon_s=1e9, resid_sure=True, crossadd_credit=0.0
    )
    (o,) = run(r, T, [(2_000_000, True, 20)], [pol], 500_000)
    assert o.rem == 14 and o.took.get(7, (0,))[0] == 6


def test_prorata_small_prints_never_credit_more_than_printed() -> None:
    # 60% pro rata: our 50 lots are alone in front (the real order joined after us). Ten one-lot
    # prints on the order behind us can never give us more than ten lots.
    rows = [
        ("A", "B", 1, 1000, 1),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 1),
        ("A", "B", 2, 1000, 500),
    ]
    rows += [("F", "B", 2, 1000, 1)] * 10
    pol = Policy("pr", theta=1.01, stop_ticks=1e9, horizon_s=1e9)
    (o,) = run(recs(rows), T, [(2_000_000, True, 50)], [pol], 500_000, prorata=0.6)
    assert 0 < o.total - o.rem <= 10


def test_k_alloc_split_prorata_leveling_and_residual() -> None:
    # 40% FIFO (rounded up) = 4 to the first order; pro rata 6 lots on the remaining 6/10/30 -> only
    # the 30 reaches the 2-lot minimum (3); leveling gives one lot each to the 10 and then the 6;
    # the last lot goes FIFO.
    assert k_alloc([(1, 10), (2, 10), (3, 30)], 10) == {1: 6, 2: 1, 3: 3}
    assert k_alloc([(1, 10), (2, 10), (3, 30)], 10, top=3) == {3: 10}  # TOP takes all first
    assert k_alloc([(1, 10), (2, 10)], 5, fifo_pct=1.0) == {1: 5}  # pure FIFO


ZT_K = Policy("k", theta=1.01, stop_ticks=1e9, improve_wide=True, horizon_s=1e9)


def test_k_matching_gives_top_status_to_an_order_that_betters_the_market() -> None:
    # Spread 1000/1200: we rest 5 lots at 1100 first; a real 10-lot bid joins behind us; a seller
    # then trades 4 lots at 1100 against it. Under K we hold TOP and get all 4; the split model
    # gives us only the 40% FIFO part.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1200, 50),
        ("N", "N", 0, 0, 0),
        ("A", "B", 5, 1100, 10),
        ("F", "B", 5, 1100, 4),
        ("M", "B", 5, 1100, 6),
    ]
    k = run(recs(rows), T, [(2_000_000, True, 5)], [ZT_K], 500_000, kalgo=True)[0]
    s = run(recs(rows), T, [(2_000_000, True, 5)], [ZT_K], 500_000, prorata=0.6)[0]
    assert k.rem == 1 and k.src.get("prorata") == 4
    assert s.rem == 4  # 40% of 4 lots = 1.6 -> one whole lot; the pro-rata share is under a lot


def test_k_matching_levels_a_lot_to_a_large_order_behind() -> None:
    # Queue 1, 1, 20 lots, then our 10. A 5-lot sell: FIFO 2 to the first two orders, pro rata 3
    # gives the 20-lot order 2 and us 1 (< 2-lot minimum -> 0), leveling gives us the last lot.
    rows = [
        ("A", "B", 1, 1000, 1),
        ("A", "B", 2, 1000, 1),
        ("A", "B", 4, 1000, 20),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("F", "B", 1, 1000, 1),
        ("F", "B", 2, 1000, 1),
        ("F", "B", 4, 1000, 3),
        ("C", "B", 1, 1000, 1),
    ]
    out = recs(rows)
    out["flags"][6:8] = 0  # the three fills are one match (one exchange event)
    out["ts_recv"][6:9] = out["ts_recv"][8]
    pol = Policy("k", theta=1.01, stop_ticks=1e9, horizon_s=1e9)
    k = run(out, T, [(4_000_000, True, 10)], [pol], 500_000, kalgo=True)[0]
    s = run(out, T, [(4_000_000, True, 10)], [pol], 500_000, prorata=0.6)[0]
    assert k.passive_qty == 1 and k.src.get("prorata") == 1
    assert s.passive_qty == 0  # the split model's fractional credit (0.94 lot) is carried, not paid


def test_behind_after_a_recent_move_rests_one_tick_behind_at_arrival_only() -> None:
    # The mid last moved at 3 ms (the ask appeared); a buy arriving then rests at 900, not 1000.
    rows = [*BASE, ("N", "N", 0, 0, 0)]
    pol = Policy("rb", theta=1.01, stop_ticks=1e9, horizon_s=1e9, behind_move_ms=1000.0)
    o = run(recs(rows), T, [(3_000_000, True, 4)], [pol], 500_000)[0]
    assert o.rest_px == 900 and o.n_join == 1
    late = Policy("rb2", theta=1.01, stop_ticks=1e9, horizon_s=1e9, behind_move_ms=0.5)
    o2 = run(recs([*rows, ("N", "N", 0, 0, 0)]), T, [(4_000_000, True, 4)], [late], 500_000)[0]
    assert o2.rest_px == 1000  # the move was 1 ms before arrival: join the touch


def test_k_conserve_keeps_lots_ahead_that_we_took_from_them() -> None:
    # Queue: 10 lots ahead of our 10, 50 behind. A 10-lot match that really all went to the order
    # ahead would, with us in the queue, give it 5, us 1 and the 50-lot order 4: under conservation
    # the order ahead keeps 5 lots in front of us after its fill is cancelled.
    rows = [
        ("A", "B", 9, 1000, 1),  # bettered the market (TOP); cancelled, so no TOP order remains
        ("A", "B", 1, 1000, 10),
        ("C", "B", 9, 1000, 1),
        ("A", "A", 3, 1100, 500),
        ("N", "N", 0, 0, 0),
        ("A", "B", 4, 1000, 50),
        ("F", "B", 1, 1000, 10),
        ("C", "B", 1, 1000, 10),
    ]
    pol = Policy("k", theta=1.01, stop_ticks=1e9, horizon_s=1e9)
    arr = [(4_000_000, True, 10)]
    a = run(recs(rows), T, arr, [pol], 500_000, kalgo=True)[0]
    b = run(recs(rows), T, arr, [pol], 500_000, kalgo=True, k_conserve=True)[0]
    assert a.passive_qty == 1 and b.passive_qty == 1
    assert a.ahead_qty == 0 and b.ahead_qty == 5


def test_split_fix_does_not_pay_a_whole_lot_for_a_one_lot_print() -> None:
    # We are first at 1100 (inside a wide spread); a 10-lot bid joins behind; a 1-lot print on it.
    # The split model once paid us the whole lot as FIFO plus a pro-rata share. Since the
    # conservation fix on main (2026-12-13) the default pays 0.4 + share, as the pr_fix option does.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1200, 50),
        ("N", "N", 0, 0, 0),
        ("A", "B", 5, 1100, 10),
        ("F", "B", 5, 1100, 1),
        ("M", "B", 5, 1100, 9),
    ]
    s = run(recs(rows), T, [(2_000_000, True, 5)], [ZT_K], 500_000, prorata=0.6)[0]
    f = run(recs(rows), T, [(2_000_000, True, 5)], [ZT_K], 500_000, prorata=0.6, pr_fix=True)[0]
    assert s.passive_qty == 0 and f.passive_qty == 0


def test_behind_after_an_adverse_move_only() -> None:
    # Mid rises at 4 ms (the bid steps up to 1050 with the ask at 1100): adverse for a buy, good
    # for a sell. With the adverse filter the buy rests one tick behind, the sell joins the touch.
    rows = [*BASE, ("A", "B", 6, 1050, 5), ("N", "N", 0, 0, 0)]
    pol = Policy(
        "rba",
        theta=1.01,
        stop_ticks=1e9,
        horizon_s=1e9,
        behind_move_ms=1000.0,
        behind_move_adverse=True,
    )
    sell, buy = run(recs(rows), T, [(4_000_000, True, 4), (4_000_000, False, 4)], [pol], 500_000)
    assert buy.rest_px == 950 and sell.rest_px == 1100


def test_follow_steps_down_after_the_market_reforms_below_a_stranded_order() -> None:
    # Buy 20 joins behind 10 lots at 1000. Those cancel and an ask is posted at 1000: the market is
    # now 900 / 1000 and we are alone at 1000 (no lone-quote credit here). A seller then hits 900.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "B", 5, 900, 30),
        ("A", "A", 3, 1100, 50),  # 3 ms: arrival; the join reaches the book 0.5 ms later
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),  # 5 ms: the level clears around us
        ("A", "A", 4, 1000, 40),  # 6 ms: the far side re-forms at our price -> stranded
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),  # 8 ms: follow_ms = 2 has passed -> re-join 900 (in book at 8.5 ms)
        ("A", "B", 6, 900, 10),  # joins 900 behind us
        ("F", "B", 5, 900, 30),
        ("C", "B", 5, 900, 30),
        ("F", "B", 6, 900, 10),
        ("C", "B", 6, 900, 10),
    ]
    kw = {"theta": 1.01, "stop_ticks": 1e9, "crossadd_credit": 0.0}
    stay, follow = run(
        recs(rows),
        T,
        [(3_000_000, True, 20)],
        [Policy("stay", **kw), Policy("follow", **kw, follow_ms=2.0)],
        latency_ns=500_000,
    )
    # B1 stays at 1000 and is hit there by everything that trades at 900 (trade-through credit).
    assert stay.rem == 0 and stay.cash == 20 * 10.0 and stay.n_follow == 0
    # The follower is behind the 30 lots at 900: it buys only the 10 that trade after them, at 900.
    assert follow.n_follow == 1 and follow.rem == 10 and follow.cash == 10 * 9.0


def test_follow_does_nothing_while_lone_quote_fills_arrive_in_time() -> None:
    # Same book with full lone-quote credit: the ask posted at 1000 fills us before the wait ends.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "B", 5, 900, 30),
        ("A", "A", 3, 1100, 50),
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),
        ("A", "A", 4, 1000, 40),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    pol = Policy("follow", theta=1.01, stop_ticks=1e9, follow_ms=2.0)
    o = run(recs(rows), T, [(3_000_000, True, 20)], [pol], latency_ns=500_000)[0]
    assert o.rem == 0 and o.cash == 20 * 10.0 and o.n_follow == 0


def test_follow_alone_gives_up_an_inside_quote_and_does_not_step_back_in() -> None:
    # Spread 1000 / 1200: B1 rests inside at 1100, alone. Nobody joins or hits it. With follow_alone
    # the order returns to 1000 after the wait and stays there while the quotes are unchanged.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1200, 50),  # 2 ms: arrival -> improve to 1100 (in book at 2.5 ms)
        *[("N", "N", 0, 0, 0)] * 8,
    ]
    kw = {"theta": 1.01, "stop_ticks": 1e9, "improve_wide": True, "horizon_s": 1e9}
    stay, follow = run(
        recs(rows),
        T,
        [(2_000_000, True, 5)],
        [Policy("stay", **kw), Policy("follow", **kw, follow_ms=2.0, follow_alone=True)],
        latency_ns=500_000,
    )
    assert stay.rest_px == 1100 and stay.n_follow == 0
    assert follow.rest_px == 1000 and follow.n_follow == 1 and follow.ahead_qty == 10


def test_aggressor_remainder_is_certain_and_other_adds_get_one_draw_per_price() -> None:
    # Buy 30 behind 10 lots at 1000. A seller trades the 10 lots and posts 8 more at 1000 in the
    # same exchange event (an aggressor remainder); 1 ms later a passive seller posts 50 at 1000.
    rows = np.zeros(9, dtype=DT)
    ev = [
        ("A", "B", 1, 1000, 10, F_LAST, 1),
        ("A", "B", 5, 900, 30, F_LAST, 2),
        ("A", "A", 3, 1100, 500, F_LAST, 3),  # arrival; the join reaches the book at 3.5 ms
        ("N", "N", 0, 0, 0, F_LAST, 4),
        ("T", "A", 4, 1000, 10, 0, 5),  # one event: the aggressor (id 4) trades,
        ("F", "B", 1, 1000, 10, 0, 5),  # the resting bid is filled and removed, the remainder posts
        ("C", "B", 1, 1000, 10, 0, 5),
        ("A", "A", 4, 1000, 8, F_LAST, 5),
        ("A", "A", 6, 1000, 50, F_LAST, 6),  # a passive add: the calibrated draw decides
    ]
    for i, (a, s, o, p, q, f, ms) in enumerate(ev):
        rows[i] = (a.encode(), s.encode(), o, p, q, f, 1_000_000 * ms)
    never = (0.0,) * 20  # the level never breaks
    kw = {"theta": 1.01, "stop_ticks": 1e9, "horizon_s": 1e9}
    base, r0, rk = run(
        rows,
        T,
        [(3_000_000, True, 30)],
        [
            Policy("k", **kw, lone_kappa=never),
            Policy("r0", **kw, crossadd_credit=0.0, resid_sure=True),
            Policy("rk", **kw, lone_kappa=never, resid_sure=True),
        ],
        latency_ns=500_000,
    )
    assert base.rem == 30  # the old rule draws on the remainder too
    assert r0.rem == 22 and r0.src == {"resid": 8}  # the remainder only
    assert rk.rem == 22 and rk.lone_draw == {1000: False}  # ... and one failed draw at 1000
    always = (1.0,) * 20
    rk1 = run(
        rows,
        T,
        [(3_000_000, True, 30)],
        [Policy("rk", **kw, lone_kappa=always, resid_sure=True)],
        latency_ns=500_000,
    )[0]
    assert rk1.rem == 0 and rk1.src == {"resid": 8, "crossadd": 22}


def test_follow_share_leaves_at_once_when_lone_fills_are_large_against_the_queue_below() -> None:
    # Buy 100 behind 10 lots at 1000; 30 lots bid at 900. The level clears and sellers post at 1000:
    # 20 lots (we buy 20: 20 / (20 + 30) = 0.4), then 50 more one event later.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "B", 5, 900, 30),
        ("A", "A", 3, 1100, 500),  # 3 ms: arrival
        ("N", "N", 0, 0, 0),
        ("C", "B", 1, 1000, 10),
        ("A", "A", 4, 1000, 20),  # 6 ms: we buy 20 at 1000
        ("N", "N", 0, 0, 0),  # 7 ms (the follow decided at 6 ms reaches the book at 6.5 ms)
        ("A", "A", 6, 1000, 50),  # 8 ms
    ]
    kw = {"theta": 1.01, "stop_ticks": 1e9, "horizon_s": 1e9, "follow_ms": 1000.0}
    wait, low, high = run(
        recs(rows),
        T,
        [(3_000_000, True, 100)],
        [
            Policy("wait", **kw),
            Policy("low", **kw, follow_share=0.3),
            Policy("high", **kw, follow_share=0.5),
        ],
        latency_ns=500_000,
    )
    assert wait.rem == 30 and wait.rest_px == 1000  # bought 20 + 50 at 1000
    assert low.rem == 80 and low.rest_px == 900 and low.n_follow == 1  # 0.4 >= 0.3: left after 20
    # 0.4 < 0.5: stays for the second seller, then 70 / (70 + 30) = 0.7: the follow is on its way
    assert high.rem == 30 and high.n_follow == 1 and high.pend_kind == "join"


def test_lone_adverse_fills_a_lone_quote_only_when_the_next_move_is_against_it() -> None:
    # Buy 30 behind 10 lots at 1000; the 10 lots cancel, so the order is alone at 1000. A passive
    # seller then posts 50 at 1000. World ADV: the seller trades with us only if the real mid's next
    # change is down (the 900 bid goes) and not if it is up (the offer at 1000 is withdrawn).
    def book(last: tuple[str, str, int, int, int, int, int]) -> np.ndarray:
        ev = [
            ("A", "B", 1, 1000, 10, F_LAST, 1),
            ("A", "B", 5, 900, 30, F_LAST, 1),
            ("A", "B", 7, 800, 30, F_LAST, 2),
            ("A", "A", 3, 1100, 500, F_LAST, 3),  # arrival; the join reaches the book at 3.5 ms
            ("N", "N", 0, 0, 0, F_LAST, 4),
            ("C", "B", 1, 1000, 10, F_LAST, 5),
            ("A", "A", 6, 1000, 50, F_LAST, 6),
            last,
        ]
        rows = np.zeros(len(ev), dtype=DT)
        for i, (a, s, o, p, q, f, ms) in enumerate(ev):
            rows[i] = (a.encode(), s.encode(), o, p, q, f, 1_000_000 * ms)
        return rows

    kw = {"theta": 1.01, "stop_ticks": 1e9, "horizon_s": 1e9, "resid_sure": True}
    pols = [Policy("adv", **kw, lone_adverse=True), Policy("full", **kw)]
    down = book(("C", "B", 5, 900, 30, F_LAST, 7))
    adv, full = run(
        down, T, [(3_000_000, True, 30)], pols, latency_ns=500_000, next_dir=next_mid_dir(down)
    )
    assert adv.rem == 0 and adv.src == {"crossadd": 30} and full.rem == 0
    up = book(("C", "A", 6, 1000, 50, F_LAST, 7))
    adv, full = run(
        up, T, [(3_000_000, True, 30)], pols, latency_ns=500_000, next_dir=next_mid_dir(up)
    )
    assert adv.rem == 30 and full.rem == 0


def _steady(n: int, bid: int, ask: int) -> np.ndarray:
    """``bid`` lots bid at 1000 and ``ask`` offered at 1100; then one lot joins and leaves the bid
    in turn, n rows, so the touch changes every millisecond and the rule decides each time."""
    pulse = [("A" if i % 2 == 0 else "C", "B", 100 + i // 2, 1000, 1) for i in range(n)]
    return recs([("A", "B", 1, 1000, bid), ("A", "A", 3, 1100, ask), *pulse])


def test_cross_stage_crosses_only_when_little_time_is_left() -> None:
    # Own-side share at least 90 / 95 = 0.947 all along; 10 ms allowed. The plain rule waits for the
    # deadline sweep; with a threshold of 0.85 for the last 4 ms the order lifts the ask then.
    stream = _steady(20, 90, 5)
    wait = Policy("wait", theta=1.01, stop_ticks=1e9, horizon_s=0.010)
    stage = ((0.004, 0.0, 0.85),)
    late = Policy("late", theta=1.01, stop_ticks=1e9, horizon_s=0.010, cross_stages=stage)
    a, b = run(stream, T, [(2_000_000, True, 3)], [wait, late], 500_000)
    assert a.rem == 0 and a.timed_out and a.n_ioc == 0
    assert b.rem == 0 and not b.timed_out and b.n_ioc == 1 and b.cash / 3 == 11.0
    assert 6_000_000 <= b.t_done - b.t_arr < 8_000_000 < a.t_done - a.t_arr


def test_cross_stages_use_the_lowest_active_threshold() -> None:
    # Own-side share about 0.8 all along: below 0.85, above 0.75.
    stream = _steady(20, 80, 20)
    high, low = (0.008, 0.0, 0.85), (0.003, 0.0, 0.75)
    two = Policy("two", theta=1.01, stop_ticks=1e9, horizon_s=0.010, cross_stages=(high, low))
    one = Policy("one", theta=1.01, stop_ticks=1e9, horizon_s=0.010, cross_stages=(high,))
    a, b = run(stream, T, [(2_000_000, True, 3)], [two, one], 500_000)
    assert a.n_ioc == 1 and not a.timed_out and 7_000_000 <= a.t_done - a.t_arr < 9_000_000
    assert b.n_ioc == 0 and b.timed_out


def test_cross_stage_can_wait_for_time_since_arrival() -> None:
    # Share 0.947 from the start; a stage with no limit on the time left that opens 5 ms after
    # arrival crosses then, long before the 1 s deadline.
    stream = _steady(20, 90, 5)
    pol = Policy(
        "after", theta=1.01, stop_ticks=1e9, horizon_s=1.0, cross_stages=((1e9, 0.005, 0.85),)
    )
    (o,) = run(stream, T, [(2_000_000, True, 3)], [pol], 500_000)
    assert o.n_ioc == 1 and not o.timed_out and 5_000_000 <= o.t_done - o.t_arr < 7_000_000


def test_timer_takes_timed_decisions_without_waiting_for_the_book_to_change() -> None:
    # The top of the book never changes after the order joins (clock rows only). Without the timer
    # no decision is taken again, so the 10 ms deadline passes unnoticed; with it the order is swept
    # at the first event after the deadline, and a stage that opens 4 ms before the deadline
    # crosses then (own-side share 0.947 against a threshold of 0.85).
    stream = recs([("A", "B", 1, 1000, 90), ("A", "A", 3, 1100, 5), *[("N", "N", 0, 0, 0)] * 20])
    late = ((0.004, 0.0, 0.85),)
    base = Policy("idle", theta=1.01, stop_ticks=1e9, horizon_s=0.010)
    swept = Policy("swept", theta=1.01, stop_ticks=1e9, horizon_s=0.010, timer=True)
    staged = Policy(
        "staged", theta=1.01, stop_ticks=1e9, horizon_s=0.010, timer=True, cross_stages=late
    )
    (a,) = run(stream, T, [(2_000_000, True, 3)], [base], 500_000)  # alone: a wake-up is shared
    b, c = run(stream, T, [(2_000_000, True, 3)], [swept, staged], 500_000)
    assert a.rem == 3 and not a.timed_out
    assert b.rem == 0 and b.timed_out and 10_000_000 <= b.t_done - b.t_arr <= 11_000_000
    assert c.rem == 0 and not c.timed_out and c.n_ioc == 1
    assert 6_000_000 <= c.t_done - c.t_arr <= 7_000_000


def timed(
    rows: list[tuple[str, str, int, int, int, float, float]],
) -> tuple[np.ndarray, np.ndarray]:
    """Rows (action, side, order_id, price, size, received ms, engine ms), one event per row:
    the records and their matching-engine times."""
    out = np.zeros(len(rows), dtype=DT)
    for i, (a, s, o, p, q, recv_ms, _) in enumerate(rows):
        out[i] = (a.encode(), s.encode(), o, p, q, F_LAST, int(recv_ms * 1e6))
    return out, np.array([int(r[6] * 1e6) for r in rows], dtype=np.int64)


def test_exchange_clock_puts_an_order_the_engine_saw_first_ahead_of_ours() -> None:
    # Our buy is decided at 3.0 ms (receive) and reaches the engine at 3.5 ms. Order 4 reached the
    # engine at 3.3 ms but its record is published at 3.8 ms. On the receive clock it lands behind
    # us and its fill is ours; on the exchange clock it is ahead and we are not filled.
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 0.9),
        ("A", "A", 3, 1100, 50, 2.0, 1.9),
        ("A", "B", 2, 900, 5, 3.0, 2.9),
        ("A", "B", 4, 1000, 20, 3.8, 3.3),
        ("F", "B", 1, 1000, 10, 5.0, 4.9),
        ("C", "B", 1, 1000, 10, 5.1, 5.0),
        ("F", "B", 4, 1000, 4, 6.0, 5.9),
        ("M", "B", 4, 1000, 16, 6.1, 6.0),
    ]
    r, ev = timed(rows)
    arr = [(3_000_000, True, 4)]
    recv = run(r, T, arr, [NEVER], latency_ns=500_000)[0]
    assert recv.rem == 0 and recv.ahead0 == 10
    exch = run(r, T, arr, [NEVER], latency_ns=500_000, ts_event=ev)[0]
    assert exch.rem == 4 and exch.ahead0 == 30 and exch.ahead_qty == 16
    # with no publication delay the exchange clock is the receive clock
    same = run(r, T, arr, [NEVER], latency_ns=500_000, ts_event=r["ts_recv"].astype(np.int64))[0]
    assert (same.rem, same.cash, same.ahead0) == (recv.rem, recv.cash, recv.ahead0)


def test_ack_decide_acts_when_the_join_lands_not_at_the_next_market_event() -> None:
    # The spread opens (3.2 ms) while our first join is on its way (lands 3.5 ms); nothing else
    # happens until a real bid steps inside at 9 ms. Deciding at the landing puts us inside the
    # spread first (4.0 ms); deciding at the next market event puts us behind that bid.
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 1.0),
        ("A", "A", 3, 1100, 50, 2.0, 2.0),
        ("A", "A", 5, 1200, 50, 2.5, 2.5),
        ("A", "B", 2, 900, 5, 3.0, 3.0),
        ("C", "A", 3, 1100, 50, 3.2, 3.2),
        ("A", "B", 9, 1100, 5, 9.0, 9.0),
        ("F", "B", 9, 1100, 3, 10.0, 10.0),
        ("M", "B", 9, 1100, 2, 10.1, 10.1),
    ]
    r, _ = timed(rows)
    pol = Policy("p", theta=1.01, stop_ticks=1e9, improve_wide=True)
    arr = [(3_000_000, True, 3)]
    late = run(r, T, arr, [pol], latency_ns=500_000)[0]
    assert late.rem == 3 and late.rest_px == 1100 and late.ahead_qty == 2
    soon = run(r, T, arr, [pol], latency_ns=500_000, ack_decide=True)[0]
    assert soon.rem == 0 and soon.cash == 3 * 11.0


def test_hold_starts_afresh_after_the_order_is_placed_again() -> None:
    # A hold at 1000 runs out (4 ms) and the order chases to 1100; the market steps another tick
    # while that join is on its way. The new order is one tick from the market again: it holds.
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 1.0),
        ("A", "A", 3, 1100, 50, 2.0, 2.0),
        ("A", "B", 2, 900, 5, 3.0, 3.0),
        ("A", "A", 5, 1200, 50, 4.0, 4.0),
        ("C", "A", 3, 1100, 50, 5.0, 5.0),
        ("A", "B", 6, 1100, 5, 6.0, 6.0),
        ("A", "A", 7, 1300, 50, 9.5, 9.5),
        ("C", "A", 5, 1200, 50, 9.7, 9.7),
        ("A", "B", 8, 1200, 5, 9.9, 9.9),
        ("A", "B", 10, 900, 1, 11.0, 11.0),
        ("A", "B", 11, 900, 1, 12.0, 12.0),
    ]
    r, _ = timed(rows)
    pol = Policy("h", theta=1.01, stop_ticks=1e9, hyst_s=0.004)
    once = Policy("h1", theta=1.01, stop_ticks=1e9, hyst_s=0.004, hyst_n=1)
    o, o1 = run(r, T, [(3_000_000, True, 3)], [pol, once], latency_ns=500_000)
    assert o.n_join == 2 and o.rest_px == 1100
    # hyst_n=1: one failed hold is enough; at 1100 the order chases the next step at once
    assert o1.hyst_fail == 1 and o1.n_join == 3 and o1.rest_px == 1200


def test_touch_size_average_does_not_depend_on_open_orders() -> None:
    # hyst_front compares the queue with the mean touch size so far today: every change of the
    # top of the book counts, also before the first order arrives and whatever else is replayed.
    rows = [*BASE, ("A", "B", 4, 1000, 20), ("A", "A", 5, 1100, 10), ("A", "B", 6, 1000, 5)]
    seen: list[tuple[int, float]] = []

    def watch(sim: object, ts: int) -> bool:
        seen.append((sim.depth_n, sim.depth_sum))  # type: ignore[attr-defined]
        return False

    run(recs(rows), T, [(6_000_000, True, 1)], [NEVER], 500_000, observer=watch)
    # two-sided from the third record on: (15, 50), (35, 50), (35, 60), (40, 60)
    assert seen[-1] == (4, 0.5 * (65 + 85 + 95 + 100))
    alone = list(seen)
    seen.clear()
    run(recs(rows), T, [(3_000_000, True, 1)], [NEVER, NEVER], 500_000, observer=watch)
    assert seen == alone


def test_hold_is_given_up_when_the_touch_leans_against_the_order() -> None:
    # A buy rests at 1000. The ask steps from 1100 to 1200 and a bid of 5 lots forms at 1100
    # against 50 offered: the order keeps its place. When that bid grows to 200 lots (0.8 of the
    # touch) a hold with hyst_imb 0.6 is given up and the order joins 1100; without it, it stays.
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 1.0),
        ("A", "A", 3, 1100, 50, 2.0, 2.0),
        ("A", "A", 5, 1200, 50, 4.0, 4.0),
        ("C", "A", 3, 1100, 50, 5.0, 5.0),
        ("A", "B", 6, 1100, 5, 6.0, 6.0),
        ("A", "B", 7, 1100, 195, 60.0, 60.0),
        ("A", "B", 8, 900, 1, 70.0, 70.0),
        ("A", "B", 9, 900, 1, 80.0, 80.0),
    ]
    r, _ = timed(rows)
    lean = Policy("h", theta=1.01, stop_ticks=1e9, hyst_s=10.0, hyst_settle_ms=1.0, hyst_imb=0.6)
    stay = Policy("s", theta=1.01, stop_ticks=1e9, hyst_s=10.0, hyst_settle_ms=1.0)
    a, b = run(r, T, [(3_000_000, True, 3)], [lean, stay], latency_ns=500_000)
    assert (a.n_join, a.rest_px) == (2, 1100)
    assert (b.n_join, b.rest_px) == (1, 1000)


def test_wake_exact_decides_at_the_set_time_on_the_book_before_the_next_event() -> None:
    # A buy rests at 1000; the ask steps away at 5 ms and the hold runs out at 9 ms. The next
    # event (12 ms) brings the ask back. Event-driven wake-up: the order is asked after that event
    # and stays. Exact wake-up: at 9 ms the market is still away, the order steps inside the spread
    # (lands at 9.5 ms) and the ask that comes back at its price fills it.
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 1.0),
        ("A", "A", 3, 1100, 50, 2.0, 2.0),
        ("A", "A", 5, 1200, 50, 4.0, 4.0),
        ("C", "A", 3, 1100, 50, 5.0, 5.0),
        ("A", "A", 7, 1100, 50, 12.0, 12.0),
        ("A", "B", 8, 900, 1, 13.0, 13.0),
        ("A", "B", 9, 900, 1, 14.0, 14.0),
    ]
    r, _ = timed(rows)
    pol = Policy("h", theta=1.01, stop_ticks=1e9, hyst_s=0.004, improve_wide=True)
    lazy = run(r, T, [(3_000_000, True, 3)], [pol], latency_ns=500_000)[0]
    exact = run(r, T, [(3_000_000, True, 3)], [pol], latency_ns=500_000, wake_exact=True)[0]
    assert (lazy.n_join, lazy.rest_px, lazy.rem) == (1, 1000, 3)
    assert exact.n_join == 2 and exact.rem == 0 and exact.cash == 3 * 11.0


def test_hold_kind_splits_the_spread_that_opened_from_the_touch_that_left() -> None:
    # A buy rests at 1000 with order 1. At 5 ms the ask steps away (spread 1000 / 1200: our price
    # is still the best bid); at 8 ms another bid forms 1100 (the touch has left the order behind).
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 1.0),
        ("A", "A", 3, 1100, 50, 2.0, 2.0),
        ("A", "A", 5, 1200, 50, 4.0, 4.0),
        ("C", "A", 3, 1100, 50, 5.0, 5.0),
        ("A", "B", 6, 1100, 5, 8.0, 8.0),
        ("A", "B", 8, 900, 1, 20.0, 20.0),
        ("A", "B", 9, 900, 1, 30.0, 30.0),
    ]
    r, _ = timed(rows)
    kw = {"theta": 1.01, "stop_ticks": 1e9, "hyst_s": 60.0, "improve_wide": True}
    pols = [Policy(f"k{k}", hyst_kind=k, **kw) for k in (0, 1, 2)]  # type: ignore[arg-type]
    both, wide, left = run(r, T, [(3_000_000, True, 3)], pols, latency_ns=500_000)
    assert (both.n_join, both.rest_px) == (1, 1000)  # held through both states
    # held while the spread was open, then joined the level another order formed
    assert (wide.n_join, wide.rest_px) == (2, 1100)
    # stepped inside the open spread at once, as B1 does: there was no touch to be left behind by
    assert (left.n_join, left.rest_px) == (2, 1100) and left.join_t < wide.join_t


def test_coalesce_decides_once_after_the_last_event_of_a_packet() -> None:
    # The ask steps away at 5 ms and comes back in the same packet (two events, one receive time).
    # Read event by event, the order steps inside the spread it saw for an instant; read as one
    # packet, it never sees that spread.
    rows = [
        ("A", "B", 1, 1000, 10, 1.0, 1.0),
        ("A", "A", 3, 1100, 50, 2.0, 2.0),
        ("A", "A", 5, 1200, 50, 4.0, 4.0),
        ("C", "A", 3, 1100, 50, 5.0, 4.8),
        ("A", "A", 7, 1100, 50, 5.0, 4.9),
        ("A", "B", 8, 900, 1, 20.0, 20.0),
        ("A", "B", 9, 900, 1, 30.0, 30.0),
    ]
    r, ev = timed(rows)
    pol = Policy("b1", theta=1.01, stop_ticks=1e9, improve_wide=True)
    for clock in (None, ev):
        one = run(r, T, [(3_000_000, True, 3)], [pol], latency_ns=500_000, ts_event=clock)[0]
        pkt = run(
            r, T, [(3_000_000, True, 3)], [pol], latency_ns=500_000, ts_event=clock, coalesce=True
        )[0]
        # its bid at 1100 met the ask that had come back and paid it
        assert one.rem == 0 and one.src == {"aggr": 3} and one.cash == 3 * 11.0
        assert (pkt.n_join, pkt.rest_px, pkt.rem) == (1, 1000, 3)


def test_fill_record_of_the_aggressor_is_not_a_passive_fill() -> None:
    # Our buy steps inside a wide spread to 1100 and gets no credit from the ask that then arrives
    # there (crossadd_credit=0): it rests locked at 1100. Bid 1 is then modified up to lift that
    # ask; the feed reports the aggressor's own fill as F, side B, at 1100. That is a buyer paying
    # 1100, not a seller hitting bids there: it must not fill us.
    DTF = DT
    rows = [
        ("A", "B", 1, 1000, 10, F_LAST, 1.0),
        ("A", "A", 5, 1200, 50, F_LAST, 2.0),
        ("A", "B", 2, 900, 5, F_LAST, 3.0),  # arrival at 3 ms: step inside to 1100 at 3.5 ms
        ("A", "A", 7, 1100, 3, F_LAST, 5.0),  # locks our bid
        ("T", "B", 1, 1100, 3, 0, 5.2),
        ("F", "B", 1, 1100, 3, 0, 5.2),  # the aggressor's own fill
        ("F", "A", 7, 1100, 3, 0, 5.2),
        ("C", "A", 7, 1100, 3, 0, 5.2),
        ("M", "B", 1, 1000, 7, F_LAST, 5.2),
    ]
    out = np.zeros(len(rows), dtype=DTF)
    for i, (a, sd, o, px, q, f, ms) in enumerate(rows):
        out[i] = (a.encode(), sd.encode(), o, px, q, f, int(ms * 1e6))
    pol = Policy("b1", theta=1.01, stop_ticks=1e9, improve_wide=True, crossadd_credit=0.0)
    arr = [(3_000_000, True, 3)]
    loose = run(out, T, arr, [pol], latency_ns=500_000)[0]
    tight = run(out, T, arr, [pol], latency_ns=500_000, skip_aggr_fills=True)[0]
    assert loose.rem == 0 and loose.src == {"same": 3}  # the false credit
    assert tight.rem == 3 and tight.src == {}


def _marketable_join(buy: bool, parent: int, available: int, slice_lots: int):  # type: ignore[no-untyped-def]
    from ustexec.sim import Sim, VOrder

    sim = Sim(tick=T, latency_ns=1_000_000)
    sim.book.add(1, buy, 900 if buy else 1100, 30)
    sim.book.add(2, not buy, 1000, available)
    pol = Policy("child", theta=1.01, stop_ticks=1e9, slice_lots=slice_lots)
    o = VOrder(pol, buy, parent, 0, rem=parent, pend_px=1000, pend_t=123)
    sim._join(o)
    return o


def test_marketable_slice_is_one_child_order() -> None:
    # The limit of a 10-lot child is marketable when it lands (the other side now quotes 1000).
    for buy in (True, False):
        # the child fills whole: nothing rests, the next child is decided afresh (it must not sit
        # at 1000 at once, where it would still cross)
        for parent, available in ((20, 50), (30, 50), (10_000, 10)):
            o = _marketable_join(buy, parent, available, 10)
            assert (o.rem, o.rest_px, o.disp, o.pend_kind) == (parent - 10, 0, 0, "")
        # the child fills in part: what is left of THIS child rests at its limit, first in line
        o = _marketable_join(buy, 30, 4, 10)
        assert (o.rem, o.rest_px, o.disp, o.ahead_qty) == (26, 1000, 6, 0)
        # ... also when the parent has less left than a full child
        o = _marketable_join(buy, 6, 3, 10)
        assert (o.rem, o.rest_px, o.disp) == (3, 1000, 3)
        # an order that shows everything is unchanged: the remainder rests at the limit
        o = _marketable_join(buy, 30, 4, 0)
        assert (o.rem, o.rest_px, o.disp) == (26, 1000, 0)


def test_pace_shows_more_when_late() -> None:
    """``pace_s``: on time the child is the cap; late, the remainder over the turns left; after
    ``pace_s`` everything. Off by default."""
    from ustexec.sim import Policy, Sim, VOrder

    def shown(elapsed_s: float, rem: int, **kw: float) -> int:
        sim = Sim(tick=1, latency_ns=0)
        o = VOrder(Policy("p", 1.01, 99.0, slice_lots=10, **kw), True, 100, 0, rem=rem)  # type: ignore[arg-type]
        sim.now = int(elapsed_s * 1e9)
        return sim._display(o, 500)

    assert shown(0.0, 100) == 10  # no pace: the cap
    assert shown(0.0, 100, pace_s=300.0, pace_turn_s=30.0) == 10  # 10 turns left: 100 / 10
    assert shown(150.0, 100, pace_s=300.0, pace_turn_s=30.0) == 20  # 5 turns left
    assert shown(150.0, 30, pace_s=300.0, pace_turn_s=30.0) == 10  # ahead of schedule: the cap
    assert shown(285.0, 100, pace_s=300.0, pace_turn_s=30.0) == 100  # under one turn: all of it
    assert shown(300.0, 100, pace_s=300.0, pace_turn_s=30.0) == 0  # late: 0 = show the remainder
    assert shown(0.0, 4, pace_s=300.0) == 4  # never more than what is left


def test_reload_waits_for_the_book_after_a_slice() -> None:
    """``reload_ms``: the slice after one that filled whole is decided only that much later.
    Off by default (the next slice is decided at the end of the event that filled the last)."""
    rows = [
        *BASE,  # 1-3 ms; the order (8 lots, shown 4 at a time) arrives at 3 ms, joins at 3.5 ms
        ("A", "B", 4, 1000, 20),  # joins behind us
        ("F", "B", 1, 1000, 10),
        ("C", "B", 1, 1000, 10),
        ("F", "B", 2, 1000, 5),
        ("C", "B", 2, 1000, 5),
        ("F", "B", 4, 1000, 6),  # 9 ms: the 15 lots ahead are gone, our first slice fills whole
        ("M", "B", 4, 1000, 14),
        *[("A", "A", 20 + i, 1300, 1) for i in range(8)],  # 11-18 ms: time passes, same touch
    ]
    plain = Policy("plain", theta=1.01, stop_ticks=1e9, slice_lots=4)
    slow = Policy("slow", theta=1.01, stop_ticks=1e9, slice_lots=4, reload_ms=5.0)
    a, b = run(recs(rows), T, [(3_000_000, True, 8)], [plain, slow], latency_ns=500_000)
    assert a.passive_qty == b.passive_qty == 4 and a.slice_t == b.slice_t == 9_000_000
    # decided at 9 ms and at 14 ms; each join is stamped with the time it reached the book
    # (until 2026-12-14 it carried the time of the next market event: 10 ms and 15 ms)
    assert (a.n_join, a.rest_px, a.join_t) == (2, 1000, 9_500_000)
    assert (b.n_join, b.rest_px, b.join_t) == (2, 1000, 14_500_000)
    assert a.ahead_qty == b.ahead_qty == 14  # both behind what is left of order 4


def _events(rows: list[tuple[str, str, int, int, int, bool, float]]) -> np.ndarray:
    """Rows (action, side, order id, price, size, last record of its event, time in ms)."""
    out = np.zeros(len(rows), dtype=DT)
    for i, (a, sd, o, px, q, last, ms) in enumerate(rows):
        out[i] = (a.encode(), sd.encode(), o, px, q, F_LAST if last else 0, int(ms * 1e6))
    return out


CLIP = {"theta": 1.01, "stop_ticks": 1e9, "slice_lots": 4}


def test_conserve_keeps_the_lots_our_fill_displaced_ahead_of_the_next_child() -> None:
    """``conserve``: a print that filled our child did not fill the real order it filled in
    history. Those lots stay, ahead of the next child at that price. Off by default."""
    rows = [
        *BASE,  # 1-3 ms; 8 lots, shown 4 at a time, arrive at 3 ms and join at 3.5 ms behind 15
        ("A", "B", 4, 1000, 20),  # joins behind us
        ("F", "B", 1, 1000, 10),
        ("C", "B", 1, 1000, 10),
        ("F", "B", 2, 1000, 5),
        ("C", "B", 2, 1000, 5),
        ("F", "B", 4, 1000, 6),  # 9 ms: our first child fills 4; history filled 6 lots of order 4
        ("M", "B", 4, 1000, 14),  # the second child (9.5 ms) is behind what history left: 14
        ("F", "B", 4, 1000, 14),
        ("C", "B", 4, 1000, 14),
        ("A", "B", 5, 1000, 30),  # behind us
        ("F", "B", 5, 1000, 3),  # 14 ms: first in history's queue; 4 displaced lots are before us
        ("M", "B", 5, 1000, 27),
        ("F", "B", 5, 1000, 3),  # 16 ms
        ("M", "B", 5, 1000, 24),
    ]
    pols = [
        Policy("plain", **CLIP),  # type: ignore[arg-type]
        Policy("lag", **CLIP, conserve=1),  # type: ignore[arg-type]
        Policy("hold", **CLIP, conserve=2),  # type: ignore[arg-type]
        Policy("gone", **CLIP, conserve=1, conserve_half_s=1e-6),  # type: ignore[arg-type]
    ]
    plain, lag, hold, gone = run(recs(rows), T, [(3_000_000, True, 8)], pols, latency_ns=500_000)
    assert plain.rem == 0  # 4 + 3 + 1
    for o in (lag, hold):
        # the six lots at 14 and 16 ms: four go to the displaced lots, two to us
        assert (o.rem, o.passive_qty, o.owe) == (2, 6, 0.0)
        assert o.lag == {1000: 6.0}  # every lot we bought passively displaced one real lot
    assert gone.rem == 0 and gone.cash == plain.cash  # their owners cancelled at once: as plain
    # an order that shows everything has no later child: nothing changes
    whole = {"theta": 1.01, "stop_ticks": 1e9}
    a, b = run(
        recs(rows),
        T,
        [(3_000_000, True, 8)],
        [Policy("w", **whole), Policy("wc", **whole, conserve=2)],  # type: ignore[arg-type]
        latency_ns=500_000,
    )
    assert (a.rem, a.cash, a.src) == (b.rem, b.cash, b.src)


def test_conserve_after_the_level_breaks() -> None:
    """The level where the first child filled is gone in history. Mode 1 joins the real touch one
    tick lower and waits there for the displaced lots too; mode 2 joins the price where they
    still stand, behind them; flow at the lower price trades with them first."""
    rows = [
        ("A", "B", 1, 1000, 4, True, 1.0),
        ("A", "A", 3, 1200, 50, True, 2.0),
        ("A", "B", 2, 900, 10, True, 3.0),  # 8 lots (4 shown) arrive at 3 ms, join 1000 behind 4
        ("A", "B", 4, 1000, 6, True, 4.0),  # behind us
        ("F", "B", 1, 1000, 4, False, 5.0),  # one seller of 10: the 4 ahead ...
        ("C", "B", 1, 1000, 4, False, 5.0),
        ("F", "B", 4, 1000, 6, False, 5.0),  # ... and 6 behind us: our child takes 4 of them
        ("C", "B", 4, 1000, 6, True, 5.0),  # history: 1000 is empty, the bid is 900
        ("F", "B", 2, 900, 5, True, 6.0),
        ("M", "B", 2, 900, 5, True, 7.0),
        ("F", "B", 2, 900, 5, True, 8.0),
        ("C", "B", 2, 900, 5, True, 9.0),
        ("A", "B", 6, 900, 20, True, 10.0),
        ("F", "B", 6, 900, 6, True, 11.0),
        ("M", "B", 6, 900, 14, True, 12.0),
    ]
    pols = [
        Policy("plain", **CLIP),  # type: ignore[arg-type]
        Policy("lag", **CLIP, conserve=1),  # type: ignore[arg-type]
        Policy("hold", **CLIP, conserve=2),  # type: ignore[arg-type]
    ]
    plain, lag, hold = run(_events(rows), T, [(3_000_000, True, 8)], pols, latency_ns=500_000)
    # plain: the second child joins 900 behind 10 lots and fills there: 4 at 10.0, 4 at 9.0
    assert (plain.rem, plain.cash) == (0, 76.0)
    # mode 1: same place, but the 4 displaced lots (now moved down to 900) trade before it
    assert (lag.rem, lag.cash) == (2, 58.0)
    assert lag.lag == {900: 6.0}
    # mode 2: the second child joins 1000 behind the 4 displaced lots; the flow that history
    # traded at 900 fills them, then the child, at 10.0: no better price than the first child
    assert (hold.rem, hold.cash) == (0, 80.0)
    assert hold.lag == {900: 8.0}


def test_a_join_in_flight_is_dropped_when_its_child_fills_whole() -> None:
    """The touch steps away and the child is being moved; before the move lands, the child fills
    whole at its old price. The move finds nothing: the next child is decided afresh after the
    fill, not delivered a fraction of the latency later."""
    rows = [
        ("A", "B", 1, 1000, 2, True, 1.0),
        ("A", "A", 3, 1200, 50, True, 2.0),
        ("A", "B", 2, 900, 10, True, 3.0),  # 8 lots (4 shown) arrive at 3 ms, join 1000 at 4 ms
        ("F", "B", 1, 1000, 2, False, 4.5),
        ("C", "B", 1, 1000, 2, True, 4.5),  # we are first at 1000
        ("A", "B", 5, 1100, 7, True, 5.0),  # the bid steps up: a move to 1100 is sent, lands 6 ms
        ("F", "B", 5, 1100, 7, False, 5.5),  # a seller takes the new bid ...
        ("C", "B", 5, 1100, 7, False, 5.5),
        ("A", "B", 6, 1000, 9, False, 5.5),
        ("F", "B", 6, 1000, 9, False, 5.5),  # ... and 9 lots at 1000: our child fills whole
        ("C", "B", 6, 1000, 9, True, 5.5),
        ("A", "A", 8, 1300, 1, True, 5.9),
        ("A", "A", 9, 1300, 1, True, 6.2),
        ("A", "A", 10, 1300, 1, True, 6.8),
    ]
    o = run(_events(rows), T, [(3_000_000, True, 8)], [Policy("c", **CLIP)], 1_000_000)[0]  # type: ignore[arg-type]
    assert o.passive_qty == 4 and o.slice_t == 5_500_000
    # the next child was decided at 5.5 ms on the book of that moment (the bid is 900 again) and
    # reached it at 6.5 ms; the move that was in flight would have put it at 1100 at 6.0 ms
    assert (o.n_join, o.rest_px, o.join_t) == (2, 900, 6_500_000)


def test_no_take_join_drops_a_child_that_would_arrive_as_a_taker() -> None:
    from ustexec.sim import Sim, VOrder

    for flag, filled in ((False, 10), (True, 0)):
        sim = Sim(tick=T, latency_ns=1_000_000)
        sim.book.add(1, True, 900, 30)
        sim.book.add(2, False, 1000, 50)  # the other side now quotes our limit
        pol = Policy("c", theta=1.01, stop_ticks=1e9, slice_lots=10, no_take_join=flag)
        o = VOrder(pol, True, 30, 0, rem=30, pend_px=1000, pend_t=123)
        sim._join(o)
        assert (30 - o.rem, o.rest_px, o.disp) == (filled, 0, 0)


def test_pace_is_sized_at_the_time_the_child_lands() -> None:
    """The child's size depends on the time it reaches the book, not on the time of the market
    event that comes next (which the order cannot know)."""
    from ustexec.sim import Sim, VOrder

    pol = Policy("p", 1.01, 99.0, slice_lots=10, pace_s=300.0, pace_turn_s=30.0)
    sim = Sim(tick=1, latency_ns=0)
    o = VOrder(pol, True, 100, 0, rem=100)
    sim.now = int(285e9)  # the next market event is at 285 s ...
    sim.act_t = int(150e9)  # ... but this child lands at 150 s
    assert sim._display(o, 500) == 20
    sim.act_t = 0
    assert sim._display(o, 500) == 100


def test_conserve_lets_an_arriving_order_trade_with_the_displaced_lots_first() -> None:
    """After the level broke, the other side comes down to the price where our first child
    filled. In the kind world that order trades with what stands there: the displaced lots, then
    our child. In the world where a passive order never trades with a lone quote the level holds:
    the displaced lots stay and the child waits behind them."""
    rows = [
        ("A", "B", 1, 1000, 4, True, 1.0),
        ("A", "A", 3, 1200, 50, True, 2.0),
        ("A", "B", 2, 900, 10, True, 3.0),  # 8 lots (4 shown) arrive at 3 ms, join 1000 behind 4
        ("A", "B", 4, 1000, 6, True, 4.0),
        ("F", "B", 1, 1000, 4, False, 5.0),
        ("C", "B", 1, 1000, 4, False, 5.0),
        ("F", "B", 4, 1000, 6, False, 5.0),  # our first child takes 4 of these 6
        ("C", "B", 4, 1000, 6, True, 5.0),  # history: bid 900, ask 1200; 4 displaced lots at 1000
        ("A", "A", 7, 1000, 7, True, 7.0),  # a passive seller arrives at 1000
        ("A", "A", 8, 1300, 1, True, 8.0),
    ]
    kind = {**CLIP, "conserve": 2}
    harsh = {**CLIP, "conserve": 2, "crossadd_credit": 0.0, "resid_sure": True}
    lagk = {**CLIP, "conserve": 1}
    a, b, c = run(
        _events(rows),
        T,
        [(3_000_000, True, 8)],
        [Policy("kind", **kind), Policy("harsh", **harsh), Policy("lag", **lagk)],  # type: ignore[arg-type]
        latency_ns=500_000,
    )
    # hold, kind world: the second child rests at 1000 behind the 4 displaced lots; of the
    # seller's 7 lots, 4 trade with them and 3 with the child
    assert (a.rest_px, a.passive_qty, a.cash, a.owe, a.lag) == (1000, 7, 70.0, 0.0, {})
    # hold, harsh world: nothing trades, the level holds with the displaced lots first in line
    assert (b.rest_px, b.passive_qty, b.owe, b.lag) == (1000, 4, 4.0, {1000: 4.0})
    # lag, kind world: the second child waits at the real touch (900); the seller's lots trade
    # with the displaced lots at 1000, which are gone
    assert (c.rest_px, c.passive_qty, c.owe, c.lag) == (900, 4, 0.0, {})
