"""Train the 10 ms race model per contract, two folds by development day (odd / even index)."""

from __future__ import annotations

import pickle
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score

from ustexec.features import FEATURES
from ustexec.mbo import REPO

H_MS = 10.0


def main(root: str) -> None:
    d = pd.read_parquet(REPO / "runs" / "flip" / f"{root}.parquet")
    d = d.replace([np.inf, -np.inf], np.nan).dropna(subset=list(FEATURES))
    d["y"] = ((d["against"] == 1) & (d["ms_to_move"] <= H_MS)).astype(np.int8)
    days = sorted(d["day"].unique())
    folds = {day: i % 2 for i, day in enumerate(days)}
    d["fold"] = d["day"].map(folds)
    models = {}
    for f in (0, 1):
        tr = d[d["fold"] != f]
        if len(tr) > 3_000_000:
            tr = tr.sample(3_000_000, random_state=f)
        m = HistGradientBoostingClassifier(max_iter=200, max_depth=6, learning_rate=0.1)
        m.fit(tr[list(FEATURES)].to_numpy(np.float32), tr["y"])
        va = d[d["fold"] == f].sample(min(1_000_000, int((d["fold"] == f).sum())), random_state=9)
        p = m.predict_proba(va[list(FEATURES)].to_numpy(np.float32))[:, 1]
        hi = va["imb"].to_numpy() >= 0.7
        print(
            root,
            "fold",
            f,
            "AUC",
            round(roc_auc_score(va["y"], p), 4),
            "AUC imb>=0.7",
            round(roc_auc_score(va["y"][hi], p[hi]), 4),
            "base",
            round(va["y"].mean(), 4),
        )
        models[f] = m
    out = {"folds": folds, "models": models, "h_ms": H_MS, "features": list(FEATURES)}
    (REPO / "runs" / "flip" / f"race_{root}.pkl").write_bytes(pickle.dumps(out))


if __name__ == "__main__":
    for r in sys.argv[1:]:
        main(r)
