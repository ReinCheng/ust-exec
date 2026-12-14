"""B2, the complete rule: what it sets for a small order, a large one, and by time allowed."""

from __future__ import annotations

from pathlib import Path

import pytest

from ustexec import rules


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[float, float]:
    """A made-up desk file: the real one is private and is not needed by these tests."""
    theta, stop = 0.75, 7.0
    f = tmp_path / "desk_algo.toml"
    f.write_text(f"[b0]\nimbalance_threshold = {theta}\nstop_ticks = {stop}\n")
    monkeypatch.setenv("USTEXEC_DESK_ALGO", str(f))
    return theta, stop


def test_b2_shows_a_small_order_whole(desk: tuple[float, float]) -> None:
    theta, stop = desk
    clip = rules.b2_clip("ZN")
    p = rules.b2("ZN", int(rules.B2_WHOLE * clip), 300.0, "full")
    assert p.name == "B2"
    assert p.slice_lots == 0 and p.pace_s == 0.0  # one child, no pace
    assert (
        p.theta == 1.01 and p.improve_wide
    )  # B1: no imbalance cross, one tick inside a wide spread
    assert p.stop_ticks == stop  # the desk's stop is kept
    assert p.timer and p.horizon_s == 300.0
    # B0's cross comes back for the last 45 s only, lower in the last 20 s and 5 s
    assert p.cross_stages == (
        (45.0, 0.0, theta),
        (20.0, 0.0, theta - 0.1),
        (5.0, 0.0, theta - 0.2),
    )


def test_b2_clips_and_paces_a_large_order(desk: tuple[float, float]) -> None:
    clip = rules.b2_clip("ZF")
    p = rules.b2("ZF", 10 * clip, 600.0, "full")
    assert p.slice_lots == clip
    assert p.pace_s == rules.B2_PACE * 600.0 and p.pace_turn_s == rules.B2_TURN_S
    assert p.cross_stages == rules.b2("ZF", 1, 600.0, "full").cross_stages
    assert rules.b2("ZF", int(rules.B2_WHOLE * clip) + 1, 600.0, "full").slice_lots == clip


def test_b2_clip_is_a_dv01_size(desk: tuple[float, float]) -> None:
    for root in ("ZT", "ZF", "ZN", "ZB", "UB"):
        dv01 = rules.b2_clip(root) * rules.DV01_USD[root]
        assert abs(dv01 - 1000 * rules.B2_CLIP_K) <= rules.DV01_USD[root] / 2
