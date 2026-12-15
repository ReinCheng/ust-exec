"""Every lever of the execution rule replayed on the same orders, cell by cell (development days).

A cell is one order size in one fill world. Every rule of a family is replayed on the same
arrivals (one buy and one sell every ``every`` minutes per contract, 08:00-14:56 New York), so any
two rules can be compared order by order, and a rule that is chosen at arrival from what is known
at arrival (size, time allowed, contract, state of the book) can be scored by picking complete
replays. Configuration: the frozen one of the 2026-12-14 hold read (exchange clock, 1 ms, timer
on, exact wake-ups, aggressor fill records skipped).

A rule is named ``<rule>@<seconds allowed>``; what is left at the deadline is swept.
Table columns: cost (ticks per lot against the arrival weighted mid), minus B1 and minus B0 on the
same orders with a 95% interval from resampling whole days, days on which the rule is cheaper than
B1, cut (1 - cost / B0's cost), share of orders 2 ticks or worse, 99th percentile, mean of the
worst 5% of orders (w5%), standard deviation, median / mean / 90th percentile of the seconds to
finish, share of orders swept at the deadline, share of lots taken from the other side.

Family ``small`` (1k to 5k DV01):
- B0, B1 at 10 s to 30 min;
- TL: B1 that crosses by time left (no cross while more than 45 s are left, B0's threshold from
  45 s, B0's minus 0.1 from 20 s: the rule registered in PREREG_TIME_LEFT_2026-12-13.md); TL3 adds
  B0's minus 0.2 in the last 5 s;
- mkt: cross at once;
- when the market moves against the order (30 min allowed): S1, S2, S3, S5, Sinf: B1 with its
  stop at 1, 2, 3, 5 ticks of adverse move of the weighted mid, or none; CH1, CH2, CH3: one
  rescue cross once the touch has moved away 1, 2, 3 times with no passive fill (CH2i: only
  while the book does not lean toward the order); SW1, SW2, SW3: from the 1st, 2nd, 3rd move
  away the order uses B0's imbalance cross;
- F30 to F300: wait up to 30 to 300 s for a level that has just formed, then B1 (fresh level).

Family ``large`` (10k to 50k DV01), 5 and 30 minutes allowed:
- B0, B1 (the whole order shown), TL;
- C5, C10: B1 showing at most 5k or 10k DV01 at a time; Q50, Q100: at most half of, or all of,
  the touch size at each join; AD: the adaptive display of the first wave;
- B0C10: B0 with the 10k cap; C10TL: the cap with the time-left cross; C10F: the cap after a
  fresh-level entry;
- C5a, C10a: the caps under the price stress (the hidden size must first absorb the flow that a
  fully shown order would have met at the first slice's price).

Family ``large2`` (second round): C2 and C20 (2.5k and 20k caps), B0C5 and B0C20, C10B (the
10k cap that does not join a level about to break: one tick behind it for up to 5 s when our side
holds a tenth of the touch or less), C10S2/S3/S5/Sinf (the 10k cap with its stop at 2, 3, 5 ticks
or none), pace at 5 and 15 minutes (C10P, C5P: the child grows when the order is behind a schedule
that ends a minute, or three, before the deadline; with TL: plus the time-left cross), and 15 and
60 minutes allowed.

Family ``large3`` (the 10k cap when the market moves against the order): C10SW1/2/3 (from the
1st, 2nd, 3rd move of the touch away from the order: show everything and use B0's imbalance
cross), C10SH2 (from the 2nd: show everything, still never cross), C10CH2/3 (one rescue cross
after 2 or 3 moves away with no passive fill).

Family ``reload`` (after a child has filled whole): C10R5 ... C10R20s and C5R5 ... C5R5s decide
the next child 5 ms, 50 ms, 500 ms, 5 s or 20 s later instead of at once (``Policy.reload_ms``):
the short waits price it on the book as it stands after the trades that filled the last one, the
long ones also slow the order down.

Family ``urgent`` (10k and more, 30 to 120 s allowed): B0, B1, TL3, the cap (10k from 25k up, 5k
below), the cap with TL3, B0 with the cap, the cap with pace (done by three quarters of the time
allowed, 10 s turns), and crossing at once.

Family ``mid`` (5k and 10k): clips of 1k, 2.5k (and 5k for 10k) at 5 and 30 minutes.

Family ``share`` (the clip as a share of the touch instead of a DV01 size): Q3, Q5, Q10 show 3, 5
or 10% of the size of the touch at each join; T3, T5, T10 show the same share of the contract's
median touch size (a fixed number of lots per contract, scripts/touch_liquidity.py).

Family ``pace`` (the 5k clip with 2, 5 and 15 minutes allowed): P<share>t<turn> = the clip grows
when the order is behind a straight schedule that ends at 60, 80 or 95% of the time allowed, one
turn of the schedule being 10, 20 or 40 s, with the three-stage time-left cross (R5: the next
child is decided 5 ms after the last one filled, on the book as it stands after the trades that
filled it); C5 and C5TL3 are the same clip with no pace, C5R5TL3 with the 5 ms wait only.

Family ``final``: B0, B1, the complete rule B2 and, for orders above 15k, the cautious mode B0C
(ustexec.rules), at 30 s to 30 min; at 2, 5 and 30 min also B2l, B2v, B0Cl, B0Cv = the same rules
with traded volume conserved (``Policy.conserve`` 1 and 2, see ``cons``), and B2w, B2wv = B2 that
decides the next clip 5 ms after the last one filled (a variant, not the rule).
Family ``lite``: B0, B1, C5, C10, B0C10 and C10TL of the large family, for the other fill worlds.
Family ``tiny``: B0, B1 and TL3 with 1, 2 and 5 seconds allowed, and crossing at once.
Family ``stress``: B0, B1, C5, C10 and B0C10 at 30 minutes, each also with half of every print
that would fill it (h), with cancels ahead not moving it up (n), and, for the capped ones, with
the absorb stress (a).

Family ``cons`` (the volume-conserving stress, after three reviews on 2026-12-14): a print that
fills our child did not fill the real orders it filled in history; those "displaced" lots stay in
the book, ahead of the parent's later children (``Policy.conserve``). Suffix l: the later children
join the real touch and wait there for the displaced lots too; v: they join the price at which
displaced lots still stand while it is inside the real spread (the level has not broken yet);
v10, v60: the owners of the displaced lots cancel with a half-life of 10 or 60 s; x: a child that
would arrive as a taker gets nothing and is decided again. B0v and B1v show that a rule with one
child is not touched by the stress. Family ``consl``: the main rules of ``cons`` only.

Family ``check`` (is the benchmark handicapped?): B0x and B0C10x = the imbalance without our own
size; B0f, B1f = an order left alone above its side follows the market down after 200 ms; B0L =
B0 crossing with a limit and re-joining at once; suffix d = the real order that filled us by
arriving at our price is debited (the "full" world does not do it by itself). Family ``checkv``:
the follow step (B0f, B1f, and the 5k clip with it, C5f) as replayed and with traded volume
conserved (v: level holding, l: lag), 30 minutes.

Worlds: RK (central), R0 (aggressor remainders only), full (every order that arrives at our lone
price trades with us: the kind world for an order left alone at its price), PR (prints only: no
trade-through credit and no arrival credit at all unless first in line; the strict world of
large_cap_dev.py).

  run    <folder> <size_k> <world> <family> [every_min=1]
         [contracts=ZN,ZF,ZB,UB] [latency_us=1000] [arrivals=time]
         arrivals: ``time`` = a buy and a sell at a uniform time inside every ``every_min`` slot
         (all results before 2026-12-15); ``trade`` / ``move`` = on ticks (scripts/ticks.py):
         every trade event, or every change of the mid, inside the same 08:00-14:56 window is
         equally likely and the pair arrives just after it, as many pairs per contract over the
         days as the clock gives; ``trade10`` / ``move10`` = the same ticks plus a uniform
         0-10 s delay (activity-weighted, not synchronised with the tick)
  table    <orders.parquet> [contract]
  sources  <orders.parquet>
  ladder   <folder> <world> <allowed_s> <rule,rule,...>   one line per order size and rule
  matrix   <folder> <family prefix> <size_k> <allowed_s> <rule,rule,...>   one block per world
  prereg   <folder> dev|fresh [arrivals=time|move|move10]
           the final family (B0, B1, B2) in the registered cells; ``fresh``
           reads the sessions listed in runs/fresh_days.txt (all after 2026-12-11): once, and only
           after the registration file exists. The 13 test days of November 23 to December 11
           have been read four times and are refused.
  look     <folder> <size_k> <world> [arrivals=time|move] [contracts]
           the final family on the look days (LOOK_DAYS: sessions shown before the registered
           read at the owner's request, never part of it), as often as wanted
  verdict  <folder>             the registered statistics of every final cell in a folder
  trials   <date> <folder>...   ledger rows for research/trials.csv, one per cell and rule (csv)
  relabel  <final cell>...      bring a final cell replayed before 2026-12-14 15:00 to the final
                                definition of B2 and B0C (see ``relabel``)
"""

