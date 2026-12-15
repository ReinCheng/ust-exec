#!/usr/bin/env python3
"""Crossing by time left: one rule that takes the time allowed as an input.

The rule works as B1 (rest at the touch, one tick inside a wide spread, no cross on imbalance)
while more than ``left_s`` seconds remain, then crosses when the own-side share of the touch
reaches a threshold, and sweeps the remainder at the deadline as every rule here does. The
threshold is B0's, or B0's minus 0.1 or 0.2 (`k` = 0, 1, 2); the value itself stays private.
With a deadline shorter than ``left_s`` the rule crosses from the start.

  run    replay the grid on the development days (four FIFO contracts, 1k-5k DV01)
  table  cost by rule and deadline, the one setting chosen for every deadline, and its saving
         against B0 and B1 with the setting chosen on other days (leave one day out)

Second grid, after the first showed that both the time left and the time since arrival matter:
schedules of up to three stages (`Policy.cross_stages`), central fill world, 1k and 2.5k DV01,
with `Policy.timer` on for every rule, B0 and B1 included (timed decisions are taken at the
first exchange event after their time; in the first grid they waited for the top of the book to
change, and one rule's wake-up also woke the others replayed with it).
A schedule crosses at B0's threshold when at most `main` seconds are left or once `after` seconds
have passed since arrival, and at B0's threshold minus 0.1 in the last `urgent` seconds.

  run2   replay the schedules
  table2 cost of every schedule by deadline, the effect of each of its three numbers, the choice
         made on one half of the days applied to the other half
  candidate  the candidate schedule by size, and the effect of the timer on B0 and B1

Third grid: the candidate and its neighbours (`FINE`) in both fill worlds at 1k, 2.5k and 5k,
timer on: `urgent` 30 s, `main` 60 s, and a third stage at B0's threshold minus 0.2 in the last
5 or 10 seconds.

  run3   replay it
  table3 cost by world, size and deadline, and each schedule's saving against B0 and B1

Long deadlines (the desk's small orders are usually allowed several minutes or more): B0, B1,
the candidate and the three-stage variant with 10 and 30 minutes, same worlds and sizes, timer on.

  run4   replay them (read the result with table3)

The pre-registered read (`research/PREREG_TIME_LEFT_2026-12-13.md`): B0, B1, the candidate and the
three-stage variant with 30 s to 30 minutes, both worlds, three sizes, timer on.

  prereg-run    <out> <days file>|dev [time|move|move10] [--override-reread]
                replay registered sessions (one YYYYMMDD a line) once per arrival mode.
                Repeats require a logged override and a new output. Dev runs are unrestricted.
  look          <out> [time|move] replay only the look day, outside the registration
  prereg-table  costs by deadline and the three pre-registered statistics
  regime        the longest deadline in a result file, order by order: where the cost of B0 and
                B1 comes from, how long B1 takes, cost by hour of arrival

Usage:
  uv run --locked python scripts/time_left.py run runs/time_left/grid.parquet
  uv run --locked python scripts/time_left.py table runs/time_left/grid.parquet
  uv run --locked python scripts/time_left.py run2 runs/time_left/stages.parquet
  uv run --locked python scripts/time_left.py table2 runs/time_left/stages.parquet
  uv run --locked python scripts/time_left.py run3 runs/time_left/fine.parquet
  uv run --locked python scripts/time_left.py table3 runs/time_left/fine.parquet
  uv run --locked python scripts/time_left.py run4 runs/time_left/long.parquet
  uv run --locked python scripts/time_left.py table3 runs/time_left/long.parquet
  uv run --locked python scripts/time_left.py prereg-run runs/time_left/prereg_dev.parquet dev
  uv run --locked python scripts/time_left.py prereg-table runs/time_left/prereg_dev.parquet
  uv run --locked python scripts/time_left.py regime runs/time_left/prereg_dev.parquet

Arrivals are those of the stored references (seed 2, 300 s jitter). Cost is against the weighted
mid at arrival, in ticks an order. Intervals resample days (2,000 draws, one seed), equal weight
across contracts. Development days only: nothing here is a confirmation.
"""

from __future__ import annotations

import dataclasses
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fresh_read import check_dev_days, claim_read, read_options
from fresh_status import LOOK_DAYS
from replay_b0 import arrivals
from ticks import arrivals_on_ticks, keep_rate

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import TICK, rule
from ustexec.sim import Policy, VOrder, run

