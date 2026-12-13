"""Cost of B0, B1 and one candidate by order size in every fill-rule world, with the candidate's
saving against B1 and its day-bootstrap interval in each world (the scorecard gives the interval
for the primary world only).

  uv run --locked python scripts/world_table.py follow follow_t
  uv run --locked python scripts/world_table.py adverse follow_t --worlds ADV_ --refs-in-run

Orders are paired with the references (root, day, arrival, side, size). Cells are contract x size;
rows are equal-weight means over the FIFO contracts (ZT, pro rata, is printed apart). Costs are
against the arrival weighted mid, in mbp (thousandths of a bp). Development days only.
"""

from __future__ import annotations

import argparse
import os
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from beat_b1 import B1, FIFO, KEY, TARGETS, TEST_FROM, load
from replay_b0 import WORLDS

warnings.filterwarnings("ignore", category=FutureWarning)
COLS = ["cost_mbp", "cost_ticks", "stopped", "dur_s"]


def trio(cand: pd.DataFrame, base: pd.DataFrame, pre: str, name: str) -> pd.DataFrame:
    """One row per order: the candidate, B1 and B0 in world ``pre``."""
    c = cand[cand.policy == pre + name].set_index(KEY)[[*COLS, "dv01_k"]]
    b1 = base[base.policy == pre + B1].set_index(KEY)[COLS].add_suffix("_b1")
    b0 = base[base.policy == pre + "B0"].set_index(KEY)[COLS].add_suffix("_b0")
    return c.join(b1, how="inner").join(b0, how="inner").reset_index()


def boot(j: pd.DataFrame, col: str, n: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    """Equal-weight mean over contract x size cells of ``col``; 95% interval resampling days."""
    cell = j.groupby(["day", "root", "dv01_k"])[col].mean().unstack("day")  # cells x days
    days = cell.columns.to_numpy()
    rng = np.random.default_rng(seed)
    v = cell.to_numpy()
    draws = [
        np.nanmean(np.nanmean(v[:, rng.integers(0, len(days), len(days))], axis=1))
        for _ in range(n)
    ]
    lo, hi = np.percentile(draws, [2.5, 97.5])
    return float(np.nanmean(np.nanmean(v, axis=1))), float(lo), float(hi)


def table(j: pd.DataFrame, label: str, vs: str = "B1") -> None:
    ref = j.cost_mbp_b1 if vs == "B1" else j.cost_mbp_b0
    j = j.assign(
        sav=ref - j.cost_mbp, sav1=j.cost_mbp_b1 - j.cost_mbp, sav0=j.cost_mbp_b0 - j.cost_mbp
    )
    rows = []
    for k in TARGETS:
        g = j[j.dv01_k == k]
        if g.empty:
            continue
        m = g.groupby("root")[["cost_mbp_b0", "cost_mbp_b1", "cost_mbp"]].mean().mean()
        s, lo, hi = boot(g, "sav")
        r_ = vs.lower()
        sd = g.groupby("root")[[f"cost_ticks_{r_}", "cost_ticks"]].std().mean()
        du = g.groupby("root")[[f"dur_s_{r_}", "dur_s"]].mean().mean()
        st = g.groupby("root")[[f"stopped_{r_}", "stopped"]].mean().mean()
        rows.append(
            {
                "dv01_k": k,
                "B0": m.cost_mbp_b0,
                "B1": m.cost_mbp_b1,
                "cand": m.cost_mbp,
                "B1 cut%": 100 * (1 - m.cost_mbp_b1 / m.cost_mbp_b0),
                "cand cut%": 100 * (1 - m.cost_mbp / m.cost_mbp_b0),
                f"saving vs {vs}": s,
                "lo": lo,
                "hi": hi,
                "sd chg%": 100 * (sd.cost_ticks / sd[f"cost_ticks_{r_}"] - 1),
                "time chg%": 100 * (du.dur_s / du[f"dur_s_{r_}"] - 1),
                "stop chg pp": 100 * (st.stopped - st[f"stopped_{r_}"]),
            }
        )
    s, lo, hi = boot(j, "sav1")
    s0, lo0, hi0 = boot(j, "sav0")
    print(f"\n[{label}] {j.day.nunique()} days, {len(j)} paired orders")
    print(pd.DataFrame(rows).set_index("dv01_k").round(2).to_string())
    print(
        f"  all sizes: saving vs B1 {s:+.3f} [{lo:+.3f}, {hi:+.3f}] mbp;  vs B0 {s0:+.3f} [{lo0:+.3f}, {hi0:+.3f}]"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("folder", help="folder under runs/ with the candidate's *_<ROOT>.parquet files")
    ap.add_argument("name", help="candidate name without the world prefix")
    ap.add_argument("--base-dir", default=os.environ.get("USTEXEC_BASE_DIR", "runs/base2"))
    ap.add_argument(
        "--worlds", nargs="*", default=None, help="world prefixes (default: all of WORLDS)"
    )
    ap.add_argument(
        "--refs-in-run", action="store_true", help="B0 and B1 come from the candidate run"
    )
    ap.add_argument("--zt", action="store_true", help="also print ZT")
    ap.add_argument(
        "--vs", default="B1", choices=["B1", "B0"], help="reference of the by-size columns"
    )
    ap.add_argument("--allow-test", action="store_true", help="pre-registered test-day read only")
    a = ap.parse_args()
    cand = load(Path("runs") / a.folder)
    base = cand if a.refs_in_run else load(Path(a.base_dir))
    if (cand.day.astype(str) >= TEST_FROM).any() and not a.allow_test:
        raise SystemExit("test days in the candidate run: this table is for development days only")
    for pre in a.worlds if a.worlds is not None else list(WORLDS):
        j = trio(cand, base, pre, a.name)
        if j.empty:
            print(f"\n[{pre or 'full'}] no paired orders")
            continue
        table(
            j[j.root.isin(FIFO)], f"{pre or 'full'} FIFO4: {WORLDS.get(pre, 'extra world')}", a.vs
        )
        if a.zt and (j.root == "ZT").any():
            table(j[j.root == "ZT"], f"{pre or 'full'} ZT", a.vs)


if __name__ == "__main__":
    main()