from __future__ import annotations

import dataclasses
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patience import NOX, ROOTS, STRICT
from replay_b0 import arrivals
from ticks import MODES as TICK_MODES
from ticks import REGISTERED_TICK_MODE, REPORTED_TICK_MODE, arrivals_on_ticks, keep_rate

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import (
    B0C_CLIP_K,
    B2_RELOAD_MS,
    B2_WHOLE,
    PRORATA,
    TICK,
    b0c,
    b2,
    rule,
)
from ustexec.sim import Policy, run

SMALL_S = (10, 30, 60, 120, 300, 1800)
LARGE_S = (300, 1800)
FINAL_S = (30, 60, 120, 300, 900, 1800)
STRESS_S = (120, 300, 1800)  # times allowed at which the final rules are also replayed stressed
PREREG_FILE = "research/PREREG_STRATEGY_2026-12-14.md"
LAST_USED_DAY = "20261211"  # the last session any study has read: fresh data starts after it
# Sessions after LAST_USED_DAY shown at the owner's request before the registered read; never part
# of a registered read (Amendment 1 of the registration, 2026-12-14).
LOOK_DAYS = ("20261214",)
# (size in USD 1,000 of DV01, fill world) of the registered read; the first cell is the primary one
PREREG_CELLS = (
    (50.0, "RK"),
    (25.0, "RK"),
    (10.0, "RK"),
    (50.0, "R0"),
    (50.0, "full"),
    (50.0, "PR"),
)
KEY = ["root", "day", "t_arr", "is_buy"]
SOURCES = ("same", "through", "crossadd", "resid", "prorata", "aggr", "bookout")
# median size of the touch in lots, development days 08:00-15:00 NY (scripts/touch_liquidity.py)
TOUCH_LOTS = {"ZT": 1512, "ZF": 920, "ZN": 1687, "ZB": 584, "UB": 429}
Job = tuple[str, str, float, str, str, int, int, bool, str, float]
ARRIVALS = ("time", *TICK_MODES)


