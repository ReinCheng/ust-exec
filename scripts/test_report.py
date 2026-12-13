"""Pre-registered test read: B1 (wide_never) against B0 on the test days.

Primary statistic: equal-weight mean over the FIFO contracts (ZN, ZF, ZB, UB) x six sizes of the
percentage cut against B0; 95% interval from a block bootstrap over whole test days (2,000 draws).
"""

from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from ustexec.mbo import REPO

sys.path.insert(0, str(REPO / "scripts"))
import wave_report as wr

FIFO = ["ZN", "ZF", "ZB", "UB"]
KEY = ["day", "t_arr", "is_buy", "size"]


def day_sums(
    d: pd.DataFrame, pol: str, base: str
) -> tuple[list[tuple[str, float]], list[str], np.ndarray, np.ndarray]:
    """Per cell (contract, size) and day: summed cost of the policy and of the baseline (paired orders)."""
    days = sorted(d["day"].unique())
    cells, sp, sb = [], [], []
    for (root, k), g in d.groupby(["root", "dv01_k"]):
        w = g.pivot_table(index=KEY, columns="policy", values="cost_bp")[[pol, base]].dropna()
        agg = w.groupby(level="day").sum().reindex(days).fillna(0.0)
        cells.append((root, k))
        sp.append(agg[pol].to_numpy())
        sb.append(agg[base].to_numpy())
    return cells, days, np.array(sp), np.array(sb)


def main(path: str = "test", pol: str = "wide_never", base: str = "B0") -> None:
    d = wr.load(path)
    cells, days, sp, sb = day_sums(d, pol, base)
    cut = 100 * (1 - sp.sum(axis=1) / sb.sum(axis=1))
    table = pd.Series(cut, index=pd.MultiIndex.from_tuples(cells, names=["root", "dv01_k"]))
    fifo = np.array([c[0] in FIFO for c in cells])
    rng = np.random.default_rng(12345)
    w = rng.multinomial(len(days), np.full(len(days), 1 / len(days)), size=2000)  # day weights
    boot = 100 * (1 - (sp[fifo] @ w.T) / (sb[fifo] @ w.T))  # cells x draws
    lo, hi = np.percentile(boot.mean(axis=0), [2.5, 97.5])
    print(f"{path}: {pol} vs {base}, {len(days)} days")
    print(
        f"PRIMARY (FIFO {fifo.sum()} cells, equal weight): {cut[fifo].mean():.1f}%  95% CI [{lo:.1f}, {hi:.1f}]"
    )
    zt = ~fifo
    if zt.any():
        bz = boot_zt = 100 * (1 - (sp[zt] @ w.T) / (sb[zt] @ w.T))
        print(
            f"ZT (pro-rata model): {cut[zt].mean():.1f}%  95% CI {np.percentile(bz.mean(axis=0), [2.5, 97.5]).round(1)}"
        )
        del boot_zt
    print("By cell (% cut):")
    print(table.unstack().round(1).to_string())
    r = wr.report(d)
    print("Day-clustered t by cell:")
    print(
        r[r.policy == pol]
        .pivot_table(index="root", columns="dv01_k", values="t_day")
        .round(1)
        .to_string()
    )
    for stress in ("STRESS_noadv", "STRESS_noxadd", "STRESS_h50", "XA50"):
        sp_name, sb_name = f"{stress}_{pol}", f"{stress}_{base}"
        if sp_name in d["policy"].unique():
            c2, _, a, b = day_sums(d, sp_name, sb_name)
            f2 = np.array([c[0] in FIFO for c in c2])
            print(f"{stress}: FIFO cut {100 * (1 - a.sum(axis=1) / b.sum(axis=1))[f2].mean():.1f}%")


if __name__ == "__main__":
    main(*sys.argv[1:])
