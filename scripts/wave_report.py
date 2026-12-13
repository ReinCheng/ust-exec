"""Per contract x size: cost, saving vs B0 (paired by day), tails, duration, and stress twins
(each stressed rule against B0 under the same stress)."""

from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD, TICK_USD

ROOTS = ["ZT", "ZF", "ZN", "ZB", "UB"]
TARGETS = np.array([1, 2.5, 5, 10, 25, 50])


def load(path: str) -> pd.DataFrame:
    parts = []
    for r in ROOTS:
        for f in sorted((REPO / "runs" / path).glob(f"*_{r}.parquet")):
            d = pd.read_parquet(f)
            d["root"] = r
            raw = d["size"] * DV01_USD[r] / 1000
            d["dv01_k"] = TARGETS[np.abs(raw.to_numpy()[:, None] - TARGETS[None, :]).argmin(axis=1)]
            # Primary benchmark (owner, 2026-12-12): the arrival top-of-book weighted mid
            # (bid x ask size + ask x bid size) / (bid size + ask size). Set USTEXEC_BENCH=mid for the mid.
            col = (
                "cost_ticks" if os.environ.get("USTEXEC_BENCH") == "mid" else "cost_vs_micro_ticks"
            )
            d["cost_bp"] = d[col] * TICK_USD[r] / DV01_USD[r]
            d["file"] = f.stem
            parts.append(d)
    return pd.concat(parts, ignore_index=True)


def twin_base(policy: str) -> str:
    if policy.startswith("STRESS_noadv_"):
        return "STRESS_noadv_B0"
    if policy.startswith("STRESS_h50_"):
        return "STRESS_h50_B0"
    if policy.startswith("STRESS_noxadd_"):
        return "STRESS_noxadd_B0"
    if policy.startswith("XA50_"):
        return "XA50_B0"
    if policy.startswith("K_"):
        return "K_B0"
    return "B0"  # absorb and ttf leave B0 unchanged


def report(d: pd.DataFrame) -> pd.DataFrame:
    key = ["day", "t_arr", "is_buy", "size"]
    rows = []
    for (root, k, f), g in d.groupby(["root", "dv01_k", "file"]):
        w = g.pivot_table(index=key, columns="policy", values="cost_bp")
        for pol in w.columns:
            base = twin_base(pol)
            if base not in w.columns or base == pol:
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
                    "set": f.split("_")[0],
                    "policy": pol,
                    "vs": base,
                    "cost_mbp": 1000 * pair[pol].mean(),
                    "base_mbp": 1000 * pair[base].mean(),
                    "cut_pct": 100 * diff.mean() / pair[base].mean(),
                    "t_day": per_day.mean() / (sd / np.sqrt(len(per_day))) if sd > 0 else np.nan,
                    "days_better": (per_day > 0).mean(),
                    "p95_ticks": gp["cost_ticks"].quantile(0.95),
                    "stop_rate": gp["stopped"].mean(),
                    "dur_med_s": gp["dur_s"].median(),
                    "dur_p90_s": gp["dur_s"].quantile(0.9),
                    "n": len(pair),
                }
            )
    return pd.DataFrame(rows)


def main(path: str = "wave6") -> None:
    d = load(path)
    r = report(d)
    out = REPO / "research" / path
    out.mkdir(parents=True, exist_ok=True)
    r.round(4).to_csv(out / "report.csv", index=False)
    pd.set_option("display.width", 250)
    piv = r.pivot_table(
        index=["set", "policy"], columns=["dv01_k"], values="cut_pct", aggfunc="mean"
    ).round(1)
    print("Cut vs twin B0, % (mean over contracts):")
    print(piv.to_string())
    print("\nBy contract (mean over sizes in the set):")
    print(
        r.pivot_table(index=["set", "policy"], columns="root", values="cut_pct", aggfunc="mean")
        .round(1)
        .to_string()
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
