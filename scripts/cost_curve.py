"""B0 execution-cost curve by order size (USD DV01), in ticks, bp of yield and USD per order."""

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
NAMES = {"ZT": "ZT (TU)", "ZF": "ZF (FV)", "ZN": "ZN (TY)", "ZB": "ZB (US)", "UB": "UB (WN)"}
COLORS = {"ZT": "#2a6fb0", "ZF": "#3a9e6f", "ZN": "#c9562c", "ZB": "#8a5bb5", "UB": "#b08a2a"}


def load(root: str) -> pd.DataFrame:
    d = pd.read_parquet(REPO / "runs" / "curve" / f"{root}_lat1ms.parquet")
    d["root"] = root
    d["dv01_usd"] = d["size"] * DV01_USD[root]
    d["dv01_k"] = (d["dv01_usd"] / 1000).round(1)
    d["cost_usd"] = d["cost_ticks"] * TICK_USD[root] * d["size"]
    d["cost_bp"] = d["cost_usd"] / d["dv01_usd"]
    return d


def summary(d: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (root, k, pol), g in d.groupby(["root", "dv01_k", "policy"]):
        per_day = g.groupby("day")["cost_bp"].mean()
        rows.append(
            {
                "root": root,
                "dv01_k": k,
                "contracts": int(g["size"].iloc[0]),
                "policy": pol,
                "orders": len(g),
                "days": g["day"].nunique(),
                "ticks": g["cost_ticks"].mean(),
                "bp": g["cost_bp"].mean(),
                "bp_se_day": per_day.std(ddof=1) / np.sqrt(len(per_day)),
                "usd_per_order": g["cost_usd"].mean(),
                "passive_share": g["passive_share"].mean(),
                "median_s": g["dur_s"].median(),
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    d = pd.concat([load(r) for r in ROOTS], ignore_index=True)
    s = summary(d)
    out = REPO / "research" / "figures"
    out.mkdir(parents=True, exist_ok=True)
    s.round(5).to_csv(REPO / "research" / "b0_cost_curve_2026-12-12.csv", index=False)
    b0 = s[s.policy == "B0"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for root in ROOTS:
        g = b0[b0.root == root].sort_values("dv01_k")
        axes[0].plot(g.dv01_k, g.bp, marker="o", lw=2, ms=5, color=COLORS[root], label=NAMES[root])
        axes[1].plot(
            g.dv01_k, g.usd_per_order, marker="o", lw=2, ms=5, color=COLORS[root], label=NAMES[root]
        )
    for ax, ylab in zip(axes, ["bp of yield per order", "USD per order"], strict=True):
        ax.set_xscale("log")
        ax.set_xticks([1, 2.5, 5, 10, 25, 50], ["1k", "2.5k", "5k", "10k", "25k", "50k"])
        ax.set_xlabel("Order size (USD DV01)")
        ax.set_ylabel(ylab)
        ax.grid(alpha=0.25)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    axes[0].set_title("B0 execution cost, bp")
    axes[1].set_title("B0 execution cost, USD per order")
    axes[1].set_yscale("log")
    axes[0].legend(frameon=False, fontsize=9)
    fig.suptitle(
        "Replay on CME MBO, 2026-10-29..12-11 (32 sessions), 1 ms latency, before fees", fontsize=10
    )
    fig.tight_layout()
    fig.savefig(out / "b0_cost_curve_2026-12-12.png", dpi=150)
    pd.set_option("display.width", 220)
    view = s.pivot_table(
        index=["root", "dv01_k", "contracts"], columns="policy", values=["bp", "usd_per_order"]
    )
    print(view.round(4).to_string())


if __name__ == "__main__":
    main()
