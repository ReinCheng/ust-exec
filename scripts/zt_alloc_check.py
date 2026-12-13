"""Which matching algorithm explains ZT's real fills? (research/beat_b1/zt_prorata.md, part A)

For every aggressive match at one price level (a Trade record and the Fill records after it) we take
the resting queue just before the match (MBO, time priority), run candidate CME "K" (configurable)
allocations for the traded quantity, and count how often each candidate reproduces the real per-order
fills exactly. Matches that empty the whole level are skipped (every algorithm fills everyone).

    uv run --locked python scripts/zt_alloc_check.py --days 20261029 20261030 --symbol ZT.v.0
"""

from __future__ import annotations

import argparse
import math
from collections import Counter

from ustexec.book import UNDEF_PRICE, Book
from ustexec.mbo import load_day

Queue = list[tuple[int, int]]  # (order id, size) in time priority


def k_alloc(
    queue: Queue,
    q: int,
    *,
    top: int = 0,
    top_pct: float = 0.0,
    fifo_pct: float = 0.4,
    pr_min: int = 2,
    leveling: bool = True,
    pr_on_remaining: bool = True,
) -> dict[int, int]:
    """CME Globex "K" allocation of ``q`` lots to ``queue`` (TOP, Split, FIFO, Pro Rata, Leveling,
    FIFO), following CME's 'Matching Algorithm Steps' page. ``top`` = order id with TOP status."""
    left = dict(queue)
    out: dict[int, int] = {}

    def give(oid: int, n: int) -> None:
        if n > 0:
            out[oid] = out.get(oid, 0) + n
            left[oid] -= n

    if top and top in left and top_pct > 0:
        n = min(left[top], math.floor(q * top_pct))
        give(top, n)
        q -= n
    fifo_q = min(q, math.ceil(q * fifo_pct - 1e-9))
    pr_q = q - fifo_q
    for oid, _ in queue:  # FIFO share, time priority
        if fifo_q <= 0:
            break
        n = min(left[oid], fifo_q)
        give(oid, n)
        fifo_q -= n
    rest = fifo_q + pr_q
    if pr_q > 0:
        basis = {o: (left[o] if pr_on_remaining else s) for o, s in queue if left[o] > 0}
        tot = sum(basis.values())
        zero: list[int] = []
        for oid, s in basis.items():
            n = min(left[oid], math.floor(pr_q * s / tot)) if tot else 0
            if n < pr_min:
                n = 0
            if n == 0:
                zero.append(oid)
            give(oid, n)
            rest -= n
        if leveling:
            order = {o: i for i, (o, _) in enumerate(queue)}
            for oid in sorted(zero, key=lambda o: (-left[o], order[o])):
                if rest <= 0:
                    break
                if left[oid] > 0:
                    give(oid, 1)
                    rest -= 1
    for oid, _ in queue:  # residual FIFO
        if rest <= 0:
            break
        n = min(left[oid], rest)
        give(oid, n)
        rest -= n
    return out


