"""Stage E of the adv study: the economic test of the order-book models in the frozen replay.

The same orders as ``scripts/playbook.py`` ``one`` (exchange clock, 1 ms, timer on, exact
wake-ups, aggressor fill records skipped; arrivals on the clock every 2 minutes, or on mid
changes with ``ticks.keep_rate``) replay:

- B0, B1, B2 (``ustexec.rules``) at 30 s, 60 s, 2, 5 and 30 minutes allowed;
- ``B1|<target>><c>``: B1 that crosses when the model's probability for its side is >= c (the
  spec's ``race_q=c, race_mode="or"`` on B1);
- ``B2|<target>><c>``: B2 (time-left crossing) plus the same model cross;
- ``B0&<target>><c>``: B0 whose imbalance cross is taken only when the model also fires
  (``race_mode="and"``).

How the model reaches the replay. ``sim.run`` takes one ``race_prob`` pair per run, and B2's
``cross_stages`` return before the ``race_q`` check (``Sim._cross_now``), so B2 + model cannot go
through the shared hook. This script therefore passes the EVENT NUMBER as ``race_prob`` and wraps
``Sim._cross_now`` in this process only (no shared file is edited): for a policy whose name
carries ``|`` or ``&`` it reads that target's probability of the current event and applies
exactly the shared hook's logic ("or": cross when the model fires, else the rule's own trigger;
"and": the rule's own trigger and the model). Every other policy is untouched (its race_q is 0).
``check`` shows that B1 + model gives identical orders through the shared hook and through the
wrapper. The same change as a simulator patch: runs/adv/sim.patch.

  run   <folder> <size_k> <world> <arr> <grid> <day,...>   grid = target:c1/c2/...;target:...
  check <day> <root>                                       wrapper == shared hook (B1 + model)
  alone <cell> <rule,...> <size_k> <world> <grid> <day,...> each rule replayed alone (clock
                                                           arrivals) against the multi-policy cell
  table <folder>/<file>.parquet [<file> ...]               costs, differences, nested choice of c,
                                                           hindsight ceiling
"""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from patience import NOX, STRICT
from playbook import boot
from replay_b0 import arrivals
from ticks import arrivals_on_ticks, keep_rate

from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import TICK, b2, rule
from ustexec.sim import Policy, Sim, run

ADV = REPO / "runs" / "adv"
ROOTS = ("ZN", "ZF", "ZB", "UB")
ALLOWED = (30, 60, 120, 300, 1800)
KEY = ["root", "day", "t_arr", "is_buy"]
PROB: dict[str, tuple[np.ndarray, np.ndarray]] = {}
_orig_cross_now = Sim._cross_now


@cache
def parse(name: str) -> tuple[str, str, float] | None:
    """(mode, target, c) of a model policy name, None for any other policy."""
    m = re.match(r"^B[012]([|&])([a-z0-9]+)>([0-9.]+)@", name)
    if m is None:
        return None
    return ("or" if m.group(1) == "|" else "and"), m.group(2), float(m.group(3))


def _cross_now_adv(self: Sim, o, ts: int, imb: float, far_q: int, far_px: int, own_px: int) -> bool:  # type: ignore[no-untyped-def]
    spec = parse(o.policy.name)
    if spec is None:
        return bool(_orig_cross_now(self, o, ts, imb, far_q, far_px, own_px))
    mode, target, c = spec
    if o.rest_px and ((o.rest_px >= far_px) if o.is_buy else (o.rest_px <= far_px)):
        return False  # already resting at (or through) the far price (as the shared code)
    ev = int(self.race_now[0])
    pb, pa = PROB[target]
    fires = bool((pb[ev] if o.is_buy else pa[ev]) >= c)
    if mode == "or":
        return fires or bool(_orig_cross_now(self, o, ts, imb, far_q, far_px, own_px))
    return fires and bool(_orig_cross_now(self, o, ts, imb, far_q, far_px, own_px))


Sim._cross_now = _cross_now_adv  # type: ignore[method-assign]


