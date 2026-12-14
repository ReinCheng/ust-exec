"""Why B1 costs less than B0 for a patient small order: what happens at each cross.

Development days only. 1k DV01, central fill world (RK), 30 minutes allowed, timer on: the regime of
a desk order that may take several minutes. Three rules replay the same orders:

- B0: the desk's rule.
- NX: B0 without the imbalance cross (same threshold for nothing else, no other change). Until B0's
  first cross, NX does exactly what B0 does, so the two differ only by that cross: NX is "B0 that
  waits instead".
- B1: NX plus resting one tick inside a spread of two ticks or more.

For every order on which B0 decides to cross, the script keeps what the market did next (from the
replayed top of book) and what NX and B1 got for the same order. It also keeps, for every top-of-book
state of the session, the bid's share of the touch and the direction of the next mid change.

  run   <folder>               replay (about 5 minutes on 12 cores); writes four parquet files
  page  <folder> <out.html>    the interactive page (Plotly)

The desk's threshold and stop are never printed or drawn: the page shows no imbalance value at a
cross, and adverse moves are capped at "2 ticks or more".
"""

from __future__ import annotations

import dataclasses
import sys
from array import array
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_b0 import arrivals

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import load_day
from ustexec.rules import TICK, rule
from ustexec.sim import Policy, Sim, VOrder, run

NY = ZoneInfo("America/New_York")
ROOTS = ("ZN", "ZF", "ZB", "UB")
RULES = ("B0", "NX", "B1")
HORIZONS_S = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0, 60.0)
SHARE_BINS = np.linspace(0.0, 1.0, 21)


class Touch:
    """Observer for ``sim.run``: every change of the top of book (prices or sizes), as columns."""

    def __init__(self, t_from: int, t_to: int) -> None:
        self.t_from, self.t_to = t_from, t_to
        self.cols = [array("q") for _ in range(5)]  # ts, bid, ask, bid lots, ask lots
        self.last: tuple[int, int, int, int] = (0, 0, 0, 0)

    def __call__(self, sim: Sim, ts: int) -> bool:
        if ts < self.t_from or ts > self.t_to:
            return False
        bk = sim.book
        bb, ba = bk.best_bid, bk.best_ask
        if bb and ba:
            row = (bb, ba, bk.level_qty(True, bb), bk.level_qty(False, ba))
            if row != self.last:
                self.last = row
                for c, v in zip(self.cols, (ts, *row), strict=True):
                    c.append(v)
        return False

    def frame(self) -> np.ndarray:
        return np.column_stack([np.frombuffer(c, dtype=np.int64) for c in self.cols])


def policies(root: str) -> list[Policy]:
    b0 = dataclasses.replace(rule("B0", root, "RK"), timer=True)
    nx = dataclasses.replace(b0, name="NX", theta=1.01)  # never reached: the share is at most 1
    b1 = dataclasses.replace(rule("B1", root, "RK"), timer=True)
    return [b0, nx, b1]


def _adverse(t: np.ndarray, own0: int, is_buy: bool, tick: int) -> np.ndarray:
    """Ticks by which the order's own-side best price has moved against it, row by row."""
    return ((t[:, 1] - own0) if is_buy else (own0 - t[:, 2])) // tick


def _path(t: np.ndarray, t0: int, own0: int, is_buy: bool, tick: int) -> dict[str, float]:
    """From ``t0``: largest adverse move by each horizon, and the direction of the next mid move."""
    ts = t[:, 0]
    i0 = max(int(np.searchsorted(ts, t0, side="right")) - 1, 0)
    i1 = int(np.searchsorted(ts, t0 + int(HORIZONS_S[-1] * 1e9), side="right"))
    seg = t[i0:i1]
    run_max = np.maximum.accumulate(np.maximum(_adverse(seg, own0, is_buy, tick), 0))
    out: dict[str, float] = {}
    for h in HORIZONS_S:
        j = int(np.searchsorted(seg[:, 0], t0 + int(h * 1e9), side="right")) - 1
        out[f"max_{h:g}"] = float(run_max[max(j, 0)])
    mid = t[i0:, 1] + t[i0:, 2]
    moved = np.flatnonzero(mid != mid[0])
    if moved.size:
        up = mid[moved[0]] > mid[0]
        out["next_against"] = float(up if is_buy else not up)
    else:
        out["next_against"] = np.nan
    return out


def _max_until(t: np.ndarray, t0: int, t1: int, own0: int, is_buy: bool, tick: int) -> float:
    ts = t[:, 0]
    i0 = max(int(np.searchsorted(ts, t0, side="right")) - 1, 0)
    i1 = max(int(np.searchsorted(ts, t1, side="right")), i0 + 1)
    return float(np.maximum(_adverse(t[i0:i1], own0, is_buy, tick), 0).max())


