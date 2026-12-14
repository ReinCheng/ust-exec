"""What a small order that never crosses can do with more time: B1 against slower passive variants.

Development days only. Central fill world (RK) unless another is named, 30 minutes allowed, timer on,
one buy and one sell every minute (about 56,000 orders per size: five times the usual sample, enough
to see a few thousandths of a tick on paired orders). Every variant is B1 with one change:

- hold30, hold120: after the price moves away, keep the old order 30 s or 120 s before re-joining
  the new touch (earlier studies stopped at 5 s);
- behind30: at the first placement rest one tick behind the touch when our side holds 20% or less
  of the touch (the level is likely to clear toward us), and step up after 30 s;
- shortq10, shortq30: wait up to 10 s or 30 s for a short queue on our side before joining;
- fresh30 ... fresh300: do not join the queue that is there at arrival; wait up to 30-300 s for a
  level that has just formed on our side (our best price steps toward the other side, or the other
  side steps away and leaves the spread open) and join that one early.
- hyst60, hyst180: after the market steps one tick away from the resting order, keep the order and
  its place for up to 60 s or 180 s (until the market comes back or moves a second tick), instead
  of chasing at once; q15, q25, q40: only while the lots ahead are at most 15%, 25%, 40% of the
  average touch size so far that day (checked from 50 ms after the move). From Gemini Deep
  Research ("queue-conditioned event-driven hysteresis"). The grid hyst{3,10,30,60,180,600} x
  {no condition, q25, q40} and hyst180q{15,25,40,60,100} maps the response to both parameters;
- hyst180q25i60, i75, i90, hyst180i75: the hold is also given up once our side's share of the
  touch reaches 0.6, 0.75 or 0.9 (the book leans against the order; Gemini's "imbalance turns");
- hyst180q25n1, n2, hyst180q40n1, hyst30q25n1: no more holds once one (n1) or two (n2) have
  failed (the market went a second tick away, or the hold ran out of time), so that the order
  does not lag a trend by a tick at every step;
- b1d2, b1d5, b1d10 and hq25d2, hq25d5, hq25d10: B1 and hyst180q25 with 2, 5 or 10 minutes
  allowed instead of 30 (what is left is swept at the deadline);
- B0hq25, B0hq40: the desk's rule (B0, with its cross) plus the hold of hyst180q25 / q40: what
  the hold is worth without dropping the cross;
- noimp: B1 without its step inside a wide spread (it joins a new level only once another order
  has formed it): what that step is worth;
- mkt: cross at once with a limit at the other side's best (the immediate-cross benchmark);
- B0imp: B0 with B1's step inside a wide spread (with noimp, the two-by-two of the two differences
  between B0 and B1: the imbalance cross and the step);
- B0strict, B1strict, hq25strict, hq40strict: the same rules under strict fill eligibility (no
  trade-through credit and no credit from an arriving order while real orders are still counted
  ahead of ours); compare them with each other, not with B1;
- B0nox, B1nox, hq25nox: the same rules with no credit at all from an order that arrives at our
  price (aggressor remainders included): fills come only from trades at or through our price
  and from what the order takes; again compare them with each other;
- hyst005, hyst02, hyst1: a hold of 50 ms, 0.2 s or 1 s with no queue condition (how much of
  the hold is a debounce: not reacting to a move that is gone within a moment);
- hyst180q25s0, hyst3q25s0: the queue condition applies from the first instant (no 50 ms in
  which every order holds): the queue-conditioned hold without the debounce;
- noimphq25: hyst180q25 without B1's step inside a wide spread;
- hq25w, hyst180w / hq25a, hyst180a: the hold only while our price is still the best on our side
  (the spread opened in front of the order) / only once our side's best has moved away too;
- fresh300h: fresh300 and hyst180q25 together;
- blind5, blind30: placebo for fresh: wait 5 s or 30 s without posting and without looking at
  anything, then behave as B1. An uninformed order must cost the same (waiting moves the price by
  zero on average); a replay that shows a gain here is wrong.

B0 (the desk's rule) is replayed on the same orders for reference.

  run      <folder> [size_k=1] [every_min=1] [world=RK] [latency_ms=1] [only=a,b|all] [clock=recv]
           [ack=0]
  prereg   <folder> dev|test
  table    <folder>
  queue    <folder>
  markout  <folder> [size_k=1] [world=RK] [only=a,b|all] [clock=recv] [latency_ms=1]

``clock``: ``recv`` places an order by receive time (the replay's default), ``exch`` by the
matching engine's time (``sim.run(ts_event=...)``): an order decided on an event received at R
lands behind every real order the engine handled before R + latency, also those whose records
the feed published later. ``exch`` is the fair one for a rule that races for a place in a new
queue. ``ack=1``: decide again as soon as an action has landed (``Sim.ack_decide``); ``ack=2``:
a timed check is decided at its own time on the book before the next event, not after the first
event at or after it (``Sim.wake_exact``); ``ack=4``: events of one feed packet (same receive time)
are read together and decided on once (``run(coalesce=True)``); ``ack=8``: Fill records that name
the aggressor of their own event are not treated as passive fills (``run(skip_aggr_fills=True)``).
The four add up (``ack=15``: all).

``prereg``: the rules, options and cells of ``research/PREREG_HOLD_2026-12-14.md`` on the
development days, or once on the test days (refused before that file exists and after a read).

``queue``: where the first order was placed (lots ahead, share of the level) and how the paired
difference to B1 splits by it. ``markout`` is a second estimate of the same costs that does not
use the arrival price: for every fill, the fill price against the mid 0.1 to 300 seconds after
that fill (lot-weighted per order, signed so that positive = paid). For an order whose side
tells nothing about the future the price change between arrival and fill averages zero, so the
average of this premium estimates the average cost; it has far less noise for rules that fill at
different times, and the short horizons show whether a cheap fill was a bad fill.
"""

