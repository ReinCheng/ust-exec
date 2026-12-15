"""Stage A of the adv study: one pass over a day's MBO records, per-event raw book state.

For every exchange event (records up to one with flag F_LAST, counted exactly as ``sim.run``
counts them) inside the window [07:55, 15:35) New York, the state at the END of the event
(causal: only records with ts_recv <= the event's last record):

- ts (ts_recv of the F_LAST record), bb, ba (price units);
- depth at the best three PRICES of each side (L1 = best, L2 = one tick worse, L3 = two ticks);
- number of orders and the largest order at each touch (MBO);
- cumulative counters (since the start of the day): lots added at each touch, lots cancelled at
  each touch (removals of orders that had no fill in the same event), lots filled at each touch
  (Fill records of resting orders), number of trade events, and the time of the last trade.

Cumulative counters let stage B (``adv_features.py``) take sums over any look-back window by a
binary search on time. Outside the window nothing is written (the event index ``ev`` keeps the
replay's numbering). Development days only.

  run <day> <root> [<root> ...]     writes runs/adv/raw/{day}_{root}.npz
"""

from __future__ import annotations

import sys
import time
from array import array
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO, load_day
from ustexec.rules import TICK

NY = ZoneInfo("America/New_York")
OUT = REPO / "runs" / "adv" / "raw"
F_LAST = 128
UNDEF = np.iinfo(np.int64).max


def window(day: str) -> tuple[int, int]:
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = d.replace(hour=7, minute=55), d.replace(hour=15, minute=35)
    return int(lo.timestamp() * 1e9), int(hi.timestamp() * 1e9)


