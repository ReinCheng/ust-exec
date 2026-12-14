"""Different arrivals and prints-only stress for the entry experiment. Development days only.

Use local caches only. No desk inputs. Replays share one engine pass, but each parent and
rule has its own queue and quantity. The comparison disables the private stop on all arms.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime
from random import Random
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.mbo import REPO
from ustexec.rules import DV01_USD, TICK
from ustexec.sim import Policy, run

ROOTS = ("ZN", "ZF", "ZB", "UB")
OUT = REPO / "runs/entry_dev/prints"
DAYS = tuple((REPO / "runs/wave1/dev_days.txt").read_text().split())


def check_day(day: str) -> None:
    if day not in DAYS or not "20261029" <= day <= "20261121" or not day.isdecimal():
        raise ValueError("development days only")


def stress_rules() -> list[Policy]:
    rules = []
    for horizon_s in (300, 1800):
        base = Policy(
            f"B1_{horizon_s}",
            theta=1.01,
            stop_ticks=float("inf"),
            improve_wide=True,
            timer=True,
            horizon_s=horizon_s,
            tt_needs_front=True,
            crossadd_credit=0.0,
            resid_sure=False,
        )
        rules.extend(
            [
                base,
                replace(base, name=f"fresh300_{horizon_s}", fresh_wait_s=300.0),
                replace(base, name=f"fresh30_{horizon_s}", fresh_wait_s=30.0),
                replace(
                    base,
                    name=f"hyst180q25s0_{horizon_s}",
                    hyst_s=180.0,
                    hyst_front=0.25,
                    hyst_settle_ms=0.0,
                ),
            ]
        )
    return rules


def replay(pair: tuple[str, str]) -> str:
    day, root = pair
    check_day(day)
    file = OUT / f"{day}_{root}.parquet"
    if file.exists():
        return file.stem
    cache = REPO / "runs/cache"
    (path,) = (cache / "mbo").glob(f"{day}_{root}.v.0_*.npy")
    recs = np.load(path, mmap_mode="r")
    ev = np.load(cache / "mbo_ev" / path.name, mmap_mode="r")
    rng = Random(f"71-{day}-{root}")
    start = datetime.strptime(day, "%Y%m%d").replace(hour=8, tzinfo=ZoneInfo("America/New_York"))
    times = [
        int(start.timestamp()) * 10**9 + m * 60 * 10**9 + rng.randrange(60 * 10**9)
        for m in range(416)
    ]
    arrivals = [(t, buy, round(1000 / DV01_USD[root])) for t in times for buy in (False, True)]
    policies = stress_rules()
    orders = run(
        recs,
        TICK[root],
        arrivals,
        policies,
        latency_ns=1_000_000,
        ts_event=ev,
        wake_exact=True,
        skip_aggr_fills=True,
    )
    if len(orders) != len(arrivals) * len(policies) or any(
        not o.started or o.rem or o.src.get("bookout", 0) for o in orders
    ):
        raise ValueError(f"unfilled or missing depth on {pair}")
    df = pd.DataFrame(
        [
            {
                "day": day,
                "root": root,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "lots": o.total,
                "rule": o.policy.name,
                "dur_s": (o.t_done - o.t_arr) / 1e9,
                "timed_out": o.timed_out,
                "lots_aggr": o.src.get("aggr", 0),
                "cost_ticks": (1 if o.is_buy else -1) * (o.cash / o.total - o.micro0),
            }
            for o in orders
        ]
    )
    df.to_parquet(file)
    return file.stem


def main() -> None:
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(10) as pool:
        for name in pool.map(replay, [(d, r) for d in DAYS for r in ROOTS]):
            print(name, flush=True)


if __name__ == "__main__":
    main()
