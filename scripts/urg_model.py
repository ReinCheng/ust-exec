"""urg: cross-fitted direction forecasts of the mid (10 s, 30 s, 60 s, 5 min) and their quality.

Reads ``runs/urg/feat/{day}.parquet`` (``urg_features.py``). One model per contract and horizon,
cross-fitted by day: the 17 development days are cut into 6 blocks of consecutive days and each
block is scored by models fitted on the other five, so no day is scored by a model that saw it.
Training rows: one grid point in four (2 s apart; logistic: 4 s), 08:00-15:05 New York.

Models
- ``ridge``: ridge regression of y_h (ticks) on standardised, clipped features;
- ``logit``: logistic regression of 1{y_h >= +1 tick} and of 1{y_h <= -1 tick};
- ``lgb``: LightGBM regression of y_h (L2), 150 trees of 31 leaves, learning rate 0.05.

Outputs (out of fold, every 500 ms grid point): ``runs/urg/pred/{root}.parquet`` with columns
day, t, y{h}, ridge{h}, lgb{h}, pup{h}, pdn{h}; quality tables ``runs/urg/quality.csv`` (per day)
and ``runs/urg/calib.csv``.
Schemes: ``block`` (above), ``purge`` (the day just before and after the held-out block is
also left out of training; the primary forecast of the replays), ``fwd`` (only earlier days,
with a one-day gap; the first block has no forecast).
Usage: mlpy urg_model.py fit [root[:scheme] ...] | quality [scheme]
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import roc_auc_score

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO

FEAT = REPO / "runs/urg/feat"
PRED = REPO / "runs/urg/pred"
H_S = (10, 30, 60, 300)
N_BLOCKS = 6
ROOTS = ("ZN", "ZF", "ZB", "UB", "ZT")
LGB_PARAMS = {
    "objective": "regression",
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_data_in_leaf": 1000,
    "feature_fraction": 0.7,
    "bagging_fraction": 0.7,
    "bagging_freq": 1,
    "lambda_l2": 10.0,
    "num_threads": 1,
    "verbose": -1,
    "seed": 0,
}
N_TREES = 150


def blocks() -> dict[str, int]:
    days = dev_days()
    edges = np.linspace(0, len(days), N_BLOCKS + 1).round().astype(int)
    return {d: b for b in range(N_BLOCKS) for d in days[edges[b] : edges[b + 1]]}


def load(root: str) -> pd.DataFrame:
    parts = []
    for d in dev_days():
        x = pd.read_parquet(FEAT / f"{d}.parquet")
        x = x[x["root"] == root].drop(columns="root")
        parts.append(x.assign(day=d))
    return pd.concat(parts, ignore_index=True)


def train_mask(blk_day: np.ndarray, day_idx: np.ndarray, b: int, scheme: str) -> np.ndarray:
    """Days a fold-b model may train on. ``block``: every other block; ``purge``: and not the day
    just before or after the block; ``fwd``: only blocks before b, without the day just before."""
    test = np.flatnonzero(blk_day == b)
    lo, hi = test.min(), test.max()
    if scheme == "block":
        return blk_day != b
    if scheme == "purge":
        return (day_idx < lo - 1) | (day_idx > hi + 1)
    if scheme == "fwd":
        return day_idx < lo - 1
    raise ValueError(scheme)


def fit_root(job: str) -> str:
    root, _, scheme = job.partition(":")
    scheme = scheme or "block"
    df = load(root)
    feats = [c for c in df.columns if c not in ("t", "day") and not c.startswith("y")]
    feats = [c for c in feats if not c.startswith(f"x{root}_")]
    blk = df["day"].map(blocks()).to_numpy()
    days = dev_days()
    day_idx = df["day"].map({d: i for i, d in enumerate(days)}).to_numpy()
    blk_day = np.array([blocks()[d] for d in days])
    allowed = {b: train_mask(blk_day, np.arange(len(days)), b, scheme) for b in range(N_BLOCKS)}
    # every fourth grid point (2 s) is a training row; the 500 ms grid is scored
    train_row = np.arange(len(df)) % 4 == 0
    x_all = df[feats].to_numpy(np.float64)
    x_all = np.where(np.isfinite(x_all), x_all, 0.0)
    out = df[["day", "t", *[f"y{h}" for h in H_S]]].copy()
    for h in H_S:
        y = df[f"y{h}"].to_numpy(np.float64)
        for name in ("ridge", "lgb", "pup", "pdn"):
            out[f"{name}{h}"] = np.nan
        for b in range(N_BLOCKS):
            tr = allowed[b][day_idx] & train_row & np.isfinite(y)
            te = blk == b
            if tr.sum() < 1000:
                continue  # fwd: no earlier days to train on
            mu, sd = x_all[tr].mean(0), x_all[tr].std(0) + 1e-9
            z_tr = np.clip((x_all[tr] - mu) / sd, -5, 5)
            z_te = np.clip((x_all[te] - mu) / sd, -5, 5)
            r = Ridge(alpha=100.0).fit(z_tr, y[tr])
            out.loc[te, f"ridge{h}"] = r.predict(z_te)
            sub = tr & (np.arange(len(df)) % 8 == 0)  # logistic on one point in 4 s
            z_sub = np.clip((x_all[sub] - mu) / sd, -5, 5)
            for name, lab in (("pup", y[sub] >= 1), ("pdn", y[sub] <= -1)):
                lr = LogisticRegression(alpha=20.0, max_iter=100).fit(z_sub, lab)
                out.loc[te, f"{name}{h}"] = lr.predict_proba(z_te)[:, 1]
            ds = lgb.Dataset(x_all[tr], y[tr], free_raw_data=True)
            m = lgb.train(LGB_PARAMS, ds, N_TREES)
            out.loc[te, f"lgb{h}"] = m.predict(x_all[te], num_threads=1)
            if b == 0 and scheme == "purge":
                imp = pd.Series(m.feature_importance("gain"), index=feats).nlargest(12)
                imp.to_csv(REPO / f"runs/urg/importance_{root}_{h}.csv")
        print(root, h, "done", flush=True)
    folder = PRED if scheme == "block" else PRED.with_name(f"pred_{scheme}")
    folder.mkdir(parents=True, exist_ok=True)
    flt = out.select_dtypes("float64").columns
    out[flt] = out[flt].astype(np.float32)
    out.to_parquet(folder / f"{root}.parquet", index=False)
    return root


def quality(scheme: str = "block") -> None:
    rows, cal = [], []
    folder = PRED if scheme == "block" else PRED.with_name(f"pred_{scheme}")
    for root in ROOTS:
        path = folder / f"{root}.parquet"
        if not path.exists():
            continue
        p = pd.read_parquet(path)
        p = p[np.arange(len(p)) % 2 == 0]  # the 1 s grid
        for h in H_S:
            q = p[np.isfinite(p[f"y{h}"]) & np.isfinite(p[f"lgb{h}"])]
            for d, g in q.groupby("day"):
                y = g[f"y{h}"].to_numpy(np.float64)
                row = {"root": root, "h": h, "day": d, "n": len(g)}
                for m in ("ridge", "lgb"):
                    s = g[f"{m}{h}"].to_numpy(np.float64)
                    row[f"ic_{m}"] = np.corrcoef(s, y)[0, 1]
                    row[f"ric_{m}"] = pd.Series(s).corr(pd.Series(y), method="spearman")
                    nz = y != 0
                    row[f"hit_{m}"] = float((np.sign(s[nz]) == np.sign(y[nz])).mean())
                    up, dn = y >= 1, y <= -1
                    row[f"auc_up_{m}"] = roc_auc_score(up, s) if 0 < up.sum() < len(y) else np.nan
                    row[f"auc_dn_{m}"] = roc_auc_score(dn, -s) if 0 < dn.sum() < len(y) else np.nan
                for name, lab in (("pup", y >= 1), ("pdn", y <= -1)):
                    s = g[f"{name}{h}"].to_numpy(np.float64)
                    row[f"auc_{name}_logit"] = (
                        roc_auc_score(lab, s) if 0 < lab.sum() < len(y) else np.nan
                    )
                row["share_up1"] = float((y >= 1).mean())
                row["share_dn1"] = float((y <= -1).mean())
                row["sd_y"] = float(y.std())
                rows.append(row)
            for m in ("ridge", "lgb"):
                s = q[f"{m}{h}"].to_numpy(np.float64)
                y = q[f"y{h}"].to_numpy(np.float64)
                edges = np.quantile(s, np.linspace(0, 1, 11))
                b = np.clip(np.searchsorted(edges, s, "right") - 1, 0, 9)
                for k in range(10):
                    sel = b == k
                    cal.append(
                        {
                            "root": root,
                            "h": h,
                            "model": m,
                            "decile": k + 1,
                            "pred": float(s[sel].mean()),
                            "real": float(y[sel].mean()),
                            "n": int(sel.sum()),
                        }
                    )
                slope = np.polyfit(s, y, 1)[0]
                cal.append(
                    {
                        "root": root,
                        "h": h,
                        "model": m,
                        "decile": 0,
                        "pred": slope,
                        "real": np.nan,
                        "n": len(s),
                    }
                )
    out = pd.DataFrame(rows)
    out.to_csv(REPO / f"runs/urg/quality_{scheme}.csv", index=False)
    pd.DataFrame(cal).to_csv(REPO / f"runs/urg/calib_{scheme}.csv", index=False)
    cols = [c for c in out.columns if c.startswith(("ic_", "ric_", "hit_", "auc_"))]
    print(out.groupby(["root", "h"])[cols].mean().round(3).to_string())


def beyond(scheme: str = "purge") -> None:
    """Forecast quality against the weighted mid (the cost benchmark) instead of the mid: target
    mid(t + h) - microprice(t), forecast minus the microprice offset; mean of daily ICs with a
    95% interval over days (4,000 resamples of whole days)."""
    folder = PRED if scheme == "block" else PRED.with_name(f"pred_{scheme}")
    rng = np.random.default_rng(0)
    rows = []
    for root in ROOTS:
        path = folder / f"{root}.parquet"
        if not path.exists():
            continue
        p = pd.read_parquet(path)
        off = pd.concat(
            [
                pd.read_parquet(FEAT / f"{d}.parquet", columns=["root", "t", "o_micro_off"])
                .query("root == @root")
                .assign(day=d)
                for d in dev_days()
            ],
            ignore_index=True,
        )
        p = p.merge(off[["day", "t", "o_micro_off"]], on=["day", "t"], how="left")
        p = p[np.arange(len(p)) % 2 == 0]
        for h in H_S:
            q = p[np.isfinite(p[f"y{h}"]) & np.isfinite(p[f"lgb{h}"])]
            for m in ("ridge", "lgb"):
                ics, ics_mid = [], []
                for _, g in q.groupby("day"):
                    y = g[f"y{h}"].to_numpy(np.float64)
                    s_ = g[f"{m}{h}"].to_numpy(np.float64)
                    o = g["o_micro_off"].to_numpy(np.float64)
                    ics_mid.append(np.corrcoef(s_, y)[0, 1])
                    ics.append(np.corrcoef(s_ - o, y - o)[0, 1])
                a, b = np.array(ics), np.array(ics_mid)
                bs = a[rng.integers(len(a), size=(4000, len(a)))].mean(1)
                bm = b[rng.integers(len(b), size=(4000, len(b)))].mean(1)
                rows.append(
                    {
                        "root": root,
                        "h": h,
                        "model": m,
                        "ic_mid": b.mean(),
                        "ic_mid_lo": np.quantile(bm, 0.025),
                        "ic_mid_hi": np.quantile(bm, 0.975),
                        "ic_vs_micro": a.mean(),
                        "lo": np.quantile(bs, 0.025),
                        "hi": np.quantile(bs, 0.975),
                        "days_pos": int((a > 0).sum()),
                    }
                )
    out = pd.DataFrame(rows)
    out.to_csv(REPO / f"runs/urg/beyond_{scheme}.csv", index=False)
    print(out.round(3).to_string())


def main(argv: list[str]) -> None:
    if argv[0] == "fit":
        roots = argv[1:] or list(ROOTS)
        with ProcessPoolExecutor(int(__import__("os").environ.get("URG_NPROC", "2"))) as ex:
            for r in ex.map(fit_root, roots):
                print(r, "saved", flush=True)
    elif argv[0] == "beyond":
        beyond(argv[1] if len(argv) > 1 else "purge")
    elif argv[0] == "quality":
        quality(argv[1] if len(argv) > 1 else "block")


if __name__ == "__main__":
    main(sys.argv[1:])
