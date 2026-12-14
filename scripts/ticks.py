"""Market ticks for tick-based arrival sampling, and how unevenly they fall over the day.

The replays so far draw parent arrivals on the clock: one buy and one sell at a uniform time inside
every two-minute slot from 08:00 to 14:56 New York. Real orders reach the desk more often when the
market is moving, so the playbook can also draw them on ticks (`scripts/playbook.py run ... arr`):
every tick inside the same window is equally likely, and the order arrives just after it (the
tick has been received). Two definitions of a tick, both from the MBO records of the front
contract, both stamped at the END of the exchange event (the receive time of its last record,
flag F_LAST), when the whole event has been received and the book is consistent:

- trade: an exchange event with a trade in it (one aggressor order, however many resting orders
  it fills);
- move: an event that changes the mid (best bid plus best ask), from `sim.mid_series`.

`trade_mid` keeps the first definition tried (2026-12-14, two cells only): the receive time of
the trade record itself. 87-94% of those fall INSIDE an exchange event whose later records arrive
microseconds afterwards, an instant a parent arriving at random almost never meets; kept only to
show how much that timing mattered.

  build    [roots=ZN,ZF,ZB,UB,ZT]   cache every development day's tick times (runs/cache/ticks)
  profile  [roots=...]               how concentrated the ticks are: share of ticks in the busiest
                                     minutes, by half hour, around 08:30 and 10:00
Development days only (the cache refuses other days unless they are registered fresh sessions).
"""

from __future__ import annotations

import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.lifetime import dev_days
from ustexec.mbo import load_day
from ustexec.sim import F_LAST, mid_series

REPO = Path(__file__).resolve().parents[1]
CACHE = REPO / "runs" / "cache" / "ticks"
NY = ZoneInfo("America/New_York")
ROOTS_ALL = ("ZN", "ZF", "ZB", "UB", "ZT")
KINDS = ("trade", "move")


def window_ns(day: str) -> tuple[int, int]:
    """[08:00, 14:56) New York of ``day``, in ns UTC: the window of the clock arrivals."""
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    lo, hi = d.replace(hour=8), d.replace(hour=14, minute=56)
    return int(lo.timestamp() * 1e9), int(hi.timestamp() * 1e9)


def path(day: str, root: str) -> Path:
    return CACHE / f"{day}_{root}.npz"


