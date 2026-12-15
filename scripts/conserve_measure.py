"""Compare conserved B2v and T5v on the first N development days, clock arrivals.

OMP_NUM_THREADS=1 ./py -u scripts/conserve_measure.py --days 3 --workers 2 > runs/simfix/conserve.csv

CSV on stdout, progress on stderr. Costs are side-signed ticks per lot vs arrival
microprice. Tail is an order's own cost >= 2 ticks. worse_by_2 is a paired gap >= 2.
RK uses calibrated passive adds, R0 allows aggressor residuals only, and full
gives all crossing adds credit (optimistic).
Intervals resample whole days. Signs count days by the sign of the daily mean.
Off and on toggle lone_level_share and recheck_hold together. The last columns
measure the paired change in each metric, including changes in the cost gaps.
"""

from __future__ import annotations

import argparse
import csv
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from itertools import batched
from time import monotonic

import numpy as np
import pandas as pd
from playbook import boot
from replay_b0 import arrivals

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import cache_dir, event_cache_dir
from ustexec.rules import T5_CLIP, TICK, b2, rule
from ustexec.sim import Policy, run

ROOTS = ("ZN", "ZF", "ZB", "UB")
WORLDS = ("RK", "R0", "full")
ALLOWED_S = 1800


def policies(root: str, size_k: int) -> list[tuple[str, Policy]]:
    lots = lots_for(root, size_k)
    out = []
    for world in WORLDS:
        base = replace(rule("B0", root, world), timer=True, horizon_s=ALLOWED_S)
        standard = b2(root, lots, ALLOWED_S, world)
        out.append((world, base))
        out.append((world, replace(standard, name="B2v", conserve=2)))
        if size_k == 50:
            touch = b2(root, lots, ALLOWED_S, world, clip_lots=T5_CLIP[root])
            out.append((world, replace(touch, name="T5v", conserve=2)))
    return out


def one(job: tuple[str, str]) -> pd.DataFrame:
    day, root = job
    if day not in dev_days() or not "20261029" <= day <= "20261120":
        raise ValueError("development days only")
    # A missing cache must never trigger a build.
    (path,) = cache_dir().glob(f"{day}_{root}.v.0_*.npy")
    recs = np.load(path, mmap_mode="r")
    clock = np.load(event_cache_dir() / path.name, mmap_mode="r")
    start = monotonic()
    rows = []
    # Share a record pass across worlds and sizes with identical policies. The
    # 50k pass alone includes T5v. Each switch setting has its own replay.
    for sizes in ((50,), (10, 25)):
        by_lots = {lots_for(root, k): k for k in sizes}
        variants = policies(root, sizes[0])
        if any(policies(root, k) != variants for k in sizes[1:]):
            raise ValueError("cannot share policies across sizes")
        pols = [p for _, p in variants]
        keys = sorted(arrivals(day, root, 2, 2, list(by_lots), 120.0))
        if len(set(keys)) != len(keys) or len(keys) != 416 * len(sizes):
            raise ValueError("expected 416 distinct arrivals per size")
        for enabled in (False, True):
            print(day, root, sizes, "fixes", enabled, file=sys.stderr, flush=True)
            orders = run(
                recs,
                TICK[root],
                keys,
                pols,
                latency_ns=1_000_000,
                ts_event=clock,
                wake_exact=True,
                skip_aggr_fills=True,
                lone_level_share=enabled,
                recheck_hold=enabled,
            )
            for key, group in zip(keys, batched(orders, len(pols), strict=True), strict=True):
                for (world, p), o in zip(variants, group, strict=True):
                    if (o.t_arr, o.is_buy, o.total) != key or o.policy is not p or not o.done:
                        raise ValueError(f"misaligned or unfinished order on {day} {root}")
                    cost = (1 if o.is_buy else -1) * (o.cash / o.total - o.micro0)
                    rows.append(
                        {
                            "day": day,
                            "root": root,
                            "size_k": by_lots[o.total],
                            "world": world,
                            "t_arr": o.t_arr,
                            "buy": o.is_buy,
                            "enabled": enabled,
                            "rule": p.name,
                            "cost_ticks": cost,
                            "stop": o.stopped,
                        }
                    )
    print(day, root, f"complete in {monotonic() - start:.1f}s", file=sys.stderr, flush=True)
    return pd.DataFrame(rows)


