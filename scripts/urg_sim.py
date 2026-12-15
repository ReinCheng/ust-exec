"""urg: an execution rule told WHEN to be urgent by a causal direction forecast (development days).

The rule (``URG``) starts from B2 (``ustexec.rules.b2``) and adds one switch. At arrival and then
every ``EVERY_S`` seconds it reads the predicted mid drift over the order's remaining time,
D(L) = linear interpolation of the cross-fitted forecasts for 10, 30, 60 and 300 s (0 at 0 s,
the 300 s value beyond 300 s), signed so that positive = against the order (up for a buy).

- D >= c (urgent): mode ``imb`` crosses whenever the order-book imbalance reaches B0's threshold
  (B0's cross, switched on); mode ``now`` crosses at once (an IOC at the far touch, as B0's cross;
  what is left re-joins and crosses again while the state is urgent).
- D <= -cf (in favour) and the base is B0 (B2 of a large order with 45 s to 5 minutes is B0):
  B0's imbalance cross is switched off (``fav``).
- otherwise: B2 as it is (its crossing by time left near the deadline is unchanged).

The state is held until the next evaluation. Forecasts exist from 08:00 to 15:09:30 New York (the
top-of-book cache ends at 15:10): later, the state is neutral and the rule is B2.

``ORA`` is the same rule with a perfect direction forecast (LOOK-AHEAD, diagnostic only): the
realised mid change over the remaining time (truncated at 15:10). ``ORAr{rho}`` adds noise so that
the forecast's correlation with the realised change is rho, and shrinks it by rho^2 (a calibrated
noisy forecast); the noise is fixed within 30 s blocks of each order.

Implementation: a subclass of ``ustexec.sim.Sim`` that overrides ``_cross_now`` (the switch) and
``step`` (each policy is replayed only on orders of its own size), installed in ``ustexec.sim``
for the replay of this process only. ``src/ustexec/sim.py`` is not edited.

Usage:
  urg_sim.py run <out folder> <days: screen|all|d1,d2> <family> [world=RK] [arr=time|move]
"""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_b0 import arrivals
from ticks import arrivals_on_ticks, keep_rate

import ustexec.sim as S
from ustexec.lifetime import dev_days, lots_for
from ustexec.mbo import REPO, load_day, load_event_ts
from ustexec.rules import TICK, b2, desk_b0, rule
from ustexec.sim import Policy, Sim, VOrder

ROOTS = ("ZN", "ZF", "ZB", "UB")
SCREEN_DAYS = ("20261029", "20261103", "20261106", "20261111", "20261116", "20261119")
H_S = np.array([0.0, 10.0, 30.0, 60.0, 300.0])
EVERY_S = 2.0
STEP_NS = 500_000_000
SOURCES = ("same", "through", "crossadd", "resid", "prorata", "aggr", "bookout")


@dataclass(frozen=True)
class Spec:
    src: str  # "lgb" (purged cross-fit), "lgbf" (forward folds), "ridge", "ora", "orar"
    mode: str  # "imb" or "now"
    c: float  # urgent when the adverse drift >= c ticks
    cf: float = -1.0  # in favour when the adverse drift <= -cf (< 0: off)
    lots: int = 0
    cap_s: float = 1e9  # the drift is read over min(time left, cap_s)
    delay_s: float = 0.0  # PLACEBO: the forecast of delay_s seconds earlier
    shift_s: float = 0.0  # PLACEBO: the forecast of shift_s seconds later, circular in the day
    rho: float = 1.0  # noisy oracle: correlation with the realised change


SPECS: dict[str, Spec] = {}
LOTS: dict[str, int] = {}  # policy name -> the order size it is replayed on
UCNT: dict[int, list[int]] = {}  # id(order) -> evaluations in favour, neutral, urgent
PRED_DIRS = {"lgb": "pred_purge", "ridge": "pred_purge", "lgbf": "pred_fwd"}


class Ctx:
    """Forecasts and the realised mid of the day being replayed (one per process)."""

    grid_t: np.ndarray
    pred: dict[str, np.ndarray]
    mid_ts: np.ndarray
    mid: np.ndarray
    sd_l: np.ndarray
    sd_y: np.ndarray
    theta: float
    day: str