def policies(root: str, world: str, family: str, size_k: float = 0.0) -> list[Policy]:
    kw: dict[str, float] = {**STRICT, **NOX} if world == "PR" else {}
    base_world = "full" if world == "PR" else world
    b0 = dataclasses.replace(rule("B0", root, base_world), timer=True, **kw)  # type: ignore[arg-type]
    b1 = dataclasses.replace(rule("B1", root, base_world), timer=True, **kw)  # type: ignore[arg-type]
    th = b0.theta
    tl = ((45.0, 0.0, th), (20.0, 0.0, th - 0.1))
    tl3 = (*tl, (5.0, 0.0, th - 0.2))
    out: list[Policy] = []

    def add(base: Policy, name: str, allowed_s: int, **changes: object) -> None:
        out.append(
            dataclasses.replace(
                base,
                name=f"{name}@{allowed_s}",
                horizon_s=float(allowed_s),
                **changes,  # type: ignore[arg-type]
            )
        )

    if family == "small":
        for d in SMALL_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "TL", d, cross_stages=tl)
            if d <= 120:
                add(b1, "TL3", d, cross_stages=tl3)
        add(b1, "mkt", 1800, theta=0.0)
        for s in (1.0, 2.0, 3.0, 5.0, float("inf")):
            add(b1, f"S{s:g}", 1800, stop_ticks=s)
        for n in (1, 2, 3):
            add(b1, f"CH{n}", 1800, chase_moves=n, chase_theta=0.0)
            add(b1, f"SW{n}", 1800, switch_moves=n, switch_theta=th)
        add(b1, "CH2i", 1800, chase_moves=2, chase_theta=0.5)
        for w in (30, 60, 120, 300):
            add(b1, f"F{w}", 1800, fresh_wait_s=float(w))
        add(b1, "F30", 120, fresh_wait_s=30.0)
        add(b1, "F30", 300, fresh_wait_s=30.0)
        add(b1, "F60", 300, fresh_wait_s=60.0)
    elif family == "large":
        c5, c10 = lots_for(root, 5), lots_for(root, 10)
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "TL", d, cross_stages=tl)
            add(b1, "C5", d, slice_lots=c5)
            add(b1, "C10", d, slice_lots=c10)
            add(b1, "Q50", d, slice_frac=0.5)
            add(b1, "Q100", d, slice_frac=1.0)
            add(b1, "AD", d, adaptive_display=True)
            add(b0, "B0C10", d, slice_lots=c10)
            add(b1, "C10TL", d, slice_lots=c10, cross_stages=tl)
            add(b1, "C5a", d, slice_lots=c5, absorb=True)
            add(b1, "C10a", d, slice_lots=c10, absorb=True)
        add(b1, "C10F", 1800, slice_lots=c10, fresh_wait_s=300.0)
        add(b1, "F300", 1800, fresh_wait_s=300.0)
    elif family == "tiny":  # almost no time: is resting worth it at all?
        for d in (1, 2, 5):
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "TL3", d, cross_stages=tl3)
        add(b1, "mkt", 1, theta=0.0)
    elif family == "large2":  # second round: clip sizes, pace, a dying level, stops, deadlines
        c2, c5, c10, c20 = (lots_for(root, k) for k in (2.5, 5, 10, 20))
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C10", d, slice_lots=c10)
            add(b1, "C2", d, slice_lots=c2)
            add(b1, "C20", d, slice_lots=c20)
            add(b0, "B0C5", d, slice_lots=c5)
            add(b0, "B0C20", d, slice_lots=c20)
            # do not join a level that is about to break: rest one tick behind it for up to 5 s
            add(b1, "C10B", d, slice_lots=c10, behind_imb=0.1, behind_max_s=5.0)
        for s in (2.0, 3.0, 5.0, float("inf")):
            add(b1, f"C10S{s:g}", 1800, slice_lots=c10, stop_ticks=s)
        add(b1, "C5", 300, slice_lots=c5)
        add(b1, "C10TL", 300, slice_lots=c10, cross_stages=tl)
        add(b1, "C20TL", 300, slice_lots=c20, cross_stages=tl)
        # pace: aim to be done 60 s before the deadline, one turn = 30 s
        add(b1, "C10P", 300, slice_lots=c10, pace_s=240.0)
        add(b1, "C5P", 300, slice_lots=c5, pace_s=240.0)
        add(b1, "C10PTL", 300, slice_lots=c10, pace_s=240.0, cross_stages=tl)
        add(b1, "C5PTL", 300, slice_lots=c5, pace_s=240.0, cross_stages=tl)
        for d in (900,):
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C2", d, slice_lots=c2)
            add(b1, "C5", d, slice_lots=c5)
            add(b1, "C10", d, slice_lots=c10)
            add(b0, "B0C10", d, slice_lots=c10)
            add(b1, "C5PTL", d, slice_lots=c5, pace_s=720.0, cross_stages=tl)
            add(b1, "C2PTL", d, slice_lots=c2, pace_s=720.0, cross_stages=tl)
        add(b0, "B0", 3600)
        add(b1, "B1", 3600)
        add(b1, "C2", 3600, slice_lots=c2)
        add(b1, "C5", 3600, slice_lots=c5)
    elif family == "large3":  # a capped order when the market moves against it
        c10 = lots_for(root, 10)
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C10", d, slice_lots=c10)
            add(b0, "B0C10", d, slice_lots=c10)
            for n in (1, 2, 3):  # from the n-th move away: show everything, B0's imbalance cross
                add(b1, f"C10SW{n}", d, slice_lots=c10, switch_moves=n, switch_theta=th)
            # from the 2nd move away: show everything, still never cross
            add(b1, "C10SH2", d, slice_lots=c10, switch_moves=2, switch_theta=1.01)
            for n in (2, 3):  # one rescue cross after n moves away with no passive fill
                add(b1, f"C10CH{n}", d, slice_lots=c10, chase_moves=n, chase_theta=0.0)
    elif family == "reload":  # when and how fast the next child follows one that has filled
        c5, c10 = lots_for(root, 5), lots_for(root, 10)
        waits = (("R5", 5.0), ("R50", 50.0), ("R500", 500.0), ("R5s", 5_000.0), ("R20s", 20_000.0))
        add(b0, "B0", 1800)
        add(b1, "B1", 1800)
        add(b1, "C10", 1800, slice_lots=c10)
        add(b1, "C5", 1800, slice_lots=c5)
        for tag, ms in waits:
            add(b1, f"C10{tag}", 1800, slice_lots=c10, reload_ms=ms)
            if ms <= 5_000.0:
                add(b1, f"C5{tag}", 1800, slice_lots=c5, reload_ms=ms)
        add(b0, "B0", 300)
        add(b1, "B1", 300)
        add(b1, "C10", 300, slice_lots=c10)
        add(b1, "C10TL", 300, slice_lots=c10, cross_stages=tl)
        add(b1, "C10R50", 300, slice_lots=c10, reload_ms=50.0)
        add(b1, "C10R50TL", 300, slice_lots=c10, reload_ms=50.0, cross_stages=tl)
        add(b1, "C5R50TL", 300, slice_lots=c5, reload_ms=50.0, cross_stages=tl)
    elif family == "urgent":  # 10k and more with two minutes or less
        cap_k = 10 if size_k >= 25 else 5
        cap = lots_for(root, cap_k)
        cn = f"C{cap_k}"
        for d in (30, 60, 120):
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "TL3", d, cross_stages=tl3)
            add(b1, cn, d, slice_lots=cap)
            add(b1, cn + "TL3", d, slice_lots=cap, cross_stages=tl3)
            add(b0, "B0" + cn, d, slice_lots=cap)
            # pace: done by three quarters of the time allowed, one turn = 10 s
            add(b1, cn + "P", d, slice_lots=cap, pace_s=0.75 * d, pace_turn_s=10.0)
            add(
                b1,
                cn + "PTL3",
                d,
                slice_lots=cap,
                pace_s=0.75 * d,
                pace_turn_s=10.0,
                cross_stages=tl3,
            )
        add(b1, "mkt", 30, theta=0.0)
    elif family == "mid":  # 5k and 10k: does a clip of 1k or 2.5k pay?
        c1, c2, c5 = lots_for(root, 1), lots_for(root, 2.5), lots_for(root, 5)
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C1", d, slice_lots=c1)
            add(b1, "C2", d, slice_lots=c2)
            if size_k > 5:
                add(b1, "C5", d, slice_lots=c5)
        add(b1, "TL", 300, cross_stages=tl)
        add(b1, "C2TL", 300, slice_lots=c2, cross_stages=tl)
        add(b1, "C2R50", 1800, slice_lots=c2, reload_ms=50.0)
        add(b1, "F300", 1800, fresh_wait_s=300.0)
    elif family == "share":  # the clip as a share of the touch instead of a DV01 size
        c5, c10 = lots_for(root, 5), lots_for(root, 10)
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C5", d, slice_lots=c5)
            add(b1, "C10", d, slice_lots=c10)
            for pct in (3, 5, 10):
                add(b1, f"Q{pct}", d, slice_frac=pct / 100)  # of the touch at each join
                fixed = max(1, round(pct / 100 * TOUCH_LOTS[root]))  # of the median touch
                add(b1, f"T{pct}", d, slice_lots=fixed)
    elif family == "pace":  # the 5k clip behind schedule: when to be done, and how long a turn is
        c5 = lots_for(root, 5)
        for d in (120, 300, 900):
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C5", d, slice_lots=c5)
            add(b1, "C5TL3", d, slice_lots=c5, cross_stages=tl3)
            add(b1, "C5R5TL3", d, slice_lots=c5, reload_ms=5.0, cross_stages=tl3)
            for share in (0.6, 0.8, 0.95):
                for turn in (10, 20, 40):
                    for tag, ms in (("", 0.0), ("R5", 5.0)):
                        if ms and not (share == 0.8 or turn == 20):
                            continue
                        add(
                            b1,
                            f"P{round(100 * share)}t{turn}{tag}",
                            d,
                            slice_lots=c5,
                            pace_s=share * d,
                            pace_turn_s=float(turn),
                            reload_ms=ms,
                            cross_stages=tl3,
                        )
    elif family == "final":  # the complete rule and the cautious mode, by time allowed
        lots = lots_for(root, size_k)
        capped = lots > B2_WHOLE * lots_for(root, B0C_CLIP_K)
        for d in FINAL_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            rule2 = b2(root, lots, d, base_world)
            add(rule2, "B2", d, **kw)
            if capped:
                add(b0c(root, lots, d, base_world), "B0C", d, **kw)
            if d not in STRESS_S or root in PRORATA:
                continue
            clipped = rule2.slice_lots > 0
            if clipped:  # the variant that waits 5 ms before it decides the next clip
                wait = {"reload_ms": B2_RELOAD_MS}
                add(b2(root, lots, d, base_world), "B2w", d, **wait, **kw)
                add(b2(root, lots, d, base_world), "B2wv", d, conserve=2, **wait, **kw)
            for tag, mode in (("l", 1), ("v", 2)):  # traded volume conserved: lag, hold
                if clipped:
                    add(b2(root, lots, d, base_world), "B2" + tag, d, conserve=mode, **kw)
                if capped:
                    add(b0c(root, lots, d, base_world), "B0C" + tag, d, conserve=mode, **kw)
    elif family in ("cons", "consl"):  # traded volume conserved: displaced lots stay in the book
        caps = {"C5": lots_for(root, 5), "C10": lots_for(root, 10), "C20": lots_for(root, 20)}
        c5, c10 = caps["C5"], caps["C10"]
        if family == "consl":  # the main rules only, for the other sizes and fill worlds
            del caps["C20"]
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b0, "B0v", d, conserve=2)
            add(b1, "B1v", d, conserve=2)
            for name, lots in caps.items():
                add(b1, name, d, slice_lots=lots)
                add(b1, name + "l", d, slice_lots=lots, conserve=1)
                add(b1, name + "v", d, slice_lots=lots, conserve=2)
            add(b0, "B0C10", d, slice_lots=c10)
            add(b0, "B0C10l", d, slice_lots=c10, conserve=1)
            add(b0, "B0C10v", d, slice_lots=c10, conserve=2)
            add(b1, "C5R5", d, slice_lots=c5, reload_ms=5.0)
            add(b1, "C5R5l", d, slice_lots=c5, reload_ms=5.0, conserve=1)
            add(b1, "C5R5v", d, slice_lots=c5, reload_ms=5.0, conserve=2)
            if family == "consl":
                continue
            for half in (10, 60):  # the owners of the displaced lots cancel with this half-life
                add(b1, f"C5v{half}", d, slice_lots=c5, conserve=2, conserve_half_s=float(half))
                add(b1, f"C10v{half}", d, slice_lots=c10, conserve=2, conserve_half_s=float(half))
            # a child that would arrive as a taker gets nothing
            add(b1, "C5x", d, slice_lots=c5, no_take_join=True)
            add(b1, "C5R5x", d, slice_lots=c5, reload_ms=5.0, no_take_join=True)
            add(b1, "C5vx", d, slice_lots=c5, conserve=2, no_take_join=True)
            add(b1, "C5R5vx", d, slice_lots=c5, reload_ms=5.0, conserve=2, no_take_join=True)
        if family == "cons":
            add(b1, "C2", 1800, slice_lots=lots_for(root, 2.5))
            add(b1, "C2v", 1800, slice_lots=lots_for(root, 2.5), conserve=2)
    elif family == "check":  # is the benchmark handicapped, is liquidity used twice?
        c5, c10 = lots_for(root, 5), lots_for(root, 10)
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C5", d, slice_lots=c5)
            add(b0, "B0C10", d, slice_lots=c10)
            add(b0, "B0x", d, include_own=False)  # the imbalance without our own size
            add(b0, "B0C10x", d, slice_lots=c10, include_own=False)
            # an order left alone at a price better than its side follows the market after 200 ms
            add(b0, "B0f", d, follow_ms=200.0, follow_alone=True)
            add(b1, "B1f", d, follow_ms=200.0, follow_alone=True)
            add(b0, "B0L", d, limit_far=True, fast_rejoin=True)  # limit cross, re-join at once
            add(b0, "B0d", d, debit_adds=True)
            add(b1, "B1d", d, debit_adds=True)
            add(b1, "C5d", d, slice_lots=c5, debit_adds=True)
            add(b0, "B0C10d", d, slice_lots=c10, debit_adds=True)
    elif family == "checkv":  # the follow step, as replayed and with traded volume conserved
        c5 = lots_for(root, 5)
        add(b0, "B0", 1800)
        add(b1, "B1", 1800)
        add(b1, "C5", 1800, slice_lots=c5)
        add(b1, "C5v", 1800, slice_lots=c5, conserve=2)
        for base, name in ((b0, "B0f"), (b1, "B1f")):
            add(base, name, 1800, follow_ms=200.0, follow_alone=True)
            add(base, name + "v", 1800, follow_ms=200.0, follow_alone=True, conserve=2)
            add(base, name + "l", 1800, follow_ms=200.0, follow_alone=True, conserve=1)
        add(b1, "C5f", 1800, slice_lots=c5, follow_ms=200.0, follow_alone=True)
        add(b1, "C5fv", 1800, slice_lots=c5, follow_ms=200.0, follow_alone=True, conserve=2)
    elif family == "stress":  # the main large-order rules when the fill model is made harsher
        c5, c10 = lots_for(root, 5), lots_for(root, 10)
        base: list[tuple[Policy, str, dict[str, object]]] = [
            (b0, "B0", {}),
            (b1, "B1", {}),
            (b1, "C5", {"slice_lots": c5}),
            (b1, "C10", {"slice_lots": c10}),
            (b0, "B0C10", {"slice_lots": c10}),
        ]
        for pol, name, kw in base:
            add(pol, name, 1800, **kw)
            add(pol, name + "h", 1800, fill_haircut=0.5, **kw)  # half of every print that is ours
            add(pol, name + "n", 1800, cancel_advances=False, **kw)  # cancels do not move us up
            if kw:
                add(pol, name + "a", 1800, absorb=True, **kw)  # hidden size absorbs first
    elif family == "lite":  # the main large-order rules only, for the other fill worlds
        c5, c10 = lots_for(root, 5), lots_for(root, 10)
        for d in LARGE_S:
            add(b0, "B0", d)
            add(b1, "B1", d)
            add(b1, "C5", d, slice_lots=c5)
            add(b1, "C10", d, slice_lots=c10)
            add(b0, "B0C10", d, slice_lots=c10)
            add(b1, "C10TL", d, slice_lots=c10, cross_stages=tl)
    else:
        raise ValueError(
            "family must be small, tiny, mid, large, large2, large3, reload, urgent, share, pace, "
            f"cons, consl, check, checkv, final, stress or lite, not {family}"
        )
    return out


