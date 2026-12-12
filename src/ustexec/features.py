"""Causal top-of-book features for the "will the far side clear first" model (wave 2).

All features are computed from the book and from decayed flow counters updated with records whose
``ts_recv`` is at or before the decision time. Flow counters (adds, cancels and trades at each
side's best price) decay with time constant ``TAU_NS``.

Features are expressed from the point of view of a resting order on the ``own`` side (a buy rests on
the bid; its far side is the ask), so one model serves buys and sells.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ustexec.book import Book

TAU_NS = 200_000_000  # 200 ms

FEATURES = (
    "imb",  # own / (own + far) at the touch (B0's quantity)
    "log_far",
    "log_own",
    "log_n_far",
    "log_n_own",
    "far_top_share",  # largest single order / far queue
    "log_trade_far",  # decayed aggressive volume against the far touch
    "log_trade_own",
    "log_cancel_far",
    "log_cancel_own",
    "log_add_far",
    "log_add_own",
    "far_drain",  # (trade_far + cancel_far - add_far) / (far + 1)
    "own_drain",
    "spread_ticks",
    "log_ms_since_move",
)


@dataclass(slots=True)
class Flow:
    """Decayed add, cancel and trade volume at the best price, per side (True = bid)."""

    tau_ns: int = TAU_NS
    t: dict[bool, int] = field(default_factory=lambda: {True: 0, False: 0})
    add: dict[bool, float] = field(default_factory=lambda: {True: 0.0, False: 0.0})
    cancel: dict[bool, float] = field(default_factory=lambda: {True: 0.0, False: 0.0})
    trade: dict[bool, float] = field(default_factory=lambda: {True: 0.0, False: 0.0})

    def _decay(self, side: bool, ts: int) -> None:
        dt = ts - self.t[side]
        if dt > 0:
            f = math.exp(-dt / self.tau_ns)
            self.add[side] *= f
            self.cancel[side] *= f
            self.trade[side] *= f
            self.t[side] = ts

    def on(self, kind: str, side: bool, size: int, ts: int) -> None:
        self._decay(side, ts)
        if kind == "add":
            self.add[side] += size
        elif kind == "cancel":
            self.cancel[side] += size
        else:
            self.trade[side] += size

    def get(self, side: bool, ts: int) -> tuple[float, float, float]:
        self._decay(side, ts)
        return self.add[side], self.cancel[side], self.trade[side]


def features(
    book: Book, flow: Flow, own_is_bid: bool, ts: int, last_move_ts: int, tick: int
) -> list[float]:
    """Feature vector (order of ``FEATURES``) for an order resting on side ``own_is_bid``."""
    bb, ba = book.best_bid, book.best_ask
    own_px, far_px = (bb, ba) if own_is_bid else (ba, bb)
    own_lvl = (book.bids if own_is_bid else book.asks).get(own_px)
    far_lvl = (book.asks if own_is_bid else book.bids).get(far_px)
    own_q = own_lvl.qty if own_lvl else 0
    far_q = far_lvl.qty if far_lvl else 0
    n_own = len(own_lvl.orders) if own_lvl else 0
    n_far = len(far_lvl.orders) if far_lvl else 0
    top = max(far_lvl.orders.values()) if far_lvl and far_lvl.orders else 0
    a_f, c_f, t_f = flow.get(not own_is_bid, ts)
    a_o, c_o, t_o = flow.get(own_is_bid, ts)
    tot = own_q + far_q
    return [
        own_q / tot if tot else 0.5,
        math.log1p(far_q),
        math.log1p(own_q),
        math.log1p(n_far),
        math.log1p(n_own),
        top / far_q if far_q else 1.0,
        math.log1p(t_f),
        math.log1p(t_o),
        math.log1p(c_f),
        math.log1p(c_o),
        math.log1p(a_f),
        math.log1p(a_o),
        (t_f + c_f - a_f) / (far_q + 1),
        (t_o + c_o - a_o) / (own_q + 1),
        (ba - bb) / tick if bb and ba else 1.0,
        math.log1p(max(0, ts - last_move_ts) / 1e6),
    ]
