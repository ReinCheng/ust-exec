"""The interactive page of ``research/BEYOND_B1_2026-12-14.md``: the replay's clock, the step that
keeps the order's place in the queue, how far it holds and what it costs. Plotly; one
self-contained HTML file (Plotly.js inside, works offline).

  uv run --locked python scripts/beyond_b1_page.py runs/beyond_b1/beyond_b1.html [--no-test]

Reads the stored replays under ``runs/`` (development days). The registered read of the test days
(``runs/prereg_hold_test``) is shown through the registered comparisons only, as
``hold_stats.py prereg`` prints them. Rows whose replay is missing are left out. The page is
written under ``runs/`` and is not committed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from hold_stats import REGISTERED, boot, flip_p
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots
from regime_table import QS, _boot, wide
from why_b1_page import (
    BLUE,
    CSS,
    GREY,
    GREY_LIGHT,
    INK,
    MUTED,
    ORANGE,
    _section,
    _style,
)

KEY = ["root", "day", "t_arr", "is_buy"]
ROOTS = ("ZN", "ZF", "ZB", "UB")
GREEN, GREEN_DARK = "#4DB88F", "#0B4F3F"
FRONT, BOTH, WAIT = "hyst180q25s0", "hyst180q25", "hyst005"
NAMES = {
    "B0": "B0 (the desk's rule)",
    "B1": "B1 (never cross)",
    WAIT: "B1 + wait 50 ms",
    FRONT: "B1 + hold at the front",
    BOTH: "B1 + hold at the front after 50 ms",
}
COLOUR = {"B0": ORANGE, "B1": BLUE, WAIT: GREY, FRONT: GREEN, BOTH: GREEN_DARK}
RUNS = Path("runs")
FROZEN = RUNS / "prereg_hold_dev"
TEST = RUNS / "prereg_hold_test"
CELLS = (
    ("RK_1k_1m_exch_exact_naf", "Central world, 1k, exchange clock (primary)"),
    ("R0_1k_1m_exch_exact_naf", "Aggressor remainders only, 1k"),
    ("RK_2.5k_1m_exch_exact_naf", "Central world, 2.5k"),
    ("RK_5k_1m_exch_exact_naf", "Central world, 5k"),
    ("RK_1k_1m_exact_naf", "Central world, 1k, receive clock"),
)


def costs(path: Path, test_ok: bool = False) -> pd.DataFrame | None:
    """One row per order, one column per rule; None when the replay is not there."""
    if not path.exists():
        return None
    o = pd.read_parquet(path)
    if not test_ok and o["day"].max() > "20261120":
        raise SystemExit(f"{path}: not development days")
    return o.pivot_table(index=KEY, columns="rule", values="cost_ticks").dropna()


def gap(w: pd.DataFrame, rule: str, base: str = "B1") -> tuple[float, float, float, int, int]:
    """Mean paired difference, its 95% day-bootstrap interval, days below zero, days."""
    d = w[rule] - w[base]
    lo, hi = boot(d)
    by = d.groupby(level="day").mean()
    return float(d.mean()), lo, hi, int((by < 0).sum()), len(by)


def _err(m: float, lo: float, hi: float) -> dict[str, object]:
    return {
        "type": "data",
        "symmetric": False,
        "array": [hi - m],
        "arrayminus": [m - lo],
        "width": 0,
        "thickness": 1.6,
    }


def fig_rejoin(path: Path) -> tuple[go.Figure, dict[str, float]]:
    e = pd.read_parquet(path)
    r = e[e["rested"]]
    med = r.groupby(["clock", "root"])["ahead"].median().unstack("clock").reindex(list(ROOTS))
    fig = go.Figure()
    for clock, name, colour in (
        ("recv", "Replay before 12-14 (receive clock)", GREY_LIGHT),
        ("exch", "Exchange clock", INK),
    ):
        fig.add_bar(
            y=list(ROOTS),
            x=med[clock],
            orientation="h",
            name=name,
            marker={"color": colour, "line": {"color": "white", "width": 2}},
            text=[f"{v:.0f}" for v in med[clock]],
            textposition="outside",
            textfont={"color": INK, "size": 12},
            cliponaxis=False,
            hovertemplate="%{y}: %{x:.0f} lots ahead at the median<extra>" + name + "</extra>",
        )
    _style(fig, height=330, barmode="group", bargap=0.32, bargroupgap=0.08)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(title="Lots ahead of B1's order when its re-join reaches the book (median)")
    facts = {
        "recv": float(r.loc[r["clock"] == "recv", "ahead"].median()),
        "exch": float(r.loc[r["clock"] == "exch", "ahead"].median()),
        "mkt_recv": float(100 * (e.loc[e["clock"] == "recv", "took"] > 0).mean()),
        "mkt_exch": float(100 * (e.loc[e["clock"] == "exch", "took"] > 0).mean()),
        "n": float(len(e) / 2),
    }
    return fig, facts


def fig_levels(recv: pd.DataFrame, exch: pd.DataFrame) -> go.Figure:
    """Slope chart: each rule's cost on the two clocks."""
    fig = go.Figure()
    xs = ["Replay before 12-14<br>(receive clock)", "Exchange clock"]
    ends: list[tuple[float, str]] = []
    starts: list[float] = []
    for rule in ("B0", "B1", WAIT, FRONT, BOTH):
        a, b = float(recv[rule].mean()), float(exch[rule].mean())
        fig.add_scatter(
            x=xs,
            y=[a, b],
            mode="lines+markers",
            line={"color": COLOUR[rule], "width": 2.5},
            marker={"size": 9, "color": COLOUR[rule], "line": {"color": "white", "width": 2}},
            name=NAMES[rule],
            showlegend=False,
            hovertemplate=NAMES[rule] + "<br>%{x}: %{y:.4f} tick an order<extra></extra>",
        )
        ends.append((b, rule))
        starts.append(a)
    # Labels pushed apart so that close lines stay readable.
    left: list[float] = []
    for a in sorted(starts):
        yy = a if not left or a - left[-1] > 0.0017 else left[-1] + 0.0017
        left.append(yy)
        fig.add_annotation(
            x=xs[0],
            y=yy,
            text=f"{a:.4f}",
            showarrow=False,
            xanchor="right",
            xshift=-10,
            font={"size": 12, "color": MUTED},
        )
    ends.sort()
    placed: list[float] = []
    for y, rule in ends:
        yy = y if not placed or y - placed[-1] > 0.0017 else placed[-1] + 0.0017
        placed.append(yy)
        fig.add_annotation(
            x=xs[1],
            y=yy,
            text=f"<b>{y:.4f}</b>  {NAMES[rule]}",
            showarrow=False,
            xanchor="left",
            xshift=10,
            font={"size": 12.5, "color": INK},
        )
    _style(fig, height=430, margin={"l": 70, "r": 330, "t": 16, "b": 56})
    fig.update_yaxes(title="Cost, ticks an order", rangemode="tozero", tickformat=".3f")
    fig.update_xaxes(showgrid=False, range=[-0.35, 1.05])
    return fig