ROOTS = ("ZN", "ZF", "ZB", "UB")
WORLDS = ("RK", "R0")
DEADLINES_S = (10, 20, 30, 45, 60, 90, 120, 300)
LEFT_S = (10, 20, 30, 45, 60, 90)
STEPS = (0, 1, 2)  # threshold = B0's minus 0.1 * step
SIZES_K = (1, 2.5, 5)
URGENT_S = (0, 5, 10, 20)  # last seconds at B0's threshold minus 0.1 (0 = no such stage)
MAIN_S = (20, 30, 45, 60)  # B0's threshold when at most this much time is left
AFTER_S = (0, 15, 30, 60)  # ... or once this long has passed since arrival (0 = no such stage)
SCHEDULES = [(u, m, a) for u in URGENT_S for m in MAIN_S for a in AFTER_S]
# The candidate: the simplest schedule among those within 0.0001 tick of the lowest mean cost.
# No crossing while more than 45 s are left, B0's threshold from 45 s, B0's minus 0.1 from 20 s.
CANDIDATE = (20, 45, 0)
# Third grid, stages as (seconds left, seconds since arrival, threshold step).
FINE: dict[str, tuple[tuple[float, float, int], ...]] = {
    "c20_45": ((45.0, 0.0, 0), (20.0, 0.0, 1)),  # the candidate
    "c30_45": ((45.0, 0.0, 0), (30.0, 0.0, 1)),
    "c20_60": ((60.0, 0.0, 0), (20.0, 0.0, 1)),
    "c30_60": ((60.0, 0.0, 0), (30.0, 0.0, 1)),
    "c20_45_5": ((45.0, 0.0, 0), (20.0, 0.0, 1), (5.0, 0.0, 2)),
    "c20_45_10": ((45.0, 0.0, 0), (20.0, 0.0, 1), (10.0, 0.0, 2)),
    "c30_60_10": ((60.0, 0.0, 0), (30.0, 0.0, 1), (10.0, 0.0, 2)),
}
LONG_S = (600, 1800)
LONG_RULES = ("c20_45", "c20_45_5")
PREREG_S = (30, 60, 120, 300, 600, 1800)
PATIENT_S = (120, 300, 600, 1800)  # H1: the candidate against B0
LEVEL_S = (300, 600, 1800)  # H2: the candidate against B1
SHORT_S = (30, 60)  # H3: the candidate against both
WORLDS2 = ("RK",)
SIZES2_K = (1, 2.5)
KEY = ["root", "day", "t_arr", "is_buy", "size"]
COLS = [*KEY, "world", "rule", "deadline_s", "cost_ticks", "dur_s", "timed_out", "n_ioc"]


def _named(base: Policy, world: str, name: str, deadline_s: int, **changes: object) -> Policy:
    return dataclasses.replace(
        base, name=f"{world}|{name}|{deadline_s}", horizon_s=float(deadline_s), **changes
    )


def policies(root: str) -> list[Policy]:
    out = []
    for w in WORLDS:
        b0, b1 = rule("B0", root, w), rule("B1", root, w)
        for h in DEADLINES_S:
            out += [_named(b0, w, "B0", h), _named(b1, w, "B1", h)]
            for k in STEPS:
                th = b0.theta - 0.1 * k
                out.append(_named(b1, w, f"start_{k}", h, theta=th))
                out += [
                    _named(b1, w, f"left{left}_{k}", h, switch_s=float(h - left), switch_theta=th)
                    for left in LEFT_S
                    if left < h
                ]
    return out


def stages(urgent: int, main: int, after: int) -> tuple[tuple[float, float, int], ...]:
    """A schedule as stages (seconds left, seconds since arrival, threshold step)."""
    out = [(float(main), 0.0, 0)]
    if after:
        out.append((1e9, float(after), 0))
    if urgent:
        out.append((float(urgent), 0.0, 1))
    return tuple(out)


def profile(st: tuple[tuple[float, float, int], ...], deadline_s: int) -> tuple[int, ...]:
    """The threshold step in force over the order's life under one deadline, in 2.5 s cells
    (-1 = no crossing). Schedules with the same profile are the same rule under that deadline."""
    out = []
    for i in range(int(deadline_s / 2.5)):
        since = 2.5 * (i + 0.5)
        active = [k for left, after, k in st if deadline_s - since <= left and since >= after]
        out.append(max(active) if active else -1)
    return tuple(out)


def _shared(
    named: dict[str, tuple[tuple[float, float, int], ...]], deadline_s: int
) -> dict[str, str]:
    """Rule name of every schedule under one deadline; equal profiles share the first name."""
    first: dict[tuple[int, ...], str] = {}
    return {name: first.setdefault(profile(st, deadline_s), name) for name, st in named.items()}


