"""Real orders that were re-sent after they filled: are the later ones filled at worse moments?
(no simulator, no fill rule)

A clip rule sends a new order of the same size each time the last one has filled. Other traders
could see the pattern and trade against the later clips. The exchange's own hidden-size orders are
in scripts/iceberg_markout.py; here are the home-made ones. In the public order-by-order data a
RELOAD is a new order that joins its side's best price within 50 ms after an order of the same
side and the same size was filled whole (not cancelled). Reloads are linked into chains; every
fill of a chain's orders between 08:00 and 15:00 New York is scored by

    markout_h = side x (mid h seconds after the fill - fill price), in ticks

(+0.5 = nothing moved, -0.5 = the level is gone: run over), by the order's place in its chain
(1st, 2nd-3rd, 4th-10th, 11th on) and by the chain's total filled size. A placebo measures how
many such links are coincidence: the same definition with the window moved to 200-250 ms.

Orders of fewer than MIN_LOTS lots are left out (one-lot orders follow each other by chance all
the time). Limits: the owner is not in the data, so a chain can join orders of different owners
that use the same size; whoever re-sends within 50 ms is fast, which is not every desk; an order
that changed price or size is not linked; a chain's total is what filled, not what was wanted.
Development days only. Writes research/verify/reload_markout.csv.

  uv run --locked python scripts/reload_markout.py [workers=4] [contracts=ZN,ZF,ZB,UB]
  uv run --locked python scripts/reload_markout.py report      the tables again, from the csv
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from iceberg_markout import HORIZONS_S, RLABELS, TLABELS, TOTAL, TRANCHE, _boot, _wavg, tranches

from ustexec.lifetime import DV01_USD, dev_days
from ustexec.mbo import REPO, load_day
from ustexec.rules import TICK

NY = ZoneInfo("America/New_York")
ROOTS = ("ZN", "ZF", "ZB", "UB")
MIN_LOTS = 10
WINDOW_NS = 50_000_000  # a reload joins within this long after the last lot of its predecessor
PLACEBO_NS = (
    200_000_000,
    250_000_000,
)  # the same link, searched in a window where it means nothing
OUT = REPO / "research" / "verify" / "reload_markout.csv"


def links(orders: pd.DataFrame, lo_ns: int, hi_ns: int) -> pd.Series:
    """For every order (index = order id) the id of the order it reloads, or 0: the latest order of
    the same side and size that was filled whole between ``hi_ns`` and ``lo_ns`` before this one
    was added. An order is reloaded by at most one order (the first that follows it)."""
    new = orders.reset_index()[["oid", "bid", "size", "t_add"]].sort_values("t_add")
    done = orders[orders["whole"]].reset_index()[["oid", "bid", "size", "t_done"]]
    done = done.rename(columns={"oid": "pred"}).sort_values("t_done")
    new["t_look"] = new["t_add"] - lo_ns
    m = pd.merge_asof(
        new.sort_values("t_look"),
        done,
        left_on="t_look",
        right_on="t_done",
        by=["bid", "size"],
        direction="backward",
        tolerance=hi_ns - lo_ns,
        allow_exact_matches=False,
    )
    m = m[m["pred"].notna() & (m["pred"] != m["oid"])]
    m = m.sort_values("t_add").drop_duplicates("pred")  # one successor per order
    out = pd.Series(0, index=orders.index, dtype=np.int64)
    out.loc[m["oid"].to_numpy()] = m["pred"].to_numpy(dtype=np.int64)
    return out


def place(pred: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Each order's place in its chain (1 = it reloads nothing) and the id of the chain's first order."""
    p = pred.to_dict()
    pos: dict[int, int] = {}
    head: dict[int, int] = {}
    for oid in pred.index:
        path = []
        x = int(oid)
        while x not in pos:
            path.append(x)
            nxt = int(p.get(x, 0))
            if nxt == 0 or nxt not in p:
                pos[x], head[x] = 1, x
                path.pop()
                break
            x = nxt
        for y in reversed(path):
            pos[y], head[y] = pos[int(p[y])] + 1, head[int(p[y])]
    return pd.Series(pos).reindex(pred.index), pd.Series(head).reindex(pred.index)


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
    changed = np.unique(recs["order_id"][act == b"M"])  # modified at any time: not a plain clip

    a = (act == b"A") & (t >= t0) & (t < t1) & (recs["size"] >= MIN_LOTS)
    add = pd.DataFrame(
        {
            "oid": recs["order_id"][a].astype(np.int64),
            "bid": recs["side"][a] == b"B",
            "px": recs["price"][a],
            "size": recs["size"][a].astype(np.int64),
            "t_add": t[a],
        }
    )
    i = np.clip(np.searchsorted(ts, add["t_add"].to_numpy(), side="left") - 1, 0, len(ts) - 1)
    own_px = np.where(add["bid"], bb[i], ba[i])
    add = add[(add["px"].to_numpy() == own_px) & (bb[i] > 0) & (ba[i] > 0)]  # joined the touch
    add = add[~add["oid"].isin(aggr) & ~add["oid"].isin(changed)].drop_duplicates("oid")

    fill = tranches(recs)
    fill = fill[fill["oid"].isin(add["oid"])]
    got = fill.groupby("oid").agg(filled=("q", "sum"), t_done=("t", "max"))
    orders = add.set_index("oid").join(got, how="left")
    orders["filled"] = orders["filled"].fillna(0).astype(np.int64)
    orders["whole"] = orders["filled"] >= orders["size"]
    orders["t_done"] = orders["t_done"].fillna(0).astype(np.int64)

    rows = []
    for name, (lo, hi) in (("reload", (0, WINDOW_NS)), ("placebo", PLACEBO_NS)):
        pred = links(orders, lo, hi)
        pos, head = place(pred)
        o = orders.assign(pos=pos, head=head)
        o["chain_filled"] = o.groupby("head")["filled"].transform("sum")
        o["chain_n"] = o.groupby("head")["filled"].transform("size")
        m = fill.merge(o.reset_index()[["oid", "bid", "pos", "chain_filled", "chain_n"]], on="oid")
        sgn = np.where(m["bid"], 1.0, -1.0)
        tick = TICK[root]
        for h in HORIZONS_S:
            j = np.clip(
                np.searchsorted(ts, m["t"].to_numpy() + h * 10**9, side="right") - 1, 0, len(ts) - 1
            )
            m[f"m{h}"] = sgn * ((bb[j] + ba[j]) / 2 - m["px"].to_numpy()) / tick
        k = DV01_USD[root] / 1000.0
        m["total"] = pd.cut(m["chain_filled"] * k, TOTAL, labels=TLABELS, right=False)
        m["place"] = pd.cut(m["pos"], TRANCHE, labels=RLABELS)
        m["kind"] = np.where(m["chain_n"] > 1, "chain", "single")
        for (kind, total, plc), g in m.groupby(["kind", "total", "place"], observed=True):
            w = g["q"].to_numpy(dtype=float)
            row: dict[str, object] = {
                "root": root,
                "day": day,
                "link": name,
                "kind": kind,
                "total": total,
                "place": plc,
                "lots": float(w.sum()),
                "orders": int(g["oid"].nunique()),
            }
            for h in HORIZONS_S:
                x = g[f"m{h}"].to_numpy()
                row[f"m{h}"] = float(np.average(x, weights=w))
                row[f"over{h}"] = float(np.average(x <= -0.5, weights=w))
            rows.append(row)
    return pd.DataFrame(rows)