def one(job: Job) -> pd.DataFrame:
    day, root, size_k, world, family, every, lat_us, registered, arr, rate = job
    if day not in dev_days() and not (registered and day > LAST_USED_DAY):
        raise ValueError("development days, or registered fresh sessions, only")
    if registered and arr not in ("time", REGISTERED_TICK_MODE, REPORTED_TICK_MODE):
        msg = f"the registered reads draw arrivals on the clock or on {REGISTERED_TICK_MODE} ticks"
        raise ValueError(msg)
    recs = load_day(day, f"{root}.v.0").recs
    lots = lots_for(root, size_k)
    orders = run(
        recs,
        TICK[root],
        arrivals(day, root, every, 2, [lots], 60.0 * every)
        if arr == "time"
        else arrivals_on_ticks(day, root, arr, rate, [lots]),
        policies(root, world, family, size_k),
        latency_ns=lat_us * 1000,
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
        # ZT matches by CME's K algorithm (TOP, 40% FIFO, 60% pro rata, levelling): the model of
        # research/beat_b1/zt_prorata.md, with the orders ahead keeping what they get with us in
        prorata=PRORATA.get(root, 0.0),
        kalgo=root in PRORATA,
        k_conserve=root in PRORATA,
    )
    rows = [
        {
            "root": root,
            "day": day,
            "t_arr": o.t_arr,
            "is_buy": o.is_buy,
            "rule": o.policy.name,
            # an order that did not finish (the book died first) has no cost: it stays in the
            # file, and ``wide`` counts it before it drops the pair for every rule
            "cost_ticks": (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0)
            if o.started and o.rem <= 0
            else float("nan"),
            "dur_s": (o.t_done - o.t_arr) / 1e9 if o.started and o.rem <= 0 else float("nan"),
            "stopped": o.stopped,
            "timed_out": o.timed_out,
            "n_join": o.n_join,
            "n_ioc": o.n_ioc,
            "n_moves": o.n_moves,
            **{f"lots_{k}": o.src.get(k, 0) for k in SOURCES},
            "lots": o.total,
            "ahead0": o.ahead0,
            "level0": o.level0,
            # lots traded a second time with a real order whose debit a modify had released
            "lots_reuse": o.reuse,
            "arr": arr,
        }
        for o in orders
    ]
    return pd.DataFrame(rows)


