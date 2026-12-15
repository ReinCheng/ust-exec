"""Paired B2 simulator checks on the first N development days, with clock arrivals.

Run from the worktree root with OMP_NUM_THREADS=1 ./py scripts/simfix_measure.py --days 3.
Omit --days for the full development split. No cache building or model fitting.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import partial

import numpy as np
import pandas as pd
from playbook import boot
from replay_b0 import arrivals, race_probs

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import cache_dir, event_cache_dir
from ustexec.rules import TICK, b2
from ustexec.sim import VOrder, run

ROOTS = ("ZN", "ZF", "ZB", "UB")
SIZES_K = (1, 50)
RACE_Q = 0.7  # existing replay_b0.RACE "or70" setting, fixed across roots and sizes


def cost_ticks(o: VOrder) -> float:
    return (1 if o.is_buy else -1) * (o.cash / o.total - o.micro0) if o.done else np.nan


def one(job: tuple[str, str]) -> pd.DataFrame:
    day, root = job
    if day not in dev_days() or not "20261029" <= day <= "20261120":
        raise ValueError("development days only")
    print(f"{day} {root} scoring race model", flush=True)
    # load_day and load_event_ts would build caches on a miss. Only open existing files.
    pattern = f"{day}_{root}.v.0_*.npy"
    (path,) = cache_dir().glob(pattern)
    recs = np.load(path, mmap_mode="r")
    ts_event = np.load(event_cache_dir() / path.name, mmap_mode="r")
    replay = partial(
        run,
        recs,
        TICK[root],
        latency_ns=1_000_000,
        ts_event=ts_event,
        wake_exact=True,
        skip_aggr_fills=True,
        race_prob=race_probs(day, root, recs),
    )
    rows = []
    for size_k in SIZES_K:
        print(f"{day} {root} {size_k}k replay", flush=True)
        lots = lots_for(root, size_k)
        orders = arrivals(day, root, 2, 2, [lots], 120.0)
        base = b2(root, lots, 1800, "RK")
        model = replace(base, name="B2+race", race_q=RACE_Q, race_mode="or")

        old = replay(orders, [base], every_event=False, stage_race=False)
        off = replay(orders, [model], every_event=True, stage_race=False)
        # With every_event, the other policy cannot wake or suppress a decision.
        both = replay(orders, [base, model], every_event=True, stage_race=True)
        for key, before, after, disabled, enabled in zip(
            sorted(orders), old, both[::2], off, both[1::2], strict=True
        ):
            if any((o.t_arr, o.is_buy, o.total) != key for o in (before, after, disabled, enabled)):
                raise ValueError("misaligned replay orders")
            if replace(disabled, policy=base) != after:
                raise ValueError("the disabled race hook should reproduce plain B2 on every event")
            for label, a, b in (("B2", before, after), ("B2+race", disabled, enabled)):
                rows.append((day, root, size_k, label, cost_ticks(a), cost_ticks(b)))
    return pd.DataFrame(rows, columns=["day", "root", "size_k", "policy", "off", "on"])


def summarize(df: pd.DataFrame) -> None:
    print("cost_ticks per lot, paired means and 95% whole-day bootstrap intervals")
    for (size, policy), cell in df.groupby(["size_k", "policy"]):
        costs = cell.set_index("day")[["off", "on"]].dropna()
        delta = costs.on - costs.off
        print(f"{size}k {policy} paired={len(costs)}/{len(cell)} changed_cost={delta.ne(0).sum()}")
        for label, values in (("off", costs.off), ("on", costs.on), ("on-off", delta)):
            lo, hi = boot(values)
            print(f"  {label:6} {values.mean():+.8f} [{lo:+.8f}, {hi:+.8f}]")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, choices=range(1, 18), default=17)
    ap.add_argument("--workers", type=int, choices=(1, 2), default=2)
    args = ap.parse_args()
    days = dev_days()
    if len(set(days)) != 17 or days != sorted(set(days)):
        raise ValueError("expected the 17 fixed development days")
    days = days[: args.days]
    print("RK, 1800 s, 1 ms, clock arrivals, race or70", *days, flush=True)
    jobs = [(day, root) for day in days for root in ROOTS]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        summarize(pd.concat(pool.map(one, jobs), ignore_index=True))


if __name__ == "__main__":
    main()
