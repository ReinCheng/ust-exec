"""urg: causal direction features and forward mid targets on a 500 ms grid (development days only).

For each development day and each of ZT ZF ZN ZB UB (front contract), at every grid time t from
08:00:00 to 15:09:30 New York (the top-of-book cache ``runs/analysis/tob`` covers 07:50-15:10):

- own features, all as of receipt (records with ts_recv <= t): book imbalance, spread, microprice
  offset, touch size; mid returns over 1 s .. 15 min; signed trade flow and trade imbalance over
  1 s .. 5 min; Cont-Kukanov-Stoikov order-flow imbalance (OFI) over 1 s .. 60 s, scaled by the
  trailing touch size; realised volatility (1 s and 5 s sampling); number of mid changes;
  time of day; distance to the scheduled release times 08:30, 10:00, 13:00, 14:00 New York;
- cross-contract features: each other contract's returns (1, 10, 60, 300 s), signed flow (10, 60
  s) and book imbalance, as of the same t;
- SR3 (SOFR futures, read-only from ust-alpha's normalised trades): mean price change of eight
  fixed outrights (Z6 .. U8) over 10, 60, 300 s in bp, and their signed traded volume over 60 and
  300 s;
- targets (look forward, never features): y_h = mid(t + h) - mid(t) in ticks of the contract,
  h = 10, 30, 60, 300 s, NaN when t + h is past the end of the cache.

Output: ``runs/urg/feat/{day}.parquet`` (one row per root and grid time).
Usage: urg_features.py [day ...]   (default: all 17 development days; 3 processes)
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO, data_root
from ustexec.rules import TICK

NY = ZoneInfo("America/New_York")
ROOTS = ("ZT", "ZF", "ZN", "ZB", "UB")
STEP_NS = 500_000_000
SEC = 1_000_000_000
H_S = (10, 30, 60, 300)
RET_S = (1, 5, 10, 30, 60, 300, 900)
FLOW_S = (1, 5, 10, 30, 60, 300)
OFI_S = (1, 5, 10, 30, 60)
X_RET_S = (1, 10, 60, 300)
X_FLOW_S = (10, 60)
RELEASES = ((8, 30), (10, 0), (13, 0), (14, 0))
SR3 = ("SR3Z6", "SR3H7", "SR3M7", "SR3U7", "SR3Z7", "SR3H8", "SR3M8", "SR3U8")
SR3_DIR = data_root() / "norm/v1/trades/root=SR3"  # read-only, in the ust-alpha data folder
OUT = REPO / "runs/urg/feat"


def grid(day: str) -> np.ndarray:
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    t0 = int(d.replace(hour=8).timestamp() * SEC)
    t1 = int(d.replace(hour=15, minute=9, second=30).timestamp() * SEC)
    return np.arange(t0, t1 + 1, STEP_NS, dtype=np.int64)


def asof(ts: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Index of the last record received at or before t (0 when none: the first record)."""
    return np.maximum(np.searchsorted(ts, t, "right") - 1, 0)


