"""Stage C of the adv study: models of "will the market move against a resting order".

Training rows: runs/adv/sample/{day}.parquet (adv_features.py), 17 development days, ZN ZF ZB UB.
Cross-fitting by day: 6 folds of consecutive days (3,3,3,3,3,2); a day is scored only by a model
fitted on the other five folds. Models:

- imb: logistic regression on the touch imbalance own / (own + far) alone (what B0's trigger
  approximates);
- lr: logistic regression on every feature (standardised, clipped at 8 sd);
- gbm: LightGBM (binary, 63 leaves, learning rate 0.08, 250 rounds, row and column sampling);
- mlp: a torch network (83-256-128-64, SiLU, dropout 0.1), one head per target, trained on all
  targets at once with masked cross-entropy (Adam, 6 epochs, batch 2048).

  fit <model> <target,...>      out-of-fold predictions runs/adv/oof/{model}_{target}.parquet and
                                fold models in runs/adv/models/ (mlp: all targets at once)
  report                        metrics of every oof file: AUC, log loss, Brier, calibration
                                deciles, precision at the top 1/5/10% against the base rate,
                                pooled and per contract, with per-day AUC differences against imb
  groups <target,...>           LightGBM (smaller: 31 leaves, 150 rounds, 30% of the rows, 3 folds
                                of consecutive days) with each feature group dropped, and with
                                imbalance plus each group alone
"""

from __future__ import annotations

import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adv_features import FEATURES, GROUPS, ROOTS

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO

ADV = REPO / "runs" / "adv"
OOF = ADV / "oof"
MODELS = ADV / "models"
N_FOLD = 6


def folds() -> dict[str, int]:
    days = sorted(dev_days())
    sizes = [3, 3, 3, 3, 3, 2]
    out, i = {}, 0
    for f, n in enumerate(sizes):
        for d in days[i : i + n]:
            out[d] = f
        i += n
    return out


def load() -> pd.DataFrame:
    parts = [pd.read_parquet(ADV / "sample" / f"{d}.parquet") for d in sorted(dev_days())]
    df = pd.concat(parts, ignore_index=True)
    df["fold"] = df["day"].map(folds()).astype(np.int8)
    return df


class Scaler:
    def __init__(self, X: np.ndarray) -> None:
        self.mu = np.nanmean(X, axis=0)
        self.sd = np.nanstd(X, axis=0)
        self.sd[self.sd < 1e-9] = 1.0

    def __call__(self, X: np.ndarray) -> np.ndarray:
        Z = (X - self.mu) / self.sd
        return np.nan_to_num(np.clip(Z, -8, 8)).astype(np.float32)


GBM_PARAMS = {
    "objective": "binary",
    "learning_rate": 0.1,
    "num_leaves": 63,
    "min_data_in_leaf": 400,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.7,
    "bagging_freq": 1,
    "lambda_l2": 10.0,
    "verbose": -1,
    "num_threads": 3,
    "seed": 7,
}
GBM_ROUNDS = 200


def fit_sklearn(df: pd.DataFrame, model: str, target: str) -> pd.DataFrame:
    from sklearn.linear_model import LogisticRegression

    d = df[df[target].notna()]
    cols = ["imb1"] if model == "imb" else FEATURES
    X = d[cols].to_numpy(np.float64)
    y = d[target].to_numpy().astype(int)
    p = np.zeros(len(d))
    store = {}
    for f in range(N_FOLD):
        tr, te = (d["fold"] != f).to_numpy(), (d["fold"] == f).to_numpy()
        sc = Scaler(X[tr])
        m = LogisticRegression(C=1.0, max_iter=150)
        m.fit(sc(X[tr]), y[tr])
        p[te] = m.predict_proba(sc(X[te]))[:, 1]
        store[f] = (sc, m)
    MODELS.mkdir(parents=True, exist_ok=True)
    (MODELS / f"{model}_{target}.pkl").write_bytes(pickle.dumps({"cols": cols, "folds": store}))
    return d[["day", "root", "ev", "s", "fold"]].assign(y=y, p=p)


def fit_gbm(
    df: pd.DataFrame,
    target: str,
    cols: list[str] | None = None,
    small: bool = False,
    save: bool = True,
) -> pd.DataFrame:
    import lightgbm as lgb

    cols = cols or FEATURES
    d = df[df[target].notna()]
    X = d[cols].to_numpy(np.float32)
    y = d[target].to_numpy().astype(int)
    p = np.zeros(len(d))
    fo = d["fold"].to_numpy()
    if small:
        fo = fo // 2  # 3 folds of consecutive days
    params = dict(GBM_PARAMS)
    rounds = GBM_ROUNDS
    if small:
        params |= {
            "num_leaves": 31,
            "learning_rate": 0.1,
            "bagging_fraction": 0.5,
            "num_threads": 2,
        }
        rounds = 150
    for f in np.unique(fo):
        tr, te = fo != f, fo == f
        ds = lgb.Dataset(X[tr], y[tr], free_raw_data=True)
        b = lgb.train(params, ds, num_boost_round=rounds)
        p[te] = b.predict(X[te])
        if save:
            MODELS.mkdir(parents=True, exist_ok=True)
            b.save_model(str(MODELS / f"gbm_{target}_f{f}.txt"))
    return d[["day", "root", "ev", "s", "fold"]].assign(y=y, p=p)


