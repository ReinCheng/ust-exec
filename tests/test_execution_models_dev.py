"""Causality across folds, evaluation variants, and forecast-to-policy training."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from entry_stress import DAYS
from execution_features_dev import TARGETS
from execution_models_dev import design, probabilities, route, split, standard


def test_training_never_includes_evaluation_dates_and_scales_do_not_leak() -> None:
    days = np.array(DAYS)
    assert len(days) == 17
    for start in (2, 5, 9, 13):
        tr, te = split(days, start)
        assert max(days[tr]) < min(days[te])
    with pytest.raises(ValueError):
        split(np.append(days, "20261123"), 5)
    x = np.arange(40, dtype=float).reshape(-1, 2)
    y = x.copy()
    y[-1] = 10000
    a, b = standard(x, x)
    c, d = standard(x, y)
    np.testing.assert_array_equal(a, c)
    np.testing.assert_array_equal(b[:-1], d[:-1])
    with pytest.raises(KeyError):
        design(pd.DataFrame({"share": [0.5], "cost_ticks": [0]}))


def test_forecasts_and_routes_ignore_same_block_outcomes_and_stress_labels() -> None:
    rng = np.random.default_rng(3)
    n = len(DAYS) * 16
    d = pd.DataFrame({"day": np.repeat(DAYS, 16), "sample": np.tile(["main", "prints"], n // 2)})
    d[list(TARGETS)] = rng.integers(0, 2, (n, 4))
    x = rng.normal(size=(n, 34))
    x[:, 0] = rng.uniform(0.1, 0.9, n)
    costs = rng.normal(size=(n, 3))
    p = probabilities(d, x)
    rules = route(d, x, p, costs)
    past = (d.day < DAYS[9]).to_numpy()
    change = (d.day >= DAYS[5]) | (d["sample"] == "prints")
    d.loc[change, list(TARGETS)] = 1 - d.loc[change, list(TARGETS)]
    costs[change] = rng.normal(size=(change.sum(), 3)) * 100
    x[~past, 1:] *= 30
    new = probabilities(d, x)
    alt = route(d, x, new, costs)
    for k in p:
        np.testing.assert_allclose(new[k][past], p[k][past], equal_nan=True)
    for k in rules:
        np.testing.assert_array_equal(alt[k][past], rules[k][past])
        if k.startswith("nohold-"):
            assert not (rules[k] == 2).any()
