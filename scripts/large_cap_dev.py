"""Dev-only parent display caps. Read local caches, never load the desk policy.

Use the arrival keys in the old dev file, ignoring every old outcome. Costs are
computed anew on the exchange clock. All arms have the same timeout and no stop.
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from ustexec.mbo import REPO
from ustexec.rules import DV01_USD, TICK, kappa_table
from ustexec.sim import Policy, Sim, VOrder, run

sys.path.insert(0, str(Path(__file__).resolve().parent))
from entry_stress import DAYS, ROOTS, check_day

OUT = REPO / "runs/large_cap_dev"
SIZES_K = (10, 25, 50)


def lots(root: str, size_k: int) -> int:
    return round(1000 * size_k / DV01_USD[root])


def caps(root: str) -> list[Policy]:
    arms = []
    for world in ("prints", "RK"):
        base = Policy(
            "full",
            theta=1.01,
            stop_ticks=float("inf"),
            improve_wide=True,
            horizon_s=300,
            timer=True,
            tt_needs_front=True,
            lone_needs_front=True,
            crossadd_credit=0.0,
        )
        if world == "RK":
            base = replace(base, crossadd_credit=1.0, resid_sure=True, lone_kappa=kappa_table(root))
        c5 = replace(base, name="cap5", slice_lots=lots(root, 5))
        c10 = replace(base, name="cap10", slice_lots=lots(root, 10))
        for arm in [base, c5, c10, replace(c5, name="cap5_absorb", absorb=True)]:
            arms.append(replace(arm, name=f"{world}_{arm.name}"))
    return arms


def schedule(day: str, root: str) -> list[tuple[int, bool, int]]:
    check_day(day)
    if root not in ROOTS:
        raise ValueError("FIFO roots only")
    keys = pd.read_parquet(
        REPO / f"runs/base2/dev_{root}.parquet",
        columns=["day", "t_arr", "is_buy"],
        filters=[("day", "==", day)],
    ).drop_duplicates()
    if len(keys) != 168 or keys["t_arr"].nunique() != 84 or keys["is_buy"].sum() != 84:
        raise ValueError("unexpected development schedule")
    return sorted(
        (int(t), bool(b), lots(root, k))
        for t, b in keys[["t_arr", "is_buy"]].itertuples(index=False, name=None)
        for k in SIZES_K
    )


_ORIGINAL_JOIN = Sim._join


def audited_join(sim: Sim, o: VOrder) -> None:
    """Audit only: preserve the current child's residual and wait for a new decision to refill."""
    px = o.pend_px
    far = sim.book.best_ask if o.is_buy else sim.book.best_bid
    if not (o.policy.slice_lots and px and far and (px >= far if o.is_buy else px <= far)):
        _ORIGINAL_JOIN(sim, o)
        return
    sim._cancel_rest(o)
    child = min(o.rem, o.policy.slice_lots)
    got = sim._sweep(o, px, child)
    if got < child:
        o.behind_ref = o.pend_ref
        sim._rest_at(o, px, o.pend_q)
        o.disp = child - got
    # If the child filled, the next received book event can issue a new order with latency.
    # No automatic rest at the old, potentially still marketable, price.


def audit(pair: tuple[str, str]) -> str:
    with patch.object(Sim, "_join", audited_join):
        return replay(pair, audited=True)


