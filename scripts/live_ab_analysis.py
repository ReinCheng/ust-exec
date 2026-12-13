"""Analysis of the live A/B test of two execution algos (B0 = current, B1 = candidate).

Stand-alone (numpy and pandas only), so the desk can run it on its own order records without sharing
them: ``python live_ab_analysis.py orders.csv``. The protocol is in
``research/LIVE_AB_PLAN_2026-12-13.md``.

Input: one row per executed child order.

Required columns
    order_id      any unique id
    arm           "B0" or "B1"
    date          trading date (YYYY-MM-DD); days are the resampling blocks
    root          ZT, Z3N, ZF, ZN, TN, TWE, ZB or UB
    side          "B"/"S" (or 1/-1)
    qty           contracts
    arr_bid, arr_ask          best prices when the algo received the order (price points)
    arr_bid_sz, arr_ask_sz    sizes at those prices, excluding the order itself
    avg_fill_px   quantity-weighted fill price of the completed order

Optional columns
    pair_id       same value for the two halves of one split parent (paired design)
    dur_s         seconds from arrival to the last fill
    passive_qty   contracts filled passively
    alone_qty     contracts filled while the order was the only one at its price
    stopped       1 if the adverse-move stop fired
    n_cross       number of crossing (FAK) attempts
    move_10s, move_60s   change of the weighted mid 10 s / 60 s after arrival, in ticks (unsigned)

Cost per order = side x (avg_fill_px - arrival weighted mid) / tick, where the weighted mid is
(bid x ask size + ask x bid size) / (bid size + ask size). Positive = worse than the benchmark.
The reported saving is cost(B0) - cost(B1): positive means B1 is cheaper.
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

TICK = {
    "ZT": 1 / 256, "Z3N": 1 / 256, "ZF": 1 / 128, "ZN": 1 / 64, "TN": 1 / 64,
    "TWE": 1 / 32, "ZB": 1 / 32, "UB": 1 / 32,
}  # fmt: skip
# What the replay predicts for small orders (ticks per order, B0 minus B1), from
# research/VERIFY_2026-12-13.md: the range covers no lone-quote credit to full credit.
PREDICTED = {"FIFO": (0.009, 0.017), "ZT": (0.028, 0.050)}
N_BOOT = 4000


def prepare(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    side = (
        d["side"].map({"B": 1.0, "S": -1.0, 1: 1.0, -1: -1.0, "1": 1.0, "-1": -1.0}).astype(float)
    )
    if side.isna().any():
        raise ValueError("side must be B/S or 1/-1")
    tick = d["root"].map(TICK)
    if tick.isna().any():
        raise ValueError(f"unknown root(s): {sorted(d.loc[tick.isna(), 'root'].unique())}")
    bq, aq = d["arr_bid_sz"].astype(float), d["arr_ask_sz"].astype(float)
    wmid = (d["arr_bid"] * aq + d["arr_ask"] * bq) / (aq + bq)
    mid = (d["arr_bid"] + d["arr_ask"]) / 2
    d["side_num"] = side
    d["cost_ticks"] = side * (d["avg_fill_px"] - wmid) / tick
    d["cost_mid_ticks"] = side * (d["avg_fill_px"] - mid) / tick
    # The desk's imbalance: far-side (aggressive-side) share of the touch; near 0 = book against us.
    d["imb_desk"] = np.where(side > 0, aq, bq) / (aq + bq)
    d["group"] = np.where(d["root"] == "ZT", "ZT", "FIFO")
    return d


def boot_days(
    days: np.ndarray, stat: np.ndarray, weight: np.ndarray, rng: np.random.Generator
) -> np.ndarray:
    """Bootstrap of sum(stat) / sum(weight) over whole days. ``stat`` and ``weight`` are per-day sums."""
    n = len(days)
    w = rng.multinomial(n, np.full(n, 1 / n), size=N_BOOT)
    return (w @ stat) / np.maximum(w @ weight, 1e-12)


def summarize(name: str, est: float, boots: np.ndarray, n: int) -> dict[str, object]:
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return {
        "scope": name,
        "n": n,
        "saving_ticks": est,
        "ci_low": lo,
        "ci_high": hi,
        "p_B1_not_better": float((boots <= 0).mean()),  # one-sided bootstrap p-value
        "p_B1_worse_by_0.01": float((boots <= -0.01).mean()),
    }


def paired(d: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Split design: difference within each pair (same parent, same arrival, one half per arm)."""
    p = (
        d.pivot_table(index=["pair_id", "date", "group"], columns="arm", values="cost_ticks")
        .dropna()
        .reset_index()
    )
    p["diff"] = p["B0"] - p["B1"]
    rows = []
    for name, g in [("ALL", p), *list(p.groupby("group"))]:
        by = g.groupby("date")["diff"].agg(["sum", "count"])
        boots = boot_days(
            by.index.to_numpy(), by["sum"].to_numpy(), by["count"].to_numpy().astype(float), rng
        )
        rows.append(summarize(str(name), g["diff"].mean(), boots, len(g)))
    return pd.DataFrame(rows)


