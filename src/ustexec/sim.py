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

Two clocks. By default everything runs on the receive clock (``ts_recv``): an action decided on an
event received at R is placed before the first event received at or after R + latency. That is
optimistic about queue position, because the feed publishes an event some time after the matching
engine handled it (0.1-0.4 ms at the median, 1-3 ms in bursts), so real orders the engine had
already sequenced by R + latency are put behind ours when their records are received later. With
``run(ts_event=...)`` the book runs on the exchange clock (``ts_event``) instead: the same action
is placed before the first event the ENGINE handled at or after R + latency, the decision still
uses only what had been received by R (stream order), and nothing else changes.
"""

from __future__ import annotations

import heapq
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ustexec import mdp
from ustexec.book import F_LAST, UNDEF_PRICE, Book, Level
from ustexec.features import Flow, features

BOOK_OUT_TICKS = 4  # penalty when a market sweep runs out of displayed depth
VIRTUAL = -1  # queue id of our own (virtual) order in a K allocation
PHANTOM = -2  # queue id of cancelled size kept ahead of us (STRESS: cancels do not advance)


def k_alloc(
    queue: list[tuple[int, int]],
    q: int,
    *,
    top: int = 0,
    top_pct: float = 1.0,
    fifo_pct: float = 0.4,
    pr_min: int = 2,
    leveling: bool = True,
) -> dict[int, int]:
    """CME Globex "K" (configurable) allocation of ``q`` lots to ``queue`` = [(id, size)] in time
    priority: TOP (the order that bettered the market, if any, gets ``top_pct`` of ``q``), Split
    (FIFO share rounded up), FIFO, Pro Rata on the remaining sizes (rounded down; below ``pr_min``
    lots gets nothing), Leveling (one lot each to orders whose pro-rata share was zero, larger
    orders first, then time), residual FIFO. ZT outrights: 40% FIFO, TOP 100%, leveling on
    (scripts/zt_alloc_check.py reproduces 96% of real ZT matches exactly with these settings)."""
    left = dict(queue)
    out: dict[int, int] = {}

    def give(oid: int, n: int) -> None:
        if n > 0:
            out[oid] = out.get(oid, 0) + n
            left[oid] -= n

    if top and top in left and top_pct > 0:
        n = min(left[top], int(q * top_pct))
        give(top, n)
        q -= n
    fifo_q = min(q, -(-round(q * fifo_pct * 1e6) // 1_000_000))  # rounded up
    pr_q = q - fifo_q
    for oid, _ in queue:
        if fifo_q <= 0:
            break
        n = min(left[oid], fifo_q)
        give(oid, n)
        fifo_q -= n
    rest = fifo_q + pr_q
    if pr_q > 0:
        basis = [(oid, left[oid]) for oid, _ in queue if left[oid] > 0]
        tot = sum(sz for _, sz in basis)
        zero: list[tuple[int, int, int]] = []
        for i, (oid, sz) in enumerate(basis):
            n = min(sz, pr_q * sz // tot) if tot else 0
            if n < pr_min:
                n = 0
                zero.append((-sz, i, oid))
            give(oid, n)
            rest -= n
        if leveling:
            for _, _, oid in sorted(zero):
                if rest <= 0:
                    break
                if left[oid] > 0:
                    give(oid, 1)
                    rest -= 1
    for oid, _ in queue:
        if rest <= 0:
            break
        n = min(left[oid], rest)
        give(oid, n)
        rest -= n
    return out


def _unit_hash(o: VOrder) -> float:
    """A repeatable pseudo-random number in [0, 1) for an order's current rest (same for twin policies
    that are in the same state)."""
    x = (
        (o.t_arr * 1_000_003)
        ^ (o.rest_px * 999_331)
        ^ (o.total * 7_919)
        ^ (o.n_join * 104_729)
        ^ int(o.is_buy)
    )
    x = (x * 2_654_435_761) & 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x45D9F3B) & 0xFFFFFFFF
    x ^= x >> 16
    return x / 2**32


_M64 = 0xFFFFFFFFFFFFFFFF


def _unit_hash64(o: VOrder, px: int = 0) -> float:
    """A repeatable pseudo-random number in [0, 1) for a parent order and its resting price (or
    ``px``). It does not depend on the rule, the join count or the shown size, so twin rules share
    it and a rule cannot redraw by cancelling and re-joining."""
    rest = px or o.rest_px
    x = (o.t_arr ^ (rest * 0x9E3779B97F4A7C15) ^ (o.total << 1) ^ int(o.is_buy)) & _M64
    x = (x + 0x9E3779B97F4A7C15) & _M64
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _M64
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & _M64
    x ^= x >> 31
    return x / 2**64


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
    last_lots: int = 0  # also cross when the far queue (contracts) <= last_lots (0 = off)
    race_k: float = (
        0.0  # also cross when far queue <= race_k * expected far depletion in one latency
    )
    hold_front: int = -1  # do not cross on the triggers while <= hold_front lots are ahead of us
    partial_keep: bool = False  # keep the resting order (and its priority) while the IOC is out
    limit_far: bool = False  # cross with a limit at the far price; the residual rests there
    slice_frac: float = 0.0  # show at most slice_frac * the touch at join (0 = show everything)
    fast_rejoin: bool = False  # after an IOC, re-join in the same message cycle (no extra latency)
    # Wave 2: fitted logistic model of P(next move goes against a resting order); cross when >= flip_p.
    # (mean, scale, coef) tuples follow ustexec.features.FEATURES; replaces the imbalance trigger.
    flip_model: tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...], float] | None = None
    flip_p: float = 0.9
    race_q: float = 0.0  # threshold on P(far side clears within the race horizon) (0 = off)
    # Wave 4 (review round 1)
    early_s: float = (
        0.0  # for the first early_s seconds after arrival, cross only if imb >= early_theta
    )
    early_theta: float = 1.01
    confirm_ms: float = (
        0.0  # cross only if the trigger has held for confirm_ms at the same far price
    )
    adaptive_display: bool = False  # show all if R/Q <= 0.05, 10% of Q if <= 0.25, else 5% of Q
    switch_s: float = 0.0  # after switch_s seconds, finish like B0: show all, cross at switch_theta
    switch_theta: float = 1.01
    slice_lots: int = 0  # show at most slice_lots lots, independent of the touch (0 = off)
    # Pace (2026-12-14, large orders). A sliced order aims to be done pace_s seconds after its
    # arrival: the child shown at each join is at least the remainder divided by the number of
    # turns left, one turn being pace_turn_s seconds (about the time one child takes). An order
    # that is on time shows its cap, a late one shows more, from pace_s on everything. 0 = off.
    pace_s: float = 0.0
    pace_turn_s: float = 30.0
    # reload_ms > 0: after a displayed slice has filled whole, wait this long before the next slice
    # is decided, so that it is priced on the book as it stands after the trades that filled it.
    # (A slice at the back of its level fills when that level is nearly gone; a new slice sent at
    # once to the same price often arrives after the other side has taken the price over, and
    # trades there as a taker.) Larger values also space the slices out in time.
    reload_ms: float = 0.0
    pull_k: float = 0.0  # pull (no cross) when own-side recent traded volume >= pull_k * shown
    pull_wait_ms: float = 100.0  # after a pull, re-join when the mid moves or after this long
    dead_s: float = 0.0  # if nothing filled after dead_s seconds, take the far touch + 1 tick once
    # Back-off (owner, 2026-12-12): while resting at the touch in a one-tick market, when our side's
    # share of the touch falls to backoff_imb or below (the weighted mid has moved toward our price),
    # move the order one tick behind. Return to the touch when the share recovers to backoff_up, after
    # backoff_max_ms, or when the touch moves away beyond the price we left.
    backoff_imb: float = -1.0  # -1 = off
    backoff_up: float = 0.5
    backoff_max_ms: float = 1000.0
    backoff_stay: bool = False  # while backed off, do not re-quote inside a spread that opens
    improve_wide: bool = (
        False  # when the spread is >= 2 ticks, rest one tick inside it (form the new touch)
    )
    away_hold_ms: float = 0.0  # after our side's best moves away, keep the old order this long
    protect_ms: float = (
        0.0  # ... but only when near the front (ahead <= 0.25 R) and the move is 1 tick
    )
    chase_moves: int = (
        0  # after this many adverse moves without a passive fill, allow one rescue cross
    )
    chase_theta: float = 1.01  # rescue cross when own-side share >= chase_theta ...
    chase_confirm_ms: float = 5.0  # ... held this long
    behind_ticks: int = 1  # how many ticks behind the touch to rest when resting behind
    behind_max_s: float = (
        0.0  # step up from one tick behind to the touch after this long (0 = never)
    )
    short_q_mult: float = 0.0  # wait to join while our side's queue > max(50, short_q_mult * rem)
    short_q_wait_s: float = 10.0  # ... but join anyway after this long
    # Fresh level (2026-12-13): at the first placement do not join the queue that is already there
    # (an order at its back fills when the level breaks). Wait, not posted, until our side's best
    # price steps toward the other side (a level that has just formed) or the spread opens
    # (improve_wide then forms the level), and join that; join anyway after fresh_wait_s. 0 = off.
    fresh_wait_s: float = 0.0
    fresh_blind: bool = False  # placebo: wait fresh_wait_s without looking for a level, then join
    # Hold through a one-tick move (2026-12-13, from Gemini Deep Research: "event-driven
    # hysteresis"): when the other side's best steps one tick away from our resting order (the
    # touch has moved, or the spread has opened), keep the order and its place for up to hyst_s
    # seconds: until the market comes back, or moves a second tick away, or the time is up; then
    # chase as usual. hyst_front > 0: after hyst_settle_ms, hold only while the lots ahead of us
    # are at most hyst_front x the average touch size so far today. hyst_s = 0: off.
    hyst_s: float = 0.0
    hyst_front: float = 0.0
    hyst_settle_ms: float = 50.0
    # hyst_imb > 0: after hyst_settle_ms, give the hold up once our side's share of the touch is at
    # least this (the book now leans against the order: the market is likely to step away again).
    hyst_imb: float = 0.0
    # hyst_n > 0: after this many holds that failed (the market went a second tick away, or stayed
    # away for hyst_s) the order chases as usual: it does not lag a trend one tick at every step.
    hyst_n: int = 0
    # Which one-tick moves are held (0 = both): 1 = only while our price is still the best on our
    # side (the spread opened in front of the order), 2 = only once our side's best has moved a
    # tick away as well (the touch left the order behind). Splits the hold's effect in two.
    hyst_kind: int = 0
    switch_moves: int = 0  # after this many adverse moves away from our price, switch to B0 mode
    switch_take: bool = False  # at switch_s, take the far touch + 1 tick instead of showing all
    # Crossing by time (2026-12-13): stages (seconds left, seconds since arrival, threshold). A
    # stage is active when the time left is at most its first number and the time since arrival is
    # at least its second; the order crosses when the own-side share reaches the lowest threshold
    # among the active stages (the rule's own theta when none is active). Time left = horizon_s
    # minus the time since arrival, so one schedule serves every deadline. Replaces the imbalance
    # trigger; like every decision it is taken when the top of the book changes.
    cross_stages: tuple[tuple[float, float, float], ...] = ()
    # Decisions are taken when the top of the book changes, so an action that is due at a set time
    # (the deadline sweep, the hand-over at switch_s, a stage of cross_stages) waits for the next
    # such change: about half a second at the median on these contracts, seconds in a quiet book.
    # With timer=True it is taken at the first exchange event at or after its time instead.
    timer: bool = False
    cancel_advances: bool = True  # STRESS when False: cancels ahead of us do not move us up
    absorb: bool = False  # STRESS: hidden size must first absorb sell flow at the first slice price
    fill_haircut: float = 1.0  # STRESS: credit only this fraction of each eligible print to us
    # STRESS, conserve > 0 (2026-12-14, from three reviews): traded volume is conserved. A print
    # that fills our order did not fill the real orders it filled in history: those lots stay in
    # the book ("displaced" lots, kept per parent by price). They stand ahead of every later child
    # of the parent that rests at their price or a worse one, so that child is filled only after
    # flow has traded through them. Flow that traded at a worse price in history trades with them
    # first, and the real lots it filled there stand instead (the displaced lots move down). An
    # order that arrives on the other side at a price they cross trades with them by the fill
    # world's own rule for an order alone at its price (aggressor remainders for certain, passive
    # orders by the lone_kappa draw of that price, times crossadd_credit), before our child.
    # A parent that shows everything in one order is unchanged.
    # 1 ("lag"): a new child joins the real touch and waits there for the displaced lots too.
    # 2 ("hold"): while displaced lots stand at a price better than the real touch on our side,
    # the level we bought at has not broken: a new child joins that price, behind them, and rests
    # there even if the real other side has come down to it.
    # FIFO books only. The rule never sees the displaced lots except through that join price.
    conserve: int = 0
    conserve_half_s: float = 0.0  # ... their owners cancel with this half-life (0 = never)
    # STRESS: a child whose limit is marketable when it lands is not filled as a taker: it is
    # dropped and decided again (those fills exist only because the market moved the order's way
    # while it was in flight, with no other taker in the race).
    no_take_join: bool = False
    # Debit the real order that filled us by arriving at our price, so that the same lots cannot
    # be taken again by this parent (always done with resid_sure; the "full" world does not).
    debit_adds: bool = False
    # Calibrated lone-quote fills: when our order is alone at its price and an opposite order arrives
    # there, the level "breaks" (we are filled, as history went on) with probability
    # lone_kappa[bin of I], I = our shown size / (our shown size + far size); otherwise it "holds"
    # and no lone-quote fill is credited while the order rests at that price. 20 bins of I, from
    # real orders (scripts/depletion_curve.py). None = always credit (the earlier rule).
    lone_kappa: tuple[float, ...] | None = None
    # Aggressor residuals are certain: when the order that arrives at our price is the remainder of
    # an aggressor that traded in the same exchange event (it was sent as marketable down to our
    # price), credit it in full whatever lone_kappa / crossadd_credit say; those then apply only to
    # passive adds. With this switch the lone_kappa draw is made once per parent and price, with
    # the whole remainder as near size by default. Sim.lone_level_share uses the size standing
    # at that price when the draw is first needed. Neither mode redraws on a re-join.
    resid_sure: bool = False
    # STRESS, look-ahead in the FILL MODEL only (the rule never sees it): a passive order posted at
    # our lone price trades with us only when the real mid's next change is against us (down for a
    # buy), i.e. nature fills a lone quote exactly when the fill is adverse. Residuals stay certain
    # with resid_sure. A pessimistic world for every resting rule, whether it stays or moves.
    lone_adverse: bool = False
    crossadd_credit: float = 1.0  # STRESS: share of a crossing add credited to a lone resting order
    tt_needs_front: bool = False  # STRESS: no trade-through credit while orders remain ahead of us
    # STRESS: no credit from an order that arrives at our price while real orders are still counted
    # ahead of us there (inside an exchange event the feed can show the arrival before the removals)
    lone_needs_front: bool = False
    behind_imb: float = -1.0  # rest one tick behind when our side's touch share <= behind_imb
    # rest one tick behind at the first join when the mid moved less than behind_move_ms ago (0 = off)
    behind_move_ms: float = 0.0
    behind_move_adverse: bool = False  # ... only when that move went against us (up for a buy)
    race_mode: str = (
        "replace"  # "replace" the imbalance trigger, "and" (filter it) or "or" (add to it)
    )
    # Follow the market (large orders, 2026-12-13): our order is "stranded" when the market has
    # re-formed below it (for a buy: the real best ask is at or below our resting price, so we are
    # alone at a price every other bid has left). After follow_ms in that state, cancel and re-join
    # the real touch at the back of its queue. -1 = off (the order stays, as B0 and B1 do).
    follow_ms: float = -1.0
    # ... and follow at once when the lots we bought while stranded (lone-quote fills of this rest)
    # reach this share of (those lots + the real touch queue below us): the far side that has
    # re-formed at our price is then large against the queue we would join (0 = off).
    follow_share: float = 0.0
    # ... follow_alone: start the wait as soon as we are alone at a price better than every other
    # order on our side (what a desk can observe), also when we stepped inside a wide spread
    # ourselves; after following, do not step back inside until the quoted prices change.
    follow_alone: bool = False
    # Data-driven optimal policy (ustexec.mdp): a lookup from the discretized state to an action.
    table: tuple[int, ...] | None = None  # action per state index; mdp.DEFAULT (-1) = B1
    explore: float = 0.0  # DATA COLLECTION: chance of a random non-cross action at a new state
    explore_once: bool = False  # ... at most one such deviation per order (then B1 to the end)
    log_states: bool = False  # DATA COLLECTION: log every state change and a shadow cross
    mdp_split: int = 0  # orders larger than this many lots use the size=1 half of the table
    mdp_depth: int = 1000  # far touch queue (lots) above which the depth digit is 1
    mdp_vol: int = 2  # mid changes over the last 5 s from which the volatility digit is 1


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
    disp: int = 0  # displayed size still resting when slicing (0 = whole remainder shown)
    behind_ref: int = 0  # our side's best price when we chose to rest one tick behind it (0 = not)
    pend_ref: int = 0  # behind_ref decided with a pending join
    pend_q: int = 0  # own-side touch size seen when a join was decided (for the slice size)
    pend_hold: bool = (
        False  # conserve 2: the pending join goes to a price where displaced lots stand
    )
    arm_t: int = 0  # time the cross trigger first held (confirm_ms)
    arm_px: int = 0
    switched: bool = False  # the duration controller has handed the order to B0 mode
    pulled_t: int = 0  # time of the last pull (pull_k)
    pulled_mid: int = 0
    dead_done: bool = False
    n_moves: int = 0  # adverse moves of our side's best price away from our order
    join_t: int = 0  # time our current child reached the book
    x0: list[float] = field(default_factory=list)  # arrival-state features (ustexec.features)
    src: dict[str, int] = field(default_factory=dict)  # filled lots by source
    moves_since_fill: int = 0
    away_t: int = 0  # when our side's best first moved away from our resting price
    hyst_t: int = 0  # hyst_s: when the market first stood one tick away from our resting order
    hyst_fail: int = 0  # hyst_n: holds that ended with the market further away or out of time
    chase_arm_t: int = 0
    wake_t: int = 0  # ask the scheduler to wake this order up at this time
    clock_t: int = 0  # Policy.timer: the next time at which the rule's answer can change by itself
    took: dict[int, tuple[int, tuple[bool, int]]] = field(
        default_factory=dict
    )  # real oid -> (lots taken, level)
    ep_key: tuple[int, int] = (0, 0)  # lone-quote episode: (resting price, join count)
    ep_ok: bool = True  # this episode's draw: True = the level breaks and lone-quote fills count
    lone_draw: dict[int, bool] = field(default_factory=dict)  # resid_sure: draw per resting price
    acc_ff: float = 0.0  # fractional FIFO-part credit carried between prints (pro-rata books)
    back_ref: int = 0  # back-off: the touch price we stepped back from (0 = not backed off)
    back_t: int = 0
    n_back: int = 0  # number of back-offs
    need_slice: bool = False  # a slice finished during this event: plan the next at the event's end
    slice_t: int = 0  # when the last displayed slice was filled whole (Policy.reload_ms)
    strand_t: int = 0  # follow_ms: when the market first re-formed below our resting price
    n_follow: int = 0  # number of times the order followed the market down (follow_ms)
    lone_fill: int = 0  # lots filled by crossing adds since the current rest became stranded
    follow_ref: tuple[int, int] = (0, 0)  # follow_alone: quoted prices when we last followed
    acc_pr: float = 0.0  # fractional pro-rata credit carried between prints
    top: bool = False  # K matching: our order bettered the market and holds TOP status
    cf: dict[int, int] = field(default_factory=dict)  # K conserve: lots an order ahead keeps
    acc_hc: float = 0.0  # fractional haircut credit carried between prints
    behind_done: bool = False  # stepped up from behind: do not go behind again
    fresh_px: int = 0  # fresh_wait_s: our side's best price at the last decision while waiting
    fresh_far: int = 0  # ... and the other side's
    fresh_vac: int = 0  # ... and the price the other side last gave up (0 = none)
    # Diagnostics (no effect on the replay): queue and level at the first rest, and lots credited
    # by a crossing add or a trade-through while real lots were still ahead of the order
    ahead0: int = -1
    level0: int = -1
    lone_behind: int = 0
    thru_behind: int = 0
    lag: dict[int, float] = field(default_factory=dict)  # conserve: displaced lots by price
    owe: float = 0.0  # conserve: displaced lots that stand ahead of the current child
    lag_t: int = 0  # conserve: time of the last decay of the displaced lots
    # Diagnostics (no effect on the replay): the debit on a real order that was released because
    # the order changed price or grew, and the lots this parent then traded with it again
    released: dict[int, int] = field(default_factory=dict)
    reuse: int = 0
    abs_px: int = 0  # absorb stress: price of the first passive slice fill
    abs_debt: int = 0  # absorb stress: hidden lots still to be absorbed at abs_px
    taken: dict[tuple[bool, int], tuple[Level, int]] = field(
        default_factory=dict
    )  # own ledger: (is_bid, px) -> (id(level), qty)
    own0: int = 0  # our side's best price at arrival (mdp "moves" digit)
    cur_state: int = -1  # mdp: state at the last decision epoch
    cur_action: int = -1  # mdp: action chosen at that epoch
    # mdp log: (ts, state, action, (bid + ask) / tick, rem, cash, deviation) at every new state
    # and whether that action was an exploration deviation (1) or not (0)
    log: list[tuple[int, int, int, int, int, float, int]] = field(default_factory=list)
    deviated: bool = False  # mdp data collection: this order has made its exploration deviation
    # shadow crosses: (log index, lots filled, cash, (bid + ask) / tick after, state after, ts)
    shadow: list[tuple[int, int, float, int, int, int]] = field(default_factory=list)
    imb: float = 0.5  # own-side share of the touch seen at the last decision (our size included)
    adv: float = 0.0  # adverse move of the weighted mid from entry at the last decision, in ticks
    # Order-lifetime trace (ustexec.lifetime), None = off. Raw rows, read-only for the rule:
    #   ("start", ts, bid, ask, bid lots, ask lots)
    #   ("decide", ts, kind, price, due, resting price, bid, ask, bid lots, ask lots, imb, adv,
    #    n_follow, stopped, timed_out, remaining, lots ahead)
    #   ("act", ts, kind, price, lots taken, resting price after, lots ahead after, remaining)
    #   ("fill", ts, price, lots, passive, source, remaining)
    tr: list[tuple[Any, ...]] | None = None

    @property
    def done(self) -> bool:
        return self.rem <= 0 and self.started


@dataclass(slots=True)
class Sim:
    tick: int
    latency_ns: int
    prorata: float = 0.0  # share of each trade at a price allocated pro rata to size (ZT: 0.6)
    # CME "K" matching (option, off by default): each match at our price is allocated by k_alloc
    # with our order in its queue position; prorata is then unused.
    kalgo: bool = False
    k_fifo: float = 0.4
    k_pr_min: int = 2
    k_conserve: bool = False  # orders ahead lose only what they get with us in the queue
    pr_fix: bool = False  # split model: FIFO part in fractions, only when entitled, capped
    top_of: dict[tuple[bool, int], int] = field(default_factory=dict)  # level -> real TOP order
    kpend: dict[int, int] = field(default_factory=dict)  # real fills not yet applied to the book
    book: Book = field(default_factory=Book)
    orders: list[VOrder] = field(default_factory=list)
    active: list[VOrder] = field(default_factory=list)
    owners: dict[int, list[VOrder]] = field(
        default_factory=dict
    )  # real order id -> orders it is ahead of
    takers: dict[int, list[VOrder]] = field(
        default_factory=dict
    )  # real oid -> orders that took from it
    dirty: bool = False  # an order changed (fill or arrival) since the last decision pass
    next_pend: int = 1 << 62  # earliest pending action time
    next_dir: int = 0  # look-ahead for the oracle bound: sign of the next mid change after now
    ev_dir: int = 0  # look-ahead, lone_adverse only: the same sign after the event now being read
    tau_ns: int = 100_000_000  # decay time of the traded-volume rate per side
    dvol: dict[bool, float] = field(default_factory=lambda: {True: 0.0, False: 0.0})
    dvol_t: dict[bool, int] = field(default_factory=lambda: {True: 0, False: 0})
    flow: Flow = field(default_factory=Flow)
    now: int = 0  # current replay time (ns)
    # Time at which the action being executed reached the book (0 = none). ``now`` is then already
    # the time of the next event, which the action must not know (pace, reload, join time).
    act_t: int = 0
    # Exchange clock only (run(ts_event=...)): receive time of the last event read, 0 = receive clock
    recv_now: int = 0
    # Decide again as soon as an action has reached the exchange, on the book known then, instead
    # of at the next market event (option; a review found the wait handicaps a rule that chases)
    ack_decide: bool = False
    # Time since arrival on the receive clock in the time-left stages (option, default off; found by
    # the 2026-12-14 red team): on the exchange clock ``ts`` is the engine's time, which for the
    # first events after an arrival can be earlier than the arrival's receive time, so the stages
    # read a negative time since arrival and stay off for those events.
    recv_since: bool = False
    # A wake-up (``VOrder.wake_t``) is decided at its own time on the book before the next event,
    # instead of after the first event at or after it has been applied (option; a review noted
    # that the event-driven form lets the hold's queue check see one more event).
    wake_exact: bool = False
    depth_sum: float = 0.0  # hyst_front: sum and count of the touch size (mean of both sides)
    depth_n: int = 0  # ... sampled at each change of the top of the book so far today
    t_rec: int = 0  # order-lifetime trace clock: time of the record or action being processed
    race_now: tuple[float, float] = (0.0, 0.0)  # (resting bid, resting ask) race probabilities now
    last_move_ts: int = 0
    # mdp state inputs: our mid history and the other contract's (ts_recv, bid + ask) series
    mid_ts: list[int] = field(default_factory=list)
    mid_v: list[int] = field(default_factory=list)
    cross_ts: np.ndarray | None = None
    cross_v: np.ndarray | None = None
    shadow_q: list[tuple[int, int, VOrder, int, int]] = field(default_factory=list)
    shadow_seq: int = 0
    rng: np.random.Generator = field(default_factory=lambda: np.random.default_rng(0))
    stage_race: bool = False  # combine race_q with the active time-left threshold
    every_event: bool = False  # decide even on an unchanged touch, independent of shared dirty
    lone_level_share: bool = False  # calibrated draw uses the lots standing at the lone price
    recheck_hold: bool = False  # conserve 2: check displaced lots again when the child lands

    def _lat(self, ts: int) -> int:
        """Delay from a decision on the book as of ``ts`` to its action reaching the exchange.

        Receive clock: ``latency_ns``. Exchange clock: the feed showed that book only at
        ``recv_now``, so the action lands at ``max(ts, recv_now) + latency_ns`` in exchange time.
        """
        return self.latency_ns + max(0, self.recv_now - ts)

    # ----- liquidity taking -------------------------------------------------------------------
    def _took_change(self, oid: int, new_size: int, lost: bool = False) -> None:
        """A real order that virtual orders took from was reduced, cancelled or lost its place:
        release the part of their debit that no longer exists, so fresh liquidity at the level is
        not blocked by an old debit. ``lost``: the order changed price or grew (its lots are
        still there); the released lots are remembered for the ``reuse`` diagnostic."""
        lst = self.takers.get(oid)
        if not lst:
            return
        for o in lst:
            have, key = o.took.get(oid, (0, (False, 0)))
            keep = min(have, new_size)
            if keep < have:
                if lost:
                    o.released[oid] = o.released.get(oid, 0) + have - keep
                t = o.taken.get(key)
                if t is not None:
                    o.taken[key] = (t[0], max(0, t[1] - (have - keep)))
                if keep > 0:
                    o.took[oid] = (keep, key)
                else:
                    o.took.pop(oid, None)
        if new_size <= 0:
            del self.takers[oid]

    def _release_took(self, o: VOrder) -> None:
        for oid in o.took:
            lst = self.takers.get(oid)
            if lst is not None:
                if o in lst:
                    lst.remove(o)
                if not lst:
                    del self.takers[oid]
        o.took = {}

    def _avail(self, o: VOrder, is_bid: bool, px: int, lvl: Level) -> int:
        t = o.taken.get((is_bid, px))
        used = t[1] if t is not None and t[0] is lvl else 0
        return max(0, lvl.qty - used)

    def _take(self, o: VOrder, is_bid: bool, px: int, lvl: Level, q: int) -> None:
        t = o.taken.get((is_bid, px))
        used = t[1] if t is not None and t[0] is lvl else 0
        o.taken[(is_bid, px)] = (lvl, used + q)
        # Debit the real orders we consumed, from the front of the queue (FIFO), so that the debit
        # is released when those orders later trade or cancel.
        need = q
        for oid, size in lvl.orders.items():
            had = o.took[oid][0] if oid in o.took else 0
            free = size - had
            if free <= 0:
                continue
            use = min(free, need)
            if o.released and oid in o.released:
                again = min(use, o.released[oid])
                o.reuse += again
                o.released[oid] -= again
            if had == 0:
                self.takers.setdefault(oid, []).append(o)
            o.took[oid] = (had + use, (is_bid, px))
            need -= use
            if need <= 0:
                break

    def _far_touch(self, o: VOrder) -> tuple[int, int]:
        """Best far price with liquidity this order has not already taken, and that quantity."""
        far_bid = not o.is_buy
        side = self.book.bids if far_bid else self.book.asks
        best = self.book.best_bid if far_bid else self.book.best_ask
        if best and self._avail(o, far_bid, best, side[best]) > 0:
            return best, self._avail(o, far_bid, best, side[best])
        for px in self.book.prices(far_bid):
            q = self._avail(o, far_bid, px, side[px])
            if q > 0:
                return px, q
        return 0, 0

    def recent_vol(self, is_bid: bool, ts: int) -> float:
        """Decayed traded volume against resting orders on side ``is_bid`` (about the last tau)."""
        dt = ts - self.dvol_t[is_bid]
        return self.dvol[is_bid] * float(np.exp(-dt / self.tau_ns)) if dt > 0 else self.dvol[is_bid]

    def depletion_in(self, is_bid: bool, ts: int, horizon_ns: int) -> float:
        """Expected traded volume against resting orders on side ``is_bid`` over ``horizon_ns``."""
        dt = ts - self.dvol_t[is_bid]
        level = (
            self.dvol[is_bid] * float(np.exp(-dt / self.tau_ns)) if dt > 0 else self.dvol[is_bid]
        )
        return level * horizon_ns / self.tau_ns

    def _sweep(self, o: VOrder, limit: int | None, qty: int | None = None) -> int:
        """Take far-side depth up to ``limit`` (None = market), at most ``qty`` lots (None = all)."""
        far_bid = not o.is_buy
        side = self.book.bids if far_bid else self.book.asks
        want = o.rem if qty is None else min(qty, o.rem)
        got = 0
        last = 0
        for px in self.book.prices(far_bid):
            if limit is not None and (px > limit if o.is_buy else px < limit):
                break
            lvl = side[px]
            q = min(want - got, self._avail(o, far_bid, px, lvl))
            if q > 0:
                self._take(o, far_bid, px, lvl, q)
                self._fill(o, px, q, passive=False, src="aggr")
                got += q
            last = px
            if got >= want:
                break
        if limit is None and got < want:
            # Book exhausted: an explicit penalty BOOK_OUT_TICKS beyond the last level (or beyond the
            # arrival mid when the far side is empty), the same for every policy.
            ref = last if last else round(o.mid0 * self.tick)
            step = BOOK_OUT_TICKS * self.tick
            self._fill(
                o, ref + step if o.is_buy else ref - step, want - got, passive=False, src="bookout"
            )
            got = want
        return got

    # ----- resting ----------------------------------------------------------------------------
    def _fill(self, o: VOrder, px: int, q: int, passive: bool, src: str = "") -> None:
        q = min(q, o.rem)
        if q <= 0:
            return
        self.dirty = True
        key = src or ("same" if passive else "aggr")
        o.src[key] = o.src.get(key, 0) + q
        if passive:
            o.moves_since_fill = 0
        if (
            passive
            and o.policy.absorb
            and o.abs_debt > 0
            and ((px < o.abs_px) if o.is_buy else (px > o.abs_px))
        ):
            a = min(q, o.abs_debt)  # these lots would have filled our full order at the first price
            o.cash += o.abs_px / self.tick * a + px / self.tick * (q - a)
            o.abs_debt -= a
        else:
            o.cash += px / self.tick * q
        o.rem -= q
        if o.tr is not None:
            o.tr.append(("fill", self.t_rec, px, q, passive, key, o.rem))
        if passive and o.policy.absorb and o.abs_px == 0 and o.disp > 0:
            o.abs_px, o.abs_debt = px, o.rem  # the hidden remainder at the first slice price
        if passive:
            o.passive_qty += q
            if o.disp > 0:
                o.disp = max(0, o.disp - q)
                if o.disp == 0:
                    # The shown slice is done: it is no longer in the book until the next slice joins.
                    o.slice_t = self.t_rec
                    self._cancel_rest(o)
                    if o.pend_kind == "join":
                        # A move of this child was in flight: it finds nothing to move. The next
                        # child is a new order, decided after this event (three reviews, 12-14:
                        # the join used to land as a fresh child a fraction of the latency later).
                        o.pend_kind = ""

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
        o.top = False
        o.cf = {}

    # ----- conserve stress (displaced lots) -----------------------------------------------------
    def _lag_decay(self, o: VOrder, ts: int) -> None:
        """Owners of displaced lots cancel with half-life ``conserve_half_s``."""
        half = o.policy.conserve_half_s
        if half <= 0:
            return
        if ts > o.lag_t and (o.lag or o.owe > 0):
            f = 0.5 ** ((ts - o.lag_t) / (half * 1e9))
            o.owe *= f
            for px in list(o.lag):
                v = o.lag[px] * f
                if v < 0.01:
                    del o.lag[px]
                else:
                    o.lag[px] = v
        o.lag_t = max(o.lag_t, ts)

    def _lag_shift(self, o: VOrder, px: int, n: float) -> float:
        """``n`` lots of flow traded at ``px`` on our side in history. With displaced lots standing
        at better prices that flow trades with them first, and the real lots it filled at ``px``
        stand instead: move up to ``n`` displaced lots from the best prices to ``px``."""
        self._lag_decay(o, self.t_rec)
        moved = 0.0
        while n - moved > 1e-9 and o.lag:
            best = max(o.lag) if o.is_buy else min(o.lag)
            if not ((best > px) if o.is_buy else (best < px)):
                break
            take = min(o.lag[best], n - moved)
            if o.lag[best] - take > 1e-9:
                o.lag[best] -= take
            else:
                del o.lag[best]
            moved += take
        if moved > 0:
            o.lag[px] = o.lag.get(px, 0.0) + moved
        return moved

    def _lag_drop(self, o: VOrder, px: int, n: float) -> None:
        """``n`` displaced lots at ``px`` have traded with an order that arrived there: gone."""
        left = o.lag.get(px, 0.0) - n
        if left > 1e-9:
            o.lag[px] = left
        else:
            o.lag.pop(px, None)

    def _lag_ahead(self, o: VOrder, px: int) -> float:
        """Displaced lots standing at ``px`` or better: ahead of a child that joins at ``px``."""
        return sum(v for q, v in o.lag.items() if ((q >= px) if o.is_buy else (q <= px)))

    def _lag_touch(self, o: VOrder) -> int:
        """The best price, better than the real touch on our side, at which displaced lots stand
        (0 = none): the touch of this parent's own book while the level it bought at holds."""
        own = self.book.best_bid if o.is_buy else self.book.best_ask
        best = 0
        if own:
            for q, v in o.lag.items():
                beyond = (q > own) if o.is_buy else (q < own)
                if v >= 0.5 and beyond and (best == 0 or ((q > best) if o.is_buy else (q < best))):
                    best = q
        return best

    def _lone_ok(self, o: VOrder, px: int) -> bool:
        """This parent's one draw for ``px`` (lone_kappa with resid_sure): does a level that
        stands alone there break when the other side arrives at it?"""
        kap = o.policy.lone_kappa
        if kap is None:
            return True
        ok = o.lone_draw.get(px)
        if ok is None:
            far_q = self._far_beyond(o, px)
            near: float = o.rem
            if self.lone_level_share:
                # History has cleared this level. Only the displaced lots here and a
                # child actually resting here count toward its size (depletion_curve).
                near = o.lag.get(px, 0.0)
                if o.rest_px == px:
                    near += o.disp or o.rem  # zero display means the whole remainder rests
            i = near / (near + far_q) if far_q > 0 else 1.0
            ok = _unit_hash64(o, px) < kap[min(len(kap) - 1, int(i * len(kap)))]
            o.lone_draw[px] = ok
        return ok

    def _cross_add_conserve(
        self, o: VOrder, is_bid: bool, px: int, size: int, oid: int, resid: bool
    ) -> None:
        """``on_cross_add`` for a parent with displaced lots (conserve). The arriving order trades
        down this parent's side in price-time order: the displaced lots ahead of our child, the
        child, then the displaced lots behind it and below it. Whether it trades at all is the
        fill world's rule for an order alone at the best of those prices."""
        p = o.policy
        buy = o.is_buy
        self._lag_decay(o, self.t_rec)
        prices = sorted(
            (q for q, v in o.lag.items() if v >= 0.5 and ((px <= q) if buy else (px >= q))),
            reverse=buy,
        )
        child = o.rest_px != 0 and ((px <= o.rest_px) if buy else (px >= o.rest_px))
        if not prices and not child:
            return
        top = o.rest_px if child else prices[0]
        if prices and ((prices[0] > top) if buy else (prices[0] < top)):
            top = prices[0]
        if p.resid_sure and resid:
            credit = size  # demonstrated marketable volume
        else:
            if p.lone_adverse or (p.lone_kappa is not None and not p.resid_sure):
                raise NotImplementedError("conserve: RK, R0, full and PR fill worlds only")
            if not self._lone_ok(o, top):
                return  # that level holds: the order would not have been sent there
            credit = int(size * p.crossadd_credit)
        used = 0
        for q in prices:  # 1. the displaced lots ahead of the child (all of them without one)
            if credit <= 0:
                break
            lots = o.lag.get(q, 0.0)
            if child:
                if (q < o.rest_px) if buy else (q > o.rest_px):
                    break
                if q == o.rest_px:
                    lots = min(lots, o.owe)
            take = min(credit, int(lots + 0.5))
            if take > 0:
                self._lag_drop(o, q, take)
                credit -= take
                used += take
                if o.rest_px and ((q >= o.rest_px) if buy else (q <= o.rest_px)):
                    o.owe = max(0.0, o.owe - take)
        if child and credit > 0 and not (p.lone_needs_front and o.ahead_qty > 0):  # 2. the child
            n = min(credit, o.disp if o.disp > 0 else credit, o.rem)
            if n > 0:
                if o.ahead_qty > 0:
                    o.lone_behind += n
                self._fill(o, o.rest_px, n, passive=True, src="resid" if resid else "crossadd")
                o.lone_fill += n
                credit -= n
                used += n
        if credit > 0 and o.rest_px == 0:  # 3. what stood behind the child, and below it
            for q in prices:
                take = min(credit, int(o.lag.get(q, 0.0) + 0.5))
                if take > 0:
                    self._lag_drop(o, q, take)
                    credit -= take
                    used += take
        if used > 0 and (p.resid_sure or p.debit_adds) and oid:
            self._take_order(o, is_bid, px, oid, used)

    def _print_fill(self, o: VOrder, px: int, size: int, credit: int, cap: int, src: str) -> None:
        """A print of ``size`` lots at ``px`` has reached our resting order; ``credit`` of them may
        fill it. Under ``conserve`` the displaced lots ahead of the order trade first."""
        if not o.policy.conserve:
            self._fill(o, o.rest_px, min(credit, cap), passive=True, src=src)
            return
        self._lag_decay(o, self.t_rec)
        pay = min(size, int(o.owe + 0.5))
        if pay > 0:
            o.owe = max(0.0, o.owe - pay)
            self._lag_shift(o, px, pay)
        q = min(credit - pay, cap, o.rem)
        if q > 0:
            self._fill(o, o.rest_px, q, passive=True, src=src)
            o.lag[px] = o.lag.get(px, 0.0) + q  # the real lots this flow filled in history stay
        else:
            q = 0
        if size - pay - q > 0 and o.lag:
            self._lag_shift(o, px, size - pay - q)

    def _display(self, o: VOrder, touch_q: int) -> int:
        """Shown size for a new child (0 = show the whole remainder)."""
        p = o.policy
        if o.switched:
            return 0
        if p.adaptive_display:
            d = o.rem / max(touch_q, 1)
            if d <= 0.05:
                return 0
            frac = 0.10 if d <= 0.25 else 0.05
            shown = max(1, int(frac * touch_q))
        elif p.slice_lots > 0:
            shown = p.slice_lots
        elif p.slice_frac > 0:
            shown = max(1, int(p.slice_frac * touch_q))
        else:
            return 0
        if p.pace_s > 0:
            left_ns = int(p.pace_s * 1e9) - ((self.act_t or self.now) - o.t_arr)
            if left_ns <= 0:
                return 0  # late: show what is left
            turns = max(1.0, left_ns / (p.pace_turn_s * 1e9))
            shown = max(shown, int(-(-o.rem // turns)))  # the remainder over the turns left
        return min(o.rem, shown)

    def _rest_at(self, o: VOrder, px: int, touch_q: int | None = None) -> None:
        """Rest at ``px`` on our own side, behind every real order already at that price."""
        self._cancel_rest(o)
        lvl = (self.book.bids if o.is_buy else self.book.asks).get(px)
        if self.kalgo:  # TOP status: our order betters the market (the real book has nothing there)
            own = self.book.best_bid if o.is_buy else self.book.best_ask
            o.top = own == 0 or ((px > own) if o.is_buy else (px < own))
        o.rest_px = px
        o.join_t = self.act_t or self.now
        o.lone_fill = 0
        if o.lag:  # conserve: the displaced lots at this price or better are ahead of the child
            self._lag_decay(o, o.join_t)
            o.owe = self._lag_ahead(o, px)
        else:
            o.owe = 0.0
        o.ahead = dict(lvl.orders) if lvl is not None else {}
        o.ahead_qty = lvl.qty if lvl is not None else 0
        o.hyst_t = 0  # a new resting order: a hold given up at the old price does not carry over
        if o.n_join == 0:
            o.ahead0, o.level0 = o.ahead_qty, self.book.level_qty(o.is_buy, px)
        o.n_join += 1
        o.disp = self._display(o, o.ahead_qty if touch_q is None else touch_q)
        for oid in o.ahead:
            self.owners.setdefault(oid, []).append(o)

    def _schedule_join(self, o: VOrder, ts: int, delay: int, at: int = 0) -> None:
        """Decide a join now (price and slice size from the book at ``ts``); it reaches the book later.
        ``at`` forces the price (for example one tick inside a wide spread)."""
        bk = self.book
        px = at or (bk.best_bid if o.is_buy else bk.best_ask)
        o.pend_hold = False
        if o.policy.conserve == 2 and o.lag and px:
            self._lag_decay(o, ts)
            hold = self._lag_touch(o)  # the level we bought at still stands: that is the touch
            if hold and ((hold >= px) if o.is_buy else (hold <= px)):
                px, o.pend_hold = hold, True
        o.pend_kind, o.pend_t = "join", ts + delay
        o.pend_px, o.pend_ref, o.pend_q = px, 0, bk.level_qty(o.is_buy, px) if px else 0
        late = o.policy.behind_max_s > 0 and ts - o.t_arr >= int(o.policy.behind_max_s * 1e9)
        p = o.policy
        if (
            px
            and not at
            and not o.switched
            and not o.behind_done
            and not late
            and (p.behind_imb >= 0 or p.behind_move_ms > 0)
            and bk.best_bid
            and bk.best_ask
        ):
            far_q = bk.level_qty(not o.is_buy, bk.best_ask if o.is_buy else bk.best_bid)
            thin = p.behind_imb >= 0 and (
                o.pend_q + far_q > 0 and o.pend_q / (o.pend_q + far_q) <= p.behind_imb
            )
            recent = (
                p.behind_move_ms > 0
                and o.n_join == 0
                and ts - self.last_move_ts < int(p.behind_move_ms * 1e6)
            )
            if recent and p.behind_move_adverse:
                d = self.mid_v[-1] - self.mid_v[-2] if len(self.mid_v) >= 2 else 0
                recent = (d > 0) if o.is_buy else (d < 0)
            if thin or recent:
                o.pend_ref = (
                    px  # our side is thin: price likely moves our way; wait one tick behind
                )
                step = o.policy.behind_ticks * self.tick
                o.pend_px = px - step if o.is_buy else px + step

    def _join(self, o: VOrder) -> None:
        px = o.pend_px
        if px == 0:
            self._cancel_rest(o)
            return
        far = self.book.best_ask if o.is_buy else self.book.best_bid
        held = o.pend_hold
        if self.recheck_hold and o.policy.conserve == 2:
            # The limit is already in flight. Only its marketability can change.
            # Use the landing time even when processing a later event (exec_due).
            self._lag_decay(o, self.act_t or self.now)
            held = any(
                v >= 0.5 and ((q >= px) if o.is_buy else (q <= px)) for q, v in o.lag.items()
            )
        if held:
            far = 0  # conserve 2: in this parent's book the level still stands; the child rests
        if far and (
            (px >= far) if o.is_buy else (px <= far)
        ):  # the book moved: limit is marketable
            self._cancel_rest(o)
            if o.policy.no_take_join:  # STRESS: no fill as a taker; the child is decided again
                o.disp = 0
                o.slice_t = self.act_t or self.now
                return
            shown = self._display(o, o.pend_q)  # 0 = the whole remainder is one child
            child = shown or o.rem  # take at most the child we planned to show
            got = self._sweep(o, px, child)
            if o.rem <= 0:
                return
            if shown:
                # A displayed slice is one child order. (Until 2026-12-14 the test here compared
                # the child with what was left of the PARENT after the sweep: a child that filled
                # whole could leave the next child resting at once at a price that still crossed,
                # and a child that filled in part could lose its place at its limit. Found by
                # GPT-6.3 Astra's audit, scripts/large_cap_dev.py.)
                if got >= child:
                    # The child is done: nothing rests; the next child is a new order, decided
                    # afresh after this event like a slice that filled passively.
                    o.disp = 0
                    o.slice_t = self.act_t or self.now
                    return
                # Part of the child traded: only what is left of this child rests at its limit.
                o.behind_ref = o.pend_ref
                self._rest_at(o, px, o.pend_q)
                o.disp = child - got
                return
        o.behind_ref = o.pend_ref
        self._rest_at(o, px, o.pend_q)

    # ----- feed handlers ----------------------------------------------------------------------
    def on_fill(self, oid: int, is_bid: bool, px: int, size: int, ts: int = 0) -> None:
        """A real resting order (side is_bid) was filled at px."""
        self.t_rec = ts
        dt = ts - self.dvol_t[is_bid]
        decay = float(np.exp(-dt / self.tau_ns)) if dt > 0 else 1.0
        self.dvol[is_bid] = self.dvol[is_bid] * decay + size
        self.dvol_t[is_bid] = ts
        for o in self.active:
            if o.is_buy != is_bid or o.rem <= 0:
                continue
            if o.rest_px == 0:
                if o.lag:  # conserve: flow also trades with the displaced lots between children
                    self._lag_shift(o, px, size)
                continue
            if self.kalgo and px == o.rest_px:
                continue  # allocated per match in on_match
            p = o.policy
            if p.fill_haircut >= 1.0:
                credit = size
            else:
                o.acc_hc += size * p.fill_haircut
                credit = int(o.acc_hc)
                o.acc_hc -= credit
            cap = o.disp if o.disp > 0 else credit
            sliced = o.disp > 0
            if px == o.rest_px and self.prorata > 0:
                # Partly pro-rata matching: a share of every trade at our price goes to us by size,
                # the rest follows FIFO through the queue ahead of us.
                shown = o.disp if o.disp > 0 else o.rem
                lvl_q = self.book.level_qty(is_bid, px)
                o.acc_pr += (
                    self.prorata * credit * shown / (lvl_q + shown) if lvl_q + shown else 0.0
                )
                if self.pr_fix:  # FIFO part in fractions, only when entitled; capped at the print
                    if oid not in o.ahead and o.ahead_qty <= 0:
                        o.acc_pr += (1.0 - self.prorata) * credit
                    else:
                        cut = min(size, o.ahead.get(oid, 0))
                        if oid in o.ahead:
                            o.ahead[oid] -= cut
                            o.ahead_qty -= cut
                    got = min(int(o.acc_pr), credit)
                    o.acc_pr -= got
                    if got > 0:
                        self._fill(o, o.rest_px, min(got, cap), passive=True, src="prorata")
                    if sliced and o.rest_px == 0 and o.rem > 0 and not o.pend_kind:
                        o.need_slice = True
                    continue
                pr = int(o.acc_pr)
                o.acc_pr -= pr
                if oid in o.ahead:
                    cut = min(size, o.ahead[oid])
                    o.ahead[oid] -= cut
                    o.ahead_qty -= cut
                    got = pr
                elif o.ahead_qty <= 0:
                    # the FIFO part of the print, carried in fractions so that small prints are
                    # not credited twice (once whole here and again through the pro-rata part)
                    o.acc_ff += (1.0 - self.prorata) * credit
                    fifo = int(o.acc_ff)
                    o.acc_ff -= fifo
                    got = pr + fifo
                else:
                    got = pr
                got = min(got, credit)  # never more than the print
                if got > 0:
                    self._fill(o, o.rest_px, min(got, cap), passive=True, src="prorata")
            elif px == o.rest_px:
                if oid in o.ahead:
                    cut = min(size, o.ahead[oid])
                    o.ahead[oid] -= cut
                    o.ahead_qty -= cut
                    if o.lag:
                        self._lag_shift(o, px, size)
                elif o.ahead_qty <= 0:
                    self._print_fill(o, px, size, credit, cap, "same")
                elif not p.cancel_advances and not o.ahead:
                    # only phantom (cancelled) size is ahead: prints consume it first
                    use = min(size, o.ahead_qty)
                    o.ahead_qty -= use
                    if size - use > 0 and o.ahead_qty <= 0:
                        self._print_fill(o, px, size - use, credit - use, cap, "same")
                elif o.lag:
                    self._lag_shift(o, px, size)
            elif ((px < o.rest_px) if o.is_buy else (px > o.rest_px)) and not (
                p.tt_needs_front and o.ahead_qty > 0
            ):
                if o.ahead_qty > 0:
                    o.thru_behind += min(credit, cap, o.rem)
                self._print_fill(o, px, size, credit, cap, "through")
            elif o.lag:
                self._lag_shift(o, px, size)
            if sliced and o.rest_px == 0 and o.rem > 0 and not o.pend_kind:
                o.need_slice = True  # decide the next slice once this exchange event is complete

    def _far_beyond(self, o: VOrder, at: int = 0) -> int:
        """Size at the nearest far-side level strictly beyond our resting price (or ``at``), net of
        what this order has already taken there (0 if there is none)."""
        far_bid = not o.is_buy
        side = self.book.bids if far_bid else self.book.asks
        rest = at or o.rest_px
        for px in self.book.prices(far_bid):
            if (px > rest) if o.is_buy else (px < rest):
                q = self._avail(o, far_bid, px, side[px])
                if q > 0:
                    return q
        return 0

    def _take_order(self, o: VOrder, is_bid: bool, px: int, oid: int, q: int) -> None:
        """Debit ``q`` lots of one real order (it traded with us in the replay, but stays in
        history's book), so the same lots cannot be taken again by this parent."""
        lvl = (self.book.bids if is_bid else self.book.asks).get(px)
        if lvl is None or oid not in lvl.orders:
            return
        t = o.taken.get((is_bid, px))
        used = t[1] if t is not None and t[0] is lvl else 0
        o.taken[(is_bid, px)] = (lvl, used + q)
        had = o.took[oid][0] if oid in o.took else 0
        if had == 0:
            self.takers.setdefault(oid, []).append(o)
        o.took[oid] = (had + q, (is_bid, px))

    def on_match(self, is_bid: bool, px: int, fills: dict[int, int]) -> None:
        """K matching: one aggressor matched ``fills`` (real order id -> lots) at ``px`` on side
        ``is_bid``. Allocate the same quantity by k_alloc with our order in its queue position and
        credit our share (no impact: the real orders keep their real fills)."""
        lvl = (self.book.bids if is_bid else self.book.asks).get(px)
        q = sum(fills.values())
        if lvl is None or q <= 0:
            return
        queue0 = [(oid, sz - self.kpend.get(oid, 0)) for oid, sz in lvl.orders.items()]
        for o in self.active:
            if o.rest_px != px or o.is_buy != is_bid or o.rem <= 0:
                continue
            p = o.policy
            if self.k_conserve:  # orders ahead at their counterfactual size; gone ones first
                ghosts = [(x, v) for x, v in o.ahead.items() if v > 0 and x not in lvl.orders]
                queue = ghosts + [
                    (x, o.ahead[x] if o.ahead.get(x, 0) > 0 else sz) for x, sz in queue0
                ]
            else:
                queue = queue0
            queue = [(oid, sz) for oid, sz in queue if sz > 0]
            pos = 0
            for i, (oid, _) in enumerate(queue):
                if o.ahead.get(oid, 0) > 0:
                    pos = i + 1
            shown = o.disp if o.disp > 0 else o.rem
            mine = [*queue[:pos], (VIRTUAL, shown), *queue[pos:]]
            phantom = o.ahead_qty - sum(v for v in o.ahead.values() if v > 0)
            if not p.cancel_advances and phantom > 0:
                mine.insert(0, (PHANTOM, phantom))
            real_top = self.top_of.get((is_bid, px), 0)
            top = VIRTUAL if o.top else (real_top if o.ahead.get(real_top, 0) > 0 else 0)
            alloc = k_alloc(mine, q, top=top, fifo_pct=self.k_fifo, pr_min=self.k_pr_min)
            if self.k_conserve:
                for oid, have in list(o.ahead.items()):
                    cut = min(alloc.get(oid, 0), have)
                    o.ahead[oid] -= cut
                    o.ahead_qty -= cut
                    extra = fills.get(oid, 0) - cut
                    if extra > 0:
                        o.cf[oid] = o.cf.get(oid, 0) + extra
            else:
                for oid, f in fills.items():
                    if oid in o.ahead:
                        cut = min(f, o.ahead[oid])
                        o.ahead[oid] -= cut
                        o.ahead_qty -= cut
            if PHANTOM in alloc:
                o.ahead_qty -= alloc[PHANTOM]
            got = alloc.get(VIRTUAL, 0)
            if p.fill_haircut < 1.0:
                o.acc_hc += got * p.fill_haircut
                got = int(o.acc_hc)
                o.acc_hc -= got
            if got > 0:
                sliced = o.disp > 0
                self._fill(o, px, min(got, shown), passive=True, src="prorata")
                if sliced and o.rest_px == 0 and o.rem > 0 and not o.pend_kind:
                    o.need_slice = True

    def on_cross_add(
        self, is_bid: bool, px: int, size: int, oid: int = 0, resid: bool = False, ts: int = 0
    ) -> None:
        """A real order was added (or moved) on side ``is_bid`` at a price that crosses our resting
        order. The real book had nothing in front of it there, so our order is what it trades with.
        ``resid``: the order is the remainder of an aggressor that traded in this exchange event."""
        if ts:
            self.t_rec = ts
        for o in self.active:
            if o.is_buy == is_bid or o.rem <= 0:
                continue
            if o.lag:  # conserve: the displaced lots this parent left in the book trade too
                self._cross_add_conserve(o, is_bid, px, size, oid, resid)
                continue
            if o.rest_px == 0:
                continue
            if (px <= o.rest_px) if o.is_buy else (px >= o.rest_px):
                p = o.policy
                if p.lone_needs_front and o.ahead_qty > 0:
                    continue
                if p.resid_sure and resid:
                    credit = (
                        size  # demonstrated marketable volume: certain under fixed instructions
                    )
                else:
                    if p.lone_adverse and not (self.ev_dir < 0 if o.is_buy else self.ev_dir > 0):
                        continue  # the price is not about to move against us: no seller takes us
                    kap = p.lone_kappa
                    if kap is not None and p.resid_sure:
                        if not self._lone_ok(o, o.rest_px):
                            continue
                    elif kap is not None:  # first calibrated rule (2026-12-13), kept for comparison
                        key = (o.rest_px, o.n_join)
                        if o.ep_key != key:
                            o.ep_key = key
                            shown = o.disp if o.disp > 0 else o.rem
                            far_px = o.rest_px + self.tick if o.is_buy else o.rest_px - self.tick
                            far_q = self.book.level_qty(not o.is_buy, far_px) or shown
                            i = shown / (shown + far_q)
                            o.ep_ok = _unit_hash(o) < kap[min(len(kap) - 1, int(i * len(kap)))]
                        if not o.ep_ok:
                            continue
                    credit = int(size * p.crossadd_credit)
                cap = o.disp if o.disp > 0 else credit
                q = min(credit, cap, o.rem)
                if q > 0:
                    if o.ahead_qty > 0:
                        o.lone_behind += q
                    self._fill(o, o.rest_px, q, passive=True, src="resid" if resid else "crossadd")
                    o.lone_fill += q
                    if o.released and oid in o.released:
                        again = min(q, o.released[oid])
                        o.reuse += again
                        o.released[oid] -= again
                    if (p.resid_sure or p.debit_adds) and oid:
                        self._take_order(o, is_bid, px, oid, q)
                if o.disp == 0 and o.policy.slice_frac + o.policy.slice_lots > 0 and o.rem > 0:
                    o.need_slice = True

    def on_change(self, oid: int, new_size: int, fill: bool = False) -> None:
        """After a Cancel or Modify: ``new_size`` is the size that keeps its priority (0 if none).
        ``fill`` = the reduction removes filled lots (K conserve keeps the lots we took from them)."""
        lst = self.owners.get(oid)
        if not lst:
            return
        for o in lst:
            have = o.ahead.get(oid, 0)
            extra = o.cf.pop(oid, 0) if fill else 0
            keep = min(have, new_size + extra)
            if o.policy.cancel_advances:
                o.ahead_qty -= (
                    have - keep
                )  # (STRESS off: the cancelled size stays ahead as a phantom)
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
        o.x0 = features(self.book, self.flow, o.is_buy, self.now, self.last_move_ts, self.tick)
        o.own0 = bb if o.is_buy else ba
        o.started = True
        if o.tr is not None:
            o.tr.append(("start", self.now, bb, ba, bq, aq))

    def _tr_decide(self, o: VOrder, ts: int) -> None:
        """Order-lifetime trace: an action was scheduled at ``ts`` (it reaches the book later)."""
        if o.tr is None:
            return
        bk = self.book
        bb, ba = bk.best_bid, bk.best_ask
        o.tr.append(
            (
                "decide",
                ts,
                o.pend_kind,
                o.pend_px,
                o.pend_t,
                o.rest_px,
                bb,
                ba,
                bk.level_qty(True, bb),
                bk.level_qty(False, ba),
                o.imb,
                o.adv,
                o.n_follow,
                o.stopped,
                o.timed_out,
                o.rem,
                o.ahead_qty,
            )
        )

    def _execute_pending(self, o: VOrder, ts: int) -> None:
        kind = o.pend_kind
        o.pend_kind = ""
        due = min(
            ts, o.pend_t
        )  # the action reached the book at its due time, not at the next event
        rem0, px0 = o.rem, o.pend_px
        if o.tr is not None:
            self.t_rec = due
        self.act_t = due
        if kind == "ioc":
            p = o.policy
            keep = (p.keep_on_miss or p.partial_keep) and o.rest_px != 0
            if not keep:
                self._cancel_rest(o)
            o.n_ioc += 1
            got = self._sweep(o, o.pend_px)
            if o.rem > 0:
                if got == 0:
                    o.n_miss += 1
                if p.limit_far:
                    self._rest_at(o, o.pend_px)
                elif p.table is not None or p.log_states:
                    o.cur_state = -1  # missed: the table decides afresh from the new state
                elif not keep:
                    self._schedule_join(o, due, 0 if p.fast_rejoin else self._lat(due))
        elif kind == "sweep":
            self._cancel_rest(o)
            self._sweep(o, None)
        elif kind == "join":
            if (
                o.rem > 0
            ):  # (an order that finished while its join was in flight has nothing to rest)
                self._join(o)
        elif kind == "pull":
            self._cancel_rest(o)
            o.pulled_t = ts
        self.act_t = 0
        if o.tr is not None:
            px = px0 if kind in ("ioc", "join") else 0
            o.tr.append(("act", due, kind, px, rem0 - o.rem, o.rest_px, o.ahead_qty, o.rem))
            if o.pend_kind:  # the action scheduled the next one (for example a re-join)
                self._tr_decide(o, due)

    def _decide(self, o: VOrder, ts: int) -> None:
        p = o.policy
        bk = self.book
        bb, ba = bk.best_bid, bk.best_ask
        if bb == 0 or ba == 0:
            return
        bq, aq = bk.level_qty(True, bb), bk.level_qty(False, ba)
        own_px = bb if o.is_buy else ba
        own_q = bq if o.is_buy else aq
        far_px, far_q = self._far_touch(o)
        if far_px == 0:
            return
        shown = o.disp if o.disp > 0 else o.rem
        mine = shown if (p.include_own and o.rest_px == own_px) else 0
        denom = own_q + mine + far_q
        imb = (own_q + mine) / denom if denom else 0.5
        micro = (
            (bb * aq + ba * bq) / (aq + bq) / self.tick if aq + bq else (bb + ba) / 2 / self.tick
        )
        adverse = (micro - o.micro0) if o.is_buy else (o.micro0 - micro)
        o.imb, o.adv = imb, adverse
        if o.away_t and o.rest_px == own_px:
            o.away_t = 0  # the price came back to our order
        if p.follow_alone:  # alone at a price better than the rest of our side
            stranded = (
                p.follow_ms >= 0
                and o.rest_px != 0
                and ((o.rest_px > bb) if o.is_buy else (o.rest_px < ba))
            )
        else:  # ... and the far side has re-formed at our price
            stranded = (
                p.follow_ms >= 0
                and o.rest_px != 0
                and ((o.rest_px >= ba) if o.is_buy else (o.rest_px <= bb))
            )
        if not stranded:
            o.strand_t = 0
            o.lone_fill = 0
        if adverse >= p.stop_ticks:
            o.stopped = True
            o.pend_kind, o.pend_t = "sweep", ts + self._lat(ts)
        elif ts - o.t_arr >= int(p.horizon_s * 1e9):
            o.timed_out = True
            o.pend_kind, o.pend_t = "sweep", ts + self._lat(ts)
        elif p.table is not None or p.log_states:
            self._decide_table(o, ts, far_px)
        elif p.switch_s > 0 and not o.switched and ts - o.t_arr >= int(p.switch_s * 1e9):
            o.switched = True  # hand over to B0 mode
            if p.switch_take:  # finish with a limit at the far touch + 1 tick
                step = self.tick if o.is_buy else -self.tick
                o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self._lat(ts), far_px + step
            elif o.disp > 0:
                self._schedule_join(o, ts, self._lat(ts))  # show everything again
        elif (
            p.dead_s > 0
            and not o.dead_done
            and o.passive_qty == 0
            and ts - o.t_arr >= int(p.dead_s * 1e9)
        ):
            o.dead_done = True  # nothing has filled: take the far touch + 1 tick once
            step = self.tick if o.is_buy else -self.tick
            o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self._lat(ts), far_px + step
        elif p.oracle:
            against = (self.next_dir > 0) if o.is_buy else (self.next_dir < 0)
            if against:
                o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self._lat(ts), far_px
            elif o.rest_px != own_px:
                self._schedule_join(o, ts, self._lat(ts))
        elif stranded:
            # The other orders at our price are gone and the far side now quotes there: we are alone
            # one tick (or more) better than the market. Give it follow_ms, then join the real touch.
            if o.strand_t == 0:
                o.strand_t = ts
            wait = int(p.follow_ms * 1e6)
            heavy = (
                p.follow_share > 0
                and o.lone_fill > 0
                and o.lone_fill >= p.follow_share * (o.lone_fill + own_q)
            )
            if heavy or ts - o.strand_t >= wait:
                o.strand_t = 0
                o.n_follow += 1
                o.follow_ref = (bb, ba)
                self._schedule_join(o, ts, self._lat(ts))
            else:
                o.wake_t = o.strand_t + wait
        elif self._backoff(o, ts, imb, own_px, bb, ba):
            pass
        elif self._cross_now(o, ts, imb, far_q, far_px, own_px):
            o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self._lat(ts), far_px
        elif (
            o.rest_px == 0
            and o.n_join == 0
            and p.fresh_wait_s > 0
            and ts - o.t_arr < int(p.fresh_wait_s * 1e9)
            and (p.fresh_blind or not self._new_level(o, own_px, far_px, ba - bb >= 2 * self.tick))
        ):
            o.wake_t = o.t_arr + int(p.fresh_wait_s * 1e9)  # join anyway when the wait is over
            return
        elif p.hyst_s > 0 and self._hold_place(o, ts, far_px, imb):
            return
        elif (
            p.reload_ms > 0
            and o.rest_px == 0
            and o.slice_t
            and ts < o.slice_t + int(p.reload_ms * 1e6)
        ):
            o.wake_t = o.slice_t + int(p.reload_ms * 1e6)  # the next slice waits for the book
            return
        elif (
            p.improve_wide
            and ba - bb >= 2 * self.tick
            and (
                (o.rest_px < bb + self.tick)
                if o.is_buy
                else (o.rest_px == 0 or o.rest_px > ba - self.tick)
            )
            and not (p.follow_alone and o.follow_ref == (bb, ba))
        ):
            # the spread has opened: rest one tick inside it, first in the queue that forms there
            self._schedule_join(
                o, ts, self._lat(ts), at=bb + self.tick if o.is_buy else ba - self.tick
            )
        elif (
            p.behind_max_s > 0
            and o.behind_ref
            and (
                (o.rest_px < own_px) if o.is_buy else (o.rest_px > own_px)
            )  # really behind the touch
            and ts - o.t_arr >= int(p.behind_max_s * 1e9)  # one deadline for the whole order
        ):
            o.behind_done = True  # waited long enough one tick behind: step up to the touch
            self._schedule_join(o, ts, self._lat(ts))
        elif (
            o.rest_px == 0
            and not o.pulled_t
            and p.short_q_mult > 0
            and own_q > max(50.0, p.short_q_mult * o.rem)
            and ts - o.t_arr < int(p.short_q_wait_s * 1e9)
        ):
            return  # the queue is long: a small order at its back fills only when the level breaks
        elif o.rest_px == 0:
            if o.pulled_t:  # pulled: wait for the mid to move or for pull_wait_ms
                if bb + ba == o.pulled_mid and ts - o.pulled_t < int(p.pull_wait_ms * 1e6):
                    return
                o.pulled_t = 0
            self._schedule_join(o, ts, self._lat(ts))
        elif (
            p.pull_k > 0
            and o.rest_px == own_px
            and o.ahead_qty <= p.pull_k * shown
            and self.recent_vol(o.is_buy, ts) >= p.pull_k * shown
        ):
            # our side is being hit hard and we are near the front: step out (after latency)
            o.pend_kind, o.pend_t = "pull", ts + self._lat(ts)
            o.pulled_mid = bb + ba
        elif o.rest_px != own_px and not p.keep_on_miss:
            ref = o.behind_ref or o.rest_px
            moved_away = (own_px > ref) if o.is_buy else (own_px < ref)
            if moved_away:
                hold = p.away_hold_ms
                one_tick = abs(own_px - ref) == self.tick
                if p.protect_ms > 0 and one_tick and o.ahead_qty <= 0.25 * o.rem:
                    hold = max(hold, p.protect_ms)
                if hold > 0 and one_tick:
                    if o.away_t == 0:
                        o.away_t, o.wake_t = ts, ts + int(hold * 1e6)
                        return  # keep the old order and its priority for a moment
                    if ts - o.away_t < int(hold * 1e6):
                        return
                o.away_t = 0
                o.moves_since_fill += 1
                o.n_moves += 1
                if p.switch_moves and o.n_moves >= p.switch_moves and not o.switched:
                    o.switched = True  # the market is running away: finish like B0
                self._schedule_join(o, ts, self._lat(ts))

    def _hold_place(self, o: VOrder, ts: int, far_px: int, imb: float) -> bool:
        """``hyst_s``: keep a resting order where it is while the market stands exactly one tick
        away from it (the other side's best is two ticks from our price)."""
        p = o.policy
        if o.rest_px == 0 or (p.hyst_n and o.hyst_fail >= p.hyst_n):
            return False
        gap = (far_px - o.rest_px) if o.is_buy else (o.rest_px - far_px)
        if gap != 2 * self.tick:
            if o.hyst_t > 0 and gap > 2 * self.tick:
                o.hyst_fail += 1  # the market went on while we held
            o.hyst_t = 0  # back at our price, or a second tick away: no hold
            return False
        if p.hyst_kind:
            own = self.book.best_bid if o.is_buy else self.book.best_ask
            left = (own > o.rest_px) if o.is_buy else (0 < own < o.rest_px)
            if (p.hyst_kind == 1) == left:
                if o.hyst_t > 0:
                    o.hyst_t = -1  # the move has turned into the kind that is not held
                return False
        if o.hyst_t == 0:
            o.hyst_t = ts
        if o.hyst_t < 0 or ts - o.hyst_t >= int(p.hyst_s * 1e9):
            if o.hyst_t > 0:
                o.hyst_fail += 1  # held for hyst_s and the market did not come back
            o.hyst_t = -1  # given up for this move: chase
            return False
        settle = o.hyst_t + int(p.hyst_settle_ms * 1e6)
        if (
            p.hyst_front > 0
            and ts >= settle
            and self.depth_n
            and o.ahead_qty > p.hyst_front * self.depth_sum / self.depth_n
        ):
            o.hyst_t = -1  # too far back in the queue to be worth holding
            return False
        if p.hyst_imb > 0 and ts >= settle and imb >= p.hyst_imb:
            o.hyst_t = -1  # the touch leans against the order: chase
            return False
        end = o.hyst_t + int(p.hyst_s * 1e9)
        o.wake_t = settle if (p.hyst_front > 0 or p.hyst_imb > 0) and ts < settle else end
        return True

    @staticmethod
    def _new_level(o: VOrder, own_px: int, far_px: int, wide: bool) -> bool:
        """Is a level forming on our side that we can join early (``fresh_wait_s``)? Either the other
        side's best has just stepped away and left the spread open (``improve_wide`` then forms the
        level), or our side now quotes at the price the other side gave up. A quote that returns to
        a price where OUR side has just broken does not count: that price is turning into the other
        side's. Follows both best prices while the order waits."""
        last_own, last_far = o.fresh_px, o.fresh_far
        o.fresh_px, o.fresh_far = own_px, far_px
        if last_own == 0:
            return False
        away = (far_px > last_far) if o.is_buy else (far_px < last_far)
        if away:
            o.fresh_vac = last_far  # the price the other side has just given up
        elif far_px != last_far:
            o.fresh_vac = 0  # the other side came toward us: nothing is vacant
        if o.fresh_vac and ((own_px >= o.fresh_vac) if o.is_buy else (own_px <= o.fresh_vac)):
            return True
        return away and wide and own_px == last_own and o.policy.improve_wide

    # ----- data-driven optimal policy (ustexec.mdp) -----------------------------------------
    def _cross_sign(self, ts: int) -> int:
        """Sign of the other contract's bid + ask change over the window received >= 1 ms ago."""
        if self.cross_ts is None or self.cross_v is None or len(self.cross_ts) == 0:
            return 0
        t1 = ts - mdp.CROSS_LAG_NS
        t0 = t1 - mdp.CROSS_WIN_NS
        i1 = int(np.searchsorted(self.cross_ts, t1, side="right")) - 1
        i0 = int(np.searchsorted(self.cross_ts, t0, side="right")) - 1
        if i1 < 0 or i0 < 0:
            return 0
        d = int(self.cross_v[i1]) - int(self.cross_v[i0])
        return (d > 0) - (d < 0)

    def mdp_state(self, o: VOrder, ts: int, status: int | None = None) -> int:
        """The discretized state (``ustexec.mdp.encode``) of order ``o`` at time ``ts``, causal:
        our book as of the current event, the other contract's book as of ``ts`` - 1 ms."""
        p = o.policy
        bk = self.book
        bb, ba = bk.best_bid, bk.best_ask
        buy = o.is_buy
        own_px, far_px = (bb, ba) if buy else (ba, bb)
        own_q, far_q = bk.level_qty(buy, own_px), bk.level_qty(not buy, far_px)
        sgn = 1 if buy else -1  # adverse = up for a buy
        if status is None:
            if o.rest_px == 0:
                status = mdp.NONE
            elif o.rest_px == own_px:
                b = mdp.share_bucket(o.ahead_qty, own_q, 0.1, 0.5)
                status = (mdp.T_BACK, mdp.T_MID, mdp.T_FRONT)[b]
            elif (o.rest_px > own_px) if buy else (o.rest_px < own_px):
                status = mdp.INSIDE
            else:
                b = mdp.share_bucket(o.ahead_qty, bk.level_qty(buy, o.rest_px), 0.5, 0.5)
                status = mdp.B_BACK if b == 0 else mdp.B_FRONT
        n = len(self.mid_ts)
        nchg = n - bisect_right(self.mid_ts, ts - mdp.VOL_NS)
        j = bisect_right(self.mid_ts, ts - mdp.DRIFT_NS) - 1
        now = bb + ba
        drift = sgn * (now - self.mid_v[j]) if j >= 0 else 0
        moves = sgn * (own_px - o.own0) // self.tick if o.own0 else 0
        return mdp.encode(
            {
                "size": int(o.total > p.mdp_split),
                "spread": int(ba - bb >= 2 * self.tick),
                "imb": mdp.imb_bucket(own_q, far_q),
                "depth": int(far_q > p.mdp_depth),
                "status": status,
                "vol": int(nchg >= p.mdp_vol),
                "drift": mdp.sign3(drift),
                "cross": mdp.sign3(sgn * self._cross_sign(ts)),
                "moves": min(2, max(0, moves)),
            }
        )

    def _decide_table(self, o: VOrder, ts: int, far_px: int) -> None:
        p = o.policy
        bb, ba = self.book.best_bid, self.book.best_ask
        wide = ba - bb >= 2 * self.tick
        s = self.mdp_state(o, ts)
        if s != o.cur_state:
            a = p.table[s] if p.table is not None else mdp.DEFAULT
            if a == mdp.DEFAULT or (a == mdp.A_INSIDE and not wide):
                a = mdp.default_action(wide)
            dev = 0
            if (
                p.explore > 0
                and not (p.explore_once and o.deviated)
                and self.rng.random() < p.explore
            ):
                opts = [x for x in mdp.feasible(wide) if x not in (mdp.A_CROSS, a)]
                a = opts[int(self.rng.integers(len(opts)))]
                o.deviated, dev = True, 1
            o.cur_state, o.cur_action = s, a
            if p.log_states:
                o.log.append((ts, s, a, (bb + ba) // self.tick, o.rem, o.cash, dev))
                if a != mdp.A_CROSS:  # what crossing now would have done, without doing it
                    self.shadow_seq += 1
                    heapq.heappush(
                        self.shadow_q,
                        (ts + self._lat(ts), self.shadow_seq, o, len(o.log) - 1, far_px),
                    )
        a = o.cur_action
        step = self.tick if o.is_buy else -self.tick
        own_px = bb if o.is_buy else ba
        if a == mdp.A_CROSS:
            if not (o.rest_px and ((o.rest_px >= far_px) if o.is_buy else (o.rest_px <= far_px))):
                o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self._lat(ts), far_px
        elif a == mdp.A_WAIT:
            if o.rest_px:
                o.pend_kind, o.pend_t = "pull", ts + self._lat(ts)
        else:
            if a == mdp.A_BEHIND:
                target = own_px - step
            elif a == mdp.A_INSIDE and wide:
                target = own_px + step
            else:
                target = own_px
            better = o.rest_px and ((o.rest_px > target) if o.is_buy else (o.rest_px < target))
            if o.rest_px != target and not (better and a != mdp.A_BEHIND):
                # touch and inside keep an order already resting at a better price (as B1 does)
                self._schedule_join(o, ts, self._lat(ts), at=target)

    def _run_shadows(self, ts: int) -> None:
        """Shadow crosses due by ``ts``: the fill a FAK sent at the epoch would get now."""
        bk = self.book
        while self.shadow_q and self.shadow_q[0][0] <= ts:
            _, _, o, idx, limit = heapq.heappop(self.shadow_q)
            want = o.log[idx][4]
            far_bid = not o.is_buy
            side = bk.bids if far_bid else bk.asks
            got, cash = 0, 0.0
            for px in bk.prices(far_bid):
                if (px > limit) if o.is_buy else (px < limit):
                    break
                q = min(want - got, side[px].qty)
                got += q
                cash += px / self.tick * q
                if got >= want:
                    break
            s2 = self.mdp_state(o, ts, status=mdp.NONE)
            o.shadow.append((idx, got, cash, (bk.best_bid + bk.best_ask) // self.tick, s2, ts))

    def _backoff(self, o: VOrder, ts: int, imb: float, own_px: int, bb: int, ba: int) -> bool:
        """The back-off rule. Returns True when it has decided what the order does now."""
        p = o.policy
        if p.backoff_imb < 0 or o.switched:
            return False
        step = self.tick if o.is_buy else -self.tick
        at_touch = o.rest_px == own_px
        thin = at_touch and ba - bb == self.tick and imb <= p.backoff_imb
        if thin:  # enter (or step back again from the level the market has come down to)
            o.back_ref, o.back_t = own_px, ts
            o.n_back += 1
            o.wake_t = ts + int(p.backoff_max_ms * 1e6)
            self._schedule_join(o, ts, self._lat(ts), at=own_px - step)
            o.pend_ref = own_px
            return True
        if o.back_ref == 0:
            return False
        left = o.back_ref
        moved_away = (own_px > left) if o.is_buy else (own_px < left)
        timed = ts - o.back_t >= int(p.backoff_max_ms * 1e6)
        recovered = own_px == left and imb >= p.backoff_up
        if moved_away or timed or recovered:
            o.back_ref = 0
            behind = o.rest_px != 0 and ((o.rest_px < own_px) if o.is_buy else (o.rest_px > own_px))
            if behind:
                o.behind_ref = 0
                self._schedule_join(o, ts, self._lat(ts))  # back to the touch, at the back
                return True
            return False
        return p.backoff_stay  # still backed off: optionally hold the lower price whatever opens

    def _race_cross(self, o: VOrder, threshold_met: bool) -> bool | None:
        """An 'or' miss leaves the policy's ordinary triggers to decide."""
        p = o.policy
        race = (self.race_now[0] if o.is_buy else self.race_now[1]) >= p.race_q
        if p.race_mode == "replace":
            return race
        if p.race_mode == "and":
            return race and threshold_met
        return True if race else None

    def _cross_now(
        self, o: VOrder, ts: int, imb: float, far_q: int, far_px: int, own_px: int
    ) -> bool:
        p = o.policy
        if o.rest_px and ((o.rest_px >= far_px) if o.is_buy else (o.rest_px <= far_px)):
            return False  # already resting at (or through) the far price
        if p.chase_moves and o.moves_since_fill >= p.chase_moves:
            if imb >= p.chase_theta:
                if o.chase_arm_t == 0:
                    o.chase_arm_t = ts
                    o.wake_t = ts + int(p.chase_confirm_ms * 1e6)
                elif ts - o.chase_arm_t >= int(p.chase_confirm_ms * 1e6):
                    o.chase_arm_t, o.moves_since_fill = 0, 0
                    return True  # the chase is running away: one rescue cross
            else:
                o.chase_arm_t = 0
        if o.switched:
            return imb >= p.switch_theta
        if p.cross_stages:
            since = (self.recv_now if self.recv_since and self.recv_now else ts) - o.t_arr
            left = int(p.horizon_s * 1e9) - since
            th = p.theta
            for left_s, after_s, theta in p.cross_stages:
                if theta < th and left <= int(left_s * 1e9) and since >= int(after_s * 1e9):
                    th = theta
            if self.stage_race and p.race_q > 0:
                decision = self._race_cross(o, imb >= th)
                if decision is not None:
                    return decision
            return imb >= th
        if p.early_s > 0 and ts - o.t_arr < int(p.early_s * 1e9) and imb < p.early_theta:
            return False
        if p.confirm_ms > 0:
            if imb < p.theta:
                o.arm_t = 0
                return False
            if o.arm_t == 0 or o.arm_px != far_px:
                o.arm_t, o.arm_px = ts, far_px
                return False
            return ts - o.arm_t >= int(p.confirm_ms * 1e6)
        if p.hold_front >= 0 and o.rest_px == own_px and o.ahead_qty <= p.hold_front:
            return False  # near the front of the queue: keep the priority
        if p.race_q > 0:
            decision = self._race_cross(o, imb >= p.theta)
            if decision is not None:
                return decision
        if p.flip_model is not None:
            mu, sd, coef, b = p.flip_model
            x = features(self.book, self.flow, o.is_buy, ts, self.last_move_ts, self.tick)
            z = b + sum(c * (v - m) / s for c, v, m, s in zip(coef, x, mu, sd, strict=True))
            if 1.0 / (1.0 + np.exp(-z)) >= p.flip_p:
                return True
        elif imb >= p.theta:
            return True
        if p.size_k > 0 and far_q <= p.size_k * o.rem:
            return True
        if p.last_lots > 0 and far_q <= p.last_lots:
            return True
        if p.race_k > 0:
            expected = self.depletion_in(not o.is_buy, ts, self.latency_ns)
            if far_q <= p.race_k * expected:
                return True
        return False

    def exec_due(self, ts: int) -> None:
        """Run actions that reach the exchange at or before ``ts``, before that event is applied."""
        self.now = ts
        if self.shadow_q:
            self._run_shadows(ts)
        nxt = self.shadow_q[0][0] if self.shadow_q else 1 << 62
        for o in self.active:
            if (
                self.wake_exact
                and o.wake_t
                and o.wake_t <= ts
                and o.started
                and o.rem > 0
                and not o.pend_kind
            ):
                # a wake-up that fell between two events: decide at its own time on the book
                # before this event, not after the event has been applied
                due, o.wake_t = o.wake_t, 0
                self._decide(o, due)
                if o.tr is not None and o.pend_kind:
                    self._tr_decide(o, due)
            for _ in range(4):  # an action can chain another that is also due before this event
                if not (o.pend_kind and o.pend_t <= ts):
                    break
                due = min(ts, o.pend_t)
                self._execute_pending(o, ts)
                self.dirty = True
                if self.ack_decide and o.rem > 0 and not o.pend_kind:
                    self._decide(o, due)  # the book before this event is the book known at ``due``
                    if o.tr is not None and o.pend_kind:
                        self._tr_decide(o, due)
            if o.pend_kind and o.pend_t < nxt:
                nxt = o.pend_t
            if o.arm_t and o.policy.confirm_ms > 0:
                wake = o.arm_t + int(o.policy.confirm_ms * 1e6)
                if wake <= ts:
                    self.dirty = True  # a confirmation is due: make the next step decide
                nxt = min(nxt, wake)
            if o.wake_t:
                if o.wake_t <= ts:
                    self.dirty, o.wake_t = True, 0
                else:
                    nxt = min(nxt, o.wake_t)
            if o.clock_t:
                if o.clock_t <= ts:
                    self.dirty = True  # a set time has come: decide after this event
                else:
                    nxt = min(nxt, o.clock_t)
        self.next_pend = nxt

    def _clock(self, o: VOrder, ts: int) -> int:
        """The first time after ``ts`` at which a rule with ``timer`` must decide again (0 = none)."""
        p = o.policy
        end = o.t_arr + int(p.horizon_s * 1e9)
        marks = [end]
        if p.switch_s > 0:
            marks.append(o.t_arr + int(p.switch_s * 1e9))
        for left_s, after_s, _ in p.cross_stages:
            marks += [end - int(left_s * 1e9), o.t_arr + int(after_s * 1e9)]
        return min((m for m in marks if m > ts), default=0)

    def step(self, ts: int, tob_changed: bool) -> None:
        self.now = ts
        if not self.every_event and not tob_changed and not self.dirty and ts < self.next_pend:
            return
        self.dirty = False
        nxt = self.shadow_q[0][0] if self.shadow_q else 1 << 62
        still: list[VOrder] = []
        for o in self.active:
            if not o.started:
                if self.book.best_bid == 0 or self.book.best_ask == 0:
                    still.append(o)
                    continue
                self._start(o)
            if o.pend_kind and ts >= o.pend_t:
                self._execute_pending(o, ts)
            if o.top:  # a better price on our side ends our TOP status
                own = self.book.best_bid if o.is_buy else self.book.best_ask
                if own and ((own > o.rest_px) if o.is_buy else (own < o.rest_px)):
                    o.top = False
            o.need_slice = (
                False  # a finished slice is re-planned by _decide from the post-event book
            )
            if o.rem > 0 and not o.pend_kind:
                self._decide(o, ts)
                if o.tr is not None and o.pend_kind:
                    self._tr_decide(o, ts)
                if o.pend_kind and o.pend_t <= ts:
                    self._execute_pending(o, ts)
            if o.rem > 0:
                still.append(o)
                if o.pend_kind and o.pend_t < nxt:
                    nxt = o.pend_t
                if o.arm_t and o.policy.confirm_ms > 0:  # wake up when the confirmation is due
                    nxt = min(nxt, o.arm_t + int(o.policy.confirm_ms * 1e6))
                if o.wake_t > ts:
                    nxt = min(nxt, o.wake_t)
                if o.policy.timer:
                    o.clock_t = self._clock(o, ts)
                    if o.clock_t:
                        nxt = min(nxt, o.clock_t)
            else:
                o.t_done = ts
                self._cancel_rest(o)
                self._release_took(o)
        self.active = still
        self.next_pend = nxt


def run(
    recs: np.ndarray,
    tick: int,
    arrivals: list[tuple[int, bool, int]],
    policies: list[Policy],
    latency_ns: int = 1_000_000,
    next_dir: np.ndarray | None = None,
    race_prob: tuple[np.ndarray, np.ndarray] | None = None,
    prorata: float = 0.0,
    cross: tuple[np.ndarray, np.ndarray] | None = None,
    seed: int = 0,
    kalgo: bool = False,
    k_conserve: bool = False,
    pr_fix: bool = False,
    trace: bool = False,
    observer: Callable[[Sim, int], bool] | None = None,
    ts_event: np.ndarray | None = None,
    ack_decide: bool = False,
    wake_exact: bool = False,
    coalesce: bool = False,
    skip_aggr_fills: bool = False,
    recv_since: bool = False,
    stage_race: bool = False,
    every_event: bool = False,
    lone_level_share: bool = False,
    recheck_hold: bool = False,
) -> list[VOrder]:
    """Replay one instrument-day. ``arrivals`` = (ts_recv ns, is_buy, contracts), sorted by time.

    ``ts_event`` (one matching-engine time per record, ``mbo.load_event_ts``) switches the replay
    to the exchange clock: see the module docstring. ``ack_decide``, ``wake_exact``: see ``Sim``.
    ``coalesce``: events that the feed delivered at the same receive time (one packet) are read
    together and decided on once, after the last of them, instead of once per event.
    ``recv_since``: see ``Sim.recv_since`` (off by default, so every stored result is unchanged).
    ``stage_race``: combine a positive race_q with the active cross_stages threshold using
    race_mode ("or", "and" or "replace"). By default staged policies ignore the race signal.
    ``every_event``: decide at every exchange event end (packet end with coalesce), even if
    the touch is unchanged. Otherwise a signal can be missed or seen only because another
    order happened to wake the shared decision pass.
    ``lone_level_share``: for the one calibrated draw per parent and price, use the displayed
    child and displaced lots at that price. The default uses the whole parent remainder.
    ``recheck_hold``: with conserve=2, block a taker join only if displaced lots still stand at
    the child's limit or better on landing. The default uses the decision-time hold flag.
    ``skip_aggr_fills``: a Fill record that names the aggressor of its own event (a resting order
    that was modified to cross; about 0.8% of Fill records) is not a passive fill and is not
    passed to the fill model. Without it such a record can credit an order of ours that rests,
    locked, at the price the aggressor paid (measured: 0.2% of lots, at a price the order could
    have taken anyway).

    ``trace`` keeps each order's raw lifetime rows in ``VOrder.tr``; ``observer`` is called with
    (sim, ts) at the end of every exchange event and stops the replay when it returns True. Both
    only read the replay (``ustexec.lifetime``); results are the same with and without them.

    ``cross`` = the other contract's (ts_recv, bid + ask) series (``mid_series``), for the mdp
    state; ``seed`` drives the exploration of data-collection policies.

    ``next_dir`` (one value per exchange event) is look-ahead information used only by the
    diagnostic oracle policy; see ``next_mid_dir``.

    ``kalgo`` = allocate matches at our price by CME's K algorithm (``k_alloc``; ZT outrights)
    instead of the ``prorata`` split approximation.
    """
    sim = Sim(
        tick=tick,
        latency_ns=latency_ns,
        prorata=prorata,
        kalgo=kalgo,
        k_conserve=k_conserve,
        pr_fix=pr_fix,
        rng=np.random.default_rng(seed),
        ack_decide=ack_decide,
        wake_exact=wake_exact,
        recv_since=recv_since,
        stage_race=stage_race,
        every_event=every_event,
        lone_level_share=lone_level_share,
        recheck_hold=recheck_hold,
    )
    if cross is not None:
        sim.cross_ts, sim.cross_v = cross
    book = sim.book
    act = recs["action"]
    side = recs["side"]
    oid_a = recs["order_id"].astype(np.int64)
    px_a = recs["price"]
    sz_a = recs["size"].astype(np.int64)
    fl = recs["flags"]
    ts_a = recs["ts_recv"].astype(np.int64)
    recv_a: np.ndarray | None = None
    if ts_event is not None:
        if len(ts_event) != len(recs):
            raise ValueError("ts_event needs one value per record")
        recv_a = ts_a
        # stream order is exchange order; the running maximum only guards against a stale stamp
        ts_a = np.minimum(np.maximum.accumulate(ts_event.astype(np.int64)), recv_a)
    seen_a = ts_a if recv_a is None else recv_a  # when the feed showed each record
    pending = sorted(arrivals)
    nxt = 0
    last_tob: tuple[int, int, int, int] = (0, 0, 0, 0)
    ev = -1  # index of the current exchange event (F_LAST records)
    if next_dir is not None and len(next_dir):
        sim.ev_dir = int(next_dir[0])
    ev_aggr: set[int] = set()  # order ids that traded as aggressor in the current exchange event
    at_start = True
    grp: dict[int, int] = {}  # K matching: fills of the current match (one aggressor, one level)
    grp_key = (False, 0)
    for k in range(len(recs)):
        if at_start and (sim.active or sim.shadow_q) and int(ts_a[k]) >= sim.next_pend:
            sim.exec_due(int(ts_a[k]))
        at_start = bool(fl[k] & F_LAST)
        a = act[k]
        if a == b"T":
            if oid_a[k]:
                ev_aggr.add(int(oid_a[k]))
        elif a == b"F" and skip_aggr_fills and int(oid_a[k]) in ev_aggr:
            pass  # the aggressor's own fill: not passive flow
        elif a == b"F":
            is_bid = side[k] == b"B"
            if int(px_a[k]) == (book.best_bid if is_bid else book.best_ask):
                sim.flow.on("trade", is_bid, int(sz_a[k]), int(ts_a[k]))
            sim.on_fill(int(oid_a[k]), is_bid, int(px_a[k]), int(sz_a[k]), int(ts_a[k]))
            if kalgo:
                grp_key = (is_bid, int(px_a[k]))
                grp[int(oid_a[k])] = grp.get(int(oid_a[k]), 0) + int(sz_a[k])
                nk = k + 1
                if (
                    fl[k] & F_LAST
                    or nk == len(recs)
                    or act[nk] != b"F"
                    or (side[nk] == b"B", int(px_a[nk])) != grp_key
                ):  # the match is complete: allocate it, then remember fills until the Cancels
                    if sim.active:
                        sim.on_match(grp_key[0], grp_key[1], grp)
                    for o_, f_ in grp.items():
                        sim.kpend[o_] = sim.kpend.get(o_, 0) + f_
                    grp = {}
        elif a == b"A":
            is_bid = side[k] == b"B"
            if kalgo:
                _k_top_add(sim, int(oid_a[k]), is_bid, int(px_a[k]))
            book.add(int(oid_a[k]), is_bid, int(px_a[k]), int(sz_a[k]))
            if int(px_a[k]) == (book.best_bid if is_bid else book.best_ask):
                sim.flow.on("add", is_bid, int(sz_a[k]), int(ts_a[k]))
            if sim.active:
                sim.on_cross_add(
                    is_bid,
                    int(px_a[k]),
                    int(sz_a[k]),
                    int(oid_a[k]),
                    int(oid_a[k]) in ev_aggr,
                    int(ts_a[k]),
                )
        elif a == b"C":
            oid = int(oid_a[k])
            cloc = book.where.get(oid)
            if cloc is not None and cloc[1] == (book.best_bid if cloc[0] else book.best_ask):
                sim.flow.on("cancel", cloc[0], int(sz_a[k]), int(ts_a[k]))
            was_fill = kalgo and sim.kpend.get(oid, 0) > 0
            if kalgo:
                left = sim.kpend.get(oid, 0) - int(sz_a[k])
                if left > 0:
                    sim.kpend[oid] = left
                else:
                    sim.kpend.pop(oid, None)
                if (
                    cloc is not None
                    and book.order_size(oid) <= int(sz_a[k])
                    and sim.top_of.get(cloc) == oid
                ):
                    del sim.top_of[cloc]
            book.remove(oid, int(sz_a[k]))
            if oid in sim.owners:
                sim.on_change(oid, book.order_size(oid), fill=was_fill)
            if oid in sim.takers:
                sim._took_change(oid, book.order_size(oid))
        elif a == b"M":
            oid = int(oid_a[k])
            loc = book.where.get(oid)
            old = book.order_size(oid)
            new_px, new_sz = int(px_a[k]), int(sz_a[k])
            m_fill = kalgo and sim.kpend.get(oid, 0) > 0
            if kalgo:
                sim.kpend.pop(oid, None)
                if loc is not None and loc[1] != new_px:
                    if sim.top_of.get(loc) == oid:
                        del sim.top_of[loc]
                    _k_top_add(sim, oid, side[k] == b"B", new_px)
            book.modify(oid, side[k] == b"B", new_px, new_sz)
            if oid in sim.owners:
                kept = loc is not None and loc[1] == new_px and new_sz <= old
                sim.on_change(oid, new_sz if kept else 0, fill=m_fill and kept)
            if oid in sim.takers:
                kept = loc is not None and loc[1] == new_px and new_sz <= old
                sim._took_change(oid, new_sz if kept else 0, lost=not kept)
            if sim.active and loc is not None and loc[1] != new_px:
                sim.on_cross_add(side[k] == b"B", new_px, new_sz, oid, oid in ev_aggr, int(ts_a[k]))
        elif a == b"R":
            book.clear()
            sim.top_of.clear()
            sim.kpend.clear()
        if not fl[k] & F_LAST:
            continue
        if ev_aggr:
            ev_aggr.clear()
        ts = int(ts_a[k])
        ev += 1
        if next_dir is not None:
            sim.next_dir = int(next_dir[ev])
            sim.ev_dir = int(next_dir[ev + 1]) if ev + 1 < len(next_dir) else 0
        if race_prob is not None:
            sim.race_now = (float(race_prob[0][ev]), float(race_prob[1][ev]))
        bb, ba = book.best_bid, book.best_ask
        tob = (bb, ba, book.level_qty(True, bb), book.level_qty(False, ba))
        if bb + ba != last_tob[0] + last_tob[1]:
            sim.last_move_ts = ts
            if bb and ba:
                sim.mid_ts.append(ts)
                sim.mid_v.append(bb + ba)
        changed = tob != last_tob
        last_tob = tob
        if changed and bb and ba:  # hyst_front: mean touch size so far today
            sim.depth_sum += 0.5 * (tob[2] + tob[3])
            sim.depth_n += 1
        t_seen = ts  # the time at which the feed showed this event (arrivals are wall-clock times)
        if recv_a is not None:
            t_seen = sim.recv_now = int(recv_a[k])
        while nxt < len(pending) and pending[nxt][0] <= t_seen:
            t_arr, is_buy, size = pending[nxt]
            for pol in policies:
                o = VOrder(policy=pol, is_buy=is_buy, total=size, t_arr=t_arr)
                if trace:
                    o.tr = []
                sim.orders.append(o)
                sim.active.append(o)
            sim.dirty = True
            nxt += 1
        if sim.active:
            if coalesce and k + 1 < len(recs) and seen_a[k + 1] == seen_a[k]:
                sim.dirty = sim.dirty or changed  # more of this packet follows: decide after it
            else:
                sim.step(ts, changed)
        if observer is not None and observer(sim, ts):
            break
    return sim.orders


def _k_top_add(sim: Sim, oid: int, is_bid: bool, px: int) -> None:
    """Before a real order is added at ``px``: it gets TOP status if it betters the market; a better
    price ends the TOP status of orders at the price it betters."""
    if px == UNDEF_PRICE:
        return
    best = sim.book.best_bid if is_bid else sim.book.best_ask
    if best == 0 or ((px > best) if is_bid else (px < best)):
        for key in [x for x in sim.top_of if x[0] == is_bid]:
            del sim.top_of[key]
        sim.top_of[(is_bid, px)] = oid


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


def mid_series(recs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(ts_recv, bid + ask) at every exchange event that changes a two-sided mid (cross input)."""
    book = Book()
    ts_out: list[int] = []
    v_out: list[int] = []
    act, side = recs["action"], recs["side"]
    oid, px, sz, fl = (
        recs["order_id"].astype(np.int64),
        recs["price"],
        recs["size"].astype(np.int64),
        recs["flags"],
    )
    ts_a = recs["ts_recv"].astype(np.int64)
    last = 0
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
        if fl[k] & F_LAST and book.best_bid and book.best_ask:
            m = book.best_bid + book.best_ask
            if m != last:
                ts_out.append(int(ts_a[k]))
                v_out.append(m)
                last = m
    return np.asarray(ts_out, dtype=np.int64), np.asarray(v_out, dtype=np.int64)
