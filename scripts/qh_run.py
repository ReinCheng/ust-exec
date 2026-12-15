"""Replays for the queue-reactive study (qh, swarm 2026-12-14). Development days only.

  log     <folder> [roots] [days]   B1 and B2 at 30 s ... 30 min, 1k and 5k DV01, clock arrivals,
                                    central world: every order's states, fills and the top of book
  replay  <folder> <arr> <world> <days: screen|all|d1,d2> <variant,...> [sizes=1,5] [base=1]
          the qh rules (models from runs/qh/models, fold = the replayed day left out) with B1 and
          B2 on the same orders (B0 too when base=1)

Configuration as scripts/playbook.py ``one`` (the frozen one): exchange clock, 1 ms, timer on,
exact wake-ups, aggressor fill records skipped; arrivals a buy and a sell every 2 minutes
(seed 2) or on mid changes (``move``, ``ticks.keep_rate`` as the playbook).
At most 3 worker processes (swarm rule 5).
"""

from __future__ import annotations

import dataclasses
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qh_sim
from patience import NOX, STRICT
from replay_b0 import arrivals
from ticks import arrivals_on_ticks, keep_rate

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import load_day, load_event_ts
from ustexec.rules import TICK, b2, rule
from ustexec.sim import Policy

REPO = Path(__file__).resolve().parents[1]
ROOTS = ("ZN", "ZF", "ZB", "UB")
# times allowed (s); QH_DEADLINES=30,60,120 narrows a replay (screening)
DEADLINES = tuple(int(x) for x in os.environ.get("QH_DEADLINES", "30,60,120,300,1800").split(","))
# the 6 screening days: every third development day (fixed before any replay)
SCREEN = tuple(dev_days()[::3])
WORKERS = int(os.environ.get("QH_WORKERS", "3"))  # at most 3 (swarm rule 5)
# value rules consult their model only while our side holds at least this share of the touch:
# 98.6% (B1 model) and 95% (B2 model) of the out-of-fold states with a predicted saving above
# 0.05 tick are there (runs/qh/value.log), and it halves the model calls
PRE_IMB = 0.5


def base_policies(root: str, world: str, lots: int) -> dict[str, Policy]:
    b0 = dataclasses.replace(rule("B0", root, world), timer=True)
    b1 = dataclasses.replace(rule("B1", root, world), timer=True)
    out = {}
    for d in DEADLINES:
        out[f"B0@{d}"] = dataclasses.replace(b0, name=f"B0@{d}", horizon_s=float(d))
        out[f"B1@{d}"] = dataclasses.replace(b1, name=f"B1@{d}", horizon_s=float(d))
        p2 = b2(root, lots, d, world)
        out[f"B2@{d}"] = dataclasses.replace(p2, name=f"B2@{d}", horizon_s=float(d))
    return out


def order_rows(orders: list[Any], root: str, day: str, arr: str) -> pd.DataFrame:
    rows = []
    for i, o in enumerate(orders):
        done = o.started and o.rem <= 0
        rows.append(
            {
                "oi": i,
                "root": root,
                "day": day,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "lots": o.total,
                "rule": o.policy.name,
                "cost_ticks": (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0)
                if done
                else float("nan"),
                "dur_s": (o.t_done - o.t_arr) / 1e9 if done else float("nan"),
                "cash": o.cash,
                "micro0": o.micro0,
                "timed_out": o.timed_out,
                "n_ioc": o.n_ioc,
                "lots_aggr": o.src.get("aggr", 0),
                "arr": arr,
            }
        )
    return pd.DataFrame(rows)


def log_one(job: tuple[str, str, str]) -> str:
    day, root, folder = job
    if day not in dev_days():
        raise ValueError("development days only")
    t0 = time.time()
    out = Path(folder)
    qh_sim.reset(root, day)
    sizes = [lots_for(root, 1), lots_for(root, 5)]
    pols = {}
    for lots in sizes:  # B1 and B2 are the same policy for 1k and 5k (no clips below 7.5k)
        pols.update(base_policies(root, "RK", lots))
    logged = [pols[f"{r}@{d}"] for r in ("B1", "B2") for d in DEADLINES]
    qh_sim.CTX.log_names = {p.name for p in logged}
    qh_sim.CTX.grid_ns = {p.name: int(qh_sim.GRID_S[int(p.horizon_s)] * 1e9) for p in logged}
    recs = load_day(day, f"{root}.v.0").recs
    orders = qh_sim.run_qh(
        recs,
        TICK[root],
        arrivals(day, root, 2, 2, sizes, 120.0),
        logged,
        latency_ns=1_000_000,
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
    )
    idx = {id(o): i for i, o in enumerate(orders)}
    od = order_rows(orders, root, day, "time")
    od.to_parquet(out / f"{day}_{root}_orders.parquet")
    ctx = qh_sim.CTX
    st = np.array([s[2] for s in ctx.snaps], dtype=np.float64)
    meta = np.array([s[3] for s in ctx.snaps], dtype=np.float64)
    sn = pd.DataFrame(st, columns=list(qh_sim.STATE)).astype("float32")
    sn.insert(0, "oi", np.array([idx[s[0]] for s in ctx.snaps], dtype=np.int32))
    sn.insert(1, "ts", np.array([s[1] for s in ctx.snaps], dtype=np.int64))
    for k, c in enumerate(("rest_px", "own_px", "far_px")):
        sn[c] = meta[:, k].astype(np.int64)
    sn["cash"] = meta[:, 3]
    sn["rem_now"] = meta[:, 4].astype(np.int32)
    sn.to_parquet(out / f"{day}_{root}_snaps.parquet")
    fl = pd.DataFrame(ctx.fills, columns=["oid", "t", "px", "q", "passive"])
    fl.insert(0, "oi", fl.pop("oid").map(idx).astype(np.int32))
    fl.to_parquet(out / f"{day}_{root}_fills.parquet")
    tob = qh_sim.tob_frame()
    np.savez_compressed(out / f"{day}_{root}_tob.npz", tob=tob)
    return f"{day} {root}: {len(orders)} orders, {len(sn)} states, {len(fl)} fills, {len(tob)} tob, {time.time() - t0:.0f} s"