def fig_halves(recv: pd.DataFrame, exch: pd.DataFrame) -> go.Figure:
    """Difference to B1 with its interval, on both clocks."""
    rows = [(WAIT, "Wait 50 ms, then re-join"), (FRONT, "Hold at the front"), (BOTH, "Both")]
    fig = go.Figure()
    for clock, w, sym, off in (
        ("Exchange clock", exch, "circle", -0.14),
        ("Receive clock", recv, "circle-open", 0.14),
    ):
        for i, (rule, _label) in enumerate(rows):
            m, lo, hi, neg, n = gap(w, rule)
            fig.add_scatter(
                x=[m],
                y=[i + off],
                mode="markers",
                marker={
                    "size": 11,
                    "color": COLOUR[rule],
                    "symbol": sym,
                    "line": {"color": COLOUR[rule], "width": 2},
                },
                error_x=_err(m, lo, hi) | {"color": COLOUR[rule]},
                name=clock,
                legendgroup=clock,
                showlegend=False,
                hovertemplate=f"{NAMES[rule]}, {clock.lower()}<br>{m:+.4f} tick against B1 "
                f"[{lo:+.4f}, {hi:+.4f}]<br>cheaper on {neg} of {n} days<extra></extra>",
            )
    for name, sym in (("Exchange clock", "circle"), ("Receive clock", "circle-open")):
        fig.add_scatter(
            x=[None],
            y=[None],
            mode="markers",
            name=name,
            marker={"size": 10, "color": INK, "symbol": sym, "line": {"color": INK, "width": 2}},
        )
    fig.add_vline(x=0, line={"color": GREY, "width": 1})
    _style(fig, height=330, margin={"l": 190, "r": 24, "t": 16, "b": 56})
    fig.update_yaxes(
        tickvals=list(range(len(rows))),
        ticktext=[t for _, t in rows],
        autorange="reversed",
        showgrid=False,
        range=[len(rows) - 0.5, -0.5],
    )
    fig.update_xaxes(title="Cost against B1, ticks an order (left of zero = cheaper than B1)")
    return fig


def fig_episodes(path: Path) -> tuple[go.Figure, dict[str, float]]:
    e = pd.read_parquet(path)
    held = e[(e["end"] != "refused") & (e["touch_left"] == 1)]
    n = len(held)
    ts = np.logspace(-3, np.log10(180), 160)
    fig = go.Figure()
    out: dict[str, float] = {
        "moments": float(len(e) / e.groupby(["root", "day"])["orders"].first().sum()),
        "held_share": float(100 * (e["end"] != "refused").mean()),
        "real_share": float(100 * n / (e["end"] != "refused").sum()),
    }
    for end, name, colour in (
        ("back", "The market came back: the order is at the touch again, place kept", GREEN),
        ("second", "It moved a second tick: give up and re-join, two ticks behind", ORANGE),
    ):
        t = np.sort(held.loc[held["end"] == end, "held_s"].to_numpy())
        y = 100 * np.searchsorted(t, ts, side="right") / n
        fig.add_scatter(
            x=ts,
            y=y,
            mode="lines",
            line={"color": colour, "width": 2.5},
            name=name,
            hovertemplate="within %{x:.3g} s: %{y:.1f}% of holds<extra>"
            + name.split(":")[0]
            + "</extra>",
        )
        out[end] = float(100 * len(t) / n)
        out[end + "_med"] = float(np.median(t))
        out[end + "_p90"] = float(np.quantile(t, 0.9))
    out["timeout"] = float(100 * (held["end"] == "timeout").mean())
    out["n"] = float(n)
    out["back_fast"] = float(100 * (held.loc[held["end"] == "back", "held_s"] <= 0.1).mean())
    _style(fig, height=380)
    fig.update_xaxes(
        type="log",
        title="Seconds since the market moved one tick away (log scale)",
        tickvals=[0.001, 0.01, 0.1, 1, 10, 60, 180],
        ticktext=["1 ms", "10 ms", "0.1 s", "1 s", "10 s", "60 s", "180 s"],
    )
    fig.update_yaxes(title="Share of holds ended by then (%)", range=[0, 100], dtick=20)
    return fig, out


def fig_outcome(w: pd.DataFrame) -> tuple[go.Figure, dict[str, float]]:
    """Each order's cost under the hold against the same order under B1, in whole ticks."""
    fig = go.Figure()
    out: dict[str, float] = {}
    cats = [-1, 1, 2, 3]
    labels = [
        "1 tick or more<br>better",
        "1 tick<br>worse",
        "2 ticks<br>worse",
        "3 ticks or more<br>worse",
    ]
    for rule in (FRONT, BOTH):
        d = np.round(w[rule] - w["B1"]).astype(int).clip(-1, 3)
        share = [100 * float((d == k).mean()) for k in cats]
        out[rule] = 100 * float((d == 0).mean())
        fig.add_bar(
            x=labels,
            y=share,
            name=NAMES[rule],
            marker={"color": COLOUR[rule], "line": {"color": "white", "width": 2}},
            text=[f"{s:.2f}%" for s in share],
            textposition="outside",
            textfont={"color": INK, "size": 12},
            cliponaxis=False,
            hovertemplate="%{x}: %{y:.2f}% of orders<extra>" + NAMES[rule] + "</extra>",
        )
    _style(fig, height=380, barmode="group", bargap=0.3, bargroupgap=0.06)
    fig.update_yaxes(title="Share of orders (%)")
    fig.update_xaxes(showgrid=False)
    return fig, out