def replay(
    folder: Path,
    size_k: float,
    world: str,
    family: str,
    every: int,
    roots: list[str],
    lat_us: int = 1000,
    days: list[str] | None = None,
    arr: str = "time",
) -> None:
    """One cell. ``days`` is given by ``prereg`` only (a registered read of the test days)."""
    if arr not in ARRIVALS:
        raise SystemExit(f"arrivals must be one of {ARRIVALS}")
    folder.mkdir(parents=True, exist_ok=True)
    run_days = days if days is not None else dev_days()
    rates = {r: 0.0 for r in roots}
    if arr != "time":  # as many pairs per contract over the run's days as the clock gives
        for r in roots:
            n_slots = len(arrivals(run_days[0], r, every, 2, [1], 60.0 * every)) // 2
            rates[r] = keep_rate(run_days, r, arr, n_slots)
            print(f"{r}: keep each {arr} tick with p = {rates[r]:.5f}", flush=True)
    jobs: list[Job] = [
        (d, r, size_k, world, family, every, lat_us, days is not None, arr, rates[r])
        for d in run_days
        for r in roots
    ]
    parts = []
    with ProcessPoolExecutor(12) as ex:
        for job, res in zip(jobs, ex.map(one, jobs), strict=True):
            parts.append(res)
            print(job[0], job[1], len(res), "rows", flush=True)
    out = pd.concat(parts, ignore_index=True)
    out["rule"] = out["rule"].astype("category")
    tag = "" if tuple(roots) == tuple(ROOTS) else "_" + "".join(roots)
    tag += "" if lat_us == 1000 else f"_lat{lat_us}"
    out.to_parquet(folder / f"{family}_{world}_{size_k:g}k{tag}.parquet")


def prereg(folder: Path, which: str, arr: str = "time") -> None:
    """The final family in the registered cells: on the development days (``dev``, as often as
    wanted) or on fresh sessions (``fresh``: once, after the registration file exists). The 13
    test days of 2026-11-23 to 2026-12-11 are closed: they have been read four times. ``arr``:
    the clock (registered 2026-12-14) or the registered tick mode (amendment of 2026-12-14); each
    read has its own folder."""
    if arr not in ("time", REGISTERED_TICK_MODE, REPORTED_TICK_MODE):
        raise SystemExit(
            f"registered arrivals: time, {REGISTERED_TICK_MODE} or {REPORTED_TICK_MODE}"
        )
    if which == "dev":
        days = dev_days()
    elif which == "fresh":
        if not (REPO / PREREG_FILE).is_file():
            raise SystemExit(f"{PREREG_FILE} is missing: register before the read")
        if any(folder.glob("*.parquet")):
            raise SystemExit(f"{folder} already holds a read: one read only")
        listed = REPO / "runs" / "fresh_days.txt"
        if not listed.is_file():
            raise SystemExit("runs/fresh_days.txt is missing: it lists the sessions of the read")
        days = listed.read_text().split()
        if not days or min(days) <= LAST_USED_DAY:
            raise SystemExit(f"fresh sessions only: every day must be after {LAST_USED_DAY}")
        if set(days) & set(LOOK_DAYS):
            raise SystemExit(f"look days are not part of the registered read: {LOOK_DAYS}")
    else:
        raise SystemExit("prereg <folder> dev|fresh")
    for size_k, world in PREREG_CELLS:
        replay(folder, size_k, world, "final", 2, list(ROOTS), 1000, days, arr)


def sign_p_weighted(d: pd.Series) -> float:
    """As ``sign_p``, but for the order-weighted mean that ``boot`` and the point estimate use: each
    day's sum is flipped and the statistic is the flipped total over all orders (Amendment 3: the
    tick reads, where busy days carry more orders). Equals ``sign_p`` when days are equal in size."""
    g = d.groupby(level="day")
    tot, n = g.sum().to_numpy(), float(g.count().sum())
    k = len(tot)
    if k > 20:
        raise ValueError("exact sign-flip test: at most 20 days")
    signs = 1.0 - 2.0 * ((np.arange(1 << k)[:, None] >> np.arange(k)) & 1)
    obs = tot.sum() / n
    return float(((signs * tot).sum(axis=1) / n <= obs + 1e-15).mean())


def sign_p(d: pd.Series) -> float:
    """One-sided exact sign-flip p-value by day for "the mean of ``d`` is below zero": the share
    of the 2^days assignments of a sign to each day's mean that give a mean at or below the one
    observed. The day is the unit, as in the intervals."""
    by = d.groupby(level="day").mean().to_numpy()
    n = len(by)
    if n > 20:
        raise ValueError("exact sign-flip test: at most 20 days")
    signs = 1.0 - 2.0 * ((np.arange(1 << n)[:, None] >> np.arange(n)) & 1)
    return float(((signs * by).mean(axis=1) <= by.mean() + 1e-15).mean())


# The registered hypotheses of research/PREREG_STRATEGY_2026-12-14.md: (name, cell, rule, base,
# seconds allowed, minimum meaningful effect in ticks a lot). Each says "rule costs less than base
# on the same orders, with traded volume conserved (level holding), central fill world".
HYPOTHESES = (
    ("H1", "final_RK_50k", "B2v", "B0", 1800, -0.015),
    ("H2", "final_RK_25k", "B2v", "B0", 1800, -0.0075),
    ("H3", "final_RK_10k", "B2v", "B0", 1800, -0.0025),
)


def registered(folder: Path) -> None:
    """The three registered hypotheses with their pass conditions: the 95% day-bootstrap interval
    of the paired difference below zero, the exact one-sided sign-flip p by day below 0.05 after
    Holm's adjustment over the three, and the mean below the minimum meaningful effect."""
    rows = []
    for name, cell, rule_, base, allowed, mme in HYPOTHESES:
        path = folder / f"{cell}.parquet"
        if not path.is_file():
            rows.append((name, cell, rule_, base, allowed, mme, None))
            continue
        w = wide(path)
        d = w[f"{rule_}@{allowed}"] - w[f"{base}@{allowed}"]
        lo, hi = boot(d)
        # tick reads (cells with an arrivals column other than the clock): order-weighted sign flip
        weighted = (
            "arr" in pq.read_schema(path).names
            and str(pd.read_parquet(path, columns=["arr"])["arr"].iloc[0]) != "time"
        )
        pv = sign_p_weighted(d) if weighted else sign_p(d)
        rows.append((name, cell, rule_, base, allowed, mme, (float(d.mean()), lo, hi, pv)))
    ps = sorted((r[6][3], i) for i, r in enumerate(rows) if r[6] is not None)
    holm: dict[int, float] = {}
    running = 0.0
    for k, (pv, i) in enumerate(ps):
        running = max(running, min(1.0, (len(ps) - k) * pv))
        holm[i] = running
    print("registered hypotheses (research/PREREG_STRATEGY_2026-12-14.md)")
    for i, (name, cell, rule_, base, allowed, mme, res) in enumerate(rows):
        if res is None:
            print(f"  {name} {cell}: missing")
            continue
        m, lo, hi, pv = res
        ok = hi < 0 and holm[i] < 0.05 and m < mme
        print(
            f"  {name} {cell} {rule_} - {base} at {allowed} s: {m:+.4f} [{lo:+.4f}, {hi:+.4f}], "
            f"p {pv:.5f}, Holm {holm[i]:.5f}, needs < {mme:+.4f}: {'PASS' if ok else 'FAIL'}"
        )