from __future__ import annotations

import dataclasses
import sys
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_b0 import arrivals

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import TICK, rule
from ustexec.sim import Policy, Sim, VOrder, next_mid_dir, run

ROOTS = ("ZN", "ZF", "ZB", "UB")
# The pre-registered read (research/PREREG_HOLD_2026-12-14.md): rules, simulator options (exact
# wake-ups, aggressor fill records skipped), and the (world, size, clock) cells. Frozen with that
# file. B1 is in every replay.
PREREG_FILE = "research/PREREG_HOLD_2026-12-14.md"
PREREG_RULES = (
    "B0",
    "hyst180q25s0",
    "hyst180q25",
    "hyst005",
    "hyst180q40s0",
    "hyst180q40",
    "hyst180",
    "noimp",
    "fresh300",
)
PREREG_ACK = 10
PREREG_CELLS = (
    ("RK", 1.0, "exch"),
    ("R0", 1.0, "exch"),
    ("RK", 2.5, "exch"),
    ("RK", 5.0, "exch"),
    ("RK", 1.0, "recv"),
)
# strict fill eligibility: no trade-through and no arrival credit while orders are counted ahead
STRICT: dict[str, float] = {"tt_needs_front": True, "lone_needs_front": True}
# no credit from any order that arrives at our price, aggressor remainders included
NOX: dict[str, float] = {"crossadd_credit": 0.0, "resid_sure": False}
VARIANTS: dict[str, dict[str, float]] = {
    "hold30": {"away_hold_ms": 30_000.0},
    "hold120": {"away_hold_ms": 120_000.0},
    "behind30": {"behind_imb": 0.2, "behind_max_s": 30.0},
    "shortq10": {"short_q_mult": 10.0, "short_q_wait_s": 10.0},
    "shortq30": {"short_q_mult": 10.0, "short_q_wait_s": 30.0},
    "fresh30": {"fresh_wait_s": 30.0},
    "fresh60": {"fresh_wait_s": 60.0},
    "fresh120": {"fresh_wait_s": 120.0},
    "fresh300": {"fresh_wait_s": 300.0},
    "hyst3": {"hyst_s": 3.0},
    "hyst10": {"hyst_s": 10.0},
    "hyst30": {"hyst_s": 30.0},
    "hyst60": {"hyst_s": 60.0},
    "hyst180": {"hyst_s": 180.0},
    "hyst600": {"hyst_s": 600.0},
    "hyst3q25": {"hyst_s": 3.0, "hyst_front": 0.25},
    "hyst10q25": {"hyst_s": 10.0, "hyst_front": 0.25},
    "hyst30q25": {"hyst_s": 30.0, "hyst_front": 0.25},
    "hyst60q25": {"hyst_s": 60.0, "hyst_front": 0.25},
    "hyst180q25": {"hyst_s": 180.0, "hyst_front": 0.25},
    "hyst600q25": {"hyst_s": 600.0, "hyst_front": 0.25},
    "hyst3q40": {"hyst_s": 3.0, "hyst_front": 0.40},
    "hyst10q40": {"hyst_s": 10.0, "hyst_front": 0.40},
    "hyst30q40": {"hyst_s": 30.0, "hyst_front": 0.40},
    "hyst60q40": {"hyst_s": 60.0, "hyst_front": 0.40},
    "hyst180q40": {"hyst_s": 180.0, "hyst_front": 0.40},
    "hyst600q40": {"hyst_s": 600.0, "hyst_front": 0.40},
    "hyst180q15": {"hyst_s": 180.0, "hyst_front": 0.15},
    "hyst180q60": {"hyst_s": 180.0, "hyst_front": 0.60},
    "hyst180q100": {"hyst_s": 180.0, "hyst_front": 1.00},
    "hyst180q25i60": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_imb": 0.6},
    "hyst180q25i75": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_imb": 0.75},
    "hyst180q25i90": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_imb": 0.9},
    "hyst180i75": {"hyst_s": 180.0, "hyst_imb": 0.75},
    "hyst180q25n1": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_n": 1},
    "hyst180q25n2": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_n": 2},
    "hyst180q40n1": {"hyst_s": 180.0, "hyst_front": 0.40, "hyst_n": 1},
    "hyst30q25n1": {"hyst_s": 30.0, "hyst_front": 0.25, "hyst_n": 1},
    "b1d2": {"horizon_s": 120.0},
    "b1d5": {"horizon_s": 300.0},
    "b1d10": {"horizon_s": 600.0},
    "hq25d2": {"hyst_s": 180.0, "hyst_front": 0.25, "horizon_s": 120.0},
    "hq25d5": {"hyst_s": 180.0, "hyst_front": 0.25, "horizon_s": 300.0},
    "hq25d10": {"hyst_s": 180.0, "hyst_front": 0.25, "horizon_s": 600.0},
    "noimp": {"improve_wide": False},
    "mkt": {"theta": 0.0},
    "fresh300h": {"fresh_wait_s": 300.0, "hyst_s": 180.0, "hyst_front": 0.25},
    "blind5": {"fresh_wait_s": 5.0, "fresh_blind": True},
    "blind30": {"fresh_wait_s": 30.0, "fresh_blind": True},
    "hyst005": {"hyst_s": 0.05},
    "hyst02": {"hyst_s": 0.2},
    "hyst1": {"hyst_s": 1.0},
    "hyst180q25s0": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0},
    "hyst3q25s0": {"hyst_s": 3.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0},
    "hyst10q25s0": {"hyst_s": 10.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0},
    "hyst30q25s0": {"hyst_s": 30.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0},
    "hyst60q25s0": {"hyst_s": 60.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0},
    "hyst600q25s0": {"hyst_s": 600.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0},
    "hyst180q10s0": {"hyst_s": 180.0, "hyst_front": 0.10, "hyst_settle_ms": 0.0},
    "hyst180q15s0": {"hyst_s": 180.0, "hyst_front": 0.15, "hyst_settle_ms": 0.0},
    "hyst180q40s0": {"hyst_s": 180.0, "hyst_front": 0.40, "hyst_settle_ms": 0.0},
    "hyst180q60s0": {"hyst_s": 180.0, "hyst_front": 0.60, "hyst_settle_ms": 0.0},
    "hyst180q100s0": {"hyst_s": 180.0, "hyst_front": 1.00, "hyst_settle_ms": 0.0},
    "hyst180q25s2": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 2.0},
    "hyst180q25s10": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 10.0},
    "hyst180q25s200": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 200.0},
    "hyst180q25s1000": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 1000.0},
    "hq25s0d2": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0, "horizon_s": 120.0},
    "hq25s0d5": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0, "horizon_s": 300.0},
    "hq25s0d10": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0, "horizon_s": 600.0},
    "hq25s0nox": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0, **NOX},
    "hq25s0strict": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_settle_ms": 0.0, **STRICT},
    "noimphq25": {"hyst_s": 180.0, "hyst_front": 0.25, "improve_wide": False},
    "hq25w": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_kind": 1},
    "hq25a": {"hyst_s": 180.0, "hyst_front": 0.25, "hyst_kind": 2},
    "hyst180w": {"hyst_s": 180.0, "hyst_kind": 1},
    "hyst180a": {"hyst_s": 180.0, "hyst_kind": 2},
    "B1strict": STRICT,
    "B1nox": NOX,
    "hq25nox": {"hyst_s": 180.0, "hyst_front": 0.25, **NOX},
    "hq25strict": {"hyst_s": 180.0, "hyst_front": 0.25, **STRICT},
    "hq40strict": {"hyst_s": 180.0, "hyst_front": 0.40, **STRICT},
}
B0_VARIANTS: dict[str, dict[str, float]] = {  # the desk's rule with one change
    "B0hq25": {"hyst_s": 180.0, "hyst_front": 0.25},
    "B0hq40": {"hyst_s": 180.0, "hyst_front": 0.40},
    "B0imp": {"improve_wide": True},
    "B0strict": STRICT,
    "B0nox": NOX,
}
SOURCES = ("same", "through", "crossadd", "resid", "aggr", "bookout")  # where lots were filled
Job = tuple[str, str, float, int, str, float, tuple[str, ...], str, int]
HORIZONS_S = (0.1, 1, 10, 60, 300)  # markout horizons