def schedule_rules(deadline_s: int) -> dict[tuple[int, int, int], str]:
    """Second grid: rule name of every (urgent, main, after) schedule under one deadline."""
    named = {"s{}_{}_{}".format(*sch): stages(*sch) for sch in SCHEDULES}
    shared = _shared(named, deadline_s)
    return {sch: shared["s{}_{}_{}".format(*sch)] for sch in SCHEDULES}


def fine_rules(deadline_s: int) -> dict[str, str]:
    """Third grid: rule name of every schedule in ``FINE`` under one deadline."""
    return _shared(FINE, deadline_s)


def policies3(
    root: str, deadlines: tuple[int, ...] = DEADLINES_S, only: tuple[str, ...] = tuple(FINE)
) -> list[Policy]:
    out = []
    for w in WORLDS:
        b0 = dataclasses.replace(rule("B0", root, w), timer=True)
        b1 = dataclasses.replace(rule("B1", root, w), timer=True)
        for h in deadlines:
            out += [_named(b0, w, "B0", h), _named(b1, w, "B1", h)]
            for name in sorted({fine_rules(h)[n] for n in only}):
                st = tuple((left, after, b0.theta - 0.1 * k) for left, after, k in FINE[name])
                out.append(_named(b1, w, name, h, cross_stages=st))
    return out


def policies2(root: str) -> list[Policy]:
    out = []
    for w in WORLDS2:
        b0 = dataclasses.replace(rule("B0", root, w), timer=True)
        b1 = dataclasses.replace(rule("B1", root, w), timer=True)
        for h in DEADLINES_S:
            out += [_named(b0, w, "B0", h), _named(b1, w, "B1", h)]
            names = schedule_rules(h)
            for sch in SCHEDULES:
                if names[sch] != "s{}_{}_{}".format(*sch):
                    continue  # the same rule as an earlier schedule under this deadline
                st = tuple((left, after, b0.theta - 0.1 * k) for left, after, k in stages(*sch))
                out.append(_named(b1, w, names[sch], h, cross_stages=st))
    return out


def policies4(root: str) -> list[Policy]:
    return policies3(root, LONG_S, LONG_RULES)


def policies5(root: str) -> list[Policy]:
    return policies3(root, PREREG_S, LONG_RULES)


def _rows(day: str, root: str, orders: list[VOrder]) -> list[tuple[object, ...]]:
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
            + (o.n_ioc,)
        )
    return out


def one(job: tuple[str, str, str, int, str, float]) -> str:
    """Replay one contract-day and write it to its own file (skipped when it is already there).
    ``arr`` = "time" (the clock arrivals of every result before 2026-12-14) or a tick mode of
    `scripts/ticks.py` with its keep probability ``rate``."""
    day, root, folder, grid, arr, rate = job
    part = Path(folder) / f"{day}_{root}.parquet"
    if part.exists():
        return part.name
    recs = load_day(day, f"{root}.v.0").recs
    lots = [lots_for(root, k) for k in (SIZES2_K if grid == 2 else SIZES_K)]
    orders = run(
        recs,
        TICK[root],
        arrivals(day, root, 5, 2, lots, 300.0)
        if arr == "time"
        else arrivals_on_ticks(day, root, arr, rate, lots),
        {1: policies, 2: policies2, 3: policies3, 4: policies4, 5: policies5}[grid](root),
        latency_ns=1_000_000,
        # Amendment 3 (2026-12-14): the tick reads run on the exchange clock (the frozen
        # configuration of scripts/playbook.py); the clock read stays on the receive clock as
        # registered on 2026-12-13.
        **(
            {}
            if arr == "time"
            else {
                "ts_event": load_event_ts(day, f"{root}.v.0"),
                "wake_exact": True,
                "skip_aggr_fills": True,
            }
        ),
    )
    d = pd.DataFrame(_rows(day, root, orders), columns=COLS)
    tmp = part.with_suffix(".tmp")
    d.to_parquet(tmp)
    tmp.rename(part)
    return part.name


