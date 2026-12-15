"""Clock against tick arrivals: do the strategy's rankings and savings change when parents arrive
when the market is busy? Development days only, exploratory.

The clock cells are the final family of `scripts/playbook.py` in runs/playbook2 (a buy and a sell
at a uniform time in every two-minute slot, 08:00-14:56 New York). The tick cells are the same
family and the same code in runs/playbook_tick/<mode> (`playbook.py run ... <mode>`): every trade
event (`trade`) or every change of the mid (`move`) in the same window equally likely, the pair
arriving just after it; `trade10` adds a uniform 0-10 s delay after the trade. A fourth column,
`reweighted`, needs no new replay: the clock orders weighted by the trade events of their own
two-minute slot (tick sampling at two-minute resolution). Where it agrees with `trade10` and
`trade`, what matters is which minutes get the orders, not the instant after a trade.

  table   [size_k,...] [world,...]   for each cell and time allowed: cost of B0, B1 and B2 and
                                     B2's (and B1's) cut against B0, with the 95% day-bootstrap
                                     interval of B2 - B0, per sampling; the stressed B2 rows
                                     (traded volume conserved) where the cell has them
  mix                                the market state at arrival under each sampling, on the
                                     clock sample's own thresholds (pace = absolute one-second
                                     mid changes over the five minutes before arrival)
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import wide
from regime_table import labels
from ticks import load as load_ticks
from ticks import window_ns

from ustexec.mbo import REPO

CLOCK = REPO / "runs" / "playbook2"
TICKS = REPO / "runs" / "playbook_tick"
MODES = ("trade_mid", "trade", "move", "trade10", "move10")
SLOT_NS = 120_000_000_000


def slot_weights(index: pd.MultiIndex) -> pd.Series:
    """For clock orders: the number of trade events in each order's own two-minute slot."""
    k = index.to_frame(index=False)
    out = np.zeros(len(k))
    for (day, root), g in k.groupby(["day", "root"], sort=False):
        lo, _ = window_ns(str(day))
        t = load_ticks(str(day), str(root), "trade")
        n = np.bincount((t - lo) // SLOT_NS, minlength=210)
        slot = (g["t_arr"].to_numpy() - lo) // SLOT_NS
        out[g.index.to_numpy()] = n[slot]
    return pd.Series(out, index=index)


def wboot(d: pd.Series, w: pd.Series | None = None) -> tuple[float, float, float]:
    """Weighted mean and its 95% interval, whole days resampled (4,000 draws, seed 0)."""
    w = pd.Series(1.0, index=d.index) if w is None else w
    tot = (d * w).groupby(level="day").sum().to_numpy()
    cnt = w.groupby(level="day").sum().to_numpy()
    idx = np.random.default_rng(0).integers(len(tot), size=(4000, len(tot)))
    lo, hi = np.quantile(tot[idx].sum(axis=1) / cnt[idx].sum(axis=1), [0.025, 0.975])
    return float(tot.sum() / cnt.sum()), float(lo), float(hi)


def cell_name(size_k: float, world: str, zt: bool) -> str:
    return f"final_{world}_{size_k:g}k" + ("_ZT" if zt else "")


def samples(name: str) -> list[tuple[str, pd.DataFrame, pd.Series | None]]:
    out: list[tuple[str, pd.DataFrame, pd.Series | None]] = []
    p = CLOCK / f"{name}.parquet"
    if p.is_file():
        w = wide(p)
        out.append(("clock", w, None))
        out.append(("reweighted", w, slot_weights(w.index)))
    for mode in MODES:
        p = TICKS / mode / f"{name}.parquet"
        if p.is_file():
            out.append((mode, wide(p), None))
    return out


def table(sizes: list[float], worlds: list[str]) -> None:
    for zt in (False, True):
        for world in worlds:
            for size in sizes:
                name = cell_name(size, world, zt)
                ss = samples(name)
                if len(ss) < 3:
                    continue
                print(
                    f"\n== {name} ({'ZT' if zt else 'ZN ZF ZB UB'}, {world} world, {size:g}k DV01)"
                )
                print(
                    f"{'allowed':>7s} {'sampling':>10s} {'orders':>7s} {'B0':>7s} {'B1':>7s} {'B2':>7s}"
                    f" {'B1 cut':>6s} {'B2 cut':>6s} {'B2 - B0 [95% by day]':>29s}  stressed B2 cut vs B0"
                )
                allowed = sorted({int(c.split("@")[1]) for c in ss[0][1].columns})
                for d in allowed:
                    for label, w, wt in ss:
                        if f"B2@{d}" not in w:
                            continue
                        b0 = wboot(w[f"B0@{d}"], wt)[0]
                        b1 = wboot(w[f"B1@{d}"], wt)[0]
                        b2 = wboot(w[f"B2@{d}"], wt)[0]
                        m, lo, hi = wboot(w[f"B2@{d}"] - w[f"B0@{d}"], wt)
                        extra = ""
                        for n in ("B2l", "B2v"):
                            if f"{n}@{d}" in w:
                                x = wboot(w[f"{n}@{d}"], wt)[0]
                                extra += f"  {n} {100 * (1 - x / b0):4.0f}%"
                        print(
                            f"{d:6d}s {label:>10s} {len(w):7,d} {b0:7.4f} {b1:7.4f} {b2:7.4f}"
                            f" {100 * (1 - b1 / b0):5.0f}% {100 * (1 - b2 / b0):5.0f}%"
                            f" {m:+8.4f} [{lo:+.4f}, {hi:+.4f}]{extra}"
                        )


def mix() -> None:
    name = cell_name(1.0, "RK", False)
    ss = samples(name)
    frames = {}
    for label, w, wt in ss:
        if wt is not None:
            continue
        k = w.index.to_frame(index=False)
        k = k[k["is_buy"]].drop_duplicates(["root", "day", "t_arr"]).reset_index(drop=True)
        frames[label] = labels(k[["root", "day", "t_arr", "is_buy"]])
    clock = frames["clock"]
    th = clock.groupby("root")["pace5"].quantile([0.6, 0.9]).unstack()
    print(
        "Market state at arrival (1k cell, ZN ZF ZB UB, development days); pace thresholds are the"
    )
    print("clock sample's 60th and 90th percentiles per contract, so the clock reads 60 / 30 / 10.")
    print(
        f"{'sampling':>10s} {'calm':>6s} {'active':>7s} {'fast':>6s} {'release window':>15s} {'08-10 h':>8s} {'13-14 h':>8s}"
    )
    for label, lab in frames.items():
        if label == "reweighted":
            continue
        lo = lab["root"].map(th[0.6])
        hi = lab["root"].map(th[0.9])
        p = lab["pace5"]
        shares = [(p <= lo).mean(), ((p > lo) & (p <= hi)).mean(), (p > hi).mean()]
        print(
            f"{label:>10s} {shares[0]:6.1%} {shares[1]:7.1%} {shares[2]:6.1%} {lab['window'].mean():15.1%}"
            f" {(lab['hour'] < 10).mean():8.1%} {(lab['hour'] >= 13).mean():8.1%}"
        )


def main(argv: list[str]) -> int:
    if argv and argv[0] == "table":
        sizes = [float(x) for x in argv[1].split(",")] if len(argv) > 1 else [1, 5, 10, 25, 50]
        worlds = argv[2].split(",") if len(argv) > 2 else ["RK", "R0", "full", "PR"]
        table(sizes, worlds)
        return 0
    if argv and argv[0] == "mix":
        mix()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
