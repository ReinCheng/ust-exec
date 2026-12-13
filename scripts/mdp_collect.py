"""Collect controlled-transition samples for the data-driven optimal policy (ustexec.mdp).

Development days only. For each day and contract, virtual buy and sell orders arrive every minute
(seed and jitter differ from the backtest arrivals) and are worked by two logging policies:
B1 (wide_never) and B1 with a random non-cross action at a share of the new states. Every state
change is a decision epoch; at each epoch the replay also sends a shadow cross (a FAK at the far
touch, after latency, that does not change the order) so the cost of crossing is known everywhere.

Output (runs/mdp/samples/<root>_<day>.parquet, not committed): one row per sample
(s, a, r, w, s2, dt_s, t_arr): from state s under action a, r = ticks per lot still to do (fills against
the mid at s, plus the mid change on the share w carried on), w = share carried on to s2.
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from ustexec import mdp
from ustexec.mbo import REPO, load_day
from ustexec.sim import Policy, VOrder, mid_series, run

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD, MDP_OTHER, STOP, TICK, arrivals, mdp_kw

SIZES_K = (1.0, 2.5, 5.0, 10.0)


def lots(root: str) -> list[int]:
    return [max(1, round(k * 1000 / DV01_USD[root])) for k in SIZES_K]


def samples(o: VOrder) -> list[tuple[int, int, float, float, int, float, int]]:
    """(s, a, r, w, s2, dt_s, t_arr) from one finished order's log and shadow crosses.
    ``t_arr`` (arrival time) is the cluster: orders arriving together share the market path."""
    if not o.log or o.rem > 0:
        return []
    sgn = 1.0 if o.is_buy else -1.0
    out = []
    lg = o.log
    for k, (ts, s, a, m2, rem, cash) in enumerate(lg):
        if rem <= 0:
            continue
        mid = m2 / 2.0
        if k + 1 < len(lg):
            ts1, s1, _, m21, rem1, cash1 = lg[k + 1]
        else:
            ts1, s1, m21, rem1, cash1 = o.t_done, 0, m2, 0, o.cash
        q = rem - rem1
        w = rem1 / rem
        r = sgn * (cash1 - cash - q * mid) / rem + w * sgn * (m21 / 2.0 - mid)
        out.append((s, a, r, w, s1, (ts1 - ts) / 1e9, o.t_arr))
    for idx, got, cash, m2a, s2, ts2 in o.shadow:
        ts, s, _, m2, rem, _ = lg[idx]
        if rem <= 0:
            continue
        mid = m2 / 2.0
        got = min(got, rem)
        f = got / rem
        # the fill: cash is for 'got' lots at the far prices it reached
        r = sgn * (cash - got * mid) / rem + (1 - f) * sgn * (m2a / 2.0 - mid)
        out.append((s, mdp.A_CROSS, r, 1 - f, s2, (ts2 - ts) / 1e9, o.t_arr))
    return out


def one(args: tuple[str, str, float, int]) -> str:
    day, root, explore, seed = args
    t0 = time.time()
    d = load_day(day, f"{root}.v.0")
    other = load_day(day, f"{MDP_OTHER[root]}.v.0")
    cross = mid_series(other.recs)
    del other
    arr = arrivals(day, root, 1, seed, lots(root), 60.0)
    kw = mdp_kw(root)
    pols = [
        Policy("LOG_B1", theta=1.01, stop_ticks=STOP, log_states=True, **kw),
        Policy("LOG_EXP", theta=1.01, stop_ticks=STOP, log_states=True, explore=explore, **kw),
    ]
    orders = run(d.recs, TICK[root], arr, pols, cross=cross, seed=seed)
    rows = []
    for o in orders:
        rows.extend(samples(o))
    df = pd.DataFrame(rows, columns=["s", "a", "r", "w", "s2", "dt_s", "t_arr"])
    df["s"] = df["s"].astype(np.int32)
    df["s2"] = df["s2"].astype(np.int32)
    df["a"] = df["a"].astype(np.int8)
    df["day"] = day
    out = REPO / "runs" / "mdp" / "samples" / f"{root}_{day}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    done = sum(1 for o in orders if o.rem == 0 and o.started)
    return f"{root} {day}: {done}/{len(orders)} orders, {len(df)} samples, {time.time() - t0:.0f}s"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", nargs="+", default=["ZN", "ZF"])
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--explore", type=float, default=0.15)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    for d in a.days:
        assert d < "20261123", "development days only"
    jobs = [(d, r, a.explore, a.seed) for r in a.roots for d in a.days]
    with ProcessPoolExecutor(a.workers) as ex:
        for msg in ex.map(one, jobs):
            print(msg, flush=True)


if __name__ == "__main__":
    main()