class Tob:
    """One contract's top of book and trades, from the cache (receipt times)."""

    def __init__(self, f: np.lib.npyio.NpzFile, root: str) -> None:
        g = {k: f[f"{root}_v_0_{k}"] for k in ("ts", "bb", "ba", "qb", "qa", "tt", "tsz", "tsd")}
        if np.any(np.diff(g["ts"]) < 0) or np.any(np.diff(g["tt"]) < 0):
            raise ValueError(f"{root}: unsorted cache")
        tick = TICK[root]
        self.ts = g["ts"].astype(np.int64)
        bb, ba = g["bb"].astype(np.int64), g["ba"].astype(np.int64)
        qb, qa = g["qb"].astype(np.float64), g["qa"].astype(np.float64)
        ok = (bb > 0) & (ba > bb) & (qb > 0) & (qa > 0)
        # one-sided or crossed states keep the last two-sided values (forward fill)
        idx = np.where(ok, np.arange(len(ok)), 0)
        idx = np.maximum.accumulate(idx)
        self.bb, self.ba, self.qb, self.qa = bb[idx], ba[idx], qb[idx], qa[idx]
        self.mid = (self.bb + self.ba) / (2 * tick)
        self.spread = (self.ba - self.bb) / tick
        # order-flow imbalance increments (Cont, Kukanov, Stoikov 2014), first record 0
        e = np.zeros(len(self.ts))
        b0, b1, a0, a1 = self.bb[:-1], self.bb[1:], self.ba[:-1], self.ba[1:]
        e[1:] = (
            (b1 >= b0) * self.qb[1:]
            - (b1 <= b0) * self.qb[:-1]
            - (a1 <= a0) * self.qa[1:]
            + (a1 >= a0) * self.qa[:-1]
        )
        self.ofi = np.cumsum(e)
        self.depth = np.cumsum(0.5 * (self.qb + self.qa))
        chg = np.r_[0.0, (np.diff(self.mid) != 0).astype(float)]
        self.nchg = np.cumsum(chg)
        self.tt = g["tt"].astype(np.int64)
        sz = g["tsz"].astype(np.float64)
        self.vol = np.r_[0.0, np.cumsum(sz)]
        self.net = np.r_[0.0, np.cumsum(sz * g["tsd"])]
        self.end = int(self.ts[-1])

    def at(self, t: np.ndarray) -> np.ndarray:
        return asof(self.ts, t)

    def trades(self, t: np.ndarray, w_s: float) -> tuple[np.ndarray, np.ndarray]:
        j = np.searchsorted(self.tt, t, "right")
        k = np.searchsorted(self.tt, t - int(w_s * SEC), "right")
        return self.net[j] - self.net[k], self.vol[j] - self.vol[k]


def core(tb: Tob, t: np.ndarray) -> dict[str, np.ndarray]:
    """The features also shown to the other contracts."""
    n = tb.at(t)
    out = {"imb": (tb.qb[n] - tb.qa[n]) / (tb.qb[n] + tb.qa[n])}
    for w in X_RET_S:
        out[f"ret{w}"] = tb.mid[n] - tb.mid[tb.at(t - w * SEC)]
    for w in X_FLOW_S:
        net, _ = tb.trades(t, w)
        out[f"flow{w}"] = np.arcsinh(net / 100.0)
    return out


def own(tb: Tob, t: np.ndarray, day: str, tick: int) -> dict[str, np.ndarray]:
    n = tb.at(t)
    qb, qa = tb.qb[n], tb.qa[n]
    touch = 0.5 * (qb + qa)
    j300 = tb.at(t - 300 * SEC)
    avg_touch = np.maximum((tb.depth[n] - tb.depth[j300]) / np.maximum(n - j300, 1), 1.0)
    micro = (tb.bb[n] * qa + tb.ba[n] * qb) / (qa + qb)
    out: dict[str, np.ndarray] = {
        "imb": (qb - qa) / (qb + qa),
        "spread": tb.spread[n],
        "micro_off": (micro - 0.5 * (tb.bb[n] + tb.ba[n])) / tick,
        "log_touch": np.log1p(touch),
        "touch_rel": touch / avg_touch,
        "log_age_ms": np.log1p((t - tb.ts[n]) / 1e6),
    }
    for w in RET_S:
        out[f"ret{w}"] = tb.mid[n] - tb.mid[tb.at(t - w * SEC)]
    for w in FLOW_S:
        net, vol = tb.trades(t, w)
        out[f"flow{w}"] = np.arcsinh(net / avg_touch * 10.0)
        out[f"timb{w}"] = net / (vol + 1.0)
        out[f"lvol{w}"] = np.log1p(vol)
    for w in OFI_S:
        out[f"ofi{w}"] = (tb.ofi[n] - tb.ofi[tb.at(t - w * SEC)]) / avg_touch
    # realised volatility: 1 s sampling over 60 s, 5 s sampling over 300 s (ticks)
    p1 = tb.mid[tb.at(t[:, None] - np.arange(61)[None, :] * SEC)]
    out["rv60"] = np.sqrt((np.diff(p1, axis=1) ** 2).sum(axis=1))
    p5 = tb.mid[tb.at(t[:, None] - np.arange(0, 301, 5)[None, :] * SEC)]
    out["rv300"] = np.sqrt((np.diff(p5, axis=1) ** 2).sum(axis=1))
    for w in (10, 60):
        out[f"nchg{w}"] = tb.nchg[n] - tb.nchg[tb.at(t - w * SEC)]
    # clock
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    t8 = int(d.replace(hour=8).timestamp() * SEC)
    out["tod_min"] = (t - t8) / (60 * SEC)
    marks = np.array([int(d.replace(hour=h, minute=m).timestamp() * SEC) for h, m in RELEASES])
    since = t[:, None] - marks[None, :]
    last = np.where(since >= 0, since, np.iinfo(np.int64).max).min(axis=1)
    nxt = np.where(since < 0, -since, np.iinfo(np.int64).max).min(axis=1)
    out["since_rel_s"] = np.minimum(last / SEC, 3600.0)
    out["to_rel_s"] = np.minimum(nxt / SEC, 3600.0)
    return out


