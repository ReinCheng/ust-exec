"""Plotly figures of one traced order (``ustexec.lifetime``).

``timeline``: one rule's order on the book. Time runs across, price up. The background is the
book: one row per price, blue for bids and red for asks, darker = more lots resting there. On it
the best bid, the best ask and the weighted mid, and the order itself: a thick line where it
rests, a ring at every new rest, dots for passive fills, triangles for lots a cross took, hollow
triangles for crosses that missed. Hovering near the weighted mid lists the whole book at that
moment. Below: the imbalance the crossing rule watches, the lots ahead of the order in its queue,
and the lots filled.

``ladder``: the book as numbers at each moment of the order's life (a slider steps through them),
one column per rule: every price with its lots, our order inside its queue (lots ahead, ours, lots
behind) and the lots a cross took.

One colour scheme throughout: blue = bids, red = asks, one colour per rule, dark ink = weighted mid.
"""

from __future__ import annotations

import textwrap
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ustexec.lifetime import Lifetime, RuleTrace
from ustexec.rules import RULES, WORLDS

INK = "#191919"
INK2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"
BID = "#257de0"
ASK = "#ec4647"
BID_WASH = [[0.0, "#e4f0fe"], [0.35, "#cce3fd"], [1.0, "#9dc8f7"]]  # lots resting: light to dark
ASK_WASH = [[0.0, "#ffe8e5"], [0.35, "#ffd4cf"], [1.0, "#fcaca5"]]
BID_BAR, BID_BACK = "#9dc8f7", "#cce3fd"
ASK_BAR, ASK_BACK = "#fcaca5", "#ffd4cf"
RULE_COLORS = ["#f2a600", "#008a17", "#6a4ce2"]  # validated against the blue and the red
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
PAD = 3  # price levels shown beyond the highest ask and the lowest bid
DASH = "6px,4px"
CONFIG = {
    "displaylogo": False,
    "scrollZoom": True,
    "modeBarButtonsToRemove": ["lasso2d", "select2d"],
}


def _wrap(text: str, width: int = 66) -> str:
    return "<br>".join(textwrap.wrap(text, width))


def _window(df: pd.DataFrame, s0: float, s1: float) -> pd.DataFrame:
    """Rows of a step series inside [s0, s1], with the row in force at s0 moved to s0."""
    s = df["s"].to_numpy()
    i0 = max(0, int(np.searchsorted(s, s0, side="right")) - 1)
    i1 = int(np.searchsorted(s, s1, side="right"))
    out = df.iloc[i0:i1].copy()
    out["s"] = np.maximum(out["s"].to_numpy(), s0)
    return out


def _thin(df: pd.DataFrame, s0: float, s1: float, n: int) -> pd.DataFrame:
    """At most about ``n`` rows: the last row of each of ``n`` equal time bins."""
    if len(df) <= n:
        return df
    bins = np.floor((df["s"].to_numpy() - s0) / max(s1 - s0, 1e-12) * n).astype(np.int64)
    keep = np.r_[bins[1:] != bins[:-1], True]
    return df[keep]


def _steps(s: np.ndarray, y: np.ndarray, end: float) -> tuple[np.ndarray, np.ndarray]:
    """A step series (y[i] holds from s[i] to s[i + 1]) as a polyline; NaN leaves a gap."""
    if len(s) == 0:
        return s, y
    x = np.empty(2 * len(s))
    x[0::2] = s
    x[1::2] = np.append(s[1:], max(end, float(s[-1])))
    return x, np.repeat(np.asarray(y, dtype=float), 2)


def _line(x: Any, y: Any, **kw: Any) -> Any:
    """A line trace: WebGL when it has many points."""
    cls = go.Scattergl if len(x) > 6000 else go.Scatter
    return cls(x=x, y=y, mode="lines", **kw)


def _clusters(x: np.ndarray, s0: float, s1: float, frac: float = 0.06) -> list[list[int]]:
    """Group marks too close in time to label one by one: a mark joins the group before it when
    it is within ``frac`` of the window of that group's first mark."""
    out: list[list[int]] = []
    for i, v in enumerate(x):
        if out and v - x[out[-1][0]] < frac * (s1 - s0):
            out[-1].append(i)
        else:
            out.append([i])
    return out