class Top:
    """Observer for ``sim.run``: time, best bid and best ask at every change of either."""

    def __init__(self) -> None:
        self.t, self.b, self.a = array("q"), array("q"), array("q")
        self.last = (0, 0)

    def __call__(self, sim: Sim, ts: int) -> bool:
        bb, ba = sim.book.best_bid, sim.book.best_ask
        if bb and ba and (bb, ba) != self.last:
            self.last = (bb, ba)
            self.t.append(ts)
            self.b.append(bb)
            self.a.append(ba)
        return False


def policies(root: str, world: str, only: tuple[str, ...] = ()) -> list[Policy]:
    b0 = dataclasses.replace(rule("B0", root, world), timer=True)
    b1 = dataclasses.replace(rule("B1", root, world), timer=True)
    out = [b0, b1]
    out += [dataclasses.replace(b1, name=n, **kw) for n, kw in VARIANTS.items()]  # type: ignore[arg-type]
    out += [dataclasses.replace(b0, name=n, **kw) for n, kw in B0_VARIANTS.items()]  # type: ignore[arg-type]
    return [p for p in out if p.name == "B1" or not only or p.name in only]


def replay_day(job: Job, trace: bool = False, observer: Top | None = None) -> list[VOrder]:
    day, root, size_k, every, world, latency_ms, only, clock, ack = job
    recs = load_day(day, f"{root}.v.0").recs
    if clock not in ("recv", "exch"):
        raise ValueError(f"clock must be recv or exch, not {clock}")
    return run(
        recs,
        TICK[root],
        arrivals(day, root, every, 2, [lots_for(root, size_k)], 60.0 * every),
        policies(root, world, only),
        latency_ns=int(latency_ms * 1e6),
        next_dir=next_mid_dir(recs) if world == "ADV" else None,  # the ADV world reads it
        trace=trace,
        observer=observer,
        ts_event=load_event_ts(day, f"{root}.v.0") if clock == "exch" else None,
        ack_decide=bool(ack & 1),
        wake_exact=bool(ack & 2),
        coalesce=bool(ack & 4),
        skip_aggr_fills=bool(ack & 8),
    )


