"""How large is an order against the market it trades in? (development days, 08:00-15:00 NY)

Per contract: the size of the touch (mean of the best bid and best ask size, sampled every
second: median and 10th percentile), the lots traded per second on one side, and from these what
an order of 1k to 50k DV01 is: its lots, its share of the median touch when shown whole, and the
seconds of one side's whole traded volume it equals. The clip sizes of scripts/playbook.py are
read against this table (a 5k DV01 clip is 5% of the touch in ZN and 13% in ZF).

Writes research/verify/touch_liquidity.csv.

  uv run --locked python scripts/touch_liquidity.py
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO

NY = ZoneInfo("America/New_York")
ROOTS = ("ZT", "ZF", "ZN", "ZB", "UB")
SIZES_K = (1.0, 2.5, 5.0, 10.0, 25.0, 50.0)
OUT = REPO / "research" / "verify" / "touch_liquidity.csv"


def one(root: str) -> dict[str, float]:
    touch, traded, seconds = [], 0, 0.0
    for day in dev_days():
        with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
            if f"{root}_v_0_ts" not in f.files:
                continue
            ts, qb, qa = f[f"{root}_v_0_ts"], f[f"{root}_v_0_qb"], f[f"{root}_v_0_qa"]
            tt, tsz = f[f"{root}_v_0_tt"], f[f"{root}_v_0_tsz"]
        d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
        t0 = int(d.replace(hour=8).timestamp() * 1e9)
        t1 = int(d.replace(hour=15).timestamp() * 1e9)
        i = np.clip(np.searchsorted(ts, np.arange(t0, t1, 10**9), side="right") - 1, 0, len(ts) - 1)
        touch.append((qb[i] + qa[i]) / 2)
        traded += int(tsz[(tt >= t0) & (tt < t1)].sum())
        seconds += (t1 - t0) / 1e9
    q = np.concatenate(touch)
    row = {
        "touch_median_lots": float(np.median(q)),
        "touch_p10_lots": float(np.quantile(q, 0.1)),
        "lots_per_s_one_side": traded / seconds / 2,
    }
    for k in SIZES_K:
        lots = lots_for(root, k)
        row[f"lots_{k:g}k"] = lots
        row[f"share_of_touch_{k:g}k"] = lots / row["touch_median_lots"]
        row[f"seconds_of_volume_{k:g}k"] = lots / row["lots_per_s_one_side"]
    return row


def main() -> int:
    df = pd.DataFrame({r: one(r) for r in ROOTS}).T
    df.index.name = "root"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    df.round(4).to_csv(OUT)
    print(
        f"{'':4s} {'touch med':>9s} {'P10':>6s} {'lots/s':>7s} | "
        + " ".join(f"{f'{k:g}k lots':>9s} {'touch':>6s} {'vol s':>6s}" for k in (5.0, 10.0, 50.0))
    )
    for root, r in df.iterrows():
        print(
            f"{root:4s} {r['touch_median_lots']:9.0f} {r['touch_p10_lots']:6.0f} "
            f"{r['lots_per_s_one_side']:7.1f} | "
            + " ".join(
                f"{int(r[f'lots_{k:g}k']):9d} {100 * r[f'share_of_touch_{k:g}k']:5.1f}% "
                f"{r[f'seconds_of_volume_{k:g}k']:6.0f}"
                for k in (5.0, 10.0, 50.0)
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
