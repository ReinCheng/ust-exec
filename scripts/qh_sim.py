"""Queue-reactive crossing (qh, swarm 2026-12-14): a simulator subclass that logs order states and
fills, and a rule that crosses when a fitted model says that waiting is dearer than crossing now.

Nothing in ``src/ustexec/sim.py`` is edited: ``QHSim`` subclasses ``Sim`` and ``run_qh`` swaps it
into ``ustexec.sim`` for the duration of one replay (one replay per worker process).

Logging (``CTX.log_names``): for each logged policy, at the first decision after every grid mark
(``GRID_S`` by time allowed) while the order rests and no action is in flight, one row of the
order's state (``state_row``: the same function the rule uses at decision time, so a model fitted
on the log sees exactly what the rule sees). Every fill of a logged order is kept (time, price,
lots, passive or not), and the top of the book at every change (observer), so that the outcome
after each logged state (passive fill at its place, left behind, far queue gone, next mid move,
cost of the rest of the order) can be computed afterwards (``scripts/qh_fit.py``).

The rule (``CTX.qh``: policy name -> (model, margin)): at every decision of an order that rests at
the touch, whose remainder the far touch can absorb, the model predicts the expected cost of the
rest of the order if it keeps waiting (ticks per lot, measured from our touch price now); crossing
now costs the spread. The order crosses (a limit at the far touch, as B0's cross) when the
predicted cost of waiting exceeds the spread by more than the margin. The base policy's own
crosses (B2's time-left cross) stay.

Causality: every input is the book, the flow counters and the order's own state at the decision,
as the simulator holds them at that time; models are cross-fitted by day (the day replayed is
never in the model's training days).
"""

from __future__ import annotations

import math
import os
import sys
from array import array
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

import ustexec.sim as S
from ustexec.features import features

REPO = Path(__file__).resolve().parents[1]
NY = ZoneInfo("America/New_York")
# median size of the touch in lots, development days 08:00-15:00 NY (scripts/touch_liquidity.py)
TOUCH_LOTS = {"ZT": 1512, "ZF": 920, "ZN": 1687, "ZB": 584, "UB": 429}
ROOT_CODE = {"ZN": 0, "ZF": 1, "ZB": 2, "UB": 3, "ZT": 4}
# logging grid (seconds between logged states of one order) by time allowed
MODEL_SET = os.environ.get(
    "QH_MODELS", "models"
)  # which fold models the replay loads (scripts/qh_run.py model_fn)
GRID_S = {30: 1.0, 60: 2.0, 120: 3.0, 300: 5.0, 900: 10.0, 1800: 10.0}

# Inputs of every model, in order (state_row). The own-side share of the touch (imb) is an input
# only: no table may show crossing rates against it (it would reveal the desk's threshold).
STATE = (
    "tau_s",  # time left before the deadline sweep
    "log_tau",
    "since_s",  # time since the parent arrived
    "rem",  # lots left
    "rem_rel",  # lots left / the contract's median touch size
    "rem_over_far",  # lots left / far touch size
    "ahead_rel",  # lots ahead of us / median touch size
    "ahead_frac",  # lots ahead / real lots at our price (0 = front)
    "behind_rel",  # real lots behind us / median touch size
    "own_rel",  # real lots at our side's best / median touch size
    "far_rel",  # lots at the far touch / median touch size
    "far2_rel",  # lots one tick beyond the far touch / median touch size
    "spread_ticks",
    "at_touch",  # our price is our side's best price
    "imb",  # own-side share of the touch, our shown size included (PRIVATE in tables)
    "filled_frac",
    "n_join",
    "n_moves",
    "hour",  # New York time of day, hours
    "root",
    "log_trade_far",  # decayed (200 ms) traded volume against the far touch, log1p
    "log_trade_own",
    "log_cancel_far",
    "log_cancel_own",
    "log_add_far",
    "log_add_own",
    "far_drain",
    "own_drain",
    "log_ms_since_move",
    "far_top_share",
    "log_n_far",
    "log_n_own",
    "rate_own_5s",  # lots traded at our side's best over the last 5 s / median touch size
    "rate_far_5s",
)
# indices into ustexec.features.FEATURES
_FI = {
    "log_trade_far": 6,
    "log_trade_own": 7,
    "log_cancel_far": 8,
    "log_cancel_own": 9,
    "log_add_far": 10,
    "log_add_own": 11,
    "far_drain": 12,
    "own_drain": 13,
    "log_ms_since_move": 15,
    "far_top_share": 5,
    "log_n_far": 3,
    "log_n_own": 4,
}


