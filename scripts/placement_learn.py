"""Optimal order placement from full counterfactuals.

Every placement action was replayed on the same arrivals, so for each arrival we know what each
action would have cost. We (1) score static actions, (2) score two-level ladders as two independent
half-size children, and (3) learn a state-dependent choice: per contract, one gradient-boosted
regression per action predicts its cost from the arrival state (book features and order size), and
the policy picks the cheapest predicted action. Models are cross-fitted by day (odd / even), so each
day is scored by a model that never saw it.
"""

from __future__ import annotations

import itertools
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from ustexec.features import FEATURES
from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD, TICK_USD

ROOTS = ["ZT", "ZF", "ZN", "ZB", "UB"]
KEY = ["day", "t_arr", "is_buy", "size"]


def load(root: str, path: str) -> pd.DataFrame:
    d = pd.read_parquet(REPO / "runs" / path / f"dev_{root}.parquet")
    d["cost_bp"] = d["cost_ticks"] * TICK_USD[root] / DV01_USD[root]
    d["dv01_k"] = d["size"] * DV01_USD[root] / 1000
    return d


def main(path: str = "placement") -> None:
    rows, learn_rows = [], []
    for root in ROOTS:
        d = load(root, path)
        w = d.pivot_table(index=KEY, columns="policy", values="cost_bp").dropna()
        x = d[d.policy == "B0"].set_index(KEY)[[f"x0_{n}" for n in FEATURES]].reindex(w.index)
        x["log_size"] = np.log(w.index.get_level_values("size").to_numpy())
        actions = [c for c in w.columns if c != "B0"]
        sizes = sorted(w.index.get_level_values("size").unique())
        # (1) static actions and (2) ladders, per size
        for sz in sizes:
            ws = w[w.index.get_level_values("size") == sz]
            b0 = ws["B0"].mean()
            for a in actions:
                rows.append(
                    {"root": root, "size": sz, "rule": a, "cut_pct": 100 * (1 - ws[a].mean() / b0)}
                )
            half = [h for h in sizes if abs(2 * h - sz) <= max(1, 0.15 * sz)]
            if half:
                wh = w[w.index.get_level_values("size") == half[0]].droplevel("size")
                full = ws.droplevel("size").reindex(wh.index).dropna()
                for a, b in itertools.combinations_with_replacement(actions, 2):
                    lad = 0.5 * wh.loc[full.index, a] + 0.5 * wh.loc[full.index, b]
                    rows.append(
                        {
                            "root": root,
                            "size": sz,
                            "rule": f"ladder[{a}|{b}]",
                            "cut_pct": 100 * (1 - lad.mean() / full["B0"].mean()),
                        }
                    )
        # (3) state-dependent choice, cross-fitted by day
        days = sorted(w.index.get_level_values("day").unique())
        fold = np.array([days.index(dd) % 2 for dd in w.index.get_level_values("day")])
        chosen = pd.Series(index=w.index, dtype=float)
        for f in (0, 1):
            tr, te = fold != f, fold == f
            preds = {}
            for a in actions:
                m = HistGradientBoostingRegressor(
                    max_iter=150, max_depth=4, learning_rate=0.05, min_samples_leaf=200
                )
                m.fit(
                    x[tr], w.loc[tr, a] - w.loc[tr, "B0"]
                )  # predict the saving vs B0 (less noise)
                preds[a] = m.predict(x[te])
            pick = pd.DataFrame(preds, index=w.index[te]).idxmin(axis=1)
            chosen[te] = [w.loc[i, a] for i, a in pick.items()]
        for sz in sizes:
            sel = w.index.get_level_values("size") == sz
            learn_rows.append(
                {
                    "root": root,
                    "size": sz,
                    "learned_cut_pct": 100 * (1 - chosen[sel].mean() / w.loc[sel, "B0"].mean()),
                }
            )
    st = pd.DataFrame(rows)
    ln = pd.DataFrame(learn_rows)
    out = REPO / "research" / path
    out.mkdir(parents=True, exist_ok=True)
    st.round(2).to_csv(out / "static_and_ladders.csv", index=False)
    ln.round(2).to_csv(out / "learned.csv", index=False)
    pd.set_option("display.width", 250)
    best = st.loc[st.groupby(["root", "size"])["cut_pct"].idxmax()]
    print("Best static rule or ladder per contract x size (in-sample choice!):")
    print(best.to_string(index=False))
    print("\nLearned state-dependent placement (cross-fitted):")
    print(
        ln.pivot_table(index="root", columns="size", values="learned_cut_pct").round(1).to_string()
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
