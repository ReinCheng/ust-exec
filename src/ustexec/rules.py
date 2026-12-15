"""Contracts, the desk's private parameters and the named execution rules with their fill worlds.

The desk's parameters (the imbalance threshold and the stop) are private: they are read from
``private/desk_algo.toml`` (git-ignored) or from the file named by ``USTEXEC_DESK_ALGO``, and are
never printed, committed or published.
"""

from __future__ import annotations

import dataclasses
import os
import tomllib
from functools import cache
from pathlib import Path
from typing import Any

import pandas as pd

from ustexec.mbo import REPO
from ustexec.sim import Policy

# Tick size in Databento fixed-point price units (1e-9).
TICK = {
    "ZT": 3_906_250,
    "ZF": 7_812_500,
    "ZN": 15_625_000,
    "TN": 15_625_000,
    "ZB": 31_250_000,
    "UB": 31_250_000,
}
# Front-contract futures DV01, USD per contract per bp (CTD / conversion factor, median 2026-10-29..12-11,
# from ust-alpha's basis pipeline). Used to turn DV01 targets into contracts.
DV01_USD = {"ZT": 36.2, "ZF": 41.0, "ZN": 61.6, "TN": 82.7, "ZB": 127.7, "UB": 162.2}
TICK_USD = {"ZT": 7.8125, "ZF": 7.8125, "ZN": 15.625, "TN": 15.625, "ZB": 31.25, "UB": 31.25}
# CME: ZT outrights match with the K algorithm, 40% FIFO / 60% pro rata.
PRORATA = {"ZT": 0.6}


def desk_b0() -> tuple[float, float]:
    """The desk's rule B0: (own-side share of the touch at which it crosses, stop in ticks).

    PRIVATE: from ``private/desk_algo.toml`` (git-ignored); ``USTEXEC_DESK_ALGO`` points at the file
    from another checkout (a worktree has no ``private/`` folder).
    """
    path = Path(os.environ.get("USTEXEC_DESK_ALGO") or REPO / "private" / "desk_algo.toml")
    b0 = tomllib.loads(path.read_text())["b0"]
    return float(b0["imbalance_threshold"]), float(b0["stop_ticks"])


@cache
def kappa_table(root: str) -> tuple[float, ...]:
    """Calibrated chance that a lone level breaks, by bin of our share I (scripts/depletion_curve.py):
    the share of real one-tick states in which the near level cleared first with its last lots executed."""
    r = pd.read_csv(REPO / "research" / "verify" / "depletion_curve.csv")
    r = r[r["root"] == root]
    g = r.assign(w=r["p_exec"].fillna(0) * r["n"]).groupby("bin")[["w", "n"]].sum()
    return tuple((g["w"] / g["n"]).tolist())


# The named rules. B1 = "wide_never" and B1 + follow = "follow_t" in scripts/replay_b0.py.
RULES = {
    "B0": "the desk's rule: rest at the touch, cross when the book leans against the order, stop",
    "B1": "never cross on imbalance; rest one tick inside a spread of two ticks or more; same stop",
    "B0+follow": "B0, and re-join the touch after 200 ms alone at a price better than its side",
    "B1+follow": "B1, and re-join the touch after 200 ms alone at a price better than its side",
    "B2": "B1 in clips, paced to the time allowed, crossing only near the deadline (see b2)",
    "B0C": "B0 showing at most 10k of DV01 at a time (see b0c): the cautious large-order mode",
}

# Fill-rule worlds: how a resting order that is alone at its price gets filled (scripts/replay_b0.py).
WORLDS = {
    "RK": "aggressor remainders certain, passive adds by the calibrated curve (central)",
    "R0": "aggressor remainders only (lower bound for a rule that stays)",
    "full": "every order that arrives at our lone price fills us (upper bound for resting)",
    "noadv": "full credit, but cancels ahead of us do not move us up",
    "ADV": "remainders certain; a passive add fills us only when the next move is against us",
}


def world_kw(world: str, root: str) -> dict[str, Any]:
    """Policy settings of one fill-rule world."""
    if world == "RK":
        return {"lone_kappa": kappa_table(root), "resid_sure": True}
    if world == "R0":
        return {"crossadd_credit": 0.0, "resid_sure": True}
    if world == "full":
        return {}
    if world == "noadv":
        return {"cancel_advances": False}
    if world == "ADV":
        return {"resid_sure": True, "lone_adverse": True}
    msg = f"unknown world {world!r}; have {sorted(WORLDS)}"
    raise ValueError(msg)


def rule(name: str, root: str, world: str = "RK") -> Policy:
    """One of RULES as a simulator policy in one fill-rule world. The policy keeps the name."""
    theta, stop = desk_b0()
    kw: dict[str, Any]
    if name == "B0":
        kw = {"theta": theta}
    elif name == "B1":
        kw = {"theta": 1.01, "improve_wide": True}
    elif name == "B0+follow":
        kw = {"theta": theta, "follow_ms": 200.0, "follow_alone": True}
    elif name == "B1+follow":
        kw = {"theta": 1.01, "improve_wide": True, "follow_ms": 200.0, "follow_alone": True}
    else:
        msg = f"unknown rule {name!r}; have {sorted(RULES)}"
        raise ValueError(msg)
    return Policy(name, stop_ticks=stop, **kw, **world_kw(world, root))


