"""Aggregate all tested rules: for each contract x size, pick the rule on one half of the development
days and score it on the other half (two folds), so selection does not inflate the estimate.

Also reports a simple fixed rule set chosen by size band, and the tail and duration costs.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from improvement_curves import ROOTS, load

WAVES = ["wave1", "wave1b", "race"]


def all_results() -> pd.DataFrame:
    parts = []
    for w in WAVES:
        for r in ROOTS:
            p = REPO / "runs" / w / f"dev_{r}.parquet"
            if p.exists():
                d = load(w, r)
                d["wave"] = w
                parts.append(d)
    d = pd.concat(parts, ignore_index=True)
    # one row per (order, policy): keep the first wave's copy of shared policies such as B0
    return d.drop_duplicates(subset=["root", "day", "t_arr", "is_buy", "size", "policy"])


def main() -> None:
    d = all_results()
    key = ["day", "t_arr", "is_buy", "size"]
    days = sorted(d["day"].unique())
    fold = {day: i % 2 for i, day in enumerate(days)}
    rows = []
    for (root, k), g in d.groupby(["root", "dv01_k"]):
        w = g.pivot_table(index=key, columns="policy", values="cost_bp")
        w = w.dropna(axis=1, thresh=int(0.9 * len(w))).dropna()
        cands = [c for c in w.columns if c not in ("ORACLE_next_move", "cross_now")]
        f = w.index.get_level_values("day").map(fold).to_numpy()
        picked, cv_cost = [], []
        for hold in (0, 1):
            fit, test = w[f != hold], w[f == hold]
            best = fit[cands].mean().idxmin()
            picked.append(best)
            cv_cost.append(test[best].mean())
        b0 = w["B0"].mean()
        cv = float(np.mean(cv_cost))
        rows.append(
            {
                "root": root,
                "dv01_k": k,
                "b0_bp": b0,
                "cv_best_bp": cv,
                "cv_cut_pct": 100 * (1 - cv / b0),
                "picked": "/".join(picked),
                "oracle_bp": w.get("ORACLE_next_move", pd.Series([np.nan])).mean(),
            }
        )
    out = pd.DataFrame(rows)
    pd.set_option("display.width", 220)
    print(out.round(4).to_string(index=False))
    print("\nCross-validated cut, mean over sizes, by contract:")
    print(out.groupby("root")["cv_cut_pct"].mean().round(1).to_string())
    print("overall mean:", round(out["cv_cut_pct"].mean(), 1))
    (REPO / "research" / "aggregate").mkdir(parents=True, exist_ok=True)
    out.round(5).to_csv(REPO / "research" / "aggregate" / "cv_best_rule.csv", index=False)


if __name__ == "__main__":
    main()