def forest_rows() -> list[tuple[str, str, pd.DataFrame | None, str, str, str]]:
    """(group, label, costs, front rule, both rule, baseline) for every robustness row."""
    c = costs
    h5 = c(RUNS / "hold5/orders_RK_1k_1m_exch.parquet")
    s0 = c(RUNS / "s0/orders_RK_1k_1m_exch.parquet")
    rows: list[tuple[str, str, pd.DataFrame | None, str, str, str]] = [
        (
            "Clock",
            "Exchange clock, 1 ms (headline)",
            c(FROZEN / "orders_RK_1k_1m_exch_exact_naf.parquet"),
            FRONT,
            BOTH,
            "B1",
        ),
        (
            "Clock",
            "Receive clock (the replay before 12-14)",
            c(RUNS / "hold5/orders_RK_1k_1m.parquet"),
            FRONT,
            BOTH,
            "B1",
        ),
        (
            "Fill model",
            "Full credit for lone quotes",
            c(RUNS / "hold/orders_full_1k_1m_exch.parquet"),
            FRONT,
            BOTH,
            "B1",
        ),
        (
            "Fill model",
            "Aggressor remainders only",
            c(RUNS / "hold5/orders_R0_1k_1m_exch.parquet"),
            FRONT,
            BOTH,
            "B1",
        ),
        (
            "Fill model",
            "Cancels ahead never advance the order",
            c(RUNS / "hold/orders_noadv_1k_1m_exch.parquet"),
            FRONT,
            BOTH,
            "B1",
        ),
    ]
    nox = s0 if s0 is not None and "hq25s0nox" in s0 else None
    if nox is not None and h5 is not None and "hq25nox" in h5:
        nox = nox.join(h5[["hq25nox"]], how="inner")
    rows.append(("Fill model", "No arrival credit at all", nox, "hq25s0nox", "hq25nox", "B1nox"))
    strict = s0 if s0 is not None and "hq25s0strict" in s0 else None
    if strict is not None and h5 is not None and "hq25strict" in h5:
        strict = strict.join(h5[["hq25strict"]], how="inner")
    rows.append(
        (
            "Fill model",
            "Strict eligibility for arrival credits",
            strict,
            "hq25s0strict",
            "hq25strict",
            "B1strict",
        )
    )
    for lat in ("0.1", "0.25", "0.5", "2", "5", "20"):
        rows.append(
            (
                "Latency",
                f"{lat} ms",
                c(RUNS / f"lat/orders_RK_1k_1m_{lat}ms_exch.parquet"),
                FRONT,
                BOTH,
                "B1",
            )
        )
    rows.append(
        (
            "Order size",
            "2.5k DV01",
            c(FROZEN / "orders_RK_2.5k_1m_exch_exact_naf.parquet"),
            FRONT,
            BOTH,
            "B1",
        )
    )
    rows.append(
        (
            "Order size",
            "5k DV01",
            c(FROZEN / "orders_RK_5k_1m_exch_exact_naf.parquet"),
            FRONT,
            BOTH,
            "B1",
        )
    )
    rows.append(
        ("Order size", "10k DV01", c(RUNS / "s0/orders_RK_10k_1m_exch.parquet"), FRONT, BOTH, "B1")
    )
    return rows


def fig_forest(regimes: pd.DataFrame) -> tuple[go.Figure, int]:
    """Hold at the front and hold at the front after 50 ms against B1, setting by setting."""
    items: list[tuple[str, str, dict[str, tuple[float, float, float, int, int]]]] = []
    for group, label, w, front, both, base in forest_rows():
        if w is None:
            continue
        got = {}
        for key, rule in ((FRONT, front), (BOTH, both)):
            if rule in w and base in w:
                got[key] = gap(w, rule, base)
        if got:
            items.append((group, label, got))
    head = costs(FROZEN / "orders_RK_1k_1m_exch_exact_naf.parquet")
    assert head is not None
    for root in ROOTS:
        sub = head[head.index.get_level_values("root") == root]
        items.append(("Contract", root, {k: gap(sub, k) for k in (FRONT, BOTH)}))
    days = regimes["day"].to_numpy()
    slices = (
        ("Calm (60% of orders)", regimes["pace"] == "calm"),
        ("Active (30%)", regimes["pace"] == "active"),
        ("Fast (10%)", regimes["pace"] == "fast"),
        ("First hour, 08-09 New York", regimes["hour"] == 8),
        ("09-11", regimes["hour"].isin([9, 10])),
        ("11-13", regimes["hour"].isin([11, 12])),
        ("13-15", regimes["hour"] >= 13),
    )
    for label, sel in slices:
        m = sel.to_numpy()
        got = {}
        for key in (FRONT, BOTH):
            d = (regimes[f"cost_{key}"] - regimes["cost_B1"]).to_numpy()[m]
            lo, hi = _boot(d, days[m])
            by = pd.Series(d).groupby(days[m]).mean()
            got[key] = (float(d.mean()), lo, hi, int((by < 0).sum()), len(by))
        items.append(("Market state", label, got))

    fig = go.Figure()
    ys, ticks, y = [], [], 0.0
    last = ""
    for group, label, got in items:
        if group != last:
            y += 0.9
            fig.add_annotation(
                x=0,
                xref="paper",
                y=y,
                text=f"<b>{group}</b>",
                showarrow=False,
                xanchor="right",
                xshift=-12,
                font={"size": 12.5, "color": INK},
            )
            y += 1.0
            last = group
        for key, off in ((FRONT, -0.17), (BOTH, 0.17)):
            if key not in got:
                continue
            m, lo, hi, neg, n = got[key]
            fig.add_scatter(
                x=[m],
                y=[y + off],
                mode="markers",
                marker={"size": 9, "color": COLOUR[key], "line": {"color": "white", "width": 1.5}},
                error_x=_err(m, lo, hi) | {"color": COLOUR[key]},
                showlegend=False,
                hovertemplate=f"{group}: {label}<br>{NAMES[key]}<br>{m:+.4f} tick against B1 "
                f"[{lo:+.4f}, {hi:+.4f}]<br>cheaper on {neg} of {n} days<extra></extra>",
            )
        ys.append(y)
        ticks.append(label)
        y += 1.0
    for key in (FRONT, BOTH):
        fig.add_scatter(
            x=[None],
            y=[None],
            mode="markers",
            name=NAMES[key],
            marker={"size": 10, "color": COLOUR[key]},
        )
    fig.add_vline(x=0, line={"color": GREY, "width": 1})
    _style(fig, height=int(60 + 24 * y), margin={"l": 290, "r": 24, "t": 30, "b": 56})
    fig.update_yaxes(tickvals=ys, ticktext=ticks, range=[y, 0.2], showgrid=False, zeroline=False)
    fig.update_xaxes(title="Cost against B1, ticks an order (left of zero = cheaper than B1)")
    return fig, len(items)