CTX = Ctx()


def load_ctx(day: str, root: str) -> None:
    CTX.pred = {}
    for src, sub in PRED_DIRS.items():
        folder = Path(os.environ.get("URG_PRED_DIR", str(REPO / "runs/urg" / sub)))
        path = folder / f"{root}.parquet"
        if not path.exists():
            continue
        p = pd.read_parquet(path)
        p = p[p["day"] == day]
        CTX.grid_t = p["t"].to_numpy(np.int64)
        m = src.removesuffix("f")
        CTX.pred[src] = np.column_stack(
            [p[f"{m}{h}"].to_numpy(np.float64) for h in (10, 30, 60, 300)]
        )
    with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
        ts = f[f"{root}_v_0_ts"].astype(np.int64)
        bb, ba = f[f"{root}_v_0_bb"].astype(np.int64), f[f"{root}_v_0_ba"].astype(np.int64)
    ok = (bb > 0) & (ba > bb)
    idx = np.maximum.accumulate(np.where(ok, np.arange(len(ok)), 0))
    CTX.mid_ts, CTX.mid = ts, (bb[idx] + ba[idx]) / (2 * TICK[root])
    # spread of the realised change by horizon (for the noisy oracle), on a 1 s grid
    t1 = CTX.grid_t[::2]
    i0 = np.searchsorted(ts, t1, "right") - 1
    CTX.sd_l = np.array([10.0, 30.0, 60.0, 300.0, 900.0, 1800.0])
    sds = []
    for h in CTX.sd_l:
        i1 = np.searchsorted(ts, t1 + int(h * 1e9), "right") - 1
        ok2 = t1 + int(h * 1e9) <= ts[-1]
        sds.append(float(np.std(CTX.mid[i1[ok2]] - CTX.mid[i0[ok2]])) if ok2.any() else 1.0)
    CTX.sd_y = np.array(sds)
    CTX.theta = desk_b0()[0]
    CTX.day = day


