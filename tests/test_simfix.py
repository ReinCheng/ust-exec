"""Decision boundaries on hand-built exchange events, one millisecond apart."""

from dataclasses import replace

import numpy as np
import pytest

from tests.test_sim import NEVER, T, recs
from ustexec.sim import Policy, VOrder, run

MS = 1_000_000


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
