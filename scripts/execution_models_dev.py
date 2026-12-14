"""Prior-day forecasts and execution decisions from paired development-only replays.

All prediction arrays are keyed by parent. No test reads, no private inputs, no new
execution simulations. Run execution_features_dev.py first. No live fills.
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor  # type: ignore[import-untyped]
from sklearn.exceptions import ConvergenceWarning  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression, Ridge  # type: ignore[import-untyped]
from sklearn.metrics import log_loss, roc_auc_score  # type: ignore[import-untyped]
from sklearn.neural_network import MLPClassifier  # type: ignore[import-untyped]

from ustexec.entry import FRESH, HOLD, entry_rule

sys.path.insert(0, str(Path(__file__).resolve().parent))
import window_attention
from entry_analysis import KEY, interval
from entry_stress import DAYS, ROOTS
from execution_features_dev import OUT, TARGETS, WINDOWS_MS, inputs, keys

SMALL = ["B1", FRESH, HOLD]
LARGE = ["full", "cap10", "cap5"]
MODELS = ("share", "share-rv", "state", "logit", "boost", "mlp", "attention")
FIELDS = ("cost_ticks", "dur_s", "timed_out")
STARTS = (2, 5, 9, 13)


def split(days: np.ndarray, start: int) -> tuple[np.ndarray, np.ndarray]:
    """Train before the block, score all days until the next refit."""
    if start not in STARTS or not set(days) <= set(DAYS):
        raise ValueError("bad block or day")
    end = 5 if start == 2 else start + 4
    return days < DAYS[start], np.isin(days, DAYS[start:end])


def design(panel: pd.DataFrame) -> np.ndarray:
    names = ["share", "log_own", "log_far", "spread_ticks", "log_age_ms", "rv60_ticks"]
    for ms in WINDOWS_MS:
        names.extend(
            f"w{ms}_{v}"
            for v in (
                "lag_share",
                "move_ticks",
                "log_quotes",
                "log_volume",
                "trade_imb",
                "signed_flow_depth",
            )
        )
    x = np.column_stack([panel[names].to_numpy(dtype=float), *[panel.root == r for r in ROOTS]])
    if x.shape[1] != 34 or not np.isfinite(x).all():
        raise ValueError("invalid input")
    return x


def standard(train: np.ndarray, test: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mu, sd = train.mean(axis=0), train.std(axis=0)
    sd[sd < 1e-8] = 1
    return np.clip((train - mu) / sd, -6, 6), np.clip((test - mu) / sd, -6, 6)


def predict(model: str, x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
    if model == "attention":
        return window_attention.forecast(x, y, z)
    if model == "share":
        x, z = x[:, :1], z[:, :1]
    elif model == "share-rv":
        x, z = x[:, [0, 5]], z[:, [0, 5]]
    elif model == "state":
        x, z = x[:, np.r_[:6, 30:34]], z[:, np.r_[:6, 30:34]]
    preds = []
    for target in y.T:
        ok = np.isfinite(target)
        if model == "boost":
            clf = HistGradientBoostingClassifier(
                learning_rate=0.08,
                max_iter=50,
                max_leaf_nodes=7,
                min_samples_leaf=200,
                l2_regularization=5.0,
                early_stopping=False,
                random_state=42,
            )
        elif model == "mlp":
            clf = MLPClassifier(
                hidden_layer_sizes=(24, 12),
                alpha=0.1,
                batch_size=min(int(ok.sum()), 512),
                max_iter=12,
                tol=0,
                n_iter_no_change=20,
                random_state=42,
            )
        else:
            clf = LogisticRegression(max_iter=500)
        with warnings.catch_warnings():
            # Fixed epoch budget. No tuning or validation-based early stopping.
            warnings.simplefilter("ignore", ConvergenceWarning)
            clf.fit(x[ok], target[ok])
        preds.append(clf.predict_proba(z)[:, 1])
    return np.column_stack(preds)


def probabilities(panel: pd.DataFrame, x: np.ndarray) -> dict[str, np.ndarray]:
    y = panel[list(TARGETS)].to_numpy()
    main = panel["sample"].to_numpy() == "main"
    forecasts = {name: np.full(y.shape, np.nan) for name in MODELS}
    for start in STARTS:
        tr, te = split(panel.day.to_numpy(), start)
        tr = tr & main
        te = te & (panel["sample"].to_numpy() != "big")
        a, b = standard(x[tr], x[te])
        for model in MODELS:
            forecasts[model][te] = predict(model, a, y[tr], b)
    return forecasts


def forecast_metrics(panel: pd.DataFrame, forecasts: dict[str, np.ndarray]) -> pd.DataFrame:
    out = []
    use = (panel["sample"] == "main").to_numpy() & (panel.day.to_numpy() >= DAYS[5])
    for name, probs in forecasts.items():
        for j, target in enumerate(TARGETS):
            mask = use & panel[target].notna().to_numpy()
            y = panel.loc[mask, target].to_numpy()
            p = probs[mask, j]
            base = forecasts["share"][mask, j]
            diff = (base - y) ** 2 - (p - y) ** 2
            daily = pd.Series(diff).groupby(panel.day.to_numpy()[mask]).mean().to_numpy()
            lo, hi = interval(daily)
            out.append(
                {
                    "model": name,
                    "target": target,
                    "n": len(y),
                    "coverage": mask.sum() / use.sum(),
                    "rate": y.mean(),
                    "auc": roc_auc_score(y, p),
                    "logloss": log_loss(y, p),
                    "brier": ((p - y) ** 2).mean(),
                    "brier_gain": diff.mean(),
                    "lo": lo,
                    "hi": hi,
                }
            )
    return pd.DataFrame(out)


def decomposition(panel: pd.DataFrame, forecasts: dict[str, np.ndarray]) -> pd.DataFrame:
    """Descriptive scores only. Never train or route on the indicator for a future move."""
    use = (panel["sample"] == "main") & (panel.day >= DAYS[5])
    pairs = panel.loc[use].sort_values(KEY)
    side = pairs.is_buy.to_numpy().reshape(-1, 2)
    if not np.all(side == [False, True]) or not (pairs.groupby(KEY[:-1]).size() == 2).all():
        raise ValueError("expected opposing orders at each timestamp")
    adverse = pairs.adverse10s.to_numpy().reshape(-1, 2)
    move = adverse.sum(axis=1) > 0
    rows = []
    for name, p in forecasts.items():
        both = p[pairs.index, 3].reshape(-1, 2)
        any_score = both.sum(axis=1)
        up_score = both[:, 1] / np.maximum(any_score, 1e-12)
        rows.append(
            {
                "model": name,
                "instants": len(pairs) // 2,
                "moved": move.sum(),
                "any_auc": roc_auc_score(move, any_score),
                "conditional_up_auc": roc_auc_score(adverse[move, 1], up_score[move]),
            }
        )
    return pd.DataFrame(rows)


def choose(x: np.ndarray, cost: np.ndarray, test: np.ndarray, method: str) -> np.ndarray:
    """Estimate the mean extra cost of each complete action vs column zero."""
    a, b = standard(x, test)
    gain = cost[:, 1:] - cost[:, [0]]
    if method == "boost":
        forecast = []
        for v in gain.T:
            tree = HistGradientBoostingRegressor(
                learning_rate=0.07,
                max_iter=35,
                max_leaf_nodes=5,
                min_samples_leaf=max(100, len(x) // 50),
                l2_regularization=30.0,
                early_stopping=False,
                random_state=42,
            )
            forecast.append(tree.fit(a, v).predict(b))
        pred = np.column_stack(forecast)
    elif method == "ridge":
        pred = Ridge(alpha=0.1 * len(x)).fit(a, gain).predict(b)
    else:
        raise ValueError("unknown method")
    return np.argmin(np.column_stack((np.zeros(len(b)), pred)), axis=1)


def matrix(frame: pd.DataFrame, order: pd.DataFrame, arms: list[str]) -> dict[str, np.ndarray]:
    w = frame.pivot(index=KEY, columns="rule", values=[*FIELDS, "lots"])
    w = w.reindex(pd.MultiIndex.from_frame(order[KEY]))
    if not w["lots"][arms].eq(w["lots"][arms[0]], axis=0).all().all():
        raise ValueError("mismatched quantities")
    out = {field: w[field][arms].to_numpy(dtype=float) for field in FIELDS}
    if not all(np.isfinite(v).all() for v in out.values()):
        raise ValueError("incomplete matched outcomes")
    return out


def route(
    panel: pd.DataFrame,
    x: np.ndarray,
    probs: dict[str, np.ndarray],
    cost: np.ndarray,
    large: bool = False,
    stress: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Small trains on RK only and transfers to shifted, prints-only arrivals."""
    days = panel.day.to_numpy()
    primary = panel["sample"].to_numpy() == ("big" if large else "main")
    share = x[:, 0]
    arms = LARGE if large else SMALL
    rules = {name: np.full(len(x), j) for j, name in enumerate(arms)}
    if not large:
        for hold, name in [(False, "Balanced"), (True, "Split")]:
            rules[name] = pd.Index(arms).get_indexer(pd.Index(entry_rule(share, hold_thin=hold)))
    designs = {
        "share-ridge": (np.column_stack((share, share**2)), "ridge"),
        "direct-ridge": (np.column_stack((x, share**2)), "ridge"),
        "direct-boost": (x, "boost"),
    }
    if large and stress is not None:
        designs["stress-mix-boost"] = (x, "boost")
    for name, p in probs.items():
        designs["via-" + name] = (np.column_stack([p, (p - 0.5) ** 2]), "ridge")
    for name, (z, method) in designs.items():
        selected = np.full(len(x), -1)
        restricted = np.full(len(x), -1)
        for start in STARTS[1:]:
            tr, te = split(days, start)
            tr &= primary
            if name.startswith("via-"):
                # Only earlier forward predictions, never in-fit forecasts, train this layer.
                tr &= days >= DAYS[2]
            label = cost[tr, :3]
            if name == "stress-mix-boost" and stress is not None:
                label = 0.5 * (label + stress[tr])
            selected[te] = choose(z[tr], label, z[te], method)
            if not large:
                restricted[te] = choose(z[tr], label[:, :2], z[te], method)
        rules[name] = selected
        if not large:
            rules["nohold-" + name] = restricted
    return rules