def unpaired(d: pd.DataFrame, rng: np.random.Generator, col: str = "cost_ticks") -> pd.DataFrame:
    """Order-level randomization: difference of arm means, resampling whole days."""
    rows = []
    for name, g in [("ALL", d), *list(d.groupby("group"))]:
        by = g.pivot_table(
            index="date", columns="arm", values=col, aggfunc=["sum", "count"]
        ).fillna(0.0)
        n = len(by)
        w = rng.multinomial(n, np.full(n, 1 / n), size=N_BOOT)
        m0 = (w @ by[("sum", "B0")].to_numpy()) / np.maximum(
            w @ by[("count", "B0")].to_numpy(), 1e-12
        )
        m1 = (w @ by[("sum", "B1")].to_numpy()) / np.maximum(
            w @ by[("count", "B1")].to_numpy(), 1e-12
        )
        est = g.loc[g["arm"] == "B0", col].mean() - g.loc[g["arm"] == "B1", col].mean()
        rows.append(summarize(str(name), est, m0 - m1, len(g)))
    return pd.DataFrame(rows)


def adjust(d: pd.DataFrame) -> pd.DataFrame:
    """Remove the part of each order's cost explained by the market's move after arrival.

    The move does not depend on the arm, so subtracting its fitted effect (fitted on both arms
    together) leaves the arm difference unbiased and less noisy.
    """
    s = d["side_num"].to_numpy()
    x = np.column_stack(
        [
            np.ones(len(d)),
            np.clip(s * d["move_10s"].to_numpy(), -2, 2),
            np.clip(s * d["move_60s"].to_numpy(), -3, 3),
            np.sign(s * d["move_10s"].to_numpy()),
            np.sign(s * d["move_60s"].to_numpy()),
        ]
    )
    y = d["cost_ticks"].to_numpy()
    beta, *_ = np.linalg.lstsq(x, y, rcond=None)
    out = d.copy()
    out["cost_adj"] = y - x[:, 1:] @ beta[1:]
    return out


def secondary(d: pd.DataFrame) -> pd.DataFrame:
    agg: dict[str, tuple[str, object]] = {
        "orders": ("cost_ticks", "size"),
        "cost_ticks": ("cost_ticks", "mean"),
        "cost_vs_mid_ticks": ("cost_mid_ticks", "mean"),
        "cost_p95": ("cost_ticks", lambda x: x.quantile(0.95)),
        "cost_p99": ("cost_ticks", lambda x: x.quantile(0.99)),
        "imb_desk_mean": ("imb_desk", "mean"),
    }
    if "dur_s" in d:
        agg["dur_median_s"] = ("dur_s", "median")
        agg["dur_p90_s"] = ("dur_s", lambda x: x.quantile(0.9))
        agg["dur_p99_s"] = ("dur_s", lambda x: x.quantile(0.99))
    if "stopped" in d:
        agg["stop_rate"] = ("stopped", "mean")
    if "n_cross" in d:
        agg["crosses_per_order"] = ("n_cross", "mean")
    out = d.groupby(["group", "arm"]).agg(**agg)
    for col, name in [("passive_qty", "passive_share"), ("alone_qty", "alone_share")]:
        if col in d:
            out[name] = d.groupby(["group", "arm"]).apply(
                lambda g, c=col: g[c].sum() / g["qty"].sum()
            )
    return out


def main(path: str) -> None:
    d = prepare(pd.read_csv(path))
    rng = np.random.default_rng(20261213)
    pd.set_option("display.width", 200)
    print(
        f"{path}: {len(d)} orders, {d['date'].nunique()} days, arms {d['arm'].value_counts().to_dict()}"
    )
    is_paired = "pair_id" in d and d["pair_id"].notna().mean() > 0.9
    if is_paired:
        print(
            "\nPRIMARY (paired, split design): saving = cost(B0) - cost(B1), ticks per order vs arrival weighted mid"
        )
        res = paired(d, rng)
    else:
        print(
            "\nPRIMARY (order-level randomization): saving = cost(B0) - cost(B1), ticks per order vs arrival weighted mid"
        )
        res = unpaired(d, rng)
    print(res.round(4).to_string(index=False))
    for _, r in res.iterrows():
        if r["scope"] in PREDICTED:
            lo, hi = PREDICTED[str(r["scope"])]
            verdict = "consistent with" if r["ci_low"] <= hi and r["ci_high"] >= lo else "OUTSIDE"
            print(
                f"  {r['scope']}: replay predicts {lo}-{hi}; the live interval is {verdict} that range"
            )
    if not is_paired and {"move_10s", "move_60s"} <= set(d.columns):
        print("\nAdjusted for the market move after arrival (same estimand, less noise):")
        print(unpaired(adjust(d), rng, "cost_adj").round(4).to_string(index=False))
    print("\nBy contract (difference of means; small samples are noisy):")
    m = d.pivot_table(index="root", columns="arm", values="cost_ticks", aggfunc="mean")
    n = d.pivot_table(index="root", columns="arm", values="cost_ticks", aggfunc="size")
    by = pd.DataFrame(
        {
            "B0_cost": m["B0"],
            "B1_cost": m["B1"],
            "saving_ticks": m["B0"] - m["B1"],
            "B0_orders": n["B0"],
            "B1_orders": n["B1"],
        }
    )
    print(by.round(4).to_string())
    print("\nSecondary measures by arm:")
    print(secondary(d).round(4).to_string())


if __name__ == "__main__":
    main(sys.argv[1])