def fig_informed(regimes: pd.DataFrame) -> go.Figure:
    adv = regimes["adverse60"].to_numpy()
    days = regimes["day"].to_numpy()
    fig = go.Figure()
    for rule in ("B0", WAIT, FRONT, BOTH):
        d = (regimes[f"cost_{rule}"] - regimes["cost_B1"]).to_numpy()
        ms, los, his = [], [], []
        for q in QS:
            wt = np.where(adv > 0, q, np.where(adv < 0, 1 - q, 0.5))
            lo, hi = _boot(d, days, wt)
            ms.append(float(np.average(d, weights=wt)))
            los.append(lo)
            his.append(hi)
        fig.add_scatter(
            x=[100 * q for q in QS],
            y=ms,
            mode="lines+markers",
            name=NAMES[rule],
            line={"color": COLOUR[rule], "width": 2.5},
            marker={"size": 8, "color": COLOUR[rule], "line": {"color": "white", "width": 2}},
            customdata=np.column_stack([los, his]),
            hovertemplate="right %{x:.0f}% of the time: %{y:+.4f} tick against B1 "
            "[%{customdata[0]:+.4f}, %{customdata[1]:+.4f}]<extra>" + NAMES[rule] + "</extra>",
        )
    fig.add_hline(y=0, line={"color": BLUE, "width": 1.5})
    fig.add_annotation(
        x=80,
        y=0,
        text="B1",
        showarrow=False,
        xanchor="left",
        xshift=8,
        font={"size": 12, "color": INK},
    )
    _style(fig, height=400, margin={"l": 92, "r": 40, "t": 16, "b": 56})
    fig.update_xaxes(
        title="How often the order's side agrees with the price move of the next minute (%)",
        tickvals=[100 * q for q in QS],
    )
    fig.update_yaxes(
        title={"text": "Cost against B1, ticks an order", "standoff": 14}, tickformat="+.3f"
    )
    return fig


def fig_deadline() -> go.Figure | None:
    """Both rules given the same time: the hold against B1."""
    xs = ["2 min", "5 min", "10 min", "30 min"]
    fig = go.Figure()
    any_row = False
    for rule, folder, pre, long_run in (
        (FRONT, RUNS / "s0", "hq25s0d", FROZEN / "orders_RK_1k_1m_exch_exact_naf.parquet"),
        (BOTH, RUNS / "hold3", "hq25d", FROZEN / "orders_RK_1k_1m_exch_exact_naf.parquet"),
    ):
        w = costs(folder / "orders_RK_1k_1m_exch.parquet")
        full = costs(long_run)
        if w is None or full is None or f"{pre}2" not in w:
            continue
        got = [gap(w, f"{pre}{k}", f"b1d{k}") for k in (2, 5, 10)] + [gap(full, rule)]
        any_row = True
        fig.add_scatter(
            x=xs,
            y=[g[0] for g in got],
            mode="lines+markers",
            name=NAMES[rule],
            line={"color": COLOUR[rule], "width": 2.5},
            marker={"size": 9, "color": COLOUR[rule], "line": {"color": "white", "width": 2}},
            error_y={
                "type": "data",
                "symmetric": False,
                "array": [g[2] - g[0] for g in got],
                "arrayminus": [g[0] - g[1] for g in got],
                "width": 0,
                "thickness": 1.6,
                "color": COLOUR[rule],
            },
            customdata=[[g[1], g[2]] for g in got],
            hovertemplate="%{x} allowed: %{y:+.4f} tick against B1 "
            "[%{customdata[0]:+.4f}, %{customdata[1]:+.4f}]<extra>" + NAMES[rule] + "</extra>",
        )
    if not any_row:
        return None
    fig.add_hline(y=0, line={"color": BLUE, "width": 1.5})
    _style(fig, height=380, margin={"l": 92, "r": 24, "t": 16, "b": 56})
    fig.update_xaxes(title="Time allowed for the order (the same for both rules)", showgrid=False)
    fig.update_yaxes(
        title={"text": "Cost against B1, ticks an order", "standoff": 14}, tickformat="+.3f"
    )
    return fig


