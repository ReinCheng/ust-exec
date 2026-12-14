"""50% hurdle on stored development replays. No test or private inputs.

The in-sample minimum is an optimistic diagnostic for a restricted policy class.
Forward evaluation fits a new partition on strictly earlier days only.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ustexec.entry import FRESH, HOLD, entry_rule
from ustexec.mbo import REPO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from entry_analysis import DEV, KEY, interval, labels, order_keys

CHOICES = ["B1", FRESH, HOLD, "B0"]


def fit(share: np.ndarray, costs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Minimum sum over <=3 contiguous bands, one complete arm per band, ties indivisible."""
    levels, inv = np.unique(share, return_inverse=True)
    totals = np.zeros((len(levels), costs.shape[1]))
    np.add.at(totals, inv, costs)
    prefix = np.vstack((np.zeros(costs.shape[1]), totals.cumsum(axis=0)))
    # DP[r,j] = min_{a,i<=j} DP[r-1,i] + prefix[j,a] - prefix[i,a].
    # Keep the chosen arm at every j. Recover its i by a prefix minimum on backtracking.
    values = [np.full(len(prefix), np.inf)]
    values[0][0] = 0
    trace = []
    for _ in range(3):
        candidates = prefix + np.minimum.accumulate(values[-1][:, None] - prefix, axis=0)
        values.append(candidates.min(axis=1))
        trace.append(candidates.argmin(axis=1))
    end = len(levels)
    bounds = []
    actions = []
    for r in reversed(range(3)):
        a = trace[r][end]
        start = int(np.argmin(values[r][: end + 1] - prefix[: end + 1, a]))
        if start < end:
            bounds.append(levels[end - 1])
            actions.append(a)
        end = start
    return np.array(bounds[::-1][:-1]), np.array(actions[::-1])


def predict(model: tuple[np.ndarray, np.ndarray], s: np.ndarray) -> np.ndarray:
    bounds, arms = model
    return np.asarray(arms[np.searchsorted(bounds, s, side="left")])


def forward(share: np.ndarray, costs: np.ndarray, days: np.ndarray, warmup: int = 5) -> np.ndarray:
    arm = np.full(len(days), -1)
    for day in np.unique(days)[warmup:]:
        train = days < day
        arm[days == day] = predict(fit(share[train], costs[train]), share[days == day])
    return arm


def score(
    cell: str, name: str, base: np.ndarray, c: np.ndarray, days: np.ndarray
) -> dict[str, object]:
    daily = pd.DataFrame({"base": base, "c": c}).groupby(days).mean()
    lo, hi = interval((daily["c"] - daily["base"] * 0.5).to_numpy())
    return {
        "cell": cell,
        "rule": name,
        "n": len(c),
        "base_ticks": base.mean(),
        "cost_ticks": c.mean(),
        "cut_pct": 100 * (1 - c.mean() / base.mean()),
        "gap_ticks": c.mean() - 0.5 * base.mean(),
        "lo_ticks": lo,
        "hi_ticks": hi,
        "tail2_pct": 100 * (c >= 2).mean(),
    }


def evaluate() -> pd.DataFrame:
    out = []
    keys = None
    for tag in ["RK_1k", "RK_2.5k", "RK_5k", "R0_1k"]:
        df = pd.read_parquet(DEV / f"orders_{tag}_1m_exch_exact_naf.parquet")
        if keys is None:
            keys = order_keys(df)
            s, _ = labels(keys)
        w = df.pivot(index=KEY, columns="rule", values="cost_ticks")
        if not w.index.equals(pd.MultiIndex.from_frame(keys)) or w.isna().any().any():
            raise ValueError("missing or misaligned orders")
        base = w["B0"].to_numpy()
        days = keys["day"].to_numpy()
        matrix = w[CHOICES].to_numpy()
        idx = np.arange(len(w))
        for name in ["B1", FRESH, HOLD, "hyst180q25", "hyst180q40"]:
            out.append(score(tag, name, base, w[name].to_numpy(), days))
        for name, hold in [("Balanced", False), ("Split", True)]:
            arm = pd.Index(CHOICES).get_indexer(pd.Index(entry_rule(s, hold_thin=hold)))
            if (arm < 0).any():
                raise ValueError("unknown arm")
            out.append(score(tag, name, base, matrix[idx, arm], days))
        for kind in ["pooled", "root"]:
            groups = keys["root"].to_numpy() if kind == "root" else np.zeros(len(w))
            fitted = np.full(len(w), -1)
            rolled = np.full(len(w), -1)
            for g in np.unique(groups):
                m = groups == g
                fitted[m] = predict(fit(s[m], matrix[m]), s[m])
                rolled[m] = forward(s[m], matrix[m], days[m])
            out.append(score(tag, f"min_{kind}", base, matrix[idx, fitted], days))
            valid = rolled >= 0
            out.append(
                score(
                    tag,
                    f"forward_{kind}",
                    base[valid],
                    matrix[idx[valid], rolled[valid]],
                    days[valid],
                )
            )
        for name in ("B1", "Balanced", "Split"):
            arms = (
                entry_rule(s, hold_thin=name == "Split") if name != "B1" else np.full(len(s), "B1")
            )
            pos = pd.Index(CHOICES).get_indexer(pd.Index(arms))
            out.append(
                score(
                    tag, f"last12_{name}", base[valid], matrix[idx[valid], pos[valid]], days[valid]
                )
            )
    return pd.DataFrame(out)


if __name__ == "__main__":
    results = evaluate()
    print(results.round(6).to_string(index=False))
    results.to_csv(REPO / "runs/half_cost_dev.csv", index=False)
