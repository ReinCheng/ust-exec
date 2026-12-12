"""Fit the wave-2 'next move goes against the resting order' model per contract (development days only).

Logistic regression on standardized features (fast enough to evaluate inside the 1 ms budget).
Train on the first 13 development days, check on the last 4, then refit on all 17 and save the
coefficients for the simulator. Compares against B0's own quantity (imbalance only).
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score

from ustexec.features import FEATURES
from ustexec.mbo import REPO


def fit(x: np.ndarray, y: np.ndarray) -> tuple[LogisticRegression, np.ndarray, np.ndarray]:
    mu, sd = x.mean(axis=0), x.std(axis=0) + 1e-9
    m = LogisticRegression(C=1.0, max_iter=500)
    m.fit((x - mu) / sd, y)
    return m, mu, sd


def main(root: str) -> None:
    d = pd.read_parquet(REPO / "runs" / "flip" / f"{root}.parquet")
    d = d.replace([np.inf, -np.inf], np.nan).dropna(subset=list(FEATURES))
    if len(d) > 3_000_000:  # a random subsample is plenty for 17 coefficients
        d = d.sample(3_000_000, random_state=0)
    days = sorted(d["day"].unique())
    tr, va = d[d["day"].isin(days[:13])], d[d["day"].isin(days[13:])]
    x_cols = list(FEATURES)
    out = {
        "root": root,
        "n_train": len(tr),
        "n_valid": len(va),
        "against_rate": float(d["against"].mean()),
    }
    for name, cols in [("imbalance_only", ["imb"]), ("full", x_cols)]:
        m, mu, sd = fit(tr[cols].to_numpy(), tr["against"].to_numpy())
        p = m.predict_proba((va[cols].to_numpy() - mu) / sd)[:, 1]
        out[f"{name}_auc"] = float(roc_auc_score(va["against"], p))
        out[f"{name}_logloss"] = float(log_loss(va["against"], p))
        hi = p >= 0.85
        out[f"{name}_share_p85"] = float(hi.mean())
        out[f"{name}_hit_p85"] = float(va["against"][hi].mean()) if hi.any() else float("nan")
    m, mu, sd = fit(d[x_cols].to_numpy(), d["against"].to_numpy())
    model = {
        "features": x_cols,
        "mean": mu.tolist(),
        "scale": sd.tolist(),
        "coef": m.coef_[0].tolist(),
        "intercept": float(m.intercept_[0]),
    }
    (REPO / "runs" / "flip" / f"model_{root}.json").write_text(json.dumps(model))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    for r in sys.argv[1:]:
        main(r)
