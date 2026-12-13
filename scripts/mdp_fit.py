"""Fit the data-driven optimal policy by value iteration (ustexec.mdp.solve), cross-fitted by day.

Development days are split by position in the sorted list: even positions are fold 0, odd fold 1.
The table applied to fold f is fitted on the other fold only. Two solvers:
- ``mdp``: value iteration on the empirical transition model (all logged transitions, shadow
  crosses included) until the Bellman equation holds;
- ``mdppi``: one policy-iteration step from B1 with Monte Carlo returns: Q_B1(s, a) is the
  realized cost of taking a at s and then following B1 (B1 rows from the pure-B1 logging policy,
  other actions from the single exploration deviation of each exploring order, crosses from the
  shadow crosses plus B1's value at the state after a miss);
- ``mdppic``: the same step on aggregated states (spread, imbalance, status, adverse moves), so
  each decision pools more data.

Writes runs/mdp/tables/<variant>_<root>_fold<f>.npy, folds.json, and a full-sample fit
(all development days) used only to describe the policy (research/mdp/policy_<variant>_<root>.csv).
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
VARIANTS = ("mdp", "mdppi", "mdppic")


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


def returns(d: pd.DataFrame) -> mdp.Returns:
    """Realized costs of (state, action) followed by B1 (see the module docstring)."""
    y_all = d["g"] + LAMBDA * d["t_left"]
    base = (d["pol"] == 0) & (d["a"] != mdp.A_CROSS)
    alt = (d["pol"] == 1) & (d["dev"] == 1)
    cross = (d["pol"] == 0) & (d["a"] == mdp.A_CROSS)
    b = d[base]
    vb = (y_all[base]).groupby(b["s"]).agg(["mean", "size"])
    vb = vb[vb["size"] >= 30]["mean"]
    none = np.array([mdp.decode(int(x))["status"] == mdp.NONE for x in b["s"]])
    fallback = float(y_all[base][none].mean()) if none.any() else float(y_all[base].mean())
    x = d[cross]
    cont = x["s2"].map(vb).fillna(fallback)
    y_cross = x["r"] + LAMBDA * x["dt_s"] + x["w"] * cont
    parts = [
        (b["s"], b["a"], y_all[base], b["t_arr"]),
        (d.loc[alt, "s"], d.loc[alt, "a"], y_all[alt], d.loc[alt, "t_arr"]),
        (x["s"], x["a"], y_cross, x["t_arr"]),
    ]
    return mdp.Returns(
        s=np.concatenate([p[0].to_numpy(np.int64) for p in parts]),
        a=np.concatenate([p[1].to_numpy(np.int64) for p in parts]),
        y=np.concatenate([p[2].to_numpy(np.float64) for p in parts]),
        c=np.concatenate([p[3].to_numpy(np.int64) for p in parts]),
    )


def fit(var: str, d: pd.DataFrame) -> mdp.Solution:
    if var == "mdp":
        return mdp.solve(model(d), min_n=MIN_N, t_min=T_MIN)
    if var == "mdppi":
        return mdp.improve(returns(d), min_n=MIN_N, t_min=T_MIN)
    # mdppic: the same step on aggregated states (spread, imbalance, our status, adverse moves),
    # then every full state takes its aggregate's action
    cmap = mdp.coarse_map()
    r = returns(d)
    r.s = cmap[r.s]
    sol = mdp.improve(r, min_n=MIN_N, t_min=T_MIN)
    return mdp.Solution(
        v=sol.v[cmap],
        q=sol.q[cmap],
        n=sol.n[cmap],
        se=sol.se[cmap],
        policy=sol.policy[cmap],
        iters=1,
    )


def heldout_gain(sol: mdp.Solution, held: mdp.Returns) -> tuple[float, float, int]:
    """On held-out days: mean realized advantage (B1 minus chosen action, ticks) over the
    held-out visits of the switched states, its cluster-robust t, and the number of visits."""
    ns, na = mdp.N_STATES, len(mdp.ACTIONS)
    wide = np.array([mdp.decode(i)["spread"] == 1 for i in range(ns)])
    dflt = np.where(wide, mdp.A_INSIDE, mdp.A_TOUCH)
    key = held.s * na + held.a
    q, _, n = mdp.clustered_mean(key, held.y, held.c, ns * na)
    q, n = q.reshape(ns, na), n.reshape(ns, na)
    sw = np.flatnonzero(sol.policy != mdp.DEFAULT)
    gains, wts = [], []
    for i in sw:
        a = int(sol.policy[i])
        if n[i, a] > 0 and n[i, dflt[i]] > 0:
            gains.append(q[i, dflt[i]] - q[i, a])
            wts.append(n[i, dflt[i]])
    if not gains:
        return float("nan"), float("nan"), 0
    gw = np.average(gains, weights=wts)
    # crude t: weighted gains across switched states (states as units)
    gs = np.asarray(gains)
    t = gs.mean() / (gs.std(ddof=1) / np.sqrt(len(gs))) if len(gs) > 1 else float("nan")
    return float(gw), float(t), int(np.sum(wts))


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
        for var in VARIANTS:
            for f in (0, 1):
                train, test = d[d["fold"] != f], d[d["fold"] == f]
                sol = fit(var, train)
                np.save(tdir / f"{var}_{root}_fold{f}.npy", sol.policy.astype(np.int64))
                g, t, nv = heldout_gain(sol, returns(test))
                held = model(test)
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
                        "states_changed": int((sol.policy != mdp.DEFAULT).sum()),
                        **{
                            f"n_{mdp.ACTIONS[x]}": int((sol.policy == x).sum())
                            for x in range(len(mdp.ACTIONS))
                        },
                        "heldout_mc_gain_ticks": g,
                        "heldout_mc_t_states": t,
                        "heldout_visits": nv,
                        "heldout_model_b1": float(np.average(v_b1_h, weights=wgt)),
                        "heldout_model_table": float(np.average(v_pol_h, weights=wgt)),
                    }
                )
            # full-sample fit: description only (not used in any backtest)
            sol = fit(var, d)
            v_b1 = mdp.evaluate(model(d), no_policy)
            desc = describe(sol, v_b1)
            desc.round(4).to_csv(rdir / f"policy_{var}_{root}.csv", index=False)
    (tdir / "folds.json").write_text(json.dumps(folds, indent=1))
    s = pd.DataFrame(summary)
    s.round(5).to_csv(rdir / "fit_summary.csv", index=False)
    pd.set_option("display.width", 250)
    print(s.round(4).to_string())


if __name__ == "__main__":
    sys.exit(main())