def one(job: Job) -> pd.DataFrame:
    day, root = job[0], job[1]
    orders = replay_day(job)
    rows = [
        {
            "root": root,
            "day": day,
            "t_arr": o.t_arr,
            "is_buy": o.is_buy,
            "rule": o.policy.name,
            "cost_ticks": (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0),
            "dur_s": (o.t_done - o.t_arr) / 1e9,
            "stopped": o.stopped,
            "timed_out": o.timed_out,
            "n_join": o.n_join,
            **{f"lots_{k}": o.src.get(k, 0) for k in SOURCES},
            "lots": o.total,
            "ahead0": o.ahead0,
            "level0": o.level0,
            "lone_behind": o.lone_behind,
            "thru_behind": o.thru_behind,
        }
        for o in orders
        if o.started and o.rem <= 0
    ]
    return pd.DataFrame(rows)


def one_markout(job: Job) -> pd.DataFrame:
    """As ``one``, plus the fill premium against the mid some seconds after each fill."""
    day, root = job[0], job[1]
    top = Top()
    tick = TICK[root]
    orders = replay_day(job, trace=True, observer=top)
    t = np.frombuffer(top.t, dtype=np.int64)
    mid = (np.frombuffer(top.b, dtype=np.int64) + np.frombuffer(top.a, dtype=np.int64)) / (2 * tick)
    rows = []
    for o in orders:
        if not (o.started and o.rem <= 0) or o.tr is None:
            continue
        sign = 1.0 if o.is_buy else -1.0
        fills = [(r[1], r[2] / tick, r[3]) for r in o.tr if r[0] == "fill"]
        ft = np.array([f[0] for f in fills], dtype=np.int64)
        px = np.array([f[1] for f in fills])
        q = np.array([f[2] for f in fills], dtype=np.float64)
        row = {
            "root": root,
            "day": day,
            "t_arr": o.t_arr,
            "is_buy": o.is_buy,
            "rule": o.policy.name,
            "cost_ticks": sign * (o.cash / o.total - o.micro0),
        }
        for h in HORIZONS_S:
            i = np.searchsorted(t, ft + int(h * 1e9), side="right") - 1
            row[f"prem{h:g}_ticks"] = float(sign * np.sum(q * (px - mid[i])) / q.sum())
        rows.append(row)
    return pd.DataFrame(rows)


