"""The interactive page of ``research/STRATEGY_2026-12-14.md``: one execution rule for every order
size and time allowed, what it saves against the desk's rule in the replay, and how much of that
survives when the replay is made to conserve traded volume. Plotly; one self-contained HTML file
(Plotly.js inside, works offline).

  uv run --locked python scripts/playbook_page.py runs/playbook2/playbook.html

Reads the stored replays under ``runs/playbook2`` (the final rules, the stress cells) and
``runs/playbook`` (the exploration cells), and the real-order tables under ``research/verify``.
Development days only. Figures whose replay is missing are left out. The page is written under
``runs/`` and is not committed (it shows B1 next to stop variants of the same orders).
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from iceberg_markout import TLABELS, _boot, _wavg
from playbook import FINAL_S, boot, wide
from playbook_stats import AFTER
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots
from regime_table import labels
from why_b1_page import BLUE, CSS, GREY, INK, MUTED, ORANGE, _section, _style

from ustexec.mbo import REPO

GREEN, GREEN_DARK = "#4DB88F", "#0B4F3F"
NEW = REPO / "runs" / "playbook2"
OLD = REPO / "runs" / "playbook"
VERIFY = REPO / "research" / "verify"
SIZES = (1.0, 5.0, 10.0, 25.0, 50.0)
WORLDS = (("full", "Kind"), ("RK", "Central"), ("R0", "Harsh"), ("PR", "Prints only"))
NAMES = {
    "B0": "B0 (the desk's rule)",
    "B1": "B1 (never cross)",
    "B2": "B2 (the complete rule)",
    "B2v": "B2, traded volume conserved",
}
COLOUR = {"B0": ORANGE, "B1": BLUE, "B2": GREEN_DARK, "B2v": GREEN_DARK}
TIME_LABEL = {30: "30 s", 60: "1 min", 120: "2 min", 300: "5 min", 900: "15 min", 1800: "30 min"}
SHORT = {30: "30s", 60: "1m", 120: "2m", 300: "5m", 900: "15m", 1800: "30m"}
LEGEND_TOP = {"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0, "font": {"size": 12}}


def cell(prefix: str, world: str, size: float, folder: Path = NEW) -> pd.DataFrame | None:
    """orders x rules of one stored cell; None when the replay is not there."""
    paths = sorted(folder.glob(f"{prefix}_{world}_{size:g}k.parquet"))
    return wide(paths[0]) if paths else None


def gap(w: pd.DataFrame, a: str, b: str) -> tuple[float, float, float]:
    """Mean paired difference a - b and its 95% day-bootstrap interval."""
    d = w[a] - w[b]
    lo, hi = boot(d)
    return float(d.mean()), lo, hi


def _err(m: float, lo: float, hi: float, colour: str = INK) -> dict[str, object]:
    return {
        "type": "data",
        "symmetric": False,
        "array": [hi - m],
        "arrayminus": [m - lo],
        "width": 0,
        "thickness": 1.6,
        "color": colour,
    }


def _pct(x: float) -> str:
    return "" if math.isnan(x) else f"{x:+.0f}%"


# ----- 1. the rule by size and time ---------------------------------------------------------------
def fig_map() -> tuple[go.Figure, dict[tuple[float, int], dict[str, float]]] | None:
    """Change in cost per lot against B0, central world: as replayed, and with traded volume
    conserved (level holding). An order shown whole (small, or 45 s or less) is one child and is
    not touched by the stress."""
    facts: dict[tuple[float, int], dict[str, float]] = {}
    z = np.full((2, len(SIZES), len(FINAL_S)), np.nan)
    hover = [[[""] * len(FINAL_S) for _ in SIZES] for _ in range(2)]
    seen = False
    for i, size in enumerate(SIZES):
        w = cell("final", "RK", size)
        if w is None:
            continue
        seen = True
        for j, d in enumerate(FINAL_S):
            b0, b1, b2 = (float(w[f"{r}@{d}"].mean()) for r in ("B0", "B1", "B2"))
            m, lo, hi = gap(w, f"B2@{d}", f"B0@{d}")
            z[0, i, j] = 100 * (b2 / b0 - 1)
            fact = {"B0": b0, "B1": b1, "B2": b2, "gap": m, "lo": lo, "hi": hi}
            head = f"<b>{size:g}k, {TIME_LABEL[d]} allowed</b><br>B0 {b0:.4f}  B1 {b1:.4f}"
            hover[0][i][j] = (
                f"{head}  B2 {b2:.4f} ticks a lot<br>B2 minus B0 {m:+.4f} [{lo:+.4f}, {hi:+.4f}]"
            )
            clipped = any(c.startswith("B2v@") for c in w.columns) and d >= 300
            if any(c.startswith("B2v@") for c in w.columns) and 45 < d < 300:
                hover[0][i][j] += "<br>B2 is the desk's rule here"
            if not clipped:
                z[1, i, j] = z[0, i, j]
                hover[1][i][j] = hover[0][i][j] + "<br>shown whole: the stress changes nothing"
            elif f"B2v@{d}" in w:
                v = float(w[f"B2v@{d}"].mean())
                mv, lv, hv = gap(w, f"B2v@{d}", f"B0@{d}")
                z[1, i, j] = 100 * (v / b0 - 1)
                fact |= {"B2v": v, "gap_v": mv, "lo_v": lv, "hi_v": hv}
                hover[1][i][j] = (
                    f"{head}  B2 conserved {v:.4f}<br>minus B0 {mv:+.4f} [{lv:+.4f}, {hv:+.4f}]"
                )
            else:
                hover[1][i][j] = (
                    f"<b>{size:g}k, {TIME_LABEL[d]}</b><br>not replayed with the stress"
                )
            facts[(size, d)] = fact
    if not seen:
        return None
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.12,
        subplot_titles=("As replayed", "Traded volume conserved (the number to plan with)"),
    )
    scale = [[0.0, GREEN_DARK], [0.4, GREEN], [0.7, "#F1F3F5"], [1.0, ORANGE]]
    rows = [f"{s:g}k" for s in SIZES]
    for k in range(2):
        text = [["= B0" if v == 0 else _pct(v) for v in row] for row in z[k]]
        fig.add_heatmap(
            z=z[k],
            x=[TIME_LABEL[d] for d in FINAL_S],
            y=rows,
            text=text,
            texttemplate="%{text}",
            textfont={"size": 13},
            customdata=hover[k],
            hovertemplate="%{customdata}<extra></extra>",
            colorscale=scale,
            zmin=-70,
            zmax=30,
            xgap=3,
            ygap=3,
            showscale=k == 0,
            colorbar={"title": {"text": "vs B0"}, "ticksuffix": "%", "len": 1.0, "thickness": 12},
            row=k + 1,
            col=1,
        )
    _style(fig, 600, margin={"l": 60, "r": 20, "t": 40, "b": 40})
    fig.update_xaxes(showgrid=False, side="bottom")
    fig.update_yaxes(showgrid=False, title_text="Size (DV01)")
    fig.update_annotations(font={"size": 13, "color": INK}, xanchor="left", x=0)
    return fig, facts


# ----- 2. cost by time allowed ---------------------------------------------------------------------
def fig_time() -> go.Figure | None:
    panels: list[tuple[str, pd.DataFrame | None]] = [
        (f"{s:g}k", cell("final", "RK", s)) for s in SIZES
    ]
    zt = NEW / "final_RK_1k_ZT.parquet"
    panels.append(("ZT (two-year), 1k", wide(zt) if zt.is_file() else None))
    if all(w is None for _, w in panels):
        return None
    fig = make_subplots(
        rows=3,
        cols=2,
        horizontal_spacing=0.1,
        vertical_spacing=0.09,
        subplot_titles=[p[0] for p in panels],
    )
    shown: set[str] = set()
    xs = [SHORT[d] for d in FINAL_S]
    for k, (_, w) in enumerate(panels):
        if w is None:
            continue
        r, c = divmod(k, 2)
        for rule in ("B0", "B1", "B2", "B2v"):
            cols = [f"{rule}@{d}" for d in FINAL_S]
            if not any(col in w for col in cols):
                continue
            ys = [float(w[col].mean()) if col in w else None for col in cols]
            style = {
                "B0C": {"dash": "dot", "symbol": "circle-open", "mode": "lines+markers"},
                "B2v": {"dash": "solid", "symbol": "diamond-open", "mode": "markers"},
            }.get(rule, {"dash": "solid", "symbol": "circle", "mode": "lines+markers"})
            fig.add_scatter(
                x=xs,
                y=ys,
                mode=style["mode"],
                name=NAMES[rule],
                legendgroup=rule,
                showlegend=rule not in shown,
                connectgaps=False,
                line={"color": COLOUR[rule], "width": 2, "dash": style["dash"]},
                marker={"size": 9 if rule == "B2v" else 7, "symbol": style["symbol"]},
                marker_color=COLOUR[rule],
                hovertemplate=f"{NAMES[rule]}<br>%{{x}} allowed<br>%{{y:.4f}} ticks a lot<extra></extra>",
                row=r + 1,
                col=c + 1,
            )
            shown.add(rule)
    _style(fig, 820, margin={"l": 56, "r": 16, "t": 86, "b": 40}, legend=LEGEND_TOP | {"y": 1.04})
    fig.update_yaxes(rangemode="tozero", tickformat=".2f")
    fig.update_yaxes(title_text="Ticks a lot", col=1)
    fig.update_annotations(font={"size": 13, "color": INK})
    return fig


# ----- 3. how sure: the fill world and conserved volume ------------------------------------------
CONV = (("", "as replayed"), ("l", "conserved, lag"), ("v", "conserved, level holds"))


def fig_conserve(size: float = 50.0) -> tuple[go.Figure, dict[str, float]] | None:
    """Cost minus B0 of the complete rule with 30 and 5 minutes, one row per fill world and way of
    treating the real orders that our own fills displaced."""
    rows: list[tuple[str, int, float, float, float, float]] = []
    facts: dict[str, float] = {}
    ys: list[str] = []
    for world, wname in WORLDS:
        w = cell("final", world, size)
        if w is None:
            continue
        for tag, cname in CONV:
            y = f"{wname}, {cname}"
            for allowed in (1800, 300):
                col = f"B2{tag}@{allowed}"
                if col not in w:
                    continue
                b0 = float(w[f"B0@{allowed}"].mean())
                m, lo, hi = gap(w, col, f"B0@{allowed}")
                rows.append((y, allowed, m, lo, hi, b0))
                facts[f"{world}{tag}{allowed}"] = 100 * m / b0
                if y not in ys:
                    ys.append(y)
    if not rows:
        return None
    fig = go.Figure()
    fig.add_vline(x=0, line={"color": GREY, "width": 1})
    for allowed, colour, symbol in ((1800, GREEN_DARK, "circle"), (300, GREEN, "circle-open")):
        first = True
        for y, a, m, lo, hi, b0 in rows:
            if a != allowed:
                continue
            name = f"B2, {TIME_LABEL[allowed]} allowed"
            fig.add_scatter(
                x=[m],
                y=[y],
                mode="markers",
                name=name,
                legendgroup=str(allowed),
                showlegend=first,
                marker={"size": 10, "color": colour, "symbol": symbol, "line": {"width": 2}},
                error_x=_err(m, lo, hi, colour),
                hovertemplate=(
                    f"<b>{name}</b><br>{y}<br>minus B0 {m:+.4f} ticks a lot "
                    f"[{lo:+.4f}, {hi:+.4f}]<br>B0 costs {b0:.4f}: {100 * m / b0:+.0f}%"
                    "<extra></extra>"
                ),
            )
            first = False
    _style(fig, 120 + 30 * len(ys), margin={"l": 220, "r": 20, "t": 40, "b": 52}, legend=LEGEND_TOP)
    fig.update_yaxes(categoryorder="array", categoryarray=ys[::-1], showgrid=False)
    fig.update_xaxes(title_text="B2 minus B0, ticks a lot (left = cheaper)", zeroline=False)
    return fig, facts


# ----- 4. how much to show --------------------------------------------------------------------------
def fig_clip() -> go.Figure | None:
    w = cell("cons", "RK", 50.0)
    if w is None:
        return None
    dur = wide(NEW / "cons_RK_50k.parquet", "dur_s")
    steps = (("B1", "whole"), ("C20", "20k"), ("C10", "10k"), ("C5", "5k"), ("C2", "2.5k"))
    fig = go.Figure()
    b0 = float(w["B0@1800"].mean())
    fig.add_hline(y=b0, line={"color": ORANGE, "width": 1.5, "dash": "dot"})
    fig.add_annotation(
        x=1,
        y=b0,
        xref="paper",
        yref="y",
        text="B0, the desk's rule",
        showarrow=False,
        xanchor="right",
        yanchor="bottom",
        font={"color": ORANGE, "size": 12},
    )
    for tag, name, colour, dash, symbol in (
        ("", "As replayed", GREEN_DARK, "solid", "circle"),
        ("l", "Conserved, lag", GREEN, "dash", "circle-open"),
        ("v", "Conserved, level holds", GREY, "dot", "diamond"),
    ):
        xs, ys, hov = [], [], []
        for rule, label in steps:
            col = (
                (f"B1{tag}@1800" if tag == "v" else "B1@1800")
                if rule == "B1"
                else f"{rule}{tag}@1800"
            )
            if col not in w:
                continue
            xs.append(label)
            ys.append(float(w[col].mean()))
            hov.append(
                f"{label}: {ys[-1]:.4f} ticks a lot<br>{dur[col].mean():.0f} s on average<br>"
                f"{100 * (w[col] >= 2).mean():.1f}% of orders 2 ticks or worse"
            )
        fig.add_scatter(
            x=xs,
            y=ys,
            mode="lines+markers",
            name=name,
            line={"color": colour, "width": 2, "dash": dash},
            marker={"size": 8, "color": colour, "symbol": symbol},
            customdata=hov,
            hovertemplate=f"<b>{name}</b><br>%{{customdata}}<extra></extra>",
        )
    _style(fig, 400, legend=LEGEND_TOP, margin={"l": 60, "r": 20, "t": 40, "b": 52})
    fig.update_yaxes(title_text="Ticks a lot", rangemode="tozero")
    fig.update_xaxes(title_text="Shown at one time (DV01)", showgrid=False)
    return fig


# ----- 5. the market against the order ------------------------------------------------------------
AFTER_SHORT = (
    "2+ toward",
    "up to 1.5 toward",
    "unchanged",
    "up to 1.5 against",
    "2-3.5 against",
    "4+ against",
)


def fig_after(size: float = 50.0, allowed: int = 1800) -> go.Figure | None:
    w = cell("final", "RK", size)
    if w is None:
        return None
    k = w.index.to_frame(index=False)
    k = k.merge(labels(k), on=["root", "day", "t_arr"], how="left")
    adv = np.where(k["is_buy"], 1.0, -1.0) * k["fwd300"].to_numpy()
    share = [100 * float(((adv >= lo) & (adv <= hi)).mean()) for _, lo, hi in AFTER]
    xs = [f"{n}<br>({s:.0f}%)" for n, s in zip(AFTER_SHORT, share, strict=True)]
    fig = go.Figure()
    for r in ("B0", "B2", "B2v"):
        col = f"{r}@{allowed}"
        if col not in w:
            continue
        ys = [float(w.loc[(adv >= lo) & (adv <= hi), col].mean()) for _, lo, hi in AFTER]
        fig.add_bar(
            x=xs,
            y=ys,
            name=NAMES[r],
            marker={
                "color": COLOUR[r],
                "pattern": {"shape": "/" if r == "B2v" else ""},
                "line": {"color": "white", "width": 1},
            },
            hovertemplate=f"<b>{NAMES[r]}</b><br>%{{x}}<br>%{{y:.3f}} ticks a lot<extra></extra>",
        )
    _style(fig, 440, barmode="group", bargap=0.22, bargroupgap=0.05, legend=LEGEND_TOP)
    fig.update_layout(margin={"l": 60, "r": 16, "t": 60, "b": 70})
    fig.update_xaxes(showgrid=False, tickfont={"size": 11})
    fig.update_yaxes(title_text="Ticks a lot", zeroline=True, zerolinecolor=GREY)
    return fig


# ----- 6. what reacting costs -----------------------------------------------------------------------
def fig_react() -> go.Figure | None:
    rows: list[tuple[str, float, float, float]] = []
    small = cell("small", "RK", 1.0, OLD)
    if small is not None:
        for name, col, base in (
            ("1k: cross after the 1st move away", "CH1@1800", "B1@1800"),
            ("1k: cross after the 2nd move", "CH2@1800", "B1@1800"),
            ("1k: B0's cross from the 1st move", "SW1@1800", "B1@1800"),
            ("1k: stop at 1 tick", "S1@1800", "Sinf@1800"),
            ("1k: stop at 2 ticks", "S2@1800", "Sinf@1800"),
            ("1k: stop at 3 ticks", "S3@1800", "Sinf@1800"),
        ):
            if col in small and base in small:
                rows.append((name, *gap(small, col, base)))
    big = cell("large3", "RK", 50.0, OLD)
    if big is not None:
        for name, col in (
            ("50k: show all + B0's cross, 1st move", "C10SW1@1800"),
            ("50k: show all + B0's cross, 2nd move", "C10SW2@1800"),
            ("50k: show all from the 2nd move", "C10SH2@1800"),
            ("50k: cross after the 2nd move", "C10CH2@1800"),
        ):
            if col in big:
                rows.append((name, *gap(big, col, "C10@1800")))
    stops = cell("large2", "RK", 50.0, OLD)
    if stops is not None and "C10Sinf@1800" in stops:
        for k_ in (2, 3, 5):
            col = f"C10S{k_}@1800"
            if col in stops:
                rows.append((f"50k: stop at {k_} ticks", *gap(stops, col, "C10Sinf@1800")))
    if not rows:
        return None
    fig = go.Figure()
    fig.add_vline(x=0, line={"color": GREY, "width": 1})
    for name, m, lo, hi in rows:
        colour = ORANGE if lo > 0 else (GREEN_DARK if hi < 0 else GREY)
        fig.add_scatter(
            x=[m],
            y=[name],
            mode="markers",
            showlegend=False,
            marker={"size": 9, "color": colour},
            error_x=_err(m, lo, hi, colour),
            hovertemplate=f"<b>{name}</b><br>{m:+.4f} ticks a lot [{lo:+.4f}, {hi:+.4f}]<extra></extra>",
        )
    _style(fig, 90 + 28 * len(rows), margin={"l": 250, "r": 20, "t": 16, "b": 52})
    fig.update_yaxes(
        categoryorder="array", categoryarray=[r[0] for r in rows][::-1], showgrid=False
    )
    fig.update_xaxes(
        title_text="Extra cost, ticks a lot (right = the reaction costs money)", dtick=0.02
    )
    return fig


# ----- 7. real orders -----------------------------------------------------------------------------
def fig_real() -> go.Figure | None:
    ice_f, rel_f = VERIFY / "iceberg_markout.csv", VERIFY / "reload_markout.csv"
    if not ice_f.is_file():
        return None
    ice = pd.read_csv(ice_f, dtype={"day": str})
    rel = pd.read_csv(rel_f, dtype={"day": str}) if rel_f.is_file() else None
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.14,
        subplot_titles=(
            "Shown whole, against the exchange's hidden-size orders (icebergs)",
            "One order, against chains of orders re-sent after a fill",
        ),
    )

    def series(df: pd.DataFrame, kind: str, name: str, colour: str, symbol: str, row: int) -> None:
        xs, ys, lo_, hi_, hov = [], [], [], [], []
        for b in TLABELS:
            g = df[(df["kind"] == kind) & (df["total"] == b)]
            if g["lots"].sum() < 2000:
                continue
            m = _wavg(g, "m10")
            lo, hi = _boot(g, "m10")
            xs.append(b)
            ys.append(m)
            lo_.append(m - lo)
            hi_.append(hi - m)
            hov.append(
                f"{b}: {m:+.3f} [{lo:+.3f}, {hi:+.3f}]<br>{g['lots'].sum() / 1e3:,.0f}k lots, "
                f"{100 * _wavg(g, 'over10'):.0f}% run over"
            )
        fig.add_scatter(
            x=xs,
            y=ys,
            mode="lines+markers",
            name=name,
            line={"color": colour, "width": 2},
            marker={"size": 8, "color": colour, "symbol": symbol},
            error_y={
                "type": "data",
                "symmetric": False,
                "array": hi_,
                "arrayminus": lo_,
                "width": 0,
                "thickness": 1.4,
                "color": colour,
            },
            customdata=hov,
            hovertemplate=f"<b>{name}</b><br>%{{customdata}}<extra></extra>",
            row=row,
            col=1,
        )

    series(ice, "plain", "Shown whole", ORANGE, "circle", 1)
    series(ice, "iceberg", "Hidden size (iceberg)", GREEN_DARK, "diamond", 1)
    if rel is not None:
        real = rel[rel["link"] == "reload"]
        series(real, "single", "One order", ORANGE, "circle-open", 2)
        series(real, "chain", "Chain of re-sent orders", GREEN, "diamond-open", 2)
    _style(fig, 640, margin={"l": 64, "r": 20, "t": 90, "b": 52}, legend=LEGEND_TOP | {"y": 1.08})
    fig.add_hline(y=0, line={"color": GREY, "width": 1})
    fig.update_xaxes(showgrid=False)
    fig.update_xaxes(title_text="Total filled size of the order or chain (DV01)", row=2)
    fig.update_yaxes(title_text="Move 10 s after a fill, ticks")
    fig.update_annotations(font={"size": 13, "color": INK}, xanchor="left", x=0)
    return fig


# ----- 8. orders with information -----------------------------------------------------------------
def fig_informed(size: float = 50.0) -> go.Figure | None:
    w = cell("final", "RK", size)
    if w is None:
        return None
    k = w.index.to_frame(index=False)
    k = k.merge(labels(k), on=["root", "day", "t_arr"], how="left")
    adv = np.where(k["is_buy"], 1.0, -1.0) * k["fwd300"].to_numpy()
    qs = np.array([0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8])
    fig = go.Figure()
    for rule, allowed, dash, symbol in (
        ("B0", 1800, "solid", "circle"),
        ("B2", 1800, "solid", "circle"),
        ("B2v", 1800, "dash", "diamond-open"),
        ("B2", 300, "dot", "circle-open"),
    ):
        col = f"{rule}@{allowed}"
        if col not in w:
            continue
        c = w[col].to_numpy()
        ys = []
        for q in qs:
            wt = np.where(adv > 0, q, np.where(adv < 0, 1 - q, 0.5))
            ys.append(float((c * wt).sum() / wt.sum()))
        name = f"{NAMES[rule]}, {TIME_LABEL[allowed]}"
        fig.add_scatter(
            x=100 * qs,
            y=ys,
            mode="lines+markers",
            name=name,
            line={"color": COLOUR[rule], "width": 2, "dash": dash},
            marker={"size": 7, "color": COLOUR[rule], "symbol": symbol},
            hovertemplate=f"<b>{name}</b><br>side right %{{x:.0f}}% of the time<br>%{{y:.4f}} ticks a lot<extra></extra>",
        )
    _style(fig, 460, legend=LEGEND_TOP, margin={"l": 60, "r": 20, "t": 96, "b": 52})
    fig.update_xaxes(
        title_text="Side agrees with the next 5 minutes' move (50% = no information)",
        ticksuffix="%",
    )
    fig.update_yaxes(title_text="Ticks a lot (50k)", rangemode="tozero")
    return fig


GRADES = (
    (
        "A",
        "Confirmed on unseen days",
        "Small patient orders: B1 is cheaper than B0 (1k, 30 min: 13 of 13 test days, the 2026-12-14 read).",
    ),
    (
        "B",
        "Registered, not read",
        "Crossing by time left for small orders with a deadline (registered 2026-12-13); B2 for large orders with traded volume conserved (registered 2026-12-14). Both need fresh sessions.",
    ),
    (
        "C",
        "Development days; depends on the fill model",
        "Large orders with 5 minutes or more: B2 saves about half of B0's cost as replayed and a tenth to two fifths with traded volume conserved in the central fill world; in the harsh one it saves 5% at best and is dearer than B0 at 10k and 25k.",
    ),
    (
        "C",
        "Development days",
        "A large order with 45 s to 5 minutes, or one likely on the side of the coming move: the desk's rule as it is. B0 with a 10k display cap was tested and is B0 within 5% once volume is conserved.",
    ),
    (
        "D",
        "Real orders, not causal",
        "Hidden-size and re-sent real orders are run over less than orders of the same total size shown whole.",
    ),
    (
        "F",
        "Failed",
        "Hold place (its registered read); stops tighter than the desk's; rescue crosses or B0's cross after adverse moves; routing by market state; selective crossing and learned models; clips that follow the level's size; clips spaced seconds apart.",
    ),
)


def build(out: Path) -> None:
    """Write the page; numbers in the text are computed from the same files as the charts."""
    sections: list[tuple[str, str, go.Figure, str]] = []
    mp = fig_map()
    facts = mp[1] if mp else {}
    big = facts.get((50.0, 1800), {})
    small = facts.get((1.0, 1800), {})
    if mp:
        sections.append(
            (
                "One rule, by order size and time allowed",
                (
                    "<p>Each cell is the change in cost per lot when the order is worked by B2 instead of "
                    "the desk's rule (B0), on the same orders, in the central fill world. Top: the replay "
                    "as it stands. Bottom: the replay made to conserve traded volume: the real orders that "
                    "our own fills displaced stay in the book, ahead of our later clips. An order shown "
                    "whole (up to 7.5k, or 45 s or less) is not touched by that stress.</p>"
                ),
                mp[0],
                (
                    "17 development days, 28,288 orders a cell. Hover for costs and 95% intervals. Blank: "
                    "not replayed with the stress."
                ),
            )
        )
    ft = fig_time()
    if ft:
        sections.append(
            (
                "Time allowed moves the cost more than the rule does",
                (
                    "<p>With seconds the order has to cross and every rule pays most of the half-spread. "
                    "With minutes resting pays, and for a large order so does showing a little at a time. "
                    "B2 is B1 that crosses only when time runs out; above 7.5k it also shows 5k at a time "
                    "and speeds up when it falls behind.</p>"
                ),
                ft,
                (
                    "Central fill world. Diamonds: B2 with traded volume conserved. ZT is matched pro rata "
                    "(CME's K algorithm) and replayed apart."
                ),
            )
        )
    fc = fig_conserve()
    if fc:
        f = fc[1]
        parts = [
            (key, label)
            for key, label in (
                ("RK1800", "as replayed in the central world"),
                ("RKv1800", "with volume conserved there"),
                ("fullv1800", "conserved in the kind world"),
                ("R0v1800", "conserved in the harsh world"),
            )
            if key in f
        ]
        said = ", ".join(f"<span class='k'>{_pct(f[k])}</span> {label}" for k, label in parts)
        sections.append(
            (
                "How much of the large-order saving is the replay?",
                (
                    "<p>Three reviewers said the same thing: when a clip of ours takes a seller's lots, "
                    "the real orders that seller filled in history should still stand in the book, and "
                    "the price path after it is not history's. The replay now has that as a stress, in two "
                    "forms, inside each fill world. For a 50k order with 30 minutes B2 changes B0's cost "
                    f"by {said}.</p>"
                ),
                fc[0],
                (
                    "Kind world: every order that arrives at a lone quote trades with it. Central: with a "
                    "probability calibrated on real orders. Harsh: only the remainder of an aggressor does. "
                    "Prints only: no such fills. Lines: 95% intervals by day."
                ),
            )
        )
    fcl = fig_clip()
    if fcl:
        sections.append(
            (
                "How much to show",
                (
                    "<p>As replayed, showing less is cheaper at every step, with less gained per halving, "
                    "more time and more orders that end two ticks or worse. With volume conserved the "
                    "order of the clip sizes stays and the gain shrinks.</p>"
                ),
                fcl,
                "50k, 30 minutes, central world. Hover for time and tail.",
            )
        )
    fa = fig_after()
    if fa:
        sections.append(
            (
                "When the market moves against the order",
                (
                    "<p>A rule that shows little is long the market coming to it and short the market "
                    "running away. This is where its average saving comes from and where its risk sits: it "
                    "gains most when the mid then moves toward the order and pays most when it runs four "
                    "ticks or more away.</p>"
                ),
                fa,
                (
                    "50k, 30 minutes. Groups by the mid's move over the 5 minutes after arrival, not known "
                    "at arrival: a description of risk, not a rule."
                ),
            )
        )
    fr = fig_react()
    if fr:
        sections.append(
            (
                "Reacting to an adverse move costs money",
                (
                    "<p>Every reaction tried, for a small order and for a capped large one, against the "
                    "same rule doing nothing: a cross after the touch has moved away, the desk's imbalance "
                    "cross, showing everything, a tighter stop.</p>"
                ),
                fr,
                "Central world, 30 minutes. Stops are compared with the same rule with no stop only.",
            )
        )
    frl = fig_real()
    if frl:
        sections.append(
            (
                "Real orders that hid their size",
                (
                    "<p>No simulator here. In the public order-by-order data, the price move after a "
                    "fill; below zero, the level the order bought at was then lost. Orders shown whole are "
                    "run over more as they get larger; the exchange's hidden-size orders and chains of "
                    "re-sent orders are not.</p>"
                ),
                frl,
                (
                    "Not causal: who hides size is not random, and a fill's markout is not the cost of the "
                    "whole order. Lines: 95% intervals by day."
                ),
            )
        )
    fi = fig_informed()
    if fi:
        sections.append(
            (
                "Orders that know something",
                (
                    "<p>The replay's orders arrive at random. Here the same orders are re-weighted so that "
                    "the side agrees with the next five minutes' move more often. Past about 60% (two in "
                    "three as replayed) the desk's rule is cheaper for a large order; giving B2 less "
                    "time does not help.</p>"
                ),
                fi,
                "A what-if on the same replays, not a model of informed orders.",
            )
        )
    body = "".join(_section(i, t, x, f, n) for i, (t, x, f, n) in enumerate(sections, start=1))
    grades = "".join(
        f"<tr><td class='k'>{g}</td><td>{label}</td><td>{what}</td></tr>"
        for g, label, what in GRADES
    )
    answer = ""
    if big and small:
        stressed = (
            f" and <span class='k'>{100 * big['gap_v'] / big['B0']:+.0f}%</span> with traded "
            "volume conserved"
            if "gap_v" in big
            else ""
        )
        answer = f"""
