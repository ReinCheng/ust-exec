"""Tick-scale reversal: after a one-tick move of the quoted level, how often is the next move back?

Simulator-free. A "level" is the mid of a one-tick-wide book that lasts at least ``dwell`` ms; states
shorter than that (flickers) are ignored. For consecutive level changes we count continuations (same
direction) and alternations. eta = continuations / (2 x alternations) is the Robert-Rosenbaum
uncertainty-zone parameter. New York 08:00-15:00, development days only.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.book import F_LAST, Book
from ustexec.mbo import REPO, load_day

NY = ZoneInfo("America/New_York")
TICK = {"ZT": 3_906_250, "ZF": 7_812_500, "ZN": 15_625_000, "ZB": 31_250_000, "UB": 31_250_000}
DAYS = ["20261103", "20261105", "20261110", "20261113", "20261118"]
DWELLS_MS = [0.0, 1.0, 100.0]


def states(day: str, root: str) -> np.ndarray:
    """Rows (start ns, end ns, bid, ask) of every top-of-book price state in the session."""
    recs = load_day(day, f"{root}.v.0").recs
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
    out: list[tuple[int, int, int, int]] = []
    cur = (0, 0)
    t0 = 0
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
        if not fl[k] & F_LAST:
            continue
        now = (book.best_bid, book.best_ask)
        if now != cur:
            t = int(ts_a[k])
            if cur[0] and cur[1] and lo <= t0 < hi:
                out.append((t0, t, cur[0], cur[1]))
            cur, t0 = now, t
    return np.array(out, dtype=np.int64)


def main() -> None:
    rows = []
    for root, tick in TICK.items():
        cnt = {d: [0, 0] for d in DWELLS_MS}
        for day in DAYS:
            s = states(day, root)
            one = s[:, 3] - s[:, 2] == tick
            for dwell in DWELLS_MS:
                keep = one & ((s[:, 1] - s[:, 0]) >= dwell * 1e6)
                mid = (s[keep, 2] + s[keep, 3]) // 2
                lv = mid[np.r_[True, mid[1:] != mid[:-1]]]  # collapse repeats of the same level
                mv = np.sign(np.diff(lv))
                cont = int((mv[1:] == mv[:-1]).sum())
                alt = int((mv[1:] != mv[:-1]).sum())
                cnt[dwell][0] += cont
                cnt[dwell][1] += alt
        for dwell, (cont, alt) in cnt.items():
            rows.append(
                {
                    "root": root,
                    "dwell_ms": dwell,
                    "level_changes": cont + alt,
                    "p_reversal": alt / (cont + alt),
                    "eta": cont / (2 * alt),
                }
            )
    r = pd.DataFrame(rows)
    (REPO / "research" / "verify").mkdir(parents=True, exist_ok=True)
    r.round(4).to_csv(REPO / "research" / "verify" / "reversal_rate.csv", index=False)
    print(r.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