def tag_of(world: str, size_k: float, every: int, latency_ms: float, clock: str, ack: int) -> str:
    return (
        f"{world}_{size_k:g}k_{every}m"
        + ("" if latency_ms == 1.0 else f"_{latency_ms:g}ms")
        + ("" if clock == "recv" else f"_{clock}")
        + ("_ack" if ack & 1 else "")
        + ("_exact" if ack & 2 else "")
        + ("_pkt" if ack & 4 else "")
        + ("_naf" if ack & 8 else "")
    )


def markout(
    folder: Path, size_k: float, world: str, only: tuple[str, ...], clock: str, latency_ms: float
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    jobs: list[Job] = [
        (d, r, size_k, 1, world, latency_ms, only, clock, 0) for d in dev_days() for r in ROOTS
    ]
    with ProcessPoolExecutor(12) as ex:
        o = pd.concat(list(ex.map(one_markout, jobs)), ignore_index=True)
    tag = tag_of(world, size_k, 1, latency_ms, clock, 0)
    o.to_parquet(folder / f"markout_{tag}.parquet")
    rng = np.random.default_rng(0)
    key = ["root", "day", "t_arr", "is_buy"]
    cols = ["cost_ticks"] + [f"prem{h:g}_ticks" for h in HORIZONS_S]
    wide = {c: o.pivot_table(index=key, columns="rule", values=c).dropna() for c in cols}
    days = wide["cost_ticks"].index.get_level_values("day").to_numpy()
    print(f"== {tag}: {len(days)} orders; mean per rule, then minus B1 [95% by day]")
    print(f"{'rule':10s}" + "".join(f"{c.removesuffix('_ticks'):>34s}" for c in cols))
    for name in wide["cost_ticks"].columns:
        line = f"{name:10s}"
        for c in cols:
            w = wide[c]
            d = (w[name] - w["B1"]).to_numpy()
            by = pd.Series(d).groupby(days)
            sm, n = by.sum().to_numpy(), by.size().to_numpy()
            idx = rng.integers(0, len(sm), size=(2000, len(sm)))
            r = sm[idx].sum(axis=1) / n[idx].sum(axis=1)
            lo, hi = np.quantile(r, [0.025, 0.975])
            line += f"  {w[name].mean():+.4f} {d.mean():+.4f} [{lo:+.4f},{hi:+.4f}]"
        print(line)


def replay(
    folder: Path,
    size_k: float,
    every: int,
    world: str,
    latency_ms: float,
    only: tuple[str, ...],
    clock: str,
    ack: int,
    days: list[str] | None = None,
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    jobs: list[Job] = [
        (d, r, size_k, every, world, latency_ms, only, clock, ack)
        for d in (dev_days() if days is None else days)
        for r in ROOTS
    ]
    parts = []
    with ProcessPoolExecutor(12) as ex:
        for job, res in zip(jobs, ex.map(one, jobs), strict=True):
            parts.append(res)
            print(job[0], job[1], len(res), "rows", flush=True)
    tag = tag_of(world, size_k, every, latency_ms, clock, ack)
    pd.concat(parts, ignore_index=True).to_parquet(folder / f"orders_{tag}.parquet")


def prereg(folder: Path, which: str) -> None:
    """The registered rules in the registered cells, on the development days (``dev``, as often as
    wanted) or on the test days (``test``: once, after the pre-registration file exists)."""
    if which == "dev":
        days = dev_days()
    elif which == "test":
        if not (REPO / PREREG_FILE).is_file():
            raise SystemExit(f"{PREREG_FILE} is missing: register before the read")
        if any(folder.glob("orders_*.parquet")):
            raise SystemExit(f"{folder} already holds a read of the test days: one read only")
        days = (REPO / "runs" / "test_days.txt").read_text().split()
    else:
        raise SystemExit("prereg <folder> dev|test")
    for world, size_k, clock in PREREG_CELLS:
        replay(folder, size_k, 1, world, 1.0, PREREG_RULES, clock, PREREG_ACK, days)


def table(folder: Path) -> None:
    rng = np.random.default_rng(0)
    key = ["root", "day", "t_arr", "is_buy"]
    for f in sorted(folder.glob("orders_*.parquet")):
        o = pd.read_parquet(f)
        w = o.pivot_table(index=key, columns="rule", values="cost_ticks").dropna()
        dur = o.pivot_table(index=key, columns="rule", values="dur_s").reindex(w.index)
        late = o.pivot_table(index=key, columns="rule", values="timed_out", aggfunc="mean")
        late = late.reindex(w.index)
        days = w.index.get_level_values("day").to_numpy()
        uniq = np.unique(days)
        print(
            f"\n== {f.stem.removeprefix('orders_')}: {len(w)} orders on {len(uniq)} days; "
            f"B1 costs {w['B1'].mean():.4f} tick"
        )
        print(
            f"{'rule':12s} {'cost':>7s} {'minus B1 [95% by day]':>30s} {'days cheaper':>13s} "
            f"{'same cost':>10s} {'1+ tick better':>15s} {'1+ tick worse':>14s} {'median s':>9s} "
            f"{'90% s':>7s} {'cost >= 1 tick':>15s} {'timed out':>10s}"
        )
        for name in w.columns:
            d = (w[name] - w["B1"]).to_numpy()
            by = pd.Series(d).groupby(days)
            s, n = by.sum().to_numpy(), by.size().to_numpy()
            idx = rng.integers(0, len(s), size=(2000, len(s)))
            r = s[idx].sum(axis=1) / n[idx].sum(axis=1)
            lo, hi = np.quantile(r, [0.025, 0.975])
            cheaper = int((by.mean() < 0).sum())
            print(
                f"{name:12s} {w[name].mean():7.4f} {d.mean():+9.4f} [{lo:+.4f}, {hi:+.4f}] "
                f"{cheaper:>6d} of {len(uniq)} {np.mean(d == 0):>10.1%} "
                f"{np.mean(d <= -1.0):>15.2%} {np.mean(d >= 1.0):>14.2%} "
                f"{dur[name].median():9.1f} {dur[name].quantile(0.9):7.1f} "
                f"{np.mean(w[name] >= 1.0):>15.2%} {late[name].mean():>10.2%}"
            )


def queue(folder: Path) -> None:
    """Where the first order was placed, and the paired difference to B1 by that place."""
    key = ["root", "day", "t_arr", "is_buy"]
    for f in sorted(folder.glob("orders_*.parquet")):
        o = pd.read_parquet(f)
        if "ahead0" not in o:
            continue
        o["share"] = o["lots"] / (o["lots"] + o["level0"].clip(lower=0))
        cost = o.pivot_table(index=key, columns="rule", values="cost_ticks").dropna()
        print(f"\n== {f.stem.removeprefix('orders_')}: first placement and fill sources")
        head = "".join(f"{k:>10s}" for k in SOURCES)
        print(
            f"{'rule':12s} {'never rested':>13s} {'lots ahead: median':>19s} {'mean':>7s} "
            f"{'own share of level':>19s} {'joins':>6s}{head} {'lone, lots ahead':>17s} "
            f"{'through, lots ahead':>20s}"
        )
        for name, g in o.groupby("rule"):
            rested = g[g["ahead0"] >= 0]
            src = "".join(f"{g[f'lots_{k}'].sum() / g['lots'].sum():>10.1%}" for k in SOURCES)
            lone = g["lone_behind"].sum() / g["lots"].sum()
            thru = g["thru_behind"].sum() / g["lots"].sum()
            print(
                f"{name!s:12s} {1 - len(rested) / len(g):>13.2%} {rested['ahead0'].median():>19.0f} "
                f"{rested['ahead0'].mean():>7.0f} {rested['share'].median():>19.1%} "
                f"{g['n_join'].mean():>6.2f}{src} {lone:>17.2%} {thru:>20.2%}"
            )
        for name in cost.columns:
            if name in ("B0", "B1"):
                continue
            g = o[o["rule"] == name].set_index(key).reindex(cost.index)
            d = (cost[name] - cost["B1"]).to_numpy()
            bins = pd.cut(
                g["share"].where(g["ahead0"] >= 0),
                [0, 0.02, 0.1, 0.5, 1.0],
                labels=["<= 2%", "2-10%", "10-50%", "> 50%"],
            ).astype(object)
            bins = bins.where(g["ahead0"] >= 0, "never rested")
            parts = []
            for lab in ("never rested", "<= 2%", "2-10%", "10-50%", "> 50%"):
                m = (bins == lab).to_numpy()
                if m.any():
                    parts.append(f"{lab}: {m.mean():.1%} of orders, {d[m].sum() / len(d):+.4f}")
            print(
                f"  {name} minus B1 by own share of the level joined first -> " + "; ".join(parts)
            )


def names(arg: str) -> tuple[str, ...]:
    return () if arg == "all" else tuple(arg.split(","))


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "run":
        size_k = float(argv[2]) if len(argv) > 2 else 1.0
        every = int(argv[3]) if len(argv) > 3 else 1
        world = argv[4] if len(argv) > 4 else "RK"
        latency_ms = float(argv[5]) if len(argv) > 5 else 1.0
        only = names(argv[6]) if len(argv) > 6 else ()
        clock = argv[7] if len(argv) > 7 else "recv"
        ack = int(argv[8]) if len(argv) > 8 else 0
        replay(Path(argv[1]), size_k, every, world, latency_ms, only, clock, ack)
        return 0
    if len(argv) == 3 and argv[0] == "prereg":
        prereg(Path(argv[1]), argv[2])
        return 0
    if len(argv) == 2 and argv[0] == "table":
        table(Path(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "queue":
        queue(Path(argv[1]))
        return 0
    if len(argv) >= 2 and argv[0] == "markout":
        size_k = float(argv[2]) if len(argv) > 2 else 1.0
        world = argv[3] if len(argv) > 3 else "RK"
        only = names(argv[4]) if len(argv) > 4 else ()
        clock = argv[5] if len(argv) > 5 else "recv"
        latency_ms = float(argv[6]) if len(argv) > 6 else 1.0
        markout(Path(argv[1]), size_k, world, only, clock, latency_ms)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
