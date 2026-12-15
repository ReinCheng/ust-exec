"""Smarter clip schedules for large parents, always with traded volume conserved (swarm 2026-12-14,
prefix ``clip``; development days only).

B2 (``ustexec.rules.b2``) shows 5k of DV01 at a time and decides the next clip from nothing but the
time: when a clip has filled, the next joins the touch at once (paced to finish by 80% of the time
allowed). This module adds the levers B2 does not use, the book and short-horizon signals at the
moment a clip is decided, as a subclass of the simulator (``ClipSim``; ``src/ustexec/sim.py`` is
not edited) and a policy subclass with extra fields (``ClipPolicy``). Every rule is causal: it is
decided at a decision of the engine (the end of an exchange event, or a wake-up at its own time,
on the book before the next event), from records already received; a book-dependent clip size is
fixed when the child is DECIDED and stored, not read off the book when the child lands 1 ms later.

Levers (all off by default; with all off ``ClipSim`` is the engine itself):

- gate (between clips only, never for the first child, never in the last 45 s of the time
  allowed or after the pace's end): instead of posting the next clip at once, wait unposted while
  a condition holds, at most ``gate_wait_s`` after the last clip finished; the condition is checked
  again at every change of the top of the book and at the end of the wait.
    ``imb``  wait while our side's share of the touch is <= gate_a (our side is thin: the level
             is likely to break toward the order, and the next clip would join it at its back);
    ``qf``   post only when the near queue at the join price is short (<= gate_a x the contract's
             median touch) or the far touch is thin (<= gate_b x median touch); else wait;
    ``aggr`` wait while an aggressor event of at least ``big_x`` x median touch traded against our
             side (sellers hitting the bid, for a buy) within the last ``gate_a`` seconds;
    ``aggrany`` the same after a large aggressor on either side;
    ``mid``  wait while the mid has moved toward the order by >= gate_a ticks over the last
             ``sig_s`` seconds (slow down while the market comes to the order).
  The near queue at the join price includes the displaced lots this parent's own fills left at
  that price (conserve stress): in the counterfactual book they would be visible.
- sig (clip size): the clip of a new child is ``up`` x the base clip when the signal is against
  the order, ``dn`` x when it is in favour (the pace can still make it larger):
    ``mid``  the mid's change over the last ``sig_s`` seconds, in ticks, >= +sig_x against
             (up for a buy), <= -sig_x in favour;
    ``flow`` traded volume, decayed with time constant ``sig_s``: (lifted at the far side - hit at
             ours) / (both), >= +sig_x against, <= -sig_x in favour;
    ``imb``  our side's share of the touch at the join price (with displaced lots): >= sig_x
             against (the book leans against the order), <= 1 - sig_x in favour.
- the clip in lots of the contract's median touch is ``slice_lots`` itself (``touch`` variants).

Speed: ``ClipSim._decide`` has a fast path for an order of a never-crossing rule that rests at its
own touch in a one-tick market before its time-left stages (the engine would do nothing there
but check the stop, which the fast path checks with the engine's formula), and ``_clock`` caches
each order's timer marks. Checked bit for bit: 29,952 orders (B0, B0v, B2v, B2l and two clip
rules, RK and R0, 10k/25k/50k, 5 and 30 min, ZB 2026-11-03) are identical with and without it,
and B0, B2v, B2l are identical to the stored final cells of scripts/playbook.py.

  run    <out> <tag> <arr=time|move> <days=screen|rest|all> <rules> <worlds> <times> <sizes>
         [roots]  one job per day and contract (resumable; 3 workers, CLIP_WORKERS)
         rules: names of ``variants`` with optional suffixes of ``extra`` (_l, _h10, _h60,
         _nt, _d1, _d5, _rnd<share>w<s>) and B0
  table  <out> <arr>   every rule against the stored B0, B2v, B2l of the same orders (and any
         replayed here), 95% intervals by whole days; writes table_<arr>.csv
  trials <out> <date>  ledger rows (runs/clip/trials.csv) from the table files
"""

from __future__ import annotations

import dataclasses
import os
import sys
import time
from bisect import bisect_right
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patience import NOX, STRICT
from replay_b0 import arrivals
from ticks import arrivals_on_ticks, keep_rate

import ustexec.sim as S
from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import B2_CLIP_K, DV01_USD, TICK, b2, rule
from ustexec.sim import Policy, Sim, VOrder

ROOTS = ("ZN", "ZF", "ZB", "UB")
SIZES_K = (10.0, 25.0, 50.0)
TIMES_S = (300, 1800)
WORLDS = ("RK", "R0")
# Median size of the touch in lots, development days 08:00-15:00 NY (scripts/touch_liquidity.py,
# the same table as scripts/playbook.py TOUCH_LOTS).
TOUCH_LOTS = {"ZF": 920, "ZN": 1687, "ZB": 584, "UB": 429}
# The screen: six of the 17 development days, every third one, fixed before any replay.
SCREEN_DAYS = ("20261029", "20261103", "20261106", "20261111", "20261116", "20261119")
LEFT_GUARD_S = 45.0  # no gate inside the time-left crossing window of B2
SOURCES = ("same", "through", "crossadd", "resid", "aggr", "bookout")


