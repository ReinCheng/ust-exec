"""B2, the complete rule: what it sets for a small order, a large one, and by time allowed."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ustexec import rules
from ustexec.lifetime import lots_for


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
    assert p.slice_lots == clip and p.reload_ms == 0.0
    assert p.pace_s == rules.B2_PACE * 600.0 and p.pace_turn_s == rules.B2_TURN_S
    assert p.cross_stages == rules.b2("ZF", 1, 600.0, "full").cross_stages
    assert rules.b2("ZF", int(rules.B2_WHOLE * clip) + 1, 600.0, "full").slice_lots == clip
    assert rules.b2("ZF", 10 * clip, rules.B2_CLIP_FROM_S, "full").slice_lots == clip
    # with the crossing window open from the start there is nothing to hide: one child
    short = rules.b2("ZF", 10 * clip, rules.B2_CLIP_MIN_S, "full")
    assert short.slice_lots == 0 and short.pace_s == 0.0 and short.cross_stages == p.cross_stages


@pytest.mark.parametrize("root,clip", [("ZN", 84), ("ZF", 46), ("ZB", 29), ("UB", 21)])
@pytest.mark.parametrize("size_k", [5, 10, 50])
@pytest.mark.parametrize("allowed_s", [30, 60, 120, 300, 1800])
def test_b2_clip_override_keeps_the_original_gate(
    desk: tuple[float, float], root: str, clip: int, size_k: int, allowed_s: int
) -> None:
    lots = lots_for(root, size_k)
    base = rules.b2(root, lots, allowed_s)
    assert rules.b2(root, lots, allowed_s, clip_lots=None) == base
    assert rules.T5_CLIP[root] == clip
    variant = rules.b2(root, lots, allowed_s, clip_lots=rules.T5_CLIP[root])
    if size_k > 7.5 and allowed_s >= 300:
        assert base.slice_lots == rules.b2_clip(root)
        assert variant == replace(base, slice_lots=clip)
    else:
        assert base.slice_lots == 0
        assert variant == base


def test_b2_clip_override_at_the_lot_boundary(desk: tuple[float, float]) -> None:
    # ZN's override is larger, ZF's smaller. Neither can move the first clipped lot.
    for root in ("ZN", "ZF"):
        last_whole = int(rules.B2_WHOLE * rules.b2_clip(root))
        clip = rules.T5_CLIP[root]
        assert rules.b2(root, last_whole, 300, clip_lots=clip).slice_lots == 0
        assert rules.b2(root, last_whole + 1, 300, clip_lots=clip).slice_lots == clip
        with pytest.raises(ValueError, match="clip_lots"):
            rules.b2(root, last_whole + 1, 300, clip_lots=0)


def test_b2_is_the_desk_rule_for_a_large_order_with_a_few_minutes(
    desk: tuple[float, float],
) -> None:
    clip = rules.b2_clip("ZN")
    for allowed in (rules.B2_CLIP_MIN_S + 1, 120.0, rules.B2_CLIP_FROM_S - 1):
        p = rules.b2("ZN", 10 * clip, allowed, "RK")
        b0 = replace(rules.rule("B0", "ZN", "RK"), timer=True, horizon_s=allowed)
        assert p.name == "B2" and replace(p, name="B0") == b0
    # a small order with the same time is B2 proper
    assert rules.b2("ZN", clip, 120.0, "RK").theta == 1.01


def test_b0c_is_the_desk_rule_with_a_display_cap(desk: tuple[float, float]) -> None:
    theta, stop = desk
    cap = round(rules.B0C_CLIP_K * 1000 / rules.DV01_USD["ZN"])
    p = rules.b0c("ZN", 5 * cap, 300.0, "full")
    assert (p.name, p.theta, p.stop_ticks, p.slice_lots) == ("B0C", theta, stop, cap)
    assert not p.improve_wide and p.cross_stages == () and p.pace_s == 0.0
    assert rules.b0c("ZN", int(rules.B2_WHOLE * cap), 300.0, "full").slice_lots == 0  # plain B0
    assert rules.b0c("ZN", 5 * cap, rules.B2_CLIP_MIN_S, "full").slice_lots == 0  # no time: B0


def test_b2_clip_is_a_dv01_size(desk: tuple[float, float]) -> None:
    for root in ("ZT", "ZF", "ZN", "ZB", "UB"):
        dv01 = rules.b2_clip(root) * rules.DV01_USD[root]
        assert abs(dv01 - 1000 * rules.B2_CLIP_K) <= rules.DV01_USD[root] / 2
