"""Stage B of the adv study: causal per-event features and the shared targets (SPEC.md).

Built from the per-event raw state of ``adv_raw.py`` (runs/adv/raw/{day}_{root}.npz) of the four
contracts of a day. Every feature of event i uses only that event's state and earlier events of
the same day (cumulative counters differenced at the last event with ts_recv <= t - w), and, for
the other contracts, their last event with ts_recv <= t (the same receive clock). Features are
oriented to a resting order on side s (+1 = a resting bid, -1 = a resting ask): "own" is the
order's side, "far" the other, and every signed quantity is multiplied by s so that positive =
pressure AGAINST the resting order (the mid going away from it).

Targets (SPEC.md, "Shared targets"), m = (bid + ask) / 2 in ticks at the end of each event:
- next: the next change of m after t is against;
- a5, a10: m(t + 5 s) - m(t) >= 1 tick against (mid in force then);
- run2: within 10 s the largest adverse excursion of m reaches >= 2 ticks;
- flick: given that the next change is against, m is back at or better than m(t) within 100 ms
  OF THAT ADVERSE CHANGE (nan when the next change is not against); flick1: the same within 1 ms.
Targets that look past the end of the window [07:55, 15:35) are nan.

  sample <day>     training rows: 30,000 events per contract drawn at random among the events in
                   [08:00, 15:00) New York at which the top of book (best prices or sizes) changed,
                   each with a random side; writes runs/adv/sample/{day}.parquet
"""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO
from ustexec.rules import TICK

NY = ZoneInfo("America/New_York")
RAW = REPO / "runs" / "adv" / "raw"
SAMPLE = REPO / "runs" / "adv" / "sample"
ROOTS = ("ZN", "ZF", "ZB", "UB")
MS = 1_000_000
SEC = 1_000_000_000
FLOW_W = (50 * MS, 500 * MS, 5 * SEC)
WNAME = {50 * MS: "50ms", 500 * MS: "500ms", 5 * SEC: "5s"}
EVENTS_NY = ((8, 30), (10, 0), (13, 0), (14, 0))
TARGETS = ("next", "a5", "a10", "run2", "flick", "flick1", "a5t", "a10t", "run2t")
N_SAMPLE = 30_000

# Feature groups (for drop-one-group / add-one-group): name -> feature names
GROUPS: dict[str, list[str]] = {
    "imb": ["imb1"],
    "depth": [
        "imb3",
        "log_own1",
        "log_far1",
        "log_own2",
        "log_far2",
        "log_own3",
        "log_far3",
        "far2_over_far1",
    ],
    "mbo": [
        "log_n_own1",
        "log_n_far1",
        "log_msz_own1",
        "log_msz_far1",
        "max_own_share",
        "max_far_share",
        "log_max_far",
    ],
    "ofi": [f"ofi_{WNAME[w]}" for w in FLOW_W],
    "trades": [f"str_{WNAME[w]}" for w in FLOW_W] + ["log_since_trade_ms"],
    "addcancel": [
        f"{k}_{s}_{WNAME[w]}" for k in ("add", "can") for s in ("own", "far") for w in FLOW_W
    ]
    + [f"dep_{s}_{WNAME[w]}" for s in ("own", "far") for w in FLOW_W[1:]],
    "price": [
        "spread_ticks",
        "log_since_mid_ms",
        "last_move_against",
        "dm_500ms",
        "dm_5s",
        "dm_60s",
        "log_nmoves_5s",
        "log_nmoves_60s",
        "absmove_60s",
    ],
    "cross": [f"x{r}_{k}_{w}" for r in ROOTS for k in ("dm", "ofi") for w in ("500ms", "5s")],
    "levelkill": ["last_move_trade", "log_q_gone_last_move", "x_agree_500ms"],
    "time": ["hour_ny"] + [f"to_{h:02d}{m:02d}" for h, m in EVENTS_NY],
    "contract": [f"is_{r}" for r in ROOTS],
}
FEATURES: list[str] = [f for g in GROUPS.values() for f in g]


def slog(x: np.ndarray) -> np.ndarray:
    return np.sign(x) * np.log1p(np.abs(x))