def replay(out: Path, grid: int = 1, days: list[str] | None = None, arr: str = "time") -> None:
    """One file per contract-day under ``<out>.parts`` (a stopped run resumes), then one table.
    Tick arrivals (``arr``) give each contract as many arrival instants over the days as the
    clock's five-minute slots."""
    parts = out.with_suffix(".parts")
    parts.mkdir(parents=True, exist_ok=True)
    run_days = list(days or dev_days())
    rates = {r: 0.0 for r in ROOTS}
    if arr != "time":
        for r in ROOTS:
            n_slots = len(arrivals(run_days[0], r, 5, 2, [1], 300.0)) // 2
            rates[r] = keep_rate(run_days, r, arr, n_slots)
            print(f"{r}: keep each {arr} tick with p = {rates[r]:.5f}", flush=True)
    jobs = [(d, r, str(parts), grid, arr, rates[r]) for d in run_days for r in ROOTS]
    with ProcessPoolExecutor(12) as ex:
        for name in ex.map(one, jobs):
            print(name, flush=True)
    res = pd.concat([pd.read_parquet(parts / f"{d}_{r}.parquet") for d, r, *_ in jobs])
    for c in ("root", "day", "world", "rule"):
        res[c] = res[c].astype("category")
    res.reset_index(drop=True).to_parquet(out)


def replay2(out: Path) -> None:
    replay(out, grid=2)


def replay3(out: Path) -> None:
    replay(out, grid=3)


def replay4(out: Path) -> None:
    replay(out, grid=4)


def prereg_run(
    out: Path, days_file: str, arr: str = "time", *, override_reread: bool = False
) -> None:
    """The pre-registered replay on the days of ``days_file``; never on a test day. ``arr``: the
    clock (registered 2026-12-13) or the registered tick mode (amendment of 2026-12-14)."""
    if arr not in ("time", "move", "move10"):
        raise SystemExit("registered arrivals: time, move or move10 (reported only)")
    if days_file == "dev":
        days = list(dev_days())
        check_dev_days(days)
    else:
        days = Path(days_file).read_text().split()
        # replay() reuses existing parts, which could belong to another arrival mode.
        if out.exists() or any(out.with_suffix(".parts").glob("*.parquet")):
            raise SystemExit(f"{out} already holds a read or parts. Choose an unused output.")
        claim_read(REPO, "time_left", arr, days, out, override_reread=override_reread)
    replay(out, grid=5, days=days, arr=arr)


def setting_rule(left: int, step: int, deadline_s: int) -> str:
    """The grid rule that a (time left, threshold step) setting is under one deadline."""
    return f"left{left}_{step}" if left < deadline_s else f"start_{step}"


SETTINGS = [(left, k) for k in STEPS for left in (*LEFT_S, max(DEADLINES_S))]


def interval(v: np.ndarray) -> tuple[float, float, float]:
    rng = np.random.default_rng(0)
    bs = [rng.choice(v, len(v)).mean() for _ in range(2000)]
    return float(v.mean()), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def fmt(v: np.ndarray) -> str:
    m, lo, hi = interval(v)
    return f"{m:+.4f} [{lo:+.4f}, {hi:+.4f}]"


class Cells:
    """Mean cost by day (equal weight across contracts) for every world, size, deadline and rule."""

    def __init__(self, path: Path) -> None:
        x = pd.read_parquet(path)
        rank = x.groupby("root", observed=True)["size"].rank(method="dense")
        x["k"] = rank.map(dict(enumerate(SIZES_K, 1)))
        x["crossed"] = x["n_ioc"] > 0
        keys = ["world", "k", "deadline_s", "rule", "day", "root"]
        g = x.groupby(keys, observed=True)
        c = g.agg(
            cost=("cost_ticks", "mean"),
            n=("cost_ticks", "size"),
            dur=("dur_s", "mean"),
            swept=("timed_out", "mean"),
            crossed=("crossed", "mean"),
        )
        n = c["n"].unstack("rule")
        if not n.dropna(how="all").eq(n.max(axis=1), axis=0).where(n.notna(), True).all().all():
            raise SystemExit("orders do not pair across rules")
        by_day = c.groupby(["world", "k", "deadline_s", "rule", "day"], observed=True).mean()
        self.days = sorted(by_day.index.get_level_values("day").unique())
        self.sizes = sorted(float(k) for k in by_day.index.get_level_values("k").unique())
        self.deadlines = sorted(
            int(h) for h in by_day.index.get_level_values("deadline_s").unique()
        )
        self.rules = set(by_day.index.get_level_values("rule").unique())
        self.cost = by_day["cost"].unstack("day")[self.days]
        self.extra = by_day[["dur", "swept", "crossed"]].groupby(level=[0, 1, 2, 3]).mean()
        self.orders = int(c["n"].groupby(level=["world", "k", "deadline_s", "rule"]).sum().max())

    def v(self, world: str, k: float, deadline_s: int, name: str) -> np.ndarray:
        return self.cost.loc[(world, k, deadline_s, name)].to_numpy(dtype=float)

    def pooled(self, world: str, deadline_s: int, name: str) -> np.ndarray:
        return np.mean([self.v(world, k, deadline_s, name) for k in self.sizes], axis=0)

    def setting(self, world: str, left: int, step: int) -> np.ndarray:
        """Days x deadlines: cost of one setting used under every deadline, sizes pooled."""
        cols = [self.pooled(world, h, setting_rule(left, step, h)) for h in DEADLINES_S]
        return np.array(cols).T


