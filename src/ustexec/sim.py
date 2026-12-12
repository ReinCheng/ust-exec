"""Replay virtual child orders through a real MBO book under FIFO, with explicit latency.

Conservative fill rules (AGENTS.md rule 5):
- A resting virtual order joins the back of its price level. It advances only when orders that
  were ahead of it are filled or cancelled (a size increase or price change of an order ahead
  sends that order behind us, as CME priority does).
- It fills only from real fills at its price on orders that are behind it, after everything
  ahead is gone, or from fills at worse prices (a trade-through must have hit it first). Each
  real fill can fill it by at most that fill's size.
- Aggressive orders take displayed depth only; liquidity an order took is remembered (per order,
  per level) so that order cannot take it twice. Virtual orders are independent experiments: they
  do not compete with each other and do not change the real book (no impact on others).
- Decisions see the book at the last record of each exchange event (F_LAST); an action takes
  effect ``latency_ns`` later.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ustexec.book import F_LAST, Book, Level


@dataclass(frozen=True, slots=True)
class Policy:
    name: str
    theta: float  # cross when own-side share of the touch >= theta
    stop_ticks: float  # adverse microprice move from entry that triggers a market sweep
    include_own: bool = True  # count our own resting size in the own-side queue
    keep_on_miss: bool = (
        False  # after the price moves away, keep the old order instead of re-joining
    )
    size_k: float = 0.0  # also cross when the far queue <= size_k * remaining (0 = off)
    horizon_s: float = 1800.0  # sweep whatever is left after this long
    oracle: bool = (
        False  # DIAGNOSTIC ONLY (look-ahead): cross iff the next mid move goes against us
    )


@dataclass(slots=True)
class VOrder:
    policy: Policy
    is_buy: bool
    total: int
    t_arr: int
    rem: int = 0
    mid0: float = 0.0
    micro0: float = 0.0
    cash: float = 0.0  # sum of price * qty (price in ticks)
    passive_qty: int = 0
    rest_px: int = 0  # 0 = not resting
    ahead: dict[int, int] = field(default_factory=dict)
    ahead_qty: int = 0
    pend_kind: str = ""
    pend_t: int = 0
    pend_px: int = 0
    n_ioc: int = 0
    n_miss: int = 0
    n_join: int = 0
    stopped: bool = False
    timed_out: bool = False
    t_done: int = 0
    started: bool = False
    taken: dict[tuple[bool, int], tuple[int, int]] = field(
        default_factory=dict
    )  # own ledger: (is_bid, px) -> (id(level), qty)

    @property
    def done(self) -> bool:
        return self.rem <= 0 and self.started


@dataclass(slots=True)
class Sim:
    tick: int
    latency_ns: int
    book: Book = field(default_factory=Book)
    orders: list[VOrder] = field(default_factory=list)
    active: list[VOrder] = field(default_factory=list)
    owners: dict[int, list[VOrder]] = field(
        default_factory=dict
    )  # real order id -> orders it is ahead of
    dirty: bool = False  # an order changed (fill or arrival) since the last decision pass
    next_pend: int = 1 << 62  # earliest pending action time
    next_dir: int = 0  # look-ahead for the oracle bound: sign of the next mid change after now

    # ----- liquidity taking -------------------------------------------------------------------
    def _avail(self, o: VOrder, is_bid: bool, px: int, lvl: Level) -> int:
        t = o.taken.get((is_bid, px))
        used = t[1] if t is not None and t[0] == id(lvl) else 0
        return max(0, lvl.qty - used)

    def _take(self, o: VOrder, is_bid: bool, px: int, lvl: Level, q: int) -> None:
        t = o.taken.get((is_bid, px))
        used = t[1] if t is not None and t[0] == id(lvl) else 0
        o.taken[(is_bid, px)] = (id(lvl), used + q)

    def _sweep(self, o: VOrder, limit: int | None) -> int:
        """Take far-side depth up to ``limit`` (None = market). Returns quantity filled."""
        far_bid = not o.is_buy
        side = self.book.bids if far_bid else self.book.asks
        got = 0
        last = 0
        for px in self.book.prices(far_bid):
            if limit is not None and (px > limit if o.is_buy else px < limit):
                break
            lvl = side[px]
            q = min(o.rem, self._avail(o, far_bid, px, lvl))
            if q > 0:
                self._take(o, far_bid, px, lvl, q)
                self._fill(o, px, q, passive=False)
                got += q
            last = px
            if o.rem <= 0:
                break
        if limit is None and o.rem > 0:  # book exhausted: charge one tick beyond the last level
            worst = (last + self.tick) if o.is_buy else (last - self.tick)
            self._fill(o, worst, o.rem, passive=False)
        return got

    # ----- resting ----------------------------------------------------------------------------
    def _fill(self, o: VOrder, px: int, q: int, passive: bool) -> None:
        q = min(q, o.rem)
        if q <= 0:
            return
        self.dirty = True
        o.cash += px / self.tick * q
        o.rem -= q
        if passive:
            o.passive_qty += q

    def _cancel_rest(self, o: VOrder) -> None:
        for oid in o.ahead:
            lst = self.owners.get(oid)
            if lst is not None:
                try:
                    lst.remove(o)
                except ValueError:
                    pass
                if not lst:
                    del self.owners[oid]
        o.ahead = {}
        o.ahead_qty = 0
        o.rest_px = 0

    def _join(self, o: VOrder) -> None:
        self._cancel_rest(o)
        px = self.book.best_bid if o.is_buy else self.book.best_ask
        if px == 0:
            return
        lvl = (self.book.bids if o.is_buy else self.book.asks)[px]
        o.rest_px = px
        o.ahead = dict(lvl.orders)
        o.ahead_qty = lvl.qty
        o.n_join += 1
        for oid in o.ahead:
            self.owners.setdefault(oid, []).append(o)

    # ----- feed handlers ----------------------------------------------------------------------
    def on_fill(self, oid: int, is_bid: bool, px: int, size: int) -> None:
        """A real resting order (side is_bid) was filled at px."""
        for o in self.active:
            if o.rest_px == 0 or o.is_buy != is_bid or o.rem <= 0:
                continue
            if px == o.rest_px:
                if oid in o.ahead:
                    cut = min(size, o.ahead[oid])
                    o.ahead[oid] -= cut
                    o.ahead_qty -= cut
                elif o.ahead_qty <= 0:
                    self._fill(o, o.rest_px, size, passive=True)
            elif (px < o.rest_px) if o.is_buy else (px > o.rest_px):
                self._fill(o, o.rest_px, size, passive=True)

    def on_change(self, oid: int, new_size: int) -> None:
        """After a Cancel or Modify: ``new_size`` is the size that keeps its priority (0 if none)."""
        lst = self.owners.get(oid)
        if not lst:
            return
        for o in lst:
            have = o.ahead.get(oid, 0)
            keep = min(have, new_size)
            o.ahead_qty -= have - keep
            if keep > 0:
                o.ahead[oid] = keep
            else:
                o.ahead.pop(oid, None)
        if new_size <= 0:
            del self.owners[oid]

    # ----- decisions --------------------------------------------------------------------------
    def _start(self, o: VOrder) -> None:
        bb, ba = self.book.best_bid, self.book.best_ask
        bq, aq = self.book.level_qty(True, bb), self.book.level_qty(False, ba)
        o.rem = o.total
        o.mid0 = (bb + ba) / 2 / self.tick
        o.micro0 = (bb * aq + ba * bq) / (aq + bq) / self.tick if aq + bq else o.mid0
        o.started = True

    def _execute_pending(self, o: VOrder, ts: int) -> None:
        kind = o.pend_kind
        o.pend_kind = ""
        if kind == "ioc":
            keep = o.policy.keep_on_miss and o.rest_px != 0
            if not keep:
                self._cancel_rest(o)
            o.n_ioc += 1
            got = self._sweep(o, o.pend_px)
            if o.rem > 0:
                if got == 0:
                    o.n_miss += 1
                if not keep:
                    o.pend_kind, o.pend_t = "join", ts + self.latency_ns
        elif kind == "sweep":
            self._cancel_rest(o)
            self._sweep(o, None)
        elif kind == "join":
            self._join(o)

    def _decide(self, o: VOrder, ts: int) -> None:
        p = o.policy
        bk = self.book
        bb, ba = bk.best_bid, bk.best_ask
        if bb == 0 or ba == 0:
            return
        bq, aq = bk.level_qty(True, bb), bk.level_qty(False, ba)
        own_px, far_px = (bb, ba) if o.is_buy else (ba, bb)
        own_q, far_lvl = (bq, bk.asks[ba]) if o.is_buy else (aq, bk.bids[bb])
        far_q = self._avail(o, not o.is_buy, far_px, far_lvl)
        mine = o.rem if (p.include_own and o.rest_px == own_px) else 0
        denom = own_q + mine + far_q
        imb = (own_q + mine) / denom if denom else 0.5
        micro = (
            (bb * aq + ba * bq) / (aq + bq) / self.tick if aq + bq else (bb + ba) / 2 / self.tick
        )
        adverse = (micro - o.micro0) if o.is_buy else (o.micro0 - micro)
        if adverse >= p.stop_ticks:
            o.stopped = True
            o.pend_kind, o.pend_t = "sweep", ts + self.latency_ns
        elif ts - o.t_arr >= int(p.horizon_s * 1e9):
            o.timed_out = True
            o.pend_kind, o.pend_t = "sweep", ts + self.latency_ns
        elif p.oracle:
            against = (self.next_dir > 0) if o.is_buy else (self.next_dir < 0)
            if against:
                o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self.latency_ns, far_px
            elif o.rest_px != own_px:
                o.pend_kind, o.pend_t = "join", ts + self.latency_ns
        elif imb >= p.theta or (p.size_k > 0 and far_q <= p.size_k * o.rem):
            o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self.latency_ns, far_px
        elif o.rest_px == 0:
            o.pend_kind, o.pend_t = "join", ts + self.latency_ns
        elif o.rest_px != own_px and not p.keep_on_miss:
            moved_away = (own_px > o.rest_px) if o.is_buy else (own_px < o.rest_px)
            if moved_away:
                o.pend_kind, o.pend_t = "join", ts + self.latency_ns

    def exec_due(self, ts: int) -> None:
        """Run actions that reach the exchange at or before ``ts``, before that event is applied."""
        nxt = 1 << 62
        for o in self.active:
            if o.pend_kind and o.pend_t <= ts:
                self._execute_pending(o, ts)
                self.dirty = True
            if o.pend_kind and o.pend_t < nxt:
                nxt = o.pend_t
        self.next_pend = nxt

    def step(self, ts: int, tob_changed: bool) -> None:
        if not tob_changed and not self.dirty and ts < self.next_pend:
            return
        self.dirty = False
        nxt = 1 << 62
        still: list[VOrder] = []
        for o in self.active:
            if not o.started:
                if self.book.best_bid == 0 or self.book.best_ask == 0:
                    still.append(o)
                    continue
                self._start(o)
            if o.pend_kind and ts >= o.pend_t:
                self._execute_pending(o, ts)
            if o.rem > 0 and not o.pend_kind:
                self._decide(o, ts)
                if o.pend_kind and o.pend_t <= ts:
                    self._execute_pending(o, ts)
            if o.rem > 0:
                still.append(o)
                if o.pend_kind and o.pend_t < nxt:
                    nxt = o.pend_t
            else:
                o.t_done = ts
                self._cancel_rest(o)
        self.active = still
        self.next_pend = nxt


def run(
    recs: np.ndarray,
    tick: int,
    arrivals: list[tuple[int, bool, int]],
    policies: list[Policy],
    latency_ns: int = 1_000_000,
    next_dir: np.ndarray | None = None,
) -> list[VOrder]:
    """Replay one instrument-day. ``arrivals`` = (ts_recv ns, is_buy, contracts), sorted by time.

    ``next_dir`` (one value per exchange event) is look-ahead information used only by the
    diagnostic oracle policy; see ``next_mid_dir``.
    """
    sim = Sim(tick=tick, latency_ns=latency_ns)
    book = sim.book
    act = recs["action"]
    side = recs["side"]
    oid_a = recs["order_id"].astype(np.int64)
    px_a = recs["price"]
    sz_a = recs["size"].astype(np.int64)
    fl = recs["flags"]
    ts_a = recs["ts_recv"].astype(np.int64)
    pending = sorted(arrivals)
    nxt = 0
    last_tob: tuple[int, int, int, int] = (0, 0, 0, 0)
    ev = -1  # index of the current exchange event (F_LAST records)
    at_start = True
    for k in range(len(recs)):
        if at_start and sim.active and int(ts_a[k]) >= sim.next_pend:
            sim.exec_due(int(ts_a[k]))
        at_start = bool(fl[k] & F_LAST)
        a = act[k]
        if a == b"F":
            sim.on_fill(int(oid_a[k]), side[k] == b"B", int(px_a[k]), int(sz_a[k]))
        elif a == b"A":
            book.add(int(oid_a[k]), side[k] == b"B", int(px_a[k]), int(sz_a[k]))
        elif a == b"C":
            oid = int(oid_a[k])
            book.remove(oid, int(sz_a[k]))
            if oid in sim.owners:
                sim.on_change(oid, book.order_size(oid))
        elif a == b"M":
            oid = int(oid_a[k])
            loc = book.where.get(oid)
            old = book.order_size(oid)
            new_px, new_sz = int(px_a[k]), int(sz_a[k])
            book.modify(oid, side[k] == b"B", new_px, new_sz)
            if oid in sim.owners:
                kept = loc is not None and loc[1] == new_px and new_sz <= old
                sim.on_change(oid, new_sz if kept else 0)
        elif a == b"R":
            book.clear()
        if not fl[k] & F_LAST:
            continue
        ts = int(ts_a[k])
        ev += 1
        if next_dir is not None:
            sim.next_dir = int(next_dir[ev])
        bb, ba = book.best_bid, book.best_ask
        tob = (bb, ba, book.level_qty(True, bb), book.level_qty(False, ba))
        changed = tob != last_tob
        last_tob = tob
        while nxt < len(pending) and pending[nxt][0] <= ts:
            t_arr, is_buy, size = pending[nxt]
            for pol in policies:
                o = VOrder(policy=pol, is_buy=is_buy, total=size, t_arr=t_arr)
                sim.orders.append(o)
                sim.active.append(o)
            sim.dirty = True
            nxt += 1
        if sim.active:
            sim.step(ts, changed)
    return sim.orders


def next_mid_dir(recs: np.ndarray) -> np.ndarray:
    """LOOK-AHEAD (diagnostics only): for each exchange event, the sign of the next mid change."""
    book = Book()
    mids: list[int] = []
    act, side = recs["action"], recs["side"]
    oid, px, sz, fl = (
        recs["order_id"].astype(np.int64),
        recs["price"],
        recs["size"].astype(np.int64),
        recs["flags"],
    )
    for k in range(len(recs)):
        a = act[k]
        if a == b"A":
            book.add(int(oid[k]), side[k] == b"B", int(px[k]), int(sz[k]))
        elif a == b"C":
            book.remove(int(oid[k]), int(sz[k]))
        elif a == b"M":
            book.modify(int(oid[k]), side[k] == b"B", int(px[k]), int(sz[k]))
        elif a == b"R":
            book.clear()
        if fl[k] & F_LAST:
            mids.append(book.best_bid + book.best_ask)
    m = np.asarray(mids, dtype=np.int64)
    out = np.zeros(len(m), dtype=np.int8)
    nxt = 0
    for i in range(len(m) - 2, -1, -1):
        d = m[i + 1] - m[i]
        if d != 0:
            nxt = 1 if d > 0 else -1
        out[i] = nxt
    return out