def drift(spec: Spec, o: VOrder, t_mark: int, left_s: float, block: int) -> float:
    """Predicted (or, for the oracles, realised) mid change in ticks over ``left_s`` seconds from
    ``t_mark`` (receive clock), up = positive. NaN when no forecast is in force."""
    t_look = t_mark - int(spec.delay_s * 1e9)
    g = int(np.searchsorted(CTX.grid_t, t_look, "right")) - 1
    if g < 0 or t_mark > CTX.grid_t[-1] + STEP_NS or left_s <= 0:
        return float("nan")
    if spec.src in ("lgb", "lgbf", "ridge"):
        if spec.src not in CTX.pred:
            return float("nan")
        if spec.shift_s:
            g = (g + int(spec.shift_s * 1e9 / STEP_NS)) % len(CTX.grid_t)
        row = CTX.pred[spec.src][g]
        if not np.all(np.isfinite(row)):
            return float("nan")
        return float(np.interp(left_s, H_S, np.r_[0.0, row]))
    i0 = int(np.searchsorted(CTX.mid_ts, t_mark, "right")) - 1
    i1 = int(np.searchsorted(CTX.mid_ts, t_mark + int(left_s * 1e9), "right")) - 1
    true = float(CTX.mid[i1] - CTX.mid[i0])
    if spec.src == "ora":
        return true
    rho = spec.rho
    sd = float(np.interp(left_s, CTX.sd_l, CTX.sd_y))
    seed = (o.t_arr // 1000) ^ (block * 7919) ^ (1 if o.is_buy else 2) ^ int(rho * 1000)
    eps = float(np.random.default_rng(seed & 0xFFFFFFFF).standard_normal())
    noisy = true + sd * np.sqrt(1.0 / rho**2 - 1.0) * eps
    return rho**2 * noisy


class UrgSim(Sim):
    """Sim with the urgency switch (see the module docstring).

    The state is a function of time only: it is computed at the marks t_arr + k * EVERY_S on the
    receive clock (the latest mark at or before the receive time of the event being decided on),
    from the forecast in force at that mark. When ``_decide`` happens to be called (a change of the
    top of the book, or an action of any order of the run) therefore does not change the state."""

    def _urg_state(self, o: VOrder, ts: int, spec: Spec) -> int:
        st = getattr(self, "_ust", None)
        if st is None:
            st = self._ust = {}
        t_recv = self.recv_now or ts
        k = max(0, (t_recv - o.t_arr) // int(EVERY_S * 1e9))
        key = id(o)
        ent = st.get(key)
        if ent is not None and ent[0] == k:
            return int(ent[1])
        mark = o.t_arr + k * int(EVERY_S * 1e9)
        left = min(o.policy.horizon_s - k * EVERY_S, spec.cap_s)
        d = drift(spec, o, mark, left, int(k * EVERY_S // 30))
        adv = d if o.is_buy else -d
        s = 0
        if np.isfinite(adv):
            if adv >= spec.c:
                s = 1
            elif spec.cf >= 0 and adv <= -spec.cf:
                s = -1
        st[key] = (k, s)
        c = UCNT.setdefault(key, [0, 0, 0])
        c[s + 1] += 1
        return s

    def _cross_now(
        self, o: VOrder, ts: int, imb: float, far_q: int, far_px: int, own_px: int
    ) -> bool:
        spec = SPECS.get(o.policy.name)
        if spec is None:
            return Sim._cross_now(self, o, ts, imb, far_q, far_px, own_px)
        if o.rest_px and ((o.rest_px >= far_px) if o.is_buy else (o.rest_px <= far_px)):
            return False
        s = self._urg_state(o, ts, spec)
        if s > 0 and (spec.mode == "now" or imb >= CTX.theta):
            return True
        base = Sim._cross_now(self, o, ts, imb, far_q, far_px, own_px)
        if base and s < 0 and not o.policy.cross_stages:
            return False  # in favour: B0's imbalance cross is switched off
        return base

    def step(self, ts: int, tob_changed: bool) -> None:
        if LOTS:
            self.active = [
                o for o in self.active if o.started or LOTS.get(o.policy.name, o.total) == o.total
            ]
        Sim.step(self, ts, tob_changed)


# ---------------------------------------------------------------------------------------------
SIZES_K = tuple(float(x) for x in os.environ.get("URG_SIZES", "1,10,50").split(","))
ALLOWED_S = tuple(int(x) for x in os.environ.get("URG_ALLOWED", "30,120,300,1800").split(","))
C_IMB = (0.25, 0.5, 1.0)
C_NOW = (0.5, 1.0, 2.0)
ORA_C = (1.0, 2.0, 4.0)
RHOS = (0.1, 0.2, 0.3, 0.5)
TAG_RE = re.compile(
    r"^(?P<src>lgbf|lgb|ridge|orar|ora)(?P<rho>0\.[0-9]+)?(?P<opt>sh|d[0-9]+)?c?(?P<cap>[0-9]+)?$"
)


def spec_from(tag: str, mode: str, c: float, lots: int, fav: bool) -> Spec:
    """A forecast tag: lgb (purged cross-fit), lgbf (forward folds), ridge, ora (look-ahead),
    orar0.3 (noisy look-ahead, rho = 0.3); then sh (placebo: the forecast of one hour later,
    circular in the day) or d1 / d5 (placebo: delayed 1 s / 5 s); then a cap in seconds."""
    m = TAG_RE.match(tag)
    if m is None:
        raise ValueError(tag)
    opt, cap = m["opt"] or "", m["cap"]
    return Spec(
        src=m["src"],
        mode=mode,
        c=c,
        cf=c if fav else -1.0,
        lots=lots,
        cap_s=float(cap) if cap else 1e9,
        delay_s=float(opt[1:]) if opt.startswith("d") else 0.0,
        shift_s=3600.0 if opt == "sh" else 0.0,
        rho=float(m["rho"]) if m["rho"] else 1.0,
    )


def policies(root: str, world: str, family: str) -> list[Policy]:
    out: list[Policy] = []
    SPECS.clear()
    LOTS.clear()

    def add(base: Policy, name: str, lots: int, spec: Spec | None = None, **kw: Any) -> None:
        pol = dataclasses.replace(base, name=name, **kw)
        out.append(pol)
        LOTS[name] = lots
        if spec is not None:
            SPECS[name] = spec

    for size_k in SIZES_K:
        lots = lots_for(root, size_k)
        tag = f"{size_k:g}k"
        for d in ALLOWED_S:
            b0 = dataclasses.replace(rule("B0", root, world), timer=True, horizon_s=float(d))
            b1 = dataclasses.replace(rule("B1", root, world), timer=True, horizon_s=float(d))
            base2 = b2(root, lots, d, world)
            stress = size_k >= 50 and base2.slice_lots > 0
            if family in ("screen", "lscreen", "final"):
                add(b0, f"B0|{tag}|{d}", lots)
                add(b1, f"B1|{tag}|{d}", lots)
            add(base2, f"B2|{tag}|{d}", lots)
            if stress:
                add(base2, f"B2v|{tag}|{d}", lots, conserve=2)
            if family == "lscreen":  # large orders: the imbalance mode, both oracles, noisy oracles
                grid = [("lgb", "imb", c) for c in (0.25, 0.5, 1.0)]
                grid += [("ridge", "imb", c) for c in (0.25, 0.5, 1.0)]
                grid += [("ora", "imb", c) for c in ORA_C]
                grid += [("ora60", "imb", c) for c in (1.0, 2.0)]
                grid += [(f"orar{r}", "imb", c) for r in (0.2, 0.5) for c in (0.25, 0.5, 1.0)]
            elif family == "screen":
                grid = [(src, "imb", c) for src in ("lgb", "lgb60") for c in C_IMB]
                grid += [(src, "now", c) for src in ("lgb", "lgb60") for c in C_NOW]
                grid += [("ora", m, c) for m in ("imb", "now") for c in ORA_C]
            elif family in ("final", "alone"):
                grid = list(FINAL_GRID)
            elif family == "rho":
                grid = [(f"orar{r}", m, c) for r in RHOS for m, c in RHO_MODES]
                grid += [("ora", m, c) for m, c in RHO_MODES]
            else:
                raise ValueError(family)
            fav = base2.theta < 1.0 and not base2.cross_stages  # B2 is B0 here
            for src, mode, c in grid:
                spec = spec_from(src, mode, c, lots, fav)
                name = f"U-{src}-{mode}-{c:g}|{tag}|{d}"
                add(base2, name, lots, spec)
                if stress:
                    add(base2, name.replace("|", "v|", 1), lots, spec, conserve=2)
    return out


FINAL_GRID: list[tuple[str, str, float]] = []
RHO_MODES: list[tuple[str, float]] = []
Job = tuple[str, str, str, str, str, float, int, bool]


def one(job: Job) -> pd.DataFrame:
    day, root, world, family, arr, rate, lat_us, coalesce = job
    if day not in dev_days():
        raise ValueError("development days only")
    t0 = time.time()
    S.Sim = UrgSim  # this process only: run() builds the subclass
    UCNT.clear()
    load_ctx(day, root)
    recs = load_day(day, f"{root}.v.0").recs
    lots = [lots_for(root, k) for k in SIZES_K]
    if arr == "time":
        arrs = arrivals(day, root, 2, 2, lots, 120.0)
    else:
        arrs = arrivals_on_ticks(day, root, arr, rate, lots)
    every = int(os.environ.get("URG_EVERY", "1"))  # keep one arrival instant in ``every``
    if every > 1:
        inst = sorted({a[0] for a in arrs})[::every]
        keep = set(inst)
        arrs = [a for a in arrs if a[0] in keep]
    pols = policies(root, world, family)
    orders = S.run(
        recs,
        TICK[root],
        arrs,
        pols,
        latency_ns=lat_us * 1000,
        ts_event=load_event_ts(day, f"{root}.v.0"),
        wake_exact=True,
        skip_aggr_fills=True,
        coalesce=coalesce,
    )
    rows = []
    for o in orders:
        name = o.policy.name
        if LOTS.get(name, o.total) != o.total:
            continue
        rule_name, tag, d = name.split("|")
        cnt = UCNT.get(id(o), [0, 0, 0])
        rows.append(
            {
                "root": root,
                "day": day,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "rule": rule_name,
                "size": tag,
                "allowed_s": int(d),
                "arr": arr,
                "world": world,
                "lat_us": lat_us,
                "coalesce": coalesce,
                "cost_ticks": (1.0 if o.is_buy else -1.0) * (o.cash / o.total - o.micro0)
                if o.started and o.rem <= 0
                else float("nan"),
                "dur_s": (o.t_done - o.t_arr) / 1e9 if o.started and o.rem <= 0 else float("nan"),
                "n_ioc": o.n_ioc,
                "stopped": o.stopped,
                "timed_out": o.timed_out,
                "n_fav": cnt[0],
                "n_urg": cnt[2],
                "n_eval": sum(cnt),
            }
        )
    df = pd.DataFrame(rows)
    df["rule"] = df["rule"].astype("category")
    msg = f"{day} {root} {arr} {world} {family} lat{lat_us} co{int(coalesce)}"
    print(f"{msg}: {len(df)} rows, {time.time() - t0:.0f} s", flush=True)
    return df


def main(argv: list[str]) -> None:
    if not argv or argv[0] != "run":
        raise SystemExit(__doc__)
    folder = Path(argv[1])
    days = (
        list(SCREEN_DAYS)
        if argv[2] == "screen"
        else dev_days()
        if argv[2] == "all"
        else argv[2].split(",")
    )
    family = argv[3]
    world = argv[4] if len(argv) > 4 else "RK"
    arr = argv[5] if len(argv) > 5 else "time"
    roots = argv[6].split(",") if len(argv) > 6 else list(ROOTS)
    lat_us = int(argv[7]) if len(argv) > 7 else 1000
    coalesce = len(argv) > 8 and argv[8] == "co"
    _init(family)
    folder.mkdir(parents=True, exist_ok=True)
    rates = {r: 0.0 for r in roots}
    if arr != "time":  # as many pairs per contract as the clock gives, over all 17 days
        for r in roots:
            n_slots = len(arrivals(dev_days()[0], r, 2, 2, [1], 120.0)) // 2
            rates[r] = keep_rate(dev_days(), r, arr, n_slots)
    jobs: list[Job] = [
        (d, r, world, family, arr, rates[r], lat_us, coalesce) for d in days for r in roots
    ]
    nproc = int(os.environ.get("URG_NPROC", "3"))
    name = os.environ.get("URG_TAG", "")
    sfx = f"_lat{lat_us}" if lat_us != 1000 else ""
    sfx += "_co" if coalesce else ""
    stem = f"{family}{name}_{world}_{arr}_{argv[2]}{sfx}"
    part_dir = folder / "parts" / stem
    part_dir.mkdir(parents=True, exist_ok=True)
    parts = []
    with ProcessPoolExecutor(nproc, initializer=_init, initargs=(family,)) as ex:
        for job, res in zip(jobs, ex.map(one, jobs), strict=True):
            res.to_parquet(part_dir / f"{job[0]}_{job[1]}.parquet")  # readable while it runs
            parts.append(res)
    out = pd.concat(parts, ignore_index=True)
    out["rule"] = out["rule"].astype(str)
    out.to_parquet(folder / f"{stem}.parquet")


def _init(family: str) -> None:
    """Grids read from files (so that the spawned workers see the same lists)."""
    FINAL_GRID.clear()
    RHO_MODES.clear()
    if family in ("final", "alone"):
        path = Path(os.environ.get("URG_GRID", str(REPO / "runs/urg/final_grid.txt")))
        for line in path.read_text().split():
            src, mode, c = line.split(",")
            FINAL_GRID.append((src, mode, float(c)))
    if family == "rho":
        vals = os.environ.get("URG_RHO_MODES", "now,2,imb,2").split(",")
        RHO_MODES.extend((vals[i], float(vals[i + 1])) for i in range(0, len(vals), 2))


if __name__ == "__main__":
    main(sys.argv[1:])