def _calibration(t: np.ndarray, day: str) -> np.ndarray:
    """Counts by bid share of the touch (one-tick spread, 08:00-15:00 New York): states, next up."""
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = (int(d0.replace(hour=h).timestamp() * 1e9) for h in (8, 15))
    mid = t[:, 1] + t[:, 2]
    change = np.flatnonzero(np.diff(mid) != 0) + 1
    k = np.searchsorted(change, np.arange(len(t)), side="right")
    ok = k < change.size
    idx = np.flatnonzero(ok)
    nxt = change[k[ok]]
    spread = t[idx, 2] - t[idx, 1]
    keep = (t[idx, 0] >= lo) & (t[idx, 0] < hi) & (spread == _tick1(t))
    idx, nxt = idx[keep], nxt[keep]
    share = t[idx, 3] / (t[idx, 3] + t[idx, 4])
    b = np.clip(np.digitize(share, SHARE_BINS) - 1, 0, len(SHARE_BINS) - 2)
    n = np.bincount(b, minlength=len(SHARE_BINS) - 1)
    up = np.bincount(b, weights=(mid[nxt] > mid[idx]).astype(float), minlength=len(SHARE_BINS) - 1)
    return np.column_stack([n, up])


def _tick1(t: np.ndarray) -> int:
    """The one-tick spread of this contract: the smallest positive spread seen."""
    s = t[:, 2] - t[:, 1]
    return int(s[s > 0].min())


def one(job: tuple[str, str]) -> dict[str, Any]:
    day, root = job
    tick = TICK[root]
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    t_from = int(d0.replace(hour=7, minute=59).timestamp() * 1e9)
    t_to = int(d0.replace(hour=16).timestamp() * 1e9)
    touch = Touch(t_from, t_to)
    recs = load_day(day, f"{root}.v.0").recs
    orders: list[VOrder] = run(
        recs,
        tick,
        arrivals(day, root, 5, 2, [lots_for(root, 1)], 300.0),
        policies(root),
        latency_ns=1_000_000,
        trace=True,
        observer=touch,
    )
    t = touch.frame()
    rows, crosses, base = [], [], []
    by_key: dict[tuple[int, bool], dict[str, VOrder]] = {}
    for o in orders:
        if o.started and o.rem <= 0:
            by_key.setdefault((o.t_arr, o.is_buy), {})[o.policy.name] = o
    for (t_arr, is_buy), got in by_key.items():
        if set(got) != set(RULES):
            continue
        sign = 1.0 if is_buy else -1.0
        own_arr = int(got["B0"].own0)
        for name, o in got.items():
            rows.append(
                {
                    "root": root,
                    "day": day,
                    "t_arr": t_arr,
                    "is_buy": is_buy,
                    "rule": name,
                    "cost_ticks": sign * (o.cash / o.total - o.micro0),
                    "px_vs_own_ticks": sign * (o.cash / o.total - own_arr / tick),
                    "dur_s": (o.t_done - o.t_arr) / 1e9,
                    "n_ioc": o.n_ioc,
                    "stopped": o.stopped,
                }
            )
        base.append(
            {"root": root, "day": day, "t_arr": t_arr, "is_buy": is_buy}
            | _path(t, t_arr, own_arr, is_buy, tick)
        )
        tr = got["B0"].tr or []
        dec = next((r for r in tr if r[0] == "decide" and r[2] == "ioc"), None)
        if dec is None:
            continue
        t_dec, far = int(dec[1]), int(dec[3])
        own0 = int(dec[6]) if is_buy else int(dec[7])
        act = next((r for r in tr if r[0] == "act" and r[2] == "ioc"), None)
        nx, b1 = got["NX"], got["B1"]
        crosses.append(
            {
                "root": root,
                "day": day,
                "t_arr": t_arr,
                "is_buy": is_buy,
                "since_arrival_s": (t_dec - t_arr) / 1e9,
                "cross_vs_own_ticks": sign * (far - own0) / tick,
                "cross_lots": int(act[4]) if act is not None else 0,
                "nx_after_s": (nx.t_done - t_dec) / 1e9,
                "max_before_nx": _max_until(t, t_dec, nx.t_done, own0, is_buy, tick),
                "max_before_b1": _max_until(t, t_dec, b1.t_done, own0, is_buy, tick),
            }
            | _path(t, t_dec, own0, is_buy, tick)
        )
    calib = _calibration(t, day)
    return {
        "orders": pd.DataFrame(rows),
        "cross": pd.DataFrame(crosses),
        "base": pd.DataFrame(base),
        "calib": pd.DataFrame(
            {
                "root": root,
                "day": day,
                "bin": np.arange(len(calib)),
                "n": calib[:, 0],
                "up": calib[:, 1],
            }
        ),
    }


def replay(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [(d, r) for d in dev_days() for r in ROOTS]
    parts: dict[str, list[pd.DataFrame]] = {k: [] for k in ("orders", "cross", "base", "calib")}
    with ProcessPoolExecutor(12) as ex:
        for (d, r), res in zip(jobs, ex.map(one, jobs), strict=True):
            for k, v in res.items():
                parts[k].append(v)
            print(d, r, len(res["cross"]), "crosses", flush=True)
    for k, v in parts.items():
        pd.concat(v, ignore_index=True).to_parquet(folder / f"{k}.parquet")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "run":
        replay(Path(argv[1]))
        return 0
    if len(argv) == 3 and argv[0] == "page":
        from why_b1_page import build

        build(Path(argv[1]), Path(argv[2]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
