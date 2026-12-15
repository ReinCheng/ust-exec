"""How much does the stage-clock option (`run(recv_since=True)`) change B2 with a short deadline?

The time-left stages of B2 measure time since arrival as (event time - arrival time). On the
exchange clock the event time of the first events after an arrival can be earlier than the
arrival's receive time, so the stages are off for those events (found by the 2026-12-14 red team).
This replays B0 and B2 with 30 s allowed, with and without the option, on the same orders:
development days, central world, ZN ZF ZB UB, 1k / 25k / 50k, clock and mid-change arrivals.

    uv run --locked python scripts/recv_since_check.py
"""

from __future__ import annotations

import dataclasses
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import boot
from replay_b0 import arrivals
from ticks import arrivals_on_ticks, keep_rate

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import TICK, b2, rule
from ustexec.sim import run

ROOTS = ("ZN", "ZF", "ZB", "UB")
SIZES = (1.0, 25.0, 50.0)
ALLOWED = 30


def one(job: tuple[str, str, float, str, float]) -> pd.DataFrame:
    day, root, size, arr, rate = job
    recs = load_day(day, f"{root}.v.0").recs
    lots = lots_for(root, size)
    b0 = dataclasses.replace(
        rule("B0", root, "RK"), timer=True, name="B0", horizon_s=float(ALLOWED)
    )
    b2p = dataclasses.replace(b2(root, lots, ALLOWED, "RK"), name="B2", horizon_s=float(ALLOWED))
    a = (
        arrivals(day, root, 2, 2, [lots], 120.0)
        if arr == "time"
        else arrivals_on_ticks(day, root, arr, rate, [lots])
    )
    ev = load_event_ts(day, f"{root}.v.0")
    rows = []
    for flag in (False, True):
        for o in run(
            recs,
            TICK[root],
            a,
            [b0, b2p],
            latency_ns=1_000_000,
            ts_event=ev,
            wake_exact=True,
            skip_aggr_fills=True,
            recv_since=flag,
        ):
            if o.started and o.rem <= 0:
                cost = (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0)
                rows.append((root, day, o.t_arr, o.is_buy, o.policy.name, flag, cost))
    return pd.DataFrame(
        rows, columns=["root", "day", "t_arr", "is_buy", "rule", "recv_since", "cost"]
    ).assign(size=size, arr=arr)


def main() -> int:
    days = dev_days()
    rates = {}
    for r in ROOTS:
        n_slots = len(arrivals(days[0], r, 2, 2, [1], 120.0)) // 2
        rates[r] = keep_rate(days, r, "move", n_slots)
    jobs = [
        (d, r, s, arr, rates[r] if arr == "move" else 0.0)
        for s in SIZES
        for arr in ("time", "move")
        for d in days
        for r in ROOTS
    ]
    with ProcessPoolExecutor(4) as ex:
        df = pd.concat(ex.map(one, jobs), ignore_index=True)
    out = REPO / "runs" / "swarm" / "recv_since_check.parquet"
    df.to_parquet(out)
    print(f"B2 minus B0 with {ALLOWED} s allowed, ticks a lot [95% by day]; recv_since off / on")
    for (size, arr), g in df.groupby(["size", "arr"]):
        w = g.pivot_table(
            index=["root", "day", "t_arr", "is_buy"], columns=["rule", "recv_since"], values="cost"
        )
        w = w.dropna()
        line = f"{size:4.0f}k {arr:5s}"
        for flag in (False, True):
            d = w[("B2", flag)] - w[("B0", flag)]
            lo, hi = boot(d)
            line += f"  {'on ' if flag else 'off'} {d.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]"
        ch = w[("B2", True)] - w[("B2", False)]
        b0ch = float(np.abs(w[("B0", True)] - w[("B0", False)]).max())
        line += f"  B2 on-off {ch.mean():+.5f}, orders changed {100 * (ch != 0).mean():.2f}%, B0 max change {b0ch:.1e}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