def _grid(
    lt: Lifetime, s0: float, s1: float, lo: int, hi: int, max_cols: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Depth as two grids (price level x time column): cell edges in seconds, bid lots, ask lots.
    One column per book change when they fit, otherwise ``max_cols`` equal columns."""
    s = lt.depth_s
    nrow = hi - lo + 1
    i0 = max(0, int(np.searchsorted(s, s0, side="right")) - 1)
    i1 = int(np.searchsorted(s, s1, side="right"))
    if i1 <= i0:
        empty = np.full((nrow, 0), np.nan)
        return np.array([s0]), empty, empty
    if i1 - i0 > max_cols:
        edges = np.linspace(s0, s1, max_cols + 1)
        idx = np.clip(np.searchsorted(s, edges[1:], side="right") - 1, i0, i1 - 1)
    else:
        idx = np.arange(i0, i1)
        edges = np.append(np.maximum(s[idx], s0), s1)
    cols = np.arange(len(idx))
    bid = np.full((nrow, len(idx)), np.nan)
    ask = np.full((nrow, len(idx)), np.nan)
    for lv in range(lt.depth_bq.shape[1]):
        for grid, best, qty, step in (
            (bid, lt.depth_bid, lt.depth_bq, -lv),
            (ask, lt.depth_ask, lt.depth_aq, lv),
        ):
            r = best[idx] + step - lo
            q = qty[idx, lv].astype(float)
            ok = (r >= 0) & (r < nrow) & (q > 0)
            grid[r[ok], cols[ok]] = q[ok]
    return edges, bid, ask


def _result(lt: Lifetime, r: RuleTrace) -> str:
    o = r.order
    end = " · stopped out" if o.stopped else (" · hit the 30-minute limit" if o.timed_out else "")
    return (
        f"average {lt.price(r.avg, fine=True)} · cost {r.cost_ticks:+.3f} tick "
        f"= {lt.cost_mbp(r):+.1f} mbp = USD {lt.cost_usd(r):+,.0f} · {r.dur_s:,.3f} s · "
        f"{o.passive_qty / o.total:.0%} passive{end}"
    )


def _rest_segments(r: RuleTrace) -> list[tuple[float, float, float, int]]:
    """(from, to, price, lots at the start) for every stretch the order rested at one price."""
    ev = r.events
    acts = ev[ev["kind"].isin(["rest", "cross", "sweep", "done"])]
    s, kind = acts["s"].to_numpy(), acts["kind"].to_numpy()
    price, lots = acts["price"].to_numpy(), acts["lots"].to_numpy()
    out = []
    for i in range(len(acts) - 1):
        if kind[i] == "rest":
            out.append((float(s[i]), float(s[i + 1]), float(price[i]), int(lots[i])))
    return out


def _marker_px(lots: Any, total: int) -> Any:
    """Marker diameter: 9 px for one lot up to 22 px for the whole order (area ~ lots)."""
    return 9 + 13 * np.sqrt(np.clip(np.asarray(lots, dtype=float) / max(total, 1), 0, 1))


def _far_share(lt: Lifetime, tch: pd.DataFrame) -> np.ndarray:
    """The desk's imbalance from the book alone: the far side's share of the touch."""
    bq, aq = tch["bid_q"].to_numpy(float), tch["ask_q"].to_numpy(float)
    tot = np.where(bq + aq > 0, bq + aq, np.nan)
    return np.asarray((aq if lt.spec.is_buy else bq) / tot)


class _Life:
    """One rule's order at any moment. Its events say exactly where it rests and how much is
    left; the state sampled at the end of each exchange event says how many lots are ahead."""

    def __init__(self, r: RuleTrace) -> None:
        rows: list[tuple[float, float, int, int, float]] = []
        at, ahead, since = float("nan"), 0, 0.0
        ev = r.events
        for s, kind, price, left, ah in zip(
            ev["s"], ev["kind"], ev["price"], ev["left"], ev["ahead"], strict=True
        ):
            if kind == "rest":
                at, ahead, since = float(price), int(ah), float(s)
            elif kind != "fill":  # arrive, cross, sweep, done: not resting
                at, ahead = float("nan"), 0
            rows.append((float(s), at, 0 if kind == "done" else int(left), ahead, since))
        self.total = r.order.total
        self.s, self.rest, left_, ahead_, self.since = (
            np.array(c) for c in zip(*rows, strict=True)
        )
        self.left, self.ahead = left_.astype(int), ahead_.astype(int)
        self.st_s = r.state["s"].to_numpy()
        self.st_rest = r.state["rest"].to_numpy()
        self.st_ahead = r.state["ahead"].to_numpy()

    def at(self, s: float, after: bool = False) -> tuple[int | None, int, int]:
        """(resting price in ticks or None, lots ahead, lots left) at ``s`` seconds. ``after`` =
        with the queue as it stood at the end of the exchange event that contains ``s``."""
        i = int(np.searchsorted(self.s, s, side="right")) - 1
        if i < 0:
            return None, 0, self.total
        if np.isnan(self.rest[i]):
            return None, 0, int(self.left[i])
        px, ahead = round(float(self.rest[i])), int(self.ahead[i])
        q = int(np.searchsorted(self.st_s, s, side="left" if after else "right"))
        q = min(q, len(self.st_s) - 1) if after else q - 1
        if q >= 0 and self.st_s[q] >= self.since[i] and self.st_rest[q] == px:
            ahead = int(self.st_ahead[q])  # the queue has moved since the order rested
        return px, ahead, int(self.left[i])


def _book_text(lt: Lifetime, life: _Life, s: float, levels: int) -> str:
    """The whole book at ``s`` as hover text: asks above, bids below, our order marked."""
    j = min(max(int(np.searchsorted(lt.depth_s, s, side="right")) - 1, 0), len(lt.depth_s) - 1)
    bid, ask = int(lt.depth_bid[j]), int(lt.depth_ask[j])
    bq, aq = lt.depth_bq[j], lt.depth_aq[j]
    wmid = (bid * aq[0] + ask * bq[0]) / max(int(bq[0] + aq[0]), 1)
    at, ahead, left = life.at(s)

    def row(side: str, px: int, lots: int) -> str:
        ours = f"  ← ours {left:,}, {ahead:,} ahead" if px == at else ""
        return f"{side} {lt.price(px):>9} {lots:>7,}{ours}"

    rows = [row("ask", ask + k, int(aq[k])) for k in reversed(range(levels))]
    rows.append(f"    weighted mid {lt.price(float(wmid), fine=True)}")
    rows += [row("bid", bid - k, int(bq[k])) for k in range(levels)]
    return f"<b>{s:,.3f} s</b>  the book<br>" + "<br>".join(rows)


def own_window(lt: Lifetime, r: RuleTrace) -> tuple[float, float]:
    """One rule's own life, with a margin of a fifth of it (0.02 to 20 seconds) on each side."""
    m = min(20.0, max(0.02, 0.2 * r.dur_s))
    return max(lt.window[0], -m), min(lt.window[1], r.dur_s + m)


def timeline(
    lt: Lifetime,
    name: str | None = None,
    *,
    window: tuple[float, float] | None = None,
    max_cols: int = 1500,
    max_points: int = 4000,
    hover_levels: int = 5,
) -> go.Figure:
    """One rule's order on the book, from the arrival to its last fill.

    ``name`` = the rule (default: the first traced). ``window`` = (from, to) in seconds from the
    arrival; the default is the rule's own life. A narrow window is drawn at full detail, a long
    one is thinned to the figure's resolution."""
    r = lt.rule(name) if name else lt.rules[0]
    color = RULE_COLORS[lt.rules.index(r) % len(RULE_COLORS)]
    s0, s1 = window or own_window(lt, r)
    buy, total = lt.spec.is_buy, lt.spec.lots
    up = 1 if buy else -1  # the direction that costs us
    own, far = ("bid", "ask") if buy else ("ask", "bid")
    tch = _window(lt.touch, s0, s1)
    if tch.empty:
        msg = f"no book inside the window {s0}..{s1} s"
        raise ValueError(msg)
    ev = r.events
    e = ev[(ev["s"] >= s0) & (ev["s"] <= s1)]
    at = e.loc[e["price"] > 0, "price"]
    seen = [float(tch["bid"].min()), float(tch["ask"].max()), *(float(v) for v in at)]
    lo, hi = int(np.floor(min(seen))) - PAD, int(np.ceil(max(seen))) + PAD
    levels = np.arange(lo, hi + 1)

    heights = [int(min(720, max(330, 26 * len(levels)))), 140, 130, 110]
    gap, top, bottom = 52, 132, 62
    plot_h = sum(heights) + gap * (len(heights) - 1)
    fig = make_subplots(
        rows=4, cols=1, shared_xaxes=True, vertical_spacing=gap / plot_h, row_heights=heights
    )
    notes: list[dict[str, Any]] = []

    def head(row: int, text: str) -> None:
        notes.append(
            {
                "text": text,
                "xref": "x domain",
                "yref": f"y{row if row > 1 else ''} domain",
                "x": 0,
                "y": 1,
                "xanchor": "left",
                "yanchor": "bottom",
                "yshift": 7,
                "showarrow": False,
                "font": {"size": 13, "color": INK},
                "align": "left",
            }
        )

    def ref(row: int, y: float, text: str, where: str) -> None:
        """A reference line: dashed, in the secondary ink, named at one end."""
        fig.add_hline(
            y=y,
            row=row,
            col=1,
            line={"color": INK2, "width": 1.5, "dash": DASH},
            annotation={
                "text": text,
                "font": {"size": 11, "color": INK2},
                "bgcolor": "rgba(255,255,255,0.85)",
            },
            annotation_position=where,
        )

    # ---- the book: one row per price, shade = lots; best bid, best ask, weighted mid --------
    edges, bid_z, ask_z = _grid(lt, s0, s1, lo, hi, max_cols)
    both = np.concatenate([bid_z[np.isfinite(bid_z)], ask_z[np.isfinite(ask_z)]])
    zmax = float(np.percentile(both, 97)) if len(both) else 1.0
    frac = heights[0] / plot_h
    for z, wash, side, y_mid in ((ask_z, ASK_WASH, "ask", 0.75), (bid_z, BID_WASH, "bid", 0.25)):
        fig.add_trace(
            go.Heatmap(
                x=edges,
                y=levels,
                z=z,
                colorscale=wash,
                zmin=0,
                zmax=zmax,
                ygap=2,
                hoverongaps=False,
                colorbar={
                    "title": {"text": f"{side} lots", "side": "right", "font": {"size": 11}},
                    "thickness": 9,
                    "len": 0.42 * frac,
                    "x": 1.006,
                    "xanchor": "left",
                    "y": 1 - (1 - y_mid) * frac,
                    "yanchor": "middle",
                    "outlinewidth": 0,
                    "tickfont": {"size": 10, "color": INK2},
                    "nticks": 3,
                },
                hovertemplate=f"{side} %{{y}} · %{{z:,.0f}} lots resting<extra></extra>",
            ),
            row=1,
            col=1,
        )
    line = tch[["s", "bid", "ask"]]
    line = line[(line["bid"].diff() != 0) | (line["ask"].diff() != 0)]
    bx, by = _steps(line["s"].to_numpy(), line["bid"].to_numpy(), s1)
    _, ay = _steps(line["s"].to_numpy(), line["ask"].to_numpy(), s1)
    for y, c, label in ((ay, ASK, "best ask"), (by, BID, "best bid")):
        fig.add_trace(
            _line(bx, y, line={"color": c, "width": 1.5}, name=label, hoverinfo="skip"),
            row=1,
            col=1,
        )
    mid = _thin(tch, s0, s1, max_points)
    mx, my = _steps(mid["s"].to_numpy(), mid["wmid"].to_numpy(), s1)
    fig.add_trace(
        _line(mx, my, line={"color": INK, "width": 2}, name="weighted mid", hoverinfo="skip"),
        row=1,
        col=1,
    )
    # the whole book on hover: unseen points along the weighted mid, one every few pixels
    life = _Life(r)
    ts = tch["s"].to_numpy()
    hx = np.linspace(max(s0, float(ts[0])), s1, 400)
    hy = tch["wmid"].to_numpy()[np.searchsorted(ts, hx, side="right") - 1]
    fig.add_trace(
        go.Scatter(
            x=hx,
            y=hy,
            mode="markers",
            marker={"size": 10, "color": INK, "opacity": 0},
            text=[_book_text(lt, life, float(v), hover_levels) for v in hx],
            hovertemplate="%{text}<extra></extra>",
            hoverlabel={"font": {"family": MONO, "size": 11}},
            showlegend=False,
        ),
        row=1,
        col=1,
    )
    ref(
        1,
        lt.micro0,
        f"arrival weighted mid {lt.price(lt.micro0, fine=True)}: the benchmark",
        "top right" if buy else "bottom right",
    )
    stop_y = lt.micro0 + up * r.policy.stop_ticks
    if lo + 0.5 <= stop_y <= hi - 0.5:
        ref(
            1,
            stop_y,
            "stop: the weighted mid here ends the order at market",
            "bottom left" if buy else "top left",
        )

    # ---- our order on it ------------------------------------------------------------------
    sx: list[float | None] = []
    sy: list[float | None] = []
    st: list[str | None] = []
    for a, b, px, lots in _rest_segments(r):
        if b < s0 or a > s1:
            continue
        tip = f"resting {lots:,} lots @ {lt.price(px)}<br>from {a:.3f} s to {b:.3f} s"
        sx += [max(a, s0), min(b, s1), None]
        sy += [px, px, None]
        st += [tip, tip, None]
    for width, c, hover in ((11, SURFACE, False), (6, color, True)):
        fig.add_trace(
            go.Scatter(
                x=sx,
                y=sy,
                mode="lines",
                line={"color": c, "width": width},
                name=f"{r.name} order resting",
                showlegend=hover,
                text=st,
                hovertemplate="%{text}<extra></extra>" if hover else None,
                hoverinfo=None if hover else "skip",
            ),
            row=1,
            col=1,
        )
    # crossing the spread: a thin connector from where the order was to where it traded
    cx: list[float | None] = []
    cy: list[float | None] = []
    acts = e[e["kind"].isin(["cross", "sweep"])]
    touch_s = lt.touch["s"].to_numpy()
    for _, act in acts.iterrows():
        before = ev[(ev["s"] <= act["s"]) & ev["kind"].isin(["rest", "arrive"])]
        j = max(0, int(np.searchsorted(touch_s, act["s"], side="right")) - 1)
        start = float(lt.touch[own].iloc[j])
        if len(before) and before.iloc[-1]["kind"] == "rest":
            start = float(before.iloc[-1]["price"])
        hit = ev[(ev["t"] == act["t"]) & (ev["kind"] == "fill") & ~ev["passive"].astype(bool)]
        ends = [float(act["price"])] if act["price"] > 0 else []
        ends += [float(v) for v in hit["price"]]
        if ends:
            cx += [act["s"], act["s"], None]
            cy += [start, max(ends) if buy else min(ends), None]
    fig.add_trace(
        go.Scatter(
            x=cx,
            y=cy,
            mode="lines",
            line={"color": color, "width": 2},
            showlegend=False,
            hoverinfo="skip",
        ),
        row=1,
        col=1,
    )
    tri = "triangle-up" if buy else "triangle-down"
    rests = e[e["kind"] == "rest"]
    fills = e[e["kind"] == "fill"]
    pas = fills[fills["passive"].astype(bool)]
    took = fills[~fills["passive"].astype(bool)]
    swept = took["why"].isin(["stop", "limit"])
    miss = e[(e["kind"] == "cross") & (e["lots"] == 0)]
    ring = {"color": SURFACE, "width": 2}
    marks = (
        ("new rest", rests, {"symbol": "circle-open", "size": 12, "line": {"width": 3}}),
        (
            "passive fill",
            pas,
            {"symbol": "circle", "size": _marker_px(pas["lots"], total), "line": ring},
        ),
        (
            "lots taken by a cross",
            took[~swept],
            {"symbol": tri, "size": _marker_px(took[~swept]["lots"], total) + 3, "line": ring},
        ),
        ("cross that missed", miss, {"symbol": f"{tri}-open", "size": 14, "line": {"width": 3}}),
        (
            "taken by the stop or the time limit",
            took[swept],
            {"symbol": "x", "size": _marker_px(took[swept]["lots"], total), "line": ring},
        ),
    )
    for label, d, marker in marks:
        if d.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=d["s"],
                y=d["price"],
                mode="markers",
                marker={"color": color, "opacity": 1, **marker},
                name=label,
                text=[
                    f"<b>{s:,.3f} s</b><br>{_wrap(t)}"
                    for s, t in zip(d["s"], d["text"], strict=True)
                ],
                hovertemplate="%{text}<extra></extra>",
            ),
            row=1,
            col=1,
        )
    # a few words on the figure itself: the size of each child order and what each cross got
    # (marks too close to label one by one share a label)
    crosses = acts[acts["price"] > 0]
    words: list[tuple[float, float, str]] = []
    got = crosses["lots"].to_numpy(int)
    for g in _clusters(crosses["s"].to_numpy(float), s0, s1):
        first = crosses.iloc[g[0]]
        text = f"took {int(got[g].sum()):,}" if got[g].sum() else "missed"
        text += f" ({len(g)} crosses)" if len(g) > 1 else ""
        words.append((float(first["s"]), float(first["price"]) + 0.66 * up, text))
    for g in _clusters(rests["s"].to_numpy(float), s0, s1):
        first, last = rests.iloc[g[0]], rests.iloc[g[-1]]
        text = f"rest {int(last['lots']):,}"
        words.append((float(first["s"]), float(last["price"]) - 0.62 * up, text))
    fig.add_trace(
        go.Scatter(
            x=[w[0] for w in words],
            y=[w[1] for w in words],
            mode="text",
            text=[w[2] for w in words],
            textposition="middle right",
            textfont={"size": 11, "color": INK},
            cliponaxis=False,
            showlegend=False,
            hoverinfo="skip",
        ),
        row=1,
        col=1,
    )
    for _, sw in e[e["kind"] == "sweep"].iterrows():
        fig.add_vline(
            x=sw["s"],
            row=1,
            col=1,
            line={"color": INK2, "width": 1.5, "dash": DASH},
            annotation={
                "text": "stop" if sw["why"] == "stop" else "time limit",
                "font": {"size": 11, "color": INK2},
            },
            annotation_position="top left",
        )
    head(
        1,
        "<b>Book and order</b>   one row per price, darker = more lots resting there; "
        "hover near the weighted mid for the whole book",
    )

    # ---- the imbalance --------------------------------------------------------------------
    thin = _thin(tch, s0, s1, max_points)
    ix, iy = _steps(thin["s"].to_numpy(), _far_share(lt, thin), s1)
    fig.add_trace(
        _line(
            ix,
            iy,
            line={"color": INK2, "width": 1.5},
            showlegend=False,
            hovertemplate="%{y:.2f} from the book alone · %{x:.3f} s<extra></extra>",
        ),
        row=2,
        col=1,
    )
    stt = _thin(_window(r.state, s0, s1), s0, s1, max_points)
    stt = stt[stt["s"] <= r.dur_s]
    if r.crosses:
        x, y = _steps(stt["s"].to_numpy(), stt["far_share"].to_numpy(), min(s1, r.dur_s))
        fig.add_trace(
            _line(
                x,
                y,
                line={"color": color, "width": 2},
                showlegend=False,
                hovertemplate="%{y:.2f} as the rule sees it: our own lots counted, lots it "
                "already took left out · %{x:.3f} s<extra></extra>",
            ),
            row=2,
            col=1,
        )
        level = 1 - r.policy.theta
        ref(2, level, f"{r.name} crosses at or below {level:.2f}", "top right")
        how = f"grey = the book alone, colour = what {r.name} acts on"
    else:
        how = f"{r.name} never acts on it"
    head(
        2,
        f"<b>Imbalance</b>   the {far} side's share of the touch; near 0 = the book leans "
        f"against the order; {how}",
    )
    # ---- lots ahead, lots filled ----------------------------------------------------------
    ahead = np.where(np.isnan(stt["rest"].to_numpy()), np.nan, stt["ahead"].to_numpy(float))
    x, y = _steps(stt["s"].to_numpy(), ahead, min(s1, r.dur_s))
    fig.add_trace(
        _line(
            x,
            y,
            line={"color": color, "width": 2},
            showlegend=False,
            hovertemplate="%{y:,.0f} lots ahead of us · %{x:.3f} s<extra></extra>",
        ),
        row=3,
        col=1,
    )
    allf = ev[ev["kind"] == "fill"]
    fs = np.r_[min(0.0, s0), allf["s"].to_numpy()]
    fq = np.r_[0.0, allf["lots"].to_numpy(float).cumsum()]
    x, y = _steps(fs[fs <= s1], fq[fs <= s1], s1)
    fig.add_trace(
        _line(
            x,
            y,
            line={"color": color, "width": 2},
            showlegend=False,
            hovertemplate=f"%{{y:,.0f}} of {total:,} lots filled · %{{x:.3f}} s<extra></extra>",
        ),
        row=4,
        col=1,
    )
    ref(4, total, f"order size {total:,} lots", "bottom right")
    head(3, "<b>Queue</b>   lots ahead of our order at its price (a gap = not resting)")
    head(4, "<b>Filled</b>   lots done so far")

    for at_s, label in ((0.0, "arrival"), (r.dur_s, "done")):
        if s0 <= at_s <= s1:
            fig.add_vline(x=at_s, line={"color": AXIS, "width": 1})
            fig.add_annotation(
                x=at_s,
                y=1,
                xref="x4",
                yref="y4 domain",
                text=label,
                showarrow=False,
                xanchor="right",
                yanchor="top",
                xshift=-4,
                font={"size": 11, "color": INK2},
            )
    fig.update_xaxes(
        range=[s0, s1],
        showgrid=True,
        gridcolor=GRID,
        gridwidth=1,
        zeroline=False,
        showline=True,
        linecolor=AXIS,
        ticks="outside",
        ticklen=4,
        tickcolor=AXIS,
        tickfont={"size": 11, "color": INK2},
        ticksuffix=" s",
        showspikes=True,
        spikemode="across",
        spikesnap="cursor",
        spikethickness=1,
        spikecolor=INK2,
        spikedash="solid",
    )
    fig.update_xaxes(
        title={"text": "seconds from the arrival", "font": {"size": 12, "color": INK2}},
        row=4,
        col=1,
    )
    fig.update_yaxes(
        showgrid=True,
        gridcolor=GRID,
        gridwidth=1,
        zeroline=False,
        showline=True,
        linecolor=AXIS,
        tickfont={"size": 11, "color": INK2},
        rangemode="tozero",
    )
    fig.update_yaxes(
        row=1,
        col=1,
        range=[lo - 0.5, hi + 0.5],
        tickmode="array",
        tickvals=levels,
        ticktext=[lt.price(float(v)) for v in levels],
        showgrid=False,
        rangemode="normal",
    )
    fig.update_yaxes(row=2, col=1, range=[0, 1.04], tickformat=".1f")
    fig.update_yaxes(row=3, col=1, tickformat=",d")
    fig.update_yaxes(row=4, col=1, tickformat=",d", range=[0, total * 1.25])
    fig.update_layout(
        annotations=[*fig.layout.annotations, *notes],
        height=plot_h + top + bottom,
        margin={"l": 78, "r": 92, "t": top, "b": bottom},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": FONT, "size": 12, "color": INK},
        hovermode="closest",
        hoverdistance=30,
        hoverlabel={
            "bgcolor": SURFACE,
            "bordercolor": AXIS,
            "font": {"size": 12, "color": INK},
            "align": "left",
        },
        title={
            "text": f"<b>{r.name}</b>   {lt.spec.describe()}",
            "x": 0,
            "xref": "paper",
            "y": 1,
            "yref": "container",
            "yanchor": "top",
            "pad": {"t": 14, "l": 0},
            "font": {"size": 17, "color": INK},
            "subtitle": {"text": _result(lt, r), "font": {"size": 13, "color": INK2}},
        },
        legend={
            "orientation": "h",
            "x": 0,
            "xanchor": "left",
            "y": 1 + 34 / plot_h,
            "yanchor": "bottom",
            "font": {"size": 12, "color": INK2},
            "bgcolor": "rgba(255,255,255,0)",
            "itemsizing": "constant",
        },
    )
    return fig


