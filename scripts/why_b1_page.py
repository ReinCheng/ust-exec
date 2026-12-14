"""The interactive page of ``scripts/why_b1.py``: why waiting beats B0's imbalance cross for a
patient small order. Plotly; one self-contained HTML file (Plotly.js inside, works offline).

The page is for the owner and is written under ``runs/`` (not committed): it puts the accuracy of
the signal at B0's cross moments next to the signal's calibration curve, and together they would
let a reader estimate the desk's threshold.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from time_left import Cells, interval

KEY = ["root", "day", "t_arr", "is_buy"]
HORIZONS_S = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0, 60.0)
ROOTS = ("ZN", "ZF", "ZB", "UB")

# Colour by job: orange = the cross (B0), blue = waiting (NX lighter, B1 darker), grey = neither.
ORANGE, ORANGE_DARK = "#D9822B", "#9C5410"
BLUE, BLUE_LIGHT, NAVY = "#2B6CB0", "#8DB3E2", "#173A6B"
GREY, GREY_LIGHT = "#8C939C", "#D9DCE0"
INK, MUTED, GRID = "#1F2328", "#5C636B", "#ECEEF1"
FONT = "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif"
CONFIG = {
    "displaylogo": False,
    "responsive": True,
    "modeBarButtonsToRemove": ["lasso2d", "select2d"],
}


def _style(fig: go.Figure, height: int = 430, **kw: object) -> go.Figure:
    base: dict[str, object] = {
        "template": "none",
        "height": height,
        "font": {"family": FONT, "size": 13, "color": INK},
        "margin": {"l": 64, "r": 24, "t": 16, "b": 56},
        "plot_bgcolor": "white",
        "paper_bgcolor": "white",
        "hoverlabel": {
            "font": {"family": FONT, "size": 13},
            "bgcolor": "white",
            "bordercolor": GREY_LIGHT,
        },
        "legend": {
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "x": 0,
            "font": {"size": 12},
        },
    }
    fig.update_layout(**(base | kw))
    fig.update_xaxes(
        gridcolor=GRID, zeroline=False, linecolor=GREY_LIGHT, ticks="outside", tickcolor=GREY_LIGHT
    )
    fig.update_yaxes(
        gridcolor=GRID, zeroline=False, linecolor=GREY_LIGHT, ticks="outside", tickcolor=GREY_LIGHT
    )
    return fig


def _by_day(s: pd.Series) -> np.ndarray:
    """Mean by day, each contract weighted the same (s is indexed by KEY)."""
    return s.groupby(level=["day", "root"]).mean().groupby(level="day").mean().to_numpy(dtype=float)


def _eq(s: pd.Series) -> float:
    """Mean with each contract weighted the same."""
    return float(s.groupby(level="root").mean().mean())


def load(folder: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    o = pd.read_parquet(folder / "orders.parquet")
    cost = o.pivot(index=KEY, columns="rule", values="cost_ticks")
    dur = o.pivot(index=KEY, columns="rule", values="dur_s")
    every = cost.join(dur.add_prefix("dur_"))
    c = pd.read_parquet(folder / "cross.parquet").set_index(KEY).join(every, how="inner")
    c["save"] = c["NX"] - c["B0"]  # what the cross saved against waiting (positive: it helped)
    c["b0_after_s"] = c["dur_B0"] - c["since_arrival_s"]
    base = pd.read_parquet(folder / "base.parquet").set_index(KEY)
    calib = pd.read_parquet(folder / "calib.parquet")
    return every, c, base, calib


def fig_signal(calib: pd.DataFrame) -> go.Figure:
    g = calib.groupby(["root", "bin"])[["n", "up"]].sum()
    p = (g["up"] / g["n"]).unstack("root")
    n = g["n"].unstack("root")
    x = (p.index.to_numpy() + 0.5) / len(p)
    fig = go.Figure()
    for i, r in enumerate(ROOTS):
        fig.add_scatter(
            x=x,
            y=100 * p[r],
            mode="lines",
            name="Each contract",
            line={"color": GREY_LIGHT, "width": 1.5},
            legendgroup="c",
            showlegend=i == 0,
            customdata=n[r],
            hovertemplate=f"{r}<br>bid share %{{x:.2f}}<br>next move up %{{y:.1f}}%<br>%{{customdata:,}} book states<extra></extra>",
        )
    fig.add_scatter(
        x=x,
        y=100 * p[list(ROOTS)].mean(axis=1),
        mode="lines+markers",
        name="Four contracts",
        line={"color": INK, "width": 2.5},
        marker={"size": 7, "color": INK},
        hovertemplate="bid share %{x:.2f}<br>next move up %{y:.1f}%<extra>four contracts</extra>",
    )
    fig.add_hline(y=50, line={"color": GREY, "dash": "dot", "width": 1})
    _style(fig, height=400)
    fig.update_xaxes(
        title="Bid's share of the size at the best bid and offer", range=[0, 1], dtick=0.1
    )
    fig.update_yaxes(title="Next mid move is up (%)", range=[0, 100], dtick=20)
    return fig


def fig_path(c: pd.DataFrame, base: pd.DataFrame) -> go.Figure:
    xs = np.array(HORIZONS_S)

    def share(df: pd.DataFrame, k: int) -> np.ndarray:
        return np.array([100 * _eq(df[f"max_{h:g}"] >= k) for h in HORIZONS_S])

    done = np.array([100 * _eq(c["nx_after_s"] <= h) for h in HORIZONS_S])
    fig = go.Figure()
    lines = (
        (share(c, 1), "Price 1 tick or more against the order", ORANGE, "solid", "at B0's cross"),
        (
            share(c, 2),
            "Price 2 ticks or more against the order",
            ORANGE_DARK,
            "solid",
            "at B0's cross",
        ),
        (share(base, 1), "1 tick or more, at a random moment", GREY, "dash", "random moment"),
        (share(base, 2), "2 ticks or more, at a random moment", GREY, "dot", "random moment"),
        (done, "Waiting twin (NX) has finished", BLUE, "solid", "waiting twin"),
    )
    for y, name, col, dash, grp in lines:
        fig.add_scatter(
            x=xs,
            y=y,
            mode="lines+markers",
            name=name,
            line={"color": col, "dash": dash, "width": 2.5 if dash == "solid" else 1.8},
            marker={"size": 6, "color": col},
            hovertemplate=f"{name}<br>%{{x:g}} s after the moment: %{{y:.1f}}%<extra>{grp}</extra>",
        )
    _style(
        fig,
        height=560,
        margin={"l": 64, "r": 24, "t": 16, "b": 40},
        legend={"orientation": "h", "x": 0, "y": -0.22, "yanchor": "top", "font": {"size": 12}},
    )
    fig.update_xaxes(
        title="Time after B0 decides to cross (seconds, log scale)",
        type="log",
        tickangle=0,
        tickvals=list(HORIZONS_S),
        ticktext=["1 ms", "", "10 ms", "", "0.1", "", "1", "", "10", "", "60"],
    )
    fig.update_yaxes(title="Share of moments (%)", range=[0, 100], dtick=20)
    return fig


PATHS = (
    "Price never moved against the order",
    "Price moved exactly 1 tick against",
    "Price moved 2 ticks or more against",
)
OUTCOMES = (
    ("Waiting was cheaper", BLUE),
    ("Same price", GREY_LIGHT),
    ("Crossing was cheaper", ORANGE),
)


def _path_cat(c: pd.DataFrame) -> pd.Series:
    m = c["max_before_nx"]
    return pd.Series(np.select([m <= 0, m == 1], PATHS[:2], PATHS[2]), index=c.index)


def _outcome(c: pd.DataFrame) -> pd.Series:
    s = c["save"]
    return pd.Series(
        np.select([s < -1e-9, s > 1e-9], [OUTCOMES[0][0], OUTCOMES[2][0]], OUTCOMES[1][0]),
        index=c.index,
    )


def fig_tree(c: pd.DataFrame) -> go.Figure:
    path, out = _path_cat(c), _outcome(c)
    rows = [
        f"<b>{p}</b><br>{(path == p).sum():,} crosses, {100 * (path == p).mean():.1f}%"
        for p in PATHS
    ]
    fig = go.Figure()
    for name, col in OUTCOMES:
        xs, cd = [], []
        for p in PATHS:
            row = path == p
            sel = row & (out == name)
            xs.append(100 * sel.sum() / max(row.sum(), 1))
            mean = c.loc[sel, "save"].abs().mean() if sel.any() else 0.0
            cd.append((int(sel.sum()), float(mean)))
        fig.add_bar(
            y=rows,
            x=xs,
            name=name,
            orientation="h",
            marker={"color": col, "line": {"color": "white", "width": 2}},
            customdata=cd,
            text=[f"{v:.1f}%" if v >= 6 else "" for v in xs],
            textposition="inside",
            insidetextanchor="middle",
            textangle=0,
            textfont={"color": "white" if col != GREY_LIGHT else INK, "size": 13},
            hovertemplate=name
            + ": %{customdata[0]:,} orders, %{x:.1f}% of the row"
            + "<br>average difference %{customdata[1]:.2f} tick<extra></extra>",
        )
    _style(
        fig,
        height=360,
        barmode="stack",
        margin={"l": 250, "r": 16, "t": 16, "b": 56},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0, "traceorder": "normal"},
    )
    fig.update_yaxes(autorange="reversed", ticks="", tickfont={"size": 12})
    fig.update_xaxes(
        title="Share of the row (%)",
        range=[0, 100],
        dtick=20,
    )
    return fig


def fig_ledger(c: pd.DataFrame) -> go.Figure:
    n = len(c)
    gain = float(c.loc[c["save"] > 0, "save"].sum()) / n * 100
    loss = float(c.loc[c["save"] < 0, "save"].sum()) / n * 100
    labels = ["Price ran:<br>the cross saved", "Price did not come:<br>the cross lost", "Net"]
    vals = [gain, loss, gain + loss]
    fig = go.Figure(
        go.Bar(
            x=labels,
            y=vals,
            marker={"color": [ORANGE, BLUE, BLUE if gain + loss < 0 else ORANGE]},
            text=[f"{v:+.1f}" for v in vals],
            textposition="outside",
            cliponaxis=False,
            width=0.55,
            hovertemplate="%{x}: %{y:+.2f} ticks per 100 crosses<extra></extra>",
        )
    )
    fig.add_hline(y=0, line={"color": GREY, "width": 1})
    _style(fig, height=380)
    fig.update_xaxes(tickangle=0)
    fig.update_yaxes(title="Ticks, per 100 crosses", range=[min(loss, 0) * 1.3, max(gain, 0) * 1.4])
    return fig


def fig_rules(every: pd.DataFrame) -> go.Figure:
    names = (
        ("B0", "B0<br>the desk's rule", ORANGE),
        ("NX", "NX<br>B0, no cross", BLUE_LIGHT),
        ("B1", "B1<br>NX, inside<br>wide spreads", NAVY),
    )
    fig = go.Figure()
    for r, label, col in names:
        m, lo, hi = interval(_by_day(every[r]))
        fig.add_bar(
            x=[label],
            y=[m],
            marker={"color": col},
            name=label,
            showlegend=False,
            error_y={
                "type": "data",
                "symmetric": False,
                "array": [hi - m],
                "arrayminus": [m - lo],
                "color": INK,
                "thickness": 1.2,
                "width": 6,
            },
            text=[f"{m:.4f}"],
            textposition="inside",
            insidetextanchor="start",
            textfont={"color": INK if col == BLUE_LIGHT else "white", "size": 13},
            hovertemplate=f"{label}<br>mean cost %{{y:.4f}} tick<br>95% interval [{lo:.4f}, {hi:.4f}]<extra></extra>",
        )
    _style(fig, height=400, bargap=0.45, margin={"l": 64, "r": 24, "t": 16, "b": 80})
    fig.update_xaxes(tickangle=0)
    fig.update_yaxes(title="Mean cost (ticks)", rangemode="tozero")
    return fig


def fig_time(c: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    grid = np.logspace(-3.3, 2.5, 200)
    for col, name, colr in (
        ("b0_after_s", "B0 (crossed)", ORANGE),
        ("nx_after_s", "Waiting twin (NX)", BLUE),
    ):
        v = c[col].to_numpy()
        y = [100 * np.mean(v <= g) for g in grid]
        fig.add_scatter(
            x=grid,
            y=y,
            mode="lines",
            name=name,
            line={"color": colr, "width": 2.5},
            hovertemplate=f"{name}<br>done within %{{x:.3g}} s: %{{y:.1f}}%<extra></extra>",
        )
    _style(fig, height=400)
    fig.update_xaxes(
        title="Seconds after B0 decides to cross (log scale)",
        type="log",
        tickvals=[0.001, 0.01, 0.1, 1, 10, 100],
        ticktext=["1 ms", "10 ms", "0.1", "1", "10", "100"],
    )
    fig.update_yaxes(title="Orders complete (%)", range=[0, 100], dtick=20)
    return fig


def fig_deadline(stored: Path) -> tuple[go.Figure, list[tuple[int, float, float, float]]]:
    rows = []
    for name in ("fine.parquet", "long.parquet"):
        cells = Cells(stored / name)
        for h in cells.deadlines:
            if any(r[0] == h for r in rows):
                continue
            d = cells.v("RK", 1.0, h, "B1") - cells.v("RK", 1.0, h, "B0")
            rows.append((h, *interval(d)))
    rows.sort()
    labels = [f"{h} s" if h < 120 else f"{h // 60} min" for h, *_ in rows]
    m = np.array([r[1] for r in rows])
    lo = np.array([r[2] for r in rows])
    hi = np.array([r[3] for r in rows])
    fig = go.Figure(
        go.Bar(
            x=labels,
            y=m,
            marker={"color": [ORANGE if v > 0 else BLUE for v in m]},
            error_y={
                "type": "data",
                "symmetric": False,
                "array": hi - m,
                "arrayminus": m - lo,
                "color": INK,
                "thickness": 1.2,
                "width": 5,
            },
            customdata=np.column_stack([lo, hi]),
            hovertemplate="time allowed %{x}<br>B1 cost minus B0 cost %{y:+.4f} tick"
            "<br>95% interval [%{customdata[0]:+.4f}, %{customdata[1]:+.4f}]<extra></extra>",
        )
    )
    fig.add_hline(y=0, line={"color": GREY, "width": 1})
    _style(fig, height=400, bargap=0.35, margin={"l": 78, "r": 16, "t": 16, "b": 56})
    fig.update_xaxes(title="Time the order is allowed", type="category")
    fig.update_yaxes(title="B1 cost minus B0 cost (ticks)")
    return fig, rows


CSS = """
:root { --ink:#1F2328; --muted:#5C636B; --rule:#E3E6EA; --blue:#2B6CB0; --orange:#D9822B; }
* { box-sizing: border-box; }
body { margin:0; background:#F7F8FA; color:var(--ink); font-family:%(font)s; font-size:16px; line-height:1.55; }
main { max-width: 980px; margin: 0 auto; padding: 40px 28px 80px; }
h1 { font-size: 30px; line-height:1.2; margin: 0 0 10px; letter-spacing:-0.01em; }
.lede { font-size: 18px; color: var(--muted); max-width: 70ch; margin: 0 0 28px; }
.answer { background: white; border-left: 4px solid var(--blue); padding: 18px 22px; margin: 0 0 36px; border-radius: 4px; }
.answer p { margin: 0 0 8px; max-width: 75ch; } .answer p:last-child { margin: 0; }
section { background: white; border: 1px solid var(--rule); border-radius: 6px; padding: 24px 26px 14px; margin: 0 0 26px; }
h2 { font-size: 20px; margin: 0 0 6px; } .step { color: var(--muted); font-weight: 500; margin-right: 6px; }
section p { max-width: 75ch; margin: 0 0 10px; }
.note { font-size: 14px; color: var(--muted); }
.k { font-variant-numeric: tabular-nums; font-weight: 600; }
footer { font-size: 13px; color: var(--muted); max-width: 80ch; }
""".replace("%(font)s", FONT)


def _section(step: int, title: str, text: str, fig: go.Figure, note: str = "") -> str:
    div = fig.to_html(full_html=False, include_plotlyjs=False, config=CONFIG)
    extra = f'<p class="note">{note}</p>' if note else ""
    return f'<section><h2><span class="step">{step}.</span>{title}</h2>{text}{div}{extra}</section>'


def build(folder: Path, out: Path, stored: Path = Path("runs/time_left")) -> None:
    """Write the page; numbers in the text are computed from the same files as the charts."""
    every, c, base, calib = load(folder)
    n_orders, n_cross = len(every), len(c)
    crossed_share = n_cross / n_orders
    nx_same = (every.drop(index=c.index)["NX"] - every.drop(index=c.index)["B0"]).abs().max()
    path, outc = _path_cat(c), _outcome(c)

    def share(sel: pd.Series) -> float:
        return float(100 * sel.sum() / n_cross)

    p1 = share(path == PATHS[1])
    tie_in_p1 = (
        100 * ((path == PATHS[1]) & (outc == "Same price")).sum() / max((path == PATHS[1]).sum(), 1)
    )
    wait_win, cross_win, same = (
        share(outc == o) for o, _ in (OUTCOMES[0], OUTCOMES[2], OUTCOMES[1])
    )
    next_cross = 100 * _eq(c["next_against"].dropna())
    next_base = 100 * _eq(base["next_against"].dropna())
    net = c["save"].reindex(every.index).fillna(0.0)
    n_m, n_lo, n_hi = interval(_by_day(net))
    med_nx = float(np.median(c["nx_after_s"]))
    mean_nx, mean_b0 = float(c["nx_after_s"].mean()), float(c["b0_after_s"].mean())
    f_dead, dl = fig_deadline(stored)
    short = [r for r in dl if r[1] > 0]
    turn = f"{short[-1][0]} s" if short else "none"
    b0m, nxm, b1m = (float(np.mean(_by_day(every[r]))) for r in ("B0", "NX", "B1"))
    p0, p2 = share(path == PATHS[0]), share(path == PATHS[2])
    win2 = (
        100
        * ((path == PATHS[2]) & (outc == OUTCOMES[2][0])).sum()
        / max((path == PATHS[2]).sum(), 1)
    )
    one_30ms, one_10s = (100 * _eq(c[f"max_{h:g}"] >= 1) for h in (0.03, 10.0))
    two_10s, two_60s = (100 * _eq(c[f"max_{h:g}"] >= 2) for h in (10.0, 60.0))
    nx_10s = 100 * _eq(c["nx_after_s"] <= 10.0)
    med_b0 = float(np.median(c["b0_after_s"]))
    missed = 100 * float((c["cross_lots"] == 0).mean())
    same_txt = "exactly the same" if nx_same == 0 else f"the same to {nx_same:.1e} tick"

    answer = f"""
<div class="answer">
<p><b>No, the imbalance is not misleading. It predicts the next tick well. The trouble is what B0 does with it.</b></p>
<p>Crossing costs one tick now. The imbalance predicts that the price will move <i>one</i> tick against the order.
If it does, the waiting order re-joins one tick higher and is filled there: at the very price the cross paid.
So when the signal is right, crossing only ties (it is faster, not cheaper). When the signal is wrong,
waiting saves the tick. Crossing wins only when the price runs <i>two ticks or more</i> before the waiting order
fills, and that happens less often than the price not coming at all.</p>
<p>Across {n_cross:,} crosses on 17 development days, compared with the same order left waiting: same price
<span class="k">{same:.1f}%</span>, waiting cheaper <span class="k">{wait_win:.1f}%</span>, crossing cheaper
<span class="k">{cross_win:.1f}%</span>. Net, the cross costs <span class="k">{-n_m:.4f}</span> tick an order
(95% interval {-n_hi:.4f} to {-n_lo:.4f}). The signal becomes worth paying for when the order cannot wait: with a
deadline under about a minute (section 7).</p>
</div>"""

    sections = [
        _section(
            1,
            "The signal is real",
            f"""<p>Every top-of-book state of the session (one-tick spread, 08:00-15:00 New York): the more of the size
sits on the bid, the more often the next mid move is up. At the moments B0 decides to cross, the next move goes
against the order <span class="k">{next_cross:.0f}%</span> of the time, against <span class="k">{next_base:.0f}%</span>
at a random moment. The information is accurate.</p>""",
            fig_signal(calib),
            "Grey lines: each contract. Black: their average, each contract weighted the same. Hover for the number of book states in each bin.",
        ),
        _section(
            2,
            "But the move it predicts is mostly one tick",
            f"""<p>From the moment B0 decides to cross: how often the market's best price on the order's side has moved
against it (orange), and how often the same order, left waiting, is already complete (blue). The one-tick move
usually comes: within 30 ms in <span class="k">{one_30ms:.0f}%</span> of cases, within 10 s in
<span class="k">{one_10s:.0f}%</span>. Two ticks or more is rare: <span class="k">{two_10s:.0f}%</span> within 10 s,
<span class="k">{two_60s:.0f}%</span> within a minute, while <span class="k">{nx_10s:.0f}%</span> of the waiting orders
are already done after 10 s.</p>""",
            fig_path(c, base),
            "The waiting twin (NX) is B0 without the imbalance cross: until B0's first cross the two are the same order, so what differs afterwards is the cross alone. Grey lines: the same counts from the order's arrival time, a moment with no signal.",
        ),
        _section(
            3,
            "A one-tick move costs the waiting order nothing",
            f"""<p>The orders on which B0 crossed, by what the price did before the waiting twin finished; colour = which
of the two got the cheaper average price.</p>
<p><b>Middle row, {p1:.0f}% of crosses:</b> the signal was right, the price moved one tick. The two end at the same
price {tie_in_p1:.1f}% of the time: the waiting order re-joined one tick higher and was filled there, at the price B0
paid. Correct, and worth nothing.<br>
<b>Top row, {p0:.1f}%:</b> the price never came. The waiting order was filled where it stood, one tick better.<br>
<b>Bottom row, {p2:.1f}%:</b> the price ran two ticks or more. Here the cross pays ({win2:.0f}% of the row).</p>""",
            fig_tree(c),
        ),
        _section(
            4,
            "The ledger",
            f"""<p>Ticks saved by crossing, per 100 crosses: what it gains when the price runs, and what it loses when the
price does not come. B0 crosses on <span class="k">{100 * crossed_share:.0f}%</span> of orders, so across all orders the
net is about <span class="k">{-n_m:.4f}</span> tick an order against the cross.</p>""",
            fig_ledger(c),
        ),
        _section(
            5,
            "Removing the cross is most of B1's edge",
            f"""<p>Mean cost of the same {n_orders:,} orders (1k DV01, four contracts, 17 development days, 30 minutes allowed).
Dropping the imbalance cross takes the cost from <span class="k">{b0m:.4f}</span> to <span class="k">{nxm:.4f}</span>;
resting one tick inside a wide spread takes it to <span class="k">{b1m:.4f}</span>.</p>""",
            fig_rules(every),
            f"Bars: 95% intervals that resample days. On orders where B0 never crossed, NX and B0 cost {same_txt}.",
        ),
        _section(
            6,
            "What the cross buys: time",
            f"""<p>From the moment B0 decides to cross, it is done within <span class="k">{1000 * med_b0:.0f} ms</span> in half
the cases (the cross reaches the book after the 1 ms latency). {missed:.0f}% of crosses get nothing, because the far
price has gone by then; B0 re-joins and waits like the twin. The waiting twin is done within
<span class="k">{med_nx:.1f} s</span> in half the cases, but some orders wait much longer: on average
<span class="k">{mean_nx:.1f} s</span> against <span class="k">{mean_b0:.1f} s</span> for B0. The cross buys about
{mean_nx - mean_b0:.0f} seconds, not a better price.</p>""",
            fig_time(c),
        ),
        _section(
            7,
            "When the signal is worth paying for: a deadline",
            f"""<p>Waiting is free only if the order may wait. With a short deadline, an order that has not filled is swept at
the end, often after the price has run; crossing early on the signal avoids that. From the stored deadline replays
(1k DV01, central world, same 17 days): B0 is cheaper up to <span class="k">{turn}</span> allowed, the two are level at
one minute, and B1 is cheaper beyond. That is why the time-left rule crosses only in the last 45 seconds.</p>""",
            f_dead,
            "Orange: the cross saves money (B0 cheaper). Blue: waiting saves money (B1 cheaper). Bars: 95% intervals that resample days.",
        ),
    ]
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Why waiting beats the imbalance cross</title>
<script type="text/javascript">{get_plotlyjs()}</script>
<style>{CSS}</style></head><body><main>
<h1>Why waiting beats the imbalance cross on a patient small order</h1>
<p class="lede">The desk's rule (B0) crosses the spread when the book leans against the order. The same orders replayed
without that cross cost less. This page shows why, one step at a time. 1k DV01, ZN, ZF, ZB and UB, 17 development days,
central fill world, 30 minutes allowed. For a sell order everything is mirrored.</p>
{answer}
{"".join(sections)}
<footer>Replay: <code>scripts/why_b1.py run runs/why_b1</code>, page: <code>scripts/why_b1.py page runs/why_b1 &lt;out.html&gt;</code>.
Cost = average fill price against the weighted mid at arrival, in ticks; positive is worse. Price moves are those of
the market's best price on the order's side, in whole ticks, capped at "2 or more". Development days only: a
description, not a test. Private page: not for the public repository.</footer>
</main></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(
        f"wrote {out}: {n_orders:,} orders, {n_cross:,} crosses, net {n_m:+.4f} [{n_lo:+.4f}, {n_hi:+.4f}]"
    )