def replay(pair: tuple[str, str], audited: bool = False) -> str:
    day, root = pair
    arrivals = schedule(day, root)
    folder = OUT / "audit" if audited else OUT
    file = folder / f"{day}_{root}.parquet"
    if file.is_file():
        return file.stem
    cache = REPO / "runs/cache"
    (path,) = (cache / "mbo").glob(f"{day}_{root}.v.0_*.npy")
    recs = np.load(path, mmap_mode="r")
    ev = np.load(cache / "mbo_ev" / path.name, mmap_mode="r")
    policies = caps(root)
    if audited:
        arrivals = [a for a in arrivals if a[2] == lots(root, 50)]
        policies += [
            replace(p, name=p.name + "_absorb", absorb=True)
            for p in policies
            if p.name.endswith("_cap10")
        ]
    orders = run(
        recs,
        TICK[root],
        arrivals,
        policies,
        latency_ns=1_000_000,
        ts_event=ev,
        wake_exact=True,
        skip_aggr_fills=True,
    )
    if len(orders) != len(arrivals) * len(policies) or any(
        not o.started or o.rem or sum(o.src.values()) != o.total for o in orders
    ):
        raise ValueError(f"unfilled or accounting failure on {pair}")
    sizes = {lots(root, k): k for k in SIZES_K}
    df = pd.DataFrame(
        [
            {
                "day": day,
                "root": root,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "size_k": sizes[o.total],
                "lots": o.total,
                "world": o.policy.name.split("_", 1)[0],
                "arm": o.policy.name.split("_", 1)[1],
                "cost_ticks": (1 if o.is_buy else -1) * (o.cash / o.total - o.micro0),
                "dur_s": (o.t_done - o.t_arr) / 1e9,
                "joins": o.n_join,
                "timed_out": o.timed_out,
                "aggr": o.src.get("aggr", 0),
                "bookout": o.src.get("bookout", 0),
                "crossadd": o.src.get("crossadd", 0),
                "resid": o.src.get("resid", 0),
                "through": o.src.get("through", 0),
            }
            for o in orders
        ]
    )
    df.to_parquet(file)
    return file.stem


def summary(audited: bool = False) -> pd.DataFrame:
    folder = OUT / "audit" if audited else OUT
    df = pd.concat(
        [pd.read_parquet(folder / f"{day}_{root}.parquet") for day in DAYS for root in ROOTS],
        ignore_index=True,
    )
    if df.bookout.sum() or df.loc[df.world == "prints", ["crossadd", "resid"]].sum().sum():
        raise ValueError("book exhausted or non-print fills in strict arm")
    index = ["day", "root", "t_arr", "is_buy"]
    if audited:
        original = pd.concat(
            [pd.read_parquet(OUT / f"{day}_{root}.parquet") for day in DAYS for root in ROOTS],
            ignore_index=True,
        )
        keys = [*index, "world"]
        before = original[(original["size_k"] == 50) & (original["arm"] == "full")]
        after = df[df["arm"] == "full"]
        if not before.set_index(keys).sort_index().equals(after.set_index(keys).sort_index()):
            raise ValueError("audit changed an unsliced control")
    rows = []
    for (world, size_k), g in df.groupby(["world", "size_k"]):
        w = g.pivot(index=index, columns="arm", values="cost_ticks")
        if len(w) != 11424 or w.isna().any().any() or len(w.columns) != (5 if audited else 4):
            raise ValueError("unpaired arms")
        if size_k == 10 and not w["full"].equals(w["cap10"]):
            raise ValueError("a nonbinding display cap changed prices")
        if (w["cap5_absorb"] < w["cap5"] - 1e-9).any():
            raise ValueError("the price stress made a slice cheaper")
        if audited and (w["cap10_absorb"] < w["cap10"] - 1e-9).any():
            raise ValueError("the price stress made a slice cheaper")
        for arm, j in g.groupby("arm"):
            c = w[arm]
            d = w["full"] - c
            by = d.groupby(level="day").mean().to_numpy()
            idx = np.random.default_rng(0).integers(len(by), size=(4000, len(by)))
            lo, hi = np.quantile(by[idx].mean(axis=1), [0.025, 0.975])
            rows.append(
                dict(
                    world=world,
                    size_k=size_k,
                    arm=arm,
                    cost_ticks=c.mean(),
                    save_ticks=d.mean(),
                    cut_vs_full_pct=100 * d.mean() / w["full"].mean(),
                    lo_ticks=lo,
                    hi_ticks=hi,
                    days_won=(by > 0).sum(),
                    mean_s=j.dur_s.mean(),
                    p90_s=j.dur_s.quantile(0.90),
                    joins=j.joins.mean(),
                    timeout_pct=100 * j.timed_out.mean(),
                    taker_pct=100 * j.aggr.sum() / j.lots.sum(),
                    tail2_pct=100 * (c >= 2).mean(),
                    p99_ticks=c.quantile(0.99),
                    crossadd_pct=100 * j.crossadd.sum() / j.lots.sum(),
                    through_pct=100 * j.through.sum() / j.lots.sum(),
                    **{r: d.xs(r, level="root").mean() for r in ROOTS},
                )
            )
    return pd.DataFrame(rows)


