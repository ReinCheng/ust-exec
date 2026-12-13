#!/usr/bin/env python3
"""Checks made for research/VERIFY_CODEX_2026-12-13.md. Development days only, four FIFO contracts.

  run    replay B0 and B1 under deadlines from 10 s to 30 minutes, three repaired-B0 variants
         (limit cross, faster re-join, keep the resting order) and a mix that works as B1 and
         hands over to B0's cross after a share of the time allowed
  table  print the tables of sections 4.2, 4.6 and 6 of the report
  stored print sections 4.1 and 4.4 from the stored per-order results (no replay; the test-day
         files are re-aggregated, never re-run)

Usage:
  uv run --locked python scripts/deadline_check.py run runs/verify/deadline_check.parquet
  uv run --locked python scripts/deadline_check.py table runs/verify/deadline_check.parquet
  uv run --locked python scripts/deadline_check.py stored runs

Arrivals are those of the stored references (seed 2, 300 s jitter), so the 30-minute rows equal
`runs/base2`. Cost is against the weighted mid at arrival, in ticks an order. Intervals resample
days (2,000 draws, the same seed for every comparison), equal weight across contracts.
"""

from __future__ import annotations

import dataclasses
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_b0 import arrivals

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import load_day
from ustexec.rules import DV01_USD, TICK, TICK_USD, rule
from ustexec.sim import Policy, VOrder, run

ROOTS = ("ZN", "ZF", "ZB", "UB")
WORLDS = ("RK", "R0")
DEADLINES_S = (10, 30, 60, 120, 300, 1800)
MIX_DEADLINES_S = (30, 60, 120, 300)
MIX_SHARES_PCT = (25, 50, 75)
SIZES_K = (1, 2.5, 5, 10, 25, 50)
KEY = ["root", "day", "t_arr", "is_buy", "size"]
COLS = [*KEY, "world", "rule", "deadline_s", "cost_ticks", "dur_s", "timed_out"]


def _named(base: Policy, world: str, name: str, deadline_s: int, **changes: object) -> Policy:
    return dataclasses.replace(
        base, name=f"{world}|{name}|{deadline_s}", horizon_s=float(deadline_s), **changes
    )


def policies(root: str) -> tuple[list[Policy], list[Policy]]:
    """(rules run at 1k-5k under every deadline, rules run at all six sizes with 30 minutes)."""
    by_deadline, by_size = [], []
    for w in WORLDS:
        b0, b1 = rule("B0", root, w), rule("B1", root, w)
        for h in DEADLINES_S:
            by_deadline += [_named(b0, w, "B0", h), _named(b1, w, "B1", h)]
        for h in MIX_DEADLINES_S:
            by_deadline += [
                _named(b1, w, f"mix{f}", h, switch_s=h * f / 100, switch_theta=b0.theta)
                for f in MIX_SHARES_PCT
            ]
        by_size += [
            _named(b0, w, "B0", 1800),
            _named(b1, w, "B1", 1800),
            _named(b0, w, "B0_limit", 1800, limit_far=True),
            _named(b0, w, "B0_fast", 1800, fast_rejoin=True),
            _named(b0, w, "B0_keep", 1800, partial_keep=True),
        ]
    return by_deadline, by_size


def _rows(day: str, root: str, orders: list[VOrder], part: str) -> list[tuple[object, ...]]:
    out: list[tuple[object, ...]] = []
    for o in orders:
        if not o.started or o.rem > 0:
            continue
        world, name, h = o.policy.name.split("|")
        sign = 1.0 if o.is_buy else -1.0
        cost = sign * (o.cash / o.total - o.micro0)
        dur = (o.t_done - o.t_arr) / 1e9
        out.append(
            (root, day, o.t_arr, o.is_buy, o.total, world, name, int(h), cost, dur, o.timed_out)
        )
    return [(*r, part) for r in out]


