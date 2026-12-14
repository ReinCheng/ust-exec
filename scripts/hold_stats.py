"""Inference for the replay tables of scripts/patience.py: one pair of rules in detail, and a whole
family of variants at once (the search is part of the result).

  pair    <orders.parquet> <rule> [baseline=B1] [--prereg]
          mean difference with a day bootstrap and a day-level t interval, by contract in ticks
          and in yield basis points, days cheaper, the paired outcome in ticks, and where the
          fills come from.
  family  <orders.parquet> [<orders.parquet> ...] [baseline=B1]
          every variant in the files against the baseline: day-level t, the single-test p and the
          p adjusted for the whole family (sign-flip of the day differences with the same flips
          for every variant, maximum |t|: the chance that the best of this many variants looks
          this good when none differs from the baseline).

  prereg  <folder>
          the registered statistics of research/PREREG_HOLD_2026-12-14.md for every file of a
          ``patience.py prereg`` run (the only command here that accepts test days).

Development days only, except ``prereg``. The day is the unit: orders within a day are not
independent.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from ustexec.lifetime import dev_days
from ustexec.rules import DV01_USD, TICK_USD

KEY = ["root", "day", "t_arr", "is_buy"]
SRC = ["same", "through", "crossadd", "resid", "aggr", "bookout"]


# research/PREREG_HOLD_2026-12-14.md: hypothesis, rule, baseline, the side that confirms it
REGISTERED = (
    ("H1", "hyst180q25s0", "B1", "below"),
    ("H2", "hyst180q25", "B1", "below"),
    ("H3", "B0", "B1", "above"),
)
FOMC_DAYS = ("20261208", "20261209")


def load(path: Path, test_ok: bool = False) -> pd.DataFrame:
    o = pd.read_parquet(path)
    bad = set(o["day"].unique()) - set(dev_days())
    if bad and not test_ok:
        raise SystemExit(f"{path}: not development days: {sorted(bad)}")
    return o


def day_stats(d: pd.Series) -> tuple[float, float, float, float, int, int]:
    """Mean over orders, day-level mean, its standard error, t, days below zero, days."""
    by = d.groupby(level="day").mean()
    n = len(by)
    se = float(by.std(ddof=1) / np.sqrt(n))
    m = float(by.mean())
    return float(d.mean()), m, se, m / se if se > 0 else 0.0, int((by < 0).sum()), n


def boot(d: pd.Series, seed: int = 0) -> tuple[float, float]:
    g = d.groupby(level="day")
    sm, n = g.sum().to_numpy(), g.size().to_numpy()
    idx = np.random.default_rng(seed).integers(0, len(sm), size=(4000, len(sm)))
    r = sm[idx].sum(axis=1) / n[idx].sum(axis=1)
    lo, hi = np.quantile(r, [0.025, 0.975])
    return float(lo), float(hi)


def pair(path: Path, rule: str, base: str, test_ok: bool = False) -> None:
    o = load(path, test_ok)
    w = o.pivot_table(index=KEY, columns="rule", values="cost_ticks")[[rule, base]].dropna()
    d = w[rule] - w[base]
    mean, dm, se, t, neg, n = day_stats(d)
    lo, hi = boot(d)
    tq = float(stats.t.ppf(0.975, n - 1))
    print(f"{path.name}: {rule} minus {base}, {len(d)} paired orders on {n} days")
    print(f"  {base} costs {w[base].mean():.4f} tick, {rule} {w[rule].mean():.4f}")
    print(
        f"  difference {mean:+.4f} tick; day bootstrap [{lo:+.4f}, {hi:+.4f}]; "
        f"day-level t interval [{dm - tq * se:+.4f}, {dm + tq * se:+.4f}] (t = {t:.2f}, "
        f"{n - 1} df); cheaper on {neg} of {n} days"
    )
    print("  by contract (ticks; yield basis points = ticks x bp per tick):")
    tot_bp = 0.0
    for root, g in d.groupby(level="root"):
        m, _, _, tt, ng, nn = day_stats(g)
        glo, ghi = boot(g)
        bp = m * TICK_USD[str(root)] / DV01_USD[str(root)]
        tot_bp += bp / d.index.get_level_values("root").nunique()
        print(
            f"    {root}: {m:+.4f} [{glo:+.4f}, {ghi:+.4f}] tick = {bp:+.5f} bp; t = {tt:.2f}; "
            f"cheaper on {ng} of {nn} days"
        )
    print(f"  equal-weighted in yield: {tot_bp:+.5f} bp per order")
    r = np.round(d.to_numpy()).astype(int)
    same = float(np.mean(np.abs(d.to_numpy()) < 1e-9))
    print(f"  paired outcome: same cost {same:.1%}; by whole ticks (rule minus baseline):")
    for k in range(-4, 5):
        sh = float(np.mean((r == k) & (np.abs(d.to_numpy()) >= 1e-9)))
        if sh > 0:
            print(f"    {k:+d} tick: {sh:.2%}")
    print("  share of lots by fill source:")
    for name in (base, rule):
        g = o[o["rule"] == name]
        tot = g["lots"].sum()
        parts = "  ".join(f"{s} {g[f'lots_{s}'].sum() / tot:.1%}" for s in SRC)
        extra = (
            f"  | arrival credit with lots ahead {g['lone_behind'].sum() / tot:.2%}, "
            f"through with lots ahead {g['thru_behind'].sum() / tot:.2%}"
        )
        print(f"    {name:12s} {parts}{extra}")
    for name in (base, rule):
        g = o[o["rule"] == name]
        c = g["cost_ticks"].to_numpy()
        tail = np.sort(c)[int(0.95 * len(c)) :].mean()
        print(
            f"    {name:12s} sd {c.std():.3f}  P95 {np.quantile(c, 0.95):.2f}  P99 "
            f"{np.quantile(c, 0.99):.2f}  mean of worst 5% {tail:.3f}  >= 1 tick "
            f"{np.mean(c >= 1):.2%}  >= 2 ticks {np.mean(c >= 2):.2%}  median s "
            f"{g['dur_s'].median():.1f}  90% s {g['dur_s'].quantile(0.9):.0f}  stopped "
            f"{g['stopped'].mean():.3%}  timed out {g['timed_out'].mean():.3%}"
        )


def family(paths: list[Path], base: str) -> None:
    cols: dict[str, pd.Series] = {}
    for path in paths:
        o = load(path)
        w = o.pivot_table(index=KEY, columns="rule", values="cost_ticks").dropna()
        if base not in w:
            raise SystemExit(f"{path}: no {base}")
        for name in w.columns:
            if name != base and name not in cols:
                cols[name] = (w[name] - w[base]).groupby(level="day").mean()
    dd = pd.DataFrame(cols).dropna()
    n, m = dd.shape
    x = dd.to_numpy()
    mean = x.mean(axis=0)
    t_obs = mean / (x.std(axis=0, ddof=1) / np.sqrt(n))
    # every sign pattern of the days (2^n; exact for n <= 20), the same pattern for every variant
    if n > 20:
        raise SystemExit("too many days for the exact sign-flip")
    k = np.arange(1 << n, dtype=np.int64)
    max_t = np.zeros(len(k))
    step = 1 << 14
    for i in range(0, len(k), step):
        bits = ((k[i : i + step, None] >> np.arange(n)) & 1) * 2 - 1  # patterns x days
        xs = bits @ x / n  # patterns x variants: flipped means
        ss = (x**2).sum(axis=0) / n - xs**2  # flipped variance (population)
        tt = xs / np.sqrt(np.maximum(ss, 1e-30) * n / (n - 1) / n)
        max_t[i : i + step] = np.abs(tt).max(axis=1)
    print(
        f"{m} variants against {base} on {n} days (files: {', '.join(p.name for p in paths)}).\n"
        "p one test: two-sided, day-level t. p family: chance that the largest |t| among all "
        f"{m} variants\nis at least this one's when no variant differs from {base} (exact sign "
        "flip of the days)."
    )
    print(f"{'variant':16s} {'mean diff':>10s} {'t':>7s} {'p one test':>11s} {'p family':>9s}")
    order = np.argsort(t_obs)
    for j in order:
        p1 = 2 * float(stats.t.sf(abs(t_obs[j]), n - 1))
        pf = float(np.mean(max_t >= abs(t_obs[j]) - 1e-12))
        print(f"{dd.columns[j]:16s} {mean[j]:+10.4f} {t_obs[j]:7.2f} {p1:11.4f} {pf:9.4f}")


def flip_p(by_day: np.ndarray) -> float:
    """Exact two-sided sign-flip p of the day-level t statistic (every sign pattern of the days)."""
    n = len(by_day)
    if n > 20:
        raise SystemExit("too many days for the exact sign-flip")
    bits = ((np.arange(1 << n, dtype=np.int64)[:, None] >> np.arange(n)) & 1) * 2 - 1
    m = bits @ by_day / n
    var = (by_day**2).sum() / n - m**2
    t = np.abs(m) / np.sqrt(np.maximum(var, 1e-30) / (n - 1))
    t_obs = abs(by_day.mean()) / (by_day.std(ddof=1) / np.sqrt(n))
    return float(np.mean(t >= t_obs - 1e-12))


def prereg(folder: Path) -> None:
    """Per file: the registered comparisons (PASS = the 95% day-bootstrap interval lies on the
    registered side of zero; for H1 and H2 also Holm-adjusted exact sign-flip p < 0.05), then
    every rule's cost, difference to B1 and tail, then the split by contract and by FOMC day."""
    for path in sorted(folder.glob("orders_*.parquet")):
        o = load(path, test_ok=True)
        days = sorted(o["day"].unique())
        kind = "development" if set(days) <= set(dev_days()) else "TEST"
        w = o.pivot_table(index=KEY, columns="rule", values="cost_ticks").dropna()
        dur = o.pivot_table(index=KEY, columns="rule", values="dur_s").reindex(w.index)
        print(
            f"\n== {path.stem.removeprefix('orders_')}: {len(w)} orders on {len(days)} {kind} days"
        )
        rows = []
        for hyp, rule, base, want in REGISTERED:
            d = w[rule] - w[base]
            mean, dm, se, t, neg, n = day_stats(d)
            lo, hi = boot(d)
            tq = float(stats.t.ppf(0.975, n - 1))
            p = flip_p(d.groupby(level="day").mean().to_numpy())
            rows.append(
                (hyp, rule, base, want, mean, lo, hi, dm - tq * se, dm + tq * se, t, neg, n, p)
            )
        p12 = sorted(r[12] for r in rows[:2])
        holm = {p12[0]: min(1.0, 2 * p12[0]), p12[1]: min(1.0, max(2 * p12[0], p12[1]))}
        for hyp, rule, base, want, mean, lo, hi, tlo, thi, t, neg, n, p in rows:
            ok = hi < 0 if want == "below" else lo > 0
            adj = holm[p] if hyp in ("H1", "H2") else p
            ok = ok and adj < 0.05
            print(
                f"  {hyp} {rule} minus {base}: {mean:+.4f} tick, day bootstrap [{lo:+.4f}, {hi:+.4f}], "
                f"t interval [{tlo:+.4f}, {thi:+.4f}] (t = {t:.2f}), cheaper on {neg} of {n} days, "
                f"sign-flip p {p:.4f}"
                + (f" (Holm {adj:.4f})" if hyp in ("H1", "H2") else "")
                + f" -> {'PASS' if ok else 'FAIL'}"
            )
        print(
            f"  {'rule':14s} {'cost':>6s}  {'minus B1 [95% by day]':>27s}  days  >= 1 tick  >= 2 ticks"
            "    P95    P99  worst 5%  med s  90% s"
        )
        for name in w.columns:
            c = w[name].to_numpy()
            d = w[name] - w["B1"]
            lo, hi = boot(d) if name != "B1" else (0.0, 0.0)
            neg = int((d.groupby(level="day").mean() < 0).sum())
            tail = np.sort(c)[int(0.95 * len(c)) :].mean()
            print(
                f"  {name:14s} {c.mean():6.4f}  {d.mean():+.4f} [{lo:+.4f}, {hi:+.4f}]  "
                f"{neg:2d}/{len(days)}  {np.mean(c >= 1):9.2%}  {np.mean(c >= 2):10.2%}  "
                f"{np.quantile(c, 0.95):5.2f}  {np.quantile(c, 0.99):5.2f}  {tail:8.3f}  "
                f"{dur[name].median():5.1f}  {dur[name].quantile(0.9):5.0f}"
            )
        for hyp, rule, base, _want in REGISTERED:
            d = w[rule] - w[base]
            parts = []
            for root, g in d.groupby(level="root"):
                glo, ghi = boot(g)
                parts.append(f"{root} {g.mean():+.4f} [{glo:+.4f}, {ghi:+.4f}]")
            day = d.index.get_level_values("day")
            fomc = d[day.isin(FOMC_DAYS)]
            rest = d[~day.isin(FOMC_DAYS)]
            split = (
                f"; FOMC days {fomc.mean():+.4f} (n {len(fomc)}), other days {rest.mean():+.4f}"
                if len(fomc)
                else ""
            )
            print(f"  {hyp} by contract: " + "; ".join(parts) + split)


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "prereg":
        prereg(Path(argv[1]))
        return 0
    if len(argv) >= 3 and argv[0] == "pair" and "--prereg" in argv:
        rest = [a for a in argv[1:] if a != "--prereg"]
        pair(Path(rest[0]), rest[1], rest[2] if len(rest) > 2 else "B1", test_ok=True)
        return 0
    if len(argv) >= 3 and argv[0] == "pair":
        pair(Path(argv[1]), argv[2], argv[3] if len(argv) > 3 else "B1")
        return 0
    if len(argv) >= 2 and argv[0] == "family":
        files = [Path(a) for a in argv[1:] if a.endswith(".parquet")]
        rest = [a for a in argv[1:] if not a.endswith(".parquet")]
        family(files, rest[0] if rest else "B1")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