def choose(c: Cells, world: str, keep: np.ndarray) -> tuple[int, int]:
    """The setting with the lowest mean cost over the kept days, every deadline weighted the same."""
    score = {s: c.setting(world, *s)[keep].mean() for s in SETTINGS}
    return min(score, key=lambda s: score[s])


def tables(path: Path) -> None:
    c = Cells(path)
    nd = len(c.days)
    everything = np.ones(nd, dtype=bool)
    print(f"{nd} days, {c.orders} orders in each cell; cost in ticks an order\n")
    for w in WORLDS:
        for step in STEPS:
            print(
                f"[{w}] mean cost, sizes pooled, threshold step {step} (B0's minus {step / 10:g})"
            )
            print("  time left at hand-over  " + "".join(f"{h:>9d}s" for h in DEADLINES_S))
            for left in (*LEFT_S, max(DEADLINES_S)):
                label = f"{left} s" if left < max(DEADLINES_S) else "from the start"
                row = c.setting(w, left, step).mean(axis=0)
                print(f"  {label:>22s}  " + "".join(f"{x:10.4f}" for x in row))
        for name in ("B0", "B1"):
            row = [c.pooled(w, h, name).mean() for h in DEADLINES_S]
            print(f"  {name:>22s}  " + "".join(f"{x:10.4f}" for x in row))
        print()
    best = choose(c, "RK", everything)
    print(f"setting chosen on all days (RK, every deadline weighted the same): {best}")
    folds = [choose(c, "RK", np.arange(nd) != i) for i in range(nd)]
    print("chosen with one day left out:", pd.Series(folds).value_counts().to_dict(), "\n")
    for w in WORLDS:
        print(f"[{w}] the setting chosen on the other days, against B0 and B1 (positive: cheaper)")
        for k in SIZES_K:
            for h in DEADLINES_S:
                out = np.array(
                    [c.v(w, k, h, setting_rule(*folds[i], h))[i] for i in range(nd)], dtype=float
                )
                b0, b1 = c.v(w, k, h, "B0"), c.v(w, k, h, "B1")
                better = b0 if b0.mean() <= b1.mean() else b1
                x = c.extra.loc[(w, k, h, setting_rule(*best, h))]
                print(
                    f"  {k:>4g}k {h:>4d} s  B0 {b0.mean():.4f}  B1 {b1.mean():.4f}  rule "
                    f"{out.mean():.4f} | vs B0 {fmt(b0 - out)} | vs B1 {fmt(b1 - out)} | vs the "
                    f"better {fmt(better - out)} | time {x['dur']:.1f} s, crossed "
                    f"{x['crossed']:.0%}, swept {x['swept']:.0%}"
                )
        print()