@dataclass
class Ctx:
    root: str = "ZN"
    day: str = ""
    log_names: set[str] = field(default_factory=set)
    grid_ns: dict[str, int] = field(default_factory=dict)  # policy name -> grid
    qh: dict[str, tuple[Any, float, float]] = field(
        default_factory=dict
    )  # name -> (model, margin, gate_s)
    snaps: list[tuple[int, int, list[float], tuple[Any, ...]]] = field(default_factory=list)
    fills: list[tuple[int, int, int, int, int]] = field(default_factory=list)
    next_snap: dict[int, int] = field(default_factory=dict)
    cur_ts: int = 0
    tob: list[array] = field(default_factory=lambda: [array("q") for _ in range(5)])
    last_tob: tuple[int, int, int, int] = (0, 0, 0, 0)
    t0: int = 0  # 00:00 New York of the day, ns
    win: tuple[int, int] = (0, 1 << 62)  # top of book kept inside this window only
    # traded volume at each side's best price, 5 s window: (ts, lots) ring per side
    tr_t: dict[bool, list[int]] = field(default_factory=lambda: {True: [], False: []})
    tr_q: dict[bool, list[int]] = field(default_factory=lambda: {True: [], False: []})
    n_pred: int = 0
    # name -> (P(open at the deadline) model, cut, B0's threshold, gate s): the urgency rule
    qf: dict[str, tuple[Any, float, float, float]] = field(default_factory=dict)
    n_calls: dict[str, int] = field(default_factory=dict)
    # lazy evaluation (speed): skip the model for lazy_ns after a prediction that was more than
    # lazy_gap below the order's margin (cut); 0 = evaluate at every decision (the exact rule)
    lazy_ns: int = 0
    lazy_gap: float = 0.15
    last_pred: dict[int, tuple[int, float]] = field(default_factory=dict)
    pre_imb: float = 0.0  # value rules: evaluate the model only from this own-side share
    placebo: dict[str, tuple[str, float]] = field(default_factory=dict)  # name -> (kind, x)
    hist: dict[int, list[tuple[int, float]]] = field(default_factory=dict)
    rng: Any = field(default_factory=lambda: np.random.default_rng(11))
    n_cross: dict[str, int] = field(default_factory=dict)
    decide_log: list[tuple[int, int, float, list[float]]] = field(default_factory=list)


CTX = Ctx()


def _rate(side: bool, ts: int) -> float:
    t, q = CTX.tr_t[side], CTX.tr_q[side]
    lo = ts - 5_000_000_000
    k = 0
    while k < len(t) and t[k] < lo:
        k += 1
    if k:
        del t[:k]
        del q[:k]
    return float(sum(q))