def sr3(day: str, t: np.ndarray) -> dict[str, np.ndarray]:
    iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    files = sorted((SR3_DIR / f"date={iso}").glob("B_stir-*.parquet"))
    out: dict[str, np.ndarray] = {}
    if not files:
        for w in (10, 60, 300):
            out[f"sr3_ret{w}"] = np.full(len(t), np.nan)
        for w in (60, 300):
            out[f"sr3_flow{w}"] = np.full(len(t), np.nan)
        return out
    cols = ["ts_recv", "side", "price", "size", "symbol"]
    df = pd.concat(pd.read_parquet(f, columns=cols) for f in files)
    df = df[df["symbol"].isin(SR3)].copy()
    df["ts"] = df["ts_recv"].astype("int64")
    df = df.sort_values("ts", kind="stable")
    rets = {w: np.zeros(len(t)) for w in (10, 60, 300)}
    cnt = np.zeros(len(t))
    for _, g in df.groupby("symbol"):
        ts, px = g["ts"].to_numpy(), g["price"].to_numpy() * 100.0  # bp of rate (price = 100 - r)
        have = np.searchsorted(ts, t, "right") - 1 >= 0
        cnt += have
        for w in rets:
            now = px[asof(ts, t)]
            then = px[asof(ts, t - w * SEC)]
            rets[w] += np.where(have, now - then, 0.0)
    for w, total in rets.items():
        out[f"sr3_ret{w}"] = total / np.maximum(cnt, 1)
    ts = df["ts"].to_numpy()
    sgn = np.where(
        df["side"].to_numpy() == "B", 1.0, np.where(df["side"].to_numpy() == "A", -1.0, 0)
    )
    net = np.r_[0.0, np.cumsum(sgn * df["size"].to_numpy())]
    for w in (60, 300):
        j = np.searchsorted(ts, t, "right")
        k = np.searchsorted(ts, t - w * SEC, "right")
        out[f"sr3_flow{w}"] = np.arcsinh((net[j] - net[k]) / 100.0)
    return out


def build_day(day: str) -> str:
    if day not in dev_days():
        raise ValueError("development days only")
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{day}.parquet"
    if path.exists():
        return f"{day} cached"
    t = grid(day)
    with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
        tobs = {r: Tob(f, r) for r in ROOTS}
    cores = {r: core(tb, t) for r, tb in tobs.items()}
    s3 = sr3(day, t)
    frames = []
    for r, tb in tobs.items():
        cols: dict[str, np.ndarray] = {"t": t}
        cols |= {f"o_{k}": v for k, v in own(tb, t, day, TICK[r]).items()}
        for x in ROOTS:
            if x != r:
                cols |= {f"x{x}_{k}": v for k, v in cores[x].items()}
        cols |= s3
        n = tb.at(t)
        for h in H_S:
            th = t + h * SEC
            y = tb.mid[tb.at(th)] - tb.mid[n]
            cols[f"y{h}"] = np.where(th <= tb.end, y, np.nan)
        df = pd.DataFrame(cols)
        # cross-contract columns are named by contract; for one model per contract this is fine
        df.insert(0, "root", r)
        frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    flt = out.select_dtypes("float64").columns
    out[flt] = out[flt].astype(np.float32)
    out.to_parquet(path, index=False)
    return f"{day} {len(out)} rows"


def main(argv: list[str]) -> None:
    days = argv or dev_days()
    with ProcessPoolExecutor(3) as ex:
        for msg in ex.map(build_day, days):
            print(msg, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
