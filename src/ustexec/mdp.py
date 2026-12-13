"""Discretized state, actions and a Bellman solver for a data-driven optimal small-order policy.

The order is seen from its own side: for a buy, "own" is the bid and "far" the ask, and an
"adverse" price change is up. Sells are mirrored, so one table serves both sides.

State digits (most significant first), see ``encode``:

- ``size``: 0 = small order (at most ``split`` lots), 1 = larger;
- ``spread``: 0 = one tick, 1 = two ticks or more;
- ``imb``: bucket of own / (own + far) real touch queues, edges ``IMB_EDGES``;
- ``depth``: 0 = far touch queue <= ``depth`` lots, 1 = deeper;
- ``status``: our order, ``STATUS_NAMES`` (queue position as the share of the level ahead of us);
- ``vol``: 0 = fewer than ``vol`` mid changes over the last ``VOL_NS``, 1 = at least that many;
- ``drift``: sign of the adverse mid change over the last ``DRIFT_NS`` (0 down, 1 flat, 2 up);
- ``cross``: sign of the other contract's adverse mid change over the window
  (t - ``CROSS_LAG_NS`` - ``CROSS_WIN_NS``, t - ``CROSS_LAG_NS``], i.e. information that has
  been received at least one millisecond earlier (0 down, 1 flat, 2 up);
- ``moves``: how many ticks our side's best price has moved against us since arrival (0, 1, 2+).

Actions (``ACTIONS``): rest at the touch, rest one tick inside a wide spread, rest one tick behind
the touch, cross now (a FAK at the far touch), wait (no order). ``DEFAULT`` (-1) is B1
(``wide_never``): inside when the spread is wide, else the touch.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

IMB_EDGES = (0.25, 0.5, 0.75, 0.9, 0.95)
VOL_NS = 5_000_000_000
DRIFT_NS = 2_000_000_000
CROSS_LAG_NS = 1_000_000
CROSS_WIN_NS = 5_000_000

STATUS_NAMES = (
    "none",  # no order resting
    "touch_back",  # at the touch, more than half of the level ahead of us
    "touch_mid",  # at the touch, 10-50% ahead
    "touch_front",  # at the touch, under 10% ahead
    "inside",  # alone at a price better than the real best on our side
    "behind_back",  # behind the touch (deliberately, or the price moved away), > 50% ahead
    "behind_front",  # behind the touch, <= 50% ahead
)
NONE, T_BACK, T_MID, T_FRONT, INSIDE, B_BACK, B_FRONT = range(7)

ACTIONS = ("touch", "inside", "behind", "cross", "wait")
A_TOUCH, A_INSIDE, A_BEHIND, A_CROSS, A_WAIT = range(5)
ACTIONS_ALL = (A_TOUCH, A_INSIDE, A_BEHIND, A_CROSS, A_WAIT)
DEFAULT = -1

RADIX = (
    ("size", 2),
    ("spread", 2),
    ("imb", len(IMB_EDGES) + 1),
    ("depth", 2),
    ("status", len(STATUS_NAMES)),
    ("vol", 2),
    ("drift", 3),
    ("cross", 3),
    ("moves", 3),
)
N_STATES = int(np.prod([r for _, r in RADIX]))


def imb_bucket(own_q: int, far_q: int) -> int:
    tot = own_q + far_q
    x = own_q / tot if tot else 0.5
    for i, e in enumerate(IMB_EDGES):
        if x < e:
            return i
    return len(IMB_EDGES)


def sign3(x: float) -> int:
    return 0 if x < 0 else (2 if x > 0 else 1)


def share_bucket(ahead: int, level_q: int, front: float, back: float) -> int:
    """0 = back (share ahead > back), 1 = middle, 2 = front (share ahead < front)."""
    s = ahead / level_q if level_q > 0 else 0.0
    return 0 if s > back else (2 if s < front else 1)


def encode(digits: dict[str, int]) -> int:
    idx = 0
    for name, r in RADIX:
        d = digits[name]
        if not 0 <= d < r:
            raise ValueError(f"{name}={d} out of range {r}")
        idx = idx * r + d
    return idx


def decode(idx: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, r in reversed(RADIX):
        out[name] = idx % r
        idx //= r
    return {name: out[name] for name, _ in RADIX}


def default_action(spread_wide: bool) -> int:
    return A_INSIDE if spread_wide else A_TOUCH


def feasible(spread_wide: bool) -> tuple[int, ...]:
    """Distinct actions in a state (inside a one-tick spread is not possible)."""
    if spread_wide:
        return (A_TOUCH, A_INSIDE, A_BEHIND, A_CROSS, A_WAIT)
    return (A_TOUCH, A_BEHIND, A_CROSS, A_WAIT)


# ----- Bellman solver --------------------------------------------------------------------------


@dataclass(slots=True)
class Model:
    """Empirical controlled transitions, one row per (state, action) sample.

    A sample is: from state ``s`` under action ``a`` the order collects ``r`` (ticks per lot still
    to do at ``s``: fills against the mid at ``s``, the mid change on the lots carried on, a time
    penalty) and carries the share ``w`` of its lots on to state ``s2`` (``w`` = 0: done).
    """

    s: np.ndarray
    a: np.ndarray
    r: np.ndarray
    w: np.ndarray
    s2: np.ndarray
    c: np.ndarray | None = None  # cluster of each sample (orders sharing a market path)


@dataclass(slots=True)
class Solution:
    v: np.ndarray  # value per state (expected cost to completion, ticks per lot, vs the mid now)
    q: np.ndarray  # (N_STATES, 5) action values, nan where not estimated
    n: np.ndarray  # (N_STATES, 5) sample counts
    se: np.ndarray  # (N_STATES, 5) standard error of the one-step backed-up value
    policy: np.ndarray  # chosen action per state (DEFAULT where the data do not support a change)
    iters: int


@dataclass(slots=True)
class _Agg:
    """Sufficient statistics of a Model for value iteration."""

    cnt: np.ndarray  # (N_STATES * n_actions,) samples per (s, a)
    sr: np.ndarray  # sum of r per (s, a)
    sr2: np.ndarray  # sum of r^2 per (s, a)
    key: np.ndarray  # (s, a) key of each (s, a, s2) group
    s2: np.ndarray  # s2 of each group
    sw: np.ndarray  # sum of w per group
    srw: np.ndarray  # sum of r * w per group
    sw2: np.ndarray  # sum of w^2 per group


def _aggregate(m: Model) -> _Agg:
    na = len(ACTIONS)
    size = N_STATES * na
    key = m.s.astype(np.int64) * na + m.a.astype(np.int64)
    cnt = np.bincount(key, minlength=size).astype(np.float64)
    sr = np.bincount(key, weights=m.r, minlength=size)
    sr2 = np.bincount(key, weights=m.r * m.r, minlength=size)
    go = m.w > 0
    k2 = key[go] * N_STATES + m.s2[go].astype(np.int64)
    u, inv = np.unique(k2, return_inverse=True)
    w, r = m.w[go], m.r[go]
    return _Agg(
        cnt=cnt,
        sr=sr,
        sr2=sr2,
        key=u // N_STATES,
        s2=u % N_STATES,
        sw=np.bincount(inv, weights=w),
        srw=np.bincount(inv, weights=r * w),
        sw2=np.bincount(inv, weights=w * w),
    )


def _q(ag: _Agg, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mean and standard error of the backed-up value r + w v(s2), per (s, a)."""
    size = len(ag.cnt)
    vs = v[ag.s2]
    sy = ag.sr + np.bincount(ag.key, weights=ag.sw * vs, minlength=size)
    sy2 = (
        ag.sr2
        + 2 * np.bincount(ag.key, weights=ag.srw * vs, minlength=size)
        + np.bincount(ag.key, weights=ag.sw2 * vs * vs, minlength=size)
    )
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = sy / ag.cnt
        var = np.maximum(sy2 / ag.cnt - mean * mean, 0.0)
        se = np.sqrt(var / ag.cnt)
    na = len(ACTIONS)
    return mean.reshape(N_STATES, na), se.reshape(N_STATES, na)


