"""One parent order, traced through the replay: the book around it and what each rule did with it.

``trace`` replays a single parent order with ``ustexec.sim.run`` (lifetime hooks on) and returns
  - the touch at every change and the depth to ``LEVELS`` levels a side,
  - per rule, the events (rests, cross attempts, fills, stop) and the state between them (resting
    price, lots ahead, lots left, the imbalance the rule saw).
The hooks only read the replay: the same order gets the same fills as in scripts/replay_b0.py.
Development days only (AGENTS.md rule 6): the test days are never traced or shown.

Prices in a ``Lifetime`` are in ticks (price / tick size), times in seconds from the order's start.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.mbo import REPO, load_day
from ustexec.rules import DV01_USD, PRORATA, RULES, TICK, TICK_USD, rule
from ustexec.sim import Policy, Sim, VOrder, next_mid_dir, run

NY = ZoneInfo("America/New_York")
LEVELS = 10  # depth recorded on each side, in price levels from the touch
PRE_NS = 20_000_000_000  # the book is recorded from this long before the arrival
CAP = 40_000  # rows kept per recorded series before older rows are thinned
DV01_K = (1.0, 2.5, 5.0, 10.0, 25.0, 50.0)  # order sizes of the study, USD thousands of DV01

# How a fill came about (VOrder.src keys), in plain words.
SOURCES = {
    "same": "a trade at our price, after everything ahead of us was gone",
    "through": "a trade at a worse price, which must have hit us first",
    "resid": "alone at our price: the rest of an aggressor that traded in the same event",
    "crossadd": "alone at our price: an opposite order was posted there",
    "prorata": "our share of a trade at our price (pro rata matching)",
    "aggr": "taken from the book",
    "bookout": "the displayed book ran out: penalty price",
}
EVENT_COLS = ["t", "kind", "price", "lots", "passive", "source", "left", "ahead", "why", "text"]


def fmt_price(ticks: float, root: str, fine: bool = False) -> str:
    """A price in ticks as points and 32nds, for example 112-18.5. ``fine`` = two more decimals
    (at most four), for prices between ticks such as the weighted mid or an average."""
    price = round(ticks * TICK[root] / 1e9, 9)
    handle = int(price // 1)
    t32 = (price - handle) * 32
    dec = {31_250_000: 0, 15_625_000: 1, 7_812_500: 2, 3_906_250: 3}[TICK[root]]
    if fine:
        dec = min(4, dec + 2)
    t32 = round(t32, dec)
    if t32 >= 32:
        handle, t32 = handle + 1, t32 - 32
    width = 2 + (dec + 1 if dec else 0)
    return f"{handle}-{t32:0{width}.{dec}f}"


@dataclass(frozen=True, slots=True)
class OrderSpec:
    """One parent order: contract root, file day (YYYYMMDD), arrival (ns UTC), side and size."""

    root: str
    day: str
    t_arr: int
    is_buy: bool
    lots: int

    @property
    def symbol(self) -> str:
        return f"{self.root}.v.0"

    @property
    def side(self) -> str:
        return "buy" if self.is_buy else "sell"

    @property
    def dv01_usd(self) -> float:
        return self.lots * DV01_USD[self.root]

    @property
    def at_ny(self) -> datetime:
        """The arrival in New York time, to the microsecond (whole numbers: no float rounding)."""
        t = datetime.fromtimestamp(self.t_arr // 10**9, tz=NY)
        return t.replace(microsecond=self.t_arr % 10**9 // 1000)

    @property
    def when_ny(self) -> str:
        t = self.at_ny
        return t.strftime("%Y-%m-%d %H:%M:%S.") + f"{t.microsecond // 1000:03d}"

    def describe(self) -> str:
        return (
            f"{self.root} {self.side} {self.lots:,} lots "
            f"(about {self.dv01_usd / 1000:,.1f}k DV01) at {self.when_ny} New York"
        )

    def code(self) -> str:
        """The call that makes this same order again (to keep one worth a second look)."""
        t = self.at_ny.strftime("%H:%M:%S.%f")
        return f'order("{self.root}", "{self.day}", "{t}", "{self.side}", lots={self.lots})'


def dev_days() -> list[str]:
    """The development days (YYYYMMDD). The test days are never traced."""
    f = REPO / "runs" / "wave1" / "dev_days.txt"
    if not f.is_file():
        msg = f"{f.relative_to(REPO)} is missing: it lists the development days of the study"
        raise FileNotFoundError(msg)
    return f.read_text().split()


def lots_for(root: str, dv01_k: float) -> int:
    """Contracts for an order of ``dv01_k`` thousand USD of DV01 (as scripts/replay_b0.py)."""
    return max(1, round(dv01_k * 1000 / DV01_USD[root]))


def order(
    root: str,
    day: str,
    time_ny: str,
    side: str,
    *,
    dv01_k: float | None = None,
    lots: int | None = None,
) -> OrderSpec:
    """An order by hand. ``time_ny`` = "HH:MM:SS", with up to six decimals if wanted, New York
    time on ``day`` (YYYYMMDD)."""
    if side not in ("buy", "sell"):
        msg = f"side must be 'buy' or 'sell', not {side!r}"
        raise ValueError(msg)
    if (dv01_k is None) == (lots is None):
        msg = "give exactly one of dv01_k and lots"
        raise ValueError(msg)
    fmt = "%Y%m%d %H:%M:%S.%f" if "." in time_ny else "%Y%m%d %H:%M:%S"
    t = datetime.strptime(f"{day} {time_ny}", fmt).replace(tzinfo=NY)
    n = lots if lots is not None else lots_for(root, float(dv01_k or 0.0))
    t_arr = int(t.replace(microsecond=0).timestamp()) * 10**9 + t.microsecond * 1000
    return OrderSpec(root, day, t_arr, side == "buy", n)


def random_order(
    seed: int | None = None,
    *,
    roots: Sequence[str] = ("ZN",),
    dv01_k: Sequence[float] = DV01_K,
    side: str | None = None,
    day: str | None = None,
) -> OrderSpec:
    """A random parent order: a development day, a time between 08:00 and 14:56 New York (the
    replay's arrival window), a side and a size, each drawn uniformly from the choices given."""
    rng = random.Random(seed)
    root = rng.choice(list(roots))
    d = day or rng.choice(dev_days())
    base = datetime.strptime(d, "%Y%m%d").replace(tzinfo=NY)
    lo = base.replace(hour=8).timestamp()
    hi = base.replace(hour=14, minute=56).timestamp()
    t_arr = round(rng.uniform(lo, hi) * 1e6) * 1000  # whole microseconds: ``code`` repeats it
    is_buy = rng.random() < 0.5 if side is None else side == "buy"
    return OrderSpec(root, d, t_arr, is_buy, lots_for(root, rng.choice(list(dv01_k))))


class _Series:
    """Rows (ts, *values), one per change. Past ``cap`` rows every other unforced row is dropped
    and the shortest gap between unforced rows doubles, so a long order stays bounded in memory.
    Forced rows (a price or a fill changed) are always kept."""

    __slots__ = ("cap", "forced", "gap", "last", "last_t", "rows")

    def __init__(self, cap: int = CAP) -> None:
        self.rows: list[tuple[int, ...]] = []
        self.forced: list[bool] = []
        self.last: tuple[int, ...] | None = None
        self.last_t = 0
        self.gap = 0
        self.cap = cap

    def put(self, ts: int, row: tuple[int, ...], force: bool = False) -> None:
        if row == self.last or (not force and ts - self.last_t < self.gap):
            return
        self.rows.append((ts, *row))
        self.forced.append(force)
        self.last, self.last_t = row, ts
        if len(self.rows) > self.cap:
            keep = [f or i % 2 == 0 for i, f in enumerate(self.forced)]
            keep[-1] = True
            self.rows = [r for r, k in zip(self.rows, keep, strict=True) if k]
            self.forced = [f for f, k in zip(self.forced, keep, strict=True) if k]
            self.gap = max(1_000_000, self.gap * 2)

    def array(self, width: int) -> np.ndarray:
        if not self.rows:
            return np.zeros((0, width), dtype=np.int64)
        return np.asarray(self.rows, dtype=np.int64)


def tail_ns(life_ns: int) -> int:
    """How much of the book to show before the arrival and after the last fill."""
    return int(min(20e9, max(0.3e9, 0.12 * life_ns)))


class Recorder:
    """The observer handed to ``sim.run``: samples the book and every traced order at the end of
    each exchange event, and stops the replay a moment after the last order is done."""

    def __init__(self, t_arr: int, tick: int, levels: int = LEVELS) -> None:
        self.t_arr = t_arr
        self.t_from = t_arr - PRE_NS
        self.tick = tick
        self.levels = levels
        self.touch = _Series()
        self.depth = _Series()
        self.state: list[_Series] = []
        self.t_stop = 0

    def __call__(self, sim: Sim, ts: int) -> bool:
        if ts < self.t_from:
            return False
        bk = sim.book
        bb, ba = bk.best_bid, bk.best_ask
        if bb and ba:
            prev = self.touch.last
            moved = prev is None or prev[0] != bb or prev[1] != ba
            self.touch.put(ts, (bb, ba, bk.level_qty(True, bb), bk.level_qty(False, ba)), moved)
            tick, n = self.tick, self.levels
            bids = [bk.level_qty(True, bb - i * tick) for i in range(n)]
            asks = [bk.level_qty(False, ba + i * tick) for i in range(n)]
            self.depth.put(ts, (bb, ba, *bids, *asks), moved)
        if not sim.orders:
            return False
        if not self.state:
            self.state = [_Series() for _ in sim.orders]
        busy = False
        for o, ser in zip(sim.orders, self.state, strict=True):
            if o.rem > 0 or not o.started:
                busy = True
            lvl = bk.level_qty(o.is_buy, o.rest_px) if o.rest_px else 0
            row = (o.rest_px, o.ahead_qty, o.rem, lvl, round(o.imb * 10_000))
            was = ser.last
            ser.put(ts, row, was is None or was[0] != row[0] or was[2] != row[2])
        if busy:
            return False
        if self.t_stop == 0:
            t_end = max(o.t_done for o in sim.orders)
            self.t_stop = t_end + tail_ns(t_end - self.t_arr)
        return ts >= self.t_stop


@dataclass(slots=True)
class RuleTrace:
    """What one rule did with the order."""

    name: str
    policy: Policy
    order: VOrder
    events: pd.DataFrame  # EVENT_COLS plus s (seconds from the start); prices in ticks
    state: pd.DataFrame  # s, rest (ticks, NaN = not resting), ahead, left, level, far_share
    cost_ticks: float  # against the arrival weighted mid, positive = worse
    avg: float  # average fill price in ticks
    dur_s: float

    @property
    def crosses(self) -> bool:
        """True if the rule can cross on the imbalance (its threshold can be reached)."""
        return self.policy.theta <= 1.0


@dataclass(slots=True)
class Lifetime:
    """One parent order and how each rule executed it."""

    spec: OrderSpec
    world: str
    t0: int  # ns: the first exchange event at or after the arrival with a two-sided book
    micro0: float  # arrival weighted mid in ticks: the cost benchmark
    window: tuple[float, float]  # seconds from t0 shown: a little before to a little after
    touch: pd.DataFrame  # s, bid, ask (ticks), bid_q, ask_q, wmid (ticks)
    depth_s: np.ndarray  # seconds of each depth snapshot
    depth_bid: np.ndarray  # best bid of each snapshot, in whole ticks
    depth_ask: np.ndarray
    depth_bq: np.ndarray  # (snapshots, LEVELS): lots at best bid, one tick below, ...
    depth_aq: np.ndarray
    rules: list[RuleTrace]

    @property
    def root(self) -> str:
        return self.spec.root

    def rule(self, name: str) -> RuleTrace:
        for r in self.rules:
            if r.name == name:
                return r
        msg = f"no rule {name!r}; have {[r.name for r in self.rules]}"
        raise KeyError(msg)

    def price(self, ticks: float, fine: bool = False) -> str:
        return fmt_price(ticks, self.root, fine)

    def cost_mbp(self, r: RuleTrace) -> float:
        """Cost in thousandths of a basis point of yield (cost in USD / DV01 in USD)."""
        return r.cost_ticks * TICK_USD[self.root] / DV01_USD[self.root] * 1000

    def cost_usd(self, r: RuleTrace) -> float:
        return r.cost_ticks * TICK_USD[self.root] * self.spec.lots

    def summary(self) -> pd.DataFrame:
        """One row per rule: what it paid and how it got there."""
        rows = []
        for r in self.rules:
            o = r.order
            hit = o.n_ioc - o.n_miss
            end = "stop" if o.stopped else ("30-minute limit" if o.timed_out else "filled")
            rows.append(
                {
                    "rule": r.name,
                    "average price": self.price(r.avg, fine=True),
                    "cost (ticks)": round(r.cost_ticks, 3),
                    "cost (mbp)": round(self.cost_mbp(r), 2),
                    "cost (USD)": round(self.cost_usd(r)),
                    "seconds": round(r.dur_s, 3),
                    "passive share": f"{o.passive_qty / o.total:.0%}",
                    "cross attempts": o.n_ioc,
                    "crosses filled": hit,
                    "joins": o.n_join,
                    "ended by": end,
                }
            )
        return pd.DataFrame(rows).set_index("rule")

    def log(self, name: str) -> pd.DataFrame:
        """The event log of one rule, readable: seconds from the start and what happened."""
        ev = self.rule(name).events
        return pd.DataFrame({"seconds": ev["s"].round(6), "event": ev["kind"], "what": ev["text"]})


def _why(dec: tuple[Any, ...] | None, n_act: int, n_follow: int) -> str:
    """Why a join was decided, from the decision row the simulator logged."""
    if dec is None:
        return "arrive" if n_act == 0 else "rejoin"
    _, _, _, px, _, rest, bb, ba = dec[:8]
    if dec[12] > n_follow:
        return "follow"
    if bb < px < ba:
        return "inside"
    if rest == 0:
        return "arrive" if n_act == 0 else "rejoin"
    return "chase"


def _events(o: VOrder, root: str, micro0: float) -> pd.DataFrame:
    """The order's life as rows of EVENT_COLS, from the raw rows the simulator kept."""
    tick = TICK[root]
    side = "buy" if o.is_buy else "sell"
    own, far = ("bid", "ask") if o.is_buy else ("ask", "bid")

    def p(px: int) -> str:
        return fmt_price(px / tick, root)

    out: list[dict[str, Any]] = []

    def ev(t: int, kind: str, text: str, **kw: Any) -> None:
        row = dict.fromkeys(EVENT_COLS)
        row.update(t=t, kind=kind, text=text, price=0, lots=0, left=o.total, ahead=0, why="")
        row.update(kw)
        if "price" in kw:
            row["price"] = kw["price"] / tick
        out.append(row)

    reason = {
        "arrive": f"join the back of the queue at the best {own}",
        "rejoin": f"after the cross: join the back of the queue at the best {own}",
        "inside": "the spread is two ticks or more: rest one tick inside it",
        "follow": "alone at a price better than the rest of our side for 200 ms: re-join the touch",
        "chase": f"the best {own} moved away: re-join it, at the back of its queue",
    }
    dec: tuple[Any, ...] | None = None
    taken: list[tuple[int, int, str]] = []  # (price, lots, source) taken by the action being read
    n_act = n_follow = 0

    def took(t: int, left: int, why: str) -> None:
        """One row per level the action took, in order, with the lots left after each."""
        rem = left + sum(q for _, q, _ in taken)
        for fpx, q, src in taken:
            rem -= q
            text = f"took {q:,} @ {p(fpx)} from the {far} ({SOURCES[src]}); {rem:,} left"
            ev(t, "fill", text, price=fpx, lots=q, passive=False, source=src, left=rem, why=why)
        taken.clear()

    assert o.tr is not None
    for r in o.tr:
        tag, ts = r[0], int(r[1])
        if tag == "start":
            _, _, bb, ba, bq, aq = r
            text = (
                f"arrive: {side} {o.total:,} lots. Bid {p(bb)} x {bq:,}, ask {p(ba)} x {aq:,}, "
                f"weighted mid {fmt_price(micro0, root, fine=True)} (the benchmark)"
            )
            ev(ts, "arrive", text, lots=o.total)
        elif tag == "decide":
            dec = r
        elif tag == "fill":
            _, _, px, q, passive, src, left = r
            if not passive:
                taken.append((px, q, src))
                continue
            last = out[-1] if out else None
            if (
                last is not None
                and last["kind"] == "fill"
                and last["passive"]
                and (last["t"], last["source"], last["price"]) == (ts, src, px / tick)
            ):
                q += last["lots"]  # several real orders filled in the same moment: one row
                out.pop()
            text = f"passive fill: {q:,} @ {p(px)} ({SOURCES[src]}); {left:,} left"
            ev(ts, "fill", text, price=px, lots=q, passive=True, source=src, left=left)
        elif tag == "act":
            _, _, kind, px, got, rest, ahead, left = r
            saw = ""
            if dec is not None:
                ms = (ts - int(dec[1])) / 1e6
                saw = f" Decided {ms:.1f} ms earlier"
                if kind == "ioc":
                    saw += f", with the far side at {1 - float(dec[10]):.2f} of the touch"
                saw += "."
            if kind == "join" and px:
                why = _why(dec, n_act, n_follow)
                if dec is not None:
                    n_follow = max(n_follow, int(dec[12]))
                if got > 0:
                    text = (
                        f"the book moved before the order arrived: its limit {p(px)} was "
                        f"marketable and took {got:,} lots; {left:,} left"
                    )
                    ev(ts, "cross", text, price=px, lots=got, passive=False, left=left, why="late")
                    took(ts, left, "late")
                if rest:
                    text = f"rest {left:,} @ {p(rest)}, {ahead:,} lots ahead: {reason[why]}.{saw}"
                    ev(ts, "rest", text, price=rest, lots=left, left=left, ahead=ahead, why=why)
            elif kind == "ioc":
                tried = left + got
                res = "missed" if got == 0 else f"filled {got:,}, {left:,} left"
                text = f"cross: {side} {tried:,} @ {p(px)}, fill and kill: {res}.{saw}"
                ev(ts, "cross", text, price=px, lots=got, passive=False, left=left, why="cross")
                took(ts, left, "cross")
            elif kind == "sweep":
                why = "stop" if o.stopped else "limit"
                head = (
                    f"stop: the weighted mid moved {float(dec[11]) if dec else 0.0:.2f} ticks "
                    "against the order"
                    if o.stopped
                    else "the 30 minutes are up"
                )
                text = f"{head}: market order for the {got:,} lots left.{saw}"
                ev(ts, "sweep", text, lots=got, passive=False, left=left, why=why)
                took(ts, left, why)
            taken.clear()
            dec = None
            n_act += 1
    avg = o.cash / o.total
    cost = (avg - micro0) if o.is_buy else (micro0 - avg)
    text = (
        f"done: {o.total:,} lots at an average of {fmt_price(avg, root, fine=True)}, "
        f"{cost:+.3f} ticks against the arrival weighted mid"
    )
    ev(o.t_done, "done", text, lots=o.total, left=0)
    df = pd.DataFrame(out, columns=EVENT_COLS)
    return df.sort_values("t", kind="stable").reset_index(drop=True)


@lru_cache(maxsize=4)
def _next_dir(day: str, symbol: str) -> np.ndarray:
    return next_mid_dir(load_day(day, symbol).recs)


def trace(
    spec: OrderSpec,
    rules: Sequence[str] = ("B0", "B1"),
    *,
    world: str = "RK",
    latency_us: int = 1000,
    levels: int = LEVELS,
) -> Lifetime:
    """Replay one parent order under each of ``rules`` (names in ``ustexec.rules.RULES``) and keep
    everything needed to draw its life. ``world`` = the fill-rule world (``ustexec.rules.WORLDS``)."""
    if spec.day not in dev_days():
        msg = f"{spec.day} is not a development day: the test days are never traced or shown"
        raise ValueError(msg)
    unknown = [n for n in rules if n not in RULES]
    if unknown or not rules:
        msg = f"unknown rules {unknown}; have {sorted(RULES)}"
        raise ValueError(msg)
    root, tick = spec.root, TICK[spec.root]
    pols = [rule(n, root, world) for n in rules]
    recs = load_day(spec.day, spec.symbol).recs
    rec = Recorder(spec.t_arr, tick, levels)
    orders = run(
        recs,
        tick,
        [(spec.t_arr, spec.is_buy, spec.lots)],
        pols,
        latency_ns=latency_us * 1000,
        next_dir=_next_dir(spec.day, spec.symbol) if world == "ADV" else None,
        prorata=PRORATA.get(root, 0.0),  # ZT as the references: --prorata --match kc
        kalgo=root in PRORATA,
        k_conserve=root in PRORATA,
        trace=True,
        observer=rec,
    )
    if not orders or any(not o.started or o.rem > 0 for o in orders):
        msg = f"the order did not finish inside the day file: {spec.describe()}"
        raise RuntimeError(msg)
    return _build(spec, world, pols, orders, rec)


def _build(
    spec: OrderSpec, world: str, pols: list[Policy], orders: list[VOrder], rec: Recorder
) -> Lifetime:
    root, tick = spec.root, TICK[spec.root]
    first = orders[0]
    assert first.tr is not None
    t0 = int(first.tr[0][1])
    t_end = max(o.t_done for o in orders)
    lead = tail_ns(t_end - spec.t_arr) / 1e9
    t_stop = rec.t_stop or t_end + tail_ns(t_end - spec.t_arr)  # 0 if the records ended first
    window = (-lead, (t_stop - t0) / 1e9)

    def clip(a: np.ndarray) -> np.ndarray:
        """Rows from the window's start on; the last row before it is moved to the start."""
        s = (a[:, 0] - t0) / 1e9
        i = max(0, int(np.searchsorted(s, window[0], side="right")) - 1)
        return a[i:]

    tch = clip(rec.touch.array(5))
    s = np.maximum((tch[:, 0] - t0) / 1e9, window[0])
    bq, aq = tch[:, 3].astype(float), tch[:, 4].astype(float)
    tot = np.where(bq + aq > 0, bq + aq, np.nan)
    touch = pd.DataFrame(
        {
            "s": s,
            "bid": tch[:, 1] / tick,
            "ask": tch[:, 2] / tick,
            "bid_q": tch[:, 3],
            "ask_q": tch[:, 4],
            "wmid": (tch[:, 1] * aq + tch[:, 2] * bq) / tot / tick,
        }
    )
    dep = clip(rec.depth.array(3 + 2 * rec.levels))
    n = rec.levels
    out: list[RuleTrace] = []
    for pol, o, ser in zip(pols, orders, rec.state, strict=True):
        ev = _events(o, root, o.micro0)
        ev.insert(1, "s", (ev["t"] - t0) / 1e9)
        st = ser.array(6)
        rest = np.where(st[:, 1] > 0, st[:, 1] / tick, np.nan)
        state = pd.DataFrame(
            {
                "s": (st[:, 0] - t0) / 1e9,
                "rest": rest,
                "ahead": st[:, 2],
                "left": st[:, 3],
                "level": st[:, 4],
                "far_share": 1 - st[:, 5] / 10_000,
            }
        )
        avg = o.cash / o.total
        cost = (avg - o.micro0) if o.is_buy else (o.micro0 - avg)
        out.append(RuleTrace(pol.name, pol, o, ev, state, cost, avg, (o.t_done - t0) / 1e9))
    return Lifetime(
        spec=spec,
        world=world,
        t0=t0,
        micro0=first.micro0,
        window=window,
        touch=touch,
        depth_s=np.maximum((dep[:, 0] - t0) / 1e9, window[0]),
        depth_bid=dep[:, 1] // tick,
        depth_ask=dep[:, 2] // tick,
        depth_bq=dep[:, 3 : 3 + n],
        depth_aq=dep[:, 3 + n : 3 + 2 * n],
        rules=out,
    )


def hunt(
    want: Callable[[Lifetime], bool],
    *,
    tries: int = 25,
    seed: int | None = None,
    rules: Sequence[str] = ("B0", "B1"),
    world: str = "RK",
    **order_kw: Any,
) -> Lifetime | None:
    """Draw random orders until ``want(lifetime)`` is true (at most ``tries``); None if none is.
    For example ``want=lambda lt: lt.rule("B0").order.n_ioc > 0`` finds an order that B0 crossed."""
    rng = random.Random(seed)
    for _ in range(tries):
        lt = trace(random_order(rng.randrange(2**31), **order_kw), rules, world=world)
        if want(lt):
            return lt
    return None
