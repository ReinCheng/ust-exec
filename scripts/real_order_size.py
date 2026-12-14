"""Are the lots of a LARGE displayed order filled at worse moments than those of a small one?
(real orders only: no simulator, no fill rule)

The replay says that a large order shown whole costs about twice as much per lot as the same
order shown in clips, because the whole order is bought at one price just before the market falls
through that price, while the clips buy the rest lower. That depends on how the replay fills an
order that history never saw. History does show what happened to REAL resting orders of every
size. For every real order that was added at its side's best price (it joined the touch as a new
order) and for every fill it received at that price:

    markout_h = side x (mid h seconds after the fill - fill price), in ticks,

signed for the owner (a buyer filled at the bid gains +0.5 if nothing moves; -0.5 means the level
he bought at is gone and the market quotes one tick lower: he was run over). Lots are grouped by
the size of the order when it was added, in USD 1,000 of DV01, and by the order's share of its
level just after it joined (its size over the level's size with it).

If large displayed orders are run over more than small ones, the markout falls with the order's
size; the joint table separates a large order from a small one that joined a thin level.

Limits: a real order's owner may have information or urgency that the size proxies for; orders
that reached the touch by a price change are left out (their displayed size at that time is not
in an Add record); an order's later size changes are ignored; fills of orders that were an
aggressor that day are dropped.

New York 08:00-15:00, development days only. Writes research/verify/real_order_size.csv.

  uv run --locked python scripts/real_order_size.py [workers=6]
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.lifetime import DV01_USD, dev_days
from ustexec.mbo import REPO, load_day
from ustexec.rules import TICK

NY = ZoneInfo("America/New_York")
ROOTS = ("ZN", "ZF", "ZB", "UB")
HORIZONS_S = (1, 10, 60)
BUCKETS = (0.0, 1.0, 2.5, 5.0, 10.0, 25.0, 50.0, np.inf)  # order size at the add, DV01 k
LABELS = ("<1k", "1-2.5k", "2.5-5k", "5-10k", "10-25k", "25-50k", ">=50k")
SHARES = (0.0, 0.05, 0.10, 0.20, 0.35, 0.50, 0.65, 1.01)  # of the level, with the order in it
SLABELS = ("<5%", "5-10%", "10-20%", "20-35%", "35-50%", "50-65%", ">=65%")
OUT = REPO / "research" / "verify" / "real_order_size.csv"


def one(args: tuple[str, str]) -> pd.DataFrame:
    day, root = args
    if day not in dev_days():
        raise ValueError("development days only")
    recs = load_day(day, f"{root}.v.0").recs
    with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
        ts, bb, ba = f[f"{root}_v_0_ts"], f[f"{root}_v_0_bb"], f[f"{root}_v_0_ba"]
        qb, qa = f[f"{root}_v_0_qb"], f[f"{root}_v_0_qa"]
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    t0 = int(d.replace(hour=8).timestamp() * 1e9)
    t1 = int(d.replace(hour=15).timestamp() * 1e9)
    t = recs["ts_recv"].astype(np.int64)
    act = recs["action"]
    aggr = np.unique(recs["order_id"][(act == b"T") & (recs["order_id"] > 0)])

    a = (act == b"A") & (t >= t0) & (t < t1)
    add = pd.DataFrame(
        {
            "oid": recs["order_id"][a],
            "bid": recs["side"][a] == b"B",
            "px": recs["price"][a],
            "size": recs["size"][a].astype(np.int64),
            "t_add": t[a],
        }
    )
    i = np.clip(np.searchsorted(ts, add["t_add"].to_numpy(), side="left") - 1, 0, len(ts) - 1)
    own_px = np.where(add["bid"], bb[i], ba[i])
    add["touch_q"] = np.where(add["bid"], qb[i], qa[i])
    add = add[(add["px"].to_numpy() == own_px) & (bb[i] > 0) & (ba[i] > 0)]  # joined the touch
    add = add.drop_duplicates(["oid", "px"])

    f_ = (act == b"F") & (t >= t0) & (t < t1) & ~np.isin(recs["order_id"], aggr)
    fill = pd.DataFrame(
        {
            "oid": recs["order_id"][f_],
            "px": recs["price"][f_],
            "q": recs["size"][f_].astype(np.int64),
            "t": t[f_],
        }
    )
    m = fill.merge(add, on=["oid", "px"], how="inner")
    m = m[m["t"] >= m["t_add"]].sort_values(["oid", "t"], kind="stable")
    sgn = np.where(m["bid"], 1.0, -1.0)
    tick = TICK[root]
    for h in HORIZONS_S:
        j = np.clip(
            np.searchsorted(ts, m["t"].to_numpy() + h * 10**9, side="right") - 1, 0, len(ts) - 1
        )
        m[f"m{h}"] = sgn * ((bb[j] + ba[j]) / 2 - m["px"].to_numpy()) / tick
    m["dv01_k"] = m["size"] * DV01_USD[root] / 1000.0
    m["bucket"] = pd.cut(m["dv01_k"], BUCKETS, labels=LABELS, right=False)
    m["share"] = m["size"] / (m["touch_q"] + m["size"])  # of the touch just after the add
    m["sbucket"] = pd.cut(m["share"], SHARES, labels=SLABELS, right=False)
    add = add.assign(
        dv01_k=add["size"] * DV01_USD[root] / 1000.0,
        share=add["size"] / (add["touch_q"] + add["size"]),
    )
    add["bucket"] = pd.cut(add["dv01_k"], BUCKETS, labels=LABELS, right=False)
    add["sbucket"] = pd.cut(add["share"], SHARES, labels=SLABELS, right=False)
    n = add.groupby(["bucket", "sbucket"], observed=True).agg(
        orders=("oid", "size"), lots_added=("size", "sum")
    )
    rows = []
    for (bucket, sbucket), g in m.groupby(["bucket", "sbucket"], observed=True):
        w = g["q"].to_numpy(dtype=float)
        row: dict[str, object] = {
            "root": root,
            "day": day,
            "bucket": bucket,
            "sbucket": sbucket,
            "lots": float(w.sum()),
            "orders_added": int(n.loc[(bucket, sbucket), "orders"]),
            "lots_added": float(n.loc[(bucket, sbucket), "lots_added"]),
            "share": float(np.average(g["share"], weights=w)),
        }
        for h in HORIZONS_S:
            x = g[f"m{h}"].to_numpy()
            row[f"m{h}"] = float(np.average(x, weights=w))
            row[f"over{h}"] = float(np.average(x <= -0.5, weights=w))  # the level is gone
        rows.append(row)
    return pd.DataFrame(rows)


def _wavg(g: pd.DataFrame, col: str) -> float:
    return float(np.average(g[col], weights=g["lots"]))


def _boot(g: pd.DataFrame, col: str) -> tuple[float, float]:
    """95% interval of the lot-weighted mean, resampling whole days."""
    days = sorted(g["day"].unique())
    num = g.assign(x=g[col] * g["lots"]).groupby("day")[["x", "lots"]].sum().loc[days].to_numpy()
    idx = np.random.default_rng(0).integers(len(days), size=(4000, len(days)))
    s = num[idx].sum(axis=1)
    lo, hi = np.quantile(s[:, 0] / s[:, 1], [0.025, 0.975])
    return float(lo), float(hi)


def _row(name: str, g: pd.DataFrame) -> str:
    lo, hi = _boot(g, "m10")
    return (
        f"{name:10s} {int(g['orders_added'].sum()):10,d} "
        f"{100 * g['lots'].sum() / g['lots_added'].sum():6.1f}% "
        f"{100 * _wavg(g, 'share'):7.1f}% {_wavg(g, 'm1'):+7.3f} {_wavg(g, 'm10'):+7.3f} "
        f"[{lo:+.3f}, {hi:+.3f}]   {_wavg(g, 'm60'):+7.3f} {100 * _wavg(g, 'over10'):12.1f}%"
    )


def report(df: pd.DataFrame) -> None:
    head = (
        f"{'orders':>10s} {'filled':>7s} {'of level':>8s} {'1 s':>7s} {'10 s':>7s} "
        f"{'10 s [95% by day]':>19s} {'60 s':>7s} {'run over 10 s':>13s}"
    )
    print(
        "real orders that joined the touch; lot-weighted markout of their fills in ticks "
        "(+0.5 = nothing moved, -0.5 = run over); development days"
    )
    for root in ("all", *ROOTS):
        g0 = df if root == "all" else df[df["root"] == root]
        print(f"\n{root}, by the order's size when added\n{'order size':10s} {head}")
        for b in LABELS:
            g = g0[g0["bucket"] == b]
            if g["lots"].sum() >= 2000:
                print(_row(b, g))
        if root != "all":
            continue
        print(f"\n{root}, by the order's share of its level\n{'share':10s} {head}")
        for b in SLABELS:
            g = g0[g0["sbucket"] == b]
            if g["lots"].sum() >= 2000:
                print(_row(b, g))
        print(
            "\nall, size by share: markout at 10 s [95% by day] and lots filled (thousands)\n"
            f"{'':12s}" + "".join(f"{c:>34s}" for c in ("share < 20%", "20-50%", ">= 50%"))
        )
        coarse = (("< 5k", LABELS[:3]), ("5-25k", LABELS[3:5]), (">= 25k", LABELS[5:]))
        scoarse = (SLABELS[:3], SLABELS[3:5], SLABELS[5:])
        for name, bs in coarse:
            line = f"{name:12s}"
            for ss in scoarse:
                g = g0[g0["bucket"].isin(bs) & g0["sbucket"].isin(ss)]
                if g["lots"].sum() < 2000:
                    line += f"{'':>34s}"
                    continue
                lo, hi = _boot(g, "m10")
                cell = (
                    f"{_wavg(g, 'm10'):+.3f} [{lo:+.3f}, {hi:+.3f}] {g['lots'].sum() / 1e3:7.0f}k"
                )
                line += f"{cell:>34s}"
            print(line)


def main(argv: list[str]) -> int:
    workers = int(argv[0]) if argv else 6
    jobs = [(d, r) for d in dev_days() for r in ROOTS]
    with ProcessPoolExecutor(workers) as ex:
        df = pd.concat(list(ex.map(one, jobs)), ignore_index=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    df.round(6).to_csv(OUT, index=False)
    report(df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
