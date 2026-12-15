"""Tables for the queue-reactive replays (qh, swarm 2026-12-14). Development days only.

  table   <folder> [variant,...]      cost and differences against B2, B0, B1 on the same orders,
                                      by size and time allowed, 95% intervals by resampling days
  trials  <folder> <id prefix> <window> [variant,...]   ledger rows (runs/qh/trials.csv format)

Costs: ticks per lot against the arrival weighted mid, positive = worse. Differences are
variant minus base: negative = the variant is cheaper. B0's parameters appear nowhere.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import boot, sign_p

from ustexec.lifetime import dev_days
from ustexec.rules import DV01_USD

KEY = ["root", "day", "t_arr", "is_buy"]


def load(folder: Path) -> pd.DataFrame:
    df = pd.concat([pd.read_parquet(p) for p in sorted(folder.glob("2026*.parquet"))])
    if not set(df["day"]) <= set(dev_days()):
        raise ValueError("development days only")
    df["size_k"] = (df["lots"] * df["root"].map(DV01_USD) / 1000).round(0).astype(int)
    df["base"] = df["rule"].str.split("@").str[0]
    df["allowed"] = df["rule"].str.split("@").str[1].astype(int)
    return df


STORED = {
    "time": "runs/playbook2/final_RK_{}k.parquet",
    "move": "runs/playbook_tick/move/final_RK_{}k.parquet",
}


def wide(df: pd.DataFrame, col: str = "cost_ticks") -> pd.DataFrame:
    w = df.pivot_table(
        index=[*KEY, "size_k", "allowed"], columns="base", values=col, aggfunc="first"
    )
    world = df["world"].iloc[0] if "world" in df else "RK"
    missing = [b for b in ("B0", "B1") if b not in w.columns]
    if missing:  # screening runs: B0 and B1 from the playbook's replay of the same orders
        if world != "RK" or col != "cost_ticks":
            raise ValueError("stored baselines exist for the central world's costs only")
        repo = Path(__file__).resolve().parents[1]
        parts = []
        for k in sorted(set(df["size_k"])):
            st = pd.read_parquet(
                repo / STORED[df["arr"].iloc[0]].format(k), columns=[*KEY, "rule", col]
            )
            st = st[st["day"].isin(set(df["day"])) & st["rule"].str[:2].isin(missing)].copy()
            st["base"] = st["rule"].str.split("@").str[0]
            st["allowed"] = st["rule"].str.split("@").str[1].astype(int)
            st["size_k"] = k
            parts.append(st)
        st = pd.concat(parts)
        sw = st.pivot_table(
            index=[*KEY, "size_k", "allowed"], columns="base", values=col, aggfunc="first"
        )
        w = w.join(sw, how="left")
    return w.dropna()


def table(folder: Path, variants: list[str] | None = None) -> pd.DataFrame:
    df = load(folder)
    w = wide(df).reset_index().set_index(["day", "root", "t_arr", "is_buy"])
    names = variants or sorted(c for c in w.columns if c.startswith(("Q", "F")))
    rows = []
    arr = df["arr"].iloc[0]
    world = df["world"].iloc[0] if "world" in df else "RK"
    print(f"{folder}: {arr} arrivals, {world} world, {df['day'].nunique()} days")
    print(
        f"{'size':>4s} {'allowed':>7s} {'orders':>7s} {'B0':>7s} {'B1':>7s} {'B2':>7s} {'variant':>10s} "
        f"{'cost':>7s} {'minus B2 [95%]':>27s} {'d<':>5s} {'minus B0 [95%]':>27s} {'minus B1 [95%]':>27s} "
        f"{'aggr%':>6s}"
    )
    per_day = []
    aggr = df.pivot_table(
        index=[*KEY, "size_k", "allowed"], columns="base", values="lots_aggr", aggfunc="first"
    )
    lots = df.pivot_table(
        index=[*KEY, "size_k", "allowed"], columns="base", values="lots", aggfunc="first"
    )
    for (size, allowed), g in w.groupby(["size_k", "allowed"]):
        for v in names:
            if v not in g:
                continue
            res = {"size_k": size, "allowed": allowed, "variant": v, "orders": len(g)}
            line = f"{size:3d}k {allowed:6d}s {len(g):7,d} {g['B0'].mean():7.4f} {g['B1'].mean():7.4f} {g['B2'].mean():7.4f} {v:>10s} {g[v].mean():7.4f}"
            res["cost"] = g[v].mean()
            for b in ("B2", "B0", "B1"):
                d = g[v] - g[b]
                d.index = g.index
                lo, hi = boot(d)
                by = d.groupby(level="day").mean()
                res[f"m{b}"], res[f"m{b}_lo"], res[f"m{b}_hi"] = d.mean(), lo, hi
                res[f"m{b}_days"] = int((by < 0).sum())
                res[f"m{b}_p"] = sign_p(d)
                line += f" {d.mean():+8.4f} [{lo:+.4f}, {hi:+.4f}]"
                if b == "B2":
                    line += f" {int((by < 0).sum()):2d}/{len(by):2d}"
            a = aggr.xs((size, allowed), level=("size_k", "allowed"))
            lt = lots.xs((size, allowed), level=("size_k", "allowed"))
            dd = (g[v] - g["B2"]).groupby(level="day").mean()
            d0 = (g[v] - g["B0"]).groupby(level="day").mean()
            per_day.append(
                pd.DataFrame(
                    {"size_k": size, "allowed": allowed, "variant": v, "mB2": dd, "mB0": d0}
                )
            )
            res["tail2_v"] = (g[v] >= 2).mean()
            res["tail2_B2"] = (g["B2"] >= 2).mean()
            res["tail2_B0"] = (g["B0"] >= 2).mean()
            for r_ in ("ZN", "ZF", "ZB", "UB"):
                x = (g[v] - g["B2"])[g.index.get_level_values("root") == r_]
                res[f"mB2_{r_}"] = x.mean()
            res["aggr_share"] = a[v].sum() / lt[v].sum()
            res["aggr_share_B2"] = a["B2"].sum() / lt["B2"].sum()
            line += f" {100 * res['aggr_share']:5.1f}% (B2 {100 * res['aggr_share_B2']:.1f}%)"
            res["B0"], res["B1"], res["B2"] = g["B0"].mean(), g["B1"].mean(), g["B2"].mean()
            rows.append(res)
            print(line)
    out = pd.DataFrame(rows)
    out.insert(0, "arr", arr)
    out.insert(1, "world", world)
    out.to_csv(folder / "table.csv", index=False)
    if per_day:
        pd.concat(per_day).reset_index().to_csv(folder / "per_day.csv", index=False)
    return out


def nested(folder: Path, variants: list[str]) -> None:
    """Margin chosen without the day scored: for each day, the variant with the lowest mean
    difference to B2 over all cells of the other days; that day is scored with it."""
    df = load(folder)
    w = wide(df).reset_index().set_index(["day", "root", "t_arr", "is_buy"])
    days = sorted(set(w.index.get_level_values("day")))
    diff = {v: w[v] - w["B2"] for v in variants}
    by_day = pd.DataFrame(
        {v: d.groupby(level="day").agg(["sum", "count"])["sum"] for v, d in diff.items()}
    )
    cnt = diff[variants[0]].groupby(level="day").count()
    pick = {}
    for d in days:
        o = [x for x in days if x != d]
        pick[d] = (by_day.loc[o].sum() / cnt.loc[o].sum()).idxmin()
    print("chosen without the day:", pd.Series(pick).value_counts().to_dict())
    dayix = w.index.get_level_values("day")
    chosen = np.select([dayix == d for d in days], [w[pick[d]] for d in days])
    w = w.assign(NEST=chosen)
    for (size, allowed), g in w.groupby(["size_k", "allowed"]):
        line = f"{size:3d}k {allowed:6d}s NEST {g['NEST'].mean():.4f}"
        for b in ("B2", "B0", "B1"):
            x = g["NEST"] - g[b]
            lo, hi = boot(x)
            line += f" | minus {b} {x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]"
        print(line)


def trials(folder: Path, prefix: str, window: str, notes: str) -> None:
    """Append ledger rows (one per variant, size and time allowed) to runs/qh/trials.csv."""
    t = pd.read_csv(folder / "table.csv")
    pdy = pd.read_csv(folder / "per_day.csv", dtype={"day": str})
    out = Path(__file__).resolve().parents[1] / "runs" / "qh" / "trials.csv"
    rows = []
    for _, r in t.iterrows():
        k = pdy[
            (pdy["size_k"] == r["size_k"])
            & (pdy["allowed"] == r["allowed"])
            & (pdy["variant"] == r["variant"])
        ]
        days = " ".join(f"{d[4:]}:{x:+.4f}" for d, x in zip(k["day"], k["mB2"], strict=True))
        rows.append(
            {
                "date": "2026-12-14",
                "id": f"{prefix}-{r['variant']}-{int(r['size_k'])}k-{int(r['allowed'])}s",
                "contract": "ZN,ZF,ZB,UB",
                "window": window,
                "model_or_policy": f"{r['variant']} ({r['arr']} arrivals, {r['world']})",
                "metric": "cost_ticks; minus B2 [95% by day]; minus B0 [95%]; minus B1 [95%]",
                "value": (
                    f"{r['cost']:.4f}; {r['mB2']:+.4f} [{r['mB2_lo']:+.4f}, {r['mB2_hi']:+.4f}]; "
                    f"{r['mB0']:+.4f} [{r['mB0_lo']:+.4f}, {r['mB0_hi']:+.4f}]; "
                    f"{r['mB1']:+.4f} [{r['mB1_lo']:+.4f}, {r['mB1_hi']:+.4f}]"
                ),
                "notes": (
                    f"{int(r['orders'])} orders; days cheaper than B2 {int(r['mB2_days'])}; "
                    f">=2 ticks {100 * r['tail2_v']:.2f}% (B2 {100 * r['tail2_B2']:.2f}%); "
                    f"per day minus B2 {days}; {notes}"
                ),
            }
        )
    new = pd.DataFrame(rows)
    if out.is_file():
        new = pd.concat([pd.read_csv(out), new], ignore_index=True).drop_duplicates(
            "id", keep="last"
        )
    new.to_csv(out, index=False)
    print(f"{len(rows)} rows -> {out}")


def where(folder: Path, variant: str, base: str = "B2") -> None:
    """Where a variant's difference to its base comes from: orders grouped by which of the two
    crossed (an IOC before the deadline), and the state at the model's crosses."""
    df = load(folder)
    df = df[df["base"].isin([variant, base])]
    w = df.pivot_table(
        index=[*KEY, "size_k", "allowed"], columns="base", values=["cost_ticks", "n_ioc"]
    ).dropna()
    for (size, allowed), g in w.groupby(level=["size_k", "allowed"]):
        cv, cb = g[("n_ioc", variant)] > 0, g[("n_ioc", base)] > 0
        d = g[("cost_ticks", variant)] - g[("cost_ticks", base)]
        line = f"{size:3d}k {allowed:5d}s {variant} - {base} {d.mean():+.4f}:"
        for lab, m in (
            ("both", cv & cb),
            ("only rule", cv & ~cb),
            ("only base", ~cv & cb),
            ("neither", ~cv & ~cb),
        ):
            line += f" | {lab} {100 * m.mean():5.1f}% {d[m].mean() if m.any() else 0:+.3f} (x share {d[m].sum() / len(d):+.4f})"
        print(line)
    qx = sorted((folder / "qx").glob("*.parquet"))
    if qx:
        q = pd.concat([pd.read_parquet(p) for p in qx])
        q = q[q["rule"].str.split("@").str[0] == variant]
        if len(q):
            print(f"\nstate at the model's crosses ({len(q):,}):")
            print(
                "  time left (s) quartiles:",
                q["tau_s"].quantile([0.25, 0.5, 0.75]).round(1).tolist(),
            )
            print(
                "  place in queue (0 front, 1 back) quartiles:",
                q["ahead_frac"].quantile([0.25, 0.5, 0.75]).round(2).tolist(),
            )
            print(
                "  lots left / far touch quartiles:",
                q["rem_over_far"].quantile([0.25, 0.5, 0.75]).round(3).tolist(),
            )
            print(
                "  predicted edge (ticks) quartiles:",
                q["edge"].quantile([0.25, 0.5, 0.75]).round(3).tolist(),
            )
            print("  by contract:", q["sym"].value_counts().to_dict())


