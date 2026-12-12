"""Replay B0 and variants on MBO days. Output: one row per virtual order (runs/, not committed)."""

from __future__ import annotations

import argparse
import random
import time
import tomllib
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from ustexec.mbo import REPO, load_day
from ustexec.sim import Policy, next_mid_dir, run

NY = ZoneInfo("America/New_York")
TICK = {
    "ZT": 3_906_250,
    "ZF": 7_812_500,
    "ZN": 15_625_000,
    "TN": 15_625_000,
    "ZB": 31_250_000,
    "UB": 31_250_000,
}
# Front-contract futures DV01, USD per contract per bp (CTD / conversion factor, median 2026-10-29..12-11,
# from ust-alpha's basis pipeline). Used to turn DV01 targets into contracts.
DV01_USD = {"ZT": 36.2, "ZF": 41.0, "ZN": 61.6, "TN": 82.7, "ZB": 127.7, "UB": 162.2}
TICK_USD = {"ZT": 7.8125, "ZF": 7.8125, "ZN": 15.625, "TN": 15.625, "ZB": 31.25, "UB": 31.25}
SIZES = {
    "ZT": [5, 50, 250],
    "ZF": [10, 100, 500],
    "ZN": [10, 100, 500],
    "TN": [10, 100, 500],
    "ZB": [10, 50, 200],
    "UB": [10, 50, 200],
}

# B0's parameters are the desk's and stay private (private/desk_algo.toml, git-ignored).
_B0 = tomllib.loads((REPO / "private" / "desk_algo.toml").read_text())["b0"]
TH, STOP = float(_B0["imbalance_threshold"]), float(_B0["stop_ticks"])

POLICIES = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("B0_exclown", theta=TH, stop_ticks=STOP, include_own=False),
    Policy("th-0.10", theta=TH - 0.10, stop_ticks=STOP),
    Policy("th-0.05", theta=TH - 0.05, stop_ticks=STOP),
    Policy("th+0.05", theta=TH + 0.05, stop_ticks=STOP),
    Policy("keep_on_miss", theta=TH, stop_ticks=STOP, keep_on_miss=True),
    Policy("size_k1.5", theta=TH, stop_ticks=STOP, size_k=1.5),
    Policy("stop2", theta=TH, stop_ticks=2.0),
    Policy("stop3", theta=TH, stop_ticks=3.0),
    Policy("cross_now", theta=0.0, stop_ticks=STOP),
    Policy("ORACLE_next_move", theta=TH, stop_ticks=STOP, oracle=True),  # look-ahead upper bound
]


def arrivals(
    day: str, root: str, every_min: int, seed: int, sizes: list[int] | None = None
) -> list[tuple[int, bool, int]]:
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    rng = random.Random(f"{seed}-{day}-{root}")
    out = []
    t = d.replace(hour=8)
    end = d.replace(hour=14, minute=56)
    while t < end:
        jitter = timedelta(seconds=rng.uniform(0, 60))  # avoid exact clock marks
        ns = int((t + jitter).timestamp() * 1e9)
        for size in sizes or SIZES[root]:
            out.append((ns, True, size))
            out.append((ns, False, size))
        t += timedelta(minutes=every_min)
    return out


def one_day(
    args: tuple[str, str, int, int, int, list[int] | None, list[str] | None],
) -> pd.DataFrame:
    day, symbol, every, seed, lat_us, sizes, names = args
    root = symbol.split(".")[0]
    t0 = time.time()
    d = load_day(day, symbol)
    arr = arrivals(day, root, every, seed, sizes)
    pols = [p for p in POLICIES if names is None or p.name in names]
    nd = next_mid_dir(d.recs)
    orders = run(d.recs, TICK[root], arr, pols, latency_ns=lat_us * 1000, next_dir=nd)
    rows = []
    for o in orders:
        if not o.started or o.rem > 0:
            continue
        avg = o.cash / o.total
        sign = 1.0 if o.is_buy else -1.0
        rows.append(
            {
                "day": day,
                "symbol": symbol,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "size": o.total,
                "policy": o.policy.name,
                "cost_ticks": sign * (avg - o.mid0),
                "cost_vs_micro_ticks": sign * (avg - o.micro0),
                "passive_share": o.passive_qty / o.total,
                "n_ioc": o.n_ioc,
                "n_miss": o.n_miss,
                "n_join": o.n_join,
                "stopped": o.stopped,
                "timed_out": o.timed_out,
                "dur_s": (o.t_done - o.t_arr) / 1e9,
            }
        )
    print(f"{day} {symbol}: {len(rows)} orders in {time.time() - t0:.0f}s", flush=True)
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="ZN.v.0")
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--every", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--latency-us", type=int, default=1000)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dv01-k", type=float, nargs="+", help="order sizes in USD thousands of DV01")
    ap.add_argument("--policies", nargs="+", help="only these policy names")
    a = ap.parse_args()
    root = a.symbol.split(".")[0]
    sizes = [max(1, round(k * 1000 / DV01_USD[root])) for k in a.dv01_k] if a.dv01_k else None
    jobs = [(d, a.symbol, a.every, a.seed, a.latency_us, sizes, a.policies) for d in a.days]
    with ProcessPoolExecutor(a.workers) as ex:
        df = pd.concat(list(ex.map(one_day, jobs)), ignore_index=True)
    out = REPO / "runs" / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    print("wrote", out.relative_to(REPO), len(df))


if __name__ == "__main__":
    main()
