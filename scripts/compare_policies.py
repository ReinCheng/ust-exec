"""Paired comparison of each policy against B0 on the same arrivals (day-clustered)."""

from __future__ import annotations

import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

NY = ZoneInfo("America/New_York")


def main(path: str, base: str = "B0") -> None:
    d = pd.read_parquet(REPO / "runs" / path)
    key = ["day", "t_arr", "is_buy", "size"]
    w = d.pivot_table(index=key, columns="policy", values="cost_ticks").dropna()
    hour = pd.to_datetime(w.index.get_level_values("t_arr"), utc=True).tz_convert(NY).hour
    days = w.index.get_level_values("day")
    print(f"{path}: {len(w):,} paired arrivals, {days.nunique()} days\n")
    rows = []
    for size in [*sorted(w.index.get_level_values("size").unique()), "all"]:
        ws = w if size == "all" else w[w.index.get_level_values("size") == size]
        ds = ws.index.get_level_values("day")
        hs = hour if size == "all" else hour[w.index.get_level_values("size") == size]
        for pol in w.columns:
            diff = ws[base] - ws[pol]  # > 0: policy cheaper than B0
            per_day = diff.groupby(ds).mean()
            t = (
                per_day.mean() / (per_day.std(ddof=1) / np.sqrt(len(per_day)))
                if per_day.std() > 0
                else np.nan
            )
            buckets = diff.groupby([ds, hs]).mean()  # day x hour buckets
            rows.append(
                {
                    "size": size,
                    "policy": pol,
                    "cost_ticks": ws[pol].mean(),
                    "gain_vs_B0": diff.mean(),
                    "t_day": t,
                    "days_better": (per_day > 0).mean(),
                    "day_hour_better": (buckets > 0).mean(),
                    "orders_better": (diff > 1e-9).mean(),
                    "orders_same": (diff.abs() <= 1e-9).mean(),
                    "p95_cost": ws[pol].quantile(0.95),
                }
            )
    out = pd.DataFrame(rows).round(4)
    pd.set_option("display.width", 220)
    print(out.to_string(index=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