def parse_grid(s: str) -> dict[str, list[float]]:
    out = {}
    for part in s.split(";"):
        if part:
            t, cs = part.split(":")
            out[t] = [float(c) for c in cs.split("/")]
    return out


def policies(
    root: str,
    world: str,
    size_k: float,
    grid: dict[str, list[float]],
    allowed: tuple[int, ...] = ALLOWED,
    refs: bool = True,
    b1d: tuple[int, ...] = ALLOWED,
    b0d: tuple[int, ...] = ALLOWED,
    md: tuple[int, ...] = ALLOWED,
) -> list[Policy]:
    """World PR = prints only (playbook.py: the full world with STRICT and NOX)."""
    kw: dict[str, Any] = {**STRICT, **NOX} if world == "PR" else {}
    bw = "full" if world == "PR" else world
    b0 = dataclasses.replace(rule("B0", root, bw), timer=True, **kw)
    b1 = dataclasses.replace(rule("B1", root, bw), timer=True, **kw)
    lots = lots_for(root, size_k)
    out: list[Policy] = []

    def add(base: Policy, name: str, d: int) -> None:
        out.append(dataclasses.replace(base, name=f"{name}@{d}", horizon_s=float(d)))

    for d in allowed:
        rb2 = dataclasses.replace(b2(root, lots, d, bw), **kw)
        add(b0, "B0", d)
        add(b1, "B1", d)
        add(rb2, "B2", d)
        if d not in md:
            continue
        for t, cs in grid.items():
            # placebos and Codex's streams on B1 and B2 only, except the delayed copies of a5 (the
            # lead of B0 filtered by a5 at 5k): on B0 too
            placebo = t.endswith(("d1", "d5", "rnd")) or t.startswith("cx")
            modes = "120" if t in ("a5d1", "a5d5") or not placebo else "12"
            for c in cs:
                if "1" in modes and refs and d in b1d:
                    add(b1, f"B1|{t}>{c:g}", d)
                add(rb2, f"B2|{t}>{c:g}", d)
                if "0" in modes and refs and d in b0d:
                    add(b0, f"B0&{t}>{c:g}", d)
    return out


Job = tuple[str, str, float, str, str, float, str, str]
PLACEBO = re.compile(r"^(.*?)(d1|d5|rnd)$")
# Codex (GPT-6.3 Astra) cross-fitted LightGBM probability files of the swarm (targets "cx<target>")
CODEX = Path(
    "/private/tmp/claude-501/s/031219539900/scratchpad/swarm_codex/runs/codex_seq/probs_tree"
)


