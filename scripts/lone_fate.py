"""What happens to REAL orders that stand alone at the best price? (no simulator, no fill rule)

The replay cannot know whether passive sellers would have traded with our lone bid. History does
show what happened to real orders in the same position. An episode starts when the best level of a
side holds exactly one real order and ends when that order is filled, is cancelled, is joined by
another order at its price, or is bettered. For each episode we keep the order's size, how long it
stood alone, how it ended, and the mid 10 s later against its price, signed for the owner
(+0.5 = the price came back and the order's price is the touch again; -0.5 = the market now quotes
one tick worse with the order's price as the far touch).

Two questions for the fill-rule bracket of research/CALIBRATED_2026-12-13.md:
1. Are fills of lone quotes adversely selected far more than an ordinary level clear (the ADV
   world), or about as much (the full-credit world)?
2. For a lone order that has stood 200 ms without a fill (where the follow rule would step down):
   is it then filled just before the price falls, or is it joined again?

New York 08:00-15:00, development days only. Writes research/verify/lone_fate.csv.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.book import F_LAST, Book
from ustexec.mbo import REPO, load_day

NY = ZoneInfo("America/New_York")
TICK = {"ZT": 3_906_250, "ZF": 7_812_500, "ZN": 15_625_000, "ZB": 31_250_000, "UB": 31_250_000}
WAIT_NS = 200_000_000  # the follow rule's wait
H_NS = 10_000_000_000  # markout horizon


def one(args: tuple[str, str]) -> pd.DataFrame:
    day, root = args
    recs = load_day(day, f"{root}.v.0").recs
    tick = TICK[root]
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = int(d0.replace(hour=8).timestamp() * 1e9), int(d0.replace(hour=15).timestamp() * 1e9)
    book = Book()
    act, side = recs["action"], recs["side"]
    oid_a, px, sz, fl = (
        recs["order_id"].astype(np.int64),
        recs["price"],
        recs["size"].astype(np.int64),
        recs["flags"],
    )
    ts_a = recs["ts_recv"].astype(np.int64)
    ev_ts: list[int] = []
    ev_mid2: list[int] = []  # bid + ask (twice the mid), 0 when a side is empty
    ep: dict[bool, dict[str, Any] | None] = {True: None, False: None}
    prev_best = {True: 0, False: 0}
    prev_n = {True: 0, False: 0}
    rows: list[dict[str, Any]] = []
    for k in range(len(recs)):
        a = act[k]
        if a == b"F":
            for s in (True, False):
                e = ep[s]
                if e is not None and int(oid_a[k]) == e["oid"]:
                    e["filled"] += int(sz[k])
                    if e["t_fill"] == 0:
                        e["t_fill"] = int(ts_a[k])
        elif a == b"A":
            book.add(int(oid_a[k]), side[k] == b"B", int(px[k]), int(sz[k]))
        elif a == b"C":
            book.remove(int(oid_a[k]), int(sz[k]))
        elif a == b"M":
            book.modify(int(oid_a[k]), side[k] == b"B", int(px[k]), int(sz[k]))
        elif a == b"R":
            book.clear()
            ep[True] = ep[False] = None
        if not fl[k] & F_LAST:
            continue
        ts = int(ts_a[k])
        bb, ba = book.best_bid, book.best_ask
        ev_ts.append(ts)
        ev_mid2.append(bb + ba if bb and ba else 0)
        for s in (True, False):
            best = bb if s else ba
            lvl = (book.bids if s else book.asks).get(best) if best else None
            n = len(lvl.orders) if lvl is not None else 0
            e = ep[s]
            if e is not None:
                loc = book.where.get(e["oid"])
                gone = loc is None or loc != (s, e["px"])
                better = bool(best) and ((best > e["px"]) if s else (best < e["px"]))
                if gone or better or n != 1:
                    out = ("F" if e["filled"] > 0 else "C") if gone else ("B" if better else "J")
                    rows.append({**e, "t_end": ts, "outcome": out})
                    ep[s] = e = None
            if e is None and n == 1 and bb and ba and lo <= ts < hi and lvl is not None:
                o, q = next(iter(lvl.orders.items()))
                pb = prev_best[s]
                origin = (
                    "remnant"
                    if pb == best and prev_n[s] > 1
                    else "improve"
                    if pb and ((best > pb) if s else (best < pb))
                    else "other"
                )
                nxt = best - tick if s else best + tick
                ep[s] = {
                    "is_bid": s,
                    "oid": o,
                    "px": best,
                    "t0": ts,
                    "size0": q,
                    "origin": origin,
                    "spread0": (ba - bb) // tick,
                    "far0": book.level_qty(not s, ba if s else bb),
                    "next0": book.level_qty(s, nxt),
                    "filled": 0,
                    "t_fill": 0,
                }
            prev_best[s], prev_n[s] = best, n
    if not rows:
        return pd.DataFrame()
    r = pd.DataFrame(rows)
    t = np.asarray(ev_ts, dtype=np.int64)
    m2 = np.asarray(ev_mid2, dtype=np.int64)

    def mark(at: np.ndarray) -> np.ndarray:
        """Mid 10 s after ``at`` against the order's price, in ticks, signed for the owner."""
        i = np.clip(np.searchsorted(t, at + H_NS, side="right") - 1, 0, len(t) - 1)
        mid2 = m2[i].astype(float)
        d = (mid2 / 2 - r["px"].to_numpy()) / tick
        d = np.where(r["is_bid"].to_numpy(), d, -d)
        return np.where(mid2 > 0, d, np.nan)

    r["dur_ms"] = (r["t_end"] - r["t0"]) / 1e6
    r["mk_start"] = mark(r["t0"].to_numpy())  # had the order been filled when it became alone
    r["mk_wait"] = mark(r["t0"].to_numpy() + WAIT_NS)  # ... or 200 ms later
    r["mk_fill"] = np.where(r["t_fill"] > 0, mark(r["t_fill"].to_numpy()), np.nan)
    r["fill_ms"] = np.where(r["t_fill"] > 0, (r["t_fill"] - r["t0"]) / 1e6, np.nan)
    r["root"], r["day"] = root, day
    return r.drop(columns=["oid", "px", "t0", "t_end", "t_fill"])


