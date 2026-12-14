"""The entry choice is fixed before any simulated order outcome is observed."""

import numpy as np
import pytest

from ustexec.entry import FRESH, HOLD, arrival_share, entry_rule


def test_arrival_causality_and_mirror() -> None:
    ts = np.array([10, 20, 20, 21])
    bid = np.array([5, 2, 1, 20])
    ask = np.array([5, 1, 9, 1])
    t = np.array([19, 20, 20])
    buy = np.array([True, True, False])
    s = arrival_share(ts, bid, ask, t, buy)
    np.testing.assert_allclose(s, [0.5, 0.1, 0.9])
    np.testing.assert_array_equal(s, arrival_share(ts[:3], bid[:3], ask[:3], t, buy))
    assert entry_rule(s).tolist() == [FRESH, "B1", "B1"]
    assert entry_rule(s, hold_thin=True).tolist() == [FRESH, HOLD, "B1"]


def test_no_backfill_or_unsorted_book() -> None:
    q = np.ones(2)
    for ts in ([10, 11], [8, 7]):
        with pytest.raises(ValueError):
            arrival_share(np.array(ts), q, q, np.array([9]), np.array([True]))


def test_balance_boundaries() -> None:
    assert entry_rule(np.array([1 / 3, 2 / 3])).tolist() == [FRESH, FRESH]
    assert entry_rule(np.array([0.32, 0.67])).tolist() == ["B1", "B1"]
