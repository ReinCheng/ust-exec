"""Costs by market state with the whole distribution, and their sensitivity to an informed parent.

Reads an orders file written by ``scripts/patience.py`` (one row per order and rule; development
days only). Every order gets labels from the one-second top of book. All are causal (they use the
book up to the arrival only) except the last:

- window: the order arrived between 10 s before and 60 s after 08:30, 10:00, 13:00 or 14:00 New
  York, the usual times of US data releases, auction results and the FOMC statement. No calendar is
  used: every day's times count, so the slice is "a release may be due", not "a release was due";
- pace: the sum of absolute one-second mid changes over the five minutes before arrival, in ticks:
  calm = the lowest 60% of that contract's orders, active = the next 30%, fast = the top 10%;
- against: the mid moved two ticks or more against the order in those five minutes (a seller who
  arrives after a fall, a buyer after a rise): the order follows the trend;
- hour: New York clock hour of the arrival;
- NOT causal, used by ``informed`` only: the mid change over the 10, 60 and 300 s after arrival.

  table     <orders.parquet> [rules=B0,B1]
  informed  <orders.parquet> [rules=B0,B1]

``table``: per slice and rule the share of orders, mean, standard deviation, median, 95th and 99th
percentile, the mean of the worst 5% (CVaR-95), the share of orders that cost a tick or more, the
median and 90th-percentile time to finish, and the paired difference to B1 with a day-bootstrap
interval. ``informed``: the same orders re-weighted so that the side agrees with the later move
with probability q (0.5 = the replay as run); nothing is re-simulated.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.lifetime import dev_days
from ustexec.mbo import cache_dir, config_path
from ustexec.rules import TICK

NY = ZoneInfo("America/New_York")
KEY = ["root", "day", "t_arr", "is_buy"]
RELEASES = ((8, 30), (10, 0), (13, 0), (14, 0))
FWD_S = (10, 60, 300)
QS = (0.5, 0.55, 0.6, 0.7, 0.8)


def one_second_mid(root: str, day: str) -> tuple[np.ndarray, np.ndarray]:
    """(ts_recv ns, mid in ticks) of the front contract from the one-second top of book."""
    iid = int(min(cache_dir().glob(f"{day}_{root}.v.0_*.npy")).stem.rsplit("_", 1)[1])
    iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    files = sorted(config_path("bbo_1s").glob(f"root={root}/date={iso}/*.parquet"))
    cols = ["ts_recv", "instrument_id", "bid_px_00", "ask_px_00"]
    b = pd.concat(pd.read_parquet(f, columns=cols) for f in files)
    b = b[b["instrument_id"] == iid].sort_values("ts_recv")
    ts = b["ts_recv"].astype("int64").to_numpy()
    mid = ((b["bid_px_00"] + b["ask_px_00"]) / 2 * 1e9 / TICK[root]).to_numpy()
    return ts, mid


def labels(orders: pd.DataFrame) -> pd.DataFrame:
    """One row per (root, day, t_arr): window, pace5, back5 and the forward moves, in ticks."""
    if not set(orders["day"].unique()) <= set(dev_days()):
        raise ValueError("development days only")
    out = []
    for (root, day), g in orders.groupby(["root", "day"]):
        ts, mid = one_second_mid(str(root), str(day))
        cabs = np.concatenate([[0.0], np.cumsum(np.abs(np.diff(mid)))])
        t = np.sort(g["t_arr"].unique())
        last = len(mid) - 1
        i0 = np.clip(np.searchsorted(ts, t, side="right") - 1, 0, last)
        i5 = np.clip(np.searchsorted(ts, t - 300 * 10**9, side="right") - 1, 0, last)
        row = {
            "root": root,
            "day": day,
            "t_arr": t,
            "pace5": cabs[i0] - cabs[i5],
            "back5": mid[i0] - mid[i5],
        }
        for h in FWD_S:
            ih = np.clip(np.searchsorted(ts, t + h * 10**9, side="right") - 1, 0, last)
            row[f"fwd{h}"] = mid[ih] - mid[i0]
        clock = [datetime.fromtimestamp(x / 1e9, NY) for x in t]
        secs = np.array([c.hour * 3600 + c.minute * 60 + c.second for c in clock])
        row["hour"] = np.array([c.hour for c in clock])
        row["window"] = np.any(
            [
                (secs >= h * 3600 + m * 60 - 10) & (secs <= h * 3600 + m * 60 + 60)
                for h, m in RELEASES
            ],
            axis=0,
        )
        out.append(pd.DataFrame(row))
    return pd.concat(out, ignore_index=True)


def wide(orders: pd.DataFrame, rules: list[str]) -> pd.DataFrame:
    """One row per order: cost and duration per rule, plus the labels."""
    o = orders[orders["rule"].isin(rules)]
    cost = o.pivot_table(index=KEY, columns="rule", values="cost_ticks").dropna()
    dur = o.pivot_table(index=KEY, columns="rule", values="dur_s").reindex(cost.index)
    w = cost.add_prefix("cost_").join(dur.add_prefix("dur_")).reset_index()
    w = w.merge(labels(orders), on=["root", "day", "t_arr"], how="left")
    side = np.where(w["is_buy"], 1.0, -1.0)
    w["against5"] = side * w["back5"]  # > 0: the mid moved against the order before it arrived
    for h in FWD_S:
        w[f"adverse{h}"] = side * w[f"fwd{h}"]  # > 0: it moved against the order afterwards
    rank = w.groupby("root")["pace5"].rank(pct=True, method="first")
    w["pace"] = np.where(rank <= 0.6, "calm", np.where(rank <= 0.9, "active", "fast"))
    return w


def _boot(
    d: np.ndarray, days: np.ndarray, weights: np.ndarray | None = None
) -> tuple[float, float]:
    rng = np.random.default_rng(0)
    wt = np.ones(len(d)) if weights is None else weights
    by = pd.DataFrame({"s": d * wt, "n": wt}).groupby(days).sum().to_numpy()
    idx = rng.integers(0, len(by), size=(2000, len(by)))
    r = by[idx, 0].sum(axis=1) / by[idx, 1].sum(axis=1)
    return float(np.quantile(r, 0.025)), float(np.quantile(r, 0.975))


def table(path: Path, rules: list[str]) -> None:
    w = wide(pd.read_parquet(path), rules)
    slices: list[tuple[str, np.ndarray]] = [
        ("all orders", np.ones(len(w), bool)),
        ("pace: calm (lowest 60%)", (w["pace"] == "calm").to_numpy()),
        ("pace: active (next 30%)", (w["pace"] == "active").to_numpy()),
        ("pace: fast (top 10%)", (w["pace"] == "fast").to_numpy()),
        ("a release may be due", w["window"].to_numpy()),
        ("no release due", ~w["window"].to_numpy()),
        ("price ran 2+ ticks against the order", (w["against5"] >= 2).to_numpy()),
        ("price ran 2+ ticks with the order", (w["against5"] <= -2).to_numpy()),
        ("08:00-09:00", (w["hour"] == 8).to_numpy()),
        ("09:00-11:00", w["hour"].isin([9, 10]).to_numpy()),
        ("11:00-13:00", w["hour"].isin([11, 12]).to_numpy()),
        ("13:00-15:00", w["hour"].isin([13, 14]).to_numpy()),
    ]
    days = w["day"].to_numpy()
    print(f"== {path.stem.removeprefix('orders_')}: {len(w)} orders, cost in ticks vs the arrival")
    head = (
        f"{'rule':9s} {'mean':>7s} {'sd':>6s} {'P50':>6s} {'P95':>6s} {'P99':>6s} {'CVaR95':>7s} "
        f"{'>=1 tick':>8s} {'med s':>6s} {'90% s':>6s} {'minus B1 [95% by day]':>28s}"
    )
    for label, m in slices:
        print(f"\n{label}: {m.mean():.1%} of orders ({int(m.sum())})")
        print(head)
        for r in rules:
            c = w.loc[m, f"cost_{r}"].to_numpy()
            du = w.loc[m, f"dur_{r}"]
            p50, p95, p99 = np.quantile(c, [0.5, 0.95, 0.99])
            cvar = float(np.sort(c)[int(np.ceil(0.95 * len(c))) :].mean())
            d = c - w.loc[m, "cost_B1"].to_numpy()
            lo, hi = _boot(d, days[m])
            print(
                f"{r:9s} {c.mean():7.4f} {c.std():6.3f} {p50:6.2f} {p95:6.2f} {p99:6.2f} "
                f"{cvar:7.3f} {np.mean(c >= 1.0):8.2%} {du.median():6.1f} {du.quantile(0.9):6.1f} "
                f"{d.mean():+9.4f} [{lo:+.4f}, {hi:+.4f}]"
            )


def informed(path: Path, rules: list[str]) -> None:
    w = wide(pd.read_parquet(path), rules)
    days = w["day"].to_numpy()
    print(
        f"== {path.stem.removeprefix('orders_')}: {len(w)} orders re-weighted so that the side "
        "agrees with the later mid move with probability q"
    )
    for h in FWD_S:
        adv = w[f"adverse{h}"].to_numpy()
        print(
            f"\nmove over the {h} s after arrival (moved against {np.mean(adv > 0):.1%}, with "
            f"{np.mean(adv < 0):.1%}, flat {np.mean(adv == 0):.1%})"
        )
        print(
            f"{'q':>5s} {'drift':>7s} "
            + " ".join(f"{r:>9s}" for r in rules)
            + "   "
            + "  ".join(f"{r + ' minus B1 [95% by day]':>36s}" for r in rules if r != "B1")
        )
        for q in QS:
            wt = np.where(adv > 0, q, np.where(adv < 0, 1 - q, 0.5))
            line = f"{q:5.2f} {np.average(adv, weights=wt):+7.3f} "
            line += " ".join(f"{np.average(w[f'cost_{r}'], weights=wt):9.4f}" for r in rules)
            line += "   "
            for r in rules:
                if r == "B1":
                    continue
                d = (w[f"cost_{r}"] - w["cost_B1"]).to_numpy()
                lo, hi = _boot(d, days, wt)
                line += f"  {np.average(d, weights=wt):+15.4f} [{lo:+.4f}, {hi:+.4f}]"
            print(line)


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] in ("table", "informed"):
        rules = argv[2].split(",") if len(argv) > 2 else ["B0", "B1"]
        if "B1" not in rules:
            rules.append("B1")
        (table if argv[0] == "table" else informed)(Path(argv[1]), rules)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