class Day:
    """Raw arrays of one day, the four contracts, with derived cumulative series."""

    def __init__(self, day: str) -> None:
        if day not in dev_days():
            raise ValueError("development days only")
        self.day = day
        self.z: dict[str, dict[str, np.ndarray]] = {}
        for r in ROOTS:
            f = np.load(RAW / f"{day}_{r}.npz")
            d = {k: f[k] for k in f.files}
            tick = TICK[r]
            d["m2"] = (d["bb"] + d["ba"]) // tick  # twice the mid, in ticks
            bb, ba, qb, qa = d["bb"], d["ba"], d["qb1"], d["qa1"]
            e = np.zeros(len(bb), dtype=np.float64)
            e[1:] = (
                (bb[1:] >= bb[:-1]) * qb[1:]
                - (bb[1:] <= bb[:-1]) * qb[:-1]
                - (ba[1:] <= ba[:-1]) * qa[1:]
                + (ba[1:] >= ba[:-1]) * qa[:-1]
            )
            d["ofi_c"] = np.cumsum(e)  # Cont-Kukanov-Stoikov order-flow imbalance, + = buying
            dm = np.zeros(len(bb), dtype=np.int64)
            dm[1:] = np.diff(d["m2"])
            d["nmv_c"] = np.cumsum(dm != 0)
            d["absmv_c"] = np.cumsum(np.abs(dm))
            chg_ts = np.where(dm != 0, d["ts"], 0)
            chg_ts[0] = d["ts"][0]
            d["t_mid"] = np.maximum.accumulate(chg_ts)
            sgn = np.sign(dm)
            idx = np.where(dm != 0, np.arange(len(dm)), 0)
            d["last_dir"] = sgn[np.maximum.accumulate(idx)]
            d["str_c"] = (d["fil_a"] - d["fil_b"]).astype(
                np.float64
            )  # lots bought at the ask - sold
            # how the last mid change happened (literature: a trade that clears a real queue is the
            # sustained move, a cancel on a thin queue the flicker): with a trade in the event, and
            # the size of the level that went (the far level that broke; 0 when the mid moved
            # because a new better price was added)
            tr_ev = np.zeros(len(bb), dtype=bool)
            tr_ev[1:] = np.diff(d["n_tr"]) > 0
            gone = np.zeros(len(bb), dtype=np.int64)
            up_gone = (dm > 0) & np.r_[False, ba[1:] > ba[:-1]]
            dn_gone = (dm < 0) & np.r_[False, bb[1:] < bb[:-1]]
            gone[1:] = np.where(up_gone[1:], qa[:-1], np.where(dn_gone[1:], qb[:-1], 0))
            li = np.maximum.accumulate(idx)
            d["lm_trade"] = (tr_ev[li] & (li > 0)).astype(np.float64)
            d["lm_gone"] = gone[li].astype(np.float64)
            self.z[r] = d

    def back(self, r: str, t: np.ndarray, w: int) -> np.ndarray:
        """Index of the last event of contract r with ts <= t - w (0 when none)."""
        return np.maximum(np.searchsorted(self.z[r]["ts"], t - w, side="right") - 1, 0)

    def features(self, root: str, idx: np.ndarray, s: np.ndarray) -> np.ndarray:
        """Feature matrix (len(idx) x FEATURES), float32, for events ``idx`` of ``root`` and
        sides ``s`` (+1 resting bid, -1 resting ask)."""
        d = self.z[root]
        tick = TICK[root]
        t = d["ts"][idx]
        bid = s > 0
        sf = s.astype(np.float64)
        f: dict[str, np.ndarray] = {}

        def pick(b: str, a: str) -> tuple[np.ndarray, np.ndarray]:
            vb, va = d[b][idx].astype(np.float64), d[a][idx].astype(np.float64)
            return np.where(bid, vb, va), np.where(bid, va, vb)

        o1, f1 = pick("qb1", "qa1")
        o2, f2 = pick("qb2", "qa2")
        o3, f3 = pick("qb3", "qa3")
        no, nf = pick("nb1", "na1")
        mo, mf = pick("mxb1", "mxa1")
        f["imb1"] = o1 / np.maximum(o1 + f1, 1)
        f["imb3"] = (o1 + o2 + o3) / np.maximum(o1 + o2 + o3 + f1 + f2 + f3, 1)
        for k, v in (
            ("own1", o1),
            ("far1", f1),
            ("own2", o2),
            ("far2", f2),
            ("own3", o3),
            ("far3", f3),
        ):
            f[f"log_{k}"] = np.log1p(v)
        f["far2_over_far1"] = np.log1p(f2) - np.log1p(f1)
        f["log_n_own1"] = np.log1p(no)
        f["log_n_far1"] = np.log1p(nf)
        f["log_msz_own1"] = np.log1p(o1 / np.maximum(no, 1))
        f["log_msz_far1"] = np.log1p(f1 / np.maximum(nf, 1))
        f["max_own_share"] = mo / np.maximum(o1, 1)
        f["max_far_share"] = mf / np.maximum(f1, 1)
        f["log_max_far"] = np.log1p(mf)
        backs = {w: self.back(root, t, w) for w in (*FLOW_W, 60 * SEC)}
        for w in FLOW_W:
            j = backs[w]
            nm = WNAME[w]
            f[f"ofi_{nm}"] = slog(sf * (d["ofi_c"][idx] - d["ofi_c"][j]))
            f[f"str_{nm}"] = slog(sf * (d["str_c"][idx] - d["str_c"][j]))
            for k, (cb, ca) in (("add", ("add_b", "add_a")), ("can", ("can_b", "can_a"))):
                vb = (d[cb][idx] - d[cb][j]).astype(np.float64)
                va = (d[ca][idx] - d[ca][j]).astype(np.float64)
                f[f"{k}_own_{nm}"] = np.log1p(np.where(bid, vb, va))
                f[f"{k}_far_{nm}"] = np.log1p(np.where(bid, va, vb))
            if w > 50 * MS:
                nb = (
                    (d["can_b"][idx] - d["can_b"][j])
                    + (d["fil_b"][idx] - d["fil_b"][j])
                    - (d["add_b"][idx] - d["add_b"][j])
                ).astype(np.float64)
                na = (
                    (d["can_a"][idx] - d["can_a"][j])
                    + (d["fil_a"][idx] - d["fil_a"][j])
                    - (d["add_a"][idx] - d["add_a"][j])
                ).astype(np.float64)
                f[f"dep_own_{nm}"] = slog(np.where(bid, nb, na) / (o1 + 1.0))
                f[f"dep_far_{nm}"] = slog(np.where(bid, na, nb) / (f1 + 1.0))
        f["log_since_trade_ms"] = np.log1p(np.maximum(t - d["t_tr"][idx], 0) / MS)
        f["log_since_trade_ms"][d["t_tr"][idx] == 0] = np.log1p(3.6e6)
        f["spread_ticks"] = ((d["ba"][idx] - d["bb"][idx]) / tick).astype(np.float64)
        f["log_since_mid_ms"] = np.log1p(np.maximum(t - d["t_mid"][idx], 0) / MS)
        f["last_move_against"] = sf * d["last_dir"][idx]
        m2 = d["m2"]
        f["dm_500ms"] = sf * (m2[idx] - m2[backs[500 * MS]]) / 2.0
        f["dm_5s"] = sf * (m2[idx] - m2[backs[5 * SEC]]) / 2.0
        f["dm_60s"] = sf * (m2[idx] - m2[backs[60 * SEC]]) / 2.0
        f["log_nmoves_5s"] = np.log1p(d["nmv_c"][idx] - d["nmv_c"][backs[5 * SEC]])
        f["log_nmoves_60s"] = np.log1p(d["nmv_c"][idx] - d["nmv_c"][backs[60 * SEC]])
        f["absmove_60s"] = (d["absmv_c"][idx] - d["absmv_c"][backs[60 * SEC]]) / 2.0
        for r in ROOTS:
            x = self.z[r]
            # own contract: this event itself; other contracts: their last event with a receive time
            # strictly before t (events of the same packet are not joined: a tie reads the packet end)
            jn = idx.copy() if r == root else np.searchsorted(x["ts"], t, side="left") - 1
            ok = jn >= 0
            jn = np.maximum(jn, 0)
            for w, nm in ((500 * MS, "500ms"), (5 * SEC, "5s")):
                jb = self.back(r, t, w)
                f[f"x{r}_dm_{nm}"] = np.where(ok, sf * (x["m2"][jn] - x["m2"][jb]) / 2.0, 0.0)
                f[f"x{r}_ofi_{nm}"] = np.where(
                    ok, slog(sf * (x["ofi_c"][jn] - x["ofi_c"][jb])), 0.0
                )
        f["last_move_trade"] = d["lm_trade"][idx]
        f["log_q_gone_last_move"] = np.log1p(d["lm_gone"][idx])
        f["x_agree_500ms"] = sum(np.sign(f[f"x{r}_dm_500ms"]) for r in ROOTS if r != root)
        d0 = datetime.strptime(self.day, "%Y%m%d").replace(tzinfo=NY)
        t0 = int(d0.timestamp() * 1e9)
        hours = (t - t0) / 3.6e12
        f["hour_ny"] = hours
        for h, m in EVENTS_NY:
            f[f"to_{h:02d}{m:02d}"] = np.clip((h + m / 60.0 - hours) * 60.0, -120.0, 120.0)
        for r in ROOTS:
            f[f"is_{r}"] = np.full(len(idx), 1.0 if r == root else 0.0)
        return np.column_stack([f[k] for k in FEATURES]).astype(np.float32)

    def targets(self, root: str, idx: np.ndarray, s: np.ndarray) -> dict[str, np.ndarray]:
        """Targets measured from t' = t + 1 ms (when an action sent at t could land): the
        reference is the book in force at t'. Mid targets as in SPEC.md; touch targets (suffix t)
        on the order's own price: a5t / a10t = the best price on the order's side stands at least
        one tick beyond the order's price (bid above it for a resting buy) at t' + 5 s / 10 s,
        run2t = it reaches two ticks beyond within 10 s."""
        d = self.z[root]
        ts, m2 = d["ts"], d["m2"]
        tick = TICK[root]
        sf = s.astype(np.int64)
        out: dict[str, np.ndarray] = {}
        t1 = ts[idx] + MS
        j0 = np.maximum(np.searchsorted(ts, t1, side="right") - 1, idx)
        t_end = ts[-1]
        rm = _Range(ts, m2)
        m0 = m2[j0]
        _, has, kk = rm.first_after(j0)
        nd = np.sign(rm.v[kk] - m0) * sf  # +1 = against
        out["next"] = np.where(has, (nd > 0).astype(np.float64), np.nan)
        for h, name in ((5, "a5"), (10, "a10")):
            th = t1 + h * SEC
            j = np.searchsorted(ts, th, side="right") - 1
            v = (m2[j] - m0) * sf
            out[name] = np.where(th <= t_end, (v >= 2).astype(np.float64), np.nan)
        th = t1 + 10 * SEC
        mx, mn, anych = rm.extremes(j0, th)
        exc = np.where(anych, np.where(sf > 0, mx - m0, m0 - mn), 0)
        out["run2"] = np.where(th <= t_end, (exc >= 4).astype(np.float64), np.nan)
        for win, name in ((100 * MS, "flick"), (MS, "flick1")):
            tw = rm.t[kk] + win
            k3 = np.searchsorted(rm.t, tw, side="right") - 1
            lo2 = np.minimum(kk + 1, len(rm.t) - 1)
            hi2 = np.maximum(np.minimum(k3, len(rm.t) - 1), lo2)
            some = k3 >= kk + 1
            back = np.where(sf > 0, rm.q(lo2, hi2, False) <= m0, rm.q(lo2, hi2, True) >= m0) & some
            ok = has & (nd > 0) & (tw <= t_end)
            out[name] = np.where(ok, back.astype(np.float64), np.nan)
        # touch targets: the order's own price P (best bid for a resting buy, best ask for a sell)
        bid = s > 0
        P = np.where(bid, d["bb"][idx], d["ba"][idx]) // tick
        rb, ra = _Range(ts, d["bb"] // tick), _Range(ts, d["ba"] // tick)
        for h, name in ((5, "a5t"), (10, "a10t")):
            th = t1 + h * SEC
            j = np.searchsorted(ts, th, side="right") - 1
            v = np.where(bid, d["bb"][j] // tick - P, P - d["ba"][j] // tick)
            out[name] = np.where(th <= t_end, (v >= 1).astype(np.float64), np.nan)
        th = t1 + 10 * SEC
        bmx, _, bany = rb.extremes(j0, th)
        _, amn, aany = ra.extremes(j0, th)
        b0, a0 = d["bb"][j0] // tick, d["ba"][j0] // tick
        exc = np.where(
            bid,
            np.maximum(np.where(bany, bmx, b0), b0) - P,
            P - np.minimum(np.where(aany, amn, a0), a0),
        )
        out["run2t"] = np.where(th <= t_end, (exc >= 2).astype(np.float64), np.nan)
        return out


class _Range:
    """Range max / min over the change points of a per-event series (sparse tables)."""

    def __init__(self, ts: np.ndarray, v: np.ndarray) -> None:
        self.ch = np.flatnonzero(np.diff(v) != 0) + 1
        if len(self.ch) == 0:
            self.ch = np.array([0])
        self.t, self.v = ts[self.ch], v[self.ch]
        self.tmax, self.tmin = [self.v], [self.v]
        lv = 1
        while (1 << lv) <= len(self.v):
            step = 1 << (lv - 1)
            a, b = self.tmax[-1], self.tmin[-1]
            self.tmax.append(np.maximum(a[:-step], a[step:]))
            self.tmin.append(np.minimum(b[:-step], b[step:]))
            lv += 1

    def first_after(self, j: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        k = np.searchsorted(self.ch, j, side="right")
        return k, k < len(self.ch), np.minimum(k, len(self.ch) - 1)

    def q(self, lo: np.ndarray, hi: np.ndarray, use_max: bool) -> np.ndarray:
        ln = np.maximum(hi - lo + 1, 1)
        lv = np.floor(np.log2(ln)).astype(np.int64)
        res = np.empty(len(lo), dtype=self.v.dtype)
        tabs = self.tmax if use_max else self.tmin
        for v in np.unique(lv):
            sel = lv == v
            tb = tabs[v]
            x = tb[np.minimum(lo[sel], len(tb) - 1)]
            y = tb[np.clip(hi[sel] - (1 << v) + 1, 0, len(tb) - 1)]
            res[sel] = np.maximum(x, y) if use_max else np.minimum(x, y)
        return res

    def extremes(
        self, j0: np.ndarray, t_hi: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Max and min of the series over its changes after event j0 up to time t_hi, and
        whether there was any."""
        k, has, kk = self.first_after(j0)
        k2 = np.searchsorted(self.t, t_hi, side="right") - 1
        anych = has & (k2 >= k)
        hi = np.maximum(np.minimum(k2, len(self.t) - 1), kk)
        return self.q(kk, hi, True), self.q(kk, hi, False), anych


def tob_changed(d: dict[str, np.ndarray]) -> np.ndarray:
    k = np.c_[d["bb"], d["ba"], d["qb1"], d["qa1"]]
    c = np.ones(len(k), dtype=bool)
    c[1:] = (np.diff(k, axis=0) != 0).any(axis=1)
    return c


def ny_ns(day: str, h: int, m: int) -> int:
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    return int(d.replace(hour=h, minute=m).timestamp() * 1e9)


def sample(day: str) -> Path:
    D = Day(day)
    parts = []
    rng = np.random.default_rng(int(day))
    for r in ROOTS:
        d = D.z[r]
        lo, hi = ny_ns(day, 8, 0), ny_ns(day, 15, 0)
        ts = d["ts"]
        last_of_packet = np.ones(len(ts), dtype=bool)
        last_of_packet[:-1] = ts[1:] != ts[:-1]
        cand = np.flatnonzero(
            tob_changed(d) & last_of_packet & (ts >= lo) & (ts < hi) & (d["ba"] > d["bb"])
        )
        # at most one row per 100 ms bucket (a random one), so busy seconds do not dominate
        cand = cand[rng.permutation(len(cand))]
        _, first = np.unique((ts[cand] - lo) // (100 * MS), return_index=True)
        cand = np.sort(cand[first])
        idx = np.sort(rng.choice(cand, size=min(N_SAMPLE, len(cand)), replace=False))
        s = np.where(rng.random(len(idx)) < 0.5, 1, -1)
        X = D.features(r, idx, s)
        df = pd.DataFrame(X, columns=FEATURES)
        for k, v in D.targets(r, idx, s).items():
            df[k] = v.astype(np.float32)
        df["day"] = day
        df["root"] = r
        df["ev"] = d["ev"][idx]
        df["s"] = s.astype(np.int8)
        parts.append(df)
    SAMPLE.mkdir(parents=True, exist_ok=True)
    out = SAMPLE / f"{day}.parquet"
    pd.concat(parts, ignore_index=True).to_parquet(out)
    return out


def main(argv: list[str]) -> int:
    if argv[0] == "sample":
        for day in argv[1:]:
            t0 = time.time()
            p = sample(day)
            print(day, f"{time.time() - t0:.0f}s", p.name, flush=True)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