def verdict(folder: Path) -> None:
    """The statistics named in the registration, for every cell of the final family in
    ``folder``: B2 against B0 and against B1 on the same orders, the half-cost gap
    G = mean(B2 - B0 / 2) with its own p-value, tails and time; then the cautious mode and the
    rules with traded volume conserved."""
    for path in sorted(folder.glob("final_*.parquet")):
        w, dur = wide(path), wide(path, "dur_s")
        days = w.index.get_level_values("day")
        kind = "development" if set(days) <= set(dev_days()) else "FRESH"
        print(f"\n== {path.stem}: {len(w):,} orders on {days.nunique()} {kind} days")
        print(
            f"{'allowed':>7s} {'B0':>7s} {'B1':>7s} {'B2':>7s} {'B2 - B0 [95% by day]':>28s} "
            f"{'days':>5s} {'p':>7s} {'cut':>5s} {'G = B2 - B0/2 [95%]':>28s} {'p(G)':>7s} "
            f"{'B2 - B1 [95% by day]':>28s} | {'>=2t B0':>7s} {'B2':>6s} {'w5% B0':>6s} {'B2':>5s} "
            f"{'mean s B0':>9s} {'B2':>6s} {'P90 B2':>6s}"
        )
        allowed = sorted({int(c.split("@")[1]) for c in w.columns})
        for d in allowed:
            b0, b1, c = w[f"B0@{d}"], w[f"B1@{d}"], w[f"B2@{d}"]
            x, g, y = c - b0, c - 0.5 * b0, c - b1
            (xl, xh), (gl, gh), (yl, yh) = boot(x), boot(g), boot(y)
            by = x.groupby(level="day").mean()
            w5 = [worst5(v) for v in (b0, c)]
            print(
                f"{d:6d}s {b0.mean():7.4f} {b1.mean():7.4f} {c.mean():7.4f} "
                f"{x.mean():+8.4f} [{xl:+.4f}, {xh:+.4f}] {int((by < 0).sum()):2d}/{len(by):2d} "
                f"{sign_p(x):7.5f} {100 * (1 - c.mean() / b0.mean()):4.0f}% "
                f"{g.mean():+8.4f} [{gl:+.4f}, {gh:+.4f}] {sign_p(g):7.5f} "
                f"{y.mean():+8.4f} [{yl:+.4f}, {yh:+.4f}] | "
                f"{100 * (b0 >= 2).mean():6.2f}% {100 * (c >= 2).mean():5.2f}% {w5[0]:6.2f} "
                f"{w5[1]:5.2f} {dur[f'B0@{d}'].mean():9.1f} {dur[f'B2@{d}'].mean():6.1f} "
                f"{dur[f'B2@{d}'].quantile(0.9):6.1f}"
            )
        extra = [
            n
            for n in ("B0C", "B2l", "B2v", "B2w", "B2wv", "B0Cl", "B0Cv")
            if any(f"{n}@{d}" in w for d in allowed)
        ]
        if extra:
            print("  cost, and minus B0 on the same orders [95% by day]:")
        for d in allowed:
            line = f"{d:6d}s"
            for n in extra:
                if f"{n}@{d}" not in w:
                    continue
                x = w[f"{n}@{d}"] - w[f"B0@{d}"]
                lo, hi = boot(x)
                line += f"  {n} {w[f'{n}@{d}'].mean():.4f} ({x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}])"
            if line.strip() != f"{d}s":
                print(line)
        root = w.index.get_level_values("root")
        last = allowed[-1]
        for n in ("B2", "B2v", "B2w", "B2wv", "B0C", "B0Cv"):
            if f"{n}@{last}" not in w:
                continue
            line = f"  {n} - B0 at {last} s by contract:"
            for r in sorted(set(root)):
                x = (w[f"{n}@{last}"] - w[f"B0@{last}"])[root == r]
                lo, hi = boot(x)
                line += f"  {r} {x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]"
            print(line)


def boot(d: pd.Series) -> tuple[float, float]:
    """95% interval of the mean of a per-order series that carries ``day`` in its index: whole
    days are resampled, and each draw is the mean over the orders of the days drawn (so a subset
    with unequal numbers of orders per day is centred on its own mean)."""
    g = d.groupby(level="day")
    tot, cnt = g.sum().to_numpy(), g.count().to_numpy()
    idx = np.random.default_rng(0).integers(len(tot), size=(4000, len(tot)))
    lo, hi = np.quantile(tot[idx].sum(axis=1) / cnt[idx].sum(axis=1), [0.025, 0.975])
    return float(lo), float(hi)


def worst5(v: pd.Series) -> float:
    """Mean of the worst 5% of orders (exactly that many: ties at the cut are not all taken)."""
    return float(v.nlargest(max(1, round(0.05 * len(v)))).mean())


def wide(path: Path, col: str = "cost_ticks") -> pd.DataFrame:
    """orders x rules, complete pairs only."""
    df = pd.read_parquet(path, columns=[*KEY, "rule", col])
    w = df.pivot(index=KEY, columns="rule", values=col)
    n = len(w)
    w = w.dropna()
    if len(w) < 0.999 * n:
        raise ValueError(f"{path.name}: {n - len(w)} of {n} orders are not complete in every rule")
    if len(w) < n and col == "cost_ticks":
        print(
            f"({path.name}: {n - len(w)} of {n} orders did not finish under some rule and are "
            "left out for every rule)",
            file=sys.stderr,
        )
    return w


def merged(paths: list[Path], col: str = "cost_ticks") -> list[pd.DataFrame]:
    """The rules of several families that were replayed on the same orders, side by side. Files
    are grouped by their set of orders (the small family has one order pair per minute, the
    others one per two minutes). A rule that two families replayed must agree: the replays ran at
    different times, on engine versions that differ only in options that are off, so a difference
    would mean an edit changed an old rule.

    Rules that never cross agree to the last digit. A rule that crosses (B0) can differ on a few
    orders in ten thousand: the engine lets every order of a run decide again whenever an action
    of any order reaches the book, so between two changes of the top of the book a crossing order
    can act a moment earlier in one family than in another (seen: 1 to 3 of 28,288 orders, mean
    difference 0.000001 tick). More than one order in a thousand, or a mean difference above
    0.0001 tick, is an error."""
    groups: list[pd.DataFrame] = []
    for path in paths:
        w = wide(path, col)
        for i, g in enumerate(groups):
            if len(g) == len(w) and g.index.equals(w.index):
                both = [c for c in w.columns if c in g.columns]
                for c in both:
                    gap = g[c] - w[c]
                    if (gap != 0).mean() > 0.001 or abs(float(gap.mean())) > 1e-4:
                        raise ValueError(
                            f"{path.name}: {c} differs from an earlier replay on "
                            f"{int((gap != 0).sum())} orders, mean {gap.mean():+.6f}"
                        )
                groups[i] = g.join(w.drop(columns=both))
                break
        else:
            groups.append(w)
    return groups


def ladder(folder: Path, world: str, allowed_s: int, rules: list[str]) -> None:
    """One line per order size and rule at one time allowed: how the cost per lot grows with the
    size, and what each rule does to it. Differences are to B0 on the same orders."""
    if any(_is_stop(r) for r in rules):
        raise ValueError("stop variants are shown against the same rule with no stop only")
    print(
        f"{world}, {allowed_s} s allowed, ticks per lot\n{'size':>5s} {'rule':8s} {'orders':>7s} "
        f"{'cost':>7s} {'minus B0 [95% by day]':>29s} {'cut':>5s} {'>=2t':>6s} {'w5%':>5s} "
        f"{'mean s':>6s} {'P90 s':>6s}"
    )
    b0 = f"B0@{allowed_s}"
    for size in (1.0, 2.5, 5.0, 10.0, 25.0, 50.0):
        paths = sorted(folder.glob(f"*_{world}_{size:g}k.parquet"))
        if not paths:
            continue
        cost, dur = merged(paths), merged(paths, "dur_s")
        for r in rules:
            c = f"{r}@{allowed_s}"
            hit = [i for i, g in enumerate(cost) if c in g.columns and b0 in g.columns]
            if not hit:
                continue
            w, t = cost[hit[-1]], dur[hit[-1]]  # the last group: the larger families
            d = w[c] - w[b0]
            lo, hi = boot(d)
            print(
                f"{size:4g}k {r:8s} {len(w):7,d} {w[c].mean():7.4f} {d.mean():+8.4f} "
                f"[{lo:+.4f}, {hi:+.4f}] {100 * (1 - w[c].mean() / w[b0].mean()):4.0f}% "
                f"{100 * (w[c] >= 2).mean():5.2f}% {worst5(w[c]):5.2f} "
                f"{t[c].mean():6.1f} {t[c].quantile(0.9):6.1f}"
            )