def metrics(data: pd.DataFrame, a: str, b: str, *, enabled: bool) -> dict[str, pd.Series]:
    """Keep each per-order metric on the same paired index until resampling."""
    costs = data["cost_ticks"][enabled].astype(float)
    stops = data["stop"][enabled].astype(float) * 100
    tail = costs.ge(2).astype(float) * 100
    delta = costs[a] - costs[b]
    return {
        "delta_ticks": delta,
        "worse_by_2_pct": delta.ge(2).astype(float) * 100,
        f"{a}_tail_pct": tail[a],
        f"{b}_tail_pct": tail[b],
        "delta_tail_pp": tail[a] - tail[b],
        f"{a}_stop_pct": stops[a],
        f"{b}_stop_pct": stops[b],
        "delta_stop_pp": stops[a] - stops[b],
    }


def estimate(values: pd.Series) -> list[str | int]:
    lo, hi = boot(values)
    daily = values.groupby(level="day").mean()
    return [
        f"{values.mean():+.8f}",
        f"{lo:+.8f}",
        f"{hi:+.8f}",
        int((daily < 0).sum()),
        int((daily == 0).sum()),
        int((daily > 0).sum()),
    ]


def summarize(df: pd.DataFrame, days: list[str]) -> None:
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        [
            "world",
            "root",
            "size_k",
            "comparison",
            "metric",
            "pairs",
            *(
                f"{arm}_{stat}"
                for arm in ("off", "on", "on_minus_off")
                for stat in ("mean", "lo95", "hi95", "days_neg", "days_zero", "days_pos")
            ),
        ]
    )
    for (world, size), cell in df.groupby(["world", "size_k"], sort=False):
        wide = cell.pivot(
            index=["day", "root", "t_arr", "buy"],
            columns=["enabled", "rule"],
            values=["cost_ticks", "stop"],
        )
        counts = wide.groupby(level=["day", "root"]).size()
        if (
            wide.isna().any().any()
            or set(counts.index) != {(d, r) for d in days for r in ROOTS}
            or not counts.eq(416).all()
        ):
            raise ValueError(f"incomplete paired cell {world} {size}k")
        comparisons = [("B2v", "B0")]
        if size == 50:
            comparisons.append(("T5v", "B2v"))
        for root in ("all", *ROOTS):
            data = wide if root == "all" else wide[wide.index.get_level_values("root") == root]
            for a, b in comparisons:
                off = metrics(data, a, b, enabled=False)
                on = metrics(data, a, b, enabled=True)
                for metric in off:
                    writer.writerow(
                        [
                            world,
                            root,
                            size,
                            f"{a}-{b}",
                            metric,
                            len(data),
                            *estimate(off[metric]),
                            *estimate(on[metric]),
                            *estimate(on[metric] - off[metric]),
                        ]
                    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, choices=range(1, 18), default=17)
    ap.add_argument("--workers", type=int, choices=(1, 2), default=2)
    args = ap.parse_args()
    days = dev_days()
    if len(set(days)) != 17 or days != sorted(set(days)):
        raise ValueError("expected the 17 fixed development days")
    days = days[: args.days]
    print("1800 s, 1 ms, clock arrivals", *days, file=sys.stderr, flush=True)
    jobs = [(day, root) for root in ROOTS for day in days]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        results = pd.concat(pool.map(one, jobs), ignore_index=True)
    summarize(results, days)


if __name__ == "__main__":
    main()
