"""WP0 check: rebuilt L1 from MBO against Databento bbo-1s, New York 08:00-15:00."""

from __future__ import annotations

import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.book import F_LAST, Book
from ustexec.mbo import config_path, load_day

NY = ZoneInfo("America/New_York")


def replay_l1(recs: np.ndarray) -> pd.DataFrame:
    book = Book()
    act = recs["action"]
    side = recs["side"]
    oid = recs["order_id"].astype(np.int64)
    px = recs["price"]
    sz = recs["size"].astype(np.int64)
    fl = recs["flags"]
    ts = recs["ts_recv"].astype(np.int64)
    out_t, out = [], []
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
            bb, ba = book.best_bid, book.best_ask
            out_t.append(ts[k])
            out.append((bb, ba, book.level_qty(True, bb), book.level_qty(False, ba)))
    o = np.array(out, dtype=np.int64)
    return pd.DataFrame(
        o, columns=["bid", "ask", "bq", "aq"], index=pd.DatetimeIndex(out_t, tz="UTC")
    )


def main(day: str, symbol: str = "ZN.v.0") -> None:
    t0 = time.time()
    d = load_day(day, symbol)
    l1 = replay_l1(d.recs)
    t1 = time.time()
    iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    root = symbol.split(".")[0]
    bbo = pd.concat(
        pd.read_parquet(p) for p in config_path("bbo_1s").glob(f"root={root}/date={iso}/*.parquet")
    )
    bbo = bbo[bbo["instrument_id"] == d.instrument_id].set_index("ts_recv").sort_index()
    lo = datetime.fromisoformat(iso).replace(hour=8, tzinfo=NY)
    hi = lo.replace(hour=15)
    bbo = bbo[(bbo.index >= lo) & (bbo.index < hi)]
    pos = l1.index.searchsorted(bbo.index, side="right") - 1
    ours = l1.iloc[pos]
    ok_px = (
        np.round(ours["bid"].to_numpy() / 1e9, 9) == np.round(bbo["bid_px_00"].to_numpy(), 9)
    ) & (np.round(ours["ask"].to_numpy() / 1e9, 9) == np.round(bbo["ask_px_00"].to_numpy(), 9))
    ok_sz = (ours["bq"].to_numpy() == bbo["bid_sz_00"].to_numpy()) & (
        ours["aq"].to_numpy() == bbo["ask_sz_00"].to_numpy()
    )
    print(
        f"{day} {symbol} iid={d.instrument_id} records={len(d.recs):,} replay={t1 - t0:.1f}s "
        f"seconds={len(bbo):,} price_match={ok_px.mean():.5f} size_match={ok_sz.mean():.5f}"
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