def matrix(folder: Path, prefix: str, size_k: float, allowed_s: int, rules: list[str]) -> None:
    """One block per fill world for the cells ``<prefix>*_<world>_<size>k``: the cost of each rule
    at one time allowed, its cut against B0 in that world and the difference with its interval,
    share of orders 2 ticks or worse and mean seconds. Stop variants are refused."""
    if any(_is_stop(r) for r in rules):
        raise ValueError("stop variants are shown against the same rule with no stop only")
    print(f"{size_k:g}k, {allowed_s} s allowed, ticks per lot; cut and difference are against B0")
    for world in ("full", "RK", "R0", "PR"):
        paths = sorted(folder.glob(f"{prefix}*_{world}_{size_k:g}k.parquet"))
        if not paths:
            continue
        w, t = wide(paths[0]), wide(paths[0], "dur_s")
        b0 = w[f"B0@{allowed_s}"]
        print(f"\n{world} ({paths[0].name}, {len(w):,} orders)")
        print(
            f"  {'rule':8s} {'cost':>7s} {'cut':>5s} {'minus B0 [95% by day]':>29s} {'days':>5s} "
            f"{'>=2t':>6s} {'w5%':>5s} {'mean s':>6s}"
        )
        for r in ["B0", *rules]:
            c = f"{r}@{allowed_s}"
            if c not in w:
                continue
            d = w[c] - b0
            lo, hi = boot(d)
            by = d.groupby(level="day").mean()
            print(
                f"  {r:8s} {w[c].mean():7.4f} {100 * (1 - w[c].mean() / b0.mean()):4.0f}% "
                f"{d.mean():+8.4f} [{lo:+.4f}, {hi:+.4f}] {int((by < 0).sum()):2d}/{len(by):2d} "
                f"{100 * (w[c] >= 2).mean():5.2f}% {worst5(w[c]):5.2f} {t[c].mean():6.1f}"
            )


def table(path: Path, root: str = "") -> None:
    df = pd.read_parquet(path)
    w = wide(path)
    if root:
        df = df[df["root"] == root]
        w = w[w.index.get_level_values("root") == root]
    dur = wide(path, "dur_s").reindex(w.index)
    out_t = df.pivot(index=KEY, columns="rule", values="timed_out").reindex(w.index)
    aggr = df.pivot(index=KEY, columns="rule", values="lots_aggr").reindex(w.index)
    lots = df.pivot(index=KEY, columns="rule", values="lots").reindex(w.index)
    print(
        f"{path.name}{' ' + root if root else ''}: {len(w):,} orders, "
        f"{w.index.get_level_values('day').nunique()} days"
    )
    allowed = sorted({int(c.split("@")[1]) for c in w.columns})
    for d in allowed:
        cols = [c for c in w.columns if c.endswith(f"@{d}")]
        b1, b0 = f"B1@{d}", f"B0@{d}"
        print(f"\n== {d} s allowed")
        print(
            f"{'rule':10s} {'cost':>7s} {'minus B1 [95% by day]':>29s} {'days':>5s} "
            f"{'minus B0 [95% by day]':>29s} {'cut':>5s} {'>=2t':>6s} {'P99':>5s} {'w5%':>5s} "
            f"{'sd':>5s} {'med s':>6s} {'mean s':>6s} {'P90 s':>6s} {'swept':>6s} {'taken':>6s}"
        )
        for c in sorted(cols, key=lambda c: float(w[c].mean())):
            name = c.split("@")[0]
            if _is_stop(name):
                continue  # below, against no stop only: B1 carries the desk's private stop
            d1 = w[c] - w[b1]
            d0 = w[c] - w[b0]
            l1, h1 = boot(d1)
            l0, h0 = boot(d0)
            by = d1.groupby(level="day").mean()
            print(
                f"{name:10s} {w[c].mean():7.4f} {d1.mean():+8.4f} [{l1:+.4f}, {h1:+.4f}] "
                f"{int((by < 0).sum()):2d}/{len(by):2d} {d0.mean():+8.4f} [{l0:+.4f}, {h0:+.4f}] "
                f"{100 * (1 - w[c].mean() / w[b0].mean()):4.0f}% "
                f"{100 * (w[c] >= 2).mean():5.2f}% {w[c].quantile(0.99):5.2f} "
                f"{worst5(w[c]):5.2f} {w[c].std():5.2f} "
                f"{dur[c].median():6.1f} {dur[c].mean():6.1f} {dur[c].quantile(0.9):6.1f} "
                f"{100 * out_t[c].mean():5.2f}% "
                f"{100 * aggr[c].sum() / lots[c].sum():5.1f}%"
            )
        stops = sorted(c for c in cols if _is_stop(c.split("@")[0]) and "inf" not in c)
        if stops:
            print(
                "  stop at k ticks of adverse move, against the same rule with no stop (cost; "
                "share >= 2 ticks worse; P99; worst order):"
            )
        for c in stops:
            m = STOP.match(c.split("@")[0])
            ref = f"{m['base'] if m else ''}Sinf@{d}"
            if ref not in w:
                continue
            dd = w[c] - w[ref]
            lo, hi = boot(dd)
            tail = 100 * ((w[c] >= 2).mean() - (w[ref] >= 2).mean())
            print(
                f"  {c.split('@')[0]:7s} {dd.mean():+8.4f} [{lo:+.4f}, {hi:+.4f}]  "
                f"{tail:+5.2f} pp  P99 {w[c].quantile(0.99) - w[ref].quantile(0.99):+5.2f}  "
                f"worst {w[c].max() - w[ref].max():+6.2f}  "
                f"mean s {dur[c].mean() - dur[ref].mean():+6.1f}"
            )


STOP = re.compile(r"^(?P<base>|C\d+)S(?P<k>inf|\d+(\.\d+)?)$")


def _is_stop(name: str) -> bool:
    """A variant that differs from a rule only by its stop: S2 (B1), C10S3 (the 10k cap)."""
    return STOP.match(name) is not None


def sources(path: Path) -> None:
    """Where each rule's lots were filled, in % of its lots: in the real queue at the touch (same),
    by a trade that printed through its price (through), by the remainder of an aggressor that
    arrived at its lone price (resid), by a passive order that arrived there (crossadd: the part
    that depends on the fill world), pro rata (ZT), by crossing (aggr), and beyond the visible
    book (bookout)."""
    df = pd.read_parquet(path)
    cols = [f"lots_{k}" for k in SOURCES if f"lots_{k}" in df]
    g = df.groupby("rule", observed=True)[[*cols, "lots"]].sum()
    share = 100 * g[cols].div(g["lots"], axis=0)
    share.columns = [c.removeprefix("lots_") for c in cols]
    if "lots_reuse" in df:  # traded again with a real order after a modify released its debit
        share["reuse"] = 100 * df.groupby("rule", observed=True)["lots_reuse"].sum() / g["lots"]
    share["joins"] = df.groupby("rule", observed=True)["n_join"].mean()
    share["crosses"] = df.groupby("rule", observed=True)["n_ioc"].mean()
    share["moves"] = df.groupby("rule", observed=True)["n_moves"].mean()
    # the stop variants are left out: beside B1 they would show where the desk's stop lies
    keep = [c for c in share.index if not _is_stop(c.split("@")[0])]
    order = sorted(keep, key=lambda c: (int(c.split("@")[1]), c))
    print(f"{path.name}: lots by source, % of each rule's lots; joins, crosses, moves per order")
    print(share.loc[order].round(2 if "reuse" in share else 1).to_string())


