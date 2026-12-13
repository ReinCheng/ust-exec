"""Where does each action beat B1? Q_B1(s, a) - Q_B1(s, B1's action) from Monte Carlo returns
(all development days, descriptive), pooled over groups of states.

For every sample of a non-B1 action at state s, the advantage is (mean B1 cost at s) - (its
realized cost); positive = better than B1. Groups: action x our status, and for "cross now"
imbalance x depth, imbalance x cross-contract digit, imbalance x adverse moves. t is
cluster-robust (orders arriving together). Writes research/mdp/advantage_<root>.csv.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ustexec import mdp
from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from mdp_fit import load, returns


def agg(g: pd.DataFrame) -> pd.Series:
    m = g["adv"].mean()
    cs = (g["adv"] - m).groupby(g["c"]).sum()
    se = float(np.sqrt((cs**2).sum())) / len(g)
    return pd.Series({"adv_ticks": m, "t": m / se if se > 0 else np.nan, "n": len(g)})


def main(root: str) -> None:
    r = returns(load(root))
    digits = pd.DataFrame([mdp.decode(i) for i in range(mdp.N_STATES)])
    df = pd.DataFrame({"s": r.s, "a": r.a, "y": r.y, "c": r.c}).join(digits, on="s")
    df["dflt"] = np.where(df["spread"] == 1, mdp.A_INSIDE, mdp.A_TOUCH)
    qb = df[df["a"] == df["dflt"]].groupby("s")["y"].agg(qb="mean", nb="size")
    x = df[df["a"] != df["dflt"]].join(qb, on="s")
    x = x[x["nb"] >= 30].copy()
    x["adv"] = x["qb"] - x["y"]
    x["action"] = x["a"].map(dict(enumerate(mdp.ACTIONS)))
    x["status_name"] = x["status"].map(dict(enumerate(mdp.STATUS_NAMES)))
    out = []
    for grp in (
        ["action", "status_name"],
        ["action", "imb", "depth"],
        ["action", "imb", "cross"],
        ["action", "imb", "moves"],
        ["action", "imb", "drift"],
    ):
        t = x.groupby(grp).apply(agg, include_groups=False).reset_index()
        t.insert(0, "grouping", " x ".join(grp))
        out.append(t)
    res = pd.concat(out, ignore_index=True)
    res.round(4).to_csv(REPO / "research" / "mdp" / f"advantage_{root}.csv", index=False)
    pd.set_option("display.width", 200)
    print(res[res["grouping"] == "action x status_name"].round(4).to_string(index=False))
    c = res[(res["grouping"] == "action x imb x moves") & (res["action"] == "cross")]
    print(c.round(4).to_string(index=False))


if __name__ == "__main__":
    main(sys.argv[1])
