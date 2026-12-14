"""Markouts of SIMULATED fills, to set beside those of real orders (scripts/real_order_size.py).

The replay's cost for a large order shown whole rests on how it fills an order that history never
saw. One check that needs no fill rule on the other side: real orders of USD 50k DV01 and more
that joined the touch are filled at worse moments than small ones (their fills are followed by a
mid 0.1 to 0.25 tick lower for the owner). This script measures the same quantity for the
replay's own fills,

    markout_h = side x (mid h seconds after the fill - fill price), in ticks,

lot-weighted, per rule and per source of the fill (in the real queue, by a trade that printed
through the order's price, by an order that arrived at its lone price, taken from the other side).
If the replay's large order were run over far more often than real large orders are, its cost
(and the gain of showing less) would be an artefact of the fill model.

Rules: B0 and B1 at 1k; B0 and the 5k cap at 10k and 25k; B0, B1, the 10k cap and the 5k cap at
50k; 30 minutes allowed; one order pair every four minutes; the frozen configuration of
scripts/playbook.py. Development days only.

The line "passive" of B0 is the one a desk that runs B0 can set beside its own fills without
sharing them: the markout of its passive fills 10 s later, by size of the parent order.

  uv run --locked python scripts/fill_markout.py <out.parquet> [world=RK] [days=all|N]
"""

from __future__ import annotations

import dataclasses
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patience import ROOTS
from replay_b0 import arrivals

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import TICK, rule
from ustexec.sim import Policy, run

HORIZONS_S = (1, 10, 60)


def one(job: tuple[str, str, str]) -> pd.DataFrame:
    day, root, world = job
    if day not in dev_days():
        raise ValueError("development days only")
    b0 = dataclasses.replace(rule("B0", root, world), timer=True, horizon_s=1800.0)
    b1 = dataclasses.replace(rule("B1", root, world), timer=True, horizon_s=1800.0)
    with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
        ts, bb, ba = f[f"{root}_v_0_ts"], f[f"{root}_v_0_bb"], f[f"{root}_v_0_ba"]
    c5 = dataclasses.replace(b1, slice_lots=lots_for(root, 5))
    c10 = dataclasses.replace(b1, slice_lots=lots_for(root, 10))
    cells: list[tuple[float, list[tuple[str, Policy]]]] = [
        (1.0, [("B0 1k", b0), ("B1 1k", b1)]),
        (10.0, [("B0 10k", b0), ("C5 10k", c5)]),
        (25.0, [("B0 25k", b0), ("C5 25k", c5)]),
        (50.0, [("B0 50k", b0), ("B1 50k", b1), ("C10 50k", c10), ("C5 50k", c5)]),
    ]
    rows = []
    recs = load_day(day, f"{root}.v.0").recs
    ev = load_event_ts(day, f"{root}.v.0")
    for size_k, named in cells:
        orders = run(
            recs,
            TICK[root],
            arrivals(day, root, 4, 2, [lots_for(root, size_k)], 240.0),
            [dataclasses.replace(p, name=n) for n, p in named],
            latency_ns=1_000_000,
            ts_event=ev,
            wake_exact=True,
            skip_aggr_fills=True,
            trace=True,
        )
        for o in orders:
            if not o.started or o.rem > 0 or o.tr is None:
                continue
            sgn = 1.0 if o.is_buy else -1.0
            for rec in o.tr:
                if rec[0] != "fill":
                    continue
                t, px, q, passive, src = int(rec[1]), int(rec[2]), int(rec[3]), rec[4], rec[5]
                row: dict[str, object] = {
                    "rule": o.policy.name,
                    "root": root,
                    "day": day,
                    "q": q,
                    "src": src if passive else "taken",
                }
                for h in HORIZONS_S:
                    j = int(np.searchsorted(ts, t + h * 10**9, side="right")) - 1
                    j = min(max(j, 0), len(ts) - 1)
                    row[f"m{h}"] = sgn * ((bb[j] + ba[j]) / 2 - px) / TICK[root]
                rows.append(row)
    return pd.DataFrame(rows)


def _line(name: str, g: pd.DataFrame, total: float) -> str:
    w = g["q"].to_numpy(dtype=float)
    by = g.assign(x=g["m10"] * g["q"]).groupby("day")[["x", "q"]].sum().to_numpy()
    idx = np.random.default_rng(0).integers(len(by), size=(4000, len(by)))
    s = by[idx].sum(axis=1)
    lo, hi = np.quantile(s[:, 0] / s[:, 1], [0.025, 0.975])
    return (
        f"{name:22s} {100 * w.sum() / total:6.1f}% {np.average(g['m1'], weights=w):+7.3f} "
        f"{np.average(g['m10'], weights=w):+7.3f} [{lo:+.3f}, {hi:+.3f}] "
        f"{np.average(g['m60'], weights=w):+7.3f} "
        f"{100 * np.average(g['m10'] <= -0.5, weights=w):12.1f}%"
    )


def report(df: pd.DataFrame) -> None:
    print(
        f"simulated fills, {df['day'].nunique()} days, lot-weighted markout in ticks (+0.5 = "
        "nothing moved, -0.5 = run over)\n"
        f"{'rule / source':22s} {'lots':>7s} {'1 s':>7s} {'10 s':>7s} {'[95% by day]':>16s} "
        f"{'60 s':>7s} {'run over 10 s':>13s}"
    )
    order = sorted(df["rule"].unique(), key=lambda r: (float(r.split()[1][:-1]), r))
    for name in order:
        g = df[df["rule"] == name]
        total = float(g["q"].sum())
        print(_line(str(name), g, total))
        print(_line("   passive", g[g["src"] != "taken"], total))
        for src, gg in g.groupby("src"):
            print(_line(f"      {src}", gg, total))


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    out = Path(argv[0])
    world = argv[1] if len(argv) > 1 else "RK"
    days = dev_days() if len(argv) < 3 or argv[2] == "all" else dev_days()[: int(argv[2])]
    jobs = [(d, r, world) for d in days for r in ROOTS]
    with ProcessPoolExecutor(12) as ex:
        df = pd.concat(list(ex.map(one, jobs)), ignore_index=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    report(df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