def own_depth(
    ts_recv_ns: np.ndarray,
    bid_lots: np.ndarray,
    ask_lots: np.ndarray,
    t_arr_ns: np.ndarray,
    buy: np.ndarray,
) -> np.ndarray:
    """Displayed depth just before releasing a parent. Orders have not been added."""
    at = np.searchsorted(ts_recv_ns, t_arr_ns, side="right") - 1
    if np.any(at < 0) or np.any(ts_recv_ns[1:] < ts_recv_ns[:-1]):
        raise ValueError("missing or unordered top")
    return np.where(buy, bid_lots[at], ask_lots[at])


def capacity() -> pd.DataFrame:
    """Offline diagnostic only. Future traded volume must never feed an order decision."""
    rows = []
    for day in DAYS:
        check_day(day)
        with np.load(REPO / f"runs/analysis/tob/{day}.npz") as data:
            for root in ROOTS:
                arr = np.array(schedule(day, root), dtype=np.int64)
                t, side, quantity = arr.T
                buy = side.astype(bool)
                pref = root + "_v_0_"
                ts, qb, qa, tt, sz, sign = (
                    data[pref + k] for k in ("ts", "qb", "qa", "tt", "tsz", "tsd")
                )
                depth = own_depth(ts, qb, qa, t, buy)
                if (depth <= 0).any() or np.any(tt[1:] < tt[:-1]):
                    raise ValueError("invalid quotes or trades")
                a = np.searchsorted(tt, t, side="right")
                b = np.searchsorted(tt, t + 300_000_000_000, side="right")
                flow = np.zeros_like(t)
                for is_buy, aggr in ((True, -1), (False, 1)):
                    total = np.r_[0, np.cumsum(sz * (sign == aggr), dtype=np.int64)]
                    m = buy == is_buy
                    flow[m] = total[b[m]] - total[a[m]]
                for k in SIZES_K:
                    use = quantity == lots(root, k)
                    rows.append(
                        pd.DataFrame(
                            {
                                "root": root,
                                "size_k": k,
                                "depth_ratio": quantity[use] / depth[use],
                                "over_touch": quantity[use] > depth[use],
                                "over_fifth_flow": 5 * quantity[use] > flow[use],
                                "over_all_flow": quantity[use] > flow[use],
                            }
                        )
                    )
    d = pd.concat(rows, ignore_index=True)
    pool = pd.concat([d, d.assign(root="FIFO4")], ignore_index=True)
    return (
        pool.groupby(["root", "size_k"])
        .agg(
            n=("over_touch", "size"),
            median_ratio=("depth_ratio", "median"),
            over_touch=("over_touch", "mean"),
            over_fifth_flow=("over_fifth_flow", "mean"),
            over_all_flow=("over_all_flow", "mean"),
        )
        .reset_index()
    )


def main() -> None:
    OUT.mkdir(exist_ok=True, parents=True)
    if sys.argv[1:] == ["capacity"]:
        table = capacity()
        table.to_csv(OUT / "capacity.csv", index=False)
        print(table.round(5).to_string(index=False))
        return
    audited = sys.argv[1:] == ["audit"]
    folder = OUT / "audit" if audited else OUT
    folder.mkdir(exist_ok=True)
    with ProcessPoolExecutor(10) as pool:
        for name in pool.map(audit if audited else replay, [(d, r) for d in DAYS for r in ROOTS]):
            print(name, flush=True)
    results = summary(audited)
    results.to_csv(folder / "summary.csv", index=False)
    print(results.round(5).to_string(index=False))


if __name__ == "__main__":
    main()
