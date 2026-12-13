"""Contracts, the desk's private parameters and the named execution rules with their fill worlds.

The desk's parameters (the imbalance threshold and the stop) are private: they are read from
``private/desk_algo.toml`` (git-ignored) or from the file named by ``USTEXEC_DESK_ALGO``, and are
never printed, committed or published.
"""

from __future__ import annotations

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
