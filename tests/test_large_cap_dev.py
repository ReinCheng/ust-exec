"""Safety and accounting invariants of the offline display study."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from entry_stress import ROOTS, check_day
from large_cap_dev import caps, lots, own_depth


def test_only_current_depth_can_affect_size_diagnostic() -> None:
    ts = np.array([1, 4, 4, 6])
    bid = np.array([10, 11, 12, 13])
    ask = np.array([9, 8, 7, 6])
    t = np.array([3, 4, 4])
    buy = np.array([True, False, True])
    for end in (3, 4):
        d = own_depth(ts[:end], bid[:end], ask[:end], t, buy)
        np.testing.assert_array_equal(d, [10, 7, 12])
    with pytest.raises(ValueError):
        own_depth(ts, bid, ask, t - 3, buy)


def test_cap_worlds_and_day_guard() -> None:
    with pytest.raises(ValueError):
        check_day("20261123")
    for root in ROOTS:
        policies = {p.name: p for p in caps(root)}
        assert len(policies) == 8
        for name, p in policies.items():
            assert p.horizon_s == 300 and p.timer
            assert p.tt_needs_front and p.lone_needs_front
            if name.startswith("prints"):
                assert not p.resid_sure and p.crossadd_credit == 0
            if name.endswith("cap10"):
                assert p.slice_lots == lots(root, 10)
            if "cap5" in name:
                assert p.slice_lots == lots(root, 5)
            assert p.absorb == name.endswith("absorb")


@pytest.mark.parametrize("buy", [True, False])
@pytest.mark.parametrize("parent,available", [(20, 50), (30, 4), (30, 50), (6, 3)])
def test_audit_only_rests_the_unfilled_part_of_a_marketable_child(
    buy: bool, parent: int, available: int
) -> None:
    from large_cap_dev import audited_join

    from ustexec.sim import Policy, Sim, VOrder

    sim = Sim(tick=100, latency_ns=1_000_000)
    sim.book.add(1, buy, 900 if buy else 1100, 30)
    sim.book.add(2, not buy, 1000, available)
    policy = Policy("slice", 1.01, float("inf"), slice_lots=10)
    order = VOrder(policy, buy, parent, 0, rem=parent, pend_px=1000, pend_t=123)
    audited_join(sim, order)
    child = min(10, parent)
    taken = min(child, available)
    assert order.rem == parent - taken
    assert order.disp == child - taken
    assert order.rest_px == (1000 if child > taken else 0)
    assert not order.pend_kind