class QHSim(S.Sim):  # type: ignore[misc]
    """``Sim`` with state logging, fill logging and the queue-reactive cross."""

    def on_fill(self, oid: int, is_bid: bool, px: int, size: int, ts: int = 0) -> None:
        CTX.cur_ts = ts
        bk = self.book
        if px == (bk.best_bid if is_bid else bk.best_ask):
            t, q = CTX.tr_t[is_bid], CTX.tr_q[is_bid]
            t.append(ts)
            q.append(size)
            if len(t) > 4096:
                _rate(is_bid, ts)
        super().on_fill(oid, is_bid, px, size, ts)

    def on_cross_add(self, *a: Any, **k: Any) -> None:
        if len(a) >= 6:
            CTX.cur_ts = int(a[5])
        super().on_cross_add(*a, **k)

    def _fill(self, o: S.VOrder, px: int, q: int, passive: bool, src: str = "") -> None:
        if o.policy.name in CTX.log_names:
            q2 = min(q, o.rem)
            if q2 > 0:
                t = self.act_t or CTX.cur_ts or self.now
                CTX.fills.append((id(o), t, px, q2, int(passive)))
        super()._fill(o, px, q, passive, src)

    def state_row(self, o: S.VOrder, ts: int) -> list[float] | None:
        """The order's state at a decision (inputs of every qh model), or None without a book."""
        bk = self.book
        bb, ba = bk.best_bid, bk.best_ask
        if bb == 0 or ba == 0:
            return None
        tick = self.tick
        own_px, far_px = (bb, ba) if o.is_buy else (ba, bb)
        own_q = bk.level_qty(o.is_buy, own_px)
        far_q = bk.level_qty(not o.is_buy, far_px)
        far2 = bk.level_qty(not o.is_buy, far_px + (tick if o.is_buy else -tick))
        p = o.policy
        shown = o.disp if o.disp > 0 else o.rem
        at_touch = o.rest_px == own_px
        mine = shown if (p.include_own and at_touch) else 0
        den = own_q + mine + far_q
        imb = (own_q + mine) / den if den else 0.5
        touch = TOUCH_LOTS[CTX.root]
        tau = p.horizon_s - (ts - o.t_arr) / 1e9
        ahead = o.ahead_qty if o.rest_px else own_q
        lvl = bk.level_qty(o.is_buy, o.rest_px) if o.rest_px else own_q
        f = features(bk, self.flow, o.is_buy, ts, self.last_move_ts, tick)
        hour = (ts - CTX.t0) / 3.6e12
        return [
            tau,
            math.log(max(tau, 0.01)),
            (ts - o.t_arr) / 1e9,
            float(o.rem),
            o.rem / touch,
            o.rem / max(far_q, 1),
            ahead / touch,
            ahead / max(lvl, 1),
            max(lvl - ahead, 0) / touch,
            own_q / touch,
            far_q / touch,
            far2 / touch,
            (ba - bb) / tick,
            float(at_touch),
            imb,
            1.0 - o.rem / o.total,
            float(o.n_join),
            float(o.n_moves),
            hour,
            float(ROOT_CODE[CTX.root]),
            *(f[_FI[k]] for k in STATE[20:32]),
            _rate(o.is_buy, ts) / touch,
            _rate(not o.is_buy, ts) / touch,
        ]

    def _decide(self, o: S.VOrder, ts: int) -> None:
        name = o.policy.name
        if (
            name in CTX.log_names
            and o.rest_px
            and not o.pend_kind
            and o.started
            and ts >= CTX.next_snap.get(id(o), 0)
        ):
            CTX.next_snap[id(o)] = ts + CTX.grid_ns[name]
            row = self.state_row(o, ts)
            if row is not None:
                bk = self.book
                own_px = bk.best_bid if o.is_buy else bk.best_ask
                far_px = bk.best_ask if o.is_buy else bk.best_bid
                CTX.snaps.append((id(o), ts, row, (o.rest_px, own_px, far_px, o.cash, o.rem)))
        super()._decide(o, ts)

    def _cross_now(
        self, o: S.VOrder, ts: int, imb: float, far_q: int, far_px: int, own_px: int
    ) -> bool:
        if super()._cross_now(o, ts, imb, far_q, far_px, own_px):
            return True
        name = o.policy.name
        spec = CTX.qh.get(name)
        qf = CTX.qf.get(name)
        if (spec is None and qf is None) or o.rest_px != own_px or o.rem > far_q:
            return False
        tau = o.policy.horizon_s - (ts - o.t_arr) / 1e9
        if qf is not None:
            # fill-probability urgency: B0's imbalance cross, with B2's three thresholds, switched
            # on by the predicted chance that the order is still open at the deadline
            model, c, theta, gate_s = qf
            if imb < theta - 0.2 or (gate_s > 0 and tau > gate_s):
                return False
            if CTX.lazy_ns:
                last = CTX.last_pred.get(id(o))
                if last is not None and ts - last[0] < CTX.lazy_ns and last[1] < c - CTX.lazy_gap:
                    return False
            row = self.state_row(o, ts)
            if row is None:
                return False
            CTX.n_pred += 1
            ps = float(model(row))
            CTX.last_pred[id(o)] = (ts, ps)
            th = 9.0
            for cut, add in ((c, 0.0), ((1 + c) / 2, -0.1), ((3 + c) / 4, -0.2)):
                if ps >= cut:
                    th = theta + add
            if imb >= th:
                CTX.n_cross[name] = CTX.n_cross.get(name, 0) + 1
                CTX.decide_log.append((id(o), ts, ps, row))
                return True
            return False
        model, margin, gate_s = spec  # type: ignore[misc]
        if gate_s > 0 and tau > gate_s:
            return False
        if CTX.pre_imb > 0 and imb < CTX.pre_imb:
            return False
        pl = CTX.placebo.get(name)
        if pl is not None and pl[0] == "rand":  # no information: fire at random, no model call
            CTX.n_calls[name] = CTX.n_calls.get(name, 0) + 1
            if CTX.rng.random() < pl[1]:
                CTX.n_cross[name] = CTX.n_cross.get(name, 0) + 1
                return True
            return False
        if CTX.lazy_ns:
            last = CTX.last_pred.get(id(o))
            if last is not None and ts - last[0] < CTX.lazy_ns and last[1] < margin - CTX.lazy_gap:
                return False
        row = self.state_row(o, ts)
        if row is None:
            return False
        CTX.n_pred += 1
        CTX.n_calls[name] = CTX.n_calls.get(name, 0) + 1
        edge = float(model(row))  # predicted saving of crossing now, ticks per lot left
        CTX.last_pred[id(o)] = (ts, edge)
        if pl is not None:
            kind, x = pl
            if kind == "rand":  # (handled above)
                fire = False
            else:  # the prediction made at least x seconds earlier for this order
                hist = CTX.hist.setdefault(id(o), [])
                hist.append((ts, edge))
                lim = ts - int(x * 1e9)
                old = [e for t, e in hist if t <= lim]
                fire = bool(old) and old[-1] > margin
                if len(hist) > 2000:
                    del hist[: len(hist) - 2000]
        else:
            fire = edge > margin
        if fire:
            CTX.n_cross[name] = CTX.n_cross.get(name, 0) + 1
            CTX.decide_log.append((id(o), ts, edge, row))
            return True
        return False


