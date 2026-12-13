"""How likely is a touch level to clear, given its size against the far side? (real orders only)

Simulator-free calibration for the replay's lone-quote rule. For sampled one-tick book states we
record the near-side share I = near / (near + far) and whether the near level then cleared before
the far level did, and whether its last lots were executed (a fill in the clearing event) rather
than cancelled. Both sides are used (the ask is the mirror). States where the near level is a
single order are kept separately. New York 08:00-15:00, development days only.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.book import F_LAST, Book
from ustexec.mbo import REPO, load_day

NY = ZoneInfo("America/New_York")
TICK = {"ZT": 3_906_250, "ZF": 7_812_500, "ZN": 15_625_000, "ZB": 31_250_000, "UB": 31_250_000}
NB = 20  # bins of I
SIZES = [5, 20, 80, 320, 1_000_000]  # near-size classes: <=5, <=20, <=80, <=320, larger
EVERY = 5  # keep every 5th top-of-book change


def one(args: tuple[str, str]) -> np.ndarray:
    day, root = args
    recs = load_day(day, f"{root}.v.0").recs
    tick = TICK[root]
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = int(d0.replace(hour=8).timestamp() * 1e9), int(d0.replace(hour=15).timestamp() * 1e9)
    book = Book()
    act, side = recs["action"], recs["side"]
    oid, px, sz, fl = (
        recs["order_id"].astype(np.int64),
        recs["price"],
        recs["size"].astype(np.int64),
        recs["flags"],
    )
    ts_a = recs["ts_recv"].astype(np.int64)
    hist = np.zeros(
        (2, len(SIZES), NB, 3)
    )  # [single order?, size class, I bin] -> n, cleared, executed
    pend: dict[bool, list[tuple[int, int, int]]] = {True: [], False: []}
    fills: set[tuple[bool, int]] = set()
    last = (0, 0, 0, 0)
    nchg = 0

    def settle(cleared_side: bool | None, executed: bool) -> None:
        for s in (True, False):
            for lone, sc, b in pend[s]:
                hist[lone, sc, b, 0] += 1
                if cleared_side is not None and s == cleared_side:
                    hist[lone, sc, b, 1] += 1
                    hist[lone, sc, b, 2] += executed
            pend[s].clear()

    for k in range(len(recs)):
        a = act[k]
        if a == b"F":
            fills.add((side[k] == b"B", int(px[k])))
        elif a == b"A":
            book.add(int(oid[k]), side[k] == b"B", int(px[k]), int(sz[k]))
        elif a == b"C":
            book.remove(int(oid[k]), int(sz[k]))
        elif a == b"M":
            book.modify(int(oid[k]), side[k] == b"B", int(px[k]), int(sz[k]))
        elif a == b"R":
            book.clear()
        if not fl[k] & F_LAST:
            continue
        bb, ba = book.best_bid, book.best_ask
        pb, pa = last[0], last[1]
        if pb and pa and (bb != pb or ba != pa):
            if bb < pb and ba <= pa + 0:  # the bid level cleared first
                settle(True, (True, pb) in fills)
            elif ba > pa and bb >= pb:  # the ask level cleared first
                settle(False, (False, pa) in fills)
            else:  # anything else (both moved, or a quote stepped inside): not a clean outcome
                pend[True].clear()
                pend[False].clear()
        fills.clear()
        bq, aq = book.level_qty(True, bb), book.level_qty(False, ba)
        tob = (bb, ba, bq, aq)
        if tob != last and bb and ba and ba - bb == tick and lo <= int(ts_a[k]) < hi:
            nchg += 1
            if nchg % EVERY == 0:
                for s, near, far, lvl in (
                    (True, bq, aq, book.bids[bb]),
                    (False, aq, bq, book.asks[ba]),
                ):
                    b = min(NB - 1, int(near / (near + far) * NB))
                    sc = next(i for i, m in enumerate(SIZES) if near <= m)
                    pend[s].append((int(len(lvl.orders) == 1), sc, b))
        last = tob
    return hist


def main() -> None:
    days = (REPO / "runs" / "wave1" / "dev_days.txt").read_text().split()
    rows = []
    with ProcessPoolExecutor(8) as ex:
        for root in TICK:
            h = sum(ex.map(one, [(d, root) for d in days]))
            for lone in (0, 1):
                for sc, smax in enumerate(SIZES):
                    for b in range(NB):
                        n, c, e = h[lone, sc, b]
                        rows.append(
                            {
                                "root": root,
                                "single_order": lone,
                                "near_max": smax,
                                "bin": b,
                                "n": int(n),
                                "p_clear": c / n if n else np.nan,
                                "p_exec": e / n if n else np.nan,
                            }
                        )
            print(root, "done", flush=True)
    r = pd.DataFrame(rows)
    out = REPO / "research" / "verify"
    r.round(4).to_csv(out / "depletion_curve.csv", index=False)
    pd.set_option("display.width", 220)
    allr = r.groupby(["root", "bin"]).apply(
        lambda g: pd.Series(
            {
                "n": g["n"].sum(),
                "p_clear": np.nansum(g["p_clear"] * g["n"]) / g["n"].sum(),
                "p_exec": np.nansum(g["p_exec"] * g["n"]) / g["n"].sum(),
            }
        )
    )
    print("P(near level clears first) by near-side share I (rows: bin of I, 0 = thin near side):")
    print(allr["p_clear"].unstack(0).round(3).to_string())
    print("P(cleared and its last lots were executed):")
    print(allr["p_exec"].unstack(0).round(3).to_string())


if __name__ == "__main__":
    main()