def worlds(folder: Path, cand: str) -> None:
    """The candidate against B2 (and B0, B1) inside each fill world replayed in ``folder``
    (variants named ``<rule>~<world>``; the run's own world has no suffix)."""
    df = load(folder)
    w = wide(df) if "B0" in set(df["base"]) else None
    if w is None:
        w = df.pivot_table(
            index=[*KEY, "size_k", "allowed"], columns="base", values="cost_ticks", aggfunc="first"
        ).dropna()
    w = w.reset_index().set_index(["day", "root", "t_arr", "is_buy"])
    tags = sorted({c.split("~")[1] for c in w.columns if "~" in c})
    for (size, allowed), g in w.groupby(["size_k", "allowed"]):
        for t in ["", *tags]:
            sfx = f"~{t}" if t else ""
            c, b2 = f"{cand}{sfx}", f"B2{sfx}"
            if c not in g or b2 not in g:
                continue
            line = f"{size:3d}k {allowed:5d}s {t or 'run world':9s} {cand} {g[c].mean():.4f} B2 {g[b2].mean():.4f}"
            for b in ("B2", "B0", "B1"):
                if f"{b}{sfx}" not in g:
                    continue
                x = g[c] - g[f"{b}{sfx}"]
                lo, hi = boot(x)
                by = x.groupby(level="day").mean()
                line += f" | minus {b} {x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}] {int((by < 0).sum())}/{len(by)}"
            print(line)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    if argv[1] == "table":
        table(Path(argv[2]), argv[3].split(",") if len(argv) > 3 else None)
        return 0
    if argv[1] == "worlds":
        worlds(Path(argv[2]), argv[3])
        return 0
    if argv[1] == "where":
        where(Path(argv[2]), argv[3], argv[4] if len(argv) > 4 else "B2")
        return 0
    if argv[1] == "nested":
        nested(Path(argv[2]), argv[3].split(","))
        return 0
    if argv[1] == "trials":
        trials(Path(argv[2]), argv[3], argv[4], argv[5] if len(argv) > 5 else "")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
