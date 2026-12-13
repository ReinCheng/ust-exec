"""Sample sizes for the live A/B test, from the replay, and synthetic order files to test the analysis.

Small orders only (about USD 1k and 2.5k DV01), re-weighted to the desk's arrival mix
(``scripts/desk_arrival_mix.py``). Two designs:
- paired: each parent is split in two halves, one per arm, sent together;
- unpaired: each order is randomly given to one arm.
Power is simulated by drawing orders from the replay (corrected simulator, 30 sessions).
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
import desk_arrival_mix as dm
from live_ab_analysis import TICK

PAIRS = {
    "full credit": ("B0", "wide_never"),
    "no lone-quote credit": ("STRESS_noxadd_B0", "STRESS_noxadd_wide_never"),
}
REPS = 2000
Z = 1.645  # one-sided 5%


def pool() -> pd.DataFrame:
    d = dm.load()
    d = d[d["k"].isin([1.0, 2.5])]
    cols = ["dur_s", "passive_share", "n_ioc", "stopped", "x0_imb", "x0_log_own", "x0_log_far"]
    w = d.pivot_table(
        index=[*dm.KEY, "k"], columns="policy", values="cost_vs_micro_ticks"
    ).reset_index()
    for pol, tag in [("B0", "b0"), ("wide_never", "b1")]:
        x = d[d["policy"] == pol][[*dm.KEY, *cols]].rename(columns={c: f"{c}_{tag}" for c in cols})
        w = w.merge(x, on=dm.KEY)
    w["bin"] = np.clip(np.digitize(1 - w["x0_imb_b0"], dm.EDGES[1:-1]), 0, 9)
    target = dm.MIXES["desk: 0-0.7, peak 0.3-0.4"]
    emp = w.groupby("root")["bin"].value_counts(normalize=True)
    wt = np.array([target[b] / emp[(r, b)] for r, b in zip(w["root"], w["bin"], strict=True)])
    w["p"] = wt / wt.sum()
    return w


def power_table(w: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for scope, roots in [("FIFO", dm.FIFO), ("ZT", ["ZT"])]:
        g = w[w["root"].isin(roots)]
        p = (g["p"] / g["p"].sum()).to_numpy()
        for credit, (a, b) in PAIRS.items():
            c0, c1 = g[a].to_numpy(), g[b].to_numpy()
            for n in [250, 500, 1000, 2000, 3000, 5000]:
                idx = rng.choice(len(g), size=(REPS, n), p=p)
                diff = c0[idx] - c1[idx]
                t = diff.mean(axis=1) / (diff.std(axis=1, ddof=1) / np.sqrt(n))
                rows.append(
                    {
                        "scope": scope,
                        "credit": credit,
                        "design": "paired (split)",
                        "n": n,
                        "power": (t > Z).mean(),
                    }
                )
            for n in [2000, 5000, 10000, 20000, 30000]:
                i0 = rng.choice(len(g), size=(400, n), p=p)
                i1 = rng.choice(len(g), size=(400, n), p=p)
                x0, x1 = c0[i0], c1[i1]
                se = np.sqrt(x0.var(axis=1, ddof=1) / n + x1.var(axis=1, ddof=1) / n)
                t = (x0.mean(axis=1) - x1.mean(axis=1)) / se
                rows.append(
                    {
                        "scope": scope,
                        "credit": credit,
                        "design": "unpaired",
                        "n": n,
                        "power": (t > Z).mean(),
                    }
                )
    return pd.DataFrame(rows)


def synthetic(w: pd.DataFrame, rng: np.random.Generator, n: int, paired: bool) -> pd.DataFrame:
    """A fake order file in the format of live_ab_analysis.py, built from replayed orders."""
    g = w.sample(
        n=n, weights="p", replace=True, random_state=int(rng.integers(1 << 30))
    ).reset_index(drop=True)
    rows = []
    for i, r in g.iterrows():
        tick = TICK[r["root"]]
        side = 1 if r["is_buy"] else -1
        own, far = np.expm1(r["x0_log_own_b0"]), np.expm1(r["x0_log_far_b0"])
        bid_sz, ask_sz = (own, far) if side > 0 else (far, own)
        bid = 110.0
        ask = bid + tick
        wmid = (bid * ask_sz + ask * bid_sz) / (bid_sz + ask_sz)
        arms = ["B0", "B1"] if paired else [str(rng.choice(["B0", "B1"]))]
        for arm in arms:
            tag = "b0" if arm == "B0" else "b1"
            cost = r["B0"] if arm == "B0" else r["wide_never"]
            qty = max(1, int(r["size"]) // (2 if paired else 1))
            rows.append(
                {
                    "order_id": f"{i}-{arm}",
                    "pair_id": i if paired else np.nan,
                    "arm": arm,
                    "date": f"{r['day'][:4]}-{r['day'][4:6]}-{r['day'][6:]}",
                    "root": r["root"],
                    "side": "B" if side > 0 else "S",
                    "qty": qty,
                    "arr_bid": bid,
                    "arr_ask": ask,
                    "arr_bid_sz": round(bid_sz),
                    "arr_ask_sz": round(ask_sz),
                    "avg_fill_px": wmid + side * cost * tick,
                    "dur_s": r[f"dur_s_{tag}"],
                    "passive_qty": r[f"passive_share_{tag}"] * qty,
                    "stopped": int(r[f"stopped_{tag}"]),
                    "n_cross": r[f"n_ioc_{tag}"],
                }
            )
    return pd.DataFrame(rows)


def main() -> None:
    rng = np.random.default_rng(7)
    w = pool()
    t = power_table(w, rng)
    out = REPO / "research" / "verify"
    t.round(3).to_csv(out / "live_ab_power.csv", index=False)
    pd.set_option("display.width", 200)
    print(
        t.pivot_table(index=["scope", "credit", "design"], columns="n", values="power")
        .round(2)
        .to_string()
    )
    syn = REPO / "runs" / "live_ab"
    syn.mkdir(parents=True, exist_ok=True)
    synthetic(w[w["root"].isin(dm.FIFO)], rng, 3000, paired=True).to_csv(
        syn / "synthetic_paired.csv", index=False
    )
    synthetic(w[w["root"].isin(dm.FIFO)], rng, 30000, paired=False).to_csv(
        syn / "synthetic_unpaired.csv", index=False
    )
    print("wrote synthetic order files to runs/live_ab/")


if __name__ == "__main__":
    main()