def log(folder: Path, roots: list[str], days: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [
        (d, r, str(folder))
        for d in days
        for r in roots
        if not (folder / f"{d}_{r}_tob.npz").is_file()
    ]
    with ProcessPoolExecutor(WORKERS) as ex:
        for msg in ex.map(log_one, jobs):
            print(msg, flush=True)


def placebo_of(v: str) -> tuple[str, tuple[str, float] | None]:
    """Placebo suffixes: ``d<s>`` = the prediction made s seconds earlier; ``r<rate>`` = fire at
    random with this probability per model call (no information)."""
    if "d" in v[1:]:
        a, b = v.rsplit("d", 1)
        return a, ("delay", float(b))
    if "r" in v[1:]:
        a, b = v.rsplit("r", 1)
        return a, ("rand", float(b))
    return v, None


def parse_variant(v: str) -> tuple[str, float, float]:
    """``Q<base>m<margin in hundredths of a tick>g<gate s>``, e.g. Q2m10g0 = B2 + the model of the
    B2 continuation, cross when the predicted saving exceeds 0.10 tick, at any time left."""
    base, rest = v[1], v[2:]
    m, g = rest.removeprefix("m").split("g")
    return f"B{base}", int(m) / 100.0, float(g)


def model_fn(base: str, day: str, prefix: str = "V") -> Any:
    import lightgbm as lgb

    k = dev_days().index(day) % 6
    sub = qh_sim.MODEL_SET  # "models" (six folds) or "models_fwd" (forward, 1-day purge)
    if sub == "models_fwd":
        k = dev_days().index(day)
    path = REPO / "runs" / "qh" / sub / f"{prefix}{base}_f{k}.txt"
    b = lgb.Booster(model_file=str(path))

    def f(row: list[float]) -> float:
        return float(b.predict(np.array([row]), num_threads=1)[0])

    return f


Job = tuple[str, str, str, str, tuple[str, ...], tuple[float, ...], bool, float, str]


def replay_one(job: Job) -> str:
    day, root, arr, world, variants, sizes_k, with_b0, rate, folder = job
    if day not in dev_days():
        raise ValueError("development days only")
    t0 = time.time()
    Path(folder).mkdir(parents=True, exist_ok=True)
    qh_sim.reset(root, day)
    qh_sim.CTX.pre_imb = PRE_IMB
    qh_sim.CTX.lazy_ns = int(float(os.environ.get("QH_LAZY_MS", "0")) * 1e6)
    sizes = [lots_for(root, s) for s in sizes_k]
    if max(sizes_k) > 7.5:
        raise ValueError("sizes up to 5k: B1 and B2 are then one policy for every size")
    bases: dict[str, dict[str, Policy]] = {}

    def world_base(w: str) -> dict[str, Policy]:
        if w not in bases:
            if w == "PR":  # prints only: the strict world of large_cap_dev.py
                bases[w] = {
                    k: dataclasses.replace(p, **STRICT, **NOX)  # type: ignore[arg-type]
                    for k, p in base_policies(root, "full", sizes[0]).items()
                }
            else:
                bases[w] = base_policies(root, w, sizes[0])
        return bases[w]

    base = world_base(world)
    pols: list[Policy] = []
    models = {}
    keep = os.environ.get("QH_BASES", "B1,B2").split(",")
    for d in DEADLINES:
        if with_b0:
            pols.append(base[f"B0@{d}"])
        pols += [base[f"{b}@{d}"] for b in keep if b]
        for v0 in variants:
            name = f"{v0}@{d}"
            v, w = (v0.split("~") + [world])[:2]
            if w != world:
                base = world_base(w)
            if v in ("B0", "B1", "B2"):
                pols.append(dataclasses.replace(base[f"{v}@{d}"], name=name))
                base = world_base(world)
                continue
            if v.startswith("F"):  # F<cut in %>g<gate s>: the fill-probability clock on B1
                c, g = v[1:].split("g")
                if "PS" not in models:
                    models["PS"] = model_fn("PS", day, prefix="")
                pols.append(dataclasses.replace(base[f"B1@{d}"], name=name))
                theta = base[f"B0@{d}"].theta
                qh_sim.CTX.qf[name] = (models["PS"], int(c) / 100.0, theta, float(g))
                base = world_base(world)
                continue
            core, pl = placebo_of(v)
            b, margin, gate = parse_variant(core)
            if b not in models:
                models[b] = model_fn(b, day)
            pols.append(dataclasses.replace(base[f"{b}@{d}"], name=name))
            qh_sim.CTX.qh[name] = (models[b], margin, gate)
            if pl is not None:
                qh_sim.CTX.placebo[name] = pl
            base = world_base(world)
    recs = load_day(day, f"{root}.v.0").recs
    arrs = (
        arrivals(day, root, 2, 2, sizes, 120.0)
        if arr == "time"
        else arrivals_on_ticks(day, root, arr, rate, sizes)
    )
    orders = qh_sim.run_qh(
        recs,
        TICK[root],
        arrs,
        pols,
        latency_ns=int(os.environ.get("QH_LAT_US", "1000")) * 1000,
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
        coalesce=os.environ.get("QH_COALESCE", "0") == "1",
    )
    od = order_rows(orders, root, day, arr)
    od["world"] = world
    idx = {id(o): i for i, o in enumerate(orders)}
    lg = qh_sim.CTX.decide_log
    if lg:
        qx = pd.DataFrame([r[3] for r in lg], columns=list(qh_sim.STATE)).astype("float32")
        qx.insert(0, "oi", [idx[r[0]] for r in lg])
        qx.insert(1, "ts", [r[1] for r in lg])
        qx.insert(2, "edge", [r[2] for r in lg])
        qx.insert(3, "rule", [orders[idx[r[0]]].policy.name for r in lg])
        qx.insert(4, "day", day)
        qx.insert(5, "sym", root)
        (Path(folder) / "qx").mkdir(exist_ok=True)
        qx.to_parquet(Path(folder) / "qx" / f"{day}_{root}.parquet")
    calls = pd.DataFrame(
        {
            "rule": list(pols_names := [p.name for p in pols]),
            "calls": [qh_sim.CTX.n_calls.get(n, 0) for n in pols_names],
            "crosses": [qh_sim.CTX.n_cross.get(n, 0) for n in pols_names],
        }
    )
    calls.insert(0, "day", day)
    calls.insert(1, "sym", root)
    (Path(folder) / "calls").mkdir(exist_ok=True)
    calls.to_csv(Path(folder) / "calls" / f"{day}_{root}.csv", index=False)
    od.to_parquet(Path(folder) / f"{day}_{root}.parquet")
    crosses = sum(qh_sim.CTX.n_cross.values())
    return (
        f"{day} {root} {arr} {world}: {len(orders)} orders, {qh_sim.CTX.n_pred:,} model calls, "
        f"{crosses} model crosses, {time.time() - t0:.0f} s"
    )


def replay(
    folder: Path,
    arr: str,
    world: str,
    days: list[str],
    variants: tuple[str, ...],
    sizes_k: tuple[float, ...],
    with_b0: bool,
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    rates = {r: 0.0 for r in ROOTS}
    if arr != "time":  # the playbook's rate over the 17 development days: the same orders
        for r in ROOTS:
            n_slots = len(arrivals(dev_days()[0], r, 2, 2, [1], 120.0)) // 2
            rates[r] = keep_rate(dev_days(), r, arr, n_slots)
    jobs: list[Job] = [
        (d, r, arr, world, variants, sizes_k, with_b0, rates[r], str(folder))
        for d in days
        for r in ROOTS
        if not (folder / f"{d}_{r}.parquet").is_file()
    ]
    with ProcessPoolExecutor(WORKERS) as ex:
        for msg in ex.map(replay_one, jobs):
            print(msg, flush=True)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    cmd, folder = argv[1], Path(argv[2])
    if cmd == "log":
        roots = argv[3].split(",") if len(argv) > 3 else list(ROOTS)
        days = argv[4].split(",") if len(argv) > 4 else dev_days()
        if not set(days) <= set(dev_days()):
            raise SystemExit("development days only")
        log(folder, roots, days)
        return 0
    if cmd == "replay":
        arr, world, which, variants = argv[3], argv[4], argv[5], tuple(argv[6].split(","))
        sizes = tuple(float(x) for x in argv[7].split(",")) if len(argv) > 7 else (1.0, 5.0)
        with_b0 = (argv[8] != "0") if len(argv) > 8 else True
        days = (
            list(SCREEN)
            if which == "screen"
            else dev_days()
            if which == "all"
            else which.split(",")
        )
        if not set(days) <= set(dev_days()):
            raise SystemExit("development days only")
        replay(folder, arr, world, days, variants, sizes, with_b0)
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