def tables2(path: Path) -> None:
    c = Cells(path)
    nd = len(c.days)
    names = {h: schedule_rules(h) for h in DEADLINES_S}
    head = "".join(f"{h:>8d}s" for h in DEADLINES_S) + "     mean"
    print(f"{nd} days, {c.orders} orders in each cell; cost in ticks an order, sizes pooled\n")

    worlds = [w for w in WORLDS if w in c.cost.index.get_level_values("world")]

    def grid(world: str, name_of: dict[int, str]) -> np.ndarray:
        """Days x deadlines, sizes pooled."""
        return np.array([c.pooled(world, h, name_of[h]) for h in DEADLINES_S]).T

    def line(label: str, m: np.ndarray) -> str:
        row = m.mean(axis=0)
        return f"  {label:>17s} " + "".join(f"{x:9.4f}" for x in row) + f"{row.mean():9.4f}"

    cost = {
        w: {sch: grid(w, {h: names[h][sch] for h in DEADLINES_S}) for sch in SCHEDULES}
        for w in worlds
    }
    ref = {w: {n: grid(w, dict.fromkeys(DEADLINES_S, n)) for n in ("B0", "B1")} for w in worlds}
    ranked = sorted(SCHEDULES, key=lambda sch: float(cost["RK"][sch].mean()))
    for w in worlds:
        print(f"[{w}] urgent/main/after" + head)
        for n in ("B0", "B1"):
            print(line(n, ref[w][n]))
        for sch in ranked:
            print(line("{}/{}/{}".format(*sch), cost[w][sch]))
        print(f"[{w}] effect of each number (mean over the other two)")
        for pos, label, values in (
            (0, "urgent", URGENT_S),
            (1, "main", MAIN_S),
            (2, "after", AFTER_S),
        ):
            for v in values:
                m = np.mean([cost[w][sch] for sch in SCHEDULES if sch[pos] == v], axis=0)
                print(line(f"{label} {v}", m))
        print()
    best = ranked[0]
    print(f"lowest mean cost on all days (RK): urgent/main/after = {best}")
    halves = [np.arange(nd) % 2 == 0, np.arange(nd) % 2 == 1]
    picks = [min(SCHEDULES, key=lambda sch: float(cost["RK"][sch][keep].mean())) for keep in halves]
    for keep, pick in zip(halves, picks, strict=True):
        print(
            f"chosen on {int(keep.sum())} days, applied to the other {int((~keep).sum())}: {pick}"
        )
    for w in worlds:
        out = np.empty((nd, len(DEADLINES_S)))
        for keep, pick in zip(halves, picks, strict=True):
            out[~keep] = cost[w][pick][~keep]
        print(f"\n[{w}] saving by deadline (positive: cheaper), sizes pooled")
        shown = (
            ("chosen on the other half", out),
            (f"{best} on all days", cost[w][best]),
            (f"candidate {CANDIDATE}", cost[w][CANDIDATE]),
        )
        for label, m in shown:
            print(f"  {label}")
            b0s, b1s = ref[w]["B0"], ref[w]["B1"]
            for j, h in enumerate(DEADLINES_S):
                b0, b1 = b0s[:, j], b1s[:, j]
                better = b0 if b0.mean() <= b1.mean() else b1
                print(
                    f"    {h:>4d} s  B0 {b0.mean():.4f}  B1 {b1.mean():.4f}  rule "
                    f"{m[:, j].mean():.4f} | vs B0 {fmt(b0 - m[:, j])} | vs B1 {fmt(b1 - m[:, j])} "
                    f"| vs the better {fmt(better - m[:, j])}"
                )
            better_all = np.where(b0s.mean(axis=0) <= b1s.mean(axis=0), b0s, b1s)
            print(
                f"    all deadlines, vs the better of B0 and B1: {fmt((better_all - m).mean(axis=1))}"
            )


def candidate(path: Path) -> None:
    """The candidate by size, and what the timer changes for B0 and B1 (needs grid.parquet too)."""
    c = Cells(path)
    for k in c.sizes:
        print(f"candidate {CANDIDATE}, {k:g}k DV01 (positive: cheaper)")
        for h in DEADLINES_S:
            name = schedule_rules(h)[CANDIDATE]
            m, b0, b1 = c.v("RK", k, h, name), c.v("RK", k, h, "B0"), c.v("RK", k, h, "B1")
            x = c.extra.loc[("RK", k, h, name)]
            y0, y1 = c.extra.loc[("RK", k, h, "B0")], c.extra.loc[("RK", k, h, "B1")]
            print(
                f"  {h:>4d} s  B0 {b0.mean():.4f}  B1 {b1.mean():.4f}  rule {m.mean():.4f} | vs B0 "
                f"{fmt(b0 - m)} | vs B1 {fmt(b1 - m)} | time {y0['dur']:.1f} / {y1['dur']:.1f} / "
                f"{x['dur']:.1f} s | swept {y0['swept']:.0%} / {y1['swept']:.0%} / {x['swept']:.0%}"
                f" | crossed {y0['crossed']:.0%} / {y1['crossed']:.0%} / {x['crossed']:.0%}"
            )
    first = path.with_name("grid.parquet")
    if not first.exists():
        return
    g = Cells(first)
    days = [g.days.index(d) for d in c.days]
    print(
        "\nB0 cost minus B1 cost, same days and sizes: decisions at book changes | with the timer"
    )
    for h in DEADLINES_S:
        old = np.mean([g.v("RK", k, h, "B0") - g.v("RK", k, h, "B1") for k in c.sizes], axis=0)[
            days
        ]
        new = c.pooled("RK", h, "B0") - c.pooled("RK", h, "B1")
        lvl = [
            np.mean([g.v("RK", k, h, n) for k in c.sizes], axis=0)[days].mean()
            for n in ("B0", "B1")
        ]
        print(
            f"  {h:>4d} s  {fmt(old)} | {fmt(new)} | B0 {lvl[0]:.4f} -> "
            f"{c.pooled('RK', h, 'B0').mean():.4f}  B1 {lvl[1]:.4f} -> "
            f"{c.pooled('RK', h, 'B1').mean():.4f}"
        )


