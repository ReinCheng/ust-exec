"""Stage D of the adv study: cross-fitted probability files for the replay's external-signal hook.

For a development day, each contract and each target, one value per exchange event for a resting
bid (``p_bid``) and a resting ask (``p_ask``), aligned with ``sim.run``'s event counter
(SPEC.md): runs/adv/probs/{day}_{root}_{target}.npz (float32). The day is scored by the fold model
that never saw it (runs/adv/models/folds.json).

The model is evaluated at every event inside [07:55, 15:35) New York at which the top of book
(best prices or sizes) changed; between two such events the last value is carried forward (it
was computed from earlier records only, so the carry is causal); outside the window, and while
the book is one-sided, locked or crossed, the value is 0. The replay takes decisions only when
the top of book changes or on its own timers, and no order is alive outside the window.

  run <model> <target,...> <day> [<day> ...]
"""

from __future__ import annotations

import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adv_features import FEATURES, ROOTS, Day, tob_changed

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO

ADV = REPO / "runs" / "adv"
MODELS = ADV / "models"
PROBS = ADV / "probs"
CHUNK = 400_000
KEEP = ("run2", "a5", "next")  # targets written for the replay (disk: ~170 MB per target and day)


class Predictor:
    def __init__(self, model: str, targets: list[str], fold: int) -> None:
        self.model, self.targets = model, targets
        if model == "gbm":
            import lightgbm as lgb

            self.b = {
                t: lgb.Booster(model_file=str(MODELS / f"gbm_{t}_f{fold}.txt")) for t in targets
            }
        elif model == "mlp":
            import torch
            from adv_models import MLP_TARGETS, mlp_net

            torch.set_num_threads(3)
            ck = torch.load(MODELS / f"mlp_f{fold}.pt", weights_only=False)
            self.net = mlp_net(len(FEATURES), len(MLP_TARGETS))
            self.net.load_state_dict(ck["state"])
            self.net.eval()
            self.mu, self.sd = ck["mu"], ck["sd"]
            self.cols = [MLP_TARGETS.index(t) for t in targets]
        else:
            self.sk = {}
            for t in targets:
                obj = pickle.loads((MODELS / f"{model}_{t}.pkl").read_bytes())
                self.sk[t] = (obj["cols"], obj["folds"][fold])

    def __call__(self, X: np.ndarray) -> dict[str, np.ndarray]:
        if self.model == "gbm":
            return {t: b.predict(X, num_threads=3).astype(np.float32) for t, b in self.b.items()}
        if self.model == "mlp":
            import torch

            Z = np.nan_to_num(np.clip((X - self.mu) / self.sd, -8, 8)).astype(np.float32)
            with torch.no_grad():
                P = torch.sigmoid(self.net(torch.from_numpy(Z))).numpy()
            return {
                t: P[:, c].astype(np.float32) for t, c in zip(self.targets, self.cols, strict=True)
            }
        out = {}
        for t, (cols, (sc, m)) in self.sk.items():
            ix = [FEATURES.index(c) for c in cols]
            out[t] = m.predict_proba(sc(X[:, ix].astype(np.float64)))[:, 1].astype(np.float32)
        return out


def write_day(model: str, targets: list[str], day: str) -> None:
    if day not in dev_days():
        raise ValueError("development days only")
    fold = json.loads((MODELS / "folds.json").read_text())[day]
    pred = Predictor(model, targets, fold)
    D = Day(day)
    PROBS.mkdir(parents=True, exist_ok=True)
    for r in ROOTS:
        d = D.z[r]
        n_ev = int(d["n_ev"])
        valid = d["ba"] > d["bb"]
        chg = tob_changed(d) | ~valid
        chg[0] = True
        idx = np.flatnonzero(chg & valid)
        vals = {
            t: (np.zeros(len(d["ts"]), np.float32), np.zeros(len(d["ts"]), np.float32))
            for t in targets
        }
        for i in range(0, len(idx), CHUNK):
            sub = idx[i : i + CHUNK]
            for k, sgn in ((0, 1), (1, -1)):
                P = pred(D.features(r, sub, np.full(len(sub), sgn, dtype=np.int64)))
                for t in targets:
                    vals[t][k][sub] = P[t]
        # carry the last evaluated value to events where the top of book did not change
        pos = np.arange(len(d["ts"]))
        last = np.maximum.accumulate(np.where(chg, pos, 0))
        for t in targets:
            out = []
            for k in (0, 1):
                v = vals[t][k][last]
                v[~valid] = 0.0
                full = np.zeros(n_ev, np.float32)
                full[d["ev"]] = v
                out.append(full)
            np.savez(PROBS / f"{day}_{r}_{t}.npz", p_bid=out[0], p_ask=out[1], model=model)


def main(argv: list[str]) -> int:
    if argv[0] != "run":
        print(__doc__)
        return 2
    model, targets = argv[1], argv[2].split(",")
    for day in argv[3:]:
        t0 = time.time()
        write_day(model, targets, day)
        print(day, model, ",".join(targets), f"{time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
