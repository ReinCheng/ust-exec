"""Check the restricted search against exhaustive enumeration and future perturbations."""

import sys
from itertools import combinations_with_replacement
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from half_cost_dev import fit, forward, predict


def test_equal_shares_cannot_split_and_fit_is_exact() -> None:
    rng = np.random.default_rng(73)
    for _ in range(20):
        s = rng.integers(1, 9, size=20) / 10
        c = rng.normal(size=(len(s), 4))
        a = predict(fit(s, c), s)
        assert all(len(set(a[s == k])) == 1 for k in np.unique(s))
        brute = min(
            sum(c[g].sum(axis=0).min() for g in [s <= x, (x < s) & (s <= y), s > y])
            for x, y in combinations_with_replacement(np.unique(s), 2)
        )
        np.testing.assert_allclose(c[np.arange(len(c)), a].sum(), brute)


def test_forward_never_fits_current_day_or_future_costs() -> None:
    rng = np.random.default_rng(7)
    s = rng.random(100)
    days = np.repeat(np.arange(10), 10)
    c = rng.normal(size=(100, 4))
    a = forward(s, c, days)
    assert (a[days < 5] == -1).all()
    assert (a[days >= 5] >= 0).all()
    c[days >= 7] = 10000 * rng.normal(size=(30, 4))
    s[days > 7] = 0.001
    np.testing.assert_array_equal(a[days <= 7], forward(s, c, days)[days <= 7])
