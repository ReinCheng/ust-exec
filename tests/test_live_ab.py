"""Cost conventions of the live A/B analysis script."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from live_ab_analysis import prepare

T = 1 / 64  # ZN tick


def row(side: str, fill: float, bid_sz: int = 100, ask_sz: int = 100) -> dict[str, object]:
    return {
        "order_id": 1,
        "arm": "B0",
        "date": "2027-01-04",
        "root": "ZN",
        "side": side,
        "qty": 10,
        "arr_bid": 110.0,
        "arr_ask": 110.0 + T,
        "arr_bid_sz": bid_sz,
        "arr_ask_sz": ask_sz,
        "avg_fill_px": fill,
    }


def test_cost_is_half_a_tick_for_a_cross_in_a_balanced_book() -> None:
    d = prepare(pd.DataFrame([row("B", 110.0 + T), row("S", 110.0), row("B", 110.0)]))
    assert list(d["cost_ticks"].round(6)) == [0.5, 0.5, -0.5]


def test_weighted_mid_leans_toward_the_thin_side() -> None:
    # Bid 300 against ask 100: the weighted mid is three quarters of a tick above the bid.
    d = prepare(pd.DataFrame([row("B", 110.0 + T, 300, 100), row("S", 110.0, 300, 100)]))
    assert list(d["cost_ticks"].round(6)) == [0.25, 0.75]
    assert list(d["cost_mid_ticks"].round(6)) == [0.5, 0.5]
    assert list(d["imb_desk"].round(6)) == [
        0.25,
        0.75,
    ]  # far-side share: ask for the buy, bid for the sell