def signal(day: str, root: str, t: str, ev_ts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """One probability pair per exchange event. Placebos of a target T: Td1 / Td5 = T's value as
    it stood 1 s / 5 s earlier (the last event with a receive time <= t - delay); Trnd = T's own
    values shuffled in time among the events at which T was evaluated (same values, hence the same
    firing rate at every threshold, at random moments), held between evaluations as T is."""
    m = PLACEBO.match(t)
    base = m.group(1) if m else t
    if base.startswith("cx"):  # Codex's LightGBM streams (swarm), same layout and alignment
        z = np.load(CODEX / f"{day}_{root}_{base[2:]}.npz")
    else:
        z = np.load(ADV / "probs" / f"{day}_{root}_{base}.npz")
    pb, pa = z["p_bid"], z["p_ask"]
    if len(pb) != len(ev_ts):
        raise ValueError(f"{day} {root} {base}: probability file does not match the events")
    if m is None:
        return pb, pa
    kind = m.group(2)
    if kind in ("d1", "d5"):
        lag = (1 if kind == "d1" else 5) * 1_000_000_000
        j = np.searchsorted(ev_ts, ev_ts - lag, side="right") - 1
        ok = j >= 0
        j = np.maximum(j, 0)
        return np.where(ok, pb[j], 0).astype(np.float32), np.where(ok, pa[j], 0).astype(np.float32)
    # rnd: the same series shifted circularly by one hour inside the part of the day where it is
    # live: the same values, the same bursts and about the same firing per order, at moments that
    # have nothing to do with the market (an earlier version shuffled single values in time,
    # which fired on a quarter of all orders and is kept in the clock finals as "rnd")
    live = np.flatnonzero((pb > 0) | (pa > 0))
    lo_t, hi_t = ev_ts[live[0]], ev_ts[live[-1]]
    span = hi_t - lo_t
    src_t = ev_ts - 3600 * 1_000_000_000
    src_t = np.where(src_t < lo_t, src_t + span, src_t)
    j = np.clip(np.searchsorted(ev_ts, src_t, side="right") - 1, 0, len(ev_ts) - 1)
    inside = (ev_ts >= lo_t) & (ev_ts <= hi_t)
    out = [np.where(inside, p[j], 0).astype(np.float32) for p in (pb, pa)]
    return out[0], out[1]


def one(job: Job) -> pd.DataFrame:
    day, root, size_k, world, arr, rate, grid_s, opts = job
    if day not in dev_days():
        raise ValueError("development days only")
    grid = parse_grid(grid_s)
    opt = dict(o.split("=") for o in opts.split(",") if o)
    recs = load_day(day, f"{root}.v.0").recs
    last = (recs["flags"] & 128).astype(bool)
    n_ev = int(last.sum())
    ev_ts = recs["ts_recv"][last].astype(np.int64)
    PROB.clear()
    for t in grid:
        PROB[t] = signal(day, root, t, ev_ts)
    evn = np.arange(n_ev, dtype=np.float64)
    lots = lots_for(root, size_k)

    def ds(key: str) -> tuple[int, ...]:
        return tuple(int(x) for x in opt.get(key, "").split("/") if x) or ALLOWED

    pols = policies(
        root,
        world,
        size_k,
        grid,
        ds("allowed"),
        refs=opt.get("refs", "1") == "1",
        b1d=ds("b1d"),
        b0d=ds("b0d"),
        md=ds("md"),
    )
    if opt.get("ntj") == "1":
        pols = [dataclasses.replace(p, no_take_join=True) for p in pols]
    if "only" in opt:
        pols = [p for p in pols if p.name == opt["only"]]
    orders = run(
        recs,
        TICK[root],
        arrivals(day, root, 2, 2, [lots], 120.0)
        if arr == "time"
        else arrivals_on_ticks(day, root, arr, rate, [lots]),
        pols,
        latency_ns=int(opt.get("lat_us", "1000")) * 1000,
        race_prob=(evn, evn),
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
        coalesce=opt.get("coal") == "1",
    )
    rows = [
        {
            "root": root,
            "day": day,
            "t_arr": o.t_arr,
            "is_buy": o.is_buy,
            "rule": o.policy.name,
            "cost_ticks": (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0)
            if o.started and o.rem <= 0
            else float("nan"),
            "dur_s": (o.t_done - o.t_arr) / 1e9 if o.started and o.rem <= 0 else float("nan"),
            "n_ioc": o.n_ioc,
            "lots_aggr": o.src.get("aggr", 0),
            "lots": o.total,
        }
        for o in orders
    ]
    return pd.DataFrame(rows)


def replay(
    folder: Path, size_k: float, world: str, arr: str, grid_s: str, days: list[str], opts: str = ""
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    rates = {r: 0.0 for r in ROOTS}
    if arr != "time":
        for r in ROOTS:
            n_slots = len(arrivals(days[0], r, 2, 2, [1], 120.0)) // 2
            rates[r] = keep_rate(days, r, arr, n_slots)
    jobs: list[Job] = [
        (d, r, size_k, world, arr, rates[r], grid_s, opts) for d in days for r in ROOTS
    ]
    parts = []
    t0 = time.time()
    with ProcessPoolExecutor(int(os.environ.get("ADV_WORKERS", "3"))) as ex:
        for job, res in zip(jobs, ex.map(one, jobs), strict=True):
            parts.append(res)
            print(job[0], job[1], len(res), "rows", f"{time.time() - t0:.0f}s", flush=True)
    out = pd.concat(parts, ignore_index=True)
    out["rule"] = out["rule"].astype("category")
    tag = f"{world}_{size_k:g}k_{arr}_{len(days)}d" + (
        "_" + opts.replace(",", "_").replace("=", "").replace("/", "-") if opts else ""
    )
    path = folder / f"adv_{tag}.parquet"
    out.to_parquet(path)
    return path


def check(day: str, root: str) -> None:
    """B1 + model through the shared hook (race_q, race_mode="or") and through the wrapper."""
    t, c = "run2", 0.3
    z = np.load(ADV / "probs" / f"{day}_{root}_{t}.npz")
    recs = load_day(day, f"{root}.v.0").recs
    lots = lots_for(root, 1)
    b1 = dataclasses.replace(rule("B1", root, "RK"), timer=True, horizon_s=300.0)
    kw: dict[str, Any] = {
        "latency_ns": 1_000_000,
        "ts_event": load_event_ts(day, f"{root}.v.0"),
        "wake_exact": True,
        "skip_aggr_fills": True,
    }
    arr = arrivals(day, root, 2, 2, [lots], 120.0)
    hook = run(
        recs,
        TICK[root],
        arr,
        [dataclasses.replace(b1, name="hook@300", race_q=c, race_mode="or")],
        race_prob=(z["p_bid"].astype(np.float64), z["p_ask"].astype(np.float64)),
        **kw,
    )
    PROB.clear()
    PROB[t] = (z["p_bid"], z["p_ask"])
    n_ev = len(z["p_bid"])
    evn = np.arange(n_ev, dtype=np.float64)
    wrap = run(
        recs,
        TICK[root],
        arr,
        [dataclasses.replace(b1, name=f"B1|{t}>{c:g}@300")],
        race_prob=(evn, evn),
        **kw,
    )
    a = np.array([o.cash / o.total - o.micro0 for o in hook])
    b = np.array([o.cash / o.total - o.micro0 for o in wrap])
    ioc_a = sum(o.n_ioc for o in hook)
    ioc_b = sum(o.n_ioc for o in wrap)
    print(
        f"{day} {root}: {len(a)} orders, max |diff| {np.abs(a - b).max():.2e}, IOCs {ioc_a} vs {ioc_b}"
    )


def fold_map() -> dict[str, int]:
    days = sorted(dev_days())
    sizes = [3, 3, 3, 3, 3, 2]
    out, i = {}, 0
    for f, n in enumerate(sizes):
        for d in days[i : i + n]:
            out[d] = f
        i += n
    return out


def wide(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path, columns=[*KEY, "rule", "cost_ticks"])
    w = df.pivot(index=KEY, columns="rule", values="cost_ticks")
    w.columns = w.columns.astype(str)
    n = len(w)
    w = w.dropna()
    if len(w) < 0.999 * n:
        raise ValueError(f"{path.name}: {n - len(w)} of {n} orders incomplete")
    return w


def fmt(x: pd.Series) -> str:
    lo, hi = boot(x)
    return f"{x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]"


def nested(w: pd.DataFrame, cols: list[str], forward: bool) -> pd.Series:
    """Per-order costs of the family ``cols`` (one rule per threshold c) with c chosen on other
    days only. Cross-fitted: for each block of consecutive days (the model folds), c minimises the
    mean cost on the other blocks' days. Forward: c minimises it on the blocks BEFORE, leaving out
    the last day before the block (a one-day purge); the first block is not scored (nan)."""
    day = w.index.get_level_values("day")
    fm = fold_map()
    fo = day.map(fm).to_numpy()
    days_sorted = sorted(fm)
    sel = pd.Series(np.nan, index=w.index)
    for f in np.unique(fo):
        te = fo == f
        if forward:
            first = min(d for d in days_sorted if fm[d] == f)
            purge = (
                days_sorted[days_sorted.index(first) - 1] if days_sorted.index(first) > 0 else None
            )
            tr = (fo < f) & (day != purge)
            if not tr.any():
                continue
        else:
            tr = fo != f
        best = min(cols, key=lambda c: w[c].to_numpy()[tr].mean())
        sel[te] = w[best].to_numpy()[te]
    return sel


def table(paths: list[Path]) -> None:
    trials: list[dict[str, object]] = []
    paired: list[pd.DataFrame] = []
    for path in paths:
        w = wide(path)
        cell = path.stem.removeprefix("adv_")
        print(f"== {path.name}: {len(w)} orders, {w.index.get_level_values('day').nunique()} days")
        rows = []
        for d in ALLOWED:
            if f"B2@{d}" not in w:
                continue
            ref = {k: w[f"{k}@{d}"] for k in ("B0", "B1", "B2")}
            print(
                f"-- {d} s: B0 {ref['B0'].mean():.4f}  B1 {ref['B1'].mean():.4f}  B2 {ref['B2'].mean():.4f}"
                f"   B2-B0 {fmt(ref['B2'] - ref['B0'])}   B1-B0 {fmt(ref['B1'] - ref['B0'])}"
            )
            for nm, ce, base in (
                ("min(B0,B1)", np.minimum(ref["B0"], ref["B1"]), "B1"),
                ("min(B0,B2)", np.minimum(ref["B0"], ref["B2"]), "B2"),
            ):
                print(
                    f"   hindsight {nm} - {base} {fmt(ce - ref[base])}   - B0 {fmt(ce - ref['B0'])}"
                )
                rows.append(
                    {
                        "cell": cell,
                        "allowed": d,
                        "rule": f"hindsight {nm}",
                        "cost": ce.mean(),
                        "minus_B2": (ce - ref["B2"]).mean(),
                        "minus_B0": (ce - ref["B0"]).mean(),
                    }
                )
            fams: dict[tuple[str, str], list[str]] = {}
            for col in w.columns:
                sp = parse(col)
                if sp is not None and col.endswith(f"@{d}"):
                    fams.setdefault((col[:2], sp[1]), []).append(col)
            for (base, t), cols in sorted(fams.items()):
                cols = sorted(cols, key=lambda c: parse(c)[2])  # type: ignore[index]
                cand = {c: w[c] for c in cols}
                cand[f"{base}{'&' if base == 'B0' else '|'}{t}>nested@{d}"] = nested(w, cols, False)
                cand[f"{base}{'&' if base == 'B0' else '|'}{t}>forward@{d}"] = nested(w, cols, True)
                for name, x in cand.items():
                    ok = x.notna()
                    xs = x[ok]
                    r = {k: ref[k][ok] for k in ref}
                    ndiff = int((np.abs(xs - r[base]) > 1e-9).sum())
                    worse2 = float((xs >= 2.0).mean())
                    line = {
                        "cell": cell,
                        "allowed": d,
                        "rule": name,
                        "cost": xs.mean(),
                        "minus_B2": (xs - r["B2"]).mean(),
                        "minus_B0": (xs - r["B0"]).mean(),
                        "minus_B1": (xs - r["B1"]).mean(),
                        "n_orders_differ_from_base": ndiff,
                        "share_2ticks_worse": worse2,
                        "base_share_2ticks_worse": float((r[base] >= 2.0).mean()),
                    }
                    for rt in ROOTS:
                        sel = xs.index.get_level_values("root") == rt
                        line[f"minus_B2_{rt}"] = float((xs - r["B2"])[sel].mean())
                    rows.append(line)
                    lo2, hi2 = boot(xs - r["B2"])
                    lo0, hi0 = boot(xs - r["B0"])
                    if ">nested" in name or ">forward" in name:
                        print(
                            f"   >> {name:<26} cost {xs.mean():.4f}  -B2 {fmt(xs - r['B2'])}  -B0 {fmt(xs - r['B0'])}"
                            f"  -{base} {fmt(xs - r[base])}  differ {ndiff}"
                        )
                    else:
                        print(
                            f"   {name:<26} cost {xs.mean():.4f}  -B2 {(xs - r['B2']).mean():+.4f}  "
                            f"-B0 {(xs - r['B0']).mean():+.4f}  -{base} {(xs - r[base]).mean():+.4f}  differ {ndiff}"
                        )
                    byday = pd.DataFrame(
                        {
                            "minus_B2": (xs - r["B2"]).groupby(level="day").mean(),
                            "minus_B0": (xs - r["B0"]).groupby(level="day").mean(),
                            "minus_B1": (xs - r["B1"]).groupby(level="day").mean(),
                        }
                    )
                    paired.append(byday.reset_index().assign(cell=cell, rule=name))
                    for m, lo, hi, v in (
                        ("minus_B2", lo2, hi2, (xs - r["B2"]).mean()),
                        ("minus_B0", lo0, hi0, (xs - r["B0"]).mean()),
                    ):
                        trials.append(
                            {
                                "date": "2026-12-14",
                                "id": f"EXEC-ADV-{cell}-{name}",
                                "contract": "ZN,ZF,ZB,UB",
                                "window": "dev",
                                "model_or_policy": name,
                                "metric": m,
                                "value": round(float(v), 5),
                                "notes": f"cell {cell}; 95% day interval [{lo:+.4f}, {hi:+.4f}]; "
                                f"days {xs.index.get_level_values('day').nunique()}; per-day "
                                f"paired differences in runs/adv/paired_days.csv",
                            }
                        )
        pd.DataFrame(rows).to_csv(path.with_suffix(".table.csv"), index=False)
    if paired:
        pdays = pd.concat(paired, ignore_index=True)
        old = ADV / "paired_days.csv"
        if old.is_file():
            prev = pd.read_csv(old)
            prev = prev[~prev["cell"].isin(pdays["cell"].unique())]
            pdays = pd.concat([prev, pdays], ignore_index=True)
        pdays.to_csv(old, index=False)
        tr = pd.DataFrame(trials)
        tf = ADV / "trials.csv"
        if tf.is_file():
            prev = pd.read_csv(tf)
            prev = prev[~prev["id"].isin(tr["id"])]
            tr = pd.concat([prev, tr], ignore_index=True)
        tr.to_csv(tf, index=False)


def main(argv: list[str]) -> int:
    cmd = argv[0]
    if cmd == "run":
        folder, size_k, world, arr, grid_s, days = argv[1:7]
        opts = argv[7] if len(argv) > 7 else ""
        p = replay(Path(folder), float(size_k), world, arr, grid_s, days.split(","), opts)
        print(p)
        return 0
    if cmd == "check":
        check(argv[1], argv[2])
        return 0
    if cmd == "alone":
        # alone <cell parquet> <rule> <size_k> <world> <grid> <day,...>: the rule replayed alone
        # (clock arrivals) against its value in the multi-policy cell
        path, names, size_k, world, grid_s, days = argv[1:7]
        cell = wide(Path(path))
        jobs = [
            (d, r, float(size_k), world, "time", 0.0, grid_s, f"only={n}")
            for n in names.split(",")
            for d in days.split(",")
            for r in ROOTS
        ]
        with ProcessPoolExecutor(int(os.environ.get("ADV_WORKERS", "3"))) as ex:
            for job, res in zip(jobs, ex.map(one, jobs), strict=True):
                name = job[7].removeprefix("only=")
                a = res.set_index(KEY)["cost_ticks"]
                b = cell[name].reindex(a.index)
                print(
                    job[0],
                    job[1],
                    name,
                    f"{len(a)} orders, max |alone - multi| {np.nanmax(np.abs(a - b)):.2e},"
                    f" mean diff {np.nanmean(a - b):+.2e}",
                    flush=True,
                )
        return 0
    if cmd == "table":
        table([Path(p) for p in argv[1:]])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