def relabel(path: Path) -> None:
    """Bring a final cell replayed before 2026-12-14 15:00 to the final definition of B2 and B0C.

    Before then, B2 clipped a large order from 45 s on and B0C capped one from 45 s on (the second
    was changed at 14:00). Now a large order with more than 45 s and less than 5 minutes is
    worked by B0 under B2's name, and B0C with 45 s or less is B0. Where the policy of the new
    definition is B0's (checked here field by field), its column is B0's column of the same
    replay, renamed: the same policy on the same orders in the same run gives the same result.
    The stressed and waiting variants of B2 at those times are dropped (B2 does not clip there).
    The old file is kept in ``old/`` beside the cell."""
    family, world, rest = path.stem.split("_", 2)
    if family != "final":
        raise ValueError("final cells only")
    size_k = float(rest.split("k")[0])
    roots = sorted(pd.read_parquet(path, columns=["root"])["root"].unique())
    df = pd.read_parquet(path)
    df["rule"] = df["rule"].astype(str)
    swap: set[str] = set()
    drop: set[str] = set()
    for root in roots:
        new = {p.name: p for p in policies(str(root), world, "final", size_k)}
        b0 = {k: v for k, v in new.items() if k.startswith("B0@")}
        for d in FINAL_S:
            for name in ("B2", "B0C"):
                pol = new.get(f"{name}@{d}")
                if pol is None:
                    continue
                if dataclasses.replace(pol, name=f"B0@{d}") == b0[f"B0@{d}"]:
                    swap.add(f"{name}@{d}")
            for tag in ("l", "v", "w", "wv"):
                if f"B2{tag}@{d}" not in new:
                    drop.add(f"B2{tag}@{d}")
    old = path.parent / "old"
    old.mkdir(exist_ok=True)
    if not (old / path.name).exists():
        (old / path.name).write_bytes(path.read_bytes())
    keep = df[~df["rule"].isin(swap | drop)]
    parts = [keep]
    for c in sorted(swap):
        b = df[df["rule"] == f"B0@{c.split('@')[1]}"].copy()
        b["rule"] = c
        parts.append(b)
    out = pd.concat(parts, ignore_index=True)
    out["rule"] = out["rule"].astype("category")
    out.to_parquet(path)
    print(f"{path.name}: {sorted(swap)} now B0's columns; dropped {sorted(drop & set(df['rule']))}")


def trials(folders: list[Path], date: str) -> None:
    """One ledger row (research/trials.csv) per stored cell and rule, failures included, as csv
    on standard output. A stop variant is logged only as its difference to the same rule with no
    stop, and the no-stop variant not at all: beside B1 its cost would show where the desk's
    stop lies."""
    import csv

    out = csv.writer(sys.stdout, lineterminator="\n")
    for folder in folders:
        for path in sorted(folder.glob("*.parquet")):
            if path.stem.startswith("fill_markout"):
                continue
            w, dur = wide(path), wide(path, "dur_s")
            family, world, rest = path.stem.split("_", 2)
            roots = "ZT" if rest.endswith("ZT") else "FIFO4"
            window = f"dev 17d, exchange clock, {'5 ms' if 'lat5000' in rest else '1 ms'}"
            arr = "time"  # cells replayed before 2026-12-14 have no arrivals column: the clock
            if "arr" in pq.read_schema(path).names:
                arr = str(pd.read_parquet(path, columns=["arr"])["arr"].iloc[0])
            prefix = "EXEC-PLAY" if arr == "time" else f"EXEC-ARR-{arr}"
            if arr != "time":
                window += f", arrivals on {arr} ticks"
            for c in w.columns:
                name, allowed = c.split("@")
                base = f"B0@{allowed}"
                if _is_stop(name):
                    m = STOP.match(name)
                    ref = f"{m['base'] if m else ''}Sinf@{allowed}"
                    if name.endswith("Sinf") or ref not in w:
                        continue
                    d = w[c] - w[ref]
                    lo, hi = boot(d)
                    metric = "cost minus the same rule with no stop, ticks [95% by day]"
                    value = f"{d.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]"
                else:
                    d = w[c] - w[base]
                    lo, hi = boot(d)
                    metric = "cost ticks / minus B0 [95% by day] / cost >=2 ticks % / mean s"
                    value = (
                        f"{w[c].mean():.4f} / {d.mean():+.4f} [{lo:+.4f}, {hi:+.4f}] / "
                        f"{100 * (w[c] >= 2).mean():.2f} / {dur[c].mean():.1f}"
                    )
                out.writerow(
                    [
                        date,
                        f"{prefix}-{path.stem}-{c}",
                        roots,
                        window,
                        name,
                        metric,
                        value,
                        (
                            f"{family} family, {world} world, {rest.split('_')[0]}, {allowed} s allowed, "
                            f"n={len(w)}. Development days, exploratory. scripts/playbook.py "
                            f"({folder.name}). No test read."
                        ),
                    ]
                )


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[0] == "trials":
        trials([Path(a) for a in argv[2:]], argv[1])
        return 0
    if len(argv) >= 4 and argv[0] == "run":
        every = int(argv[5]) if len(argv) > 5 else 1
        roots = argv[6].split(",") if len(argv) > 6 else list(ROOTS)
        lat_us = int(argv[7]) if len(argv) > 7 else 1000
        arr = argv[8] if len(argv) > 8 else "time"
        replay(Path(argv[1]), float(argv[2]), argv[3], argv[4], every, roots, lat_us, arr=arr)
        return 0
    if len(argv) in (2, 3) and argv[0] == "table":
        table(Path(argv[1]), argv[2] if len(argv) == 3 else "")
        return 0
    if len(argv) == 2 and argv[0] == "sources":
        sources(Path(argv[1]))
        return 0
    if len(argv) == 5 and argv[0] == "ladder":
        ladder(Path(argv[1]), argv[2], int(argv[3]), argv[4].split(","))
        return 0
    if len(argv) >= 2 and argv[0] == "relabel":
        for a in argv[1:]:
            relabel(Path(a))
        return 0
    if len(argv) == 6 and argv[0] == "matrix":
        matrix(Path(argv[1]), argv[2], float(argv[3]), int(argv[4]), argv[5].split(","))
        return 0
    if len(argv) >= 3 and argv[0] == "look":
        # look <folder> <size_k> <world> [arrivals] [contracts]: the final family on the look days
        arr = argv[4] if len(argv) > 4 else "time"
        roots = argv[5].split(",") if len(argv) > 5 else list(ROOTS)
        replay(
            Path(argv[1]), float(argv[2]), argv[3], "final", 2, roots, 1000, list(LOOK_DAYS), arr
        )
        return 0
    if len(argv) in (3, 4) and argv[0] == "prereg":
        prereg(Path(argv[1]), argv[2], argv[3] if len(argv) == 4 else "time")
        return 0
    if len(argv) == 2 and argv[0] == "verdict":
        verdict(Path(argv[1]))
        registered(Path(argv[1]))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
