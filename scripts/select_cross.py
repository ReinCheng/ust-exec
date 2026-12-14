"""Selective crossing: at the moment B0 would cross, can the book tell the few crosses that pay?

Development days only. Central fill world (RK) unless another is named, 30 minutes allowed, timer on.
Four rules replay the same orders, in two pairs that differ only by the imbalance cross:

- B0 and NX (B0 without the imbalance cross);
- B0W (B1 plus B0's imbalance cross) and B1.

Until the crosser's first cross, the two rules of a pair do exactly the same thing. For every order on
which the crosser decides to cross, the script keeps the state of the book at the decision (causal:
only rows of the top-of-book record with a time at or before the decision) and the cost of the order
under both rules. `fit` then asks whether any rule of the form "cross only when f(state) says so"
beats never crossing out of sample (folds are whole days).

  run  <folder> [size_k=1] [every_min=1] [world=RK] [clock=recv]   replay (about 10 minutes)
  fit  <folder> [pair=B0W/B1]                        out-of-fold selection and its value

``clock=exch`` orders the queue by the matching engine's time (``sim.run(ts_event=...)``). The
inputs include the order's own place in the queue at the decision (``queue_pos``: lots ahead over
lots ahead plus lots behind, 0 = front, 1 = back or not resting; ``ahead_rel``: lots ahead over
the session's median touch size): a deep-research report claimed that the cross pays from the back
of the queue and not from the front.

The desk's threshold is never printed: the imbalance at the cross is a model input only, and no table
shows its values.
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
from ustexec.mbo import load_day, load_event_ts
from ustexec.rules import TICK, rule
from ustexec.sim import Policy, Sim, VOrder, run

NY = ZoneInfo("America/New_York")
ROOTS = ("ZN", "ZF", "ZB", "UB")
PAIRS = (("B0", "NX"), ("B0W", "B1"))
OFI_S = (1.0, 5.0, 30.0)
MOVE_S = (1.0, 5.0, 30.0, 120.0)
COUNT_S = (10.0, 60.0)
PRIVATE = ("own_share",)  # model inputs that no table may show
FEATURES = (
    "own_share",
    "far1_rel",
    "own1_rel",
    "far2_rel",
    "far3_rel",
    "own2_rel",
    "far2_over_far1",
    "spread_ticks",
    "lots_over_far1",
    *(f"ofi_{w:g}s" for w in OFI_S),
    *(f"move_{w:g}s" for w in MOVE_S),
    *(f"n_moves_{w:g}s" for w in COUNT_S),
    "since_move_log_s",
    "last_move_adverse",
    "since_arrival_log_s",
    "hour",
    "queue_pos",
    "ahead_rel",
    "resting",
)


class Touch2:
    """Observer for ``sim.run``: the top of book and the two levels behind it, at every change of the top."""

    def __init__(self, t_from: int, t_to: int, tick: int) -> None:
        self.t_from, self.t_to, self.tick = t_from, t_to, tick
        self.cols = [array("q") for _ in range(9)]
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
                k = self.tick
                deep = (
                    bk.level_qty(True, bb - k),
                    bk.level_qty(False, ba + k),
                    bk.level_qty(True, bb - 2 * k),
                    bk.level_qty(False, ba + 2 * k),
                )
                for c, v in zip(self.cols, (ts, *row, *deep), strict=True):
                    c.append(v)
        return False

    def frame(self) -> np.ndarray:
        return np.column_stack([np.frombuffer(c, dtype=np.int64) for c in self.cols])


class Book:
    """The recorded top of book of one session, with what the features need precomputed."""

    def __init__(self, t: np.ndarray, tick: int) -> None:
        self.t, self.tick, self.ts = t, tick, t[:, 0]
        bid, ask, bq, aq = (t[:, k].astype(np.float64) for k in (1, 2, 3, 4))
        db, da = np.diff(bid), np.diff(ask)
        e = np.zeros(len(t))
        e[1:] = (
            np.where(db >= 0, bq[1:], 0.0)
            - np.where(db <= 0, bq[:-1], 0.0)
            - np.where(da <= 0, aq[1:], 0.0)
            + np.where(da >= 0, aq[:-1], 0.0)
        )
        self.ofi = np.cumsum(e)  # order-flow imbalance of Cont, Kukanov and Stoikov, cumulated
        self.mid2 = t[:, 1] + t[:, 2]
        self.chg = np.flatnonzero(np.diff(self.mid2) != 0) + 1
        self.med1 = float(np.median((bq + aq) / 2.0))
        self.med2 = float(np.median((t[:, 5] + t[:, 6]) / 2.0))

    def at(self, when: int) -> int:
        return max(int(np.searchsorted(self.ts, when, side="right")) - 1, 0)

    def state(self, when: int, is_buy: bool, lots: int, t_arr: int) -> dict[str, float]:
        """Features of the book at ``when`` for an order on one side. Uses rows up to ``when`` only."""
        t, i, sign = self.t, self.at(when), (1.0 if is_buy else -1.0)
        own1, far1 = (t[i, 3], t[i, 4]) if is_buy else (t[i, 4], t[i, 3])
        own2, far2 = (t[i, 5], t[i, 6]) if is_buy else (t[i, 6], t[i, 5])
        far3 = t[i, 8] if is_buy else t[i, 7]
        out: dict[str, float] = {
            "own_share": own1 / max(own1 + far1, 1),
            "far1_rel": far1 / self.med1,
            "own1_rel": own1 / self.med1,
            "far2_rel": far2 / self.med2,
            "far3_rel": far3 / self.med2,
            "own2_rel": own2 / self.med2,
            "far2_over_far1": far2 / max(far1, 1),
            "spread_ticks": (t[i, 2] - t[i, 1]) / self.tick,
            "lots_over_far1": lots / max(far1, 1),
        }
        for w in OFI_S:
            j = self.at(when - int(w * 1e9))
            out[f"ofi_{w:g}s"] = sign * (self.ofi[i] - self.ofi[j]) / self.med1
        for w in MOVE_S:
            j = self.at(when - int(w * 1e9))
            out[f"move_{w:g}s"] = sign * (self.mid2[i] - self.mid2[j]) / (2.0 * self.tick)
        hi = int(np.searchsorted(self.chg, i, side="right"))
        for w in COUNT_S:
            j = self.at(when - int(w * 1e9))
            out[f"n_moves_{w:g}s"] = float(hi - int(np.searchsorted(self.chg, j, side="right")))
        if hi:
            k = int(self.chg[hi - 1])
            out["since_move_log_s"] = float(np.log10(max((when - self.ts[k]) / 1e9, 1e-4)))
            out["last_move_adverse"] = float(sign * (self.mid2[k] - self.mid2[k - 1]) > 0)
        else:
            out["since_move_log_s"], out["last_move_adverse"] = 3.0, 0.5
        out["since_arrival_log_s"] = float(np.log10(max((when - t_arr) / 1e9, 1e-3)))
        out["hour"] = float(datetime.fromtimestamp(when / 1e9, NY).hour)
        return out

    def max_adverse(self, t0: int, t1: int, own0: int, is_buy: bool) -> float:
        """Largest move of the own-side best price against the order between two times, in ticks."""
        i0 = self.at(t0)
        i1 = max(int(np.searchsorted(self.ts, t1, side="right")), i0 + 1)
        seg = self.t[i0:i1]
        adv = ((seg[:, 1] - own0) if is_buy else (own0 - seg[:, 2])) // self.tick
        return float(np.maximum(adv, 0).max())


def policies(root: str, world: str) -> list[Policy]:
    b0 = dataclasses.replace(rule("B0", root, world), timer=True)
    nx = dataclasses.replace(b0, name="NX", theta=1.01)  # never reached: the share is at most 1
    b1 = dataclasses.replace(rule("B1", root, world), timer=True)
    b0w = dataclasses.replace(b1, name="B0W", theta=b0.theta)
    return [b0, nx, b0w, b1]


def one(job: tuple[str, str, float, int, str, str]) -> dict[str, pd.DataFrame]:
    day, root, size_k, every, world, clock = job
    tick = TICK[root]
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    t_from = int(d0.replace(hour=7, minute=55).timestamp() * 1e9)
    t_to = int(d0.replace(hour=16).timestamp() * 1e9)
    touch = Touch2(t_from, t_to, tick)
    lots = lots_for(root, size_k)
    orders: list[VOrder] = run(
        load_day(day, f"{root}.v.0").recs,
        tick,
        arrivals(day, root, every, 2, [lots], 60.0 * every),
        policies(root, world),
        latency_ns=1_000_000,
        trace=True,
        observer=touch,
        ts_event=load_event_ts(day, f"{root}.v.0") if clock == "exch" else None,
    )
    book = Book(touch.frame(), tick)
    names = {n for pair in PAIRS for n in pair}
    by_key: dict[tuple[int, bool], dict[str, VOrder]] = {}
    for o in orders:
        if o.started and o.rem <= 0:
            by_key.setdefault((o.t_arr, o.is_buy), {})[o.policy.name] = o
    rows: list[dict[str, Any]] = []
    crosses: list[dict[str, Any]] = []
    for (t_arr, is_buy), got in by_key.items():
        if set(got) != names:
            continue
        sign = 1.0 if is_buy else -1.0
        key = {"root": root, "day": day, "t_arr": t_arr, "is_buy": is_buy, "size_k": size_k}
        cost = {n: sign * (o.cash / o.total - o.micro0) for n, o in got.items()}
        rows.append(key | {f"cost_{n}": c for n, c in cost.items()})
        for crosser, waiter in PAIRS:
            tr = got[crosser].tr or []
            dec = next((r for r in tr if r[0] == "decide" and r[2] == "ioc"), None)
            if dec is None:
                continue
            t_dec = int(dec[1])
            own0 = int(dec[6]) if is_buy else int(dec[7])
            w = got[waiter]
            own_q = int(dec[8]) if is_buy else int(dec[9])  # real lots at our side's best price
            at_touch = int(dec[5]) == own0  # the crosser is resting there when it decides
            ahead = int(dec[16]) if at_touch else own_q
            place = {
                "queue_pos": min(ahead / own_q, 1.0) if at_touch and own_q > 0 else 1.0,
                "ahead_rel": ahead / book.med1,
                "resting": float(at_touch),
            }
            crosses.append(
                key
                | {
                    "pair": f"{crosser}/{waiter}",
                    "cost_cross": cost[crosser],
                    "cost_wait": cost[waiter],
                    "gain": cost[waiter] - cost[crosser],
                    "wait_after_s": (w.t_done - t_dec) / 1e9,
                    "max_before_wait": book.max_adverse(t_dec, w.t_done, own0, is_buy),
                }
                | book.state(t_dec, is_buy, lots, t_arr)
                | place
            )
    return {"orders": pd.DataFrame(rows), "cross": pd.DataFrame(crosses)}


def replay(folder: Path, size_k: float, every: int, world: str, clock: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    jobs = [(d, r, size_k, every, world, clock) for d in dev_days() for r in ROOTS]
    parts: dict[str, list[pd.DataFrame]] = {"orders": [], "cross": []}
    with ProcessPoolExecutor(12) as ex:
        for job, res in zip(jobs, ex.map(one, jobs), strict=True):
            for k, v in res.items():
                parts[k].append(v)
            print(
                job[0],
                job[1],
                len(res["orders"]),
                "orders",
                len(res["cross"]),
                "cross rows",
                flush=True,
            )
    tag = f"{world}_{size_k:g}k_{every}m" + ("" if clock == "recv" else f"_{clock}")
    for k, v in parts.items():
        pd.concat(v, ignore_index=True).to_parquet(folder / f"{k}_{tag}.parquet")


def _boot(by_day: pd.Series, n: int = 2000) -> tuple[float, float]:
    """Day-bootstrap interval of a per-day sum divided by a per-day order count (both in the index)."""
    rng = np.random.default_rng(0)
    num = by_day.to_numpy()[:, 0]
    den = by_day.to_numpy()[:, 1]
    idx = rng.integers(0, len(num), size=(n, len(num)))
    r = num[idx].sum(axis=1) / den[idx].sum(axis=1)
    return float(np.quantile(r, 0.025)), float(np.quantile(r, 0.975))


def _value(
    c: pd.DataFrame, take: np.ndarray, n_by_day: pd.Series
) -> tuple[float, float, float, float]:
    """Saving per ORDER (all orders, crossed or not) of crossing on the rows in ``take``, with interval."""
    g = c.assign(v=np.where(take, c["gain"], 0.0)).groupby("day")["v"].sum()
    tab = pd.concat([g.reindex(n_by_day.index).fillna(0.0), n_by_day], axis=1)
    lo, hi = _boot(tab)
    return float(tab.iloc[:, 0].sum() / tab.iloc[:, 1].sum()), lo, hi, float(take.mean())


def fit(folder: Path, pair: str) -> None:
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import RidgeCV
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import QuantileTransformer

    for f in sorted(folder.glob("cross_*.parquet")):
        tag = f.stem.removeprefix("cross_")
        c = pd.read_parquet(f)
        c = c[c["pair"] == pair].reset_index(drop=True)
        o = pd.read_parquet(folder / f"orders_{tag}.parquet")
        n_by_day = o.groupby("day").size().rename("n")
        crosser, waiter = pair.split("/")
        print(
            f"\n== {tag}  pair {pair}: {len(o)} orders, {len(c)} with a cross ({len(c) / len(o):.1%})"
        )
        print(
            f"cost per order: {crosser} {o[f'cost_{crosser}'].mean():.4f}, {waiter} "
            f"{o[f'cost_{waiter}'].mean():.4f} tick"
        )
        path = np.minimum(c["max_before_wait"], 2).astype(int)
        for k, label in ((0, "price never moved"), (1, "moved 1 tick"), (2, "ran 2+ ticks")):
            m = path == k
            print(
                f"  {label:18s} {m.mean():6.1%} of crosses, mean gain of crossing {c.loc[m, 'gain'].mean():+.3f}"
            )
        feats = [k for k in FEATURES if k in c.columns]  # files from before the queue inputs
        x = c[feats].to_numpy(dtype=np.float64)
        y = c["gain"].to_numpy()
        days = c["day"].to_numpy()
        uniq = np.unique(days)
        pred = {"trees": np.zeros(len(c)), "ridge": np.zeros(len(c))}
        for d in uniq:  # leave one day out
            te, tr = days == d, days != d
            m1 = HistGradientBoostingRegressor(
                max_depth=3,
                learning_rate=0.05,
                max_iter=150,
                min_samples_leaf=200,
                l2_regularization=1.0,
            ).fit(x[tr], y[tr])
            pred["trees"][te] = m1.predict(x[te])
            m2 = make_pipeline(
                QuantileTransformer(n_quantiles=200, output_distribution="normal"),
                RidgeCV(alphas=(1.0, 10.0, 100.0, 1000.0)),
            ).fit(x[tr], y[tr])
            pred["ridge"][te] = m2.predict(x[te])
        print("saving per order against never crossing (tick; + = cheaper), day-bootstrap 95%:")
        for label, take in (
            ("cross always (the desk's trigger)", np.ones(len(c), bool)),
            ("hindsight: cross only when it paid", y > 0),
            *((f"out of fold, {k}: predicted gain > 0", p > 0) for k, p in pred.items()),
            *((f"out of fold, {k}: predicted gain > 0.05", p > 0.05) for k, p in pred.items()),
        ):
            v, lo, hi, share = _value(c, take, n_by_day)
            print(f"  {label:42s} {v:+.4f} [{lo:+.4f}, {hi:+.4f}]  crosses kept {share:5.1%}")
        for k, p in pred.items():
            r = float(np.corrcoef(p, y)[0, 1])
            print(f"  out-of-fold correlation of predicted and realised gain, {k}: {r:+.3f}")
        print(
            "mean gain of crossing by fifth of each input (in sample, descriptive; lowest to highest):"
        )
        for name in feats:
            if name in PRIVATE:
                continue
            v = c[name]
            if v.nunique() < 6:
                g = c.groupby(v)["gain"].agg(["mean", "size"])
                cells = "  ".join(f"{i:g}: {m:+.3f} (n={n})" for i, (m, n) in g.iterrows())
            else:
                q = pd.qcut(v.rank(method="first"), 5, labels=False)
                g2 = c.groupby(q)["gain"].mean()
                cells = "  ".join(f"{m:+.3f}" for m in g2)
            print(f"  {name:22s} {cells}")
        if "queue_pos" not in c.columns:
            continue
        # The deep-research claim: cross from the back of the queue when the book leans hard
        # against the order, hold at the front. Columns are thirds of the crosses by how far the
        # book leans (the values stay private).
        pos = pd.cut(
            c["queue_pos"],
            [-0.01, 0.2, 0.6, 1.01],
            labels=["front (ahead <= 20% of level)", "middle", "back (> 60%) or not resting"],
        )
        lean = pd.qcut(c["own_share"].rank(method="first"), 3, labels=["least", "middle", "most"])
        tab = c.groupby([pos, lean], observed=True)["gain"].agg(["mean", "size"])
        print("mean gain of crossing by place in the queue and by lean of the book (n):")
        for where in pos.cat.categories:
            cells = "  ".join(
                f"{k}: {tab.loc[(where, k), 'mean']:+.3f} (n={int(tab.loc[(where, k), 'size'])})"
                for k in lean.cat.categories
                if (where, k) in tab.index
            )
            print(f"  {where:30s} {cells}")


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "run":
        size_k = float(argv[2]) if len(argv) > 2 else 1.0
        every = int(argv[3]) if len(argv) > 3 else 1
        world = argv[4] if len(argv) > 4 else "RK"
        replay(Path(argv[1]), size_k, every, world, argv[5] if len(argv) > 5 else "recv")
        return 0
    if len(argv) >= 2 and argv[0] == "fit":
        fit(Path(argv[1]), argv[2] if len(argv) > 2 else "B0W/B1")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
