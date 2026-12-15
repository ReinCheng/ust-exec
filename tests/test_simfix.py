"""Decision boundaries on hand-built exchange events with explicit latency."""

from dataclasses import replace

import numpy as np
import pytest

from tests.test_sim import NEVER, T, _events, recs
from ustexec.sim import Policy, VOrder, run

MS = 1_000_000


def _first_clip(
    buy: bool, leave_one: bool = False
) -> list[tuple[str, str, int, int, int, bool, float]]:
    """At 5 ms the first four-lot clip fills at 1000 and displaces four lots there."""
    near, far, step = ("B", "A", T) if buy else ("A", "B", -T)
    return [
        ("A", near, 1, 1000, 4, True, 1.0),
        ("A", far, 2, 1000 + step, 12, True, 2.0),
        ("A", near, 3, 1000 - step, 20, True, 3.0),  # arrive, join at 4 ms behind #1
        ("A", near, 4, 1000, 4 + int(leave_one), True, 4.2),  # behind us
        ("F", near, 1, 1000, 4, False, 5.0),
        ("C", near, 1, 1000, 4, False, 5.0),
        ("F", near, 4, 1000, 4, False, 5.0),
        ("C", near, 4, 1000, 4, True, 5.0),
    ]


@pytest.mark.parametrize("buy", [True, False])
def test_lone_level_share_counts_only_the_lots_at_the_price(buy: bool) -> None:
    far = "A" if buy else "B"
    stream = _events(
        [
            *_first_clip(buy),
            ("A", far, 5, 1000, 7, True, 7.0),
            ("A", far, 6, 1000, 1, True, 8.0),
        ]
    )
    # At the first draw there are 4 displaced + 4 displayed vs 12 opposite.
    # Only bin 8 (40%) breaks. Using either 4 alone or the full 96 fails.
    curve = tuple(float(i == 8) for i in range(20))
    p = replace(NEVER, slice_lots=4, conserve=2, resid_sure=True, lone_kappa=curve)
    args = (stream, T, [(3 * MS, buy, 100)], [p])
    (old,) = run(*args)
    (fixed,) = run(*args, lone_level_share=True)
    assert (old.lone_draw, old.rem, old.owe) == ({1000: False}, 96, 4)
    # Seven lots pay four ahead and fill three. The last lot uses the same
    # draw after the displaced lots are gone and the child's display shrank.
    assert (fixed.lone_draw, fixed.rem, fixed.lag) == ({1000: True}, 92, {})
    assert fixed.src == {"same": 4, "crossadd": 4}


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_lone_level_share_without_a_child_or_without_displaced_lots(mode: int) -> None:
    # Only bin 5 (4 vs 12) breaks. With lag, the child rests at 900. With
    # hold, it is still in flight. Without conservation only the child stands.
    curve = tuple(float(i == 5) for i in range(20))
    p = replace(NEVER, slice_lots=4, conserve=mode, resid_sure=True, lone_kappa=curve)
    rows = _first_clip(True)
    if mode == 0:
        rows = [*rows[:3], ("C", "B", 1, 1000, 4, True, 4.5)]
    rows.append(("A", "A", 5, 1000, 2, True, 5.5 if mode == 2 else 7.0))
    args = (_events(rows), T, [(3 * MS, True, 100)], [p])
    (old,) = run(*args)
    (fixed,) = run(*args, lone_level_share=True)
    assert old.lone_draw == {1000: False}
    assert fixed.lone_draw == {1000: True}
    if mode:
        assert fixed.lag == {1000: 2} and fixed.rem == 96
    else:
        assert fixed.rem == 98


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize("break_in_flight", [True, False])
def test_hold_depends_on_displaced_lots_at_landing(buy: bool, break_in_flight: bool) -> None:
    near, far, step = ("B", "A", T) if buy else ("A", "B", -T)
    rows = _first_clip(buy, leave_one=break_in_flight)
    if break_in_flight:
        # History still quoted 1000 at decision time. The displaced lots
        # survive when the last real lot cancels before the next child lands.
        rows.append(("C", near, 4, 1000, 1, True, 5.2))
    else:
        # Held at decision time, but flow at a worse price moves all four
        # displaced lots there before the child reaches its limit of 1000.
        rows.extend(
            [
                ("F", near, 3, 1000 - step, 4, False, 5.2),
                ("C", near, 3, 1000 - step, 4, True, 5.2),
            ]
        )
    rows.extend([("A", far, 5, 1000, 4, True, 5.5), ("N", "N", 0, 0, 0, True, 8.0)])
    p = replace(NEVER, slice_lots=4, conserve=2, resid_sure=True, crossadd_credit=0.0)
    args = (_events(rows), T, [(3 * MS, buy, 8)], [p])
    (old,) = run(*args)
    (fixed,) = run(*args, recheck_hold=True)
    assert old.done == break_in_flight
    assert fixed.done != break_in_flight
    if break_in_flight:
        assert (fixed.rest_px, fixed.join_t, fixed.owe) == (1000, 6 * MS, 4)
        assert fixed.src == {"same": 4}
    else:
        assert fixed.lag == {1000 - step: 4}
        assert fixed.src == {"same": 4, "aggr": 4}

    # The lag form deliberately joins the real touch and keeps its old fill rules.
    lag_args = (*args[:3], [replace(p, conserve=1)])
    assert run(*lag_args, recheck_hold=True) == run(*lag_args)


