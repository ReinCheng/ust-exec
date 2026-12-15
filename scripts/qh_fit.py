"""Queue-reactive hazards and the value of waiting (qh, swarm 2026-12-14). Development days only.

Input: the logged replays of ``scripts/qh_run.py log`` (B1 and B2 at 30 s ... 30 min, 1k and 5k
DV01, clock arrivals, central world): every order's state at its decisions (one row per grid
mark while it rests), its fills, and the top of the book at every change.

Targets after each logged state of an order that rests at its side's best price (t = the
decision, P = our price; "left behind" = our side's best moves beyond P; censored when the
order ended first):
- ``F{h}``: a passive fill at P within h seconds (1, 5, 30), before the order is left behind;
- ``L{h}``: left behind within h seconds, before any passive fill at P;
- ``FA{h}``: the far touch moves away from us within h seconds (its queue emptied);
- ``next``: the next change of the mid is against the order;
- ``ctg``: the cost of the rest of the order under the logged rule from t, ticks per lot,
  measured from our touch price at t (cash of the remaining lots / lots - P);
- ``adv``: ctg minus the spread at t = what crossing the whole remainder at the far touch at t
  would have saved (positive = crossing was cheaper), when the far touch could absorb it.

Models: LightGBM, six folds of whole days (fold = day index mod 6; the day scored is never in
the training days). ``hazard``: discrete-time / cumulative-incidence classifiers for F, L, FA,
next; calibration of the out-of-fold probabilities by decile. ``value``: regression of adv for
each logged rule (B1 = keep waiting with only the deadline sweep; B2 = B2's own continuation);
the out-of-fold predictions and the hindsight ceiling of "cross once when it pays".

  labels                build runs/qh/data/{day}_{root}.parquet from runs/qh/log
  hazard                fit and calibrate the hazards (runs/qh/hazard_*.csv, report text)
  value                 fit the value models, save fold models (runs/qh/models), out-of-fold
                        predictions (runs/qh/oof_value.parquet) and tables
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qh_sim

from ustexec.lifetime import dev_days
from ustexec.rules import TICK

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "runs" / "qh"
LOG = OUT / "log"
DATA = OUT / "data"
MODELS = OUT / "models"
ROOTS = ("ZN", "ZF", "ZB", "UB")
HS = (1, 5, 30)
NS = 1_000_000_000
INF = np.iinfo(np.int64).max // 4


def fold_of(day: str) -> int:
    return dev_days().index(day) % 6


def next_beyond(x: np.ndarray, up: bool) -> np.ndarray:
    """For every i, the first j > i with x[j] > x[i] (up) or x[j] < x[i] (down); len(x) if none."""
    n = len(x)
    out = np.full(n, n, dtype=np.int64)
    v = x.tolist()
    stack: list[int] = []
    if up:
        for j in range(n):
            xj = v[j]
            while stack and v[stack[-1]] < xj:
                out[stack.pop()] = j
            stack.append(j)
    else:
        for j in range(n):
            xj = v[j]
            while stack and v[stack[-1]] > xj:
                out[stack.pop()] = j
            stack.append(j)
    return out


def labels_one(job: tuple[str, str]) -> str:
    day, root = job
    if day not in dev_days():
        raise ValueError("development days only")
    tick = TICK[root]
    sn = pd.read_parquet(LOG / f"{day}_{root}_snaps.parquet")
    od = pd.read_parquet(LOG / f"{day}_{root}_orders.parquet").set_index("oi")
    fl = pd.read_parquet(LOG / f"{day}_{root}_fills.parquet")
    tob = np.load(LOG / f"{day}_{root}_tob.npz")["tob"]
    tt, bb, ba = tob[:, 0], tob[:, 1], tob[:, 2]
    n = len(tt)
    o = od.loc[sn["oi"].to_numpy()]
    buy = o["is_buy"].to_numpy()
    side = np.where(buy, 1.0, -1.0)
    ts = sn["ts"].to_numpy()
    rest = sn["rest_px"].to_numpy()
    own = sn["own_px"].to_numpy()
    far = sn["far_px"].to_numpy()
    rem = sn["rem_now"].to_numpy().astype(np.float64)
    # the rest of the order: cash after t over the lots left, from our touch price at t
    ctg = side * ((o["cash"].to_numpy() - sn["cash"].to_numpy()) / rem - own / tick)
    spread = np.abs(far - own) / tick
    t_end = (o["t_arr"].to_numpy() + (o["dur_s"].to_numpy() * NS)).astype(np.int64)
    # first passive fill at our price after t, and the first aggressive fill (the end of the place)
    t0 = int(min(ts.min(), fl["t"].min() if len(fl) else ts.min())) - 1
    key_s = sn["oi"].to_numpy().astype(np.int64) * 10**14 + (ts - t0)

    def first_after(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        f = fl[mask].sort_values(["oi", "t"])
        k = f["oi"].to_numpy().astype(np.int64) * 10**14 + (f["t"].to_numpy() - t0)
        j = np.searchsorted(k, key_s, side="right")
        ok = j < len(k)
        jj = np.minimum(j, max(len(k) - 1, 0))
        same = ok & (f["oi"].to_numpy()[jj] == sn["oi"].to_numpy()) if len(k) else ok
        t = np.where(same, f["t"].to_numpy()[jj] if len(k) else 0, INF)
        px = np.where(same, f["px"].to_numpy()[jj] if len(k) else 0, 0)
        return t, px

    t_pf, px_pf = first_after(fl["passive"].to_numpy() == 1)
    t_af, _ = first_after(fl["passive"].to_numpy() == 0)
    t_pf = np.where(px_pf == rest, t_pf, INF)  # a passive fill at another price is after a move
    # the top of book at t (the last change at or before t) and the first passages after it
    i0 = np.searchsorted(tt, ts, side="right") - 1
    i0 = np.clip(i0, 0, n - 1)
    nb_up, nb_dn = next_beyond(bb, True), next_beyond(bb, False)
    na_up, na_dn = next_beyond(ba, True), next_beyond(ba, False)
    tt_x = np.append(tt, INF)
    # left behind: buy -> the best bid rises above our price; sell -> the best ask falls below
    # (valid for states at the touch, where our price is the best on our side)
    t_left = np.where(buy, tt_x[nb_up[i0]], tt_x[na_dn[i0]])
    # far touch away from us: buy -> the ask rises; sell -> the bid falls
    t_faraway = np.where(buy, tt_x[na_up[i0]], tt_x[nb_dn[i0]])
    t_fartoward = np.where(buy, tt_x[na_dn[i0]], tt_x[nb_up[i0]])
    mid = bb + ba
    chg = np.flatnonzero(np.diff(mid) != 0) + 1
    jn = np.searchsorted(chg, i0, side="right")
    has = jn < len(chg)
    nxt_i = chg[np.minimum(jn, len(chg) - 1)]
    dmid = np.where(has, mid[nxt_i] - mid[i0], 0)
    nxt_against = np.where(has, (side * dmid > 0).astype(np.float32), np.nan)
    i5 = np.clip(np.searchsorted(tt, ts + 5 * NS, side="right") - 1, 0, n - 1)
    mid5 = side * (mid[i5] - mid[i0]) / 2 / tick
    out = sn[list(qh_sim.STATE)].copy()
    out.insert(0, "day", day)
    out.insert(1, "sym", root)
    out.insert(2, "oi", sn["oi"].to_numpy())
    out.insert(3, "rule", o["rule"].to_numpy())
    out.insert(4, "lots", o["lots"].to_numpy())
    out.insert(5, "ts", ts)
    out["ctg"] = ctg.astype(np.float32)
    out["spread"] = spread.astype(np.float32)
    out["adv"] = (ctg - spread).astype(np.float32)
    out["absorb"] = (sn["far_rel"].to_numpy() * qh_sim.TOUCH_LOTS[root] >= rem).astype(np.int8)
    out["cost_total"] = o["cost_ticks"].to_numpy().astype(np.float32)
    out["swept"] = o["timed_out"].to_numpy().astype(np.int8)  # still open at the deadline
    out["rem_share"] = (rem / o["lots"].to_numpy()).astype(np.float32)
    out["next"] = nxt_against
    out["mid5"] = mid5.astype(np.float32)
    # end of the place: left behind, an aggressive fill (cross or sweep), or the order's end
    t_stop = np.minimum(np.minimum(t_left, t_af), t_end)
    for h in HS:
        hh = ts + h * NS
        fill_h = (t_pf <= hh) & (t_pf <= t_stop)
        left_h = (t_left <= hh) & (t_left < t_pf) & (t_left <= np.minimum(t_af, t_end))
        known = fill_h | left_h | (np.minimum(t_af, t_end) > hh)
        out[f"F{h}"] = np.where(known, fill_h, np.nan).astype(np.float32)
        out[f"L{h}"] = np.where(known, left_h, np.nan).astype(np.float32)
        out[f"FA{h}"] = (t_faraway <= hh).astype(np.float32)
        out[f"FT{h}"] = (t_fartoward <= hh).astype(np.float32)
    DATA.mkdir(parents=True, exist_ok=True)
    out.to_parquet(DATA / f"{day}_{root}.parquet")
    return f"{day} {root}: {len(out)} rows"


def labels() -> None:
    jobs = [
        (d, r)
        for d in dev_days()
        for r in ROOTS
        if (LOG / f"{d}_{r}_tob.npz").is_file() and not (DATA / f"{d}_{r}.parquet").is_file()
    ]
    with ProcessPoolExecutor(3) as ex:
        for msg in ex.map(labels_one, jobs):
            print(msg, flush=True)


def load(cols: list[str] | None = None, at_touch: bool = True) -> pd.DataFrame:
    parts = []
    for p in sorted(DATA.glob("*.parquet")):
        d = pd.read_parquet(p, columns=cols)
        if at_touch:
            d = d[d["at_touch"] == 1]
        parts.append(d)
    df = pd.concat(parts, ignore_index=True)
    df["fold"] = df["day"].map({d: fold_of(d) for d in dev_days()}).astype(np.int8)
    return df


FEATS = [c for c in qh_sim.STATE]
QUEUE_ONLY = ["ahead_rel", "ahead_frac", "own_rel", "far_rel", "spread_ticks", "root"]
LGB = {
    "objective": "binary",
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_data_in_leaf": 400,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.7,
    "bagging_freq": 1,
    "lambda_l2": 10.0,
    "verbose": -1,
    "num_threads": 3,
    "seed": 7,
}
MAX_TRAIN = 1_200_000


def _sub(df: pd.DataFrame, n: int, seed: int = 0) -> pd.DataFrame:
    return df if len(df) <= n else df.sample(n, random_state=seed)


def oof(
    df: pd.DataFrame, y: str, feats: list[str], params: dict, rounds: int, n_max: int = 400_000
) -> np.ndarray:
    """Out-of-fold predictions (six folds of whole days)."""
    import lightgbm as lgb

    pred = np.full(len(df), np.nan)
    for k in range(6):
        tr = df["fold"].to_numpy() != k
        d = _sub(df[tr], n_max, k)
        b = lgb.train(params, lgb.Dataset(d[feats], d[y]), rounds)
        te = ~tr
        pred[te] = b.predict(df.loc[te, feats], num_threads=3)
    return pred


def auc(y: np.ndarray, p: np.ndarray) -> float:
    o = np.argsort(p)
    r = np.empty(len(p))
    r[o] = np.arange(1, len(p) + 1)
    n1 = y.sum()
    n0 = len(y) - n1
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def hazard() -> None:
    """Calibration of the fill / left-behind / far-queue / next-move models, out of fold."""
    targets = [f"{k}{h}" for k in ("F", "L", "FA") for h in HS] + ["next"]
    cols = ["day", "sym", "rule", "oi", "ts", *FEATS, *targets]
    df = load(cols)
    df = df[df["rule"].str.startswith("B1") & (df["tau_s"] > 0)].reset_index(drop=True)
    # one state per order instant: B1 at 30 min (grid 10 s) and B1 at 60 s (grid 2 s) cover
    # long and short lives; the others repeat them
    df = df[df["rule"].isin(["B1@1800", "B1@60"])].reset_index(drop=True)
    print(f"hazard data: {len(df):,} states at the touch, {df['day'].nunique()} days", flush=True)
    rows, cal = [], []
    for y in targets:
        d = df[df[y].notna()].reset_index(drop=True)
        yy = d[y].to_numpy().astype(np.int8)
        for name, feats in (("queue", QUEUE_ONLY), ("full", FEATS)):
            p = oof(d, y, feats, LGB, 200)
            base = np.zeros(len(d))
            for k in range(6):  # base rate of the training folds
                base[d["fold"].to_numpy() == k] = yy[d["fold"].to_numpy() != k].mean()
            brier, brier0 = np.mean((p - yy) ** 2), np.mean((base - yy) ** 2)
            ll = -np.mean(
                yy * np.log(np.clip(p, 1e-6, 1)) + (1 - yy) * np.log(np.clip(1 - p, 1e-6, 1))
            )
            rows.append(
                {
                    "target": y,
                    "model": name,
                    "n": len(d),
                    "rate": yy.mean(),
                    "auc": auc(yy, p),
                    "brier": brier,
                    "brier_skill": 1 - brier / brier0,
                    "logloss": ll,
                    "mean_pred": p.mean(),
                }
            )
            q = pd.qcut(p, 10, labels=False, duplicates="drop")
            g = pd.DataFrame({"q": q, "p": p, "y": yy, "day": d["day"]}).groupby("q")
            c = g.agg(pred=("p", "mean"), obs=("y", "mean"), n=("y", "size")).reset_index()
            # 95% interval of the observed rate in each decile, resampling whole days
            days = d["day"].to_numpy()
            ud = np.unique(days)
            rng = np.random.default_rng(0)
            lo, hi = [], []
            for qq in c["q"]:
                m = q == qq
                s = (
                    pd.Series(yy[m])
                    .groupby(days[m])
                    .agg(["sum", "count"])
                    .reindex(ud, fill_value=0)
                )
                idx = rng.integers(len(ud), size=(1000, len(ud)))
                r = s["sum"].to_numpy()[idx].sum(1) / np.maximum(
                    s["count"].to_numpy()[idx].sum(1), 1
                )
                lo.append(np.quantile(r, 0.025))
                hi.append(np.quantile(r, 0.975))
            c["obs_lo"], c["obs_hi"] = lo, hi
            c.insert(0, "model", name)
            c.insert(0, "target", y)
            cal.append(c)
            print(
                f"{y:5s} {name:6s} n {len(d):9,d} rate {yy.mean():.4f} AUC {auc(yy, p):.3f} "
                f"Brier skill {1 - brier / brier0:+.3f} max |pred-obs| by decile "
                f"{(c['pred'] - c['obs']).abs().max():.4f}",
                flush=True,
            )
            # short queues (consume-all events: a whole short queue taken or cancelled at once)
            for lab, m in (
                ("short own queue (own_rel<=0.1)", d["own_rel"].to_numpy() <= 0.1),
                ("short far queue (far_rel<=0.1)", d["far_rel"].to_numpy() <= 0.1),
                ("front of queue (ahead_frac<=0.1)", d["ahead_frac"].to_numpy() <= 0.1),
                ("back half (ahead_frac>0.5)", d["ahead_frac"].to_numpy() > 0.5),
            ):
                rows.append(
                    {
                        "target": y,
                        "model": f"{name} | {lab}",
                        "n": int(m.sum()),
                        "rate": yy[m].mean(),
                        "mean_pred": p[m].mean(),
                    }
                )
    pd.DataFrame(rows).to_csv(OUT / "hazard_summary.csv", index=False)
    pd.concat(cal).to_csv(OUT / "hazard_calibration.csv", index=False)


def value(bases: tuple[str, ...] = ("B1", "B2")) -> None:
    """The value of crossing now against keeping on with the logged rule, out of fold, and the
    fold models used by the replay."""
    import lightgbm as lgb

    MODELS.mkdir(parents=True, exist_ok=True)
    cols = ["day", "sym", "rule", "oi", "lots", "ts", *FEATS, "adv", "absorb", "rem_share", "ctg"]
    df = load(cols)
    df = df[(df["tau_s"] > 0) & (df["absorb"] == 1)].reset_index(drop=True)
    params = {**LGB, "objective": "l2", "min_data_in_leaf": 1000}
    outs = []
    for base in bases:
        d = df[df["rule"].str.startswith(base + "@")].reset_index(drop=True)
        print(f"value {base}: {len(d):,} states", flush=True)
        pred = np.full(len(d), np.nan)
        for k in range(6):
            tr = d["fold"].to_numpy() != k
            dd = _sub(d[tr], MAX_TRAIN, k)
            b = lgb.train(params, lgb.Dataset(dd[FEATS], dd["adv"]), 300)
            b.save_model(str(MODELS / f"V{base}_f{k}.txt"))
            pred[~tr] = b.predict(d.loc[~tr, FEATS], num_threads=3)
        d["pred"] = pred
        outs.append(d)
    out = pd.concat(outs, ignore_index=True)
    out.to_parquet(OUT / "oof_value.parquet")


def sweep_model() -> None:
    """P(the order is still open at the deadline | state), B1 continuation: the urgency of the
    fill-probability clock (rule F). Fold models and out-of-fold predictions."""
    import lightgbm as lgb

    cols = ["day", "sym", "rule", "oi", "lots", "ts", *FEATS, "swept", "adv"]
    df = load(cols)
    df = df[(df["tau_s"] > 0) & df["rule"].str.startswith("B1@")].reset_index(drop=True)
    print(f"sweep model: {len(df):,} states, open at the deadline {df['swept'].mean():.3f}")
    pred = np.full(len(df), np.nan)
    for k in range(6):
        tr = df["fold"].to_numpy() != k
        dd = _sub(df[tr], MAX_TRAIN, k)
        b = lgb.train({**LGB, "min_data_in_leaf": 1000}, lgb.Dataset(dd[FEATS], dd["swept"]), 250)
        b.save_model(str(MODELS / f"PS_f{k}.txt"))
        pred[~tr] = b.predict(df.loc[~tr, FEATS], num_threads=3)
    df["pred"] = pred
    y = df["swept"].to_numpy()
    print(f"  AUC {auc(y, pred):.3f}; calibration by decile (pred, obs):")
    q = pd.qcut(pred, 10, labels=False, duplicates="drop")
    t = pd.DataFrame({"q": q, "p": pred, "y": y}).groupby("q").mean()
    print("  " + " ".join(f"({a:.3f},{b:.3f})" for a, b in zip(t["p"], t["y"], strict=True)))
    df[["day", "sym", "rule", "oi", "ts", "tau_s", "pred", "swept", "adv"]].to_parquet(
        OUT / "oof_sweep.parquet"
    )


def value_tables() -> None:
    d = pd.read_parquet(OUT / "oof_value.parquet")
    d["base"] = d["rule"].str.split("@").str[0]
    d["allowed"] = d["rule"].str.split("@").str[1].astype(int)
    for base, g in d.groupby("base"):
        print(f"\n== continuation {base}: calibration of predicted adv (ticks per lot left)")
        q = pd.qcut(g["pred"], 20, labels=False, duplicates="drop")
        t = g.groupby(q).agg(pred=("pred", "mean"), real=("adv", "mean"), n=("adv", "size"))
        print(t.tail(6).round(4).to_string())
        print("  states with pred > m: share, realised adv (mean), by allowed")
        for m in (0.0, 0.05, 0.1, 0.2):
            line = f"  m={m:.2f}"
            for a, h in g.groupby("allowed"):
                s = h["pred"] > m
                line += f" | {a}s {s.mean():.4f} {h.loc[s, 'adv'].mean():+.3f}"
            print(line)
        # offline policy value: cross at the first logged state where pred > m; gain per lot of
        # the whole order = adv x share of the order left (cross assumed to fill at the far touch)
        g = g.sort_values(["day", "sym", "oi", "ts"])
        key = ["day", "sym", "oi"]
        best = (g["adv"] * g["rem_share"]).clip(lower=0).groupby([g[k] for k in key]).max()
        meta = g.groupby(key)[["allowed", "lots"]].first()
        print("  hindsight ceiling (cross once at the best logged state), ticks per lot:")
        print("  ", (best.groupby([meta["allowed"], meta["lots"] > 30]).mean()).round(4).to_dict())
        for m in (0.0, 0.05, 0.1, 0.2):
            s = g[g["pred"] > m]
            first = s.groupby(key).head(1)
            gain = (first["adv"] * first["rem_share"]).groupby([first[k] for k in key]).sum()
            gain = gain.reindex(meta.index, fill_value=0.0)
            r = gain.groupby([meta["allowed"], meta["lots"] > 30]).mean()
            print(f"  m={m:.2f} offline gain (+ = cheaper):", r.round(4).to_dict())


def forward(base: str, first: int = 6) -> None:
    """Forward models with a one-day purge: the model for development day i is trained on days
    0 .. i-2 only (day i-1 left out), for i >= first. Saved as runs/qh/models_fwd/V<base>_f<i>."""
    import lightgbm as lgb

    days = dev_days()
    fwd = OUT / "models_fwd"
    fwd.mkdir(parents=True, exist_ok=True)
    cols = ["day", "rule", *FEATS, "adv", "absorb", "swept"]
    df = load(cols)
    if base == "PS":
        df = df[(df["tau_s"] > 0) & df["rule"].str.startswith("B1@")]
        y, params, name = "swept", {**LGB, "min_data_in_leaf": 1000}, "PS"
    else:
        df = df[(df["tau_s"] > 0) & (df["absorb"] == 1) & df["rule"].str.startswith(base + "@")]
        y, params, name = "adv", {**LGB, "objective": "l2", "min_data_in_leaf": 1000}, "V" + base
    for i in range(first, len(days)):
        tr = df[df["day"].isin(days[: i - 1])]
        dd = _sub(tr, MAX_TRAIN, i)
        b = lgb.train(params, lgb.Dataset(dd[FEATS], dd[y]), 300 if y == "adv" else 250)
        b.save_model(str(fwd / f"{name}_f{i}.txt"))
        print(f"{name} day {days[i]}: trained on {i - 1} days, {len(tr):,} states", flush=True)


def forward_eval(m: float = 0.05) -> None:
    """Offline check of the forward models (trained on days before the day scored, one day
    purged) against the six-fold models, on the same logged B2-continuation states of days 6-16:
    the gain of crossing at the first state (inside the rule's gates) whose prediction exceeds m."""
    import lightgbm as lgb

    days = dev_days()
    cols = ["day", "sym", "rule", "oi", "lots", "ts", *FEATS, "adv", "absorb", "rem_share"]
    df = load(cols)
    df = df[
        (df["tau_s"] > 0)
        & (df["tau_s"] <= 120)
        & (df["absorb"] == 1)
        & (df["imb"] >= 0.5)
        & df["rule"].str.startswith("B2@")
        & df["day"].isin(days[6:])
    ].reset_index(drop=True)
    df["p_fwd"], df["p_6f"] = np.nan, np.nan
    for i in range(6, len(days)):
        k = df["day"].to_numpy() == days[i]
        bf = lgb.Booster(model_file=str(OUT / "models_fwd" / f"VB2_f{i}.txt"))
        b6 = lgb.Booster(model_file=str(MODELS / f"VB2_f{i % 6}.txt"))
        df.loc[k, "p_fwd"] = bf.predict(df.loc[k, FEATS], num_threads=3)
        df.loc[k, "p_6f"] = b6.predict(df.loc[k, FEATS], num_threads=3)
    df["allowed"] = df["rule"].str.split("@").str[1].astype(int)
    df = df.sort_values(["day", "sym", "oi", "ts"])
    key = ["day", "sym", "oi"]
    print(
        f"days {days[6]}..{days[-1]}: {len(df):,} gated states; corr(fwd, 6-fold) "
        f"{np.corrcoef(df['p_fwd'], df['p_6f'])[0, 1]:.3f}"
    )
    for col in ("p_fwd", "p_6f"):
        s = df[df[col] > m]
        first = s.groupby(key).head(1)
        g = (first["adv"] * first["rem_share"]).groupby([first[k] for k in key]).sum()
        meta = df.groupby(key)[["allowed", "lots"]].first()
        g = g.reindex(meta.index, fill_value=0.0)
        res = g.groupby([meta["allowed"]]).mean()
        print(
            f"  {col}: offline gain per order (+ = cheaper), by time allowed:",
            res.round(4).to_dict(),
            f"crossing orders {len(first):,}",
        )


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "labels":
        labels()
        return 0
    if cmd == "hazard":
        hazard()
        return 0
    if cmd == "value":
        value()
        value_tables()
        sweep_model()
        return 0
    if cmd == "forward_eval":
        forward_eval()
        return 0
    if cmd == "forward":
        forward(argv[2])
        return 0
    if cmd == "sweep":
        sweep_model()
        return 0
    if cmd == "value_tables":
        value_tables()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
