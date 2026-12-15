"""Order movie: watch one parent order being worked under B0, B1 and B2, step by step.

One self-contained HTML page per order, in runs/viz/ (git-ignored), with a copy in the preview
folder when it exists (``VIZ_SERVE_DIR``, default the session scratchpad's ``serve``):

1. an animated depth ladder: price levels as rows, bids and asks as bars, our resting order inside
   its level with the lots ahead of it and behind it, the lots a cross takes; play / pause, a
   slider, our steps one by one or the book in real time;
2. beside it, on the same clock: best bid and ask, mid and weighted mid, the own side's share of
   the touch, our child orders and fills, the lots filled and the running cost against the
   arrival weighted mid;
3. every step of the order in words, from the replay's own trace: what was decided and why;
4. the same order under each rule side by side, with a summary table.

The replay is the frozen configuration of scripts/playbook.py (exchange clock, 1 ms latency,
timer on, exact wake-ups, aggressor fill records skipped; ZT matched by the K algorithm), fill
world RK unless ``--world`` says otherwise; every rule has the same time allowed and sweeps what is
left at its end. Development days only (runs/wave1/dev_days.txt): any other day is refused.

PRIVATE OUTPUT. The pages show the desk's rule (B0) at work against the book. They never draw or
print its threshold or stop, but the share of the touch is drawn next to B0's crosses, so a page
must not be published or committed (runs/ is git-ignored).

Usage (uv run --locked python scripts/viz_order_movie.py ...):
  <day> <root> <HH:MM:SS> <buy|sell> <size_k> [rules=B0,B1,B2] [allowed_s=1800]
        one order by hand: day YYYYMMDD, New York time, size in USD 1,000 of DV01
  random [seed] [size_k=1] [allowed_s=1800] [root=ZN] [rules=B0,B1,B2]
        a random development day and time between 08:00 and 14:56 New York, random side
  examples      the three example movies and the index page
  index         rebuild runs/viz/index.html from the movies in runs/viz
Options: --world RK|R0|full (fill world), --out NAME.html, --note "text for the index page".
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import random
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.io import to_json
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

from ustexec.lifetime import (
    NY,
    SOURCES,
    OrderSpec,
    dev_days,
    fmt_price,
    lots_for,
    order,
    random_order,
    tail_ns,
)
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import (
    B2_CLIP_FROM_S,
    B2_CLIP_K,
    B2_CLIP_MIN_S,
    B2_PACE,
    B2_STAGES,
    B2_TURN_S,
    B2_WHOLE,
    DV01_USD,
    PRORATA,
    RULES,
    TICK,
    TICK_USD,
    WORLDS,
    b2,
    rule,
)
from ustexec.sim import Policy, VOrder, run

OUT = REPO / "runs" / "viz"
SERVE = Path(
    os.environ.get("VIZ_SERVE_DIR", "/private/tmp/claude-501/s/031219539900/scratchpad/serve")
)
LEVELS = 10  # depth recorded on each side
PRE_NS = 20_000_000_000  # the book is recorded from this long before the arrival
LATENCY_NS = 1_000_000
NAMES = ("B0", "B1", "B2")
GRID_FRAMES = 300  # evenly spaced frames over the window (the "real time" view)
BOOK_FRAMES = 900  # at most this many frames at book changes (all of them when fewer)
SERIES_MAX = 4000  # points per time series in the charts
MERGE_NS = 1_000_000  # passive fills at one price this close together are one step
NEAR_NS = 5_000_000  # two crosses this close are "the same moment" for the side-by-side notes

# One colour scheme (validated with the dataviz skill's checker, light surface): bids blue,
# asks orange; the three rules violet, green, magenta (all pairs pass the colour-blind and
# normal-vision floors, contrast >= 3:1); text in two inks; hairline grid.
INK, INK2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
BID, ASK = "#257de0", "#f47230"
RULE_COLORS = {"B0": "#6a4ce2", "B1": "#008a17", "B2": "#d6408f"}
EXTRA_COLORS = ("#6a4ce2", "#008a17", "#d6408f")
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

# How a passive fill came about, short (the long words are lifetime.SOURCES, shown on hover).
HOW = {
    "same": "trades at our price, the queue ahead of us gone",
    "through": "a trade through our price",
    "resid": "the rest of an aggressor that reached our price",
    "crossadd": "an opposite order posted at our price",
    "prorata": "our pro-rata share of a trade",
}
PLAN = {
    "B0": "the desk's rule: rest at the best price; cross when the book leans against the order; "
    "the desk's stop; sweep what is left at the deadline",
    "B1": "rest at the best price (one tick inside a spread of two ticks or more), follow the "
    "touch, never cross on the imbalance; the desk's stop; sweep at the deadline",
}


def color(name: str, i: int) -> str:
    return RULE_COLORS.get(name, EXTRA_COLORS[i % len(EXTRA_COLORS)])


# ---------------------------------------------------------------- the rules and the replay ----
def policies(
    root: str, lots: int, allowed_s: float, world: str, names: Sequence[str]
) -> list[Policy]:
    """The rules as replayed by scripts/playbook.py's final family: timer on, the same deadline."""
    out = []
    for n in names:
        if n == "B2":
            out.append(b2(root, lots, allowed_s, world))
        elif n in RULES and n not in ("B2", "B0C"):
            base = rule(n, root, world)
            out.append(dataclasses.replace(base, timer=True, horizon_s=float(allowed_s)))
        else:
            msg = f"unknown rule {n!r}; have B0, B1, B2, B0+follow, B1+follow"
            raise ValueError(msg)
    return out


class Recorder:
    """Observer for ``sim.run``: the book (LEVELS a side) at every change and each traced order's
    state (resting price, lots ahead, lots left, lots at its price, lots shown) at every change,
    from PRE_NS before the arrival until a moment after the last order is done."""

    def __init__(self, t_arr: int, tick: int, levels: int = LEVELS) -> None:
        self.t_arr = t_arr
        self.t_from = t_arr - PRE_NS
        self.tick = tick
        self.levels = levels
        self.depth: list[tuple[int, ...]] = []
        self.last: tuple[int, ...] | None = None
        self.state: list[list[tuple[int, ...]]] = []
        self.last_state: list[tuple[int, ...] | None] = []
        self.t_stop = 0

    def __call__(self, sim: Any, ts: int) -> bool:
        if ts < self.t_from:
            return False
        bk = sim.book
        bb, ba = bk.best_bid, bk.best_ask
        if bb and ba:
            tick, n = self.tick, self.levels
            row = (
                bb,
                ba,
                *(bk.level_qty(True, bb - i * tick) for i in range(n)),
                *(bk.level_qty(False, ba + i * tick) for i in range(n)),
            )
            if row != self.last:
                self.depth.append((ts, *row))
                self.last = row
        if not sim.orders:
            return False
        if not self.state:
            self.state = [[] for _ in sim.orders]
            self.last_state = [None for _ in sim.orders]
        busy = False
        for i, o in enumerate(sim.orders):
            if o.rem > 0 or not o.started:
                busy = True
            lvl = bk.level_qty(o.is_buy, o.rest_px) if o.rest_px else 0
            st = (o.rest_px, o.ahead_qty, o.rem if o.started else o.total, lvl, o.disp)
            if st != self.last_state[i]:
                self.state[i].append((ts, *st))
                self.last_state[i] = st
        if busy:
            return False
        if self.t_stop == 0:
            t_end = max(o.t_done for o in sim.orders)
            self.t_stop = t_end + tail_ns(t_end - self.t_arr)
        return ts >= self.t_stop


def replay(
    spec: OrderSpec, allowed_s: float, names: Sequence[str], world: str
) -> tuple[list[Policy], list[VOrder], Recorder]:
    if spec.day not in dev_days():
        msg = f"{spec.day} is not a development day: other days are never replayed or shown"
        raise ValueError(msg)
    root = spec.root
    pols = policies(root, spec.lots, allowed_s, world, names)
    recs = load_day(spec.day, spec.symbol).recs
    rec = Recorder(spec.t_arr, TICK[root])
    orders = run(
        recs,
        TICK[root],
        [(spec.t_arr, spec.is_buy, spec.lots)],
        pols,
        latency_ns=LATENCY_NS,
        ts_event=load_event_ts(spec.day, spec.symbol),
        wake_exact=True,
        skip_aggr_fills=True,
        prorata=PRORATA.get(root, 0.0),
        kalgo=root in PRORATA,
        k_conserve=root in PRORATA,
        trace=True,
        observer=rec,
    )
    if not orders or any(not o.started or o.rem > 0 for o in orders):
        msg = f"the order did not finish inside the day file: {spec.describe()}"
        raise RuntimeError(msg)
    return pols, orders, rec


# ---------------------------------------------------------------- the order's life in words ----
def dur(s: float) -> str:
    """Seconds as words: 0.8 ms, 340 ms, 3.4 s, 45 s, 4 min 05 s, 30 min."""
    a = abs(s)
    if a < 1e-3:
        return f"{a * 1e6:.0f} µs"
    if a < 1:
        return f"{a * 1e3:.1f} ms" if a < 0.01 else f"{a * 1e3:.0f} ms"
    if a < 10:
        return f"{a:.1f} s"
    if a < 59.5:
        return f"{a:.0f} s"
    m, sec = divmod(round(a), 60)
    return f"{m} min" if sec == 0 else f"{m} min {sec:02d} s"


