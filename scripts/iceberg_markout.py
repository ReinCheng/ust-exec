"""Real orders that showed only part of their size: were they filled at better moments than real
orders of the same total size that showed everything? (no simulator, no fill rule)

The replay says a large order costs about half as much per lot when it shows a small clip at a
time. That rests on a fill model. The exchange's own hidden-size order (an iceberg) is in the
public order-by-order data: the same order id is filled down to zero and, in the same instant, a
Modify record raises its shown size again (the next tranche, at the back of the queue). For every
real order that joined its side's best price as a new order, every fill it received at that price
between 08:00 and 15:00 New York is scored by

    markout_h = side x (mid h seconds after the fill - fill price), in ticks

(+0.5 = nothing moved, -0.5 = the level it bought at is gone: it was run over). Lots are grouped
by the order's TOTAL filled size at that price (USD 1,000 of DV01), by whether the order
replenished (iceberg) or not (plain: everything it had was shown), by the tranche the fill
belongs to, and by the size of that tranche when it appeared.

Reading. An iceberg is the harsh version of a clip: its next tranche stands at the same price
at once, so a sweep that runs through the level also fills the tranches behind it; the replay's
clip is a new order sent after the fill, priced on the book of that moment. If even icebergs are
run over less per lot than plain orders of the same total size, showing less is worth something
in real fills; if they are run over as much, the replay's gain needs the re-pricing of the next
clip and nothing else.

Limits: who chooses an iceberg is not random (patient owners, or owners hiding information);
orders that reached the touch by a price change are left out; an order's owner may cancel the
rest (the total is what was filled, not what was wanted); fills of orders that were an aggressor
that day are dropped. Development days only. Writes research/verify/iceberg_markout.csv.

  uv run --locked python scripts/iceberg_markout.py [workers=4] [contracts=ZN,ZF,ZB,UB]
  uv run --locked python scripts/iceberg_markout.py report      the tables again, from the csv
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
TOTAL = (0.0, 5.0, 10.0, 25.0, 50.0, np.inf)  # total filled at the price, DV01 k
TLABELS = ("<5k", "5-10k", "10-25k", "25-50k", ">=50k")
SHOWN = (0.0, 1.0, 2.5, 5.0, 10.0, 25.0, np.inf)  # size of the tranche when it appeared, DV01 k
SLABELS = ("<1k", "1-2.5k", "2.5-5k", "5-10k", "10-25k", ">=25k")
TRANCHE = (0, 1, 3, 10, 10**9)  # tranche number of the fill
RLABELS = ("1st", "2nd-3rd", "4th-10th", "11th on")
OUT = REPO / "research" / "verify" / "iceberg_markout.csv"


def tranches(recs: np.ndarray) -> pd.DataFrame:
    """Every fill of a resting order with its order id, price, size, time, the tranche it belongs
    to (1 = the size the order first showed), that tranche's size when it appeared, and the
    number of replenishments of the order over the day."""
    act, oid = recs["action"], recs["order_id"]
    idx = np.flatnonzero((oid > 0) & np.isin(act, [b"A", b"M", b"F", b"C"]))
    i = idx[np.argsort(oid[idx], kind="stable")]  # by order, then in feed order
    o, a = oid[i], act[i]
    s, p = recs["size"][i].astype(np.int64), recs["price"][i]
    pos = np.arange(len(i))
    first = np.r_[True, o[1:] != o[:-1]]
    is_set, is_f = (a == b"A") | (a == b"M"), a == b"F"
    cf = np.cumsum(np.where(is_f, s, 0))
    last_set = np.maximum.accumulate(np.where(is_set | first, pos, 0))
    known = is_set[last_set]  # the order's shown size is known (its Add or a Modify was seen)
    rem_after = np.where(is_set, s, 0)[last_set] - (cf - cf[last_set])
    rem_before = np.r_[0, rem_after[:-1]]
    # a Modify that raises the shown size from zero right after a fill, at the same price
    refresh = (
        (a == b"M")
        & ~first
        & np.r_[False, is_f[:-1]]
        & np.r_[False, known[:-1]]
        & (rem_before <= 0)
        & (s > 0)
        & (p == np.r_[0, p[:-1]])
    )
    cr = np.cumsum(refresh)
    start = np.maximum.accumulate(np.where(first, pos, 0))
    tranche = cr - cr[start] + 1
    t_start = np.maximum.accumulate(np.where(first | refresh, pos, 0))
    shown0 = np.where(is_set[t_start], s[t_start], 0)
    code = np.cumsum(first) - 1
    n_ref = np.bincount(code, weights=refresh.astype(float))[code].astype(np.int64)
    f = is_f & known
    return pd.DataFrame(
        {
            "oid": o[f],
            "px": p[f],
            "q": s[f],
            "t": recs["ts_recv"][i][f].astype(np.int64),
            "tranche": tranche[f],
            "shown0": shown0[f],
            "n_ref": n_ref[f],
        }
    )


def one(args: tuple[str, str]) -> pd.DataFrame:
    day, root = args
    if day not in dev_days():
        raise ValueError("development days only")
    recs = load_day(day, f"{root}.v.0").recs
    with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
        ts, bb, ba = f[f"{root}_v_0_ts"], f[f"{root}_v_0_bb"], f[f"{root}_v_0_ba"]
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
            "t_add": t[a],
        }
    )
    i = np.clip(np.searchsorted(ts, add["t_add"].to_numpy(), side="left") - 1, 0, len(ts) - 1)
    own_px = np.where(add["bid"], bb[i], ba[i])
    add = add[(add["px"].to_numpy() == own_px) & (bb[i] > 0) & (ba[i] > 0)]  # joined the touch
    add = add.drop_duplicates(["oid", "px"])

    fill = tranches(recs)
    fill = fill[(fill["t"] >= t0) & (fill["t"] < t1) & ~fill["oid"].isin(aggr)]
    m = fill.merge(add, on=["oid", "px"], how="inner")
    m = m[m["t"] >= m["t_add"]]
    sgn = np.where(m["bid"], 1.0, -1.0)
    tick = TICK[root]
    for h in HORIZONS_S:
        j = np.clip(
            np.searchsorted(ts, m["t"].to_numpy() + h * 10**9, side="right") - 1, 0, len(ts) - 1
        )
        m[f"m{h}"] = sgn * ((bb[j] + ba[j]) / 2 - m["px"].to_numpy()) / tick
    k = DV01_USD[root] / 1000.0
    m["total_k"] = m.groupby("oid")["q"].transform("sum") * k
    m["kind"] = np.where(m["n_ref"] > 0, "iceberg", "plain")
    m["total"] = pd.cut(m["total_k"], TOTAL, labels=TLABELS, right=False)
    m["shown"] = pd.cut(m["shown0"] * k, SHOWN, labels=SLABELS, right=False)
    m["tr"] = pd.cut(m["tranche"], TRANCHE, labels=RLABELS)
    rows = []
    for (kind, total, shown, tr), g in m.groupby(["kind", "total", "shown", "tr"], observed=True):
        w = g["q"].to_numpy(dtype=float)
        row: dict[str, object] = {
            "root": root,
            "day": day,
            "kind": kind,
            "total": total,
            "shown": shown,
            "tranche": tr,
            "lots": float(w.sum()),
            "orders": int(g["oid"].nunique()),
        }
        for h in HORIZONS_S:
            x = g[f"m{h}"].to_numpy()
            row[f"m{h}"] = float(np.average(x, weights=w))
            row[f"over{h}"] = float(np.average(x <= -0.5, weights=w))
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


def _cell(g: pd.DataFrame) -> str:
    if g["lots"].sum() < 2000:
        return f"{'':>44s}"
    lo, hi = _boot(g, "m10")
    return (
        f"{_wavg(g, 'm10'):+7.3f} [{lo:+.3f}, {hi:+.3f}] {100 * _wavg(g, 'over10'):5.1f}% "
        f"{g['lots'].sum() / 1e3:7.0f}k"
    ).rjust(44)


def report(df: pd.DataFrame) -> None:
    print(
        "real orders that joined the touch; lot-weighted markout of their fills 10 s later in "
        "ticks [95% by day], share of lots run over (level gone), lots filled; development days"
    )
    ice, plain = df[df["kind"] == "iceberg"], df[df["kind"] == "plain"]
    for root in ("all", *sorted(df["root"].unique())):
        g0 = df if root == "all" else df[df["root"] == root]
        print(f"\n{root}, by the order's total filled size")
        print(f"{'total':8s}{'plain: everything shown':>44s}{'iceberg: replenished':>44s}")
        for b in TLABELS:
            g = g0[g0["total"] == b]
            print(f"{b:8s}{_cell(g[g['kind'] == 'plain'])}{_cell(g[g['kind'] == 'iceberg'])}")
    big = ice[ice["total"].isin(TLABELS[2:])]
    print("\nicebergs of 10k or more in total, by the tranche of the fill")
    for b in RLABELS:
        print(f"{b:10s}{_cell(big[big['tranche'] == b])}")
    print("\nicebergs of 10k or more in total, by the size of the tranche when it appeared")
    for b in SLABELS:
        print(f"{b:10s}{_cell(big[big['shown'] == b])}")
    print("\nevery order, whatever its total, by the size shown (iceberg: the tranche's size)")
    print(f"{'shown':8s}{'plain: everything shown':>44s}{'iceberg: replenished':>44s}")
    for b in SLABELS:
        print(f"{b:8s}{_cell(plain[plain['shown'] == b])}{_cell(ice[ice['shown'] == b])}")
    print(f"{'all':8s}{_cell(plain)}{_cell(ice)}")
    later = ice[ice["tranche"] != RLABELS[0]]
    print(f"{'':8s}{'':>44s}{_cell(later)}   <- tranches after the first only")
    for h in (1, 60):
        line = f"\nmarkout at {h} s, total >= 25k:"
        for kind, g in (("plain", plain), ("iceberg", ice)):
            g = g[g["total"].isin(TLABELS[3:])]
            if g["lots"].sum() >= 2000:
                lo, hi = _boot(g, f"m{h}")
                line += f"  {kind} {_wavg(g, f'm{h}'):+.3f} [{lo:+.3f}, {hi:+.3f}]"
        print(line)
    n = ice.groupby("total", observed=True)["orders"].sum()
    print("\niceberg orders by total size (an order is counted once per tranche group):")
    print("  " + ", ".join(f"{b} {int(n.get(b, 0)):,}" for b in TLABELS))


def main(argv: list[str]) -> int:
    if argv[:1] == ["report"]:
        report(pd.read_csv(OUT, dtype={"day": str}))
        return 0
    workers = int(argv[0]) if argv else 4
    roots = argv[1].split(",") if len(argv) > 1 else list(ROOTS)
    jobs = [(d, r) for d in dev_days() for r in roots]
    with ProcessPoolExecutor(workers) as ex:
        df = pd.concat(list(ex.map(one, jobs)), ignore_index=True)
    if tuple(roots) == ROOTS:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        df.round(6).to_csv(OUT, index=False)
    report(df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