def summarize(
    cell: str,
    panel: pd.DataFrame,
    world: dict[str, np.ndarray],
    rules: dict[str, np.ndarray],
    ref: int,
    denom: int | None,
) -> list[dict[str, object]]:
    days = panel.day.to_numpy()
    ii = np.flatnonzero(days >= DAYS[5])
    results = []
    for name, choices in rules.items():
        a = choices[ii]
        if (a < 0).any():
            raise ValueError("incomplete forward choices")
        c, t, sweep = [world[k][ii, a] for k in FIELDS]
        saves = world["cost_ticks"][ii, ref] - c
        base = world["cost_ticks"][ii, denom] if denom is not None else np.full(len(c), np.nan)
        d = days[ii]
        daily = pd.Series(saves).groupby(d).mean().to_numpy()
        lo, hi = interval(daily)
        gap = c - 0.5 * base
        glo, ghi = interval(pd.Series(gap).groupby(d).mean().to_numpy())
        tail = (c >= 2).astype(float) - (world["cost_ticks"][ii, ref] >= 2)
        _, tail_high = interval(pd.Series(tail).groupby(d).mean().to_numpy())
        row: dict[str, object] = {
            "cell": cell,
            "rule": name,
            "n": len(c),
            "cost_ticks": c.mean(),
            "save_ticks": saves.mean(),
            "lo_ticks": lo,
            "hi_ticks": hi,
            "days": (daily > 0).sum(),
            "cut_pct": 100 * (1 - c.mean() / base.mean()),
            "gap_ticks": gap.mean(),
            "glo": glo,
            "ghi": ghi,
            "mean_s": t.mean(),
            "sweep_pct": sweep.mean() * 100,
            "tail2_pct": (c >= 2).mean() * 100,
            "tail_high_pp": tail_high * 100,
            "es95_ticks": np.sort(c)[int(0.95 * len(c)) :].mean(),
            "second_pct": 100 * (a == 1).mean(),
            "third_pct": 100 * (a == 2).mean(),
        }
        if "Split" in rules:
            for control in ("Split", "Balanced", "via-share", "fresh300"):
                diff = world["cost_ticks"][ii, rules[control][ii]] - c
                lwr, upr = interval(pd.Series(diff).groupby(d).mean().to_numpy())
                row[control + "_ticks"] = diff.mean()
                row[control + "_lo"] = lwr
                row[control + "_hi"] = upr
        for root in ROOTS:
            row[root] = saves[panel.root.to_numpy()[ii] == root].mean()
        for key, which in [
            ("low", panel.rv60_ticks.to_numpy()[ii] < 1.5),
            ("high", panel.rv60_ticks.to_numpy()[ii] >= 1.5),
        ]:
            row[key + "_ticks"] = saves[which].mean()
            row[key + "_n"] = which.sum()
        results.append(row)
    return results