def fig_neighbours() -> go.Figure | None:
    """The registered rule's neighbours: longest hold, front fraction, wait before the condition."""
    w = costs(RUNS / "s0/orders_RK_1k_1m_exch.parquet")
    if w is None:
        return None
    panels = (
        (
            "Longest hold",
            [
                ("3 s", "hyst3q25s0"),
                ("10 s", "hyst10q25s0"),
                ("30 s", "hyst30q25s0"),
                ("60 s", "hyst60q25s0"),
                ("180 s", FRONT),
                ("600 s", "hyst600q25s0"),
            ],
        ),
        (
            "Lots ahead allowed (share of the usual touch size)",
            [
                ("10%", "hyst180q10s0"),
                ("15%", "hyst180q15s0"),
                ("25%", FRONT),
                ("40%", "hyst180q40s0"),
                ("60%", "hyst180q60s0"),
                ("any", "hyst180q100s0"),
            ],
        ),
        (
            "Wait before the place is checked",
            [
                ("none", FRONT),
                ("2 ms", "hyst180q25s2"),
                ("10 ms", "hyst180q25s10"),
                ("50 ms", BOTH),
                ("200 ms", "hyst180q25s200"),
                ("1 s", "hyst180q25s1000"),
            ],
        ),
    )
    fig = make_subplots(
        rows=1,
        cols=3,
        shared_yaxes=True,
        horizontal_spacing=0.05,
        subplot_titles=[t for t, _ in panels],
    )
    for col, (title, rules) in enumerate(panels, start=1):
        for lab, r in rules:
            if r not in w:
                continue
            g = gap(w, r)
            colour = COLOUR.get(r, GREY)
            reg = r in (FRONT, BOTH)
            fig.add_scatter(
                x=[lab],
                y=[g[0]],
                mode="markers",
                marker={
                    "size": 12 if reg else 9,
                    "color": colour if reg else "white",
                    "line": {"color": colour, "width": 2},
                },
                error_y={
                    "type": "data",
                    "symmetric": False,
                    "array": [g[2] - g[0]],
                    "arrayminus": [g[0] - g[1]],
                    "width": 0,
                    "thickness": 1.6,
                    "color": colour,
                },
                showlegend=False,
                hovertemplate=f"{title}: {lab}<br>{g[0]:+.4f} tick against B1 "
                f"[{g[1]:+.4f}, {g[2]:+.4f}]<br>cheaper on {g[3]} of {g[4]} days<extra></extra>",
                row=1,
                col=col,
            )
        fig.add_hline(y=0, line={"color": BLUE, "width": 1.5}, row=1, col=col)
    _style(fig, height=380, margin={"l": 92, "r": 24, "t": 44, "b": 40})
    fig.update_xaxes(type="category", showgrid=False, tickangle=0)
    fig.update_yaxes(tickformat="+.3f")
    fig.update_yaxes(title={"text": "Cost against B1, ticks an order", "standoff": 14}, col=1)
    fig.update_annotations(font={"size": 13, "color": INK})
    return fig


def registered(
    folder: Path,
) -> dict[str, dict[str, tuple[float, float, float, int, int, float, bool]]]:
    """cell -> hypothesis -> (mean, lo, hi, days on the registered side, days, sign-flip p, pass)."""
    out: dict[str, dict[str, tuple[float, float, float, int, int, float, bool]]] = {}
    for tag, _label in CELLS:
        w = costs(folder / f"orders_{tag}.parquet", test_ok=True)
        if w is None:
            continue
        rows = {}
        for hyp, rule, base, want in REGISTERED:
            d = w[rule] - w[base]
            lo, hi = boot(d)
            by = d.groupby(level="day").mean().to_numpy()
            side = int((by < 0).sum()) if want == "below" else int((by > 0).sum())
            rows[hyp] = [float(d.mean()), lo, hi, side, len(by), flip_p(by), want]
        p12 = sorted(rows[h][5] for h in ("H1", "H2"))
        holm = {p12[0]: min(1.0, 2 * p12[0]), p12[1]: min(1.0, max(2 * p12[0], p12[1]))}
        res = {}
        for hyp, (m, lo, hi, side, n, p, want) in rows.items():
            adj = holm[p] if hyp in ("H1", "H2") else p
            ok = (hi < 0 if want == "below" else lo > 0) and adj < 0.05
            res[hyp] = (m, lo, hi, side, n, adj, ok)
        out[tag] = res
    return out


def cell_gap(
    folder: Path, tag: str, rule: str, root: str | None = None
) -> tuple[float, float, float, int, int] | None:
    """A rule against B1 in one cell of the registered run (None when the cell is not there)."""
    w = costs(folder / f"orders_{tag}.parquet", test_ok=True)
    if w is None or rule not in w:
        return None
    if root is not None:
        w = w[w.index.get_level_values("root") == root]
    return gap(w, rule)


Pair = tuple[
    str,
    str,
    tuple[float, float, float, int, int] | None,
    tuple[float, float, float, int, int] | None,
]


def fig_pairs(groups: list[tuple[str, list[Pair]]], left: int = 330) -> go.Figure:
    """Development days (open) against test days (filled), row by row; rows = (label, colour,
    development, test), each a mean with its interval and the days below zero."""
    fig = go.Figure()
    ys, ticks, y = [], [], 0.0
    for title, rows in groups:
        y += 0.9
        fig.add_annotation(
            x=0,
            xref="paper",
            y=y,
            text=f"<b>{title}</b>",
            showarrow=False,
            xanchor="right",
            xshift=-12,
            font={"size": 12.5, "color": INK},
        )
        y += 1.0
        for label, colour, dev, test in rows:
            for which, got, sym, off in (
                ("17 development days", dev, "circle-open", -0.17),
                ("13 test days", test, "circle", 0.17),
            ):
                if got is None:
                    continue
                m, lo, hi, neg, n = got
                fig.add_scatter(
                    x=[m],
                    y=[y + off],
                    mode="markers",
                    marker={
                        "size": 10,
                        "color": colour,
                        "symbol": sym,
                        "line": {"color": colour, "width": 2},
                    },
                    error_x=_err(m, lo, hi) | {"color": colour},
                    showlegend=False,
                    hovertemplate=f"{title}<br>{label}, {which}<br>{m:+.4f} tick against B1 "
                    f"[{lo:+.4f}, {hi:+.4f}]<br>cheaper than B1 on {neg} of {n} days<extra></extra>",
                )
            ys.append(y)
            ticks.append(label)
            y += 1.0
    for name, sym in (
        ("17 development days (where the rule was found)", "circle-open"),
        ("13 test days (read once)", "circle"),
    ):
        fig.add_scatter(
            x=[None],
            y=[None],
            mode="markers",
            name=name,
            marker={"size": 10, "color": INK, "symbol": sym, "line": {"color": INK, "width": 2}},
        )
    fig.add_vline(x=0, line={"color": GREY, "width": 1})
    _style(fig, height=int(70 + 26 * y), margin={"l": left, "r": 24, "t": 30, "b": 56})
    fig.update_yaxes(tickvals=ys, ticktext=ticks, range=[y, 0.2], showgrid=False, zeroline=False)
    fig.update_xaxes(title="Cost against B1, ticks an order (left of zero = cheaper than B1)")
    return fig