MLP_TARGETS = ("next", "a5", "a10", "run2", "flick", "flick1", "a5t", "a10t", "run2t")


def mlp_net(n_in: int, n_out: int):  # type: ignore[no-untyped-def]
    from torch import nn

    return nn.Sequential(
        nn.Linear(n_in, 256),
        nn.SiLU(),
        nn.Dropout(0.1),
        nn.Linear(256, 128),
        nn.SiLU(),
        nn.Dropout(0.1),
        nn.Linear(128, 64),
        nn.SiLU(),
        nn.Linear(64, n_out),
    )


def fit_mlp(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    import torch

    torch.set_num_threads(3)
    torch.manual_seed(0)
    X = df[FEATURES].to_numpy(np.float64)
    Y = df[list(MLP_TARGETS)].to_numpy(np.float32)
    M = ~np.isnan(Y)
    Y = np.nan_to_num(Y)
    P = np.zeros_like(Y)
    fo = df["fold"].to_numpy()
    for f in range(N_FOLD):
        tr, te = fo != f, fo == f
        sc = Scaler(X[tr])
        xt = torch.from_numpy(sc(X[tr]))
        yt, mt = torch.from_numpy(Y[tr]), torch.from_numpy(M[tr].astype(np.float32))
        net = mlp_net(len(FEATURES), len(MLP_TARGETS))
        epochs, bs = 6, 2048
        opt = torch.optim.Adam(net.parameters(), lr=2e-3, weight_decay=1e-5)
        steps = epochs * ((len(xt) + bs - 1) // bs)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=2e-3, total_steps=steps)
        lossf = torch.nn.BCEWithLogitsLoss(reduction="none")
        g = torch.Generator().manual_seed(f)
        t0 = time.time()
        for ep in range(epochs):
            net.train()
            perm = torch.randperm(len(xt), generator=g)
            tot = 0.0
            for i in range(0, len(xt), bs):
                b = perm[i : i + bs]
                out = net(xt[b])
                loss = (lossf(out, yt[b]) * mt[b]).sum() / mt[b].sum().clamp(min=1)
                opt.zero_grad()
                loss.backward()
                opt.step()
                sched.step()
                tot += float(loss) * len(b)
            print(
                f"mlp fold {f} epoch {ep} loss {tot / len(xt):.5f} {time.time() - t0:.0f}s",
                flush=True,
            )
        net.eval()
        with torch.no_grad():
            P[te] = torch.sigmoid(net(torch.from_numpy(sc(X[te])))).numpy()
        MODELS.mkdir(parents=True, exist_ok=True)
        torch.save({"state": net.state_dict(), "mu": sc.mu, "sd": sc.sd}, MODELS / f"mlp_f{f}.pt")
    out = {}
    for j, t in enumerate(MLP_TARGETS):
        sel = M[:, j]
        out[t] = df.loc[sel, ["day", "root", "ev", "s", "fold"]].assign(
            y=Y[sel, j].astype(int), p=P[sel, j]
        )
    return out


def auc(y: np.ndarray, p: np.ndarray) -> float:
    from sklearn.metrics import roc_auc_score

    return float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else float("nan")


def metrics(y: np.ndarray, p: np.ndarray) -> dict[str, float]:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    base = float(y.mean())
    ll = float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
    ll0 = float(-(base * np.log(base) + (1 - base) * np.log(1 - base)))
    out = {
        "n": float(len(y)),
        "base": base,
        "auc": auc(y, p),
        "logloss": ll,
        "ll_gain": 1 - ll / ll0,
        "brier": float(((p - y) ** 2).mean()),
        "brier0": base * (1 - base),
    }
    o = np.argsort(-p, kind="stable")
    for q in (0.01, 0.05, 0.10):
        k = max(1, int(q * len(y)))
        out[f"prec{int(q * 100)}"] = float(y[o[:k]].mean())
    return out


def report() -> None:
    rows, cal, daily = [], [], []
    for path in sorted(OOF.glob("*.parquet")):
        model, target = path.stem.split("_", 1)
        d = pd.read_parquet(path)
        y, p = d["y"].to_numpy(), d["p"].to_numpy()
        rows.append({"model": model, "target": target, "root": "all", **metrics(y, p)})
        for r in ROOTS:
            s = (d["root"] == r).to_numpy()
            rows.append({"model": model, "target": target, "root": r, **metrics(y[s], p[s])})
        q = pd.qcut(d["p"].rank(method="first"), 10, labels=False)
        for b, g in d.groupby(q):
            cal.append(
                {
                    "model": model,
                    "target": target,
                    "decile": int(b),
                    "p_mean": g["p"].mean(),
                    "y_mean": g["y"].mean(),
                    "n": len(g),
                }
            )
        for day, g in d.groupby("day"):
            daily.append(
                {
                    "model": model,
                    "target": target,
                    "day": day,
                    "auc": auc(g["y"].to_numpy(), g["p"].to_numpy()),
                }
            )
    res = pd.DataFrame(rows)
    res.to_csv(ADV / "metrics.csv", index=False)
    pd.DataFrame(cal).to_csv(ADV / "calibration.csv", index=False)
    dl = pd.DataFrame(daily)
    dl.to_csv(ADV / "auc_by_day.csv", index=False)
    pd.set_option("display.width", 220)
    pd.set_option("display.max_rows", 500)
    show = res[res.root == "all"].sort_values(["target", "model"])
    print(show.round(4).to_string(index=False))
    print()
    print(
        res[res.root != "all"]
        .pivot_table(index=["target", "model"], columns="root", values="auc")
        .round(4)
    )
    # per-day AUC differences against imb, interval by resampling days
    w = dl.pivot_table(index=["target", "day"], columns="model", values="auc")
    rng = np.random.default_rng(0)
    lines = []
    for t, g in w.groupby(level="target"):
        for m in g.columns:
            if m == "imb" or g[m].isna().all():
                continue
            x = (g[m] - g["imb"]).dropna().to_numpy()
            bs = x[rng.integers(len(x), size=(4000, len(x)))].mean(axis=1)
            lines.append(
                {
                    "target": t,
                    "model": m,
                    "auc_minus_imb": x.mean(),
                    "lo": np.quantile(bs, 0.025),
                    "hi": np.quantile(bs, 0.975),
                    "days_better": int((x > 0).sum()),
                    "days": len(x),
                }
            )
    dd = pd.DataFrame(lines)
    dd.to_csv(ADV / "auc_vs_imb.csv", index=False)
    # ledger rows (research/trials.csv columns), one per model and target, pooled out-of-fold AUC
    tr = []
    for _, r in res[res.root == "all"].iterrows():
        x = dd[(dd.target == r.target) & (dd.model == r.model)]
        note = (
            f"out-of-fold, 6 day blocks; base rate {r.base:.4f}; log loss {r.logloss:.4f}; "
            f"precision top 1% {r.prec1:.3f}"
        )
        if len(x):
            x = x.iloc[0]
            note += (
                f"; AUC minus imbalance-only {x.auc_minus_imb:+.4f} [{x.lo:+.4f}, {x.hi:+.4f}] by day,"
                f" better on {x.days_better} of {x.days} days"
            )
        tr.append(
            {
                "date": "2026-12-14",
                "id": f"EXEC-ADV-MODEL-{r.model}-{r.target}",
                "contract": "ZN,ZF,ZB,UB",
                "window": "dev",
                "model_or_policy": f"{r.model} {r.target}",
                "metric": "auc",
                "value": round(float(r.auc), 4),
                "notes": note,
            }
        )
    tf = ADV / "trials.csv"
    new = pd.DataFrame(tr)
    if tf.is_file():
        prev = pd.read_csv(tf)
        new = pd.concat([prev[~prev["id"].isin(new["id"])], new], ignore_index=True)
    new.to_csv(tf, index=False)
    print()
    print(dd.round(4).to_string(index=False))


def groups(targets: list[str]) -> None:
    df = load()
    df = df.sample(frac=0.3, random_state=1)
    out = []
    for t in targets:
        base = fit_gbm(df, t, small=True, save=False)
        y, p = base["y"].to_numpy(), base["p"].to_numpy()
        ref = metrics(y, p)
        out.append({"target": t, "variant": "all", "auc": ref["auc"], "ll_gain": ref["ll_gain"]})
        print(out[-1], flush=True)
        for gname, gcols in GROUPS.items():
            if gname == "contract":
                continue
            cols = [c for c in FEATURES if c not in gcols]
            r = fit_gbm(df, t, cols=cols, small=True, save=False)
            m = metrics(r["y"].to_numpy(), r["p"].to_numpy())
            out.append(
                {"target": t, "variant": f"drop_{gname}", "auc": m["auc"], "ll_gain": m["ll_gain"]}
            )
            print(out[-1], flush=True)
            if gname != "imb":
                cols = ["imb1", *gcols]
                r = fit_gbm(df, t, cols=cols, small=True, save=False)
                m = metrics(r["y"].to_numpy(), r["p"].to_numpy())
                out.append(
                    {
                        "target": t,
                        "variant": f"imb+{gname}",
                        "auc": m["auc"],
                        "ll_gain": m["ll_gain"],
                    }
                )
                print(out[-1], flush=True)
        r = fit_gbm(df, t, cols=["imb1"], small=True, save=False)
        m = metrics(r["y"].to_numpy(), r["p"].to_numpy())
        out.append({"target": t, "variant": "imb_only", "auc": m["auc"], "ll_gain": m["ll_gain"]})
        print(out[-1], flush=True)
        pd.DataFrame(out).to_csv(ADV / f"groups_{'_'.join(targets)}.csv", index=False)


def forward() -> None:
    """Forward blocked folds with a one-day purge: block f (1..5) is scored by an MLP and by the
    imbalance-only logistic fitted on the days of the blocks before it, without the last day
    before the block."""
    import torch
    from sklearn.linear_model import LogisticRegression

    torch.set_num_threads(3)
    df = load()
    days = sorted(dev_days())
    fm = folds()
    X = df[FEATURES].to_numpy(np.float64)
    Y = df[list(MLP_TARGETS)].to_numpy(np.float32)
    M = ~np.isnan(Y)
    Yz = np.nan_to_num(Y)
    rows = []
    for f in range(1, N_FOLD):
        first = min(d for d in days if fm[d] == f)
        purge = days[days.index(first) - 1]
        tr = ((df["fold"] < f) & (df["day"] != purge)).to_numpy()
        te = (df["fold"] == f).to_numpy()
        sc = Scaler(X[tr])
        xt = torch.from_numpy(sc(X[tr]))
        yt, mt = torch.from_numpy(Yz[tr]), torch.from_numpy(M[tr].astype(np.float32))
        torch.manual_seed(f)
        net = mlp_net(len(FEATURES), len(MLP_TARGETS))
        epochs, bs = 6, 2048
        opt = torch.optim.Adam(net.parameters(), lr=2e-3, weight_decay=1e-5)
        sched = torch.optim.lr_scheduler.OneCycleLR(
            opt, max_lr=2e-3, total_steps=epochs * ((len(xt) + bs - 1) // bs)
        )
        lossf = torch.nn.BCEWithLogitsLoss(reduction="none")
        g = torch.Generator().manual_seed(f)
        for _ in range(epochs):
            net.train()
            perm = torch.randperm(len(xt), generator=g)
            for i in range(0, len(xt), bs):
                b = perm[i : i + bs]
                loss = (lossf(net(xt[b]), yt[b]) * mt[b]).sum() / mt[b].sum().clamp(min=1)
                opt.zero_grad()
                loss.backward()
                opt.step()
                sched.step()
        net.eval()
        with torch.no_grad():
            P = torch.sigmoid(net(torch.from_numpy(sc(X[te])))).numpy()
        imb = X[:, [FEATURES.index("imb1")]]
        for j, t in enumerate(MLP_TARGETS):
            sel_tr, sel_te = tr & M[:, j], te & M[:, j]
            lr = LogisticRegression(max_iter=200).fit(imb[sel_tr], Yz[sel_tr, j].astype(int))
            pi = lr.predict_proba(imb[sel_te])[:, 1]
            y = Yz[sel_te, j].astype(int)
            rows.append(
                {
                    "block": f,
                    "purged_day": purge,
                    "target": t,
                    "n_train_days": int(df.loc[tr, "day"].nunique()),
                    "auc_mlp": auc(y, P[M[te, j], j]),
                    "auc_imb": auc(y, pi),
                }
            )
            print(rows[-1], flush=True)
    out = pd.DataFrame(rows)
    out["diff"] = out["auc_mlp"] - out["auc_imb"]
    out.to_csv(ADV / "forward_auc.csv", index=False)
    print(out.groupby("target")[["auc_mlp", "auc_imb", "diff"]].mean().round(4))


def main(argv: list[str]) -> int:
    cmd = argv[0]
    OOF.mkdir(parents=True, exist_ok=True)
    if cmd == "fit":
        model, targets = argv[1], argv[2].split(",")
        df = load()
        t0 = time.time()
        if model == "mlp":
            for t, r in fit_mlp(df).items():
                r.to_parquet(OOF / f"mlp_{t}.parquet")
        else:
            for t in targets:
                r = fit_gbm(df, t) if model == "gbm" else fit_sklearn(df, model, t)
                r.to_parquet(OOF / f"{model}_{t}.parquet")
                print(model, t, f"{time.time() - t0:.0f}s", flush=True)
        (ADV / "models").mkdir(exist_ok=True)
        (ADV / "models" / "folds.json").write_text(json.dumps(folds()))
        return 0
    if cmd == "report":
        report()
        return 0
    if cmd == "forward":
        forward()
        return 0
    if cmd == "groups":
        groups(argv[1].split(","))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
