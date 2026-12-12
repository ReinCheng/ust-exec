"""Wave 2 data: features at top-of-book changes plus the look-ahead label (training only).

Label ``against`` = the next mid change goes against an order resting on that side
(for a resting buy: the mid moves up, i.e. the ask cleared first). Rows are sampled at
exchange events that change the top of book, New York 08:00-15:00, both sides.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.book import F_LAST, Book
from ustexec.features import FEATURES, Flow, features
from ustexec.mbo import REPO, load_day

NY = ZoneInfo("America/New_York")
TICK = {
    "ZT": 3_906_250,
    "ZF": 7_812_500,
    "ZN": 15_625_000,
    "TN": 15_625_000,
    "ZB": 31_250_000,
    "UB": 31_250_000,
}


def one_day(args: tuple[str, str, int]) -> pd.DataFrame:
    day, symbol, every = args
    root = symbol.split(".")[0]
    tick = TICK[root]
    recs = load_day(day, symbol).recs
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = int(d0.replace(hour=8).timestamp() * 1e9), int(d0.replace(hour=15).timestamp() * 1e9)
    book, flow = Book(), Flow()
    act, side = recs["action"], recs["side"]
    oid, px, sz, fl = (
        recs["order_id"].astype(np.int64),
        recs["price"],
        recs["size"].astype(np.int64),
        recs["flags"],
    )
    ts_a = recs["ts_recv"].astype(np.int64)
    rows: list[list[float]] = []
    meta: list[tuple[int, int, int]] = []  # (event index, ts, own_is_bid)
    mids: list[int] = []
    ev_ts: list[int] = []
    last_tob = (0, 0, 0, 0)
    last_mid, last_move = 0, 0
    n_changes = 0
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
        bb, ba = book.best_bid, book.best_ask
        mid = bb + ba
        mids.append(mid)
        ev_ts.append(t)
        if mid != last_mid:
            last_mid, last_move = mid, t
        tob = (bb, ba, book.level_qty(True, bb), book.level_qty(False, ba))
        if tob == last_tob or not (lo <= t < hi) or not bb or not ba:
            last_tob = tob
            continue
        last_tob = tob
        n_changes += 1
        if n_changes % every:
            continue
        for own in (True, False):
            rows.append(features(book, flow, own, t, last_move, tick))
            meta.append((len(mids) - 1, t, int(own)))
    m = np.asarray(mids, dtype=np.int64)
    ts_ev = np.asarray(ev_ts, dtype=np.int64)
    nxt_dir = np.zeros(len(m), dtype=np.int8)
    nxt_t = np.full(len(m), -1, dtype=np.int64)
    d_, t_ = 0, -1
    for i in range(len(m) - 2, -1, -1):
        if m[i + 1] != m[i]:
            d_, t_ = (1 if m[i + 1] > m[i] else -1), int(ts_ev[i + 1])
        nxt_dir[i], nxt_t[i] = d_, t_
    out = pd.DataFrame(rows, columns=list(FEATURES))
    idx = np.array([r[0] for r in meta])
    out["ts"] = [r[1] for r in meta]
    out["own_is_bid"] = [r[2] for r in meta]
    dirs = nxt_dir[idx]
    out["against"] = np.where(out["own_is_bid"] == 1, dirs > 0, dirs < 0).astype(np.int8)
    out["ms_to_move"] = (nxt_t[idx] - out["ts"].to_numpy()) / 1e6
    out["day"] = day
    out["root"] = root
    return out[nxt_t[idx] > 0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="ZN.v.0")
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--every", type=int, default=5, help="keep every Nth top-of-book change")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    with ProcessPoolExecutor(a.workers) as ex:
        df = pd.concat(
            list(ex.map(one_day, [(d, a.symbol, a.every) for d in a.days])), ignore_index=True
        )
    out = REPO / "runs" / "flip" / f"{a.symbol.split('.')[0]}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    print(
        "wrote",
        out.relative_to(REPO),
        len(df),
        "rows; against rate",
        round(df["against"].mean(), 3),
    )


if __name__ == "__main__":
    main()
