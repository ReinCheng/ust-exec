"""Fit the data-driven optimal policy by value iteration (ustexec.mdp.solve), cross-fitted by day.

Development days are split by position in the sorted list: even positions are fold 0, odd fold 1.
The table applied to fold f is fitted on the other fold only. Two variants:
- ``mdp``: every action may replace B1's where the data support it;
- ``mdpx``: only "cross now" may replace B1's action (a pure optimal-stopping problem).

Writes runs/mdp/tables/{mdp,mdpx}_<root>_fold<f>.npy, folds.json, and a full-sample fit
(all development days) used only to describe the policy (research/mdp/policy_<root>.csv).
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from ustexec import mdp
from ustexec.mbo import REPO

LAMBDA = 1e-4  # ticks per lot per second waited: keeps the problem proper (orders must finish)
MIN_N = 300
T_MIN = 3.0
VARIANTS = {
    "mdp": (mdp.A_TOUCH, mdp.A_INSIDE, mdp.A_BEHIND, mdp.A_CROSS, mdp.A_WAIT),
    "mdpx": (mdp.A_CROSS,),
}


def load(root: str) -> pd.DataFrame:
    parts = [
        pd.read_parquet(f) for f in sorted((REPO / "runs/mdp/samples").glob(f"{root}_*.parquet"))
    ]
    d = pd.concat(parts, ignore_index=True)
    assert (d["day"] < "20261123").all(), "development days only"
    return d


def model(d: pd.DataFrame) -> mdp.Model:
    return mdp.Model(
        s=d["s"].to_numpy(np.int64),
        a=d["a"].to_numpy(np.int64),
        r=(d["r"] + LAMBDA * d["dt_s"]).to_numpy(np.float64),
        w=d["w"].to_numpy(np.float64),
        s2=d["s2"].to_numpy(np.int64),
        c=d["t_arr"].to_numpy(np.int64),  # orders arriving together share one market path
    )


def describe(sol: mdp.Solution, v_b1: np.ndarray) -> pd.DataFrame:
    rows = []
    for i in np.flatnonzero(sol.policy != mdp.DEFAULT):
        dg = mdp.decode(int(i))
        a = int(sol.policy[i])
        dflt = mdp.A_INSIDE if dg["spread"] else mdp.A_TOUCH
        rows.append(
            {
                **dg,
                "status": mdp.STATUS_NAMES[dg["status"]],
                "action": mdp.ACTIONS[a],
                "q_action": sol.q[i, a],
                "q_b1": sol.q[i, dflt],
                "gain_ticks": sol.q[i, dflt] - sol.q[i, a],
                "n_action": int(sol.n[i, a]),
                "n_b1": int(sol.n[i, dflt]),
                "v_opt": sol.v[i],
                "v_b1_policy": v_b1[i],
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="+", default=["ZN", "ZF"])
    a = ap.parse_args()
    tdir = REPO / "runs" / "mdp" / "tables"
    tdir.mkdir(parents=True, exist_ok=True)
    rdir = REPO / "research" / "mdp"
    rdir.mkdir(parents=True, exist_ok=True)
    summary = []
    folds: dict[str, int] = {}
    for root in a.roots:
        d = load(root)
        days = sorted(d["day"].unique())
        fold = {day: i % 2 for i, day in enumerate(days)}
        folds.update(fold)
        d["fold"] = d["day"].map(fold)
        no_policy = np.full(mdp.N_STATES, mdp.DEFAULT)
        for var, allowed in VARIANTS.items():
            for f in (0, 1):
                m = model(d[d["fold"] != f])
                sol = mdp.solve(m, min_n=MIN_N, t_min=T_MIN, allowed=allowed)
                np.save(tdir / f"{var}_{root}_fold{f}.npy", sol.policy.astype(np.int64))
                held = model(d[d["fold"] == f])
                # model values on the held-out fold's own transitions: B1 vs the fitted table
                v_b1_h = mdp.evaluate(held, no_policy)
                v_pol_h = mdp.evaluate(held, sol.policy)
                visits = np.bincount(held.s, minlength=mdp.N_STATES).astype(float)
                arrive = np.array(
                    [
                        dg["status"] == mdp.NONE and dg["moves"] == 0
                        for dg in map(mdp.decode, range(mdp.N_STATES))
                    ]
                )
                wgt = visits * arrive
                summary.append(
                    {
                        "root": root,
                        "variant": var,
                        "fit_on_fold": 1 - f,
                        "applied_to_fold": f,
                        "iters": sol.iters,
                        "n_train": len(m.s),
                        "states_changed": int((sol.policy != mdp.DEFAULT).sum()),
                        **{
                            f"n_{mdp.ACTIONS[x]}": int((sol.policy == x).sum())
                            for x in range(len(mdp.ACTIONS))
                        },
                        "heldout_model_b1": float(np.average(v_b1_h, weights=wgt)),
                        "heldout_model_table": float(np.average(v_pol_h, weights=wgt)),
                    }
                )
            # full-sample fit: description only (not used in any backtest)
            m = model(d)
            sol = mdp.solve(m, min_n=MIN_N, t_min=T_MIN, allowed=allowed)
            v_b1 = mdp.evaluate(m, no_policy)
            desc = describe(sol, v_b1)
            desc.round(4).to_csv(rdir / f"policy_{var}_{root}.csv", index=False)
    (tdir / "folds.json").write_text(json.dumps(folds, indent=1))
    s = pd.DataFrame(summary)
    s.round(5).to_csv(rdir / "fit_summary.csv", index=False)
    pd.set_option("display.width", 250)
    print(s.round(4).to_string())


if __name__ == "__main__":
    sys.exit(main())
