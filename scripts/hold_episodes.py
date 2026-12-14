"""What happens while an order holds its place one tick behind the market.

Development days only. Replays one hold rule of ``scripts/patience.py`` on the exchange clock in
the configuration of ``research/PREREG_HOLD_2026-12-14.md`` (central fill world, 1k DV01, 1 ms,
exact wake-ups, aggressor fill records skipped) and logs every moment at which the market stood
exactly one tick away from the resting order: whether the order was held, how many lots were ahead
of it, how the hold ended and how long it lasted. The simulator is not changed: the script wraps
``Sim._hold_place`` and reads the order's hold clock before and after each call.

  run     <out.parquet> [rule=hyst180q25s0]
  table   <episodes.parquet>
  rejoin  <out.parquet>

``rejoin``: where B1's re-joins land on each clock (every fourth development day): the lots ahead
of the order when its re-join reaches the book, and whether the price was already marketable.

An episode ends ``back`` (the market returned to the order's price: the order is at the touch
again with its old place), ``second`` (the market moved a second tick away: the order re-joins
from two ticks behind), ``queue`` (too many lots ahead at the look after the settle time),
``timeout`` (the hold time ran out), or is ``refused`` at the first look (too many lots ahead).
"""

from __future__ import annotations

import dataclasses
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patience import VARIANTS
from replay_b0 import arrivals

from ustexec import sim as simmod
from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import load_day, load_event_ts
from ustexec.rules import TICK, rule

ROOTS = ("ZN", "ZF", "ZB", "UB")
_ORIG = simmod.Sim._hold_place
# order -> [start time, lots ahead at the start, did our side's best price move away meanwhile]
_OPEN: dict[int, list[int]] = {}
# (how it ended, seconds, lots ahead, order lots, 1 if the touch on our side moved away)
_ROWS: list[tuple[str, float, int, int, int]] = []


def _logged(self: Any, o: Any, ts: int, far_px: int, imb: float) -> bool:
    before, ahead = o.hyst_t, o.ahead_qty
    gap = (far_px - o.rest_px) if o.is_buy else (o.rest_px - far_px)
    own = self.book.best_bid if o.is_buy else self.book.best_ask
    left = int((own > o.rest_px) if o.is_buy else (0 < own < o.rest_px))
    held: bool = _ORIG(self, o, ts, far_px, imb)
    after, key = o.hyst_t, id(o)
    if key in _OPEN and gap == 2 * self.tick:
        _OPEN[key][2] |= left
    if o.rest_px == 0:
        if key in _OPEN:
            t0, a0, lf = _OPEN.pop(key)
            _ROWS.append(("gone", (ts - t0) / 1e9, a0, o.total, lf))
    elif before <= 0 and after > 0 and held:
        _OPEN[key] = [after, ahead, left]
    elif before == 0 and after == -1:
        _ROWS.append(("refused", 0.0, ahead, o.total, left))
    elif before > 0 and after == 0:
        t0, a0, lf = _OPEN.pop(key, [before, ahead, left])
        how = "back" if gap < 2 * self.tick else "second"
        _ROWS.append((how, (ts - t0) / 1e9, a0, o.total, lf))
    elif before > 0 and after == -1:
        t0, a0, lf = _OPEN.pop(key, [before, ahead, left])
        late = ts - before >= int(o.policy.hyst_s * 1e9)
        _ROWS.append(("timeout" if late else "queue", (ts - t0) / 1e9, a0, o.total, lf))
    return held


def one(job: tuple[str, str, str]) -> pd.DataFrame:
    day, root, name = job
    simmod.Sim._hold_place = _logged  # type: ignore[method-assign]
    _OPEN.clear()
    _ROWS.clear()
    recs = load_day(day, f"{root}.v.0").recs
    pol = dataclasses.replace(rule("B1", root, "RK"), timer=True, name=name, **VARIANTS[name])
    arr = arrivals(day, root, 1, 2, [lots_for(root, 1.0)], 60.0)
    orders = simmod.run(
        recs,
        TICK[root],
        arr,
        [pol],
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
    )
    out = pd.DataFrame(_ROWS, columns=["end", "held_s", "ahead", "lots", "touch_left"])
    out["root"], out["day"], out["rule"], out["orders"] = root, day, name, len(orders)
    return out