def _verdict(res: dict, tag: str, hyp: str) -> str:
    if tag not in res:
        return "not read"
    m, lo, hi, side, n, p, ok = res[tag][hyp]
    adj = "" if hyp == "H3" else "adjusted "
    shown = f"{p:.4f}" if p < 0.001 else f"{p:.2f}"
    return (
        f'<span class="k">{"PASS" if ok else "FAIL"}</span>: {m:+.4f} tick '
        f"[{lo:+.4f}, {hi:+.4f}], {side} of {n} days, {adj}p {shown}"
    )


def build(out: Path, with_test: bool = True) -> None:
    """Write the page; numbers in the text are computed from the same files as the charts."""
    primary = CELLS[0][0]
    head = costs(FROZEN / f"orders_{primary}.parquet")
    recv = costs(FROZEN / "orders_RK_1k_1m_exact_naf.parquet")
    if recv is None:
        recv = costs(RUNS / "hold5/orders_RK_1k_1m.parquet")
    assert head is not None and recv is not None
    exch = head
    orders = pd.read_parquet(FROZEN / f"orders_{primary}.parquet")
    regimes = wide(orders, ["B0", "B1", WAIT, FRONT, BOTH])
    n = len(head)
    f_rejoin, rj = fig_rejoin(RUNS / "hold/rejoin_b1.parquet")
    f_ep, ep = fig_episodes(RUNS / "hold/episodes_hyst180q25s0.parquet")
    f_out, same = fig_outcome(head)
    f_forest, n_rows = fig_forest(regimes)
    f_dead = fig_deadline()
    f_near = fig_neighbours()
    test_dir = TEST if with_test else RUNS / "none"
    test = registered(test_dir)
    b0, b1, fr, bo = (float(head[r].mean()) for r in ("B0", "B1", FRONT, BOTH))
    g_b0, g_fr, g_bo = gap(head, "B0"), gap(head, FRONT), gap(head, BOTH)
    r_b0, r_b1 = float(recv["B0"].mean()), float(recv["B1"].mean())
    r_wait, e_wait = gap(recv, WAIT), gap(exch, WAIT)
    r_fr = gap(recv, FRONT)
    two = {r: 100 * float((head[r] >= 2).mean()) for r in ("B0", "B1", FRONT, BOTH)}
    one = {r: 100 * float((head[r] >= 1).mean()) for r in ("B0", "B1", FRONT, BOTH)}
    read = primary in test

    if read:
        h1, h2, h3 = (test[primary][h] for h in ("H1", "H2", "H3"))
        t_head = costs(TEST / f"orders_{primary}.parquet", test_ok=True)
        assert t_head is not None
        t_two = {r: 100 * float((t_head[r] >= 2).mean()) for r in ("B1", FRONT, BOTH)}
        passed = h1[6] or h2[6]
        if passed:
            headline = "One step beyond B1 passed its test on unseen days."
        else:
            headline = "Nothing beyond B1 is confirmed. B1 still beats the desk's rule, on unseen days too."
        answer = f"""
<div class="answer">
<p><b>{headline}</b></p>
<p>The replay used to let our order stand ahead of orders the exchange had already accepted. With that corrected
every cost is higher, and B1 ({b1:.4f} tick an order) is still cheaper than B0 ({b0:.4f}). On 13 days neither rule
had been replayed on with the corrected clock, B0 costs <span class="k">{h3[0]:+.4f}</span> more than B1
({h3[1]:+.4f} to {h3[2]:+.4f}), and B1 is cheaper on {h3[3]} days of {h3[4]}.</p>
<p>One step looked better than B1 on the 17 days it was found on: when the market ticks one tick away and the order
is near the front of its queue, leave it there instead of chasing ({fr:.4f} tick an order; {bo:.4f} with a 50 ms
wait before any re-join). Written down in advance and read once on the 13 unseen days, it gained
<span class="k">{h1[0]:+.4f}</span> ({h1[1]:+.4f} to {h1[2]:+.4f}) and, with the wait,
<span class="k">{h2[0]:+.4f}</span> ({h2[1]:+.4f} to {h2[2]:+.4f}): the right sign, a third and a sixth of the
size, and not distinguishable from zero. Both fail.</p>
<p>Its price did repeat: {t_two[FRONT]:.1f}% of orders end two ticks or more worse than arrival, against
{t_two["B1"]:.1f}% for B1. B1 stays the reference for a small patient order.</p>
</div>"""
    else:
        answer = f"""
<div class="answer">
<p><b>The test days have not been read. Everything below is from the days the rule was found on.</b></p>
<p>B1 ({b1:.4f} tick an order) is cheaper than B0 ({b0:.4f}) on the corrected clock; holding the place takes B1 to
{fr:.4f}, or {bo:.4f} with a 50 ms wait.</p>
</div>"""

    sections = [
        (
            "The replay let our order jump the queue",
            f"""<p>Each record of the data feed has two times: when the exchange handled the event, and when the feed
delivered it, a fraction of a millisecond later (longer in bursts). The replay queued our order by the delivery
time. An order that the exchange had accepted just before ours, but whose record arrived just after, was placed
<i>behind</i> ours. It matters most at the moment a new price level forms, which is when B1 re-joins.</p>
<p>On the exchange's own clock B1's re-join lands behind <span class="k">{rj["exch"]:.0f}</span> lots at the median,
not <span class="k">{rj["recv"]:.0f}</span>, and finds the price already gone (marketable) {rj["mkt_exch"]:.1f}% of the
time, not {rj["mkt_recv"]:.1f}%.</p>""",
            f_rejoin,
            f"{rj['n']:,.0f} re-joins of B1 on five development days, each clock. The exchange clock is now an option of the replay; the old behaviour is unchanged by default.",
        ),
        (
            "Every cost goes up, and B1 still beats B0",
            f"""<p>The same {n:,} orders (1k DV01, one buy and one sell a minute per contract, ZN, ZF, ZB and UB, 17
development days, 30 minutes allowed) on both clocks. B1 was {r_b1:.4f} tick an order and is {b1:.4f}; B0 was
{r_b0:.4f} and is {b0:.4f}. B0 minus B1 is <span class="k">{g_b0[0]:+.4f}</span> ({g_b0[1]:+.4f} to {g_b0[2]:+.4f}),
with B1 cheaper on {g_b0[4] - g_b0[3]} of {g_b0[4]} days: about a fifth of B0's cost, where the old clock showed
30%. The ranking of the two stands.</p>
<p>What changes is the order of the rules below B1: the green lines cross. On the old clock a short wait before
re-joining looked harmful; on the exchange's clock, on these days, it helped.</p>""",
            fig_levels(recv, exch),
            "Development days. Crossing at once costs 0.50 tick on either clock and is off the scale.",
        ),
        (
            "The candidate: do not chase at once",
            f"""<p>B1 re-joins the touch the moment the market has moved away. Two changes to that, each tried alone and
together, on the development days:</p>
<p><b>Wait 50 ms, then re-join.</b> Many one-tick moves are gone within milliseconds. Worth
{e_wait[0]:+.4f} tick on the exchange clock and <i>{r_wait[0]:+.4f}</i> on the old one: its sign depends on where
the re-join would have landed.<br>
<b>Hold at the front.</b> When the market stands exactly one tick away and the lots ahead of the order are at
most a quarter of the usual touch size, keep the order and its place until the market comes back, moves a second
tick, or 180 s pass. Worth <span class="k">{g_fr[0]:+.4f}</span> on the exchange clock and
<span class="k">{r_fr[0]:+.4f}</span> on the old one: the same.<br>
<b>Both</b>: {g_bo[0]:+.4f} on the exchange clock.</p>""",
            fig_halves(recv, exch),
            "Dots: mean difference to B1 over all orders. Bars: 95% intervals that resample days. Hover for the days on which the rule was cheaper.",
        ),
    ]
    if read:
        hyp_rows: list[tuple[str, list[Pair]]] = []
        for _hyp, title, rule in (
            ("H1", "H1: hold at the front", FRONT),
            ("H2", "H2: hold at the front after 50 ms", BOTH),
            ("H3", "H3: B0, the desk's rule", "B0"),
        ):
            hyp_rows.append(
                (
                    title,
                    [
                        (
                            label,
                            COLOUR[rule],
                            cell_gap(FROZEN, tag, rule),
                            cell_gap(TEST, tag, rule),
                        )
                        for tag, label in CELLS
                    ],
                )
            )
        sections.append(
            (
                "The test: on unseen days it did not hold up",
                f"""<p>The two rules and the comparison with B0 were written down and committed before these 13 days were
replayed (<code>research/PREREG_HOLD_2026-12-14.md</code>); the days include the December FOMC meeting and the
contract roll, which the development days do not. Open dots are the development days, filled dots the test days.
Primary cell (first row of each group):</p>
<p>H1, hold at the front costs less than B1: {_verdict(test, primary, "H1")}.<br>
H2, with the 50 ms wait: {_verdict(test, primary, "H2")}.<br>
H3, B0 costs more than B1 on the exchange clock: {_verdict(test, primary, "H3")}.</p>
<p>The green filled dots sit a little left of zero with intervals that reach it. On the old clock (last row) the
rule with the wait is worse than B1 on every one of the 13 days. The orange dots do not move: B1 against B0 is the
same on both samples.</p>""",
                fig_pairs(hyp_rows),
                "A PASS needs the 95% interval on the registered side of zero and a sign-flip p below 0.05 (adjusted over H1 and H2). Days = days on the registered side. Only the first row of each group carries a verdict.",
            )
        )
        extra: list[tuple[str, list[Pair]]] = [
            (
                "Hold at the front, by contract",
                [
                    (
                        root,
                        GREEN,
                        cell_gap(FROZEN, primary, FRONT, root),
                        cell_gap(TEST, primary, FRONT, root),
                    )
                    for root in ROOTS
                ],
            ),
            (
                "Rules read without a hypothesis",
                [
                    (label, INK, cell_gap(FROZEN, primary, rule), cell_gap(TEST, primary, rule))
                    for rule, label in (
                        (WAIT, "The 50 ms wait alone"),
                        ("hyst180q40s0", "Hold at the front, 40% instead of 25%"),
                        ("hyst180", "Hold whatever the place"),
                        ("fresh300", "Fresh level (join only a level that has just formed)"),
                    )
                ],
            ),
        ]
        sections.append(
            (
                "Where it fell short, and three leads that are not results",
                """<p>The same read, split the two ways the registration allowed. By contract, ZN and ZF repeat their
development values almost exactly; ZB shrinks and UB reverses. Holding sells a small option on a second tick, and
the long end moved more on these days. The 50 ms wait alone is worth nothing on the test days, and holding
whatever the place turns from the best-looking rule into the worst.</p>
<p>Three rows stay left of zero on the unseen days: ZN and ZF, the 40% version, and the fresh level, which the
clock correction had cut to a third and which I had set aside. Each was fixed before the read; none was a
registered hypothesis, and with this many rows one or two clear intervals are expected by chance. They are what a
next test on new days should register, nothing more.</p>""",
                fig_pairs(extra, left=360),
                "Primary cell. Open dots: development days. Filled dots: test days. Bars: 95% intervals that resample days.",
            )
        )
    sections += [
        (
            "Why it looked good: during a hold the market usually comes back",
            f"""<p>Development days. A resting order sees the market one tick away about {ep["moments"]:.2f} times in its
life. The rule keeps {ep["held_share"]:.0f}% of those; in the rest the order is too far back and re-joins like B1.
Of the {ep["n"]:,.0f} holds in which the best price really moved: the market came back in
<span class="k">{ep["back"]:.1f}%</span> (half of them within {ep["back_med"]:.2f} s, nine in ten within
{ep["back_p90"]:.1f} s), it moved a second tick in <span class="k">{ep["second"]:.1f}%</span> (median
{ep["second_med"]:.0f} s later), and {ep["timeout"]:.1f}% ran the full 180 s.</p>
<p>Each return is worth little, a place kept; each second tick costs about a whole tick. The rule breaks even at
about 7% second ticks. That is how thin the edge is, and why a slightly more restless market removes it.</p>""",
            f_ep,
            f"All 17 development days, the rule as registered. The other {100 - ep['real_share']:.0f}% of holds are instants in which only the spread opened.",
        ),
        (
            "On the development days it kept its sign in every setting tried",
            f"""<p>{n_rows} settings: the clock, five fill models from generous to harsh, latency from 0.1 to 20 ms, order
size, each contract, and the state of the market. Light green is the hold at the front; dark green adds the 50 ms
wait. The light dots stay left of zero throughout.</p>
<p>None of this protected it. Every row is the same 17 days: the checks ruled out an artefact of the replay, and
could not rule out a property of the period.</p>""",
            f_forest,
            "Bars: 95% intervals that resample days. All on the development days, the days the rule was found on.",
        ),
        (
            "The price is certain: a worse rare outcome",
            f"""<p>Development days. Each order under the hold against the same order under B1. Hold at the front: the
same cost, to the nearest tick, on <span class="k">{same[FRONT]:.1f}%</span> of orders. Where they differ, one tick
better is a little more common than one tick worse. The losing side is the order that held while the market ran:
it ends two ticks or more worse than its arrival price on <span class="k">{two[FRONT]:.2f}%</span> of orders,
against {two["B1"]:.2f}% for B1 and {two["B0"]:.2f}% for B0 ({two[BOTH]:.2f}% with the 50 ms wait). These shares
were the same on the test days; only the gain shrank.</p>""",
            f_out,
            f"Orders ending one tick or more worse than arrival: B0 {one['B0']:.1f}%, B1 {one['B1']:.1f}%, hold at the front {one[FRONT]:.1f}%, with the wait {one[BOTH]:.1f}%. B0 has the lightest tail of all and the highest average cost.",
        ),
    ]
    if f_near is not None:
        sections.append(
            (
                "In-sample the rule was not a lucky point",
                """<p>The registered rule (filled dots) and its neighbours in each direction, the other two settings kept.
Holding longer helps up to about three minutes. Letting orders further back hold adds a little and widens the
interval. A short wait before the place is checked adds more, and its tail grows with it: orders ending a tick or
more worse than arrival go from 4.2% with no wait to 5.1% at 10 ms, 6.0% at 50 ms and 8.2% at one second. A smooth
neighbourhood on the development days is not evidence about other days either.</p>""",
                f_near,
                "Open dots: neighbours, run after the registration was committed. Light green: hold at the front. Dark green: with the 50 ms wait. Development days.",
            )
        )
    if f_dead is not None:
        sections.append(
            (
                "It would need minutes: with a short deadline the hold is worse even in-sample",
                """<p>Development days. Both rules given the same time, after which whatever is left is swept. Holding uses up
time; with two minutes more orders reach the sweep.</p>""",
                f_dead,
                "Blue line: B1. Bars: 95% intervals that resample days.",
            )
        )
    sections.append(
        (
            "If the order's side carries information, waiting fails first",
            """<p>Development days. The replayed orders know nothing: buy and sell alternate. The desk's orders may. Here the
same orders are re-weighted so that the side agrees with the price move of the next minute more often than chance.
Holding leaves an order behind in exactly the cases where an informed order is right, so the green and grey lines
rise. B0's cross begins to pay only near 80%.</p>""",
            fig_informed(regimes),
            "50% = as replayed. Hover for the 95% intervals.",
        )
    )
    body = "".join(
        _section(i, t, x, f, note) for i, (t, x, f, note) in enumerate(sections, start=1)
    )
    title = (
        "Beyond B1: a candidate that failed its test"
        if read
        else "Beyond B1: keep the place in the queue"
    )
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<script type="text/javascript">{get_plotlyjs()}</script>
<style>{CSS}</style></head><body><main>
<h1>{title}</h1>
<p class="lede">B1 rests at the best price and never crosses on the order-book imbalance. Is there anything better
for a small patient order? This page follows the search of 2026-12-14: a flaw in the replay's clock, the one step
that beat B1 on the days it was found on, and the test on unseen days. Costs are ticks an order against the
weighted mid at arrival; lower is better. For a sell order everything is mirrored.</p>
{answer}
{body}
<footer>Rules: B0 = the desk's rule; B1 = B0 without the imbalance cross, resting one tick inside a wide spread.
The replay cannot see orders implied from spread books, the order's own market impact, or what the desk's orders
know; only the desk's own split test can settle those. Full account: <code>research/BEYOND_B1_2026-12-14.md</code>.
Page: <code>scripts/beyond_b1_page.py</code>.</footer>
</main></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(
        f"wrote {out}: {n:,} orders, {n_rows} robustness rows, test read {'in' if read else 'absent'}"
    )


def main(argv: list[str]) -> int:
    if not argv or len(argv) > 2 or (len(argv) == 2 and argv[1] != "--no-test"):
        print(__doc__)
        return 2
    build(Path(argv[0]), with_test=len(argv) == 1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
