"""One trainable attention head pooling four causal lookbacks, with four binary tasks.

Only the current state queries the history. This is a small attention network, not a
replication of a full sequence Transformer. Use masked cross-entropy for censored labels.
"""

from __future__ import annotations

import numpy as np


def initialize(rng: np.random.Generator, static: int, token: int) -> list[np.ndarray]:
    def weight(a: int, b: int) -> np.ndarray:
        return rng.normal(scale=1 / np.sqrt(a), size=(a, b))

    return [
        weight(static, 8),
        weight(token, 8),
        weight(token, 8),
        weight(static + 8, 16),
        np.zeros(16),
        weight(16, 4),
        np.zeros(4),
    ]


def evaluate(
    params: list[np.ndarray],
    state: np.ndarray,
    windows: np.ndarray,
    targets: np.ndarray | None = None,
) -> tuple[np.ndarray, list[np.ndarray]]:
    wq, wk, wv, wh, bh, wo, bo = params
    q = state @ wq
    k = windows @ wk
    v = windows @ wv
    scores = (k * q[:, None, :]).sum(axis=2) / np.sqrt(8.0)
    a = np.exp(scores - scores.max(axis=1, keepdims=True))
    a /= a.sum(axis=1, keepdims=True)
    context = (a[:, :, None] * v).sum(axis=1)
    joined = np.column_stack([state, context])
    h = np.tanh(joined @ wh + bh)
    p = 1 / (1 + np.exp(-(h @ wo + bo)))
    if targets is None:
        return p, []
    dz = np.nan_to_num(p - targets) / np.isfinite(targets).sum()
    dh = (dz @ wo.T) * (1 - h * h)
    dc = (dh @ wh.T)[:, -8:]
    dv = dc[:, None, :] * a[:, :, None]
    ds = a * ((v - context[:, None, :]) * dc[:, None, :]).sum(axis=2) / np.sqrt(8.0)
    dq = (ds[:, :, None] * k).sum(axis=1)
    dk = ds[:, :, None] * q[:, None, :]
    flat = windows.reshape(-1, windows.shape[-1])
    return p, [
        state.T @ dq,
        flat.T @ dk.reshape(-1, 8),
        flat.T @ dv.reshape(-1, 8),
        joined.T @ dh,
        dh.sum(axis=0),
        h.T @ dz,
        dz.sum(axis=0),
    ]


def forecast(x: np.ndarray, y: np.ndarray, test: np.ndarray) -> np.ndarray:
    """Columns are six state features, four blocks of six, then four contract indicators."""

    def split(data: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        tokens = data[:, 6:30].reshape(-1, 4, 6)
        pos = np.broadcast_to(np.eye(4), (len(data), 4, 4))
        return np.column_stack([data[:, :6], data[:, 30:]]), np.concatenate([tokens, pos], axis=2)

    state, w = split(x)
    rng = np.random.default_rng(42)
    params = initialize(rng, state.shape[1], w.shape[2])
    m = [np.zeros_like(p) for p in params]
    v = [np.zeros_like(p) for p in params]
    step = 0
    for _ in range(10):
        order = rng.permutation(len(y))
        for start in range(0, len(y), 512):
            batch = order[start : start + 512]
            _, grads = evaluate(params, state[batch], w[batch], y[batch])
            step += 1
            for j, g in enumerate(grads):
                m[j] = 0.9 * m[j] + 0.1 * g
                v[j] = 0.999 * v[j] + 0.001 * g * g
                params[j] -= (
                    0.004 * (m[j] / (1 - 0.9**step)) / (np.sqrt(v[j] / (1 - 0.999**step)) + 1e-8)
                )
    return evaluate(params, *split(test))[0]
