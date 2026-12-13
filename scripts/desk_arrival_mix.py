"""B0 against B1 when orders arrive mostly with the book leaning against them (the desk's mix).

The desk's imbalance convention: I = far-side (aggressive-side) share of the touch; near 0 the
market is about to move against the order. Owner, 2026-12-13: orders arrive mostly with I between 0
and 0.7, concentrated at 0.3-0.4, and show no clear drift afterwards. The replay's arrivals are
uniform in time, so their I is spread symmetrically around 0.5. Here the replayed orders are
re-weighted to the desk's arrival mix (bins of width 0.1). Corrected simulator; development and test
days pooled (30 sessions); nothing is re-simulated or selected.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD

FIFO = ["ZN", "ZF", "ZB", "UB"]
KEY = ["root", "day", "t_arr", "is_buy", "size"]
SIZES = np.array([1, 2.5, 5, 10, 25, 50])
EDGES = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
# Target arrival mix by bin of I (desk convention). "desk": 0-0.7, peak at 0.3-0.4.
MIXES = {
    "replay (uniform arrivals)": None,
    "desk: 0-0.7, peak 0.3-0.4": [0.05, 0.10, 0.20, 0.30, 0.20, 0.10, 0.05, 0, 0, 0],
    "desk, tighter: 0.2-0.5": [0, 0, 0.25, 0.50, 0.25, 0, 0, 0, 0, 0],
    "desk, more adverse: 0-0.4": [0.15, 0.25, 0.30, 0.30, 0, 0, 0, 0, 0, 0],
}
PAIRS = {
    "full": ("B0", "wide_never"),
    "half": ("XA50_B0", "XA50_wide_never"),
    "none": ("STRESS_noxadd_B0", "STRESS_noxadd_wide_never"),
}


def load() -> pd.DataFrame:
    parts = []
    for r in [*FIFO, "ZT"]:
        for f in [
            REPO / "runs" / "verify_dev" / f"dev_{r}.parquet",
            REPO / "runs" / "test_fixed" / f"test_{r}.parquet",
        ]:
            d = pd.read_parquet(f)
            d["root"] = r
            parts.append(d)
    d = pd.concat(parts, ignore_index=True)
    raw = (d["size"] * d["root"].map(DV01_USD) / 1000).to_numpy()
    d["k"] = SIZES[np.abs(raw[:, None] - SIZES[None, :]).argmin(axis=1)]
    d["i_desk"] = 1 - d["x0_imb"]
    return d


def main(col: str = "cost_vs_micro_ticks") -> None:
    d = load()
    w = d.pivot_table(index=[*KEY, "k"], columns="policy", values=col).reset_index()
    st = d[d["policy"] == "B0"][[*KEY, "i_desk"]]
    w = w.merge(st, on=KEY)
    w["bin"] = np.clip(np.digitize(w["i_desk"], EDGES[1:-1]), 0, 9)
    rows = []
    for scope, roots in [("FIFO", FIFO), ("ZT", ["ZT"])]:
        ws = w[w["root"].isin(roots)]
        for mix, target in MIXES.items():
            for k, g in ws.groupby("k"):
                if target is None:
                    wt = np.ones(len(g))
                else:
                    emp = g["bin"].value_counts(normalize=True)
                    wt = g["bin"].map(lambda b, e=emp, t=target: t[b] / e[b]).to_numpy()
                for credit, (a, b) in PAIRS.items():
                    b0, b1 = np.average(g[a], weights=wt), np.average(g[b], weights=wt)
                    rows.append(
                        {
                            "scope": scope,
                            "mix": mix,
                            "k": k,
                            "credit": credit,
                            "B0": b0,
                            "B1": b1,
                            "save_ticks": b0 - b1,
                            "cut_pct": 100 * (1 - b1 / b0),
                        }
                    )
    r = pd.DataFrame(rows)
    (REPO / "research" / "verify").mkdir(parents=True, exist_ok=True)
    r.round(5).to_csv(REPO / "research" / "verify" / "desk_arrival_mix.csv", index=False)
    pd.set_option("display.width", 230)
    f = r[r["scope"] == "FIFO"]
    for what in ["B0", "save_ticks", "cut_pct"]:
        print(f"FIFO, {what} ({col}):")
        print(
            f.pivot_table(index=["mix", "credit"], columns="k", values=what, sort=False)
            .round(4 if what != "cut_pct" else 1)
            .to_string()
        )
    print("ZT cut_pct:")
    print(
        r[r["scope"] == "ZT"]
        .pivot_table(index=["mix", "credit"], columns="k", values="cut_pct", sort=False)
        .round(1)
        .to_string()
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