# B2: one rule for every order size and every time allowed (research/STRATEGY_2026-12-14.md).
# The constants are development-day choices. The gain of the clips depends on how the replay
# treats the real orders that our own fills displaced (three reviews, 2026-12-14): see the note.
B2_CLIP_K = 5.0  # shown at one time: at most this much DV01, in USD 1,000
# T5 variant, frozen at 5% of the development median touch (research/CLIP_2026-12-14.md).
T5_CLIP = {"ZN": 84, "ZF": 46, "ZB": 29, "UB": 21}
B2_WHOLE = 1.5  # an order of at most this many clips is shown whole
B2_CLIP_MIN_S = 45.0  # ... and so is any order with this much time or less (it may cross at once)
# A larger order clips only with this much time or more. Between B2_CLIP_MIN_S and this it is
# worked by the desk's rule (B0): with traded volume conserved, clips saved nothing there in the
# central fill world and cost more than B0 in the harsh one (STRATEGY_2026-12-14.md, 5.3).
B2_CLIP_FROM_S = 300.0
B2_PACE = 0.8  # a clipped order aims to be done after this share of the time allowed
B2_TURN_S = 20.0  # one turn of the pace: about the time one clip takes
# A variant, not part of B2 (B2w in scripts/playbook.py): decide the next clip this long after the
# last one filled. Cheaper with 15 minutes or more in the kind and central fill worlds, dearer
# with 5 minutes and in the harsh world (research/STRATEGY_2026-12-14.md, section 5.4).
B2_RELOAD_MS = 5.0
B2_STAGES = ((45.0, 0.0), (20.0, -0.1), (5.0, -0.2))  # seconds left: B0's threshold plus this
B0C_CLIP_K = 10.0  # B0C: B0 showing at most this much DV01 at a time (tested, not recommended)


def b2_clip(root: str) -> int:
    """Lots of one B2 clip."""
    return max(1, round(B2_CLIP_K * 1000 / DV01_USD[root]))


def b2(
    root: str, lots: int, allowed_s: float, world: str = "RK", *, clip_lots: int | None = None
) -> Policy:
    """B2 for an order of ``lots`` contracts that may take ``allowed_s`` seconds.

    B1 (rest at the touch, one tick inside a spread of two ticks or more, follow the touch at
    once, never cross on imbalance, the desk's stop) with these additions:
    - crossing by time left: B0's imbalance cross is switched on for the last 45 s only, with a
      lower threshold in the last 20 s and the last 5 s; what is left at the deadline is swept;
    - clips: an order larger than B2_WHOLE clips that has B2_CLIP_FROM_S seconds or more shows
      one clip at a time. ``clip_lots`` overrides only the displayed clip. Eligibility always
      uses the standard 5k clip. Each new child joins the touch after the last one fills.
    - pace: the clip grows to the remainder divided by the turns left when the order falls behind
      an even pace that ends at B2_PACE of the time allowed; a child placed after that time shows
      everything.
    Such an order with more than B2_CLIP_MIN_S and less than B2_CLIP_FROM_S seconds is worked by
    the desk's rule (B0) as it is.
    """
    clip = b2_clip(root)
    large = lots > B2_WHOLE * clip
    if large and B2_CLIP_MIN_S < allowed_s < B2_CLIP_FROM_S:
        return dataclasses.replace(
            rule("B0", root, world), name="B2", timer=True, horizon_s=float(allowed_s)
        )
    theta, _ = desk_b0()
    changes: dict[str, Any] = {
        "name": "B2",
        "timer": True,
        "horizon_s": float(allowed_s),
        "cross_stages": tuple((left, 0.0, theta + add) for left, add in B2_STAGES),
    }
    if large and allowed_s >= B2_CLIP_FROM_S:
        if clip_lots is not None:
            if clip_lots <= 0:
                raise ValueError("clip_lots must be positive")
            clip = clip_lots
        changes |= {
            "slice_lots": clip,
            "pace_s": B2_PACE * float(allowed_s),
            "pace_turn_s": B2_TURN_S,
        }
    return dataclasses.replace(rule("B1", root, world), **changes)


def b0c(root: str, lots: int, allowed_s: float, world: str = "RK") -> Policy:
    """B0C: the desk's own rule (B0, with its imbalance cross and its stop), showing at most
    B0C_CLIP_K of DV01 at a time. An order of at most B2_WHOLE such clips, or with B2_CLIP_MIN_S
    seconds or less, is plain B0. The cross takes everything that is left, shown or not. Tested as
    a cautious mode for large orders and NOT recommended: with traded volume conserved it is B0
    within about 5% either way (STRATEGY_2026-12-14.md, 5.7)."""
    changes: dict[str, Any] = {"name": "B0C", "timer": True, "horizon_s": float(allowed_s)}
    clip = max(1, round(B0C_CLIP_K * 1000 / DV01_USD[root]))
    if lots > B2_WHOLE * clip and allowed_s > B2_CLIP_MIN_S:
        changes["slice_lots"] = clip
    return dataclasses.replace(rule("B0", root, world), **changes)
