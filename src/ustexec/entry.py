"""One research decision at parent arrival. The chosen policy owns the entire parent."""

from __future__ import annotations

import numpy as np

HOLD = "hyst180q25s0"
FRESH = "fresh300"


def arrival_share(
    ts_recv_ns: np.ndarray,
    bid_lots: np.ndarray,
    ask_lots: np.ndarray,
    arrival_ns: np.ndarray,
    is_buy: np.ndarray,
) -> np.ndarray:
    """Own share of displayed depth at the last received top, excluding our parent."""
    if not len(ts_recv_ns) or np.any(ts_recv_ns[1:] < ts_recv_ns[:-1]):
        raise ValueError("expected ordered receive times")
    if len(bid_lots) != len(ts_recv_ns) or len(ask_lots) != len(ts_recv_ns):
        raise ValueError("misaligned quote columns")
    idx = np.searchsorted(ts_recv_ns, arrival_ns, side="right") - 1
    if (idx < 0).any():
        raise ValueError("no quote received before arrival")
    bid, ask = bid_lots[idx].astype(float), ask_lots[idx].astype(float)
    if not np.all((bid > 0) & (ask > 0)):
        raise ValueError("two-sided book required")
    return np.asarray(np.where(is_buy, bid, ask) / (bid + ask))


def entry_rule(
    share: np.ndarray, *, hold_thin: bool = False, low: float = 1 / 3, wait: str = FRESH
) -> np.ndarray:
    """Wait for a fresh level on balanced books. Optionally protect a short initial queue.

    The thresholds use the same ratio of smaller to larger queue on both sides.
    """
    if not 0 < low < 0.5 or not np.all((0 < share) & (share < 1)):
        raise ValueError("invalid depth fraction")
    # Compute the upper endpoint directly for the default 2:1 boundary.
    upper = 2 / 3 if low == 1 / 3 else 1 - low
    return np.where(share < low, HOLD if hold_thin else "B1", np.where(share <= upper, wait, "B1"))