<div class="answer">
<p><b>B2: rest, show little when the order is large, speed up when behind, cross only when time
runs out.</b></p>
<p>Small order with minutes: B2 is B1, <span class="k">{100 * small["gap"] / small["B0"]:+.0f}%</span>
against the desk's rule (1k, 30 min; the part confirmed on unseen days). Large order with minutes:
<span class="k">{100 * big["gap"] / big["B0"]:+.0f}%</span> as replayed{stressed} (50k, 30 min,
central world). The large-order number depends on the fill model; only the desk's own split test
can settle it.</p>
</div>"""
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>One execution rule, small to large</title>
<script type="text/javascript">{get_plotlyjs()}</script>
<style>{CSS}
table.g {{ border-collapse: collapse; width: 100%; font-size: 15px; }}
table.g td {{ border-top: 1px solid var(--rule); padding: 8px 10px; vertical-align: top; }}
</style></head><body><main>
<h1>One execution rule, small to large</h1>
<p class="lede">What should an order do, whatever its size and however long it may take? The complete
rule (B2), when to keep the desk's own rule instead, and how much of the result rests on the replay.
Costs are ticks a lot against the weighted mid at arrival; lower is better. A sell order is
mirrored.</p>
{answer}
{body}
<section><h2>How strong is each claim</h2>
<table class="g"><tr><td></td><td style="color:{MUTED}">Evidence</td><td style="color:{MUTED}">Claim</td></tr>{grades}</table>
</section>
<footer>B0 = the desk's rule; B1 = B0 without the imbalance cross, resting one tick inside a wide spread;
B2: <code>ustexec.rules</code>. The replay does not see other traders' reaction beyond the stress shown
here, orders implied from spread books, or what the desk's orders know. Full account:
<code>research/STRATEGY_2026-12-14.md</code>. Page: <code>scripts/playbook_page.py</code>.</footer>
</main></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(f"wrote {out}: {len(sections)} figures")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    build(Path(argv[0]))
    return 0


if __name__ == "__main__":
    _ = BLUE
    sys.exit(main(sys.argv[1:]))
