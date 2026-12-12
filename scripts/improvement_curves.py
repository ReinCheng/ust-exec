"""Cost vs order DV01 for every tested rule, and the saving against B0 (paired, by day)."""

from __future__ import annotations

import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD, TICK_USD

ROOTS = ["ZT", "ZF", "ZN", "ZB", "UB"]


def load(wave: str, root: str) -> pd.DataFrame:
    d = pd.read_parquet(REPO / "runs" / wave / f"dev_{root}.parquet")
    d["root"] = root
    raw = d["size"] * DV01_USD[root] / 1000
    targets = np.array([1, 2.5, 5, 10, 25, 50])
    d["dv01_k"] = targets[np.abs(raw.to_numpy()[:, None] - targets[None, :]).argmin(axis=1)]
    d["cost_bp"] = d["cost_ticks"] * TICK_USD[root] / DV01_USD[root]
    d["cost_usd"] = d["cost_ticks"] * TICK_USD[root] * d["size"]
    return d


def paired(d: pd.DataFrame) -> pd.DataFrame:
    key = ["day", "t_arr", "is_buy", "size"]
    rows = []
    for (root, k), g in d.groupby(["root", "dv01_k"]):
        w = g.pivot_table(index=key, columns="policy", values="cost_bp").dropna()
        for pol in w.columns:
            diff = w["B0"] - w[pol]
            per_day = diff.groupby(level="day").mean()
            sd = per_day.std(ddof=1)
            rows.append(
                {
                    "root": root,
                    "dv01_k": k,
                    "policy": pol,
                    "cost_bp": w[pol].mean(),
                    "b0_bp": w["B0"].mean(),
                    "saving_bp": diff.mean(),
                    "saving_pct": 100 * diff.mean() / w["B0"].mean(),
                    "t_day": per_day.mean() / (sd / np.sqrt(len(per_day))) if sd > 0 else np.nan,
                    "days_better": (per_day > 0).mean(),
                    "usd_per_order": (w[pol] * k * 1000).mean(),
                }
            )
    return pd.DataFrame(rows)


def main(wave: str = "wave1") -> None:
    d = pd.concat([load(wave, r) for r in ROOTS], ignore_index=True)
    s = paired(d)
    out = REPO / "research" / wave
    out.mkdir(parents=True, exist_ok=True)
    s.round(5).to_csv(out / "improvements.csv", index=False)
    # average over sizes (equal weight per size bucket) per contract
    avg = s.groupby(["policy", "root"])[["saving_pct", "cost_bp", "b0_bp"]].mean().unstack("root")
    pct = avg["saving_pct"].round(1)
    pct["mean"] = pct.mean(axis=1).round(1)
    pd.set_option("display.width", 220)
    print("Average % cut vs B0 across the six sizes (positive = cheaper):")
    print(pct.sort_values("mean", ascending=False).to_string())
    # figure: one panel per contract, % cut vs DV01 for the main rules
    keep = [
        p for p in pct.sort_values("mean", ascending=False).index if p not in ("B0", "cross_now")
    ][:8]
    fig, axes = plt.subplots(1, 5, figsize=(18, 3.8), sharey=True)
    for ax, root in zip(axes, ROOTS, strict=True):
        g = s[s.root == root]
        for pol in keep:
            h = g[g.policy == pol].sort_values("dv01_k")
            ls = "--" if pol.startswith("ORACLE") else "-"
            ax.plot(h.dv01_k, h.saving_pct, ls, marker="o", ms=3, lw=1.5, label=pol)
        ax.axhline(0, color="#888", lw=0.8)
        ax.axhline(50, color="#c33", lw=0.8, ls=":")
        ax.set_xscale("log")
        ax.set_xticks([1, 2.5, 5, 10, 25, 50], ["1k", "2.5k", "5k", "10k", "25k", "50k"])
        ax.set_title(root)
        ax.grid(alpha=0.2)
    axes[0].set_ylabel("% cut in cost vs B0")
    axes[-1].legend(fontsize=7, frameon=False, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    fig.suptitle(
        f"{wave}: cost saving vs B0 by order DV01 (17 development days, 1 ms, before fees)",
        fontsize=10,
    )
    fig.tight_layout()
    fig.savefig(out / "improvement_curves.png", dpi=140)


if __name__ == "__main__":
    main(*sys.argv[1:])
