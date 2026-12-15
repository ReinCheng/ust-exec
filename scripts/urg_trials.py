"""urg: ledger rows (``runs/urg/trials.csv``, the columns of ``research/trials.csv``).

One row per replayed rule and cell (fixed threshold, no choice): mean cost minus the base (B2, or
B2v for a conserved rule) with its 95% day interval, the share of orders changed, and the per-day
paired differences in the notes; one row per out-of-sample choice (lodo / fwd) from the
``.table.csv`` files; one row per contract and horizon for the forecast quality.
Usage: urg_trials.py <parquet> [<parquet> ...]
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import boot

from ustexec.mbo import REPO

DATE = "2026-12-14"
KEY = ["root", "day", "t_arr", "is_buy"]
CELL = ["size", "allowed_s", "arr", "world", "lat_us", "coalesce"]
OUT = REPO / "runs/urg/trials.csv"
COLS = ["date", "id", "contract", "window", "model_or_policy", "metric", "value", "notes"]


def rows_for(path: Path) -> list[dict[str, str]]:
    df = pd.read_parquet(path)
    for c, v in (("lat_us", 1000), ("coalesce", False)):
        if c not in df:
            df[c] = v
    out = []
    for cell, g in df.groupby(CELL, observed=True):
        w = g.pivot_table(index=KEY, columns="rule", values="cost_ticks", aggfunc="first").dropna()
        n_days = w.index.get_level_values("day").nunique()
        size, allowed, arr, world, lat, co = cell
        tag = f"{size} {allowed}s {arr} {world}" + (f" lat{lat}" if lat != 1000 else "")
        tag += " coalesce" if co else ""
        for r in w.columns:
            if r in ("B2", "B2v"):
                continue
            ref = "B2v" if r.endswith("v") and "B2v" in w else "B2"
            x = w[r] - w[ref]
            lo, hi = boot(x)
            per_day = x.groupby(level="day").mean()
            out.append(
                {
                    "date": DATE,
                    "id": f"EXEC-URG-{path.stem}-{size}-{allowed}-{r}".replace(".", "p"),
                    "contract": "FIFO4",
                    "window": f"dev {n_days}d, exchange clock, 1 ms",
                    "model_or_policy": f"{r} ({tag})",
                    "metric": f"cost minus {ref} (ticks a lot); 95% day CI; share of orders changed",
                    # (no share changed for B0: nothing that hints at how often it crosses)
                    "value": f"{x.mean():+.4f}; [{lo:+.4f}, {hi:+.4f}]; "
                    + ("n/a" if r == "B0" else f"{(x.abs() > 1e-9).mean():.3f}"),
                    "notes": f"{r} cost {w[r].mean():.4f}, {ref} {w[ref].mean():.4f}; per day: "
                    + " ".join(f"{d}:{v:+.4f}" for d, v in per_day.items())
                    + f"; {path.name}",
                }
            )
    return out


def quality_rows() -> list[dict[str, str]]:
    q = pd.read_csv(REPO / "runs/urg/quality_purge.csv")
    out = []
    rng = np.random.default_rng(0)
    for (root, h), g in q.groupby(["root", "h"]):
        for m in ("ridge", "lgb"):
            x = g[f"ic_{m}"].to_numpy()
            b = x[rng.integers(len(x), size=(4000, len(x)))].mean(1)
            out.append(
                {
                    "date": DATE,
                    "id": f"EXEC-URG-FC-{root}-{h}-{m}",
                    "contract": str(root),
                    "window": "dev 17d, 1 s grid 08:00-15:05 NY, purged block cross-fit",
                    "model_or_policy": f"{m} forecast of mid(t+{h}s)-mid(t)",
                    "metric": "IC; 95% day CI; hit rate; AUC up>=1 / down>=1",
                    "value": f"{x.mean():.3f}; [{np.quantile(b, 0.025):.3f}, "
                    f"{np.quantile(b, 0.975):.3f}]; {g[f'hit_{m}'].mean():.3f}; "
                    f"{g[f'auc_up_{m}'].mean():.3f} / {g[f'auc_dn_{m}'].mean():.3f}",
                    "notes": "scripts/urg_model.py; runs/urg/quality_purge.csv",
                }
            )
    return out


def main(argv: list[str]) -> None:
    rows = quality_rows()
    for p in argv:
        rows += rows_for(Path(p))
        tab = Path(p).with_suffix(".table.csv")
        if tab.exists():
            t = pd.read_csv(tab)
            for _, r in t.iterrows():
                for c in t.columns:
                    if re.search(r" (lodo|fwd)-B", c) and isinstance(r[c], str):
                        out_id = f"EXEC-URG-{Path(p).stem}-{r['size']}-{r['allowed_s']}-{c}"
                        rows.append(
                            {
                                "date": DATE,
                                "id": out_id.replace(" ", "_").replace(".", "p"),
                                "contract": "FIFO4",
                                "window": f"dev {r['days']}d, exchange clock",
                                "model_or_policy": f"{c} ({r['size']} {r['allowed_s']}s {r['arr']} {r['world']})",
                                "metric": "threshold chosen out of sample; mean diff; 95% day CI; days cheaper",
                                "value": str(r[c]),
                                "notes": f"{tab.name}",
                            }
                        )
    with OUT.open("w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=COLS)
        wr.writeheader()
        wr.writerows(rows)
    print(len(rows), "rows ->", OUT)


if __name__ == "__main__":
    main(sys.argv[1:])