def summary(g: pd.DataFrame) -> pd.Series:
    early = g[g.dur_ms < 200]
    surv = g[g.dur_ms >= 200]  # stood 200 ms alone; fills before that end the episode only if full
    surv = surv[(surv.fill_ms.isna()) | (surv.fill_ms >= 200)]
    fe = early[early.outcome == "F"]
    fs = surv[surv.outcome == "F"]

    def share(d: pd.DataFrame, o: str) -> float:
        return float((d.outcome == o).mean()) if len(d) else np.nan

    return pd.Series(
        {
            "n": len(g),
            "size_med": g.size0.median(),
            "early_F": share(early, "F"),
            "early_C": share(early, "C"),
            "early_JB": share(early, "J") + share(early, "B"),
            "mk_F_early": fe.mk_fill.mean(),
            "surv_share": len(surv) / len(g),
            "surv_F": share(surv, "F"),
            "surv_C": share(surv, "C"),
            "surv_JB": share(surv, "J") + share(surv, "B"),
            "mk_F_surv": fs.mk_fill.mean(),
            "F_surv_down": float((fs.mk_fill <= -0.5).mean()) if len(fs) else np.nan,
            "F_surv_back": float((fs.mk_fill >= 0.5).mean()) if len(fs) else np.nan,
            "mk_wait_surv": surv.mk_wait.mean(),
            "mk_wait_notF": surv[surv.outcome != "F"].mk_wait.mean(),
        }
    )


def main() -> None:
    days = (REPO / "runs" / "wave1" / "dev_days.txt").read_text().split()
    parts = []
    with ProcessPoolExecutor(8) as ex:
        for root in TICK:
            parts += [d for d in ex.map(one, [(d, root) for d in days]) if len(d)]
            print(root, "done", flush=True)
    r = pd.concat(parts, ignore_index=True)
    r = r[r.spread0 >= 1]
    r["share"] = r.size0 / (r.size0 + r.far0.clip(lower=1))
    r["share_bin"] = pd.cut(
        r.share, [0, 0.02, 0.1, 0.3, 1.0], labels=["<2%", "2-10%", "10-30%", ">30%"]
    )
    pd.set_option("display.width", 250)
    by_root = r.groupby("root").apply(summary)
    by_origin = r.groupby(["root", "origin"]).apply(summary)
    by_share = r.groupby(["root", "share_bin"], observed=True).apply(summary)
    rem = r[r.origin == "remnant"]  # the last order left at a level: the replay's stranded order
    by_rem = rem.groupby(["root", "share_bin"], observed=True).apply(summary)
    q = rem.groupby("root").dur_ms.quantile([0.5, 0.9, 0.99]).unstack()
    out = REPO / "research" / "verify" / "lone_fate.csv"
    pd.concat(
        [
            by_root.assign(split="all"),
            by_origin.assign(split="origin"),
            by_share.assign(split="share"),
            by_rem.assign(split="remnant by share"),
        ]
    ).round(4).to_csv(out)
    print(
        "Real single-order best levels (episodes). mk = mid 10 s later against the order's price,"
    )
    print(
        "in ticks, signed for the owner. early = ended within 200 ms; surv = alone and unfilled at 200 ms."
    )
    print("\nby contract:\n", by_root.round(3).to_string())
    print("\nby how the order became alone:\n", by_origin.round(3).to_string())
    print("\nby the order's size against the opposite touch:\n", by_share.round(3).to_string())
    print("\nremnants only, by size against the opposite touch:\n", by_rem.round(3).to_string())
    print("\nremnants: time alone in ms (median, 90th, 99th pct):\n", q.round(3).to_string())


if __name__ == "__main__":
    main()
