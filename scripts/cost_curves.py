"""Execution cost by contract, order size and rule: the curves of the final family.

For every contract (ZT, ZF, ZN, ZB, UB), order size (1k to 50k of DV01), time allowed and rule
(B0 the desk's rule, B1 never cross, B2 the complete rule, B2 with traded volume conserved), the
mean cost of the final cells of `scripts/playbook.py` on the 17 development days, with the 95%
interval of whole days resampled. Two arrival samplings: the clock (runs/playbook2) and every
change of the mid (runs/playbook_tick/move, the registered tick mode). Fill worlds: central (RK),
and the harsh (R0) and kind (full) worlds where they were replayed (10k to 50k, ZN ZF ZB UB).

Units: USD per USD 1,000 of DV01 (= bp of yield x 1,000); a lot's cost in ticks times the tick
value over the contract's DV01 (`ustexec.rules.TICK_USD`, `DV01_USD`). Positive = worse than the
weighted mid at arrival.

  table   write research/cost_curves_2026-12-14.csv
  page    write runs/curves/cost_curves.html (interactive, private like the other pages)
TN, Z3N and TWE are not covered: the lone-quote fill rule was calibrated on the five contracts only.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import boot, wide
from why_b1_page import BLUE, CONFIG, CSS, INK, ORANGE, _style

from ustexec.mbo import REPO
from ustexec.rules import DV01_USD, TICK_USD

ROOTS = ("ZT", "ZF", "ZN", "ZB", "UB")
NAMES_ROOT = {
    "ZT": "ZT (2y)",
    "ZF": "ZF (5y)",
    "ZN": "ZN (10y)",
    "ZB": "ZB (bond)",
    "UB": "UB (ultra bond)",
}
SIZES = (1.0, 5.0, 10.0, 25.0, 50.0)
SAMPLINGS = {"clock": REPO / "runs" / "playbook2", "move": REPO / "runs" / "playbook_tick" / "move"}
SAMPLING_LABEL = {"clock": "arrivals on the clock", "move": "arrivals on price moves"}
WORLDS = ("RK", "R0", "full")
RULES = ("B0", "B1", "B2", "B2v")
GREEN_DARK = "#0B4F3F"
NAMES = {
    "B0": "B0 (the desk's rule)",
    "B1": "B1 (never cross)",
    "B2": "B2 (the complete rule)",
    "B2v": "B2, traded volume conserved",
}
COLOUR = {"B0": ORANGE, "B1": BLUE, "B2": GREEN_DARK, "B2v": GREEN_DARK}
DASH = {"B0": "solid", "B1": "dot", "B2": "solid", "B2v": "dash"}
TIME_LABEL = {30: "30 seconds", 120: "2 minutes", 300: "5 minutes", 1800: "30 minutes"}
CSV = REPO / "research" / "cost_curves_2026-12-14.csv"
PAGE = REPO / "runs" / "curves" / "cost_curves.html"


def _cell(folder: Path, world: str, size: float, zt: bool) -> Path:
    return folder / f"final_{world}_{size:g}k{'_ZT' if zt else ''}.parquet"


def table() -> pd.DataFrame:
    rows = []
    for sampling, folder in SAMPLINGS.items():
        for world in WORLDS:
            for size in SIZES:
                for zt in (False, True):
                    path = _cell(folder, world, size, zt)
                    if not path.is_file():
                        continue
                    w = wide(path)
                    root_of = w.index.get_level_values("root")
                    for root in sorted(set(root_of)):
                        sub = w[root_of == root]
                        k = TICK_USD[root] / DV01_USD[root] * 1000  # ticks a lot -> USD per 1k DV01
                        for col in sub.columns:
                            rule, allowed = col.split("@")
                            if rule not in RULES:
                                continue
                            m = float(sub[col].mean())
                            lo, hi = boot(sub[col])
                            rows.append(
                                {
                                    "sampling": sampling,
                                    "world": world,
                                    "root": root,
                                    "size_k": size,
                                    "rule": rule,
                                    "allowed_s": int(allowed),
                                    "orders": len(sub),
                                    "days": sub.index.get_level_values("day").nunique(),
                                    "ticks": round(m, 5),
                                    "usd_per_1k_dv01": round(m * k, 3),
                                    "lo": round(lo * k, 3),
                                    "hi": round(hi * k, 3),
                                }
                            )
    df = pd.DataFrame(rows).sort_values(
        ["sampling", "world", "root", "rule", "allowed_s", "size_k"]
    )
    df.to_csv(CSV, index=False)
    print(f"wrote {CSV.relative_to(REPO)}: {len(df)} rows")
    return df


def _first(group: str, sampling: str, seen: set[tuple[str, str]]) -> bool:
    """Show a legend entry once per group and sampling (the buttons hide the other sampling)."""
    if (group, sampling) in seen:
        return False
    seen.add((group, sampling))
    return True


def _fig(df: pd.DataFrame, allowed: int) -> go.Figure:
    fig = make_subplots(
        rows=1,
        cols=len(ROOTS),
        subplot_titles=[NAMES_ROOT[r] for r in ROOTS],
        horizontal_spacing=0.045,
    )
    vis: dict[str, list[bool]] = {s: [] for s in SAMPLINGS}
    seen: set[tuple[str, str]] = set()
    for sampling in SAMPLINGS:
        for j, root in enumerate(ROOTS, start=1):
            c = df[
                (df["sampling"] == sampling) & (df["root"] == root) & (df["allowed_s"] == allowed)
            ]
            band = c[(c["rule"] == "B2v") & c["world"].isin(["R0", "full"])]
            if len(band["world"].unique()) == 2:
                b = band.pivot(index="size_k", columns="world", values="usd_per_1k_dv01").dropna()
                xs = list(b.index) + list(b.index[::-1])
                ys = list(b.max(axis=1)) + list(b.min(axis=1)[::-1])
                fig.add_trace(
                    go.Scatter(
                        x=xs,
                        y=ys,
                        fill="toself",
                        mode="lines",
                        line={"width": 0},
                        fillcolor="rgba(11,79,63,0.10)",
                        hoverinfo="skip",
                        name="B2 conserved, harsh to kind fill world",
                        legendgroup="band",
                        showlegend=_first("band", sampling, seen),
                    ),
                    row=1,
                    col=j,
                )
                for s in SAMPLINGS:
                    vis[s].append(s == sampling)
            central = c[c["world"] == "RK"]
            for rule in RULES:
                r = central[central["rule"] == rule].sort_values("size_k")
                if r.empty:
                    continue
                hover = [
                    f"<b>{NAMES[rule]}</b><br>{root}, {s:g}k DV01, {TIME_LABEL[allowed]} allowed<br>"
                    f"USD {v:.1f} per USD 1k DV01 [{lo:.1f}, {hi:.1f}]<br>{t:.4f} ticks a lot, {n:,} orders"
                    for s, v, lo, hi, t, n in zip(
                        r["size_k"],
                        r["usd_per_1k_dv01"],
                        r["lo"],
                        r["hi"],
                        r["ticks"],
                        r["orders"],
                        strict=True,
                    )
                ]
                fig.add_trace(
                    go.Scatter(
                        x=r["size_k"],
                        y=r["usd_per_1k_dv01"],
                        mode="lines+markers",
                        line={"color": COLOUR[rule], "width": 2, "dash": DASH[rule]},
                        marker={
                            "size": 8,
                            "color": COLOUR[rule],
                            "line": {"width": 2, "color": "white"},
                        },
                        name=NAMES[rule],
                        legendgroup=rule,
                        showlegend=_first(rule, sampling, seen),
                        hovertext=hover,
                        hoverinfo="text",
                    ),
                    row=1,
                    col=j,
                )
                for s in SAMPLINGS:
                    vis[s].append(s == sampling)
    for i, t in enumerate(fig.data):
        t.visible = vis["clock"][i]
    buttons = [
        {"label": SAMPLING_LABEL[s].capitalize(), "method": "update", "args": [{"visible": vis[s]}]}
        for s in SAMPLINGS
    ]
    _style(fig, height=430)
    fig.update_layout(
        updatemenus=[
            {
                "type": "buttons",
                "direction": "right",
                "buttons": buttons,
                "x": 0,
                "y": 1.26,
                "xanchor": "left",
                "yanchor": "bottom",
                "font": {"size": 12},
                "bgcolor": "white",
                "bordercolor": "#D0D4D9",
            }
        ],
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.13, "x": 0, "font": {"size": 12}},
        margin={"t": 120, "l": 56, "r": 12, "b": 48},
    )
    fig.update_xaxes(
        type="log", tickvals=list(SIZES), ticktext=[f"{s:g}k" for s in SIZES], showgrid=False
    )
    fig.update_yaxes(rangemode="tozero", gridcolor="#ECEEF1")
    fig.update_yaxes(title_text="USD per USD 1k DV01", row=1, col=1)
    fig.update_annotations(font={"size": 13, "color": INK})
    return fig


def _summary(df: pd.DataFrame) -> str:
    rows = []
    for root in ROOTS:
        cells = []
        for size in (1.0, 50.0):
            for sampling in SAMPLINGS:
                c = df[
                    (df["sampling"] == sampling)
                    & (df["world"] == "RK")
                    & (df["root"] == root)
                    & (df["size_k"] == size)
                    & (df["allowed_s"] == 1800)
                ].set_index("rule")["usd_per_1k_dv01"]
                if "B0" not in c:
                    cells.append("<td>-</td>")
                    continue
                best = c.get("B2v", c.get("B2", np.nan))
                cells.append(f"<td>{c['B0']:.1f} &rarr; {best:.1f}</td>")
        rows.append(f"<tr><td>{NAMES_ROOT[root]}</td>{''.join(cells)}</tr>")
    return (
        "<table class='g'><tr><td></td><td colspan='2' style='color:#5C636B'>1k DV01</td>"
        "<td colspan='2' style='color:#5C636B'>50k DV01</td></tr>"
        "<tr><td></td><td style='color:#5C636B'>clock</td><td style='color:#5C636B'>price moves</td>"
        "<td style='color:#5C636B'>clock</td><td style='color:#5C636B'>price moves</td></tr>"
        + "".join(rows)
        + "</table>"
    )


def page(df: pd.DataFrame) -> None:
    sections = []
    for allowed in (1800, 300, 120, 30):
        fig = _fig(df, allowed)
        div = fig.to_html(full_html=False, include_plotlyjs=False, config=CONFIG)
        sections.append(f"<section><h2>{TIME_LABEL[allowed]} allowed</h2>{div}</section>")
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Execution cost by contract, size and rule</title>
<script type="text/javascript">{get_plotlyjs()}</script>
<style>{CSS}
main {{ max-width: 1240px; }}
table.g {{ border-collapse: collapse; width: 100%; font-size: 15px; }}
table.g td {{ border-top: 1px solid var(--rule); padding: 7px 10px; }}
</style></head><body><main>
<h1>Execution cost by contract, order size and rule</h1>
<p class="lede">The replay's cost of working one order, in USD per USD 1,000 of DV01 (bp of yield
times 1,000), against the weighted mid at arrival; lower is better. Each point is the mean over the
17 development days (2026-10-29 to 11-20); hover for its 95% interval. The buttons switch between
orders arriving evenly on the clock and orders arriving on price moves. Large orders also show B2
with traded volume conserved (dashed) and, where replayed, its range between the harsh and kind
fill worlds (shaded).</p>
<section><h2>At a glance: 30 minutes allowed, B0 &rarr; B2 (conserved where it applies)</h2>
{_summary(df)}
<p class="note">USD per USD 1k DV01. Central fill world. ZT is replayed with CME's allocation
algorithm (part pro rata) and has no conserved-volume stress: its large-order B2 figures are as
replayed and optimistic.</p></section>
{"".join(sections)}
<footer>Development days only, the replay's numbers: no live fills. Not modelled: other traders'
reaction to the orders beyond the conserved-volume stress, orders implied from spread books, fees.
Data: <code>research/cost_curves_2026-12-14.csv</code>. Page: <code>scripts/cost_curves.py</code>.</footer>
</main></body></html>"""
    PAGE.parent.mkdir(parents=True, exist_ok=True)
    PAGE.write_text(html)
    print(f"wrote {PAGE.relative_to(REPO)}")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "table":
        table()
        return 0
    if argv and argv[0] == "page":
        page(pd.read_csv(CSV))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