def test_hold_cleared_in_flight_leaves_only_unspent_lots_to_take() -> None:
    stream = _events(
        [
            *_first_clip(True),
            ("A", "A", 5, 1000, 6, True, 5.5),
            ("N", "N", 0, 0, 0, True, 8.0),
        ]
    )
    p = replace(NEVER, slice_lots=4, conserve=2, resid_sure=True, lone_kappa=(1.0,))
    args = (stream, T, [(3 * MS, True, 8)], [p])
    (old,) = run(*args)
    (fixed,) = run(*args, recheck_hold=True)
    # The seller clears all four displaced lots before landing. Only two
    # of its six lots can still trade with the child at 6 ms.
    assert old.lag == fixed.lag == {}
    assert old.rem == 4
    assert fixed.src == {"same": 4, "aggr": 2}
    assert (fixed.rem, fixed.disp, fixed.rest_px) == (2, 2, 1000)


@pytest.mark.parametrize("half_ms,held", [(0.25, False), (0.4, True)])
def test_recheck_hold_decays_to_landing_time_only(half_ms: float, held: bool) -> None:
    # Four lots at 5 ms have decayed to 0.25 or 0.71 at the 6 ms landing.
    # Both still count at 5.5 ms, neither would count at the next event.
    stream = _events(
        [
            *_first_clip(True),
            ("A", "A", 5, 1000, 4, True, 5.5),
            ("N", "N", 0, 0, 0, True, 8.0),
        ]
    )
    p = replace(
        NEVER, slice_lots=4, conserve=2, crossadd_credit=0.0, conserve_half_s=half_ms / 1000
    )
    (o,) = run(stream, T, [(3 * MS, True, 8)], [p], recheck_hold=True)
    assert o.done != held
    if held:
        assert o.owe == pytest.approx(4 * 0.5 ** (1 / half_ms))


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize(
    "mode, signal_ms, done_ms",
    [
        ("or", 4, 5),  # the signal can fire before the stage opens
        ("or", 8, 7),  # a signal miss still allows the stage
        ("and", 4, 11),  # no overlap, so the deadline sweep still runs
        ("and", 8, 9),  # test the active threshold, not the base theta
        ("replace", 8, 9),
    ],
)
def test_stage_race(mode: str, signal_ms: int, done_ms: int, buy: bool) -> None:
    # The staged trigger opens at 6 ms, with 90 lots on our side and 10 opposite.
    # Vary touch size slightly to force a decision every event even on the old path.
    bid, ask = (90, 10) if buy else (10, 90)
    stream = recs(
        [
            ("A", "B", 1, 1000, bid),
            ("A", "A", 2, 1100, ask),
            *(("M", "B", 1, 1000, bid + i % 2) for i in range(1, 11)),
        ]
    )
    staged = replace(
        NEVER, horizon_s=0.008, cross_stages=((0.004, 0.0, 0.8),), race_q=0.5, race_mode=mode
    )
    signal = np.zeros(len(stream))
    signal[signal_ms - 1] = staged.race_q
    other = np.zeros_like(signal)
    probs = (signal, other) if buy else (other, signal)
    args = (stream, T, [(2 * MS, buy, 1)], [staged])
    (old,) = run(*args, race_prob=probs)
    (fixed,) = run(*args, race_prob=probs, stage_race=True)
    assert old.n_ioc == 1 and old.t_done == 7 * MS
    assert fixed.done and fixed.t_done == done_ms * MS
    assert fixed.timed_out == (done_ms == 11)


def test_stage_race_leaves_disabled_signal_and_unstaged_policy_alone() -> None:
    # At 2 ms the stage is open but the imbalance is too small. A zero cutoff
    # disables the hook entirely. Only the ordinary race policy should cross.
    stream = recs([("A", "B", 1, 1000, 10), ("A", "A", 2, 1100, 10), ("N", "N", 0, 0, 0)])
    staged = replace(NEVER, cross_stages=((1800.0, 0.0, 0.9),), race_mode="or")
    ordinary = replace(NEVER, race_q=0.5, race_mode="or")
    probs = (np.ones(len(stream)), np.zeros(len(stream)))
    args = (stream, T, [(2 * MS, True, 1)], [staged, ordinary])
    old = run(*args, race_prob=probs)
    assert not old[0].done and old[1].done
    assert run(*args, race_prob=probs, stage_race=True) == old


def test_every_event_sees_a_one_event_signal_with_or_without_another_policy() -> None:
    # The join lands at 3 ms. Only deep orders change after that. A second policy's
    # timer at 5 ms used to decide whether the first policy saw its one-event pulse.
    stream = recs(
        [
            ("A", "B", 1, 1000, 10),
            ("A", "A", 2, 1100, 10),
            *(("A", "B", i, 900, 1) for i in range(3, 8)),
        ]
    )
    pulse = np.zeros(len(stream))
    pulse[4] = 1.0
    target = replace(NEVER, race_q=0.5)
    timer = replace(NEVER, name="timer", horizon_s=0.003, timer=True)

    def replay(policies: list[Policy], every_event: bool = False) -> VOrder:
        orders = run(
            stream,
            T,
            [(2 * MS, True, 1)],
            policies,
            race_prob=(pulse, np.zeros_like(pulse)),
            every_event=every_event,
            trace=True,
        )
        return orders[policies.index(target)]

    assert not replay([target]).done
    paired = replay([target, timer])
    assert paired.done and paired.t_done == 6 * MS
    assert (
        replay([target], True)
        == replay([target, timer], True)
        == replay([timer, target], True)
        == paired
    )

    # Both events are now in one packet. Coalescing still hides the transient pulse.
    stream["ts_recv"][5] = stream["ts_recv"][4]
    (packet,) = run(
        stream,
        T,
        [(2 * MS, True, 1)],
        [target],
        race_prob=(pulse, np.zeros_like(pulse)),
        every_event=True,
        coalesce=True,
    )
    assert not packet.done