def run(out: Path, name: str) -> None:
    jobs = [(d, r, name) for d in dev_days() for r in ROOTS]
    with ProcessPoolExecutor(6) as ex:
        parts = list(ex.map(one, jobs))
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(parts, ignore_index=True).to_parquet(out)
    print(f"wrote {out}")
    table(out)


def _lines(held: pd.DataFrame, label: str) -> None:
    print(f"  {label}: {len(held)} holds")
    for how in ("back", "second", "queue", "timeout", "gone"):
        g = held[held["end"] == how]
        if len(g) == 0:
            continue
        sec = g["held_s"]
        print(
            f"    ended {how:8s} {len(g) / len(held):6.1%}; held median {sec.median():.3f} s, mean "
            f"{sec.mean():.1f} s, 90% {sec.quantile(0.9):.1f} s, under 0.1 s {np.mean(sec < 0.1):.0%}, "
            f"over 10 s {np.mean(sec > 10):.0%}; lots ahead at the start median "
            f"{g['ahead'].median():.0f}"
        )


def table(path: Path) -> None:
    e = pd.read_parquet(path)
    if not set(e["day"].unique()) <= set(dev_days()):
        raise SystemExit("development days only")
    n = int(e.groupby(["root", "day"])["orders"].first().sum())
    held = e[e["end"] != "refused"]
    print(
        f"{e['rule'].iloc[0]}: {n} orders on {e['day'].nunique()} days; the market stood one tick "
        f"away from a resting order {len(e)} times ({len(e) / n:.2f} per order)"
    )
    print(
        f"  not held, too far back at the first look: {1 - len(held) / len(e):.1%}; held: "
        f"{len(held) / len(e):.1%} ({len(held) / n:.3f} per order)"
    )
    _lines(held, "all holds")
    _lines(
        held[held["touch_left"] == 1],
        "holds during which the best price on our side moved away (a real one-tick move)",
    )
    _lines(
        held[held["touch_left"] == 0],
        "holds during which only the spread opened (our price stayed the best on its side)",
    )
    real = held[held["touch_left"] == 1]
    for root, g in real.groupby("root"):
        print(
            f"    {root}: real moves held {len(g)}; came back {np.mean(g['end'] == 'back'):.1%}, "
            f"second tick {np.mean(g['end'] == 'second'):.1%}"
        )


def one_rejoin(job: tuple[str, str, str]) -> pd.DataFrame:
    day, root, clock = job
    recs = load_day(day, f"{root}.v.0").recs
    pol = dataclasses.replace(rule("B1", root, "RK"), timer=True)
    arr = arrivals(day, root, 1, 2, [lots_for(root, 1.0)], 60.0)
    ev = load_event_ts(day, f"{root}.v.0") if clock == "exch" else None
    orders = simmod.run(recs, TICK[root], arr, [pol], trace=True, ts_event=ev)
    rows = []
    for o in orders:
        joins = [r for r in (o.tr or []) if r[0] == "act" and r[2] == "join"]
        for r in joins[1:]:  # the first join is the arrival
            rows.append((r[4], r[6], o.total, r[5] != 0))
    out = pd.DataFrame(rows, columns=["took", "ahead", "lots", "rested"])
    out["root"], out["day"], out["clock"], out["orders"] = root, day, clock, len(orders)
    return out


def rejoin(out: Path) -> None:
    jobs = [(d, r, c) for d in dev_days()[::4] for r in ROOTS for c in ("recv", "exch")]
    with ProcessPoolExecutor(6) as ex:
        parts = list(ex.map(one_rejoin, jobs))
    out.parent.mkdir(parents=True, exist_ok=True)
    e = pd.concat(parts, ignore_index=True)
    e.to_parquet(out)
    for clock, g in e.groupby("clock"):
        r = g[g["rested"]]
        print(
            f"{clock}: {len(g)} re-joins; price already marketable {np.mean(g['took'] > 0):.1%}; "
            f"lots ahead median {r['ahead'].median():.0f}, alone at the price "
            f"{np.mean(r['ahead'] == 0):.1%}; by contract "
            + ", ".join(f"{k} {v['ahead'].median():.0f}" for k, v in r.groupby("root"))
        )


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "rejoin":
        rejoin(Path(argv[1]))
        return 0
    if len(argv) >= 2 and argv[0] == "run":
        run(Path(argv[1]), argv[2] if len(argv) > 2 else "hyst180q25s0")
        return 0
    if len(argv) == 2 and argv[0] == "table":
        table(Path(argv[1]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
