"""Common scorecard: does a candidate rule beat B1 (wide_never)? Same yardstick for every study.

    uv run --locked python scripts/beat_b1.py <runs subfolder> <candidate name> [--base-dir DIR]

The candidate must have been replayed in the fill-rule worlds of replay_b0.worlds (WORLDS there):
RK_<name> (PRIMARY: aggressor residuals certain, passive adds by the calibrated curve), R0_<name>
(residuals only: lower bound for resting), <name> (full credit: upper bound), STRESS_noadv_<name>;
K_ and STRESS_noxadd_ are printed for information. The references (B0 and wide_never in the same
worlds) come from the base run (runs/base2, or USTEXEC_BASE_DIR / --base-dir) and are paired order
by order (same day, arrival time, side and size), so the candidate run must use the same arrivals:
--seed 2 --jitter-s 300 and sizes from --dv01-k 1 2.5 5 10 25 50 (any subset of days and sizes).

Cost is against the arrival weighted mid, in thousandths of a basis point (mbp). "Saving" is
B1's cost minus the candidate's (positive = the candidate is cheaper).

PASS needs all of:
  1. primary world, FIFO contracts (ZN, ZF, ZB, UB), equal weight over contract x size cells:
     mean saving > 0 with the 95% day-bootstrap interval above 0;
  2. the same mean saving is not negative in the lower-bound and upper-bound worlds, and not
     negative under the no-advance stress;
  3. both halves of the days (earlier, later) have a positive primary saving;
  4. no cell is clearly worse than B1 (day-clustered t < -2) in the primary world;
  5. the 95th percentile cost and the stop rate are not worse than B1's by more than 5% / 0.5 pp.
Development days only; a file with test days is refused unless --allow-test is given.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
from replay_b0 import DV01_USD, REQUIRED, TICK_USD, WORLDS

ROOTS = ["ZT", "ZF", "ZN", "ZB", "UB"]
FIFO = ["ZN", "ZF", "ZB", "UB"]
TARGETS = np.array([1, 2.5, 5, 10, 25, 50])
KEY = ["root", "day", "t_arr", "is_buy", "size"]
B1 = "wide_never"
TEST_FROM = "20261123"


def load(folder: Path) -> pd.DataFrame:
    parts = []
    for r in ROOTS:
        for f in sorted(folder.glob(f"*_{r}.parquet")):
            d = pd.read_parquet(f)
            d["root"] = r
            raw = d["size"] * DV01_USD[r] / 1000
            d["dv01_k"] = TARGETS[np.abs(raw.to_numpy()[:, None] - TARGETS[None, :]).argmin(axis=1)]
            d["cost_mbp"] = 1000 * d["cost_vs_micro_ticks"] * TICK_USD[r] / DV01_USD[r]
            parts.append(d)
    if not parts:
        raise SystemExit(f"no *_<ROOT>.parquet files in {folder}")
    return pd.concat(parts, ignore_index=True)


def paired(cand: pd.DataFrame, base: pd.DataFrame, pol: str, ref: str) -> pd.DataFrame:
    """One row per order present in both: candidate cost, reference cost, tails."""
    a = cand[cand.policy == pol].set_index(KEY)[["cost_mbp", "cost_ticks", "stopped", "dv01_k"]]
    b = base[base.policy == ref].set_index(KEY)[["cost_mbp", "cost_ticks", "stopped"]]
    return a.join(b, how="inner", rsuffix="_ref").reset_index()


def cells(j: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (root, k), g in j.groupby(["root", "dv01_k"]):
        per_day = (g["cost_mbp_ref"] - g["cost_mbp"]).groupby(g["day"]).mean()
        sd = per_day.std(ddof=1)
        rows.append(
            {
                "root": root,
                "dv01_k": k,
                "b1_mbp": g["cost_mbp_ref"].mean(),
                "cand_mbp": g["cost_mbp"].mean(),
                "saving_mbp": per_day.mean(),
                "t_day": per_day.mean() / (sd / np.sqrt(len(per_day))) if sd > 0 else np.nan,
                "p95_ticks": g["cost_ticks"].quantile(0.95),
                "p95_ticks_b1": g["cost_ticks_ref"].quantile(0.95),
                "stop": g["stopped"].mean(),
                "stop_b1": g["stopped_ref"].mean(),
                "n": len(g),
            }
        )
    return pd.DataFrame(rows)


def mean_saving(j: pd.DataFrame, roots: list[str], days: list[str] | None = None) -> float:
    """Equal weight over contract x size cells of the mean per-order saving."""
    g = j[j.root.isin(roots)]
    if days is not None:
        g = g[g.day.isin(days)]
    if g.empty:
        return float("nan")
    return float(
        (g["cost_mbp_ref"] - g["cost_mbp"]).groupby([g["root"], g["dv01_k"]]).mean().mean()
    )


def boot(j: pd.DataFrame, roots: list[str], n: int = 2000) -> tuple[float, float]:
    g = j[j.root.isin(roots)].assign(s=lambda x: x["cost_mbp_ref"] - x["cost_mbp"])
    days = sorted(g.day.unique())
    tab = g.pivot_table(
        index=["root", "dv01_k"], columns="day", values="s", aggfunc=["sum", "count"]
    )
    s, c = (
        tab["sum"].reindex(columns=days).fillna(0).to_numpy(),
        tab["count"].reindex(columns=days).fillna(0).to_numpy(),
    )
    w = np.random.default_rng(12345).multinomial(
        len(days), np.full(len(days), 1 / len(days)), size=n
    )
    stat = ((s @ w.T) / np.maximum(c @ w.T, 1)).mean(axis=0)
    lo, hi = np.percentile(stat, [2.5, 97.5])
    return float(lo), float(hi)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="subfolder of runs/ with the candidate's *_<ROOT>.parquet files")
    ap.add_argument("name", help="candidate name without a world prefix")
    ap.add_argument(
        "--base-dir", default=os.environ.get("USTEXEC_BASE_DIR") or str(REPO / "runs" / "base2")
    )
    ap.add_argument("--allow-test", action="store_true")
    ap.add_argument("--primary", default="RK_", choices=sorted(WORLDS), help="primary world prefix")
    ap.add_argument(
        "--roots",
        nargs="+",
        default=FIFO,
        help="contracts of the primary statistic (default: FIFO)",
    )
    ap.add_argument(
        "--extra",
        nargs="*",
        default=[],
        help="extra world prefixes to print, e.g. STRESS_absorb_ (needs the same prefix on wide_never in the candidate run)",
    )
    a = ap.parse_args()
    cand, base = load(REPO / "runs" / a.folder), load(Path(a.base_dir))
    if cand.day.max() >= TEST_FROM and not a.allow_test:
        raise SystemExit("this file has test days; development days only")
    pd.set_option("display.width", 220)
    # A candidate run may repeat a reference; it must then match the base run exactly.
    for ref in (f"{a.primary}{B1}", B1):
        if ref in set(cand.policy):
            j = paired(cand, base, ref, ref)
            print(
                f"reference check {ref}: max |diff| = {(j.cost_mbp - j.cost_mbp_ref).abs().max():.6f} mbp on {len(j)} orders"
            )
    res, fails = {}, []
    main_roots = a.roots
    for pre in a.extra:  # extra stress worlds: candidate and B1 both come from the candidate run
        j = paired(cand, cand, f"{pre}{a.name}", f"{pre}{B1}")
        v = mean_saving(j, main_roots)
        print(f"\n[{pre}] extra stress: saving vs B1 {v:+.3f} mbp on {len(j)} paired orders")
        if not v >= 0:
            fails.append(f"negative in world {pre} ({v:+.3f})")
    for pre, label in WORLDS.items():
        pol = f"{pre}{a.name}"
        if pol not in set(cand.policy) or f"{pre}{B1}" not in set(base.policy):
            if pre == a.primary or pre in REQUIRED:
                fails.append(f"world missing: {pol}")
            continue
        j = paired(cand, base, pol, f"{pre}{B1}")
        j0 = paired(cand, base, pol, f"{pre}B0")
        res[pre] = j
        fifo, zt = mean_saving(j, main_roots), mean_saving(j, ["ZT"])
        b1 = float(
            j[j.root.isin(main_roots)].groupby(["root", "dv01_k"])["cost_mbp_ref"].mean().mean()
        )
        b0 = float(
            j0[j0.root.isin(main_roots)].groupby(["root", "dv01_k"])["cost_mbp_ref"].mean().mean()
        )
        cnd = float(
            j[j.root.isin(main_roots)].groupby(["root", "dv01_k"])["cost_mbp"].mean().mean()
        )
        print(
            f"\n[{pre or 'full'}]{' PRIMARY' if pre == a.primary else ''} {label}: {j.day.nunique()} days, {len(j)} paired orders"
        )
        print(
            f"  FIFO mean cost (mbp): B0 {b0:.2f}  B1 {b1:.2f}  candidate {cnd:.2f}"
            f"  | cut vs B0: B1 {100 * (1 - b1 / b0):.1f}%  candidate {100 * (1 - cnd / b0):.1f}%"
        )
        print(f"  saving vs B1 (mbp): primary contracts {fifo:+.3f}   ZT {zt:+.3f}")
        if pre in REQUIRED and fifo < 0:
            fails.append(f"negative in world {pre or 'full'} ({fifo:+.3f})")
    if a.primary in res:
        j = res[a.primary]
        lo, hi = boot(j, main_roots)
        days = sorted(j.day.unique())
        h1, h2 = (
            mean_saving(j, main_roots, days[: len(days) // 2]),
            mean_saving(j, main_roots, days[len(days) // 2 :]),
        )
        c = cells(j[j.root.isin(main_roots)])
        print(
            f"\nPRIMARY saving vs B1: {mean_saving(j, main_roots):+.3f} mbp  95% CI [{lo:+.3f}, {hi:+.3f}]"
            f"   earlier days {h1:+.3f}, later days {h2:+.3f}"
        )
        print("saving by cell (mbp):")
        print(
            c.pivot_table(index="root", columns="dv01_k", values="saving_mbp").round(3).to_string()
        )
        print("day-clustered t by cell:")
        print(c.pivot_table(index="root", columns="dv01_k", values="t_day").round(1).to_string())
        if not lo > 0:
            fails.append("primary interval not above 0")
        if not (h1 > 0 and h2 > 0):
            fails.append("a half of the days is not positive")
        bad = c[c.t_day < -2]
        if len(bad):
            fails.append(f"cells clearly worse: {[(r.root, r.dv01_k) for r in bad.itertuples()]}")
        tail = c[
            (c.p95_ticks > c.p95_ticks_b1 + 0.05 * c.p95_ticks_b1.abs() + 1e-9)
            | (c.stop > c.stop_b1 + 0.005)
        ]
        if len(tail):
            fails.append(f"tail worse: {[(r.root, r.dv01_k) for r in tail.itertuples()]}")
    print("\nVERDICT:", "PASS" if not fails else "FAIL - " + "; ".join(fails))


if __name__ == "__main__":
    main()