def _wide() -> np.ndarray:
    return np.array([decode(i)["spread"] == 1 for i in range(N_STATES)])


def solve(
    m: Model,
    min_n: int = 200,
    t_min: float = 2.0,
    max_iter: int = 1000,
    tol: float = 1e-7,
    allowed: tuple[int, ...] = (A_TOUCH, A_INSIDE, A_BEHIND, A_CROSS, A_WAIT),
) -> Solution:
    """Value iteration on the empirical model.

    Each state starts at B1 (the default action). An action replaces the default only where it
    has at least ``min_n`` samples and its value is lower than the default's by at least ``t_min``
    standard errors (of the difference of the two backed-up sample means, treated as
    independent). A state with no sample of its default action is given the mean default value.

    With clusters (``m.c``), the standard errors are cluster-robust: a first pass gives the
    values, the design effect (clustered / naive variance, at least 1) of every (state, action)
    is measured at those values, and a second pass uses the inflated standard errors.
    """
    if m.c is None:
        return _solve(m, None, min_n, t_min, max_iter, tol, allowed)
    first = _solve(m, None, min_n, t_min, max_iter, tol, allowed)
    deff = design_effect(m, first.v)
    return _solve(m, deff, min_n, t_min, max_iter, tol, allowed)


def design_effect(m: Model, v: np.ndarray) -> np.ndarray:
    """(N_STATES, n_actions) ratio of the cluster-robust to the naive variance of each mean."""
    assert m.c is not None
    na = len(ACTIONS)
    size = N_STATES * na
    key = m.s.astype(np.int64) * na + m.a.astype(np.int64)
    y = m.r + np.where(m.w > 0, m.w * v[m.s2], 0.0)
    cnt = np.bincount(key, minlength=size).astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.bincount(key, weights=y, minlength=size) / cnt
    e = y - mean[key]
    naive = np.bincount(key, weights=e * e, minlength=size)
    _, cid = np.unique(m.c, return_inverse=True)
    g, ginv = np.unique(key * (int(cid.max()) + 1) + cid, return_inverse=True)
    gsum = np.bincount(ginv, weights=e)
    clus = np.bincount(g // (int(cid.max()) + 1), weights=gsum * gsum, minlength=size)
    with np.errstate(invalid="ignore", divide="ignore"):
        d = np.where(naive > 0, clus / naive, 1.0)
    return np.maximum(np.nan_to_num(d, nan=1.0), 1.0).reshape(N_STATES, na)


def _solve(
    m: Model,
    deff: np.ndarray | None,
    min_n: int,
    t_min: float,
    max_iter: int,
    tol: float,
    allowed: tuple[int, ...],
) -> Solution:
    ns = N_STATES
    ag = _aggregate(m)
    n = ag.cnt.reshape(ns, len(ACTIONS))
    wide = _wide()
    dflt = np.where(wide, A_INSIDE, A_TOUCH)
    rows = np.arange(ns)
    v = np.zeros(ns)
    pol = np.full(ns, DEFAULT, dtype=np.int64)
    q = se = np.full((ns, len(ACTIONS)), np.nan)
    it = 0
    for it in range(1, max_iter + 1):
        q, se = _q(ag, v)
        if deff is not None:
            se = se * np.sqrt(deff)
        qd = q[rows, dflt]
        fallback = float(np.nanmean(qd)) if np.isfinite(qd).any() else 0.0
        qd = np.where(np.isfinite(qd), qd, fallback)
        sed = np.nan_to_num(se[rows, dflt])
        best = qd.copy()
        choice = np.full(ns, DEFAULT, dtype=np.int64)
        for a in allowed:
            qa = q[:, a]
            ok = (n[:, a] >= min_n) & np.isfinite(qa) & (a != dflt)
            if a == A_INSIDE:
                ok &= wide
            sdiff = np.sqrt(np.nan_to_num(se[:, a]) ** 2 + sed**2)
            ok &= (qd - qa) >= t_min * sdiff
            better = ok & (qa < best)
            best = np.where(better, qa, best)
            choice = np.where(better, a, choice)
        dv = float(np.max(np.abs(best - v)))
        v, pol = best, choice
        if dv < tol:
            break
    return Solution(v=v, q=q, n=n, se=se, policy=pol, iters=it)


def evaluate(m: Model, policy: np.ndarray, max_iter: int = 1000, tol: float = 1e-7) -> np.ndarray:
    """Model value of a fixed table (DEFAULT entries = B1) by iterating its Bellman equation."""
    ns = N_STATES
    ag = _aggregate(m)
    wide = _wide()
    act = np.where(policy == DEFAULT, np.where(wide, A_INSIDE, A_TOUCH), policy)
    rows = np.arange(ns)
    v = np.zeros(ns)
    for _ in range(max_iter):
        q, _se = _q(ag, v)
        nv = q[rows, act]
        fb = float(np.nanmean(nv)) if np.isfinite(nv).any() else 0.0
        nv = np.where(np.isfinite(nv), nv, fb)
        done = float(np.max(np.abs(nv - v))) < tol
        v = nv
        if done:
            break
    return v


# ----- one policy-improvement step over B1 with Monte Carlo returns ------------------------------


def clustered_mean(
    key: np.ndarray, y: np.ndarray, c: np.ndarray, size: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per key: mean of ``y``, its cluster-robust standard error (clusters ``c``) and the count."""
    n = np.bincount(key, minlength=size).astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.bincount(key, weights=y, minlength=size) / n
    e = y - mean[key]
    _, cid = np.unique(c, return_inverse=True)
    mult = int(cid.max()) + 1 if len(cid) else 1
    g, ginv = np.unique(key.astype(np.int64) * mult + cid, return_inverse=True)
    gs = np.bincount(ginv, weights=e)
    var = np.bincount(g // mult, weights=gs * gs, minlength=size)
    with np.errstate(invalid="ignore", divide="ignore"):
        se = np.sqrt(var) / n
    return mean, se, n


@dataclass(slots=True)
class Returns:
    """Realized costs to completion: from state ``s`` the order took action ``a`` (then B1)."""

    s: np.ndarray
    a: np.ndarray
    y: np.ndarray
    c: np.ndarray  # cluster (orders arriving together)


def improve(
    ret: Returns, min_n: int = 200, t_min: float = 3.0, allowed: tuple[int, ...] = ACTIONS_ALL
) -> Solution:
    """One policy-iteration step from B1: Q_B1(s, a) = mean realized cost of taking a at s and
    following B1 afterwards; switch from B1's action where another action is cheaper by at least
    ``t_min`` cluster-robust standard errors of the difference and has ``min_n`` samples."""
    ns, na = N_STATES, len(ACTIONS)
    key = ret.s.astype(np.int64) * na + ret.a.astype(np.int64)
    mean, se, n = clustered_mean(key, ret.y, ret.c, ns * na)
    q, se2, n2 = mean.reshape(ns, na), se.reshape(ns, na), n.reshape(ns, na)
    wide = _wide()
    dflt = np.where(wide, A_INSIDE, A_TOUCH)
    rows = np.arange(ns)
    qd, sed = q[rows, dflt], np.nan_to_num(se2[rows, dflt])
    best = qd.copy()
    pol = np.full(ns, DEFAULT, dtype=np.int64)
    for a in allowed:
        qa = q[:, a]
        ok = (n2[:, a] >= min_n) & np.isfinite(qa) & np.isfinite(qd) & (a != dflt)
        if a == A_INSIDE:
            ok &= wide
        sdiff = np.sqrt(np.nan_to_num(se2[:, a]) ** 2 + sed**2)
        ok &= (qd - qa) >= t_min * sdiff
        better = ok & (qa < best)
        best = np.where(better, qa, best)
        pol = np.where(better, a, pol)
    return Solution(v=best, q=q, n=n2, se=se2, policy=pol, iters=1)


def coarse_map(keep: tuple[str, ...] = ("spread", "imb", "status", "moves")) -> np.ndarray:
    """State aggregation: each state's index with the digits not in ``keep`` set to 0."""
    out = np.empty(N_STATES, dtype=np.int64)
    for i in range(N_STATES):
        dg = decode(i)
        out[i] = encode({k: (v if k in keep else 0) for k, v in dg.items()})
    return out