def build(day: str, root: str) -> Path:
    if day not in dev_days():
        raise ValueError("development days only")
    recs = load_day(day, f"{root}.v.0").recs
    tick = TICK[root]
    lo, hi = window(day)
    act = recs["action"].tolist()
    side = recs["side"].tolist()
    oid_a = recs["order_id"].astype(np.int64).tolist()
    px_a = recs["price"].astype(np.int64).tolist()
    sz_a = recs["size"].astype(np.int64).tolist()
    last_a = ((recs["flags"] & F_LAST) != 0).tolist()
    ts_a = recs["ts_recv"].astype(np.int64).tolist()
    del recs

    bids: dict[int, dict[int, int]] = {}
    asks: dict[int, dict[int, int]] = {}
    bq: dict[int, int] = {}
    aq: dict[int, int] = {}
    where: dict[int, tuple[bool, int]] = {}
    bb = 0
    ba = 0
    filled: set[int] = set()  # resting orders with a Fill record in the current event
    add_b = add_a = can_b = can_a = fil_b = fil_a = 0
    n_tr = 0
    t_tr = 0
    ev_has_trade = False
    ev = -1
    cols = {
        k: array("q")
        for k in [
            "ev",
            "ts",
            "bb",
            "ba",
            "qb1",
            "qb2",
            "qb3",
            "qa1",
            "qa2",
            "qa3",
            "nb1",
            "na1",
            "mxb1",
            "mxa1",
            "add_b",
            "add_a",
            "can_b",
            "can_a",
            "fil_b",
            "fil_a",
            "n_tr",
            "t_tr",
        ]
    }
    c_ev, c_ts, c_bb, c_ba = cols["ev"], cols["ts"], cols["bb"], cols["ba"]
    c_qb1, c_qb2, c_qb3 = cols["qb1"], cols["qb2"], cols["qb3"]
    c_qa1, c_qa2, c_qa3 = cols["qa1"], cols["qa2"], cols["qa3"]
    c_nb1, c_na1, c_mxb, c_mxa = cols["nb1"], cols["na1"], cols["mxb1"], cols["mxa1"]
    c_adb, c_ada, c_cab, c_caa = cols["add_b"], cols["add_a"], cols["can_b"], cols["can_a"]
    c_fib, c_fia, c_ntr, c_ttr = cols["fil_b"], cols["fil_a"], cols["n_tr"], cols["t_tr"]
    last_key = (0, 0, 0, 0)
    mxb = mxa = 0

    def remove(oid: int, cut_req: int, is_fill: bool) -> None:
        nonlocal bb, ba, can_b, can_a
        loc = where.get(oid)
        if loc is None:
            return
        is_bid, p = loc
        lv = bids[p] if is_bid else asks[p]
        cur = lv[oid]
        cut = min(cur, cut_req)
        if not is_fill:
            if is_bid and p == bb:
                can_b += cut
            elif not is_bid and p == ba:
                can_a += cut
        if is_bid:
            bq[p] -= cut
        else:
            aq[p] -= cut
        if cut == cur:
            del lv[oid]
            del where[oid]
            if not lv:
                if is_bid:
                    del bids[p]
                    del bq[p]
                    if p == bb:
                        bb = max(bids) if bids else 0
                else:
                    del asks[p]
                    del aq[p]
                    if p == ba:
                        ba = min(asks) if asks else 0
        else:
            lv[oid] = cur - cut

    def add(oid: int, is_bid: bool, p: int, s: int) -> None:
        nonlocal bb, ba, add_b, add_a
        if p == UNDEF or s <= 0:
            return
        if is_bid:
            lv = bids.get(p)
            if lv is None:
                lv = bids[p] = {}
                bq[p] = 0
                bb = max(bb, p)
            lv[oid] = s
            bq[p] += s
            if p == bb:
                add_b += s
        else:
            lv = asks.get(p)
            if lv is None:
                lv = asks[p] = {}
                aq[p] = 0
                if ba == 0 or p < ba:
                    ba = p
            lv[oid] = s
            aq[p] += s
            if p == ba:
                add_a += s
        where[oid] = (is_bid, p)

    for k in range(len(act)):
        a = act[k]
        if a == b"A":
            add(oid_a[k], side[k] == b"B", px_a[k], sz_a[k])
        elif a == b"C":
            o = oid_a[k]
            remove(o, sz_a[k], o in filled)
        elif a == b"M":
            o = oid_a[k]
            loc = where.get(o)
            p_new, s_new = px_a[k], sz_a[k]
            if loc is None:
                add(o, side[k] == b"B", p_new, s_new)
            else:
                is_bid, p_old = loc
                lv = bids[p_old] if is_bid else asks[p_old]
                cur = lv[o]
                if p_new == p_old and s_new <= cur:
                    if s_new <= 0:
                        remove(o, cur, o in filled)
                    elif s_new < cur:
                        cut = cur - s_new
                        lv[o] = s_new
                        if is_bid:
                            bq[p_old] -= cut
                            if p_old == bb and o not in filled:
                                can_b += cut
                        else:
                            aq[p_old] -= cut
                            if p_old == ba and o not in filled:
                                can_a += cut
                else:
                    remove(o, cur, o in filled)
                    add(o, side[k] == b"B", p_new, s_new)
        elif a == b"F":
            o = oid_a[k]
            filled.add(o)
            loc = where.get(o)
            if loc is not None:
                if loc[0]:
                    fil_b += sz_a[k]
                else:
                    fil_a += sz_a[k]
            ev_has_trade = True
        elif a == b"T":
            ev_has_trade = True
        elif a == b"R":
            bids.clear()
            asks.clear()
            bq.clear()
            aq.clear()
            where.clear()
            bb = ba = 0
        if not last_a[k]:
            continue
        ev += 1
        if filled:
            filled.clear()
        t = ts_a[k]
        if ev_has_trade:
            n_tr += 1
            t_tr = t
            ev_has_trade = False
        if t < lo or t >= hi or bb == 0 or ba == 0:
            continue
        qb1, qa1 = bq[bb], aq[ba]
        key = (bb, ba, qb1, qa1)
        if key != last_key:
            mxb = max(bids[bb].values())
            mxa = max(asks[ba].values())
            last_key = key
        c_ev.append(ev)
        c_ts.append(t)
        c_bb.append(bb)
        c_ba.append(ba)
        c_qb1.append(qb1)
        c_qb2.append(bq.get(bb - tick, 0))
        c_qb3.append(bq.get(bb - 2 * tick, 0))
        c_qa1.append(qa1)
        c_qa2.append(aq.get(ba + tick, 0))
        c_qa3.append(aq.get(ba + 2 * tick, 0))
        c_nb1.append(len(bids[bb]))
        c_na1.append(len(asks[ba]))
        c_mxb.append(mxb)
        c_mxa.append(mxa)
        c_adb.append(add_b)
        c_ada.append(add_a)
        c_cab.append(can_b)
        c_caa.append(can_a)
        c_fib.append(fil_b)
        c_fia.append(fil_a)
        c_ntr.append(n_tr)
        c_ttr.append(t_tr)
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{day}_{root}.npz"
    tmp = OUT / f".{day}_{root}.tmp.npz"
    np.savez(
        tmp, n_ev=np.int64(ev + 1), **{k: np.frombuffer(v, dtype=np.int64) for k, v in cols.items()}
    )
    tmp.rename(out)
    return out


def main(argv: list[str]) -> int:
    if argv[0] != "run":
        print(__doc__)
        return 2
    day = argv[1]
    for root in argv[2:]:
        if (OUT / f"{day}_{root}.npz").is_file():
            continue
        t0 = time.time()
        p = build(day, root)
        print(day, root, f"{time.time() - t0:.0f}s", p.name, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