@dataclass(frozen=True)
class ClipPolicy(Policy):
    gate: str = ""
    gate_a: float = 0.0
    gate_b: float = 0.0
    gate_wait_s: float = 0.0
    big_x: float = 0.0
    sig: str = ""
    sig_s: float = 0.0
    sig_x: float = 0.0
    up: float = 1.0
    dn: float = 1.0
    touch_lots: int = 0  # the contract's median touch, lots (gate qf, aggr)
    sig_lag_s: float = 0.0  # PLACEBO: the mid signal read this many seconds late
    p_up: float = 0.0  # PLACEBO sig "rand": chance a child is sized up, ...
    p_dn: float = 0.0  # ... and down, drawn per child from the parent and its join count
    clip_avg: float = 0.0  # > 0: clip = this share of the day's average touch so far (the engine's
    # depth_sum / depth_n, both sides, every change of the top of the book), within 0.5x-2x the
    # base clip, decided when the child is decided
    post_only: int = 0  # 1: a child that lands marketable is dropped and decided again (as the
    # engine's no_take_join); 2: only while the parent is ahead of its pace


def _unit(*xs: int) -> float:
    """A repeatable number in [0, 1) from integers (random placebo; same for every rule)."""
    x = 0x9E3779B97F4A7C15
    for v in xs:
        x = ((x ^ (int(v) & 0xFFFFFFFFFFFFFFFF)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        x ^= x >> 31
    return x / 2**64


def as_clip(p: Policy, **kw: Any) -> ClipPolicy:
    base = {f.name: getattr(p, f.name) for f in dataclasses.fields(Policy)}
    return ClipPolicy(**(base | kw))


# Per-order diagnostics of the current job (process-local, cleared by ``one``): clips held by a
# gate (set of join counts), and children sized up / down / left by a signal.
GATED: dict[int, set[int]] = {}
SIZED: dict[int, list[int]] = {}


@dataclass
class ClipSim(Sim):
    mult: dict[int, float] = field(default_factory=dict)  # id(order) -> clip multiplier decided
    ev_t: int = 0  # the exchange event whose fills are being summed
    ev_vol: list[int] = field(default_factory=lambda: [0, 0])  # [ask side, bid side] lots
    big: deque[tuple[int, bool, int]] = field(default_factory=deque)  # (t, resting side, lots)
    fl_t: int = 0
    # tau_s -> [ask, bid] decayed traded lots, kept from the start of the day
    fl_v: dict[float, list[float]] = field(default_factory=lambda: {5.0: [0.0, 0.0]})
    n_gate: int = 0
    marks: dict[int, list[int]] = field(default_factory=dict)  # id(order) -> sorted timer marks
    quiet: dict[int, int] = field(default_factory=dict)  # id(policy) -> ns before a stage can act

    # ----- causal state from the feed ------------------------------------------------------------
    def _close_event(self) -> None:
        for side in (False, True):
            v = self.ev_vol[side]
            if v >= 10:
                self.big.append((self.ev_t, side, v))
        while self.big and self.big[0][0] < self.ev_t - 10_000_000_000:
            self.big.popleft()
        self.ev_vol = [0, 0]

    def _flow_decay(self, ts: int) -> None:
        if ts > self.fl_t:
            for tau, v in self.fl_v.items():
                f = float(np.exp(-(ts - self.fl_t) / (tau * 1e9)))
                v[0] *= f
                v[1] *= f
            self.fl_t = ts

    def on_fill(self, oid: int, is_bid: bool, px: int, size: int, ts: int = 0) -> None:
        if ts != self.ev_t:
            self._close_event()
            self.ev_t = ts
        self.ev_vol[is_bid] += size
        if self.fl_v:
            self._flow_decay(ts)
            for v in self.fl_v.values():
                v[is_bid] += size
        Sim.on_fill(self, oid, is_bid, px, size, ts)

    def _big_within(self, o: VOrder, ts: int, win_s: float, lots: float, any_side: bool) -> bool:
        lo = ts - int(win_s * 1e9)
        own = o.is_buy  # the resting side a seller hits, for a buy
        events = list(self.big)
        if self.ev_t <= ts:
            events += [(self.ev_t, s, self.ev_vol[s]) for s in (False, True) if self.ev_vol[s]]
        return any(
            t >= lo and t <= ts and v >= lots and (any_side or s == own) for t, s, v in events
        )

    def _mid_move(self, o: VOrder, ts: int, horizon_s: float, lag_s: float = 0.0) -> float:
        """Change of the mid over the last ``horizon_s`` seconds, ticks, + = against the order
        (``lag_s`` > 0: the same change as it stood ``lag_s`` seconds ago, a placebo)."""
        bk = self.book
        if not (bk.best_bid and bk.best_ask):
            return 0.0
        if lag_s > 0:
            j = bisect_right(self.mid_ts, ts - int(lag_s * 1e9)) - 1
            if j < 0:
                return 0.0
            now_v, t_now = self.mid_v[j], ts - int(lag_s * 1e9)
        else:
            now_v, t_now = bk.best_bid + bk.best_ask, ts
        i = bisect_right(self.mid_ts, t_now - int(horizon_s * 1e9)) - 1
        if i < 0:
            return 0.0
        d = (now_v - self.mid_v[i]) / (2 * self.tick)
        return d if o.is_buy else -d

    def _flow_sig(self, o: VOrder, ts: int, tau_s: float) -> float:
        v = self.fl_v[tau_s]  # only the time constants started with the day (5 s)
        self._flow_decay(ts)
        far, own = v[not o.is_buy], v[o.is_buy]  # lifted at the far side = buyers, for a buy
        tot = far + own
        return (far - own) / tot if tot > 1e-9 else 0.0

    def _join_view(self, o: VOrder, ts: int) -> tuple[int, float, int]:
        """(join price, near queue there with this parent's displaced lots, far touch size), as
        ``_schedule_join`` would choose the price now."""
        bk = self.book
        px = bk.best_bid if o.is_buy else bk.best_ask
        if o.policy.conserve == 2 and o.lag and px:
            self._lag_decay(o, ts)
            hold = self._lag_touch(o)
            if hold and ((hold >= px) if o.is_buy else (hold <= px)):
                px = hold
        near = bk.level_qty(o.is_buy, px) + o.lag.get(px, 0.0)
        far_px = bk.best_ask if o.is_buy else bk.best_bid
        far = bk.level_qty(not o.is_buy, far_px) if far_px else 0
        return px, near, far

    # ----- the gate ------------------------------------------------------------------------------
    def _gate_wait(self, o: VOrder, ts: int) -> bool:
        p = o.policy
        assert isinstance(p, ClipPolicy)
        if not (o.rest_px == 0 and o.n_join > 0 and o.slice_t and not o.switched and o.rem > 0):
            return False
        since = ts - o.t_arr
        if since >= int((p.horizon_s - LEFT_GUARD_S) * 1e9):
            return False
        if p.pace_s > 0 and since >= int(p.pace_s * 1e9):
            return False
        end = o.slice_t + int(p.gate_wait_s * 1e9)
        if ts >= end:
            return False
        bk = self.book
        bb, ba = bk.best_bid, bk.best_ask
        if not (bb and ba) or ba - bb >= 2 * self.tick:
            return (
                False  # one-sided book, or a wide spread (B2 steps inside it): the engine decides
            )
        bq, aq = bk.level_qty(True, bb), bk.level_qty(False, ba)
        micro = (
            (bb * aq + ba * bq) / (aq + bq) / self.tick if aq + bq else (bb + ba) / 2 / self.tick
        )
        adverse = (micro - o.micro0) if o.is_buy else (o.micro0 - micro)
        if adverse >= p.stop_ticks:
            return False
        g = p.gate
        if g == "imb":
            _, near, far = self._join_view(o, ts)
            wait = near + far > 0 and near / (near + far) <= p.gate_a
        elif g == "qf":
            _, near, far = self._join_view(o, ts)
            wait = not (near <= p.gate_a * p.touch_lots or far <= p.gate_b * p.touch_lots)
        elif g in ("aggr", "aggrany"):
            wait = self._big_within(o, ts, p.gate_a, p.big_x * p.touch_lots, g == "aggrany")
        elif g == "mid":  # the market has come toward the order: let it come
            wait = self._mid_move(o, ts, p.sig_s, p.sig_lag_s) <= -p.gate_a
        elif g == "midadv":  # the market has moved against the order: slow down (Almgren-Lorenz)
            wait = self._mid_move(o, ts, p.sig_s, p.sig_lag_s) >= p.gate_a
        elif g == "rand":  # PLACEBO: wait the whole gate_wait_s after a share gate_a of clips
            wait = _unit(o.t_arr, o.n_join, o.is_buy, o.total) < p.gate_a
        else:
            raise ValueError(f"unknown gate {g!r}")
        if wait:
            o.wake_t = end  # decide again at the end of the wait if nothing else happens
            self.n_gate += 1
            GATED.setdefault(id(o), set()).add(o.n_join)
        return wait

    def _decide(self, o: VOrder, ts: int) -> None:
        p = o.policy
        if o.rest_px and not o.switched and self._quiet_ns(p) > ts - o.t_arr:
            # Fast path, exactly the engine's outcome: an order of a rule that never crosses on
            # the imbalance outside its time-left stages, resting at its own touch in a one-tick
            # market before any stage can act, does nothing unless the stop fires (checked here
            # with the engine's own formula); the engine would only refresh bookkeeping fields
            # that these rules never read (imb, away_t, strand_t, lone_fill).
            bk = self.book
            bb, ba = bk.best_bid, bk.best_ask
            if bb and ba and ba - bb == self.tick and o.rest_px == (bb if o.is_buy else ba):
                bq, aq = bk.level_qty(True, bb), bk.level_qty(False, ba)
                micro = (
                    (bb * aq + ba * bq) / (aq + bq) / self.tick
                    if aq + bq
                    else (bb + ba) / 2 / self.tick
                )
                adverse = (micro - o.micro0) if o.is_buy else (o.micro0 - micro)
                if adverse < p.stop_ticks:
                    o.adv = adverse
                    o.away_t = 0
                    o.strand_t = 0
                    o.lone_fill = 0
                    return
        if isinstance(p, ClipPolicy) and p.gate and self._gate_wait(o, ts):
            return
        Sim._decide(self, o, ts)

    def _quiet_ns(self, p: Policy) -> int:
        """Time since arrival before which the fast path is exact for this rule (0 = never)."""
        q = self.quiet.get(id(p))
        if q is None:
            plain = (
                p.theta > 1.0
                and p.follow_ms < 0
                and p.table is None
                and not p.log_states
                and p.switch_s == 0
                and p.dead_s == 0
                and not p.oracle
                and p.backoff_imb < 0
                and p.chase_moves == 0
                and p.fresh_wait_s == 0
                and p.hyst_s == 0
                and p.pull_k == 0
                and not p.keep_on_miss
                and p.switch_moves == 0
                and p.flip_model is None
                and p.race_q == 0
                and p.size_k == 0
                and p.last_lots == 0
                and p.race_k == 0
                and p.behind_max_s == 0
                and p.away_hold_ms == 0
                and p.protect_ms == 0
                and all(a == 0 for _, a, _ in p.cross_stages)
            )
            first = max((left for left, _, _ in p.cross_stages), default=0.0)
            q = int((p.horizon_s - first) * 1e9) if plain else 0
            self.quiet[id(p)] = q
        return q

    def _clock(self, o: VOrder, ts: int) -> int:
        """The engine's ``_clock`` with the marks of each order computed once."""
        m = self.marks.get(id(o))
        if m is None:
            p = o.policy
            end = o.t_arr + int(p.horizon_s * 1e9)
            mk = [end]
            if p.switch_s > 0:
                mk.append(o.t_arr + int(p.switch_s * 1e9))
            for left_s, after_s, _ in p.cross_stages:
                mk += [end - int(left_s * 1e9), o.t_arr + int(after_s * 1e9)]
            m = self.marks[id(o)] = sorted(mk)
        i = bisect_right(m, ts)
        return m[i] if i < len(m) else 0

    def _join(self, o: VOrder) -> None:
        p = o.policy
        if isinstance(p, ClipPolicy) and p.post_only and o.pend_px and not o.pend_hold:
            px = o.pend_px
            far = self.book.best_ask if o.is_buy else self.book.best_bid
            marketable = far and ((px >= far) if o.is_buy else (px <= far))
            if marketable and (p.post_only == 1 or self._ahead_of_pace(o)):
                self._cancel_rest(o)  # as the engine's no_take_join: decided again
                o.disp = 0
                o.slice_t = self.act_t or self.now
                return
        Sim._join(self, o)

    def _ahead_of_pace(self, o: VOrder) -> bool:
        p = o.policy
        if p.pace_s <= 0:
            return True
        el = ((self.act_t or self.now) - o.t_arr) / (p.pace_s * 1e9)
        return (o.total - o.rem) >= el * o.total

    # ----- the clip size ---------------------------------------------------------------------------
    def _schedule_join(self, o: VOrder, ts: int, delay: int, at: int = 0) -> None:
        p = o.policy
        if isinstance(p, ClipPolicy) and (p.sig or p.clip_avg > 0) and p.slice_lots > 0:
            m = 1.0
            if p.clip_avg > 0 and self.depth_n:
                want = p.clip_avg * self.depth_sum / self.depth_n
                m = min(2.0, max(0.5, want / p.slice_lots))
            if not p.sig:
                pass
            elif p.sig == "mid":
                s = self._mid_move(o, ts, p.sig_s)
                m *= p.up if s >= p.sig_x else (p.dn if s <= -p.sig_x else 1.0)
            elif p.sig == "flow":
                s = self._flow_sig(o, ts, p.sig_s)
                m *= p.up if s >= p.sig_x else (p.dn if s <= -p.sig_x else 1.0)
            elif p.sig == "rand":
                u = _unit(o.t_arr, o.n_join, o.is_buy, o.total, 7)
                m *= p.up if u < p.p_up else (p.dn if u < p.p_up + p.p_dn else 1.0)
            elif p.sig == "imb":
                _, near, far = self._join_view(o, ts)
                share = near / (near + far) if near + far > 0 else 0.5
                m *= p.up if share >= p.sig_x else (p.dn if share <= 1 - p.sig_x else 1.0)
            else:
                raise ValueError(f"unknown signal {p.sig!r}")
            self.mult[id(o)] = m
            c = SIZED.setdefault(id(o), [0, 0, 0])
            c[0 if m > 1.0 else (1 if m < 1.0 else 2)] += 1
        Sim._schedule_join(self, o, ts, delay, at)

    def _display(self, o: VOrder, touch_q: int) -> int:
        p = o.policy
        m = self.mult.get(id(o), 1.0)
        if m == 1.0 or o.switched or p.slice_lots <= 0 or p.adaptive_display:
            return Sim._display(self, o, touch_q)
        shown = max(1, round(p.slice_lots * m))  # the engine's slice_lots branch, clip x m
        if p.pace_s > 0:
            left_ns = int(p.pace_s * 1e9) - ((self.act_t or self.now) - o.t_arr)
            if left_ns <= 0:
                return 0
            turns = max(1.0, left_ns / (p.pace_turn_s * 1e9))
            shown = max(shown, int(-(-o.rem // turns)))
        return min(o.rem, shown)


def run_clip(*args: Any, **kw: Any) -> list[VOrder]:
    """``ustexec.sim.run`` with ``ClipSim`` in place of ``Sim`` (the record loop is the engine's)."""
    orig = S.Sim
    S.Sim = ClipSim  # type: ignore[misc]
    try:
        return S.run(*args, **kw)
    finally:
        S.Sim = orig  # type: ignore[misc]


# ----- the rules ------------------------------------------------------------------------------------
def variants(root: str) -> dict[str, dict[str, Any]]:
    """Name -> ClipPolicy changes to B2 with traded volume conserved (hold form, conserve=2).
    Every threshold was fixed before any replay of the screen (no tuning on results)."""
    t5 = max(1, round(0.05 * TOUCH_LOTS[root]))
    out: dict[str, dict[str, Any]] = {
        "B2v": {},  # B2 itself (validation: equals the stored final cells)
        # the clip sized to the touch (5% of the contract's median touch; earlier lead)
        "T5v": {"slice_lots": t5},
        # B2 without the step inside a wide spread (ablation: B2 already steps inside)
        "NWv": {"improve_wide": False},
        # B2 whose child is never filled as a taker on landing (engine's no_take_join)
        "NTv": {"no_take_join": True},
        # post-only only while ahead of the pace
        "POp": {"post_only": 2},
        # gates before the next clip
        "GIa": {"gate": "imb", "gate_a": 0.3, "gate_wait_s": 3.0},
        "GQa": {"gate": "qf", "gate_a": 0.25, "gate_b": 0.25, "gate_wait_s": 3.0},
        "GAo": {"gate": "aggr", "gate_a": 1.0, "big_x": 0.1, "gate_wait_s": 2.0},
        "GMa": {"gate": "mid", "gate_a": 1.0, "sig_s": 10.0, "gate_wait_s": 5.0},
        "GLa": {"gate": "midadv", "gate_a": 1.0, "sig_s": 10.0, "gate_wait_s": 5.0},
        # the clip's size by a signal at the decision
        "SM30": {"sig": "mid", "sig_s": 30.0, "sig_x": 1.0, "up": 2.0, "dn": 0.5},
        "SF5": {"sig": "flow", "sig_s": 5.0, "sig_x": 0.5, "up": 2.0, "dn": 0.5},
        "SI": {"sig": "imb", "sig_x": 0.7, "up": 2.0, "dn": 0.5},
        # round 2 (added while the screen ran, before its results were read)
        "TAv": {"clip_avg": 0.05},  # 5% of the day's average touch so far, 0.5x-2x the 5k clip
    }
    for v in out.values():
        v.setdefault("touch_lots", TOUCH_LOTS[root])
    return out


# Rates at which a signal rule sized a child up / down, per contract, measured on the out-of-screen
# read (runs/clip f1, RK, clock, all sizes and times pooled; ``clip_report.py diag``), for the
# matched random placebo ``_rsm``.
PLACEBO_RATES: dict[str, dict[str, tuple[float, float]]] = {
    "SI": {"ZN": (0.309, 0.413), "ZF": (0.272, 0.374), "ZB": (0.309, 0.379), "UB": (0.301, 0.367)},
}


def extra(root: str, name: str) -> dict[str, Any]:
    """Placebos and sensitivities of a finalist, by suffix: ``_l`` lag form (conserve=1),
    ``_h10`` / ``_h60`` displaced lots cancelled with a 10 / 60 s half-life, ``_nt`` no taker
    fills on landing, ``_d1`` / ``_d5`` the signal read 1 / 5 s late, ``_rnd`` a random gate."""
    base, _, suf = name.partition("_")
    kw = dict(variants(root)[base])
    if suf == "l":
        kw["conserve"] = 1
    elif suf in ("h10", "h60"):
        kw["conserve_half_s"] = float(suf[1:])
    elif suf == "nt":
        kw["no_take_join"] = True
    elif suf in ("d1", "d5"):
        kw["sig_lag_s"] = float(suf[1:])
    elif suf == "rsm":  # the same sizes at random, at the rule's own rates in this contract
        p_up, p_dn = PLACEBO_RATES[base][root]
        kw = {"sig": "rand", "p_up": p_up, "p_dn": p_dn, "up": kw["up"], "dn": kw["dn"]}
    elif suf.startswith("rs"):  # rs<up %>u<down %>: the same sizes at random, same rates
        up, dn = suf[2:].split("u")
        kw = {
            "sig": "rand",
            "p_up": int(up) / 100,
            "p_dn": int(dn) / 100,
            "up": kw.get("up", 2.0),
            "dn": kw.get("dn", 0.5),
        }
    elif suf.startswith("rnd"):  # rnd<share %>w<wait s>: wait the whole time after that share
        share, wait = suf[3:].split("w")
        kw = {"gate": "rand", "gate_a": int(share) / 100, "gate_wait_s": float(wait)}
    elif suf:
        raise ValueError(f"unknown suffix {suf!r}")
    return kw


def policies(root: str, names: list[str], worlds: list[str], times: list[int]) -> list[Policy]:
    lots_any = lots_for(root, 50.0)  # every size here is above 1.5 clips: B2 clips all of them
    out: list[Policy] = []
    for w in worlds:
        # PR (prints only) = the kind world's policy with strict eligibility and no arrival
        # credit at all, as scripts/playbook.py builds it
        kw: dict[str, Any] = {**STRICT, **NOX} if w == "PR" else {}
        bw = "full" if w == "PR" else w
        for d in times:
            if "B0" in names:
                b0 = dataclasses.replace(rule("B0", root, bw), timer=True, horizon_s=float(d), **kw)
                out.append(dataclasses.replace(b0, name=f"B0@{d}@{w}"))
            base = dataclasses.replace(b2(root, lots_any, d, bw), conserve=2, **kw)
            assert base.slice_lots == round(B2_CLIP_K * 1000 / DV01_USD[root])
            for name in names:
                if name != "B0":
                    out.append(as_clip(base, name=f"{name}@{d}@{w}", **extra(root, name)))
    return out


# (day, root, arrivals, keep rate, rule names, worlds, times, sizes, out dir, tag)
Job = tuple[str, str, str, float, str, str, str, str, str, str]


def one(job: Job) -> str:
    day, root, arr, rate, names, worlds, times, sizes, out_dir, tag = job
    if day not in dev_days():
        raise ValueError("development days only")
    out = Path(out_dir) / f"{tag}_{arr}_{day}_{root}.parquet"
    if out.is_file():
        return f"{day} {root} cached"
    t0 = time.time()
    recs = load_day(day, f"{root}.v.0").recs
    lots = [lots_for(root, float(s)) for s in sizes.split(",")]
    arrs = (
        arrivals(day, root, 2, 2, lots, 120.0)
        if arr == "time"
        else arrivals_on_ticks(day, root, arr, rate, lots)
    )
    pols = policies(root, names.split(","), worlds.split(","), [int(t) for t in times.split(",")])
    GATED.clear()
    SIZED.clear()
    orders = run_clip(
        recs,
        TICK[root],
        arrs,
        pols,
        latency_ns=1_000_000,
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
    )
    rows = []
    for o in orders:
        name, d, w = o.policy.name.split("@")
        done = o.started and o.rem <= 0
        rows.append(
            {
                "root": root,
                "day": day,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "lots": o.total,
                "rule": name,
                "allowed_s": int(d),
                "world": w,
                "cost_ticks": (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0)
                if done
                else float("nan"),
                "dur_s": (o.t_done - o.t_arr) / 1e9 if done else float("nan"),
                "timed_out": o.timed_out,
                "stopped": o.stopped,
                "n_join": o.n_join,
                "n_gated": len(GATED.get(id(o), ())),
                "n_up": SIZED.get(id(o), [0, 0, 0])[0],
                "n_dn": SIZED.get(id(o), [0, 0, 0])[1],
                **{f"lots_{k}": o.src.get(k, 0) for k in SOURCES},
            }
        )
    df = pd.DataFrame(rows)
    for c in ("rule", "world", "root", "day"):
        df[c] = df[c].astype("category")
    tmp = out.with_suffix(".tmp")
    df.to_parquet(tmp)
    tmp.rename(out)
    return f"{day} {root} {len(df)} rows {time.time() - t0:.0f}s"


def batch(
    out_dir: Path,
    tag: str,
    arr: str,
    days_kw: str,
    names: str,
    worlds: str,
    times: str,
    sizes: str,
    roots: list[str],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    days = {
        "screen": list(SCREEN_DAYS),
        "rest": [d for d in dev_days() if d not in SCREEN_DAYS],
        "all": dev_days(),
    }[days_kw]
    assert set(days) <= set(dev_days())
    rates = {r: 0.0 for r in roots}
    if arr != "time":  # the rate of the 17-day cells (scripts/playbook.py): the same arrivals
        for r in roots:
            n_slots = len(arrivals(dev_days()[0], r, 2, 2, [1], 120.0)) // 2
            rates[r] = keep_rate(dev_days(), r, arr, n_slots)
    jobs: list[Job] = [
        (d, r, arr, rates[r], names, worlds, times, sizes, str(out_dir), tag)
        for d in days
        for r in roots
    ]
    order = {"ZN": 0, "ZF": 1, "UB": 2, "ZB": 3}  # the slow contracts first
    jobs.sort(key=lambda j: order[j[1]])
    with ProcessPoolExecutor(int(os.environ.get("CLIP_WORKERS", "3"))) as ex:
        for msg in ex.map(one, jobs):
            print(msg, flush=True)


# ----- tables --------------------------------------------------------------------------------------
REF = {"time": REPO / "runs" / "playbook2", "move": REPO / "runs" / "playbook_tick" / "move"}
KEY = ["root", "day", "t_arr", "is_buy"]


def boot(d: pd.Series) -> tuple[float, float]:
    """95% interval of a mean, whole days resampled (scripts/playbook.py ``boot``)."""
    g = d.groupby(level="day", observed=True)
    tot, cnt = g.sum().to_numpy(), g.count().to_numpy()
    idx = np.random.default_rng(0).integers(len(tot), size=(4000, len(tot)))
    lo, hi = np.quantile(tot[idx].sum(axis=1) / cnt[idx].sum(axis=1), [0.025, 0.975])
    return float(lo), float(hi)


def worst5(v: pd.Series) -> float:
    return float(v.nlargest(max(1, round(0.05 * len(v)))).mean())


def load_mine(out_dir: Path, arr: str) -> pd.DataFrame:
    files = sorted(out_dir.glob(f"*_{arr}_*.parquet"))
    df = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    for c in ("rule", "world", "root", "day"):
        df[c] = df[c].astype(str)
    size_of = {(r, lots_for(r, s)): s for r in ROOTS for s in SIZES_K}
    df["size_k"] = [size_of[(r, int(n))] for r, n in zip(df["root"], df["lots"], strict=True)]
    df["col"] = df["rule"] + "@" + df["allowed_s"].astype(str)
    return df.drop_duplicates([*KEY, "col", "world", "size_k"], keep="last")


def cell(mine: pd.DataFrame, arr: str, world: str, size_k: float, col: str) -> pd.DataFrame:
    """orders x rules (cost and seconds) of one cell: my rules plus the stored B0, B2v and B2l
    of the same orders (scripts/playbook.py final family; equal to this engine's to the bit)."""
    m = mine[(mine["world"] == world) & (mine["size_k"] == size_k)]
    w = m.pivot(index=KEY, columns="col", values=col)
    ref = REF[arr] / f"final_{world}_{size_k:g}k.parquet"
    if ref.is_file():
        days = sorted(m["day"].unique())
        st = pd.read_parquet(ref, columns=[*KEY, "rule", col], filters=[("day", "in", days)])
        st["rule"] = st["rule"].astype(str)
        st["root"] = st["root"].astype(str)
        st["day"] = st["day"].astype(str)
        keep = [f"{r}@{t}" for r in ("B0", "B2v", "B2l") for t in TIMES_S]
        st = st[st["rule"].isin(keep)]
        s = st.pivot(index=KEY, columns="rule", values=col)
        s = s[[c for c in s.columns if c not in w.columns]]
        w = w.join(s, how="inner")
    return w


def table(
    out_dir: Path, arr: str, days_kw: str = "all", root: str = "", rules: str = ""
) -> pd.DataFrame:
    mine = load_mine(out_dir, arr)
    if days_kw == "screen":
        mine = mine[mine["day"].isin(SCREEN_DAYS)]
    elif days_kw == "rest":
        mine = mine[~mine["day"].isin(SCREEN_DAYS)]
    if root:
        mine = mine[mine["root"] == root]
    if rules:
        keep = set(rules.split(",")) | {"B0", "B2v", "B2l"}
        mine = mine[mine["rule"].isin(keep)]
    rows = []
    for (world, size_k), _ in mine.groupby(["world", "size_k"]):
        w = cell(mine, arr, world, size_k, "cost_ticks")
        dur = cell(mine, arr, world, size_k, "dur_s")
        n0 = len(w)
        w = w.dropna()
        dur = dur.loc[w.index]
        for col in sorted(w.columns):
            name, d = col.split("@")
            if f"B2v@{d}" not in w.columns or f"B0@{d}" not in w.columns:
                continue
            x = w[col]
            d2, d0 = x - w[f"B2v@{d}"], x - w[f"B0@{d}"]
            lo2, hi2 = boot(d2)
            lo0, hi0 = boot(d0)
            per_day = d2.groupby(level="day").mean()
            rows.append(
                {
                    "arr": arr,
                    "days_kw": days_kw,
                    "root": root or "all",
                    "world": world,
                    "size_k": size_k,
                    "allowed_s": int(d),
                    "rule": name,
                    "n": len(x),
                    "days": len(per_day),
                    "dropped": n0 - len(w),
                    "cost": x.mean(),
                    "minus_B2v": d2.mean(),
                    "lo_B2v": lo2,
                    "hi_B2v": hi2,
                    "days_cheaper": int((per_day < 0).sum()),
                    "minus_B0": d0.mean(),
                    "lo_B0": lo0,
                    "hi_B0": hi0,
                    "cut_vs_B0": 1 - x.mean() / w[f"B0@{d}"].mean(),
                    "p2tick": (x >= 2.0).mean(),
                    "w5": worst5(x),
                    "dur_mean": dur[col].mean(),
                    "dur_p90": dur[col].quantile(0.9),
                    "per_day_minus_B2v": ";".join(f"{v:+.4f}" for v in per_day.to_numpy()),
                }
            )
    return pd.DataFrame(rows)


def trials(out_dir: Path, date: str) -> None:
    """One ledger row per rule and cell (research/trials.csv columns), from table_*.csv."""
    rows = []
    for f in sorted(out_dir.glob("table_*.csv")):
        t = pd.read_csv(f)
        for r in t.itertuples():
            ident = (
                f"EXEC-CLIP-{r.arr}_{r.days_kw}_{r.root}_{r.world}_{r.size_k:g}k-"
                f"{r.rule}@{r.allowed_s}"
            )
            value = (
                f"{r.cost:.4f} / {r.minus_B2v:+.4f} [{r.lo_B2v:+.4f}, {r.hi_B2v:+.4f}] / "
                f"{r.minus_B0:+.4f} [{r.lo_B0:+.4f}, {r.hi_B0:+.4f}] / "
                f"{100 * r.p2tick:.2f} / {r.w5:.3f} / {r.dur_mean:.0f}"
            )
            if r.rule == "B0":
                form = "the desk's rule as replayed (one child; the stress moves it <= 0.0002)"
            elif r.rule == "B2l" or str(r.rule).endswith("_l"):
                form = "traded volume conserved, lag form (conserve=1)"
            else:
                form = "traded volume conserved, hold form (conserve=2)"
            notes = (
                f"{form}, {r.world} world, {r.size_k:g}k, "
                f"{r.allowed_s} s allowed, arrivals {r.arr}, n={r.n}, {r.days} dev days, "
                f"cheaper than B2v on {r.days_cheaper} days; per-day minus B2v: "
                f"{r.per_day_minus_B2v}. scripts/clip_sim.py. Development days, exploratory."
            )
            rows.append(
                {
                    "date": date,
                    "id": ident,
                    "contract": "FIFO4" if r.root == "all" else r.root,
                    "window": f"dev {r.days}d, exchange clock, 1 ms",
                    "model_or_policy": r.rule,
                    "metric": "cost ticks / minus B2v [95% by day] / minus B0 [95%] / "
                    ">=2 ticks % / worst 5% mean / mean s",
                    "value": value,
                    "notes": notes,
                }
            )
    pd.DataFrame(rows).to_csv(out_dir / "trials.csv", index=False)
    print(len(rows), "rows ->", out_dir / "trials.csv")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "run":
        # run <out> <tag> <arr> <days=screen|rest|all> <names> <worlds> <times> <sizes> [roots]
        roots = argv[9].split(",") if len(argv) > 9 else list(ROOTS)
        batch(Path(argv[1]), *argv[2:9], roots)  # type: ignore[arg-type]
    elif cmd == "trials":
        trials(Path(argv[1]), argv[2])
    elif cmd == "table":
        # table <out> <arr> [days=all|screen|rest] [root] [rules]
        days_kw = argv[3] if len(argv) > 3 else "all"
        root = argv[4] if len(argv) > 4 and argv[4] != "all" else ""
        rules = argv[5] if len(argv) > 5 else ""
        t = table(Path(argv[1]), argv[2], days_kw, root, rules)
        pd.set_option("display.width", 250)
        pd.set_option("display.max_rows", 1000)
        show = t.drop(columns=["per_day_minus_B2v", "arr", "days_kw", "root"])
        print(show.round(4).to_string(index=False))
        tag = f"{argv[2]}_{days_kw}" + (f"_{root}" if root else "")
        t.to_csv(Path(argv[1]) / f"table_{tag}.csv", index=False)
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
