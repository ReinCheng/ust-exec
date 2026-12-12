"""Wave 2 'race' model: P(the far side clears within H ms), from causal top-of-book features.

Features for every exchange event (both sides) are computed in one pass over a day and scored in a
batch, so the simulator only looks probabilities up by event index. Models are cross-fitted by day
(two folds), so a day is always scored by a model that did not see it.
"""

from __future__ import annotations

import numpy as np

from ustexec.book import F_LAST, Book
from ustexec.features import FEATURES, Flow, features


def event_features(recs: np.ndarray, tick: int) -> tuple[np.ndarray, np.ndarray]:
    """Feature matrices (events x FEATURES) for a resting bid and for a resting ask.

    One row per exchange event (records with F_LAST), aligned with ``sim.run``'s event counter.
    Rows repeat the previous values when the top of book did not change.
    """
    book, flow = Book(), Flow()
    act, side = recs["action"], recs["side"]
    oid = recs["order_id"].astype(np.int64)
    px, sz, fl = recs["price"], recs["size"].astype(np.int64), recs["flags"]
    ts_a = recs["ts_recv"].astype(np.int64)
    n_ev = int((fl & F_LAST).astype(bool).sum())
    xb = np.zeros((n_ev, len(FEATURES)), dtype=np.float32)
    xa = np.zeros((n_ev, len(FEATURES)), dtype=np.float32)
    ev = -1
    last_tob = (0, 0, 0, 0)
    last_mid, last_move = 0, 0
    for k in range(len(recs)):
        a = act[k]
        is_bid = side[k] == b"B"
        t = int(ts_a[k])
        if a == b"A":
            book.add(int(oid[k]), is_bid, int(px[k]), int(sz[k]))
            if int(px[k]) == (book.best_bid if is_bid else book.best_ask):
                flow.on("add", is_bid, int(sz[k]), t)
        elif a == b"C":
            loc = book.where.get(int(oid[k]))
            if loc is not None and loc[1] == (book.best_bid if loc[0] else book.best_ask):
                flow.on("cancel", loc[0], int(sz[k]), t)
            book.remove(int(oid[k]), int(sz[k]))
        elif a == b"M":
            book.modify(int(oid[k]), is_bid, int(px[k]), int(sz[k]))
        elif a == b"F":
            if int(px[k]) == (book.best_bid if is_bid else book.best_ask):
                flow.on("trade", is_bid, int(sz[k]), t)
        elif a == b"R":
            book.clear()
        if not fl[k] & F_LAST:
            continue
        ev += 1
        bb, ba = book.best_bid, book.best_ask
        if bb + ba != last_mid:
            last_mid, last_move = bb + ba, t
        tob = (bb, ba, book.level_qty(True, bb), book.level_qty(False, ba))
        if tob == last_tob and ev > 0:
            xb[ev], xa[ev] = xb[ev - 1], xa[ev - 1]
            continue
        last_tob = tob
        if bb and ba:
            xb[ev] = features(book, flow, True, t, last_move, tick)
            xa[ev] = features(book, flow, False, t, last_move, tick)
    return xb, xa
