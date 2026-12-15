"""Paired comparisons for the clip study (scripts/clip_sim.py outputs in runs/clip): a rule against
any other rule of the same orders, with the 95% interval from resampling whole days.

  pairs <out> <arr> <world> <days=all|screen|rest> <a:b,a:b,...> [sizes=10,25,50] [times=300,1800]
        mean of a - b, interval, days a is cheaper; a and b are rule names (B0, B2v, B2l are read
        from the stored final cells, the rest from runs/clip). Example: GMa_l:B2l, GMa_nt:NTv.
  roots <out> <arr> <world> <rule> <size> <time>   a - B2v and a - B0 by contract
  md    <out> <rule> <table csv,...>   markdown rows: rule vs B2v and B0, tails, time
  diag  <out> <arr> <rule>   how often the rule's gate held a clip / its signal resized one
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clip_sim import SCREEN_DAYS, boot, cell, load_mine


def _days(m: pd.DataFrame, days_kw: str) -> pd.DataFrame:
    if days_kw == "screen":
        return m[m["day"].isin(SCREEN_DAYS)]
    if days_kw == "rest":
        return m[~m["day"].isin(SCREEN_DAYS)]
    return m


def pairs(out: Path, arr: str, world: str, days_kw: str, spec: str, sizes: str, times: str) -> None:
    mine = _days(load_mine(out, arr), days_kw)
    for size in (float(s) for s in sizes.split(",")):
        w = cell(mine, arr, world, size, "cost_ticks")
        for t in times.split(","):
            for ab in spec.split(","):
                a, b = (f"{x}@{t}" for x in ab.split(":"))
                if a not in w.columns or b not in w.columns:
                    print(f"{arr} {world} {size:g}k {t}s {ab}: missing")
                    continue
                x = (w[a] - w[b]).dropna()  # only the pair: other rules may cover fewer days
                lo, hi = boot(x)
                per = x.groupby(level="day").mean()
                print(
                    f"{arr} {world} {days_kw} {size:g}k {t:>4}s {a:>14} - {b:<10} "
                    f"{x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]  cheaper on {(per < 0).sum()}"
                    f"/{len(per)} days  n={len(x)}"
                )


def roots(out: Path, arr: str, world: str, rule: str, size: float, t: int) -> None:
    mine = load_mine(out, arr)
    w = cell(mine, arr, world, size, "cost_ticks")
    w = w[[f"{rule}@{t}", f"B2v@{t}", f"B0@{t}"]].dropna()  # other rules may cover fewer days
    print(f"({len(w)} orders, {w.index.get_level_values('day').nunique()} days)")
    for r in ("ZN", "ZF", "ZB", "UB"):
        g = w[w.index.get_level_values("root") == r]
        for ref in ("B2v", "B0"):
            x = g[f"{rule}@{t}"] - g[f"{ref}@{t}"]
            lo, hi = boot(x)
            print(
                f"{arr} {world} {size:g}k {t}s {r} {rule} - {ref}: {x.mean():+.4f} "
                f"[{lo:+.4f}, {hi:+.4f}]  (cost {g[f'{rule}@{t}'].mean():.4f})"
            )


def diag(out: Path, arr: str, rule: str) -> None:
    m = load_mine(out, arr)
    m = m[m["rule"] == rule]
    if "n_gated" not in m.columns or m["n_gated"].isna().all():
        print("no diagnostics in these files (replayed before they were recorded)")
        return
    m = m.dropna(subset=["n_gated"])
    g = m.groupby(["world", "size_k", "allowed_s"])
    res = pd.DataFrame(
        {
            "orders": g.size(),
            "children": g["n_join"].sum(),
            "held_per_child": g["n_gated"].sum() / g["n_join"].sum(),
            "up_per_child": g["n_up"].sum() / g["n_join"].sum(),
            "down_per_child": g["n_dn"].sum() / g["n_join"].sum(),
        }
    )
    print(res.round(3).to_string())


def md(out: Path, rule: str, files: str) -> None:
    """Markdown rows for one rule from table csv files (scripts/clip_sim.py table): the rule minus
    B2v and minus B0 with intervals, then share >= 2 ticks, worst-5% mean and mean seconds for the
    rule / B2v / B0."""
    print(
        "| arrivals | world | days | size | time | minus B2v [95%] | days cheaper | minus B0 [95%] |"
        " >=2 ticks % (rule / B2v / B0) | worst 5% | mean s |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for f in files.split(","):
        t = pd.read_csv(out / f)
        for (arr, world, size, d), g in t.groupby(["arr", "world", "size_k", "allowed_s"]):
            r = g[g["rule"] == rule]
            b2 = g[g["rule"] == "B2v"]
            b0 = g[g["rule"] == "B0"]
            if r.empty or b2.empty or b0.empty:
                continue
            x, y, z = r.iloc[0], b2.iloc[0], b0.iloc[0]
            print(
                f"| {arr} | {world} | {x['days']} | {size:g}k | {d // 60} min | "
                f"{x['minus_B2v']:+.4f} [{x['lo_B2v']:+.4f}, {x['hi_B2v']:+.4f}] | "
                f"{x['days_cheaper']}/{x['days']} | "
                f"{x['minus_B0']:+.4f} [{x['lo_B0']:+.4f}, {x['hi_B0']:+.4f}] | "
                f"{100 * x['p2tick']:.2f} / {100 * y['p2tick']:.2f} / {100 * z['p2tick']:.2f} | "
                f"{x['w5']:.2f} / {y['w5']:.2f} / {z['w5']:.2f} | "
                f"{x['dur_mean']:.0f} / {y['dur_mean']:.0f} / {z['dur_mean']:.0f} |"
            )


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    if argv[0] == "pairs":
        pairs(
            Path(argv[1]),
            argv[2],
            argv[3],
            argv[4],
            argv[5],
            argv[6] if len(argv) > 6 else "10,25,50",
            argv[7] if len(argv) > 7 else "300,1800",
        )
    elif argv[0] == "roots":
        roots(Path(argv[1]), argv[2], argv[3], argv[4], float(argv[5]), int(argv[6]))
    elif argv[0] == "md":
        md(Path(argv[1]), argv[2], argv[3])
    elif argv[0] == "diag":
        diag(Path(argv[1]), argv[2], argv[3])
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
