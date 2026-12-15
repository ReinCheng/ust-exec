"""Checks of the adv study.

causal <day> [n=300]   every feature of an event is unchanged when all four contracts' records
                       after that event's receive time are deleted (no look-ahead)
align  <day>           the probability files have one value per exchange event of sim.run
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adv_features import FEATURES, ROOTS, Day

from ustexec.mbo import REPO, load_day


def causal(day: str, n: int = 300) -> None:
    D = Day(day)
    rng = np.random.default_rng(1)
    worst = 0.0
    for r in ROOTS:
        d = D.z[r]
        idx = np.sort(rng.choice(np.flatnonzero(d["ba"] > d["bb"]), size=n, replace=False))
        s = np.where(rng.random(n) < 0.5, 1, -1)
        full = D.features(r, idx, s)
        for j, (i, sg) in enumerate(zip(idx, s, strict=True)):
            t = d["ts"][i]
            T = copy.copy(D)
            T.z = {}
            for rr in ROOTS:
                keep = np.searchsorted(D.z[rr]["ts"], t, side="right")
                if rr == r:
                    keep = i + 1  # the event itself and everything before it in feed order
                T.z[rr] = {
                    k: (
                        v[:keep]
                        if isinstance(v, np.ndarray)
                        and v.ndim == 1
                        and len(v) == len(D.z[rr]["ts"])
                        else v
                    )
                    for k, v in D.z[rr].items()
                }
            cut = T.features(r, np.array([i]), np.array([sg]))
            diff = np.nanmax(np.abs(cut[0] - full[j]))
            if diff > worst:
                worst = float(diff)
            if diff > 1e-5:
                bad = [FEATURES[k] for k in np.flatnonzero(np.abs(cut[0] - full[j]) > 1e-5)]
                print("LOOK-AHEAD", r, i, bad)
                return
    print(
        f"{day}: {4 * n} events, {len(FEATURES)} features, largest difference after truncation {worst:.2e}"
    )


def align(day: str) -> None:
    for r in ROOTS:
        recs = load_day(day, f"{r}.v.0").recs
        n_ev = int((recs["flags"] & 128).astype(bool).sum())
        for p in sorted((REPO / "runs" / "adv" / "probs").glob(f"{day}_{r}_*.npz")):
            z = np.load(p)
            ok = len(z["p_bid"]) == n_ev == len(z["p_ask"])
            print(
                p.name,
                n_ev,
                "OK" if ok else "MISMATCH",
                f"share > 0: {np.mean(z['p_bid'] > 0):.3f}",
            )


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "causal":
        causal(a[1], int(a[2]) if len(a) > 2 else 300)
    elif a[0] == "align":
        align(a[1])
    else:
        print(__doc__)