CANDIDATES: dict[str, dict[str, object]] = {
    "replay_model(pro-rata by size, no rounding)": {},  # scored separately (expected share only)
    "K 40/60 min2 lev TOP100": {"fifo_pct": 0.4, "pr_min": 2, "leveling": True, "top_pct": 1.0},
    "K 40/60 min2 lev noTOP": {"fifo_pct": 0.4, "pr_min": 2, "leveling": True, "top_pct": 0.0},
    "K 40/60 min1 lev TOP100": {"fifo_pct": 0.4, "pr_min": 1, "leveling": True, "top_pct": 1.0},
    "K 40/60 min2 nolev TOP100": {"fifo_pct": 0.4, "pr_min": 2, "leveling": False, "top_pct": 1.0},
    "K 40/60 min2 lev TOP50": {"fifo_pct": 0.4, "pr_min": 2, "leveling": True, "top_pct": 0.5},
    "K 40/60 min3 lev TOP100": {"fifo_pct": 0.4, "pr_min": 3, "leveling": True, "top_pct": 1.0},
    "K 40/60 min2 lev TOP100 pr-on-original": {
        "fifo_pct": 0.4,
        "pr_min": 2,
        "leveling": True,
        "top_pct": 1.0,
        "pr_on_remaining": False,
    },
    "K 20/80 min2 lev TOP100": {"fifo_pct": 0.2, "pr_min": 2, "leveling": True, "top_pct": 1.0},
    "K 0/100 min2 lev TOP100": {"fifo_pct": 0.0, "pr_min": 2, "leveling": True, "top_pct": 1.0},
    "K 60/40 min2 lev TOP100": {"fifo_pct": 0.6, "pr_min": 2, "leveling": True, "top_pct": 1.0},
    "FIFO": {"fifo_pct": 1.0, "top_pct": 0.0},
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--symbol", default="ZT.v.0")
    ap.add_argument("--max-groups", type=int, default=200_000)
    ap.add_argument("--top-lost-when-bettered", action="store_true")
    a = ap.parse_args()
    hits: Counter[str] = Counter()
    n = 0
    top_seen = 0
    with_top = [0, 0]  # matches without / with a live TOP candidate at the level
    fifo_share = [0.0, 0.0]  # lots the 40% FIFO prefix would get vs what it got (by order)
    for day in a.days:
        recs = load_day(day, a.symbol).recs
        book = Book()
        top_of: dict[tuple[bool, int], int] = {}  # level -> order id that bettered the market
        pend: dict[int, int] = {}  # fills not yet applied to the book (the Cancel comes later)
        act, side = recs["action"], recs["side"]
        oid_a, px_a, sz_a = recs["order_id"], recs["price"], recs["size"]
        k, m = 0, len(recs)
        while k < m and n < a.max_groups:
            ac = act[k]
            if ac == b"T":
                is_bid = side[k] == b"A"  # a sell aggressor hits resting bids
                px = int(px_a[k])
                lvl = (book.bids if is_bid else book.asks).get(px)
                j = k + 1
                fills: dict[int, int] = {}
                while j < m and act[j] == b"F":
                    o = int(oid_a[j])
                    fills[o] = fills.get(o, 0) + int(sz_a[j])
                    j += 1
                if lvl is not None and fills:
                    queue = [(o, s - pend.get(o, 0)) for o, s in lvl.orders.items()]
                    queue = [(o, s) for o, s in queue if s > 0]
                    q = sum(fills.values())
                    lvl_q = sum(s for _, s in queue)
                    known = all(o in dict(queue) for o in fills)
                    if known and len(queue) >= 3 and q < lvl_q:
                        n += 1
                        top = top_of.get((is_bid, px), 0)
                        with_top[int(bool(top) and top in dict(queue))] += 1
                        top_seen += int(top in fills and top == queue[0][0])
                        for name, kw in CANDIDATES.items():
                            if not kw:
                                continue
                            pred = k_alloc(queue, q, top=top, **kw)  # type: ignore[arg-type]
                            if pred == fills:
                                hits[name] += 1
                        fifo_n = math.ceil(0.4 * q)
                        got = 0
                        for o, s in queue:
                            if fifo_n <= 0:
                                break
                            t = min(s, fifo_n)
                            fifo_share[0] += t
                            got += min(t, fills.get(o, 0))
                            fifo_n -= t
                        fifo_share[1] += got
                for o, s in fills.items():
                    pend[o] = pend.get(o, 0) + s
                k = j
                continue
            if ac == b"A" or ac == b"M":
                o = int(oid_a[k])
                isb = side[k] == b"B"
                p = int(px_a[k])
                if ac == b"M":
                    pend.pop(o, None)
                if p != UNDEF_PRICE:
                    best = book.best_bid if isb else book.best_ask
                    empty = (book.bids if isb else book.asks).get(p) is None
                    better = best == 0 or (p > best if isb else p < best)
                    if ac == b"A":
                        book.add(o, isb, p, int(sz_a[k]))
                    else:
                        loc = book.where.get(o)
                        if loc is not None and loc[1] != p:
                            top_of.pop((loc[0], loc[1]), None) if top_of.get(
                                (loc[0], loc[1])
                            ) == o else None
                        book.modify(o, isb, p, int(sz_a[k]))
                    if empty and better:
                        top_of[(isb, p)] = o
                    if a.top_lost_when_bettered:  # a better price on this side ends TOP below it
                        nb = book.best_bid if isb else book.best_ask
                        for key in [x for x in top_of if x[0] == isb and x[1] != nb]:
                            del top_of[key]
            elif ac == b"C":
                o = int(oid_a[k])
                c = int(sz_a[k])
                if o in pend:
                    pend[o] -= c
                    if pend[o] <= 0:
                        pend.pop(o)
                loc = book.where.get(o)
                book.remove(o, c)
                if loc is not None and book.where.get(o) is None and top_of.get(loc) == o:
                    del top_of[loc]
            elif ac == b"R":
                book.clear()
                top_of.clear()
                pend.clear()
            k += 1
    print(f"{a.symbol} days={len(a.days)} partial matches with >=3 resting orders: {n}")
    print(f"matches with a TOP candidate at the level: {with_top[1]} of {n}")
    print(f"TOP candidate filled while first in queue: {top_seen / max(n, 1):.3f}")
    print(
        f"lots the 40% FIFO prefix would get that the real prefix orders got: "
        f"{fifo_share[1] / max(fifo_share[0], 1):.3f}"
    )
    for name, kw in CANDIDATES.items():
        if kw:
            print(f"{hits[name] / max(n, 1):7.3f}  {name}")


if __name__ == "__main__":
    main()