def _cell(g: pd.DataFrame, col: str = "m10") -> str:
    if g["lots"].sum() < 2000:
        return f"{'':>44s}"
    lo, hi = _boot(g, col)
    return (
        f"{_wavg(g, col):+7.3f} [{lo:+.3f}, {hi:+.3f}] {100 * _wavg(g, 'over10'):5.1f}% "
        f"{g['lots'].sum() / 1e3:7.0f}k"
    ).rjust(44)


def report(df: pd.DataFrame) -> None:
    real, fake = df[df["link"] == "reload"], df[df["link"] == "placebo"]
    n_real = real[real["kind"] == "chain"]["lots"].sum()
    n_fake = fake[fake["kind"] == "chain"]["lots"].sum()
    print(
        f"real orders of {MIN_LOTS} lots or more that joined the touch and were never modified; "
        "lot-weighted markout of their fills 10 s later in ticks [95% by day], share of lots run "
        "over, lots filled; development days"
    )
    print(
        f"lots in chains: {n_real / 1e3:,.0f}k with the reload link (within 50 ms), "
        f"{n_fake / 1e3:,.0f}k with the placebo link (200-250 ms): about "
        f"{100 * n_fake / max(n_real, 1):.0f}% of the linked lots would be linked by chance"
    )
    for root in ("all", *sorted(real["root"].unique())):
        g0 = real if root == "all" else real[real["root"] == root]
        print(f"\n{root}, by the total filled size of the order or chain")
        print(f"{'total':8s}{'single orders':>44s}{'chains of reloads':>44s}")
        for b in TLABELS:
            g = g0[g0["total"] == b]
            print(f"{b:8s}{_cell(g[g['kind'] == 'single'])}{_cell(g[g['kind'] == 'chain'])}")
    for name, g0 in (("reload link", real), ("placebo link", fake)):
        big = g0[(g0["kind"] == "chain") & g0["total"].isin(TLABELS[2:])]
        print(f"\n{name}: chains of 10k or more in total, by the order's place in the chain")
        for b in RLABELS:
            print(f"{b:10s}{_cell(big[big['place'] == b])}")
    big = real[(real["kind"] == "chain") & real["total"].isin(TLABELS[2:])]
    for h in (1, 60):
        line = f"\nmarkout at {h} s, chains of 10k or more, by place:"
        for b in RLABELS:
            g = big[big["place"] == b]
            if g["lots"].sum() >= 2000:
                lo, hi = _boot(g, f"m{h}")
                line += f"  {b} {_wavg(g, f'm{h}'):+.3f} [{lo:+.3f}, {hi:+.3f}]"
        print(line)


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
