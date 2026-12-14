"""Check analytical gradients of all attention parameters, including missing targets."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from window_attention import evaluate, initialize


def test_masked_attention_derivative() -> None:
    rng = np.random.default_rng(9)
    x = rng.normal(size=(8, 10))
    windows = rng.normal(size=(8, 4, 10))
    targets = rng.integers(0, 2, (8, 4)).astype(float)
    targets[:2, :3] = np.nan
    params = initialize(rng, 10, 10)
    _, grad = evaluate(params, x, windows, targets)
    for param, g in zip(params, grad, strict=True):
        direct = rng.normal(size=param.shape)
        loss = []
        original = param.copy()
        for shift in [-1e-5, 1e-5]:
            param[...] = original + shift * direct
            p = evaluate(params, x, windows)[0]
            loss.append(-np.nanmean(targets * np.log(p) + (1 - targets) * np.log1p(-p)))
        param[...] = original
        np.testing.assert_allclose(np.diff(loss) / 2e-5, (g * direct).sum(), atol=1e-7)