def main() -> None:
    panel = pd.read_parquet(OUT / "panel.parquet")
    small, prints, big = inputs()
    ix = [*KEY, "sample"]
    if (
        not panel[ix]
        .sort_values(ix, ignore_index=True)
        .equals(keys(small, prints, big).sort_values(ix, ignore_index=True))
    ):
        raise ValueError("unmatched development keys")
    if not np.array_equal(np.unique(panel.day), DAYS):
        raise ValueError("expected development days")
    x = design(panel)
    forecasts = probabilities(panel, x)
    decomposition(panel, forecasts).to_csv(OUT / "decomposition.csv", index=False)
    metrics = forecast_metrics(panel, forecasts)
    metrics.to_csv(OUT / "forecasts.csv", index=False)
    print(metrics.round(5).to_string(index=False), flush=True)

    m = panel["sample"] == "main"
    p = panel["sample"] == "prints"
    b = panel["sample"] == "big"
    rk = matrix(small, panel[m], SMALL + ["B0"])
    strict = matrix(prints, panel[p], SMALL)
    order = pd.concat([panel[m], panel[p]], ignore_index=True)
    idx = np.r_[np.flatnonzero(m), np.flatnonzero(p)]
    prob = {name: v[idx] for name, v in forecasts.items()}
    stacked = np.vstack([rk["cost_ticks"][:, :3], strict["cost_ticks"]])
    decisions = route(order, x[idx], prob, stacked)
    rk_rules = {name: r[: m.sum()] for name, r in decisions.items()}
    rk_rules["B0"] = np.full(m.sum(), 3)
    strict_rules = {name: r[m.sum() :] for name, r in decisions.items()}
    results = summarize("RK1k", panel[m], rk, rk_rules, 0, 3)
    results += summarize("prints1k", panel[p], strict, strict_rules, 0, None)

    large = {}
    for label in ("RK", "prints"):
        frame = big.loc[big.world == label].rename(columns={"arm": "rule"})
        large[label] = matrix(frame, panel[b], LARGE)
        large[label + "-stress"] = matrix(frame, panel[b], ["full", "cap10_absorb", "cap5_absorb"])
    routes = route(
        panel[b], x[b], {}, large["RK"]["cost_ticks"], True, large["RK-stress"]["cost_ticks"]
    )
    for label, world in large.items():
        results += summarize(label + "50k", panel[b], world, routes, 1, 0)
    report = pd.DataFrame(results)
    report.to_csv(OUT / "execution.csv", index=False)
    print(report.round(5).to_string(index=False))


if __name__ == "__main__":
    main()