def observer(sim: S.Sim, ts: int) -> bool:
    if ts < CTX.win[0] or ts > CTX.win[1]:
        return False
    bk = sim.book
    bb, ba = bk.best_bid, bk.best_ask
    if bb and ba:
        row = (bb, ba, bk.level_qty(True, bb), bk.level_qty(False, ba))
        if row != CTX.last_tob:
            CTX.last_tob = row
            for c, v in zip(CTX.tob, (ts, *row), strict=True):
                c.append(v)
    return False


def reset(root: str, day: str) -> None:
    global CTX
    CTX = Ctx(root=root, day=day)
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    CTX.t0 = int(d.timestamp() * 1e9)
    CTX.win = (CTX.t0 + int(7.9 * 3.6e12), CTX.t0 + int(15.6 * 3.6e12))
    # make the module-level name seen by QHSim methods point at the new context
    sys.modules[__name__].CTX = CTX


def run_qh(*args: Any, **kw: Any) -> list[S.VOrder]:
    """``ustexec.sim.run`` with ``QHSim`` in place of ``Sim`` (and the top-of-book observer)."""
    old = S.Sim
    S.Sim = QHSim
    try:
        return S.run(*args, observer=observer, **kw)
    finally:
        S.Sim = old


def tob_frame() -> np.ndarray:
    return np.column_stack([np.frombuffer(c, dtype=np.int64) for c in CTX.tob])