def tables3(path: Path) -> None:
    c = Cells(path)
    hs = c.deadlines
    names = {h: fine_rules(h) for h in hs}
    shown = [n for n in FINE if all(names[h][n] in c.rules for h in hs)]
    head = "".join(f"{h:>8d}s" for h in hs) + "     mean"
    print(f"{len(c.days)} days, {c.orders} orders in each cell; cost in ticks an order\n")

    def grid(world: str, k: float, name: str) -> np.ndarray:
        """Days x deadlines for one rule (a schedule of FINE, or B0 / B1)."""
        return np.array([c.v(world, k, h, names[h].get(name, name)) for h in hs]).T

    for w in WORLDS:
        for k in c.sizes:
            b0, b1 = grid(w, k, "B0"), grid(w, k, "B1")
            better = np.where(b0.mean(axis=0) <= b1.mean(axis=0), b0, b1)
            print(f"[{w}] {k:g}k DV01            " + head)
            for name in ("B0", "B1", *shown):
                row = grid(w, k, name).mean(axis=0)
                print(
                    f"  {name:>12s}        "
                    + "".join(f"{x:9.4f}" for x in row)
                    + f"{row.mean():9.4f}"
                )
            print("  saving against the better of B0 and B1 at each deadline, all deadlines")
            for name in shown:
                print(f"  {name:>12s}  {fmt((better - grid(w, k, name)).mean(axis=1))}")
            m = grid(w, k, "c20_45")
            print("  the candidate by deadline: against B0 | against B1")
            for j, h in enumerate(hs):
                print(f"    {h:>4d} s  {fmt(b0[:, j] - m[:, j])} | {fmt(b1[:, j] - m[:, j])}")
            print()


def prereg_table(path: Path) -> None:
    """Costs by deadline and the statistics of ``research/PREREG_TIME_LEFT_2026-12-13.md``."""
    c = Cells(path)
    names = {h: fine_rules(h) for h in PREREG_S}
    print(f"{len(c.days)} days, {c.orders} orders in each cell; ticks an order, sizes pooled\n")

    def grid(world: str, name: str) -> np.ndarray:
        return np.array([c.pooled(world, h, names[h].get(name, name)) for h in PREREG_S]).T

    def cols(hs: tuple[int, ...]) -> list[int]:
        return [PREREG_S.index(h) for h in hs]

    for w in WORLDS:
        b0, b1, m, v = (grid(w, n) for n in ("B0", "B1", "c20_45", "c20_45_5"))
        print(f"[{w}]           " + "".join(f"{h:>8d}s" for h in PREREG_S))
        for name, a in (("B0", b0), ("B1", b1), ("candidate", m), ("variant", v)):
            print(f"  {name:>10s}  " + "".join(f"{x:9.4f}" for x in a.mean(axis=0)))
        print(
            "  candidate against B0 | against B1 | variant against the candidate (positive: cheaper)"
        )
        for j, h in enumerate(PREREG_S):
            print(
                f"    {h:>4d} s  {fmt(b0[:, j] - m[:, j])} | {fmt(b1[:, j] - m[:, j])} | {fmt(m[:, j] - v[:, j])}"
            )
        h1 = (b0 - m)[:, cols(PATIENT_S)]
        print(f"  H1  saving against B0, mean of {PATIENT_S} s: {fmt(h1.mean(axis=1))}")
        print("      point estimates: " + " ".join(f"{x:+.4f}" for x in h1.mean(axis=0)))
        h2 = (m - b1)[:, cols(LEVEL_S)]
        print(f"  H2  candidate cost minus B1 cost, mean of {LEVEL_S} s: {fmt(h2.mean(axis=1))}")
        for other, a in (("B0", b0), ("B1", b1)):
            h3 = (a - m)[:, cols(SHORT_S)]
            print(
                f"  H3  saving against {other}, mean of {SHORT_S} s: {fmt(h3.mean(axis=1))}"
                + "  point estimates: "
                + " ".join(f"{x:+.4f}" for x in h3.mean(axis=0))
            )
        print()


