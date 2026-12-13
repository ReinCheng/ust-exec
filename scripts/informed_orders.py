"""How informed must the parent orders be for the imbalance cross (B0) to beat never-cross (B1)?

The replays use uninformed parents: a buy and a sell at every arrival time. Here we re-weight those
same orders so that the side agrees with the realised mid move over the next H seconds with
probability q (q = 0.5 is the replay as run; q = 1 is perfect foresight of the direction). The move
is taken from the one-second top of book. Nothing is re-simulated, and development days only.
"""

from __future__ import annotations

import sys

import databento as db
import numpy as np
import pandas as pd

from ustexec.mbo import REPO, config_path

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import TICK

ROOTS = ["ZN", "ZF", "ZB", "UB", "ZT"]
FIFO = ["ZN", "ZF", "ZB", "UB"]
HORIZONS = [10, 60, 300]
QS = [0.5, 0.52, 0.55, 0.6, 0.7, 0.8, 1.0]
KEY = ["day", "t_arr", "is_buy", "size"]


def future_moves(root: str, days: list[str], t_arr: pd.Series) -> pd.DataFrame:
    """Mid change in ticks over each horizon after each (day, t_arr), from bbo-1s."""
    out = []
    for day in days:
        iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        store = db.DBNStore.from_file(config_path("mbo") / f"{day}.dbn.zst")
        iid = int(store.metadata.mappings[f"{root}.v.0"][0]["symbol"])
        files = list(config_path("bbo_1s").glob(f"root={root}/date={iso}/*.parquet"))
        b = pd.concat(
            pd.read_parquet(f, columns=["ts_recv", "instrument_id", "bid_px_00", "ask_px_00"])
            for f in files
        )
        b = b[b["instrument_id"] == iid].sort_values("ts_recv")
        ts = b["ts_recv"].astype("int64").to_numpy()
        mid = ((b["bid_px_00"] + b["ask_px_00"]) / 2 * 1e9 / TICK[root]).to_numpy()
        t = np.sort(t_arr[t_arr.index.get_level_values("day") == day].unique())
        i0 = np.searchsorted(ts, t, side="right") - 1
        row = {"day": day, "t_arr": t}
        for h in HORIZONS:
            ih = np.searchsorted(ts, t + h * 1_000_000_000, side="right") - 1
            row[f"move_{h}"] = mid[np.clip(ih, 0, len(mid) - 1)] - mid[np.clip(i0, 0, len(mid) - 1)]
        out.append(pd.DataFrame(row))
    return pd.concat(out, ignore_index=True)


def main(path: str = "final_check", col: str = "cost_vs_micro_ticks") -> None:
    rows = []
    for root in ROOTS:
        d = pd.read_parquet(REPO / "runs" / path / f"dev_{root}.parquet")
        d = d[d["policy"].isin(["B0", "wide_never"])]
        w = d.pivot_table(index=KEY, columns="policy", values=col).dropna().reset_index()
        t_arr = w.set_index(["day"])["t_arr"]
        mv = future_moves(root, sorted(w["day"].unique()), t_arr)
        w = w.merge(mv, on=["day", "t_arr"], how="left")
        side = np.where(w["is_buy"], 1.0, -1.0)
        for h in HORIZONS:
            signed = (
                side * w[f"move_{h}"].to_numpy()
            )  # > 0: the market then moved against the order
            for q in QS:
                wt = np.where(signed > 0, q, np.where(signed < 0, 1 - q, 0.5))
                for size, g in w.assign(wt=wt, signed=signed).groupby("size"):
                    b0 = np.average(g["B0"], weights=g["wt"])
                    b1 = np.average(g["wide_never"], weights=g["wt"])
                    rows.append(
                        {
                            "root": root,
                            "size": size,
                            "h": h,
                            "q": q,
                            "B0": b0,
                            "B1": b1,
                            "drift_ticks": np.average(g["signed"], weights=g["wt"]),
                        }
                    )
    r = pd.DataFrame(rows)
    r["cut_pct"] = 100 * (1 - r["B1"] / r["B0"])
    r["diff_ticks"] = r["B0"] - r["B1"]  # > 0: B1 cheaper
    out = REPO / "research" / "verify"
    out.mkdir(parents=True, exist_ok=True)
    r.round(5).to_csv(out / "informed_orders.csv", index=False)
    pd.set_option("display.width", 220)
    f = r[r["root"].isin(FIFO)]
    for h in HORIZONS:
        g = (
            f[f["h"] == h]
            .groupby("q")
            .agg(
                B0=("B0", "mean"),
                B1=("B1", "mean"),
                diff_ticks=("diff_ticks", "mean"),
                drift_ticks=("drift_ticks", "mean"),
                cells_B1_better=("diff_ticks", lambda x: (x > 0).mean()),
            )
        )
        print(f"FIFO contracts, side agrees with the {h}s move with probability q (cost in ticks):")
        print(g.round(4).to_string())
    print("By contract at the 60 s horizon, B0 - B1 in ticks (positive: B1 cheaper):")
    print(
        r[r["h"] == 60]
        .pivot_table(index="q", columns="root", values="diff_ticks")
        .round(4)
        .to_string()
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