def one(job: tuple[str, str]) -> pd.DataFrame:
    day, root = job
    recs = load_day(day, f"{root}.v.0").recs
    by_deadline, by_size = policies(root)
    lots = [lots_for(root, k) for k in SIZES_K]
    rows = _rows(
        day,
        root,
        run(
            recs,
            TICK[root],
            arrivals(day, root, 5, 2, lots[:3], 300.0),
            by_deadline,
            latency_ns=1_000_000,
        ),
        "deadline",
    )
    rows += _rows(
        day,
        root,
        run(
            recs, TICK[root], arrivals(day, root, 5, 2, lots, 300.0), by_size, latency_ns=1_000_000
        ),
        "size",
    )
    return pd.DataFrame(rows, columns=[*COLS, "part"])


def replay(out: Path) -> None:
    jobs = [(d, r) for d in dev_days() for r in ROOTS]
    with ProcessPoolExecutor(8) as ex:
        res = pd.concat(list(ex.map(one, jobs)), ignore_index=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    res.to_parquet(out)
    print(f"{len(res)} orders, {len(jobs)} contract-days -> {out}")


def day_interval(d: pd.DataFrame, col: str = "d") -> tuple[float, float, float]:
    """Mean of ``col`` with equal weight across contracts, and a 95% interval that resamples days."""
    v = d.groupby(["day", "root"])[col].mean().unstack("root").sort_index().mean(axis=1).to_numpy()
    rng = np.random.default_rng(0)
    bs = [rng.choice(v, len(v)).mean() for _ in range(2000)]
    return float(v.mean()), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def paired(a: pd.DataFrame, b: pd.DataFrame, col: str = "cost_ticks") -> pd.DataFrame:
    """The orders of ``a`` and ``b`` side by side; ``d`` = cost of a - cost of b."""
    j = a[[*KEY, col]].merge(b[[*KEY, col]], on=KEY, suffixes=("", "_b"), validate="one_to_one")
    if len(j) != len(a) or len(j) != len(b):
        raise SystemExit("orders do not pair")
    j["d"] = j[col] - j[f"{col}_b"]
    return j


def saving(a: pd.DataFrame, b: pd.DataFrame, col: str = "cost_ticks", digits: int = 4) -> str:
    """Mean of (cost of a - cost of b) with its day interval; positive: b is cheaper."""
    m, lo, hi = day_interval(paired(a, b, col))
    return f"{m:+.{digits}f} [{lo:+.{digits}f}, {hi:+.{digits}f}]"


def tables(path: Path) -> None:
    x = pd.read_parquet(path)
    x["k"] = x.groupby("root")["size"].rank(method="dense").map(dict(enumerate(SIZES_K, 1)))

    def pick(part: str, world: str, name: str, h: int, k: float) -> pd.DataFrame:
        m = (x["part"] == part) & (x["world"] == world) & (x["rule"] == name)
        return x[m & (x["deadline_s"] == h) & (x["k"] == k)]

    for w in WORLDS:
        print(f"\n[{w}] B0 cost minus B1 cost by time allowed (positive: B1 cheaper)")
        for h in DEADLINES_S:
            cells = [
                saving(pick("deadline", w, "B0", h, k), pick("deadline", w, "B1", h, k))
                for k in SIZES_K[:3]
            ]
            b0, b1 = pick("deadline", w, "B0", h, 1), pick("deadline", w, "B1", h, 1)
            swept = f"{b0['timed_out'].mean():.1%} / {b1['timed_out'].mean():.1%}"
            print(f"  {h:>5} s  " + " | ".join(cells) + f" | swept at the deadline, 1k: {swept}")
        print(f"\n[{w}] saving against B0 by size, 30 minutes (positive: cheaper than B0)")
        b0_cost = [pick("size", w, "B0", 1800, k)["cost_ticks"].mean() for k in SIZES_K]
        print("  B0 cost   " + " | ".join(f"{c:.4f}" for c in b0_cost))
        for name in ("B1", "B0_limit", "B0_fast", "B0_keep"):
            cells = [
                saving(pick("size", w, "B0", 1800, k), pick("size", w, name, 1800, k))
                for k in SIZES_K
            ]
            print(f"  {name:9s} " + " | ".join(cells))
        print(f"\n[{w}] B1 handing over to B0's cross, against B0 and against B1")
        for k in SIZES_K[:3]:
            for h in MIX_DEADLINES_S:
                b0, b1 = pick("deadline", w, "B0", h, k), pick("deadline", w, "B1", h, k)
                line = f"  {k:>4}k {h:>4} s  B0 {b0['cost_ticks'].mean():.4f}  B1 {b1['cost_ticks'].mean():.4f}"
                for f in MIX_SHARES_PCT:
                    m = pick("deadline", w, f"mix{f}", h, k)
                    line += f"  | at {f}%: {m['cost_ticks'].mean():.4f}, vs B0 {saving(b0, m)}, vs B1 {saving(b1, m)}"
                print(line)


def _stored(folder: Path, prefix: str) -> pd.DataFrame:
    cols = ["day", "t_arr", "is_buy", "size", "policy", "cost_vs_micro_ticks", "dur_s", "n_ioc"]
    parts = []
    for r in ROOTS:
        d = pd.read_parquet(folder / f"{prefix}_{r}.parquet", columns=cols)
        d["root"] = r
        parts.append(d)
    x = pd.concat(parts, ignore_index=True)
    x["k"] = x.groupby("root")["size"].rank(method="dense").map(dict(enumerate(SIZES_K, 1)))
    usd = x["root"].map(TICK_USD) / x["root"].map(DV01_USD)
    x["cost_mbp"] = x["cost_vs_micro_ticks"] * 1000 * usd
    return x


def stored(runs: Path) -> None:
    tick = "cost_vs_micro_ticks"
    for sample, folder in (("dev", "base2"), ("test", "test_follow_base")):
        x = _stored(runs / folder, sample)
        for world in ("RK", "R0"):
            for k in (1, 2.5):
                b0 = x[(x["policy"] == f"{world}_B0") & (x["k"] == k)]
                b1 = x[(x["policy"] == f"{world}_wide_never") & (x["k"] == k)]
                j = paired(b0, b1, tick)
                win, lose = (j["d"] > 1e-9).mean(), (j["d"] < -1e-9).mean()
                print(
                    f"{sample} {world} {k:g}k  n {len(j)}  same {1 - win - lose:.1%}  B1 cheaper "
                    f"{win:.1%}  dearer {lose:.1%}  saving {saving(b0, b1, tick)}  median "
                    f"{j['d'].median():+.4f}  B0 crosses in {(b0['n_ioc'] > 0).mean():.1%} of orders"
                )
                print(
                    f"    time mean {b0['dur_s'].mean():.1f} / {b1['dur_s'].mean():.1f} s, median "
                    f"{b0['dur_s'].median():.1f} / {b1['dur_s'].median():.1f} s; p95 cost "
                    f"{b0[tick].quantile(0.95):.2f} / {b1[tick].quantile(0.95):.2f} tick (B0 / B1)"
                )
            by_root = [
                f"{r} {saving(b0[b0['root'] == r], b1[b1['root'] == r], tick)}"
                for b0, b1 in [
                    (
                        x[(x["policy"] == f"{world}_B0") & (x["k"] == 1)],
                        x[(x["policy"] == f"{world}_wide_never") & (x["k"] == 1)],
                    )
                ]
                for r in ROOTS
            ]
            print(f"    {sample} {world} 1k by contract: " + " | ".join(by_root))
    base, fol = _stored(runs / "test_follow_base", "test"), _stored(runs / "test_follow", "test")
    adv = _stored(runs / "test_adverse", "test")
    print("\ntest days, follow step, saving in mbp by size (positive: the step helps)")
    worlds = (("full", ""), ("no advance", "STRESS_noadv_"), ("RK", "RK_"), ("R0", "R0_"))
    for label, pre, a, b in [*((w, q, base, fol) for w, q in worlds), ("ADV", "ADV_", adv, adv)]:
        for ref, new in (("B0", "B0_follow"), ("wide_never", "follow_t")):
            cells = [
                saving(
                    a[(a["policy"] == pre + ref) & (a["k"] == k)],
                    b[(b["policy"] == pre + new) & (b["k"] == k)],
                    "cost_mbp",
                    2,
                )
                for k in SIZES_K
            ]
            print(f"  {label:10s} {new:9s} vs {ref:10s} " + " | ".join(cells))


def main(argv: list[str]) -> int:
    commands = {"run": replay, "table": tables, "stored": stored}
    if len(argv) != 2 or argv[0] not in commands:
        print(__doc__)
        return 2
    commands[argv[0]](Path(argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