def _moments(lt: Lifetime, max_steps: int, per_run: int = 4) -> pd.DataFrame:
    """The moments the ladder steps through: the events of every rule, in time order. A run of
    passive fills between two decisions of a rule is shown by ``per_run`` of them, evenly spread
    and ending with its last (the log has them all)."""
    parts = []
    for i, r in enumerate(lt.rules):
        e = r.events.copy()
        e["rule"] = i
        passive = e["passive"].astype(bool)
        e = e[~((e["kind"] == "fill") & ~passive)]  # lots a cross took are shown with the cross
        fill = (e["kind"] == "fill").to_numpy()
        run = np.cumsum(~fill)  # one number per stretch between two decisions
        keep = ~fill
        for k in np.unique(run[fill]):
            idx = np.flatnonzero(fill & (run == k))
            keep[idx[np.linspace(0, len(idx) - 1, min(len(idx), per_run)).round().astype(int)]] = (
                True
            )
        parts.append(e[keep])
    m = pd.concat(parts).sort_values(["s", "rule"], kind="stable").reset_index(drop=True)
    m = m[~((m["kind"] == "arrive") & (m["rule"] > 0))].reset_index(drop=True)  # one arrival
    minor = (m["kind"] == "fill").to_numpy()
    room = max(max_steps - int((~minor).sum()), 2)
    if minor.sum() > room:  # still too many for the slider: keep an even spread of the fills
        idx = np.flatnonzero(minor)
        chosen = set(idx[np.linspace(0, len(idx) - 1, room).round().astype(int)])
        m = m[[(not mi) or (j in chosen) for j, mi in enumerate(minor)]]
    return m.reset_index(drop=True)