def trade_ticks(
    ts: np.ndarray, action: np.ndarray, flags: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """(event end, trade record) receive times of the events with a trade, each sorted and unique.

    The event end is the receive time of the event's last record (the first F_LAST at or after the
    trade record): only then is the whole event in and the book consistent."""
    ti = np.flatnonzero(action == b"T")
    li = np.flatnonzero((flags & F_LAST) != 0)
    k = np.searchsorted(li, ti)
    return np.unique(ts[li[k[k < len(li)]]]), np.unique(ts[ti])


def build_one(job: tuple[str, str]) -> tuple[str, str, int, int]:
    day, root = job
    recs = load_day(day, f"{root}.v.0").recs
    lo, hi = window_ns(day)
    ts = recs["ts_recv"].astype(np.int64)
    trade, trade_mid = trade_ticks(ts, recs["action"], recs["flags"])
    move = np.asarray(mid_series(recs)[0], dtype=np.int64)
    trade = trade[(trade >= lo) & (trade < hi)]
    trade_mid = trade_mid[(trade_mid >= lo) & (trade_mid < hi)]
    move = np.unique(move[(move >= lo) & (move < hi)])
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez(path(day, root), trade=trade, move=move, trade_mid=trade_mid)
    return day, root, len(trade), len(move)


def load(day: str, root: str, kind: str) -> np.ndarray:
    """Receive times (ns) of the ticks of one kind, sorted; built on a miss."""
    p = path(day, root)
    if not p.is_file():
        build_one((day, root))
    out: np.ndarray = np.load(p)[kind]
    return out


MODES = ("trade", "move", "trade10", "move10", "trade_mid")
# The tick sampling of the registered fresh reads (amendments of 2026-12-14 to
# PREREG_STRATEGY_2026-12-14.md and PREREG_TIME_LEFT_2026-12-13.md): every change of the mid.
REGISTERED_TICK_MODE = "move"
# Reported beside it with no verdict (amendment 2): the same mid changes plus a uniform 0-10 s delay,
# for parents that reach the desk because the market moved but seconds later, not within 1 ms.
REPORTED_TICK_MODE = "move10"


def arrivals_on_ticks(
    day: str, root: str, mode: str, rate: float, lots: list[int]
) -> list[tuple[int, bool, int]]:
    """Parent arrivals drawn on ticks: each tick of the day is kept with probability ``rate`` (the
    same for every day of a run, so every tick of the run is equally likely), and for each size a
    buy and a sell arrive 1 ns after it (the tick has been received), or after a uniform 0-10 s
    delay for the ``...10`` modes. Seeded by mode, day and contract. Same layout as the clock's
    ``replay_b0.arrivals``: per instant, per size, buy then sell."""
    if mode not in MODES:
        raise ValueError(f"tick mode must be one of {MODES}")
    t = load(day, root, mode.removesuffix("10"))
    rng = np.random.default_rng(zlib.crc32(f"{mode}-{day}-{root}".encode()))
    ts = t[rng.random(len(t)) < rate] + 1
    if mode.endswith("10"):
        ts = np.sort(ts + rng.integers(0, 10_000_000_000, len(ts)))
    return [(int(x), side, n) for x in ts for n in lots for side in (True, False)]


def keep_rate(days: list[str], root: str, mode: str, n_per_day: int) -> float:
    """The keep probability that gives as many arrival instants over ``days`` as the clock's
    ``n_per_day`` slots a day."""
    n_ticks = sum(len(load(d, root, mode.removesuffix("10"))) for d in days)
    return min(1.0, n_per_day * len(days) / n_ticks)


def build(roots: list[str], days: list[str] | None = None) -> None:
    jobs = [(d, r) for d in (days or dev_days()) for r in roots if not path(d, r).is_file()]
    with ProcessPoolExecutor(12) as ex:
        for day, root, n_t, n_m in ex.map(build_one, jobs):
            print(day, root, f"trades {n_t:,}", f"moves {n_m:,}", flush=True)
    print(f"{len(jobs)} built, cache {CACHE.relative_to(REPO)}")


def profile(roots: list[str]) -> None:
    days = dev_days()
    rows = []
    for root in roots:
        for day in days:
            lo, _ = window_ns(day)
            for kind in KINDS:
                t = load(day, root, kind)
                rows.append(
                    pd.DataFrame(
                        {
                            "root": root,
                            "day": day,
                            "kind": kind,
                            "minute": (t - lo) // 60_000_000_000,
                        }
                    )
                )
    df = pd.concat(rows, ignore_index=True)
    n_min = 416  # minutes from 08:00 to 14:56
    print(
        "Concentration of ticks over the minutes of the window (development days, 08:00-14:56 NY)."
    )
    print(
        "A clock arrival lands in each minute equally often; a tick arrival in proportion to its ticks."
    )
    for kind in KINDS:
        print(f"\n== {kind}")
        print(
            "root  ticks/day  busiest 10% of minutes  busiest 25%  quietest 50%  08:30-08:35  10:00-10:05"
        )
        for root in roots:
            k = df[(df["kind"] == kind) & (df["root"] == root)]
            per = k.groupby(["day", "minute"]).size()
            full = per.reindex(
                pd.MultiIndex.from_product([days, range(n_min)], names=["day", "minute"]),
                fill_value=0,
            )
            s = np.sort(full.to_numpy())[::-1]
            tot = s.sum()
            top10, top25 = s[: len(s) // 10].sum() / tot, s[: len(s) // 4].sum() / tot
            low50 = s[len(s) // 2 :].sum() / tot
            m = full.groupby(level="minute").sum() / tot
            r830, r1000 = m.loc[30:34].sum(), m.loc[120:124].sum()
            print(
                f"{root:4s} {tot / len(days):10,.0f}  {top10:22.1%}  {top25:11.1%}  {low50:12.1%}"
                f"  {r830:11.1%}  {r1000:11.1%}"
            )
        print("(uniform clock: 10.0%, 25.0%, 50.0%, 1.2%, 1.2%)")
        print("\nshare of ticks by half hour (all roots pooled, each root weighted equally):")
        k = df[df["kind"] == kind].copy()
        k["half"] = k["minute"] // 30
        sh = k.groupby(["root", "half"]).size().unstack(0)
        sh = (sh / sh.sum()).mean(axis=1)
        labels = [f"{8 + h // 2:02d}:{30 * (h % 2):02d}" for h in sh.index]
        print("  ".join(f"{lab} {v:5.1%}" for lab, v in zip(labels, sh.to_numpy(), strict=True)))
        clock = np.array([min(30, n_min - 30 * h) for h in sh.index]) / n_min
        print("  ".join(f"{lab} {v:5.1%}" for lab, v in zip(labels, clock, strict=True)), "(clock)")


def main(argv: list[str]) -> int:
    roots = argv[1].split(",") if len(argv) > 1 else list(ROOTS_ALL)
    if argv and argv[0] == "build":
        build(roots)
        return 0
    if argv and argv[0] == "profile":
        profile(roots)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