def shown_at(pol: Policy, rem: int, due: int, t_arr: int) -> int:
    """Lots a new child shows (``Sim._display`` for a clipped order; everything otherwise)."""
    if pol.slice_lots <= 0:
        return rem
    shown = pol.slice_lots
    if pol.pace_s > 0:
        left_ns = int(pol.pace_s * 1e9) - (due - t_arr)
        if left_ns <= 0:
            return rem
        turns = max(1.0, left_ns / (pol.pace_turn_s * 1e9))
        shown = max(shown, int(-(-rem // turns)))
    return min(rem, shown)


@dataclass(slots=True)
class Step:
    """One step of a rule's order: a decision, an action reaching the exchange, a fill, a note."""

    t: int  # ns, exchange clock
    kind: str  # arrive, decide, rest, cross, fill, sweep, done, note
    text: str
    why: str = ""
    px: float = 0.0  # ticks
    lots: int = 0
    left: int = 0
    ahead: int = 0
    shown: int = 0
    passive: bool = False
    took: list[tuple[int, int]] = field(default_factory=list)  # (price in ticks, lots) taken
    clip: int = 0
    src: str = ""  # passive fills: how they came about (lifetime.SOURCES)
    n: int = 1  # passive fills: real trades merged into this step
    t_first: int = 0  # passive fills: time of the first of them
    act: str = ""  # decisions: the action decided (ioc = a cross, sweep = a market order)


class Narrator:
    """Reads one rule's raw trace (``VOrder.tr``) and writes its steps in words. Never states a
    private parameter of B0 (its threshold or stop) or the share of the touch at a cross."""

    def __init__(self, o: VOrder, spec: OrderSpec, allowed_s: float) -> None:
        self.o, self.spec, self.allowed_s = o, spec, allowed_s
        self.pol = o.policy
        self.name = o.policy.name
        self.root = spec.root
        self.tick = TICK[spec.root]
        self.own, self.far = ("bid", "ask") if o.is_buy else ("ask", "bid")
        self.verb = "buy" if o.is_buy else "sell"
        self.mode = self._mode()
        self.steps: list[Step] = []

    def _mode(self) -> str:
        p = self.pol
        if p.slice_lots > 0:
            return "clips"
        if p.cross_stages:
            return "stages"
        if p.theta <= 1.0:
            return "b0"
        return "b1"

    def p(self, px: int) -> str:
        return fmt_price(px / self.tick, self.root)

    def left_s(self, ts: int) -> float:
        return self.pol.horizon_s - (ts - self.o.t_arr) / 1e9

    def plan(self) -> str:
        if self.name in PLAN:
            return f"{self.name}: {PLAN[self.name]}."
        if self.name != "B2":
            return f"{self.name}: {RULES.get(self.name, '')}."
        lots, allowed = self.spec.lots, self.allowed_s
        if self.mode == "clips":
            clip = self.pol.slice_lots
            return (
                f"B2: above {B2_WHOLE * B2_CLIP_K:g}k of DV01 with {dur(B2_CLIP_FROM_S)} or more: "
                f"shows {clip:,} lots ({B2_CLIP_K:g}k DV01) at a time, about "
                f"{math.ceil(lots / clip)} clips; each clip rests at the best {self.own} and the "
                f"next one joins when it has filled; paced to be done by "
                f"{B2_PACE:.0%} of the {dur(allowed)} ({dur(B2_PACE * allowed)}): a clip grows "
                f"when the order is behind; no cross until the last 45 s; sweep at the deadline."
            )
        if self.mode == "b0":
            return (
                f"B2: above {B2_WHOLE * B2_CLIP_K:g}k of DV01 with {dur(B2_CLIP_MIN_S)} to "
                f"{dur(B2_CLIP_FROM_S)} allowed, the order is worked by the desk's rule (B0) as "
                f"it is."
            )
        return (
            "B2: B1 (rest whole at the best price, never cross on the imbalance) until 45 s are "
            "left; then B0's cross, more willing at 20 s and 5 s left; sweep at the deadline."
        )

    def stage(self, ts: int) -> str:
        """Which time-left stage of B2 is on at ``ts`` (no thresholds, only the schedule)."""
        left = self.left_s(ts)
        words = {
            0.0: "at B0's threshold",
            -0.1: "B0's threshold lowered by 0.1",
            -0.2: "B0's threshold lowered by 0.2",
        }
        on = [add for s, add in B2_STAGES if left <= s]
        if not on:
            return ""
        return f"{dur(max(left, 0.0))} left: the time-left cross is on ({words[min(on)]})"

    def add(self, st: Step) -> None:
        self.steps.append(st)

    def build(self) -> list[Step]:
        o = self.o
        assert o.tr is not None
        dec: tuple[Any, ...] | None = None
        taken: list[tuple[int, int, str]] = []
        n_act = 0
        last_act = ""
        clip_no = 0
        shown_left = 0  # lots of the current clip not yet filled
        clip_done = False  # the last clip filled whole: the next join is a new clip
        n_clips = math.ceil(o.total / self.pol.slice_lots) if self.pol.slice_lots else 0
        for r in o.tr:
            tag, ts = r[0], int(r[1])
            if tag == "start":
                _, _, bb, ba, bq, aq = r
                self.add(
                    Step(
                        ts,
                        "arrive",
                        f"Arrival: {self.verb} {o.total:,} lots. Bid {self.p(bb)} × {bq:,}, "
                        f"ask {self.p(ba)} × {aq:,}; benchmark = arrival weighted mid "
                        f"{fmt_price(o.micro0, self.root, fine=True)}.",
                        why=self.plan(),
                        left=o.total,
                    )
                )
            elif tag == "decide":
                dec = r
                kind = str(r[2])
                if kind == "ioc":
                    self.add(Step(ts, "decide", self._cross_reason(r), left=int(r[15]), act="ioc"))
                elif kind == "sweep":
                    if r[13]:
                        text = (
                            f"The weighted mid has moved against the order by the desk's stop: "
                            f"{self.name} sends a market order for the {int(r[15]):,} lots left."
                        )
                    else:
                        text = (
                            f"The {dur(self.pol.horizon_s)} allowed are up: {self.name} sends a "
                            f"market order for the {int(r[15]):,} lots left."
                        )
                    self.add(Step(ts, "decide", text, left=int(r[15]), act="sweep"))
            elif tag == "fill":
                _, _, px, q, passive, src, left = r
                if not passive:
                    taken.append((int(px), int(q), str(src)))
                    continue
                q = int(q)
                prev = self.steps[-1] if self.steps else None
                # fills at one price, of one kind, less than MERGE_NS apart: one step
                merged = (
                    prev is not None
                    and prev.kind == "fill"
                    and ts - prev.t <= MERGE_NS
                    and prev.px == px / self.tick
                    and prev.src == str(src)
                    and prev.clip == clip_no
                    and not (self.pol.slice_lots and shown_left == 0)
                )
                if self.pol.slice_lots:
                    shown_left = max(0, shown_left - q)
                n_tr, t_first = 1, ts
                if merged and prev is not None:
                    q += prev.lots
                    n_tr, t_first = prev.n + 1, prev.t_first
                    self.steps.pop()
                lots = q
                how = HOW.get(str(src), str(src))
                if n_tr > 1:
                    span = "at once" if ts == t_first else f"in {dur((ts - t_first) / 1e9)}"
                    text = (
                        f"Passive fills: {lots:,} @ {self.p(px)} from {n_tr} trades {span} "
                        f"({how}); {int(left):,} left."
                    )
                else:
                    text = f"Passive fill: {lots:,} @ {self.p(px)} ({how}); {int(left):,} left."
                why = ""
                if self.pol.slice_lots and clip_no:
                    if shown_left == 0 and left > 0:
                        clip_done = True
                        why = (
                            f"Clip {clip_no} (of about {n_clips}) has filled: it leaves the book; "
                            f"the next clip is decided now and joins the best {self.own} as a "
                            f"new order."
                        )
                    elif left > 0:
                        why = f"Clip {clip_no}: {shown_left:,} of its lots still rest."
                self.add(
                    Step(
                        ts,
                        "fill",
                        text,
                        why=why,
                        px=px / self.tick,
                        lots=lots,
                        left=int(left),
                        passive=True,
                        clip=clip_no,
                        src=str(src),
                        n=n_tr,
                        t_first=t_first,
                    )
                )
            elif tag == "act":
                _, _, kind, px, got, rest, ahead, left = r
                kind = str(kind)
                took = [(int(fp) // self.tick, int(fq)) for fp, fq, _ in taken]
                took_txt = ", ".join(f"{fq:,} @ {self.p(fp)}" for fp, fq, _ in taken)
                if kind == "join" and px:
                    why, new_clip = self._join_reason(dec, n_act, last_act, clip_done, px)
                    if new_clip:
                        clip_no += 1
                        clip_done = False
                    if got:
                        self.add(
                            Step(
                                ts,
                                "cross",
                                f"The book moved while the order was in flight: its limit "
                                f"{self.p(px)} was marketable and took {took_txt}; "
                                f"{int(left):,} left.",
                                px=px / self.tick,
                                lots=int(got),
                                left=int(left),
                                took=took,
                            )
                        )
                        if self.pol.slice_lots and not rest and left > 0:
                            clip_done = True  # the clip filled whole as it landed
                    if rest:
                        shown = shown_at(self.pol, int(left), ts, o.t_arr)
                        shown_left = shown
                        size = (
                            f"{shown:,} of the {int(left):,} left"
                            if shown < left
                            else (f"{int(left):,}")
                        )
                        clip_txt = ""
                        if self.pol.slice_lots:
                            clip_txt = f" (clip {clip_no} of about {n_clips})"
                        text = (
                            f"Rests {size} @ {self.p(rest)}{clip_txt}: {int(ahead):,} lots ahead "
                            f"in the queue."
                        )
                        self.add(
                            Step(
                                ts,
                                "rest",
                                text,
                                why=why,
                                px=rest / self.tick,
                                lots=shown,
                                left=int(left),
                                ahead=int(ahead),
                                shown=shown,
                                clip=clip_no,
                            )
                        )
                elif kind == "ioc":
                    tried = int(left) + int(got)
                    if got:
                        res = f"filled {int(got):,} ({took_txt})" + (
                            f", {int(left):,} left" if left else ""
                        )
                    else:
                        res = f"missed: the {self.far} at {self.p(px)} was gone; {int(left):,} left"
                    self.add(
                        Step(
                            ts,
                            "cross",
                            f"Cross: {self.verb} {tried:,} @ {self.p(px)}, fill-and-kill: {res}.",
                            why="The resting order is cancelled first; anything left re-joins "
                            f"the best {self.own}.",
                            px=px / self.tick,
                            lots=int(got),
                            left=int(left),
                            took=took,
                        )
                    )
                elif kind == "sweep":
                    head = "stop" if o.stopped else "deadline"
                    self.add(
                        Step(
                            ts,
                            "sweep",
                            f"Market order ({head}): took {took_txt or 'nothing'}; "
                            f"{int(left):,} left.",
                            lots=int(got),
                            left=int(left),
                            took=took,
                            px=(max if o.is_buy else min)(t[0] for t in took) if took else 0.0,
                        )
                    )
                taken.clear()
                dec = None
                n_act += 1
                last_act = kind
        avg = o.cash / o.total
        m0 = o.micro0
        cost = (avg - m0) if o.is_buy else (m0 - avg)
        usd = cost * TICK_USD[self.root] * o.total
        self.add(
            Step(
                o.t_done,
                "done",
                f"Done: {o.total:,} lots at an average of {fmt_price(avg, self.root, fine=True)}: "
                f"{cost:+.3f} tick a lot against the arrival weighted mid (USD {usd:+,.0f}), "
                f"after {dur((o.t_done - o.t_arr) / 1e9)}.",
                left=0,
                px=avg,
            )
        )
        return self.steps

    def _cross_reason(self, dec: tuple[Any, ...]) -> str:
        ts = int(dec[1])
        px = int(dec[3])
        what = f"cross: {self.verb} at the {self.far} {self.p(px)}, fill-and-kill"
        lean = f"the {self.far} side is thin against the {self.own} side: the book leans against the order"
        if self.mode == "stages":
            st = self.stage(ts)
            return f"{st}, and {lean}. {self.name} decides to {what} (it reaches the exchange 1 ms later)."
        if self.mode == "clips":
            st = self.stage(ts)
            return f"{st}, and {lean}. {self.name} decides to {what} for everything left."
        return f"{lean.capitalize()}. {self.name} decides to {what} (it reaches the exchange 1 ms later)."

    def _join_reason(
        self, dec: tuple[Any, ...] | None, n_act: int, last_act: str, clip_done: bool, px: int
    ) -> tuple[str, bool]:
        """Why a join was decided, and whether it starts a new clip."""
        if dec is None:
            return f"Joins the back of the queue at the best {self.own}.", n_act == 0
        rest0, bb, ba = int(dec[5]), int(dec[6]), int(dec[7])
        own_best = bb if self.o.is_buy else ba
        slicing = self.pol.slice_lots > 0
        pace = ""
        if slicing:
            due = int(dec[4])
            left = int(dec[15])
            shown = shown_at(self.pol, left, due, self.o.t_arr)
            late = self.pol.pace_s > 0 and due - self.o.t_arr >= int(self.pol.pace_s * 1e9)
            if late and left > self.pol.slice_lots:
                pace = f" Past {B2_PACE:.0%} of the time allowed: the child shows everything left."
            elif shown > self.pol.slice_lots:
                pace = (
                    f" Behind the pace: the child shows {shown:,} lots (what is left over the "
                    f"{B2_TURN_S:g}-second turns left) instead of {self.pol.slice_lots:,}."
                )
        if bb < px < ba:
            return (
                (
                    f"The spread is two ticks or more: rest one tick inside it, where a new queue "
                    f"forms.{pace}"
                ),
                rest0 == 0 and (n_act == 0 or clip_done),
            )
        if rest0 == 0:
            if n_act == 0:
                return f"Joins the back of the queue at the best {self.own}.{pace}", True
            if last_act == "ioc":
                return (
                    f"After the cross: re-join the back of the queue at the best {self.own}.{pace}",
                    False,
                )
            if clip_done:
                return (
                    f"The last clip filled: the next clip joins the best {self.own} at the back of its queue.{pace}",
                    True,
                )
            return f"Joins the back of the queue at the best {self.own}.{pace}", False
        moved = (own_best - rest0) // self.tick * (1 if self.o.is_buy else -1)
        if moved > 0:
            ticks = "a tick" if moved == 1 else f"{moved} ticks"
            way = "up" if self.o.is_buy else "down"
            return (
                (
                    f"The best {self.own} moved {way} {ticks}, away from the order: cancel it and "
                    f"join the new best {self.own} at the back of its queue.{pace}"
                ),
                False,
            )
        return f"Re-join at the best {self.own} ({self.p(own_best)}).{pace}", False


def side_notes(narr: list[Narrator]) -> None:
    """Notes that set the rules against each other ("B0 crosses here, B1 waits") and the moments
    at which B2's schedule changes (time-left stages, end of the pace)."""
    span = {n.name: (int(n.o.tr[0][1]) if n.o.tr else 0, n.o.t_done) for n in narr}
    crosses = {
        n.name: [s.t for s in n.steps if s.kind == "decide" and s.act == "ioc"] for n in narr
    }
    for n in narr:
        for t in crosses[n.name]:
            for m in narr:
                if m is n:
                    continue
                a, b = span[m.name]
                if not a <= t < b:
                    continue
                if any(abs(t - u) <= NEAR_NS for u in crosses[m.name]):
                    continue
                if m.mode == "b1":
                    why = f"{m.name} waits: it never crosses on the imbalance and keeps its place."
                elif m.mode in ("stages", "clips"):
                    st = m.stage(t)
                    if st:
                        why = (
                            f"{m.name} keeps resting: {st}, but the book does not lean far enough."
                        )
                    else:
                        why = (
                            f"{m.name} waits: its cross is off while more than 45 s are left "
                            f"({dur(m.left_s(t))} left)."
                        )
                else:
                    why = f"{m.name} keeps resting: the book does not lean far enough for it."
                m.steps.append(Step(t, "note", f"{n.name} decides to cross here. {why}"))
    for m in narr:
        if m.mode not in ("stages", "clips"):
            continue
        t_end = m.o.t_arr + int(m.pol.horizon_s * 1e9)
        a, b = span[m.name]
        words = {
            0.0: "the time-left cross is now on, at B0's threshold",
            -0.1: "the time-left cross gets more willing (B0's threshold lowered by 0.1)",
            -0.2: "the time-left cross gets more willing again (lowered by 0.2)",
        }
        for left_s, add in B2_STAGES:
            t = t_end - int(left_s * 1e9)
            if a <= t < b:
                m.steps.append(Step(t, "note", f"{dur(left_s)} left: {words[add]}."))
        if m.mode == "clips" and m.pol.pace_s > 0:
            t = m.o.t_arr + int(m.pol.pace_s * 1e9)
            if a <= t < b:
                m.steps.append(
                    Step(
                        t,
                        "note",
                        f"{B2_PACE:.0%} of the time allowed has passed: a new child "
                        "now shows everything that is left.",
                    )
                )
    for m in narr:
        m.steps.sort(key=lambda s: s.t)


# ---------------------------------------------------------------- the page's data ----------
def thin_idx(t: np.ndarray, keep: np.ndarray, n: int) -> np.ndarray:
    """Indices of at most about ``n`` rows: every row flagged ``keep`` (when they fit) and the last
    row of each of ``n`` equal time bins."""
    if len(t) <= n:
        return np.arange(len(t))
    bins = np.floor((t - t[0]) / max(float(t[-1] - t[0]), 1.0) * n).astype(np.int64)
    last = np.r_[bins[1:] != bins[:-1], True]
    if keep.sum() < n:
        last |= keep
    last[0] = True
    return np.flatnonzero(last)


def r6(a: Any) -> list[float]:
    return [round(float(v), 6) for v in a]


@dataclass(slots=True)
class Movie:
    spec: OrderSpec
    allowed_s: float
    world: str
    names: list[str]
    t0: int
    micro0: float
    win: tuple[int, int]  # ns from t0
    depth: np.ndarray  # rows: t (ns from t0), bid, ask, bids..., asks... (prices in ticks)
    narr: list[Narrator]
    states: list[np.ndarray]  # per rule rows: t, rest (ticks or 0), ahead, left, level, shown


def build(spec: OrderSpec, allowed_s: float, world: str, names: Sequence[str]) -> Movie:
    _, orders, rec = replay(spec, allowed_s, names, world)
    tick = TICK[spec.root]
    first = orders[0]
    assert first.tr is not None
    t0 = int(first.tr[0][1])
    t_end = max(o.t_done for o in orders)
    lead = tail_ns(t_end - spec.t_arr)
    t_stop = rec.t_stop or (t_end + lead)
    win = (-lead, t_stop - t0)
    dep = np.asarray(rec.depth, dtype=np.int64)
    dep[:, 0] -= t0
    dep[:, 1:3] //= tick  # prices in ticks; the sizes stay lots
    narr = [Narrator(o, spec, allowed_s) for o in orders]
    for n in narr:
        n.build()
    side_notes(narr)
    states = []
    for n, rows in zip(narr, rec.state, strict=True):
        st = np.asarray(rows, dtype=np.int64)
        rest = np.where(st[:, 1] > 0, st[:, 1] // tick, 0)
        shown = np.where(st[:, 5] > 0, st[:, 5], st[:, 3])
        from_rec = np.column_stack([st[:, 0] - t0, rest, st[:, 2], st[:, 3], st[:, 4], shown])
        # the actions land between exchange events: their own rows say where the order went
        acts = []
        for s in n.steps:
            if s.kind == "rest":
                acts.append((s.t - t0, round(s.px), s.ahead, s.left, s.ahead, s.shown))
            elif s.kind in ("cross", "sweep", "done"):
                acts.append((s.t - t0, 0, 0, s.left, 0, 0))
        a = np.asarray(acts, dtype=np.int64).reshape(-1, 6)
        both = np.concatenate([a, from_rec])
        order_ = np.lexsort((np.r_[np.zeros(len(a)), np.ones(len(from_rec))], both[:, 0]))
        states.append(both[order_])
    return Movie(spec, allowed_s, world, list(names), t0, first.micro0, win, dep, narr, states)


def at(t_rows: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Index of the last row at or before each time (0 when none)."""
    return np.maximum(np.searchsorted(t_rows, t, side="right") - 1, 0)


def frames(mv: Movie) -> dict[str, Any]:
    """The moments the movie steps through: every step of every rule (always kept), book changes
    (all of them when they fit, else an even spread) and an even time grid."""
    s0, s1 = mv.win
    dt = mv.depth[:, 0]
    inwin = np.flatnonzero((dt >= s0) & (dt <= s1))
    if len(inwin) > BOOK_FRAMES:
        inwin = inwin[np.linspace(0, len(inwin) - 1, BOOK_FRAMES).round().astype(int)]
    step_t = [s.t - mv.t0 for n in mv.narr for s in n.steps]
    ts = np.unique(
        np.concatenate(
            [
                np.asarray(step_t, dtype=np.int64),
                dt[inwin],
                np.linspace(s0, s1, GRID_FRAMES).round().astype(np.int64),
                np.asarray([s0, 0, s1], dtype=np.int64),
            ]
        )
    )
    ts = ts[(ts >= s0) & (ts <= s1)]
    snap = at(dt, ts)
    # The replay queues a join on the book of the exchange event processed just after its due
    # time: at a rest, show that book when it is the one that matches the lots ahead of the order
    # (as lifeplot.ladder does).
    buy = mv.spec.is_buy
    for n in mv.narr:
        for s in n.steps:
            if s.kind != "rest":
                continue
            f = int(np.searchsorted(ts, s.t - mv.t0))
            if f >= len(ts) or ts[f] != s.t - mv.t0 or snap[f] + 1 >= len(dt):
                continue
            px = round(s.px)

            def level(j: int, px: int = px) -> int:
                best = int(mv.depth[j, 1 if buy else 2])
                off = (best - px) if buy else (px - best)
                return (
                    int(mv.depth[j, (3 if buy else 3 + LEVELS) + off]) if 0 <= off < LEVELS else 0
                )

            if level(snap[f]) != s.ahead and level(snap[f] + 1) == s.ahead:
                snap[f] += 1
    rule_st = []
    for st in mv.states:
        j = np.searchsorted(st[:, 0], ts, side="right") - 1
        ok = j >= 0
        jj = np.maximum(j, 0)
        rest = np.where(ok, st[jj, 1], 0)
        rule_st.append(
            {
                "rest": rest.tolist(),
                "ahead": np.where(ok, st[jj, 2], 0).tolist(),
                "left": np.where(ok, st[jj, 3], mv.spec.lots).tolist(),
                "lvl": np.where(ok, st[jj, 4], 0).tolist(),
                "shown": np.where(ok, st[jj, 5], 0).tolist(),
            }
        )
    mask = np.zeros(len(ts), dtype=np.int64)
    for i, n in enumerate(mv.narr):
        at_k = np.searchsorted(ts, np.asarray([s.t - mv.t0 for s in n.steps], dtype=np.int64))
        mask[at_k[at_k < len(ts)]] |= 1 << i
    # drop grid and book frames that show nothing new (same book, same orders, no step)
    keep = np.ones(len(ts), dtype=bool)
    for k in range(1, len(ts)):
        if mask[k] or snap[k] != snap[k - 1]:
            continue
        if all(r[c][k] == r[c][k - 1] for r in rule_st for c in ("rest", "ahead", "left", "shown")):
            keep[k] = False
    keep[0] = keep[-1] = True
    idx = np.flatnonzero(keep)
    used, snap_c = np.unique(snap[idx], return_inverse=True)
    snaps = mv.depth[used, 1:].tolist()
    return {
        "t": r6(ts[idx] / 1e9),
        "snap": snap_c.tolist(),
        "ev": mask[idx].tolist(),
        "st": [{c: [r[c][k] for k in idx] for c in r} for r in rule_st],
        "snaps": snaps,
    }


def touch_series(mv: Movie) -> dict[str, list[float]]:
    """Best bid and ask, sizes, mid, weighted mid and the own side's share of the touch (the book
    alone), at every change of the touch inside the window, thinned to SERIES_MAX."""
    d = mv.depth
    s0, s1 = mv.win
    nl = LEVELS
    bid, ask, bq, aq = d[:, 1], d[:, 2], d[:, 3], d[:, 3 + nl]
    chg = np.r_[
        True, (np.diff(bid) != 0) | (np.diff(ask) != 0) | (np.diff(bq) != 0) | (np.diff(aq) != 0)
    ]
    i0 = max(0, int(np.searchsorted(d[:, 0], s0, side="right")) - 1)
    i1 = int(np.searchsorted(d[:, 0], s1, side="right"))
    idx = np.flatnonzero(chg[i0:i1]) + i0
    pxchg = np.r_[True, (np.diff(bid[idx]) != 0) | (np.diff(ask[idx]) != 0)]
    idx = idx[thin_idx(d[idx, 0].astype(float), pxchg, SERIES_MAX)]
    t = np.maximum(d[idx, 0], s0) / 1e9
    b, a = bid[idx].astype(float), ask[idx].astype(float)
    qb, qa = bq[idx].astype(float), aq[idx].astype(float)
    tot = np.where(qb + qa > 0, qb + qa, np.nan)
    wmid = np.where(np.isfinite(tot), (b * qa + a * qb) / tot, (a + b) / 2)
    own = np.where(np.isfinite(tot), (qb if mv.spec.is_buy else qa) / tot, 0.5)
    t = np.r_[t, s1 / 1e9]  # hold the last value to the end of the window
    return {
        "t": r6(t),
        "bid": [*b.tolist(), float(b[-1])],
        "ask": [*a.tolist(), float(a[-1])],
        "mid": [*((b + a) / 2).tolist(), float((b[-1] + a[-1]) / 2)],
        "wmid": [round(float(v), 4) for v in [*wmid, wmid[-1]]],
        "share": [round(float(v), 4) for v in [*own, own[-1]]],
    }


def rule_series(mv: Movie, i: int, ser: dict[str, list[float]]) -> dict[str, Any]:
    """One rule's order over time: where it rests, fills, crosses, lots ahead, filled, cost."""
    n = mv.narr[i]
    t0 = mv.t0
    sgn = 1.0 if mv.spec.is_buy else -1.0
    total = mv.spec.lots
    segs: list[tuple[float, float, float, int]] = []
    cur: tuple[float, float, int] | None = None
    fills_t, fills_q, fills_px = [], [], []
    for s in n.steps:
        ts = (s.t - t0) / 1e9
        if s.kind == "rest":
            if cur is not None:
                segs.append((cur[0], ts, cur[1], cur[2]))
            cur = (ts, s.px, s.shown)
        elif s.kind in ("cross", "sweep", "done") or (s.kind == "fill" and "has filled" in s.why):
            if s.kind == "fill":
                fills_t.append(ts)
                fills_q.append(s.lots)
                fills_px.append(s.px)
            if cur is not None:
                segs.append((cur[0], ts, cur[1], cur[2]))
                cur = None
        elif s.kind == "fill":
            fills_t.append(ts)
            fills_q.append(s.lots)
            fills_px.append(s.px)
        if s.kind in ("cross", "sweep"):
            for px, lots in s.took:
                fills_t.append(ts)
                fills_q.append(lots)
                fills_px.append(float(px))
    ft = np.asarray(fills_t, dtype=float)
    fq = np.asarray(fills_q, dtype=float)
    fp = np.asarray(fills_px, dtype=float)
    o = np.argsort(ft, kind="stable")
    ft, fq, fp = ft[o], fq[o], fp[o]
    cq, cc = np.cumsum(fq), np.cumsum(fq * fp)
    # running cost: filled lots at their prices, the rest marked at the weighted mid
    tt = np.asarray(ser["t"], dtype=float)
    wm = np.asarray(ser["wmid"], dtype=float)
    grid = np.unique(np.concatenate([tt[tt >= 0], ft, [0.0]]))
    k = np.searchsorted(ft, grid, side="right") - 1
    q = np.where(k >= 0, cq[np.maximum(k, 0)], 0.0)
    c = np.where(k >= 0, cc[np.maximum(k, 0)], 0.0)
    w = wm[np.maximum(np.searchsorted(tt, grid, side="right") - 1, 0)]
    m0 = mv.micro0
    cost = sgn * ((c - q * m0) + (total - q) * (w - m0)) / total
    real = np.where(q > 0, sgn * (c / np.maximum(q, 1) - m0), np.nan)
    # lots ahead while resting
    st = mv.states[i]
    sel = st[:, 0] >= mv.win[0]
    sti = st[sel]
    keep = np.r_[True, np.diff(sti[:, 1]) != 0]
    j = thin_idx(sti[:, 0].astype(float), keep, SERIES_MAX)
    ahead = np.where(sti[j, 1] > 0, sti[j, 2], np.nan).astype(float)
    return {
        "segs": segs,
        "fill_t": r6(ft),
        "fill_q": fq.tolist(),
        "filled_t": r6(np.r_[min(mv.win[0] / 1e9, 0.0), ft]),
        "filled": np.r_[0.0, cq].tolist(),
        "cost_t": r6(grid),
        "cost": [None if not np.isfinite(v) else round(float(v), 5) for v in cost],
        "real": [None if not np.isfinite(v) else round(float(v), 5) for v in real],
        "ahead_t": r6(sti[j, 0] / 1e9),
        "ahead": [None if not np.isfinite(v) else int(v) for v in ahead],
    }


# ---------------------------------------------------------------- the figures (Plotly) -----
def _axis_style(fig: go.Figure) -> None:
    fig.update_xaxes(
        showgrid=True,
        gridcolor=GRID,
        zeroline=False,
        showline=True,
        linecolor=AXIS,
        ticks="outside",
        ticklen=4,
        tickcolor=AXIS,
        tickfont={"size": 11, "color": INK2},
        ticksuffix=" s",
        showspikes=True,
        spikemode="across",
        spikesnap="cursor",
        spikethickness=1,
        spikecolor=AXIS,
        spikedash="solid",
    )
    fig.update_yaxes(
        showgrid=True,
        gridcolor=GRID,
        zeroline=False,
        showline=True,
        linecolor=AXIS,
        tickfont={"size": 11, "color": INK2},
    )


def _head(fig: go.Figure, row: int, text: str) -> None:
    fig.add_annotation(
        text=text,
        xref="x domain",
        yref=f"y{row if row > 1 else ''} domain",
        x=0,
        y=1,
        xanchor="left",
        yanchor="bottom",
        yshift=4,
        showarrow=False,
        align="left",
        font={"size": 12, "color": INK},
    )


def _price_ticks(lo: float, hi: float, root: str) -> tuple[list[int], list[str]]:
    span = max(1, math.ceil(hi) - math.floor(lo))
    step = next(s for s in (1, 2, 4, 8, 16, 32, 64, 128) if span / s <= 10)
    first = math.floor(lo / step) * step
    vals = list(range(first, math.ceil(hi) + 1, step))
    return vals, [fmt_price(v, root) for v in vals]


def figure(
    mv: Movie, ser: dict[str, Any], rs: list[dict[str, Any]], which: list[int], compare: bool
) -> go.Figure:
    """Price with the order(s) on it, the own side's share of the touch, then per view: lots ahead
    (one rule), lots filled, running cost."""
    root = mv.spec.root
    rows = (
        ["price", "share", "filled", "cost"]
        if compare
        else ["price", "share", "ahead", "filled", "cost"]
    )
    heights = {"price": 0.40, "share": 0.13, "ahead": 0.13, "filled": 0.14, "cost": 0.18}
    hs = [heights[r] for r in rows]
    tot = sum(hs)
    fig = make_subplots(
        rows=len(rows),
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.055,
        row_heights=[h / tot for h in hs],
    )
    r_of = {r: k + 1 for k, r in enumerate(rows)}
    t = ser["t"]
    buy = mv.spec.is_buy
    hv = {"shape": "hv"}
    # ---- price
    pr = r_of["price"]
    for key, c, label, w, dash in (
        ("ask", ASK, "best ask", 1.2, "solid"),
        ("bid", BID, "best bid", 1.2, "solid"),
        ("mid", INK2, "mid", 1.0, "dot"),
        ("wmid", INK, "weighted mid", 1.6, "solid"),
    ):
        y = ser[key]
        fig.add_trace(
            go.Scatter(
                x=t,
                y=y,
                mode="lines",
                name=label,
                line={"color": c, "width": w, "dash": dash, **hv},
                # only the weighted mid carries hover words (the ladder shows the prices)
                customdata=[fmt_price(v, root, fine=True) for v in y] if key == "wmid" else None,
                hovertemplate=f"{label} %{{customdata}} · %{{x:.3f}} s<extra></extra>"
                if key == "wmid"
                else None,
                hoverinfo=None if key == "wmid" else "skip",
                legendgroup="book",
            ),
            row=pr,
            col=1,
        )
    fig.add_hline(
        y=mv.micro0,
        row=pr,
        col=1,
        line={"color": INK2, "width": 1.2, "dash": "6px,4px"},
        annotation={
            "text": f"arrival weighted mid {fmt_price(mv.micro0, root, fine=True)} (the benchmark)",
            "font": {"size": 11, "color": INK2},
            "bgcolor": "rgba(255,255,255,0.85)",
        },
        annotation_position="top left" if buy else "bottom left",
    )
    lo = min(min(ser["bid"]), mv.micro0)
    hi = max(max(ser["ask"]), mv.micro0)
    off = {i: (k - (len(which) - 1) / 2) * 0.12 for k, i in enumerate(which)} if compare else {}
    tri = "triangle-up" if buy else "triangle-down"
    for i in which:
        n, r = mv.narr[i], rs[i]
        col = color(n.name, i)
        dy = off.get(i, 0.0)
        sx: list[float | None] = []
        sy: list[float | None] = []
        tip: list[str | None] = []
        for a, b, px, lots in r["segs"]:
            sx += [a, b, None]
            sy += [px + dy, px + dy, None]
            words = f"{n.name} resting {lots:,} @ {fmt_price(px, root)}<br>{a:.3f} s to {b:.3f} s"
            tip += [words, words, None]
            lo, hi = min(lo, px), max(hi, px)
        fig.add_trace(
            go.Scatter(
                x=sx,
                y=sy,
                mode="lines",
                line={"color": SURFACE, "width": 9},
                hoverinfo="skip",
                showlegend=False,
            ),
            row=pr,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=sx,
                y=sy,
                mode="lines",
                line={"color": col, "width": 5},
                name=n.name if compare else "our order resting",
                legendgroup=n.name,
                text=tip,
                hovertemplate="%{text}<extra></extra>",
            ),
            row=pr,
            col=1,
        )
        groups: dict[str, list[Step]] = {
            "rest": [],
            "fill": [],
            "take": [],
            "miss": [],
            "sweep": [],
        }
        for s in n.steps:
            if s.kind == "rest":
                groups["rest"].append(s)
            elif s.kind == "fill":
                groups["fill"].append(s)
            elif s.kind == "cross":
                groups["take" if s.lots else "miss"].append(s)
            elif s.kind == "sweep":
                groups["sweep"].append(s)
        total = mv.spec.lots
        for g, label, sym in (
            ("rest", "child order placed", "circle-open"),
            ("fill", "passive fill", "circle"),
            ("take", "lots taken by a cross", tri),
            ("miss", "cross that missed", f"{tri}-open"),
            ("sweep", "market order (deadline or stop)", "x"),
        ):
            ss = groups[g]
            if not ss:
                continue
            size = [9 + 12 * math.sqrt(min(1.0, max(s.lots, 1) / total)) for s in ss]
            if g == "rest":
                size = [12] * len(ss)
            ys = [(s.took[-1][0] if s.took and g in ("take", "sweep") else s.px) + dy for s in ss]
            fig.add_trace(
                go.Scatter(
                    x=[(s.t - mv.t0) / 1e9 for s in ss],
                    y=ys,
                    mode="markers",
                    marker={
                        "symbol": sym,
                        "size": size,
                        "color": col,
                        "line": {
                            "color": col if "open" in sym else SURFACE,
                            "width": 2.5 if "open" in sym else 1.5,
                        },
                    },
                    name=f"{n.name}: {label}" if compare else label,
                    legendgroup=n.name,
                    showlegend=not compare,
                    text=[
                        f"<b>{n.name} · {(s.t - mv.t0) / 1e9:.3f} s</b><br>" + _wrap(s.text)
                        for s in ss
                    ],
                    hovertemplate="%{text}<extra></extra>",
                ),
                row=pr,
                col=1,
            )
    pad = 1.5
    vals, labels = _price_ticks(lo - pad, hi + pad, root)
    fig.update_yaxes(row=pr, col=1, range=[lo - pad, hi + pad], tickvals=vals, ticktext=labels)
    head = "<b>Price</b>   " + (
        "each rule's order: thick = resting, marks = fills and crosses"
        if compare
        else "our order: thick = resting, ring = child order, dot = fill, triangle = cross"
    )
    _head(fig, pr, head)
    # ---- share of the touch (book alone; no threshold drawn)
    sr = r_of["share"]
    fig.add_trace(
        go.Scatter(
            x=t,
            y=ser["share"],
            mode="lines",
            line={"color": INK2, "width": 1.3, **hv},
            showlegend=False,
            hovertemplate="own side %{y:.2f} of the touch · %{x:.3f} s<extra></extra>",
        ),
        row=sr,
        col=1,
    )
    fig.add_hline(y=0.5, row=sr, col=1, line={"color": AXIS, "width": 1, "dash": "dot"})
    fig.update_yaxes(row=sr, col=1, range=[0, 1.02], tickvals=[0, 0.5, 1])
    own = "bid" if buy else "ask"
    _head(
        fig,
        sr,
        f"<b>Own side's share of the touch</b>   best {own} lots / both best prices' lots;"
        " high = the far side is thin",
    )
    # ---- lots ahead
    if "ahead" in r_of:
        ar = r_of["ahead"]
        for i in which:
            fig.add_trace(
                go.Scatter(
                    x=rs[i]["ahead_t"],
                    y=rs[i]["ahead"],
                    mode="lines",
                    connectgaps=False,
                    line={"color": color(mv.narr[i].name, i), "width": 1.8, **hv},
                    showlegend=False,
                    hovertemplate="%{y:,} lots ahead · %{x:.3f} s<extra></extra>",
                ),
                row=ar,
                col=1,
            )
        fig.update_yaxes(row=ar, col=1, rangemode="tozero", tickformat=",d")
        _head(fig, ar, "<b>Queue</b>   lots ahead of our order at its price (a gap = not resting)")
    # ---- filled
    fr = r_of["filled"]
    for i in which:
        fig.add_trace(
            go.Scatter(
                x=rs[i]["filled_t"],
                y=rs[i]["filled"],
                mode="lines",
                line={"color": color(mv.narr[i].name, i), "width": 2, **hv},
                name=mv.narr[i].name,
                legendgroup=mv.narr[i].name,
                showlegend=False,
                hovertemplate=f"{mv.narr[i].name} %{{y:,}} of {mv.spec.lots:,} filled · "
                "%{x:.3f} s<extra></extra>",
            ),
            row=fr,
            col=1,
        )
    fig.add_hline(
        y=mv.spec.lots,
        row=fr,
        col=1,
        line={"color": AXIS, "width": 1, "dash": "dot"},
        annotation={"text": f"{mv.spec.lots:,} lots", "font": {"size": 10, "color": INK2}},
        annotation_position="bottom left",
    )
    fig.update_yaxes(row=fr, col=1, range=[0, mv.spec.lots * 1.15], tickformat=",d")
    _head(fig, fr, "<b>Filled</b>   lots done so far")
    # ---- running cost
    cr = r_of["cost"]
    for i in which:
        nm = mv.narr[i].name
        fig.add_trace(
            go.Scatter(
                x=rs[i]["cost_t"],
                y=rs[i]["cost"],
                mode="lines",
                line={"color": color(nm, i), "width": 2, **hv},
                name=nm,
                legendgroup=nm,
                showlegend=False,
                hovertemplate=f"{nm} running cost %{{y:+.3f}} tick a lot · %{{x:.3f}} s"
                "<extra></extra>",
            ),
            row=cr,
            col=1,
        )
        if not compare:
            fig.add_trace(
                go.Scatter(
                    x=rs[i]["cost_t"],
                    y=rs[i]["real"],
                    mode="lines",
                    line={"color": color(nm, i), "width": 1.2, "dash": "dot", **hv},
                    name="filled lots only",
                    showlegend=True,
                    legendgroup="real",
                    hovertemplate="filled lots: average %{y:+.3f} tick against the "
                    "benchmark · %{x:.3f} s<extra></extra>",
                ),
                row=cr,
                col=1,
            )
    fig.add_hline(y=0, row=cr, col=1, line={"color": AXIS, "width": 1})
    _head(
        fig,
        cr,
        "<b>Running cost</b>   tick a lot vs the arrival weighted mid; unfilled lots at "
        "the weighted mid; above 0 = worse",
    )
    # ---- layout
    if compare:
        x0, x1 = mv.win[0] / 1e9, mv.win[1] / 1e9
    else:
        n = mv.narr[which[0]]
        life = (n.o.t_done - mv.t0) / 1e9
        m = min(20.0, max(0.05, 0.08 * life))
        x0, x1 = max(mv.win[0] / 1e9, -m), min(mv.win[1] / 1e9, life + m)
    # the deadline, and the last 45 s in which B2's time-left cross is on (its public schedule)
    deadline = (mv.spec.t_arr - mv.t0) / 1e9 + mv.allowed_s
    b2s = [i for i in which if mv.narr[i].mode in ("stages", "clips")]
    if b2s and x0 < deadline and deadline - B2_STAGES[0][0] < x1:
        fig.add_vrect(
            x0=max(x0, deadline - B2_STAGES[0][0]),
            x1=min(x1, deadline),
            fillcolor=color("B2", b2s[0]),
            opacity=0.07,
            line_width=0,
            layer="below",
        )
        fig.add_annotation(
            x=max(x0, deadline - B2_STAGES[0][0]),
            y=1,
            xref="x",
            yref="y domain",
            text=f"{B2_STAGES[0][0]:g} s left: B2 may cross",
            showarrow=False,
            xanchor="left",
            yanchor="top",
            font={"size": 10.5, "color": INK2},
            xshift=3,
        )
    if x0 < deadline < x1:
        fig.add_vline(x=deadline, line={"color": INK2, "width": 1.2, "dash": "6px,4px"})
        fig.add_annotation(
            x=deadline,
            y=1,
            xref="x",
            yref="y domain",
            text="deadline",
            showarrow=False,
            xanchor="right",
            yanchor="top",
            font={"size": 10.5, "color": INK2},
            xshift=-3,
        )
    _axis_style(fig)
    fig.update_xaxes(range=[x0, x1])
    fig.update_xaxes(
        title={"text": "seconds from the arrival", "font": {"size": 11, "color": INK2}},
        row=len(rows),
        col=1,
    )
    fig.update_yaxes(row=r_of["price"], col=1, showgrid=False)
    fig.update_layout(
        height=760 if compare else 840,
        margin={"l": 70, "r": 20, "t": 70, "b": 46},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": FONT, "size": 12, "color": INK},
        hovermode="closest",
        hoverdistance=24,
        hoverlabel={
            "bgcolor": SURFACE,
            "bordercolor": AXIS,
            "font": {"size": 12, "color": INK},
            "align": "left",
        },
        legend={
            "orientation": "h",
            "x": 0,
            "y": 0.995,
            "yanchor": "top",
            "yref": "container",
            "font": {"size": 11, "color": INK2},
            "itemsizing": "constant",
            "bgcolor": "rgba(255,255,255,0)",
        },
        dragmode="zoom",
    )
    return fig


def _wrap(text: str, width: int = 70) -> str:
    out, line = [], ""
    for w in text.split():
        if len(line) + len(w) + 1 > width and line:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}" if line else w
    out.append(line)
    return "<br>".join(out)


# ---------------------------------------------------------------- summary and payload --------
def summary(mv: Movie) -> list[dict[str, Any]]:
    rows = []
    base = None
    for n in mv.narr:
        if n.name == "B0":
            o = n.o
            base = (o.cash / o.total - o.micro0) * (1 if o.is_buy else -1)
    for i, n in enumerate(mv.narr):
        o = n.o
        avg = o.cash / o.total
        cost = (avg - o.micro0) if o.is_buy else (o.micro0 - avg)
        end = "stop" if o.stopped else ("deadline sweep" if o.timed_out else "filled")
        src = {k: int(v) for k, v in o.src.items() if v}
        rows.append(
            {
                "rule": n.name,
                "color": color(n.name, i),
                "avg": fmt_price(avg, mv.spec.root, fine=True),
                "cost": round(cost, 4),
                "vs_b0": None if base is None or n.name == "B0" else round(cost - base, 4),
                "usd": round(cost * TICK_USD[mv.spec.root] * o.total),
                "mbp": round(cost * TICK_USD[mv.spec.root] / DV01_USD[mv.spec.root] * 1000, 2),
                "secs": round((o.t_done - o.t_arr) / 1e9, 3),
                "joins": o.n_join,
                "crosses": o.n_ioc,
                "cross_hit": o.n_ioc - o.n_miss,
                "passive": round(o.passive_qty / o.total, 4),
                "src": src,
                "ended": end,
                "plan": n.plan(),
            }
        )
    return rows


SRC_SHORT = {
    "same": "queue",
    "through": "trade-through",
    "resid": "aggressor remainder",
    "crossadd": "posted opposite",
    "prorata": "pro rata",
    "aggr": "taken",
    "bookout": "book ran out",
}


def step_at(t: np.ndarray, vt: list[float], v: list[Any], default: Any) -> list[Any]:
    """The value of a step series (times ``vt``, values ``v``) at each time of ``t``."""
    a = np.asarray(vt, dtype=float)
    j = np.searchsorted(a, t, side="right") - 1
    return [v[k] if k >= 0 else default for k in j]


def payload(mv: Movie, size_k: float) -> dict[str, Any]:
    spec = mv.spec
    ser = touch_series(mv)
    rs = [rule_series(mv, i, ser) for i in range(len(mv.narr))]
    figs = {"compare": figure(mv, ser, rs, list(range(len(mv.narr))), compare=True)}
    for i, n in enumerate(mv.narr):
        figs[n.name] = figure(mv, ser, rs, [i], compare=False)
    fr = frames(mv)
    ft = np.asarray(fr["t"], dtype=float)
    for i, r in enumerate(rs):  # lots filled and running cost at every frame (for the cards)
        fr["st"][i]["filled"] = [int(v) for v in step_at(ft, r["filled_t"], r["filled"], 0)]
        fr["st"][i]["cost"] = step_at(ft, r["cost_t"], r["cost"], None)
    q = np.asarray(fr["snaps"], dtype=float)
    q = np.concatenate([q[:, 2:7], q[:, 2 + LEVELS : 7 + LEVELS]], axis=1)  # five levels a side
    scale = float(np.percentile(q[q > 0], 96)) if (q > 0).any() else 1.0
    steps = [
        [
            {
                "t": round((s.t - mv.t0) / 1e9, 6),
                "k": s.kind,
                "x": s.text,
                "w": s.why,
                "took": s.took,
            }
            for s in n.steps
        ]
        for n in mv.narr
    ]
    when = spec.at_ny
    hms = "%H:%M:%S.%f" if when.microsecond else "%H:%M:%S"  # the same order again, exactly
    t0_ny = datetime.fromtimestamp(mv.t0 // 10**9, tz=NY)
    sod = t0_ny.hour * 3600 + t0_ny.minute * 60 + t0_ny.second + (mv.t0 % 10**9) / 1e9
    return {
        "meta": {
            "title": f"{spec.root} {spec.side} {spec.lots:,} lots "
            f"(about {spec.dv01_usd / 1000:,.1f}k DV01)",
            "when": when.strftime("%a %d %b %Y, %H:%M:%S") + f".{when.microsecond // 1000:03d} "
            "New York",
            "allowed": dur(mv.allowed_s),
            "allowed_s": mv.allowed_s,
            "world": mv.world,
            "world_text": WORLDS.get(mv.world, ""),
            "root": spec.root,
            "tick": TICK[spec.root],
            "buy": spec.is_buy,
            "lots": spec.lots,
            "micro0": mv.micro0,
            "t0_sod": sod,
            "rules": [{"name": n.name, "color": color(n.name, i)} for i, n in enumerate(mv.narr)],
            "levels": LEVELS,
            "scale": scale,
            "src_short": SRC_SHORT,
            "src_long": SOURCES,
            "code": f"{spec.day} {spec.root} {when.strftime(hms)} {spec.side} {size_k:g} "
            f"rules={','.join(mv.names)} allowed_s={mv.allowed_s:g}",
        },
        "frames": fr,
        "steps": steps,
        "summary": summary(mv),
        "figs": {k: json.loads(to_json(v, validate=False)) for k, v in figs.items()},
    }


# ---------------------------------------------------------------- files ---------------------
def page(data: dict[str, Any]) -> str:
    blob = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    title = f"{data['meta']['title']} · {data['meta']['when']}"
    return (
        TEMPLATE.replace("__TITLE__", title)
        .replace("__PLOTLY__", get_plotlyjs())
        .replace("__DATA__", blob)
    )


def file_name(spec: OrderSpec, size_k: float, allowed_s: float) -> str:
    t = spec.at_ny.strftime("%H%M%S")
    return f"{spec.root}_{spec.day}_{t}_{spec.side}_{size_k:g}k_{allowed_s:g}s.html"


def publish(path: Path) -> None:
    """Copy a page to the preview folder (served by the preview server) when it exists."""
    if SERVE.is_dir():
        shutil.copy2(path, SERVE / path.name)


def movie(
    spec: OrderSpec,
    size_k: float,
    allowed_s: float = 1800.0,
    names: Sequence[str] = NAMES,
    world: str = "RK",
    out: str | None = None,
    note: str = "",
) -> Path:
    """Replay one order, write its page (and a small summary beside it for the index)."""
    mv = build(spec, allowed_s, world, names)
    data = payload(mv, size_k)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / (out or file_name(spec, size_k, allowed_s))
    path.write_text(page(data))
    meta = {
        "file": path.name,
        "title": data["meta"]["title"],
        "when": data["meta"]["when"],
        "allowed": data["meta"]["allowed"],
        "world": world,
        "note": note,
        "summary": [
            {k: r[k] for k in ("rule", "cost", "secs", "crosses", "cross_hit", "joins", "ended")}
            for r in data["summary"]
        ],
        "bytes": path.stat().st_size,
        "built": datetime.now(tz=NY).strftime("%Y-%m-%d %H:%M New York"),
    }
    path.with_suffix(".json").write_text(json.dumps(meta, indent=1))
    publish(path)
    print(f"{path.relative_to(REPO)}  {path.stat().st_size / 1e6:.1f} MB  {spec.describe()}")
    print(f"  again: uv run --locked python scripts/viz_order_movie.py {data['meta']['code']}")
    for r in data["summary"]:
        print(
            f"  {r['rule']:4} cost {r['cost']:+.3f} tick  {r['secs']:9.3f} s  crosses "
            f"{r['cross_hit']}/{r['crosses']}  child orders {r['joins']}  {r['ended']}"
        )
    return path


def index() -> Path:
    """runs/viz/index.html: every movie in runs/viz with its result line."""
    OUT.mkdir(parents=True, exist_ok=True)
    cards = []
    for m in sorted(OUT.glob("*.json"), key=lambda p: p.stat().st_mtime):
        d = json.loads(m.read_text())
        if not (OUT / d["file"]).is_file():
            continue
        rows = "".join(
            f"<tr><td><span class=chip style='background:{RULE_COLORS.get(r['rule'], INK2)}'>"
            f"</span>{r['rule']}</td><td class=n>{r['cost']:+.3f}</td>"
            f"<td class=n>{dur(r['secs'])}</td><td class=n>{r['cross_hit']} / {r['crosses']}</td>"
            f"<td class=n>{r['joins']}</td><td>{r['ended']}</td></tr>"
            for r in d["summary"]
        )
        note = f"<p class=note>{d['note']}</p>" if d.get("note") else ""
        cards.append(
            f"<a class=card href='{d['file']}'><h2>{d['title']}</h2>"
            f"<div class=sub>{d['when']} · {d['allowed']} allowed · fill world {d['world']} · "
            f"{d['bytes'] / 1e6:.1f} MB</div>{note}<table><thead><tr><th>rule</th>"
            f"<th class=n>cost, tick a lot</th><th class=n>time</th><th class=n>crosses filled "
            f"/ sent</th><th class=n>child orders</th><th>ended</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></a>"
        )
    html = INDEX.replace("__CARDS__", "\n".join(cards) or "<p>No movies yet.</p>")
    path = OUT / "index.html"
    path.write_text(html)
    publish(path)
    print(f"{path.relative_to(REPO)}  {len(cards)} movies")
    return path


# ---------------------------------------------------------------- the examples --------------
def calm_minute(day: str, root: str) -> str:
    """A calm minute: the minute between 10:00 and 14:00 New York at the 10th percentile of mid
    changes (calm, not dead), from the day's top-of-book file. Returns HH:MM:00."""
    z = np.load(REPO / "runs" / "analysis" / "tob" / f"{day}.npz")
    key = f"{root}_v_0"
    ts, bb, ba = z[f"{key}_ts"], z[f"{key}_bb"], z[f"{key}_ba"]
    mid = bb.astype(np.int64) + ba.astype(np.int64)
    chg = ts[1:][np.diff(mid) != 0]
    base = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo = int(base.replace(hour=10).timestamp()) * 10**9
    mins = np.arange(240)
    counts = np.bincount(
        ((chg[(chg >= lo) & (chg < lo + 240 * 60 * 10**9)] - lo) // (60 * 10**9)).astype(np.int64),
        minlength=240,
    )[:240]
    target = np.percentile(counts, 10)
    m = int(mins[np.argmin(np.abs(counts - target))])
    return f"{10 + m // 60:02d}:{m % 60:02d}:00"


def find_order(
    day: str,
    root: str,
    seed: int,
    size_k: float,
    allowed_s: float,
    names: Sequence[str],
    want: Callable[[dict[str, VOrder]], bool],
    n: int = 120,
) -> OrderSpec:
    """The first order, among ``n`` at random times and sides (seeded) on ``day``, whose replay
    under ``names`` passes ``want`` (given the orders by rule name). One replay for all ``n``."""
    rng = random.Random(seed)
    base = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = base.replace(hour=8).timestamp(), base.replace(hour=14, minute=56).timestamp()
    lots = lots_for(root, size_k)
    arr = sorted(
        (round(rng.uniform(lo, hi) * 1e6) * 1000, rng.random() < 0.5, lots) for _ in range(n)
    )
    orders = run(
        load_day(day, f"{root}.v.0").recs,
        TICK[root],
        arr,
        policies(root, lots, allowed_s, "RK", names),
        latency_ns=LATENCY_NS,
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
        prorata=PRORATA.get(root, 0.0),
        kalgo=root in PRORATA,
        k_conserve=root in PRORATA,
    )
    by: dict[tuple[int, str], VOrder] = {(o.t_arr, o.policy.name): o for o in orders}
    for t, buy, _ in arr:
        got = {nm: by[(t, nm)] for nm in names}
        if all(o.started and o.rem <= 0 for o in got.values()) and want(got):
            return OrderSpec(root, day, t, buy, lots)
    msg = f"no such order among {n} on {day}"
    raise RuntimeError(msg)


def b0_crossed(o: dict[str, VOrder]) -> bool:
    """B0's cross filled at least once; B1 finished without a stop or a sweep."""
    b0, b1 = o["B0"], o["B1"]
    return b0.n_ioc - b0.n_miss >= 1 and not (b1.stopped or b1.timed_out)


def b2_crossed(o: dict[str, VOrder]) -> bool:
    """B2's time-left cross filled at least once."""
    return o["B2"].n_ioc - o["B2"].n_miss >= 1


def examples() -> None:
    """The example movies. Each order is picked by a rule written here before it was seen: a
    calm minute, the first seeded order in which a rule does something, or a seeded random one."""
    days = dev_days()
    calm_day = "20261110" if "20261110" in days else days[len(days) // 2]
    t = calm_minute(calm_day, "ZN")
    movie(
        order("ZN", calm_day, t, "buy", dv01_k=1),
        1.0,
        1800.0,
        out="example1_calm_1k.html",
        note=f"A 1k order at the start of a calm minute ({t} New York: the minute between 10:00 "
        "and 14:00 at the 10th percentile of mid changes that day).",
    )
    movie(
        find_order(days[4], "ZN", 11, 1.0, 1800.0, ("B0", "B1", "B2"), b0_crossed),
        1.0,
        1800.0,
        out="example2_b0_crosses_1k.html",
        note="A 1k order in which B0 crosses: the first of 120 seeded random orders that day in "
        "which B0's cross filled and B1 finished without a stop or a sweep (picked on what B0 "
        "did, not on the costs).",
    )
    movie(
        random_order(7, roots=("ZN",), dv01_k=(50.0,), day=days[9]),
        50.0,
        1800.0,
        out="example3_large_50k_30min.html",
        note="A 50k order with 30 minutes: B2 shows it in 5k clips with a pace (done by 80% of "
        "the time allowed). A random time and side (seed 7) on a development day.",
    )
    movie(
        find_order(days[12], "ZN", 5, 1.0, 60.0, ("B0", "B1", "B2"), b2_crossed),
        1.0,
        60.0,
        out="example4_deadline_1k_60s.html",
        note="A 1k order with only 60 seconds: B2's time-left cross switches on with 45 s left. "
        "The first of 120 seeded random orders that day in which B2's cross filled.",
    )
    index()


# ---------------------------------------------------------------- command line ---------------
def _kv(args: list[str], keys: Sequence[str]) -> dict[str, str]:
    """Optional arguments, either bare in the order of ``keys`` or as key=value."""
    out: dict[str, str] = {}
    pos = 0
    for a in args:
        if "=" in a:
            k, v = a.split("=", 1)
            if k not in keys:
                msg = f"unknown argument {k!r}; have {', '.join(keys)}"
                raise SystemExit(msg)
            out[k] = v
        else:
            while pos < len(keys) and keys[pos] in out:
                pos += 1
            if pos >= len(keys):
                msg = f"too many arguments: {a!r}"
                raise SystemExit(msg)
            out[keys[pos]] = a
            pos += 1
    return out


def main(argv: list[str]) -> int:
    opts: dict[str, str] = {}
    args: list[str] = []
    it = iter(argv)
    for a in it:
        if a in ("--world", "--out", "--note"):
            opts[a[2:]] = next(it, "")
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            args.append(a)
    world = opts.get("world", "RK")
    if world not in WORLDS:
        print(f"unknown fill world {world!r}; have {', '.join(WORLDS)}")
        return 2
    if not args:
        print(__doc__)
        return 2
    if args[0] == "examples":
        examples()
        return 0
    if args[0] == "index":
        index()
        return 0
    if args[0] == "random":
        kv = _kv(args[1:], ("seed", "size_k", "allowed_s", "root", "rules"))
        seed = int(kv["seed"]) if "seed" in kv else None
        size_k = float(kv.get("size_k", 1.0))
        root = kv.get("root", "ZN")
        spec = random_order(seed, roots=(root,), dv01_k=(size_k,))
    else:
        if len(args) < 5:
            print(__doc__)
            return 2
        day, root, t, side, size = args[:5]
        kv = _kv(args[5:], ("rules", "allowed_s"))
        if root not in TICK or root == "TN":
            print(f"unknown contract {root!r}; have ZT, ZF, ZN, ZB, UB")
            return 2
        size_k = float(size)
        spec = order(root, day, t, side, dv01_k=size_k)
    names = tuple(kv.get("rules", ",".join(NAMES)).split(","))
    allowed_s = float(kv.get("allowed_s", 1800.0))
    movie(spec, size_k, allowed_s, names, world, opts.get("out"), opts.get("note", ""))
    index()
    return 0


# ---------------------------------------------------------------- page templates --------------
# The page: plotly.js inline (the charts), the data as JSON, and a small player written for it
# (the ladder is plain HTML so that bars and rows can glide from one frame to the next).
TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--surface:#fff;--page:#f6f6f4;--ink:#191919;--ink2:#666;--ink3:#9a9a9a;--grid:#e7e7e7;
--axis:#c2c2c2;--hair:rgba(11,11,11,.10);--bid:#257de0;--ask:#f47230;--bidbar:#b4d3f6;
--askbar:#fbc8ab;--bidbar2:#dbeafb;--askbar2:#fde4d5;--rh:24px;--pxw:84px;
font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:var(--page);font-size:13px;line-height:1.45}
.num,td.n,th.n{font-variant-numeric:tabular-nums}
header.top{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;
padding:18px 24px 10px}
h1{font-size:20px;margin:0;font-weight:650;letter-spacing:-.01em}
.sub{color:var(--ink2);font-size:13px;margin-top:2px}
.private{font-size:12px;color:var(--ink2);border:1px solid var(--hair);border-radius:6px;
padding:4px 8px;background:var(--surface);white-space:nowrap}
nav.tabs{display:flex;gap:6px;padding:0 24px 10px;align-items:center}
nav.tabs button{font:inherit;font-size:13px;border:1px solid var(--hair);background:var(--surface);
border-radius:999px;padding:5px 14px;cursor:pointer;color:var(--ink);display:flex;gap:6px;
align-items:center}
nav.tabs button.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.chip{display:inline-block;width:10px;height:10px;border-radius:3px;flex:none}
.player{position:sticky;top:0;z-index:20;background:rgba(255,255,255,.96);
backdrop-filter:blur(6px);border-top:1px solid var(--hair);border-bottom:1px solid var(--hair);
padding:8px 24px 6px;display:grid;grid-template-columns:auto 1fr auto;gap:6px 16px;
align-items:center}
.btns{display:flex;gap:4px}
.btns button,.player select{font:inherit;font-size:13px;border:1px solid var(--hair);
background:var(--surface);border-radius:6px;height:30px;min-width:34px;cursor:pointer;
color:var(--ink)}
.btns button.play{min-width:76px;background:var(--ink);color:#fff;border-color:var(--ink)}
.track{position:relative}
.track input{width:100%;margin:0;accent-color:var(--ink)}
.track canvas{display:block;width:100%;height:14px;margin-top:2px}
.clock{font-size:13px;white-space:nowrap;text-align:right}
.clock b{font-variant-numeric:tabular-nums}
.opts{grid-column:1/4;display:flex;gap:14px;align-items:center;color:var(--ink2);font-size:12px;
flex-wrap:wrap}
.opts label{display:flex;gap:6px;align-items:center}
main{padding:14px 24px 40px}
.view{display:none}.view.on{display:block}
.panel{background:var(--surface);border:1px solid var(--hair);border-radius:10px;padding:12px 14px}
table.summary{border-collapse:collapse;width:100%;font-size:13px}
table.summary th{font-weight:500;color:var(--ink2);text-align:left;padding:4px 10px;
border-bottom:1px solid var(--axis);white-space:nowrap;font-size:12px}
table.summary td{padding:6px 10px;border-bottom:1px solid var(--grid);vertical-align:top}
table.summary td.n,table.summary th.n{text-align:right}
.better{color:#006c10}.worse{color:#b3261e}
.plans{margin:8px 0 0;padding:0;list-style:none;color:var(--ink2);font-size:12px}
.plans li{margin:2px 0}
.ladders{display:grid;grid-template-columns:repeat(var(--n),minmax(300px,1fr));gap:12px}
.lad{background:var(--surface);border:1px solid var(--hair);border-radius:10px;
padding:10px 12px 10px}
.lad-head{display:flex;align-items:baseline;gap:4px 8px;flex-wrap:wrap;padding-bottom:6px}
.lad-head .nm{font-weight:650;font-size:15px}
.lad-head .st{color:var(--ink);font-size:12.5px}
.lad-head .fl{margin-left:auto;color:var(--ink2);font-size:12px;text-align:right}
.lad-cols{display:grid;grid-template-columns:1fr var(--pxw) 1fr;font-size:11px;color:var(--ink2);
padding:2px 0 4px;border-bottom:1px solid var(--grid)}
.lad-cols span:first-child{text-align:right;padding-right:8px}
.lad-cols span:nth-child(2){text-align:center}
.lad-cols span:last-child{padding-left:8px}
.lad-body{position:relative;overflow:hidden;margin-top:2px}
.row{position:absolute;left:0;right:0;height:var(--rh);display:grid;
grid-template-columns:1fr var(--pxw) 1fr;transition:transform .2s ease}
.row.ours{background:linear-gradient(90deg,transparent,var(--tint) 30%,var(--tint) 70%,transparent)}
.cell{position:relative;height:100%}
.pxc{text-align:center;font-size:12px;line-height:var(--rh);color:var(--ink3);
font-variant-numeric:tabular-nums}
.pxc.best{color:var(--ink);font-weight:650}
.pxc.inside{color:var(--ink3);background:repeating-linear-gradient(90deg,transparent 0 3px,
#f3f3f3 3px 4px)}
.pxc.mine{color:var(--ink);font-weight:700;box-shadow:inset 0 0 0 2px var(--rc);border-radius:5px}
.seg{position:absolute;top:3px;bottom:3px;transition:width .18s ease,left .18s ease,
right .18s ease;width:0}
.b .seg{border-radius:4px 0 0 4px}.a .seg{border-radius:0 4px 4px 0}
.b .lvl{background:var(--bidbar)}.a .lvl{background:var(--askbar)}
.b .lvl.top{background:#9cc5f3}.a .lvl.top{background:#f9b58e}
.seg.ours{background:var(--rc);border-radius:2px;box-shadow:0 0 0 1px rgba(0,0,0,.25)}
.b .behind{background:repeating-linear-gradient(135deg,var(--bidbar) 0 4px,var(--bidbar2) 4px 7px)}
.a .behind{background:repeating-linear-gradient(135deg,var(--askbar) 0 4px,var(--askbar2) 4px 7px)}
.seg.took{background:repeating-linear-gradient(45deg,var(--rc) 0 3px,rgba(255,255,255,.7) 3px 5px);
box-shadow:0 0 0 1.5px var(--rc);border-radius:2px}
.q{position:absolute;top:0;line-height:var(--rh);font-size:11px;color:var(--ink2);
font-variant-numeric:tabular-nums;white-space:nowrap;transition:left .18s ease,right .18s ease}
.notes{position:absolute;inset:0;z-index:5;pointer-events:none}
.note{position:absolute;line-height:18px;font-size:12px;color:var(--ink);white-space:nowrap;
font-variant-numeric:tabular-nums;background:rgba(255,255,255,.88);padding:0 4px;
border-radius:4px;transition:top .2s ease}
.note b{font-weight:650}
.hline{position:absolute;left:0;right:0;height:0;pointer-events:none;transition:top .2s ease;
z-index:3}
.hline i{position:absolute;top:0;height:0}
.hline.w i{border-top:1.5px solid var(--ink)}
.hline.m i{border-top:1.5px dashed var(--ink2)}
.lad-foot{display:flex;gap:16px;flex-wrap:wrap;font-size:11.5px;color:var(--ink2);
padding-top:6px;border-top:1px solid var(--grid);margin-top:2px;font-variant-numeric:tabular-nums}
.lad-foot i{display:inline-block;width:18px;height:0;vertical-align:middle;margin-right:5px}
.lad-foot i.lw{border-top:1.5px solid var(--ink)}.lad-foot i.lm{border-top:1.5px dashed var(--ink2)}
.lad-head .res{flex-basis:100%;color:var(--ink2);font-size:11.5px}
.edge{position:absolute;left:0;font-size:10.5px;color:var(--ink2);padding:0 4px;z-index:3}
.card{background:var(--surface);border:1px solid var(--hair);border-left:3px solid var(--rc);
border-radius:8px;padding:9px 12px;margin-top:10px;min-height:92px;transition:background .3s}
.card.now{background:var(--tint)}
.card .t{font-size:11.5px;color:var(--ink2);display:flex;justify-content:space-between;gap:8px}
.card .x{margin-top:3px}
.card .w{margin-top:4px;color:var(--ink2)}
.card .more{margin-top:5px;color:var(--ink2);font-size:12px;border-top:1px dashed var(--grid);
padding-top:4px}
.chartbox{position:relative;margin-top:12px}
.chartbox .cursor{position:absolute;width:0;border-left:1.5px solid var(--ink);opacity:.55;
pointer-events:none;z-index:5;display:none}
.rgrid{display:grid;grid-template-columns:minmax(420px,520px) 1fr;gap:14px;align-items:start}
.rgrid .chartbox{margin-top:0}
.steplist{margin-top:14px;max-height:420px;overflow:auto;padding:4px 0}
.steplist .s{display:grid;grid-template-columns:96px 74px 1fr;gap:10px;padding:5px 12px;
border-bottom:1px solid var(--grid);cursor:pointer}
.steplist .s:hover{background:#fafafa}
.steplist .s.cur{background:var(--tint);box-shadow:inset 3px 0 0 var(--rc)}
.steplist .s .tt{color:var(--ink2);font-variant-numeric:tabular-nums;text-align:right}
.steplist .s .kk{color:var(--ink2);font-size:12px}
.steplist .s .ww{color:var(--ink2)}
details.help{margin-top:16px}
details.help summary{cursor:pointer;color:var(--ink2)}
details.help .panel{margin-top:8px;columns:2;column-gap:28px}
details.help h3{font-size:13px;margin:6px 0 2px}
details.help p{margin:2px 0 8px;break-inside:avoid}
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--ink2);font-size:12px;margin-top:8px}
.legend i{display:inline-block;width:22px;height:10px;border-radius:2px;vertical-align:-1px;
margin-right:4px}
</style>
<script>__PLOTLY__</script>
</head><body>
<header class="top"><div><h1 id="h1"></h1><div class="sub" id="sub"></div></div>
<div class="private">Private: the desk's rule at work. Do not publish.</div></header>
<nav class="tabs" id="tabs"></nav>
<div class="player">
 <div class="btns">
  <button id="b-first" title="to the start (Home)">⏮</button>
  <button id="b-pstep" title="previous step of our order (Shift + ←)">◀◀</button>
  <button id="b-prev" title="previous frame (←)">◀</button>
  <button id="b-play" class="play" title="play / pause (space)">▶ play</button>
  <button id="b-next" title="next frame (→)">▶</button>
  <button id="b-nstep" title="next step of our order (Shift + →)">▶▶</button>
  <button id="b-last" title="to the end (End)">⏭</button>
 </div>
 <div class="track"><input type="range" id="slider" min="0" value="0" step="1"><canvas id="strip"></canvas></div>
 <div class="clock" id="clock"></div>
 <div class="opts">
  <label>play <select id="mode"><option value="steps">our steps, one by one</option>
   <option value="time">the book in real time</option></select></label>
  <label>speed <select id="speed"><option>0.25</option><option>0.5</option><option selected>1</option>
   <option>2</option><option>4</option><option>8</option><option>16</option></select>×</label>
  <span id="modehint"></span>
  <span style="margin-left:auto">keys: space play · ← → frame · shift ← → step · click a chart to jump there</span>
 </div>
</div>
<main>
 <section class="view" id="v-cmp">
  <div class="ladders" id="cmp-lads"></div>
  <div class="chartbox panel"><div id="fig-cmp"></div><div class="cursor"></div></div>
  <div class="panel" style="margin-top:12px"><table class="summary" id="summary"></table><ul class="plans" id="plans"></ul></div>
 </section>
 <section class="view" id="v-rule">
  <div class="rgrid">
   <div><div id="r-lad"></div><div id="r-card"></div></div>
   <div class="chartbox panel"><div id="fig-rule"></div><div class="cursor"></div></div>
  </div>
  <div class="panel steplist" id="r-steps"></div>
 </section>
 <details class="help"><summary>How to read this page, and how the order was replayed</summary>
 <div class="panel">
  <h3>The ladder</h3>
  <p>One row per price (points and 32nds). Bids grow to the left of the price column (blue), asks
  to the right (orange); a bar's length is the lots resting at that price, on one scale for the
  whole movie (a bar past the scale stops at the edge; its number is exact). Bold prices are the
  best bid and the best ask; dotted rows lie inside the spread.</p>
  <p>At our price the bar splits in three, from the front of the queue outwards: the lots ahead of
  us (plain), our order (the rule's colour; the lots it shows), the lots behind us (hatched).
  The words on the empty side of the row say the same in numbers. Lots taken by a cross are
  hatched in the rule's colour on the other side.</p>
  <p>Dark line: the weighted mid, (bid × ask size + ask × bid size) / (bid size + ask size).
  Dashed line: the weighted mid at the arrival, the benchmark of every cost here.</p>
  <h3>The charts</h3>
  <p>Price: best bid and ask, mid (dotted) and weighted mid, our order where it rests (thick),
  child orders (rings), passive fills (dots, larger = more lots), lots taken by a cross
  (triangles; hollow = a cross that got nothing), market orders at the deadline or stop (×).</p>
  <p>Own side's share of the touch: the lots at our side's best price over the lots at both best
  prices, from the book alone. Near 1 the far side is thin and the price tends to move away from
  the order. Running cost: filled lots at their prices and the rest at the weighted mid, against
  the benchmark, in ticks a lot; it ends at the order's cost.</p>
  <h3>The player</h3>
  <p>"Our steps" jumps from one step of the order (a decision, an order reaching the exchange,
  a fill) to the next. "Real time" plays the book as it changed, the whole window in about a
  minute at 1×. The slider and the strip under it run over every frame; the coloured ticks on
  the strip mark the steps of each rule.</p>
  <h3>The replay</h3>
  <p id="cfg"></p>
  <p>Development days only. Costs are against the arrival weighted mid, positive = worse; they
  are one order's, not an average: the rules' average costs are in research/STRATEGY_2026-12-14.md.
  The desk's threshold and stop are never drawn or printed here; the page still shows B0's
  crosses against the share of the touch, so keep it private.</p>
 </div></details>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const M = D.meta, F = D.frames, R = M.rules, NR = R.length, N = F.t.length, L = M.levels;
const BUY = M.buy, T = F.t;
const NF = new Intl.NumberFormat("en-US");
const fn = (v) => NF.format(v);
const DEC = {31250000: 0, 15625000: 1, 7812500: 2, 3906250: 3}[M.tick];
function fp(ticks, fine) {
  const price = Math.round(ticks * M.tick) / 1e9;
  let h = Math.floor(price);
  const dec = fine ? Math.min(4, DEC + 2) : DEC;
  let t32 = Number(((price - h) * 32).toFixed(dec));
  if (t32 >= 32) { h += 1; t32 -= 32; }
  const w = 2 + (dec ? dec + 1 : 0);
  return h + "-" + t32.toFixed(dec).padStart(w, "0");
}
function dur(s) {
  const a = Math.abs(s);
  if (a < 1e-3) return (a * 1e6).toFixed(0) + " µs";
  if (a < 1) return a < 0.01 ? (a * 1e3).toFixed(1) + " ms" : (a * 1e3).toFixed(0) + " ms";
  if (a < 10) return a.toFixed(1) + " s";
  if (a < 59.5) return a.toFixed(0) + " s";
  const r = Math.round(a);
  return Math.floor(r / 60) + " min" + (r % 60 ? " " + String(r % 60).padStart(2, "0") + " s" : "");
}
function ny(t) {
  let x = M.t0_sod + t; const h = Math.floor(x / 3600); x -= h * 3600;
  const m = Math.floor(x / 60); x -= m * 60;
  return String(h).padStart(2, "0") + ":" + String(m).padStart(2, "0") + ":" + x.toFixed(3).padStart(6, "0");
}
function last(arr, v) { // index of the last element <= v (-1 if none)
  let lo = 0, hi = arr.length - 1, r = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (arr[mid] <= v) { r = mid; lo = mid + 1; } else hi = mid - 1; }
  return r;
}
function tint(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
}
const STEP_T = D.steps.map((ss) => ss.map((s) => s.t));
const MEASURE = document.createElement("canvas").getContext("2d");
function textWidth(html) { // width of a note in px (12px system sans, bold parts a little wider)
  MEASURE.font = "600 12px system-ui, -apple-system, 'Segoe UI', sans-serif";
  return MEASURE.measureText(html.replace(/<[^>]+>/g, "") + " ▶").width;
}
const KIND = {arrive: "arrival", decide: "decision", rest: "rests", cross: "cross", fill: "fill",
  sweep: "market order", done: "done", note: "note"};
const own = BUY ? "bid" : "ask";
// ---------------------------------------------------------------- the ladder
class Ladder {
  constructor(host, ri, rows, rh) {
    this.ri = ri; this.r = R[ri]; this.rows = rows; this.rh = rh; this.top = null;
    this.map = new Map();
    const el = document.createElement("div");
    el.className = "lad";
    el.style.setProperty("--rc", this.r.color);
    el.style.setProperty("--tint", tint(this.r.color, 0.09));
    el.style.setProperty("--rh", rh + "px");
    el.innerHTML = `<div class="lad-head"><span class="chip" style="background:${this.r.color}"></span>
      <span class="nm">${this.r.name}</span><span class="st"></span><span class="fl num"></span>
      <span class="res num"></span></div>
      <div class="lad-cols"><span>bids (lots)</span><span>price</span><span>asks (lots)</span></div>
      <div class="lad-body" style="height:${rows * rh}px"><div class="hline m"><i></i><i></i></div>
      <div class="hline w"><i></i><i></i></div><div class="edge"></div><div class="notes"></div></div>
      <div class="lad-foot"><span><i class="lw"></i><span class="wv"></span></span><span><i class="lm"></i><span class="mv"></span></span></div>`;
    host.appendChild(el);
    this.el = el; this.body = el.querySelector(".lad-body");
    this.st = el.querySelector(".st"); this.fl = el.querySelector(".fl");
    this.wl = el.querySelector(".hline.w"); this.ml = el.querySelector(".hline.m");
    this.edge = el.querySelector(".edge");
    this.wv = el.querySelector(".wv"); this.mv = el.querySelector(".mv");
    this.noteLayer = el.querySelector(".notes"); this.notePool = [];
    const res = D.summary[ri];
    this.res = `final ${res.cost >= 0 ? "+" : ""}${res.cost.toFixed(3)} tick a lot, ${dur(res.secs)}, ${res.crosses ? res.cross_hit + "/" + res.crosses + " crosses filled" : "no cross"}`;
    this.cw = 0;
  }
  row(p) {
    let r = this.map.get(p);
    if (r) return r;
    const d = document.createElement("div");
    d.className = "row";
    d.innerHTML = `<div class="cell b"><div class="seg s0"></div><div class="seg s1"></div><div class="seg s2"></div><span class="q"></span></div><div class="pxc"></div><div class="cell a"><div class="seg s0"></div><div class="seg s1"></div><div class="seg s2"></div><span class="q"></span></div>`;
    d.style.transition = "none";
    this.body.appendChild(d);
    const cells = d.querySelectorAll(".cell");
    r = {d, px: d.querySelector(".pxc"), cells: [...cells].map((c) => ({c, seg: [...c.querySelectorAll(".seg")], q: c.querySelector(".q")}))};
    r.px.textContent = fp(p);
    this.map.set(p, r);
    return r;
  }
  // segments of one side cell, from the centre outwards: [[lots, class], ...]
  paint(cell, isBid, segs, label) {
    const maxPx = Math.max(40, this.cw - 52), sc = M.scale;
    let lots = segs.reduce((a, s) => a + s[0], 0);
    let w = segs.map((s) => (s[0] > 0 ? Math.max(s[1] === "ours" ? 6 : 2, s[0] / sc * maxPx) : 0));
    let tot = w.reduce((a, b) => a + b, 0) + 2 * (w.filter((x) => x > 0).length - 1);
    if (tot > maxPx) {
      const fix = w.map((x, i) => (segs[i][1] === "ours" ? x : 0)).reduce((a, b) => a + b, 0);
      const k = Math.max(0, (maxPx - fix - 4)) / Math.max(1, tot - fix);
      w = w.map((x, i) => (segs[i][1] === "ours" ? x : x * k));
      tot = maxPx;
    }
    let pos = 0;
    for (let i = 0; i < 3; i++) {
      const el = cell.seg[i];
      if (i < segs.length && w[i] > 0) {
        el.className = "seg s" + i + " " + segs[i][1];
        el.style.width = w[i] + "px";
        el.style[isBid ? "right" : "left"] = pos + "px";
        el.style[isBid ? "left" : "right"] = "";
        el.title = segs[i][2] || "";
        pos += w[i] + 2;
      } else { el.className = "seg s" + i; el.style.width = "0px"; el.title = ""; }
    }
    cell.q.textContent = lots > 0 && label ? fn(lots) : "";
    cell.q.style[isBid ? "right" : "left"] = (pos + 3) + "px";
    cell.q.style[isBid ? "left" : "right"] = "";
  }
  render(k) {
    if (!this.cw) {
      const c = this.row(0).cells[0].c; this.cw = c.clientWidth;
      this.map.get(0).d.remove(); this.map.delete(0);
    }
    const sn = F.snaps[F.snap[k]], bid = sn[0], ask = sn[1];
    const bq = sn.slice(2, 2 + L), aq = sn.slice(2 + L, 2 + 2 * L);
    const S = F.st[this.ri];
    const rest = S.rest[k], ahead0 = S.ahead[k], left = S.left[k], lvl = S.lvl[k], shown = S.shown[k];
    const t = T[k];
    // steps of this rule at this frame: lots taken by a cross
    const took = new Map();
    const ss = D.steps[this.ri];
    for (let i = last(STEP_T[this.ri], t); i >= 0 && ss[i].t === t; i--) {
      for (const [p, q] of ss[i].took || []) took.set(p, (took.get(p) || 0) + q);
    }
    const need = [bid, ask]; if (rest) need.push(rest); for (const p of took.keys()) need.push(p);
    const lo = Math.min(...need), hi = Math.max(...need), n = this.rows;
    if (this.top === null || hi > this.top - 2 || lo < this.top - n + 3) {
      this.top = Math.round((lo + hi) / 2 + (n - 1) / 2);
      if (hi > this.top) this.top = hi + 1;
      if (lo < this.top - n + 1) this.top = lo + n - 1;
    }
    const top = this.top, rh = this.rh, seen = new Set(), noteList = [];
    for (let p = top; p > top - n; p--) {
      const r = this.row(p); seen.add(p);
      r.d.style.transform = `translateY(${(top - p) * rh}px)`;
      if (r.d.style.transition === "none") { void r.d.offsetWidth; r.d.style.transition = ""; }
      const qb = p <= bid && bid - p < L ? bq[bid - p] : 0;
      const qa = p >= ask && p - ask < L ? aq[p - ask] : 0;
      r.px.className = "pxc" + (p === bid || p === ask ? " best" : "") + (p > bid && p < ask ? " inside" : "") + (rest && p === rest ? " mine" : "");
      r.d.classList.toggle("ours", !!rest && p === rest);
      const notes = ["", ""];
      for (const [side, isBid] of [[0, true], [1, false]]) {
        const cell = r.cells[side];
        const q = isBid ? qb : qa;
        const lvcls = "lvl" + (p === (isBid ? bid : ask) ? " top" : "");
        const mine = rest && p === rest && isBid === BUY;
        const far = isBid !== BUY;
        const other = isBid ? 1 : 0;
        if (mine) {
          const level = lvl || q; const ah = Math.min(ahead0, level), be = Math.max(0, level - ah);
          this.paint(cell, isBid, [[ah, lvcls, fn(ah) + " lots ahead of us"], [shown, "ours", "ours: " + fn(shown)], [be, "behind " + lvcls.replace("lvl", ""), fn(be) + " lots behind us"]], false);
          const opts = [`<b>ours ${fn(shown)}</b>${shown < left ? " of " + fn(left) : ""} · ${fn(ah)} ahead · ${fn(be)} behind`, `<b>ours ${fn(shown)}</b> · ${fn(ah)} ahead · ${fn(be)} behind`, `<b>ours ${fn(shown)}</b> · ${fn(ah)} ahead`, `<b>ours ${fn(shown)}</b>`];
          const words = opts.find((w) => textWidth(w) + 26 <= this.cw) || opts[opts.length - 1];
          notes[other] = isBid ? "◀ " + words : words + " ▶";
        } else if (far && took.has(p)) {
          const g = took.get(p);
          this.paint(cell, isBid, [[g, "took", "we took " + fn(g)], [Math.max(0, q - g), lvcls, ""]], true);
          notes[other] = isBid ? `◀ took <b>${fn(g)}</b>` : `took <b>${fn(g)}</b> ▶`;
        } else {
          this.paint(cell, isBid, [[q, lvcls, fn(q) + " lots @ " + fp(p)]], true);
        }
      }
      if (notes[0]) noteList.push([p, true, notes[0]]);
      if (notes[1]) noteList.push([p, false, notes[1]]);
    }
    for (const [p, r] of this.map) if (!seen.has(p)) { r.d.remove(); this.map.delete(p); }
    // notes above the lines: in the empty cell of a row, next to the price column
    const W = this.body.clientWidth, pxw = W - 2 * this.cw;
    noteList.forEach(([p, inBid, html], i) => {
      let el = this.notePool[i];
      if (!el) { el = document.createElement("span"); el.className = "note"; this.noteLayer.appendChild(el); this.notePool.push(el); }
      el.style.display = ""; el.innerHTML = html;
      el.style.top = ((top - p) * rh + (rh - 18) / 2) + "px";
      if (inBid) { el.style.right = (this.cw + pxw + 6) + "px"; el.style.left = ""; }
      else { el.style.left = (this.cw + pxw + 6) + "px"; el.style.right = ""; }
    });
    for (let i = noteList.length; i < this.notePool.length; i++) this.notePool[i].style.display = "none";
    for (const ln of [this.wl, this.ml]) {
      const [a, b] = ln.querySelectorAll("i");
      a.style.left = "0px"; a.style.width = this.cw + "px";
      b.style.left = (this.cw + pxw) + "px"; b.style.right = "0px";
    }
    // lines: weighted mid, benchmark
    const qb0 = bq[0], qa0 = aq[0];
    const wmid = qb0 + qa0 > 0 ? (bid * qa0 + ask * qb0) / (qb0 + qa0) : (bid + ask) / 2;
    const y = (v) => (top - v) * rh + rh / 2;
    this.wl.style.top = y(wmid) + "px";
    this.wv.textContent = "weighted mid " + fp(wmid, true);
    this.mv.textContent = "benchmark (arrival weighted mid) " + fp(M.micro0, true);
    const yb = y(M.micro0), H = n * rh;
    if (yb >= 0 && yb <= H) {
      this.ml.style.display = ""; this.ml.style.top = yb + "px"; this.edge.textContent = "";
    } else {
      this.ml.style.display = "none";
      const d = Math.abs(M.micro0 - wmid);
      this.edge.textContent = (yb < 0 ? "▲ " : "▼ ") + "benchmark " + d.toFixed(1) + " ticks " + (yb < 0 ? "above" : "below");
      this.edge.style.top = yb < 0 ? "0px" : (H - 16) + "px";
    }
    // head: where the order is, what is done
    let st;
    if (left === 0) st = "done";
    else if (t < 0) st = "not arrived yet";
    else if (rest) { const ah = Math.min(ahead0, lvl || ahead0); st = `resting ${fn(shown)}${shown < left ? " of " + fn(left) : ""} @ ${fp(rest)} · ${fn(ah)} ahead · ${fn(Math.max(0, (lvl || ah) - ah))} behind`; }
    else st = `not resting · ${fn(left)} left`;
    this.st.textContent = st;
    const fl = S.filled[k], c = S.cost[k];
    const deadline = M.allowed_s - t;
    const cc = c === null ? 0 : (Math.abs(c) < 5e-4 ? 0 : c);
    this.fl.innerHTML = `filled <b>${fn(fl)}</b> / ${fn(M.lots)}` + (c === null || t < 0 ? "" : ` · cost so far <b>${cc >= 0 ? "+" : ""}${cc.toFixed(3)}</b>`);
    this.el.querySelector(".res").textContent = (left > 0 && t >= 0 ? `deadline in ${dur(deadline)} · ` : "") + this.res;
  }
}
// ---------------------------------------------------------------- explanation cards
function stepsHere(ri, k) {
  const t = T[k], ss = D.steps[ri];
  const j = last(STEP_T[ri], t);
  if (j < 0) return {now: false, list: [], j};
  const list = [];
  for (let i = j; i >= 0 && ss[i].t === t; i--) list.unshift(i);
  if (list.length) return {now: true, list, j};
  return {now: false, list: [j], j};
}
function card(el, ri, k, big) {
  const r = R[ri], ss = D.steps[ri], h = stepsHere(ri, k);
  el.style.setProperty("--rc", r.color); el.style.setProperty("--tint", tint(r.color, 0.08));
  el.className = "card" + (h.now ? " now" : "");
  if (!h.list.length) { el.innerHTML = `<div class="t"><span>${r.name}</span></div><div class="x">The order has not arrived yet.</div>`; return; }
  const parts = h.list.map((i) => ss[i]);
  const main = parts[parts.length - 1];
  const ago = h.now ? "now" : dur(T[k] - main.t) + " ago";
  let html = `<div class="t"><span><b style="color:var(--ink)">${r.name}</b> · ${KIND[main.k]} · step ${h.j + 1} of ${ss.length}</span><span class="num">${main.t.toFixed(3)} s · ${ago}</span></div>`;
  html += `<div class="x">${main.x}</div>` + (main.w ? `<div class="w">${main.w}</div>` : "");
  if (parts.length > 1) html += `<div class="more">${parts.slice(0, -1).map((s) => s.x).join("<br>")}</div>`;
  el.innerHTML = html;
  if (big) el.style.minHeight = "120px";
}
// ---------------------------------------------------------------- charts with a cursor
const CFG = {displaylogo: false, responsive: true, modeBarButtonsToRemove: ["lasso2d", "select2d", "autoScale2d"]};
class Chart {
  constructor(box) { this.box = box; this.div = box.querySelector("div"); this.cur = box.querySelector(".cursor"); this.key = null; this.md = null;
    box.addEventListener("mousedown", (e) => { this.md = [e.clientX, e.clientY]; }, true);
    window.addEventListener("mouseup", (e) => {
      if (!this.md) return; const [x0, y0] = this.md; this.md = null;
      if (Math.hypot(e.clientX - x0, e.clientY - y0) > 4) return;
      const fl = this.div._fullLayout; if (!fl) return;
      const xa = fl.xaxis, rc = this.div.getBoundingClientRect();
      const px = e.clientX - rc.left - xa._offset, py = e.clientY - rc.top;
      if (px < 0 || px > xa._length || py < fl._size.t || py > fl._size.t + fl._size.h) return;
      seekTime(xa.p2l(px));
    }, true);
  }
  show(key) {
    if (this.key === key) return;
    const f = D.figs[key];
    const p = this.key === null ? Plotly.newPlot(this.div, f.data, f.layout, CFG) : Plotly.react(this.div, f.data, f.layout, CFG);
    this.key = key;
    p.then(() => { this.div.on("plotly_relayout", () => this.cursor(T[cur])); this.cursor(T[cur]); });
  }
  cursor(t) {
    const fl = this.div._fullLayout; if (!fl || !fl.xaxis) return;
    const xa = fl.xaxis, r = xa.range;
    if (t < r[0] || t > r[1]) { this.cur.style.display = "none"; return; }
    const top = this.div.offsetTop, left = this.div.offsetLeft;
    this.cur.style.display = "block";
    this.cur.style.left = (left + xa._offset + xa.l2p(t)) + "px";
    this.cur.style.top = (top + fl._size.t) + "px";
    this.cur.style.height = fl._size.h + "px";
  }
}
// ---------------------------------------------------------------- the page
let cur = 0, view = "cmp", rsel = 0, playing = false, timer = null;
const $ = (id) => document.getElementById(id);
$("h1").textContent = M.title;
$("sub").textContent = `${M.when} · ${M.allowed} allowed · fill world ${M.world} · rules ${R.map((r) => r.name).join(", ")}`;
$("cfg").textContent = `Frozen replay configuration (scripts/playbook.py): exchange clock, 1 ms from decision to exchange, timer on, exact wake-ups, aggressor fill records skipped; every rule has the same ${M.allowed} and sweeps what is left at the end. Fill world ${M.world}: ${M.world_text}. This order again: uv run --locked python scripts/viz_order_movie.py ${M.code}`;
// tabs
const tabs = $("tabs");
const tabDefs = [["cmp", "Side by side"], ...R.map((r, i) => ["r" + i, r.name])];
for (const [id, label] of tabDefs) {
  const b = document.createElement("button"); b.dataset.id = id;
  b.innerHTML = (id === "cmp" ? "" : `<span class="chip" style="background:${R[+id.slice(1)].color}"></span>`) + label;
  b.onclick = () => setView(id); tabs.appendChild(b);
}
// summary table
(function summaryTable() {
  const cols = [["rule", "rule"], ["ended", "ended by"], ["secs", "time", "n"], ["avg", "average price", "n"], ["cost", "cost, tick a lot", "n"], ["vs_b0", "minus B0", "n"], ["usd", "USD", "n"], ["joins", "child orders", "n"], ["crosses", "crosses filled / sent", "n"], ["passive", "passive", "n"], ["src", "lots by how they filled"]];
  let h = "<thead><tr>" + cols.map((c) => `<th class="${c[2] || ""}">${c[1]}</th>`).join("") + "</tr></thead><tbody>";
  for (const r of D.summary) {
    h += "<tr>" + cols.map(([k, , cl]) => {
      let v = r[k];
      if (k === "rule") v = `<span class="chip" style="background:${r.color}"></span> <b>${v}</b>`;
      else if (k === "secs") v = dur(v);
      else if (k === "cost") v = (v >= 0 ? "+" : "") + v.toFixed(3);
      else if (k === "vs_b0") v = v === null ? "" : `<span class="${v < -1e-9 ? "better" : v > 1e-9 ? "worse" : ""}">${v >= 0 ? "+" : ""}${v.toFixed(3)}</span>`;
      else if (k === "usd") v = (v >= 0 ? "+" : "") + fn(v);
      else if (k === "crosses") v = `${r.cross_hit} / ${r.crosses}`;
      else if (k === "passive") v = Math.round(v * 100) + "%";
      else if (k === "src") v = Object.entries(v).map(([s, q]) => `<span title="${M.src_long[s] || s}">${M.src_short[s] || s} ${fn(q)}</span>`).join(" · ");
      return `<td class="${cl || ""}">${v}</td>`;
    }).join("") + "</tr>";
  }
  $("summary").innerHTML = h + "</tbody>";
  $("plans").innerHTML = D.summary.map((r) => `<li><span class="chip" style="background:${r.color}"></span> ${r.plan}</li>`).join("") + `<li>Costs: ticks a lot against the arrival weighted mid, positive = worse; "minus B0" below 0 = cheaper than B0 on this order.</li>`;
})();
// ladders
const cmpHost = $("cmp-lads"); cmpHost.style.setProperty("--n", NR);
const cmpLads = [], cmpCards = [];
R.forEach((r, i) => {
  const col = document.createElement("div"); cmpHost.appendChild(col);
  cmpLads.push(new Ladder(col, i, 17, 22));
  const c = document.createElement("div"); col.appendChild(c); cmpCards.push(c);
});
const ruleLads = R.map(() => null);
const cmpChart = new Chart($("fig-cmp").parentElement), ruleChart = new Chart($("fig-rule").parentElement);
// slider and strip
const slider = $("slider"); slider.max = N - 1;
slider.oninput = () => { stop(); seek(+slider.value); };
function mask() { return view === "cmp" ? (1 << NR) - 1 : 1 << rsel; }
function drawStrip() {
  const c = $("strip"), w = c.clientWidth, h = 14, dpr = window.devicePixelRatio || 1;
  c.width = w * dpr; c.height = h * dpr; const g = c.getContext("2d"); g.scale(dpr, dpr);
  g.clearRect(0, 0, w, h);
  const lanes = view === "cmp" ? R.map((_, i) => i) : [rsel], lh = h / lanes.length;
  lanes.forEach((ri, li) => {
    g.fillStyle = R[ri].color;
    for (let i = 0; i < N; i++) if (F.ev[i] & (1 << ri)) g.fillRect(Math.round(i / (N - 1) * (w - 1)), li * lh + 1, 1.5, lh - 2);
  });
}
function nextStep(dir) {
  const m = mask();
  for (let i = cur + dir; i >= 0 && i < N; i += dir) if (F.ev[i] & m) return i;
  return dir > 0 ? N - 1 : 0;
}
function seek(i) { cur = Math.max(0, Math.min(N - 1, i)); render(); }
function seekTime(t) { stop(); seek(Math.max(0, last(T, t))); }
function render() {
  const t = T[cur];
  slider.value = cur;
  const steps = R.map((_, i) => last(STEP_T[i], t) + 1);
  $("clock").innerHTML = `<b>${t >= 0 ? "+" : ""}${t.toFixed(3)} s</b> from the arrival · ${ny(t)} New York<br><span style="color:var(--ink2)">frame ${cur + 1} of ${N}</span>`;
  if (view === "cmp") {
    cmpLads.forEach((l) => l.render(cur));
    cmpCards.forEach((c, i) => card(c, i, cur, false));
    cmpChart.cursor(t);
  } else {
    ruleLads[rsel].render(cur);
    card($("r-card"), rsel, cur, true);
    ruleChart.cursor(t);
    const j = steps[rsel] - 1, list = $("r-steps");
    const old = list.querySelector(".s.cur"); if (old) old.classList.remove("cur");
    const el = list.children[j];
    if (el) {
      el.classList.add("cur");
      const top = el.offsetTop - list.offsetTop;
      if (top < list.scrollTop || top > list.scrollTop + list.clientHeight - 40) list.scrollTop = top - list.clientHeight / 3;
    }
  }
}
function setView(id) {
  view = id === "cmp" ? "cmp" : "rule";
  if (view === "rule") rsel = +id.slice(1);
  for (const b of tabs.children) b.classList.toggle("on", b.dataset.id === id);
  $("v-cmp").classList.toggle("on", view === "cmp");
  $("v-rule").classList.toggle("on", view === "rule");
  if (view === "cmp") cmpChart.show("compare");
  else {
    const r = R[rsel];
    if (!ruleLads[rsel]) {
      const host = document.createElement("div"); host.dataset.ri = rsel;
      ruleLads[rsel] = new Ladder(host, rsel, 21, 25);
      ruleLads[rsel].host = host;
    }
    const lh = $("r-lad"); lh.innerHTML = ""; lh.appendChild(ruleLads[rsel].host);
    ruleLads[rsel].top = null;
    ruleChart.show(r.name);
    const list = $("r-steps"); list.style.setProperty("--rc", r.color); list.style.setProperty("--tint", tint(r.color, 0.09));
    list.innerHTML = D.steps[rsel].map((s, i) => `<div class="s" data-i="${i}"><span class="tt">${s.t.toFixed(3)} s</span><span class="kk">${KIND[s.k]}</span><span>${s.x}${s.w ? `<br><span class="ww">${s.w}</span>` : ""}</span></div>`).join("");
    list.onclick = (e) => { const s = e.target.closest(".s"); if (s) { stop(); seek(Math.max(0, last(T, D.steps[rsel][+s.dataset.i].t))); } };
  }
  drawStrip();
  render();
}
// play
function stop() { playing = false; clearTimeout(timer); $("b-play").textContent = "▶ play"; }
function tick() {
  if (!playing) return;
  const mode = $("mode").value, sp = +$("speed").value;
  let nxt, wait;
  if (mode === "steps") {
    nxt = nextStep(1); wait = 1100 / sp;
  } else {
    nxt = cur + 1;
    const span = Math.max(1e-6, T[N - 1] - T[0]);
    wait = Math.min(1500, Math.max(16, (T[Math.min(N - 1, nxt)] - T[cur]) / span * 60000 / sp));
  }
  if (cur >= N - 1) { stop(); return; }
  timer = setTimeout(() => { seek(nxt); tick(); }, mode === "steps" ? wait : 0);
  if (mode !== "steps") { clearTimeout(timer); timer = setTimeout(() => { seek(nxt); tick(); }, wait); }
}
function play() {
  if (playing) { stop(); return; }
  if (cur >= N - 1) seek(0);
  playing = true; $("b-play").textContent = "❚❚ pause"; tick();
}
$("b-play").onclick = play;
$("b-first").onclick = () => { stop(); seek(0); };
$("b-last").onclick = () => { stop(); seek(N - 1); };
$("b-prev").onclick = () => { stop(); seek(cur - 1); };
$("b-next").onclick = () => { stop(); seek(cur + 1); };
$("b-pstep").onclick = () => { stop(); seek(nextStep(-1)); };
$("b-nstep").onclick = () => { stop(); seek(nextStep(1)); };
$("mode").onchange = () => { $("modehint").textContent = $("mode").value === "steps" ? "each step of the order held about a second" : `the whole ${dur(T[N - 1] - T[0])} in about a minute`; };
$("mode").onchange();
document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "SELECT" || e.target.tagName === "INPUT" && e.target.type !== "range") return;
  if (e.key === " ") { e.preventDefault(); play(); }
  else if (e.key === "ArrowRight") { e.preventDefault(); stop(); seek(e.shiftKey ? nextStep(1) : cur + 1); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); stop(); seek(e.shiftKey ? nextStep(-1) : cur - 1); }
  else if (e.key === "Home") { stop(); seek(0); }
  else if (e.key === "End") { stop(); seek(N - 1); }
});
window.addEventListener("resize", () => { drawStrip(); for (const l of [...cmpLads, ...ruleLads]) if (l) { l.cw = 0; } render(); });
// start at the arrival
setView("cmp");
seek(Math.max(0, last(T, 0)));
</script>
</body></html>
"""

INDEX = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Order movies</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#191919;color-scheme:light}
body{margin:0;background:#f6f6f4;padding:24px 28px;font-size:13px;line-height:1.45}
h1{font-size:22px;margin:0 0 4px}
p.lead{color:#666;max-width:980px;margin:0 0 18px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(460px,1fr));gap:14px}
a.card{display:block;background:#fff;border:1px solid rgba(11,11,11,.10);border-radius:10px;
padding:14px 16px;color:inherit;text-decoration:none}
a.card:hover{box-shadow:0 2px 10px rgba(0,0,0,.08)}
h2{font-size:15px;margin:0}
.sub{color:#666;font-size:12px;margin-top:2px}
.note{color:#191919;margin:8px 0}
table{border-collapse:collapse;width:100%;margin-top:8px}
th{font-weight:500;color:#666;text-align:left;border-bottom:1px solid #c2c2c2;padding:3px 6px;
font-size:12px}
td{border-bottom:1px solid #e7e7e7;padding:4px 6px}
.n{text-align:right;font-variant-numeric:tabular-nums}
.chip{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
code{background:#fff;border:1px solid rgba(11,11,11,.1);border-radius:4px;padding:1px 5px}
</style></head><body>
<h1>Order movies</h1>
<p class="lead">One parent order replayed on the real order book (CME, every order message, a
development day) under B0 (the desk's rule), B1 (never cross on the imbalance) and B2 (the
complete rule), each shown as an animated depth ladder with every decision in words. Costs are
one order's, in ticks a lot against the arrival weighted mid (positive = worse); they are
examples, not averages. Private: the pages show the desk's rule at work. Make another one with
<code>uv run --locked python scripts/viz_order_movie.py random [seed] [size_k] [allowed_s]</code>
or by hand with <code>... &lt;day&gt; &lt;root&gt; &lt;HH:MM:SS&gt; &lt;buy|sell&gt; &lt;size_k&gt;</code>.</p>
<div class="grid">
__CARDS__
</div></body></html>
"""


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
