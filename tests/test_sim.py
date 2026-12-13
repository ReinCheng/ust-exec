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


def test_last_lots_rule_crosses_on_absolute_size() -> None:
    # Imbalance 100/(100+20) = 0.83 < 0.9, but the ask has only 20 lots <= last_lots 25: cross.
    rows = [
        ("A", "B", 1, 1000, 100),
        ("A", "A", 3, 1100, 20),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
    ]
    pol = Policy("last", theta=0.9, stop_ticks=1e9, include_own=False, last_lots=25)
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
    pol = Policy("c", theta=0.9, stop_ticks=1e9, confirm_ms=5.0)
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
    rows = np.zeros(8, dtype=DT)
    ev = [
        ("A", "B", 1, 1000, 10, F_LAST, 1),
        ("A", "B", 5, 900, 30, F_LAST, 2),
        ("A", "A", 3, 1100, 500, F_LAST, 3),  # arrival; the join reaches the book at 3.5 ms
        ("N", "N", 0, 0, 0, F_LAST, 4),
        ("F", "B", 1, 1000, 10, 0, 5),  # one event: fill, cancel, the remainder posts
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
            Policy("r0", **kw, crossadd_credit=0.0, resid_certain=True),
            Policy("rk", **kw, lone_kappa=never, lone_once=True, resid_certain=True),
        ],
        latency_ns=500_000,
    )
    assert base.rem == 30  # the old rule draws on the remainder too
    assert r0.rem == 22 and r0.src == {"resid": 8}  # the remainder only
    assert rk.rem == 22 and rk.px_draw == {1000: False}  # ... and one failed draw at 1000
    always = (1.0,) * 20
    rk1 = run(
        rows,
        T,
        [(3_000_000, True, 30)],
        [Policy("rk", **kw, lone_kappa=always, lone_once=True, resid_certain=True)],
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
