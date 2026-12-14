"""One prefix check covers every model input for both sides, including tied receipts."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from execution_features_dev import MS, SECOND, features, outcomes


def tape() -> dict[str, np.ndarray]:
    ts = np.array(
        [
            0,
            59 * SECOND,
            60 * SECOND,
            60 * SECOND,
            60 * SECOND + MS,
            61 * SECOND,
            62 * SECOND,
            63 * SECOND,
            64 * SECOND,
            65 * SECOND,
            66 * SECOND,
            400 * SECOND,
        ]
    )
    bid = np.array([9, 10, 14, 11, 12, 13, 13, 14, 13, 14, 15, 15])
    ask = bid + 1
    ask[5] += 1
    return {
        "ts": ts,
        "bb": bid,
        "ba": ask,
        "qb": bid + 1,
        "qa": bid - 1,
        "tt": ts,
        "tsz": bid,
        "tsd": np.where(bid % 2, 1, -1),
    }


def test_every_input_ignores_future_quotes_and_trades() -> None:
    q = tape()
    t = np.array([60 * SECOND] * 2)
    buy = np.array([True, False])
    x = features(q, t, buy, 1)
    prefix = features({k: v[:4] for k, v in q.items()}, t, buy, 1)
    pd.testing.assert_frame_equal(x, prefix)
    np.testing.assert_allclose(x.share, [12 / 22, 10 / 22])
    np.testing.assert_allclose(x.w250_move_ticks, [1, -1])
    np.testing.assert_allclose(x.w250_trade_imb, [-3 / 26, 3 / 26])
    np.testing.assert_allclose(x.rv60_ticks, np.sqrt(2))
    with pytest.raises(ValueError):
        features(q, t - 1, buy, 1)


def test_labels_start_after_latency_count_only_narrow_moves_and_censor() -> None:
    q = tape()
    t = np.array([60 * SECOND] * 2)
    buy = np.array([True, False])
    y = outcomes(q, t, buy, 1)
    np.testing.assert_array_equal(y.to_numpy(), [[1] * 4, [0] * 4])
    q["ts"][8:] += 301 * SECOND
    y = outcomes(q, t, buy, 1)
    assert y.move5.isna().all() and y.move3.isna().all() and y.move1.notna().all()
    with pytest.raises(ValueError):
        outcomes({k: v[:8] for k, v in q.items()}, t, buy, 1)
