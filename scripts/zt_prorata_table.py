"""ZT tables for research/beat_b1/zt_prorata.md: mean cost (mbp) by size and the cut against B0, for
each rule in each fill-rule world of one or more replay folders (runs/<folder>/dev_ZT.parquet).

    uv run --locked python scripts/zt_prorata_table.py ztk/split ztk/k --rules wide_never zt_rb1s
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from beat_b1 import load
from replay_b0 import WORLDS


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--rules", nargs="+", default=["wide_never"])
    ap.add_argument("--days", nargs="*", help="only these days")
    a = ap.parse_args()
    pd.set_option("display.width", 200)
    for folder in a.folders:
        d = load(REPO / "runs" / folder)
        d = d[d.root == "ZT"]
        if a.days:
            d = d[d.day.isin(a.days)]
        print(f"\n== {folder}: {d.day.nunique()} days")
        rows = []
        for pre in WORLDS:
            b0 = d[d.policy == f"{pre}B0"].groupby("dv01_k")["cost_mbp"].mean()
            for r in ["B0", *a.rules]:
                g = d[d.policy == f"{pre}{r}"]
                if g.empty:
                    continue
                c = g.groupby("dv01_k")["cost_mbp"].mean()
                row: dict[str, object] = {"world": pre or "full", "rule": r}
                for k, v in c.items():
                    row[f"{k:g}k mbp"] = round(float(v), 2)
                    row[f"{k:g}k cut%"] = round(100 * (1 - v / b0[k]), 1)
                row["stop%"] = round(100 * float(g.stopped.mean()), 2)
                row["p95 tick"] = round(float(np.percentile(g.cost_ticks, 95)), 3)
                rows.append(row)
        print(pd.DataFrame(rows).to_string(index=False))


if __name__ == "__main__":
    main()