def regime(path: Path) -> None:
    """The longest deadline in the file, order by order (B0 and B1)."""
    x = pd.read_parquet(path)
    rank = x.groupby("root", observed=True)["size"].rank(method="dense")
    x["k"] = rank.map(dict(enumerate(SIZES_K, 1)))
    h = int(x["deadline_s"].max())
    x = x[(x["deadline_s"] == h) & x["rule"].isin(["B0", "B1"])]
    print(f"{h} s allowed, {x['day'].nunique()} days; cost in ticks an order\n")
    bands = (("better than the arrival price", -np.inf, 0.0), ("0 to 1 tick", 0.0, 1.0))
    bands += (("1 tick or more", 1.0, np.inf),)
    for w in WORLDS:
        for k in sorted(x["k"].unique()):
            sub = x[(x["world"] == w) & (x["k"] == k)]
            cost = {r: sub[sub["rule"] == r].set_index(KEY)["cost_ticks"] for r in ("B0", "B1")}
            j = pd.concat(cost, axis=1)
            if j.isna().any().any():
                raise SystemExit("orders do not pair across rules")
            print(f"[{w}] {k:g}k DV01, {len(j)} orders")
            for r in ("B0", "B1"):
                cells = []
                for label, lo, hi in bands:
                    inside = (j[r] >= lo) & (j[r] < hi)
                    cells.append(
                        f"{label} {100 * inside.mean():.1f}% ({j[r][inside].sum() / len(j):+.4f})"
                    )
                print(f"  {r}  mean {j[r].mean():.4f} | " + " | ".join(cells))
            d = j["B0"] - j["B1"]
            same, b1c, b0c = d.abs() < 1e-9, d > 1e-9, d < -1e-9
            print(
                f"  same cost {100 * same.mean():.1f}% | B1 cheaper {100 * b1c.mean():.1f}% by"
                f" {d[b1c].mean():.2f} | B0 cheaper {100 * b0c.mean():.1f}% by {-d[b0c].mean():.2f}"
                f" | the cheaper of the two on every order {np.minimum(j['B0'], j['B1']).mean():.4f}"
            )
            dur = sub[sub["rule"] == "B1"]["dur_s"]
            q = dur.quantile([0.5, 0.9, 0.99, 0.999])
            over = " ".join(f">{t} s {100 * (dur > t).mean():.2f}%" for t in (60, 120, 300, 600))
            print(
                f"  B1 time to finish: median {q[0.5]:.0f} s, 90% {q[0.9]:.0f} s, 99% {q[0.99]:.0f} s, 99.9% {q[0.999]:.0f} s | {over}\n"
            )
    one_k = x[(x["world"] == "RK") & (x["k"] == min(x["k"].unique()))].copy()
    at = pd.to_datetime(one_k["t_arr"], unit="ns", utc=True).dt.tz_convert("America/New_York")
    one_k["hour"] = at.dt.hour
    one_k["big"] = one_k["cost_ticks"] >= 1.0
    by = one_k.groupby(["hour", "rule"], observed=True).agg(
        cost=("cost_ticks", "mean"), big=("big", "mean")
    )
    print(
        "[RK] smallest size, by hour of arrival (New York): cost B0, B1 | share of B1 orders at 1 tick or more"
    )
    for hour in sorted(one_k["hour"].unique()):
        b0, b1 = by.loc[(hour, "B0")], by.loc[(hour, "B1")]
        print(f"  {hour:02d}h  {b0['cost']:.4f}  {b1['cost']:.4f} | {100 * b1['big']:.1f}%")
    by_day = one_k.groupby(["day", "rule"], observed=True)["cost_ticks"].mean().unstack("rule")
    diff = (by_day["B0"] - by_day["B1"]).dropna()
    print(f"  days on which B1 is cheaper: {int((diff > 0).sum())} of {len(diff)}")


def main(argv: list[str]) -> int:
    commands = {
        "run": replay,
        "table": tables,
        "run2": replay2,
        "table2": tables2,
        "candidate": candidate,
        "run3": replay3,
        "run4": replay4,
        "table3": tables3,
        "prereg-table": prereg_table,
        "regime": regime,
    }
    if len(argv) >= 3 and argv[0] == "prereg-run":
        arr, override = read_options(argv[3:])
        prereg_run(Path(argv[1]), argv[2], arr, override_reread=override)
        return 0
    if len(argv) in (2, 3) and argv[0] == "look":
        arr = argv[2] if len(argv) == 3 else "time"
        if arr not in ("time", "move"):
            raise SystemExit("look arrivals: time or move")
        replay(Path(argv[1]), grid=5, days=list(LOOK_DAYS), arr=arr)
        return 0
    if len(argv) != 2 or argv[0] not in commands:
        print(__doc__)
        return 2
    commands[argv[0]](Path(argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
