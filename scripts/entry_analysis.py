"""Development-only paired evaluation of a once-at-arrival choice.

Inputs are independent completed parent replays. All actions for a given order come from
one arm. Forward mid changes are outcome labels, used only for sensitivity reporting.
Run from the checkout root with 'uv run --locked python scripts/entry_analysis.py'.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ustexec.entry import FRESH, HOLD, arrival_share, entry_rule
from ustexec.mbo import REPO
from ustexec.rules import TICK_USD

sys.path.insert(0, str(Path(__file__).resolve().parent))
from entry_stress import DAYS, OUT, ROOTS, check_day

KEY = ["day", "root", "t_arr", "is_buy"]
FIELDS = ["cost_ticks", "dur_s", "lots_aggr", "lots", "timed_out"]
DEV = REPO / "runs/prereg_hold_dev"


def labels(keys: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """The second array is never used to choose a policy."""
    share = np.empty(len(keys))
    aligned = np.empty(len(keys))
    for day, g in keys.groupby("day"):
        check_day(str(day))
        with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
            for root, part in g.groupby("root"):
                prefix = f"{root}_v_0_"
                ts, qb, qa = (f[prefix + k] for k in ("ts", "qb", "qa"))
                t = part["t_arr"].to_numpy()
                buy = part["is_buy"].to_numpy()
                share[part.index] = arrival_share(ts, qb, qa, t, buy)
                # Outcome only. No trading decision uses this array.
                twice_mid = f[prefix + "bb"] + f[prefix + "ba"]
                now = np.searchsorted(ts, t, "right") - 1
                later = np.searchsorted(ts, t + 60_000_000_000, "right") - 1
                aligned[part.index] = np.sign(twice_mid[later] - twice_mid[now]) * np.where(
                    buy, 1, -1
                )
    return share, aligned


def interval(by_day: np.ndarray) -> tuple[float, float]:
    idx = np.random.default_rng(0).integers(len(by_day), size=(4000, len(by_day)))
    lo, hi = np.quantile(by_day[idx].mean(axis=1), [0.025, 0.975])
    return float(lo), float(hi)


def evaluate(
    x: pd.DataFrame, cell: str, keys: pd.DataFrame, share: np.ndarray, aligned: np.ndarray
) -> pd.DataFrame:
    names = ["B1", FRESH, HOLD]
    names += [n for n in ("B0", "fresh30") if n in x["rule"].values]
    w = x[x["rule"].isin(names)].pivot(index=KEY, columns="rule", values=FIELDS)
    if not w.index.equals(pd.MultiIndex.from_frame(keys)) or w.isna().any().any():
        raise ValueError("incomplete pairs")
    arms = {n: np.full(len(keys), n) for n in names}
    arms["Balanced"] = entry_rule(share)
    arms["Split"] = entry_rule(share, hold_thin=True)
    arms["Thin"] = np.where(share < 1 / 3, HOLD, "B1")
    if "fresh30" in names:
        arms["Balanced30"] = entry_rule(share, wait="fresh30")
    for s in (0.25, 0.40):
        arms[f"Split{s:g}"] = entry_rule(share, hold_thin=True, low=s)
    days = keys["day"]
    roots = keys["root"]
    usd = roots.map(TICK_USD).to_numpy()
    arrays = {k: w[k][names].to_numpy(dtype=float) for k in FIELDS}
    base = arrays["cost_ticks"][:, 0]
    if not np.all(arrays["lots"] == arrays["lots"][:, :1]):
        raise ValueError("mismatched parent size")
    rows = []
    for name, arm in arms.items():
        pos = pd.Index(names).get_indexer(pd.Index(arm))
        if (pos < 0).any():
            raise ValueError("missing policy")
        c, t, aggr, lots, late = [a[np.arange(len(keys)), pos] for a in arrays.values()]
        save = base - c
        vs_fresh = arrays["cost_ticks"][:, names.index(FRESH)] - c
        fresh_lo, fresh_hi = interval(pd.Series(vs_fresh).groupby(days).mean().to_numpy())
        daily = pd.Series(save).groupby(days).mean().to_numpy()
        lo, hi = interval(daily)
        delta2 = (c >= 2).astype(float) - (base >= 2)
        tail_lo, tail_hi = interval(pd.Series(delta2).groupby(days).mean().to_numpy())
        rows.append(
            dict(
                cell=cell,
                rule=name,
                cost_ticks=c.mean(),
                save_ticks=save.mean(),
                lo_ticks=lo,
                hi_ticks=hi,
                days=int((daily > 0).sum()),
                save_usd=(save * lots * usd).mean(),
                extra_taken_lots=(aggr - arrays["lots_aggr"][:, 0]).mean(),
                vs_fresh_ticks=vs_fresh.mean(),
                vs_fresh_lo_ticks=fresh_lo,
                vs_fresh_hi_ticks=fresh_hi,
                cheaper_pct=100 * (save > 1e-8).mean(),
                worse_pct=100 * (save < -1e-8).mean(),
                mean_s=t.mean(),
                median_s=np.median(t),
                p90_s=np.quantile(t, 0.9),
                taker_pct=100 * aggr.sum() / lots.sum(),
                sweep_pct=100 * late.mean(),
                p99_ticks=np.quantile(c, 0.99),
                es95_ticks=np.sort(c)[int(0.95 * len(c)) :].mean(),
                tail2_pct=100 * (c >= 2).mean(),
                tail_lo_pp=100 * tail_lo,
                tail_hi_pp=100 * tail_hi,
                early_ticks=daily[:9].mean(),
                late_ticks=daily[9:].mean(),
                **{r: save[roots == r].mean() for r in ROOTS},
                **{
                    f"q{q}": np.average(save, weights=1 + (2 * q / 100 - 1) * aligned)
                    for q in (55, 60, 70)
                },
            )
        )
    return pd.DataFrame(rows)


def order_keys(df: pd.DataFrame) -> pd.DataFrame:
    keys = df.loc[df["rule"] == "B1", KEY].sort_values(KEY).reset_index(drop=True)
    counts = keys.groupby(["day", "root", "is_buy"]).size()
    if (
        set(keys["day"]) != set(DAYS)
        or len(set(DAYS)) != 17
        or set(keys["root"]) != set(ROOTS)
        or len(counts) != 17 * 4 * 2
        or not (counts == 416).all()
        or keys.duplicated().any()
        or not (keys.groupby(["day", "root", "t_arr"]).size() == 2).all()
    ):
        raise ValueError("expected paired development orders only")
    return keys


def worst_savings(report: pd.DataFrame) -> pd.DataFrame:
    """Smallest paired saving across the six exchange-clock settings, in ticks."""
    cells = ["RK1k", "R01k", "RK2.5k", "RK5k", "prints300", "prints1800"]
    saved = report.pivot(index="rule", columns="cell", values="save_ticks")[cells].dropna()
    es = report.pivot(index="rule", columns="cell", values="es95_ticks").loc[saved.index, cells]
    return pd.DataFrame(
        {
            f"lambda_{weight:g}": (saved - weight * (es - es.loc["B1"])).min(axis=1)
            for weight in (0, 0.025, 0.05, 0.1, 0.2)
        }
    )


def main() -> None:
    results = []
    keys = None
    for world, size, clock in [
        ("RK", "1", "_exch"),
        ("R0", "1", "_exch"),
        ("RK", "2.5", "_exch"),
        ("RK", "5", "_exch"),
        ("RK", "1", ""),
    ]:
        df = pd.read_parquet(DEV / f"orders_{world}_{size}k_1m{clock}_exact_naf.parquet")
        if keys is None:
            keys = order_keys(df)
            share, aligned = labels(keys)
        tag = f"{world}{size}k" + ("" if clock else "_recv")
        results.append(evaluate(df, tag, keys, share, aligned))
    files = [OUT / f"{d}_{r}.parquet" for d in DAYS for r in ROOTS]
    complete = all(f.is_file() for f in files)
    if complete:
        raw = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
        for horizon in (300, 1800):
            suffix = f"_{horizon}"
            df = raw[raw["rule"].str.endswith(suffix)].copy()
            df["rule"] = df["rule"].str.removesuffix(suffix)
            keys = order_keys(df)
            share, aligned = labels(keys)
            results.append(evaluate(df, f"prints{horizon}", keys, share, aligned))
    else:
        print("No complete seed-71 run yet. Showing stored cells only.")
    report = pd.concat(results, ignore_index=True)
    print(report.round(5).to_string(index=False))
    OUT.parent.mkdir(exist_ok=True, parents=True)
    report.to_csv(OUT.parent / "summary.csv", index=False)
    if complete:
        scores = worst_savings(report)
        print(scores.round(6))
        scores.to_csv(OUT.parent / "worst_savings_ticks.csv")


if __name__ == "__main__":
    main()
