"""Per-order regression against main with synthetic inputs.

One row per arrival. B0, B1 and B2 were frozen at ab7ba6a (sim.py f968553).
Replaying all four at 34e0535 (sim.py 0362cfa) matched every original digest
and supplied the B2v column. The test never generates its own expectations.
Neither market records nor desk inputs are part of the fixtures.
"""

from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from itertools import batched
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from ustexec import rules
from ustexec.lifetime import lots_for
from ustexec.mbo import cache_dir, event_cache_dir
from ustexec.sim import VOrder, run

GOLDEN = Path(__file__).with_name("simfix_main.sha256")
B2V_GOLDEN = Path(__file__).with_name("simfix_b2v_main.sha256")


def _replay() -> list[VOrder]:
    # First wave1 development day. A cache miss must never trigger a cache build.
    root = "UB"
    path = next(cache_dir().glob("20261029_UB.v.0_*.npy"), None)
    if path is None or not (event_cache_dir() / path.name).is_file():
        pytest.skip("requires the 20261029 UB record and exchange-time caches")
    recs = np.load(path, mmap_mode="r")
    clock = np.load(event_cache_dir() / path.name, mmap_mode="r")
    start_s = int(datetime(2026, 10, 29, 12, 0, 17, tzinfo=UTC).timestamp())
    lots = lots_for(root, 50)
    arrivals = [
        ((start_s + 180 * i) * 10**9, buy, lots) for i in range(136) for buy in (False, True)
    ]
    # Fixed synthetic inputs from test_rules, independent of the runner's parameter file.
    with patch.object(rules, "desk_b0", return_value=(0.75, 7.0)):
        b2 = rules.b2(root, lots, 1800)
        policies = [
            rules.rule("B0", root),
            rules.rule("B1", root),
            b2,
            replace(b2, name="B2v", conserve=2),
        ]
    return run(
        recs,
        rules.TICK[root],
        arrivals,
        policies,
        latency_ns=1_000_000,
        ts_event=clock,
        wake_exact=True,
        skip_aggr_fills=True,
        trace=True,
    )


def _digest(o: VOrder) -> str:
    # Float repr round-trips exactly. Include the complete decision, action and fill
    # trace so a changed queue or fill path cannot hide behind the same final cost.
    result = (
        o.policy.name,
        o.t_arr,
        o.is_buy,
        o.total,
        o.started,
        o.rem,
        o.t_done,
        o.mid0,
        o.micro0,
        o.cash,
        o.passive_qty,
        sorted(o.src.items()),
        o.stopped,
        o.timed_out,
        o.n_join,
        o.n_ioc,
        o.n_miss,
        o.n_moves,
        o.n_follow,
        o.ahead0,
        o.level0,
        o.reuse,
        o.tr,
    )
    return sha256(repr(result).encode()).hexdigest()


def test_default_replay_matches_main_per_order() -> None:
    expected = GOLDEN.read_text().splitlines()
    b2v = B2V_GOLDEN.read_text().splitlines()
    orders = _replay()
    assert len(orders) == 272 * 4
    for i, (row, old, conserved) in enumerate(zip(batched(orders, 4), expected, b2v, strict=True)):
        for order, digest in zip(row, [*old.split(), conserved], strict=True):
            assert _digest(order) == digest, f"arrival {i}, {order.policy.name}"
