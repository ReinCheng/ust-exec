"""Causal arrival windows and separately computed future labels for development only."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from ustexec.mbo import REPO
from ustexec.rules import TICK

sys.path.insert(0, str(Path(__file__).resolve().parent))
from entry_analysis import DEV, KEY, order_keys
from entry_stress import DAYS, ROOTS, check_day

OUT = REPO / "runs/model_dev"
MS = 1_000_000
SECOND = 1000 * MS
WINDOWS_MS = (250, 2000, 10_000, 60_000)
TARGETS = ("move1", "move3", "move5", "adverse10s")
SMALL = DEV / "orders_RK_1k_1m_exch_exact_naf.parquet"


def inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    for day in DAYS:
        check_day(day)
    pairs = [(d, r) for d in DAYS for r in ROOTS]
    main = pd.read_parquet(SMALL)
    prints = pd.concat(
        [pd.read_parquet(REPO / f"runs/entry_dev/prints/{d}_{r}.parquet") for d, r in pairs],
        ignore_index=True,
    )
    prints = prints.loc[prints.rule.str.endswith("_1800")].copy()
    prints["rule"] = prints.rule.str.removesuffix("_1800")
    audit = pd.concat(
        [pd.read_parquet(REPO / f"runs/large_cap_dev/audit/{d}_{r}.parquet") for d, r in pairs],
        ignore_index=True,
    )
    if audit.bookout.any() or (audit.size_k != 50).any():
        raise ValueError("unexpected large-parent input")
    return main, prints, audit


def keys(small: pd.DataFrame, prints: pd.DataFrame, audit: pd.DataFrame) -> pd.DataFrame:
    big = audit.loc[(audit.world == "RK") & (audit.arm == "full"), KEY]
    if len(big) != 11424 or big.duplicated().any() or set(big.day) != set(DAYS):
        raise ValueError("incomplete audit orders")
    frames = [order_keys(small), order_keys(prints), big.sort_values(KEY)]
    return pd.concat(
        [x.assign(sample=s) for x, s in zip(frames, ("main", "prints", "big"), strict=True)],
        ignore_index=True,
    )


def features(
    q: dict[str, np.ndarray],
    t: np.ndarray,
    buy: np.ndarray,
    tick: int,
) -> pd.DataFrame:
    """All query indices are as-of receipt. No cross-sectional or whole-day fit."""
    ts, bb, ba, qb, qa, tt, tsz, tsd = (
        q[k] for k in ("ts", "bb", "ba", "qb", "qa", "tt", "tsz", "tsd")
    )
    if np.any(np.diff(ts) < 0) or np.any(np.diff(tt) < 0) or ts[0] > t.min() - 60 * SECOND:
        raise ValueError("unsorted or insufficient quote history")
    n = np.searchsorted(ts, t, "right") - 1
    side = np.where(buy, 1.0, -1.0)
    own = np.where(buy, qb[n], qa[n])
    far = np.where(buy, qa[n], qb[n])
    if min(own.min(), far.min()) <= 0:
        raise ValueError("two-sided quotes required")
    mid = (bb + ba) / (2 * tick)
    rows = {
        "share": own / (own + far),
        "log_own": np.log1p(own.astype(float)),
        "log_far": np.log1p(far.astype(float)),
        "spread_ticks": (ba[n] - bb[n]) / tick,
        "log_age_ms": np.log1p((t - ts[n]) / MS),
    }
    # Realized volatility from a one-second trailing grid suppresses sub-second flicker.
    grid = t[:, None] - np.arange(61) * SECOND
    past = mid[np.searchsorted(ts, grid, "right") - 1]
    rows["rv60_ticks"] = np.sqrt((np.diff(past, axis=1) ** 2).sum(axis=1))
    total = np.r_[0, tsz.astype(np.int64).cumsum()]
    net = np.r_[0, (tsz.astype(np.int64) * tsd).cumsum()]
    j = np.searchsorted(tt, t, "right")
    for ms in WINDOWS_MS:
        then = t - ms * MS
        b = np.searchsorted(ts, then, "right") - 1
        k = np.searchsorted(tt, then, "right")
        signed = (net[j] - net[k]) * side
        vol = total[j] - total[k]
        block = {
            "lag_share": np.where(buy, qb[b], qa[b]) / (qb[b] + qa[b]),
            "move_ticks": (mid[n] - mid[b]) * side,
            "log_quotes": np.log1p((n - b).astype(float)),
            "log_volume": np.log1p(vol.astype(float)),
            "trade_imb": signed / (1 + vol),
            "signed_flow_depth": np.arcsinh(signed / (own + far)),
        }
        rows.update({f"w{ms}_{name}": v for name, v in block.items()})
    return pd.DataFrame(rows)


def outcomes(q: dict[str, np.ndarray], t: np.ndarray, buy: np.ndarray, tick: int) -> pd.DataFrame:
    """Only outcomes see the future. Skip wide-spread flicker and coalesce tied receipt times."""
    ts, bb, ba = (q[k] for k in ("ts", "bb", "ba"))
    origin = t + MS
    end = origin + 300 * SECOND
    if ts[-1] < end.max():
        raise ValueError("short label window")
    at = np.searchsorted(ts, origin, "right") - 1
    later = np.searchsorted(ts, origin + 10 * SECOND, "right") - 1
    sign = np.where(buy, 1, -1)
    y = {}
    narrow = np.flatnonzero((ba - bb == tick) & np.r_[ts[1:] != ts[:-1], True])
    ix = narrow[np.r_[True, np.diff(bb[narrow]) != 0]]
    next_ix = np.searchsorted(ts[ix], origin, "right")
    for k in (1, 3, 5):
        idx = next_ix + k - 1
        dest = ix[np.minimum(idx, len(ix) - 1)]
        delta = sign * (bb[dest] - bb[at])
        valid = (ba[at] - bb[at] == tick) & (idx < len(ix)) & (ts[dest] <= end) & (delta != 0)
        y[f"move{k}"] = np.where(valid, (delta > 0).astype(float), np.nan)
    y["adverse10s"] = (sign * (bb[later] + ba[later] - bb[at] - ba[at]) > 0).astype(float)
    return pd.DataFrame(y)


def build() -> None:
    orders = keys(*inputs())
    chunks = []
    for day, group in orders.groupby("day"):
        check_day(str(day))
        with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
            for root, part in group.groupby("root"):
                q = {
                    k: f[f"{root}_v_0_{k}"]
                    for k in ("ts", "bb", "ba", "qb", "qa", "tt", "tsz", "tsd")
                }
                t, buy = part.t_arr.to_numpy(), part.is_buy.to_numpy()
                x = features(q, t, buy, TICK[str(root)])
                y = outcomes(q, t, buy, TICK[str(root)])
                chunks.append(pd.concat([part.reset_index(drop=True), x, y], axis=1))
                del q
    OUT.mkdir(exist_ok=True, parents=True)
    pd.concat(chunks, ignore_index=True).to_parquet(OUT / "panel.parquet", index=False)


if __name__ == "__main__":
    build()
