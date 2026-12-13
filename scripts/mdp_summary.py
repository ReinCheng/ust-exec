"""Backtest table for the mdp set: per contract and size, each policy against B0 (or its stress
twin), and each mdp policy also against B1 (wide_never, same stress): mean cost, cut,
day-clustered t, p95 cost, median and p95 time to fill.

Usage: mdp_summary.py <runs subfolder> [mid|micro]. Costs in thousandths of a bp of DV01 (mbp).
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD, TICK_USD

TARGETS = np.array([1, 2.5, 5, 10, 25, 50])


def bases(pol: str) -> list[str]:
    """B0 under the same stress, and for the mdp policies also B1 (wide_never) under it."""
    pre = next((p for p in ("STRESS_noadv_", "XA50_") if pol.startswith(p)), "")
    out = [pre + "B0"]
    if "mdp" in pol:
        out.append(pre + "wide_never")
    return out


def main(path: str = "mdp/backtest", bench: str = "micro") -> None:
    parts = []
    for f in sorted((REPO / "runs" / path).glob("*.parquet")):
        d = pd.read_parquet(f)
        d["root"] = d["symbol"].str.split(".").str[0]
        parts.append(d)
    d = pd.concat(parts, ignore_index=True)
    col = "cost_vs_micro_ticks" if bench == "micro" else "cost_ticks"
    usd_bp = d["root"].map(TICK_USD) / d["root"].map(DV01_USD)
    d["cost_bp"] = d[col] * usd_bp
    raw = d["size"] * d["root"].map(DV01_USD) / 1000
    d["dv01_k"] = TARGETS[np.abs(raw.to_numpy()[:, None] - TARGETS[None, :]).argmin(axis=1)]
    key = ["day", "t_arr", "is_buy", "size"]
    rows = []
    for (root, k), g in d.groupby(["root", "dv01_k"]):
        w = g.pivot_table(index=key, columns="policy", values="cost_bp")
        for pol, base in [(p, b) for p in w.columns for b in bases(p)]:
            if pol == base or base not in w.columns:
                continue
            pair = w[[pol, base]].dropna()
            diff = pair[base] - pair[pol]
            per_day = diff.groupby(level="day").mean()
            sd = per_day.std(ddof=1)
            gp = g[g.policy == pol]
            rows.append(
                {
                    "root": root,
                    "dv01_k": k,
                    "policy": pol,
                    "vs": base,
                    "cost_mbp": 1000 * pair[pol].mean(),
                    "base_mbp": 1000 * pair[base].mean(),
                    "cut_pct": 100 * diff.mean() / pair[base].mean(),
                    "t_day": per_day.mean() / (sd / np.sqrt(len(per_day))) if sd > 0 else np.nan,
                    "p95_ticks": gp[col].quantile(0.95),
                    "dur_med_s": gp["dur_s"].median(),
                    "dur_p95_s": gp["dur_s"].quantile(0.95),
                    "cross_share": gp["src_aggr"].mean(),
                    "n": len(pair),
                }
            )
    r = pd.DataFrame(rows)
    out = REPO / "research" / path
    out.mkdir(parents=True, exist_ok=True)
    r.round(4).to_csv(out / f"summary_{bench}.csv", index=False)
    pd.set_option("display.width", 250)
    print(r.round(3).to_string(index=False))
    # equal-weight pooled cut per policy (contracts x sizes), day-clustered
    print("\nPooled (equal weight over contract x size):")
    for pol, base in sorted({(p, b) for p in r.policy.unique() for b in bases(p)}):
        if pol == base:
            continue
        cells = []
        for (root, k), g in d.groupby(["root", "dv01_k"]):
            w = g.pivot_table(index=key, columns="policy", values="cost_bp")
            if pol not in w or base not in w:
                continue
            pair = w[[pol, base]].dropna()
            cells.append(
                pd.DataFrame(
                    {
                        "diff": (pair[base] - pair[pol]).groupby(level="day").mean(),
                        "base": pair[base].groupby(level="day").mean(),
                    }
                )
            )
        c = pd.concat(cells).groupby(level=0).mean()
        cut = c["diff"].mean() / c["base"].mean()
        t = c["diff"].mean() / (c["diff"].std(ddof=1) / np.sqrt(len(c)))
        print(f"  {pol:28s} vs {base:24s} cut {100 * cut:6.1f}%  t_day {t:5.2f}  days {len(c)}")


if __name__ == "__main__":
    main(*sys.argv[1:])