def ladder(lt: Lifetime, *, levels: int = 6, max_steps: int = 90) -> go.Figure:
    """The book as numbers at each moment of the order's life; the slider steps through them.

    One column per rule. Bids run left (blue), asks right (red), the front of every queue is at the
    centre line. At our price the bar splits into the lots ahead of us, ours (the rule's colour)
    and the lots behind; lots a cross takes are shown in the rule's colour on the far side."""
    buy, n = lt.spec.is_buy, len(lt.rules)
    m = _moments(lt, max_steps)
    ds = lt.depth_s
    nlev = lt.depth_bq.shape[1]
    sign_own, sign_far = (-1, 1) if buy else (1, -1)
    own_bar, own_back, far_bar = (
        (BID_BAR, BID_BACK, ASK_BAR) if buy else (ASK_BAR, ASK_BACK, BID_BAR)
    )

    def book(j: int) -> tuple[dict[int, int], dict[int, int], float]:
        """Lots by price level on our side and on the far side, and the weighted mid."""
        bids = {int(lt.depth_bid[j]) - k: int(lt.depth_bq[j, k]) for k in range(nlev)}
        asks = {int(lt.depth_ask[j]) + k: int(lt.depth_aq[j, k]) for k in range(nlev)}
        bq, aq = lt.depth_bq[j, 0], lt.depth_aq[j, 0]
        w = (lt.depth_bid[j] * aq + lt.depth_ask[j] * bq) / max(bq + aq, 1)
        return (bids, asks, float(w)) if buy else (asks, bids, float(w))

    lives = [_Life(r) for r in lt.rules]
    frames, steps, xmax = [], [], 1.0
    lo_all, hi_all = 10**12, -(10**12)
    for k, mo in m.iterrows():
        s, who, kind = float(mo["s"]), int(mo["rule"]), str(mo["kind"])
        act = kind in ("rest", "cross", "sweep", "arrive")
        j = int(np.searchsorted(ds, s, side="left" if act else "right")) - 1
        j = min(max(j, 0), len(ds) - 1)
        if kind == "rest" and j + 1 < len(ds):
            # the replay queues a join on the book of the exchange event it is processed in:
            # show that book when it is the one that matches the lots ahead
            px, want = round(float(mo["price"])), int(mo["ahead"])
            if book(j)[0].get(px, 0) != want and book(j + 1)[0].get(px, 0) == want:
                j += 1
        near, farq, wmid = book(j)
        lo, hi = int(lt.depth_bid[j]) - levels + 1, int(lt.depth_ask[j]) + levels - 1
        lo_all, hi_all = min(lo_all, lo), max(hi_all, hi)
        ys = list(range(lo, hi + 1))
        data, notes = [], []
        for i, r in enumerate(lt.rules):
            color = RULE_COLORS[i % len(RULE_COLORS)]
            at, ahead, left = lives[i].at(s)
            took: dict[int, int] = {}
            if i == who:  # the rule this moment belongs to: its order right after the event
                left = int(mo["left"])
                if kind == "fill":
                    ahead = lives[i].at(s, after=True)[1]
                elif kind == "rest":
                    at, ahead = round(float(mo["price"])), int(mo["ahead"])
                elif kind in ("cross", "sweep"):
                    at = None
                    f = r.events[
                        (r.events["t"] == mo["t"])
                        & (r.events["kind"] == "fill")
                        & ~r.events["passive"].astype(bool)
                    ]
                    for px, lots in zip(f["price"], f["lots"], strict=True):
                        took[round(px)] = took.get(round(px), 0) + int(lots)
                elif kind in ("done", "arrive"):
                    at = None
            front = [near.get(y, 0) for y in ys]
            ours = [0] * len(ys)
            back = [0] * len(ys)
            ax = f"x{i + 1 if i else ''}"
            mark_x: list[float] = []
            mark_y: list[int] = []
            if at is not None and lo <= at <= hi:
                row = at - lo
                level = near.get(at, 0)
                front[row] = min(ahead, level)
                ours[row] = left
                back[row] = max(0, level - front[row])
                mark_x, mark_y = [sign_own * (front[row] + left / 2)], [at]
                words = f"ours {left:,} · {front[row]:,} ahead · {back[row]:,} behind"
                notes.append(  # on the empty far side of our price, pointing at the bar
                    {
                        "text": f"◀ {words}" if buy else f"{words} ▶",
                        "xref": ax,
                        "yref": "y",
                        "x": 0,
                        "y": at,
                        "xanchor": "left" if buy else "right",
                        "xshift": 8 * sign_far,
                        # clear of the weighted-mid line when it runs through our price
                        "yanchor": "bottom" if abs(wmid - at) < 0.3 else "middle",
                        "yshift": 2 if abs(wmid - at) < 0.3 else 0,
                        "showarrow": False,
                        "font": {"size": 12, "color": INK},
                    }
                )
            got = [took.get(y, 0) for y in ys]
            rest_far = [max(0, farq.get(y, 0) - g) for y, g in zip(ys, got, strict=True)]
            for y, g in zip(ys, got, strict=True):
                if g:
                    notes.append(  # on the empty own side of the price we took from
                        {
                            "text": f"took {g:,} ▶" if buy else f"◀ took {g:,}",
                            "xref": ax,
                            "yref": "y",
                            "x": 0,
                            "y": y,
                            "xanchor": "right" if buy else "left",
                            "xshift": 8 * sign_own,
                            "showarrow": False,
                            "font": {"size": 12, "color": INK},
                        }
                    )
            xmax = max(xmax, *(a + b + c for a, b, c in zip(front, ours, back, strict=True)))
            xmax = max(xmax, *(a + b for a, b in zip(got, rest_far, strict=True)))
            for vals, sign, c, what in (
                (front, sign_own, own_bar, ""),
                (ours, sign_own, color, "ours: "),
                (back, sign_own, own_back, "behind us: "),
                (got, sign_far, color, "we took "),
                (rest_far, sign_far, far_bar, ""),
            ):
                data.append(
                    go.Bar(
                        x=[sign * v for v in vals],
                        y=ys,
                        orientation="h",
                        marker={"color": c, "line": {"color": SURFACE, "width": 2}},
                        text=[f"{v:,}" if v and c != color else "" for v in vals],
                        textposition="auto",
                        textfont={"size": 11},
                        insidetextanchor="middle",
                        cliponaxis=False,
                        width=0.74,
                        customdata=[
                            [f"{what}{v:,}", lt.price(y)] for v, y in zip(vals, ys, strict=True)
                        ],
                        hovertemplate="%{customdata[0]} lots @ %{customdata[1]}<extra></extra>",
                        showlegend=False,
                        xaxis=ax,
                        yaxis="y",
                    )
                )
            data.append(  # a mark on our order, so that a few lots in a deep queue still show
                go.Scatter(
                    x=mark_x,
                    y=mark_y,
                    mode="markers",
                    marker={
                        "symbol": "diamond",
                        "size": 13,
                        "color": color,
                        "line": {"color": SURFACE, "width": 2},
                    },
                    hoverinfo="skip",
                    showlegend=False,
                    xaxis=ax,
                    yaxis="y",
                )
            )
            if left == 0:
                where = "done"
            elif at is None:
                where = f"{left:,} lots left, not resting"
            else:
                where = f"{left:,} lots left, resting @ {lt.price(at)} with {ahead:,} ahead"
            notes.append(
                {
                    "text": f"<b>{r.name}</b>   {where}",
                    "xref": f"{ax} domain",
                    "yref": "y domain",
                    "x": 0.5,
                    "y": 1,
                    "yshift": 8,
                    "xanchor": "center",
                    "yanchor": "bottom",
                    "showarrow": False,
                    "font": {"size": 13, "color": INK},
                }
            )
            notes.append(
                {
                    "text": f"weighted mid {lt.price(wmid, fine=True)}",
                    "xref": f"x{i + 1 if i else ''} domain",
                    "yref": "y",
                    "x": 0.005 if buy else 0.995,  # the outer edge of our side, clear of the
                    "y": wmid,  # words about our order, which sit on the far side
                    "xanchor": "left" if buy else "right",
                    "yanchor": "bottom" if buy else "top",
                    "showarrow": False,
                    "font": {"size": 11, "color": INK},
                    "bgcolor": "rgba(255,255,255,0.85)",
                }
            )
        name = lt.rules[who].name if kind != "arrive" else "arrival"
        caption = f"<b>{s:,.3f} s · {name}</b>   {_wrap(str(mo['text']), 150)}"
        notes.append(
            {
                "text": caption,
                "xref": "paper",
                "yref": "paper",
                "x": 0,
                "y": 1,
                "yshift": 44,
                "xanchor": "left",
                "yanchor": "bottom",
                "showarrow": False,
                "align": "left",
                "font": {"size": 13, "color": INK},
            }
        )
        shapes = [
            {
                "type": "line",
                "xref": f"x{i + 1 if i else ''} domain",
                "yref": "y",
                "x0": 0,
                "x1": 1,
                "y0": wmid,
                "y1": wmid,
                "line": {"color": INK, "width": 2},
            }
            for i in range(n)
        ]
        layout: dict[str, Any] = {"annotations": notes, "shapes": shapes}
        for i in range(n):
            layout[f"yaxis{i + 1 if i else ''}"] = {"range": [lo - 0.6, hi + 0.6]}
        frames.append(go.Frame(name=str(k), data=data, layout=layout))
        steps.append(
            {
                "method": "animate",
                "label": f"{s:,.3f} s",
                "args": [
                    [str(k)],
                    {
                        "mode": "immediate",
                        "frame": {"duration": 0, "redraw": True},
                        "transition": {"duration": 0},
                    },
                ],
            }
        )
    fig = make_subplots(rows=1, cols=n, shared_yaxes=True, horizontal_spacing=0.03)
    for i, tr in enumerate(frames[0].data):
        fig.add_trace(tr, row=1, col=i // 6 + 1)
    for fr in frames:  # the subplot grid assigns the axes: mirror them in every frame
        for i, tr in enumerate(fr.data):
            tr.xaxis, tr.yaxis = fig.data[i].xaxis, fig.data[i].yaxis
    fig.frames = frames
    xr = xmax * 1.22
    nice = float(np.round(xmax, -int(np.floor(np.log10(max(xmax, 1))))))
    ticks = [-nice, -nice / 2, 0, nice / 2, nice]
    fig.update_xaxes(
        range=[-xr, xr],
        tickvals=ticks,
        ticktext=[f"{abs(v):,.0f}" for v in ticks],
        showgrid=True,
        gridcolor=GRID,
        zeroline=True,
        zerolinecolor=AXIS,
        zerolinewidth=1,
        tickfont={"size": 11, "color": INK2},
        title={
            "text": "bid lots  ←   front of the queue   →  ask lots",
            "font": {"size": 12, "color": INK2},
        },
        fixedrange=True,
    )
    span = list(range(lo_all, hi_all + 1))
    fig.update_yaxes(
        tickmode="array",
        tickvals=span,
        ticktext=[lt.price(v) for v in span],
        showgrid=False,
        zeroline=False,
        tickfont={"size": 11, "color": INK2},
        fixedrange=True,
    )
    first = frames[0].layout
    fig.update_yaxes(range=first.yaxis.range)
    fig.update_layout(
        barmode="relative",
        bargap=0,
        annotations=first.annotations,
        shapes=first.shapes,
        height=30 * (2 * levels + 1) + 250,
        margin={"l": 78, "r": 30, "t": 130, "b": 110},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": FONT, "size": 12, "color": INK},
        hoverlabel={"bgcolor": SURFACE, "bordercolor": AXIS, "font": {"size": 12, "color": INK}},
        uniformtext={"minsize": 9, "mode": "hide"},
        sliders=[
            {
                "active": 0,
                "steps": steps,
                "x": 0,
                "len": 1,
                "y": 0,
                "yanchor": "top",
                "pad": {"t": 58, "b": 0},
                "currentvalue": {
                    "prefix": f"moment (of {len(m)}): ",
                    "font": {"size": 12, "color": INK2},
                },
                "font": {"size": 10, "color": INK2},
                "bgcolor": GRID,
                "bordercolor": AXIS,
                "activebgcolor": INK2,
                "tickcolor": AXIS,
            }
        ],
        updatemenus=[
            {
                "type": "buttons",
                "direction": "left",
                "x": 1,
                "xanchor": "right",
                "y": 1,
                "yanchor": "bottom",
                "pad": {"b": 74},
                "showactive": False,
                "font": {"size": 12, "color": INK},
                "bgcolor": SURFACE,
                "bordercolor": AXIS,
                "buttons": [
                    {
                        "label": "▶ play",
                        "method": "animate",
                        "args": [
                            None,
                            {
                                "frame": {"duration": 900, "redraw": True},
                                "transition": {"duration": 0},
                                "fromcurrent": True,
                                "mode": "immediate",
                            },
                        ],
                    },
                    {
                        "label": "pause",
                        "method": "animate",
                        "args": [
                            [None],
                            {"mode": "immediate", "frame": {"duration": 0, "redraw": False}},
                        ],
                    },
                ],
            }
        ],
    )
    return fig


def show(lt: Lifetime, *, window: tuple[float, float] | None = None, stepper: bool = True) -> None:
    """In a notebook: the result table, one timeline per rule and the book stepper of one traced
    order. ``window`` = (from, to) seconds from the arrival, the same for every rule (the default
    is each rule's own life)."""
    from IPython.display import HTML, display

    rules = "".join(f"<li><b>{r.name}</b>: {RULES[r.name]}</li>" for r in lt.rules)
    world = f"<p>Fill world {lt.world}: {WORLDS[lt.world]}. Costs are against the arrival weighted mid.</p>"
    display(HTML(f"<h3>{lt.spec.describe()}</h3><ul>{rules}</ul>{world}"))  # type: ignore[no-untyped-call]
    display(lt.summary())  # type: ignore[no-untyped-call]
    print("this order again:  spec =", lt.spec.code())
    for r in lt.rules:
        timeline(lt, r.name, window=window).show(config=CONFIG)
    if stepper:
        ladder(lt).show(config={"displaylogo": False})
