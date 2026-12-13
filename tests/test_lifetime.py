"""The order-lifetime trace and its figures, on hand-built books with known answers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from ustexec import lifetime
from ustexec.book import F_LAST
from ustexec.lifeplot import _Life, ladder, own_window, timeline
from ustexec.lifetime import Lifetime, OrderSpec, Recorder, fmt_price, order, random_order
from ustexec.rules import TICK
from ustexec.sim import Policy, run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from scan_secrets import has_outputs

TK = TICK["ZN"]
BID, ASK = 6000 * TK, 6001 * TK
DT = np.dtype(
    [
        ("action", "S1"),
        ("side", "S1"),
        ("order_id", "u8"),
        ("price", "i8"),
        ("size", "u4"),
        ("flags", "u1"),
        ("ts_recv", "u8"),
    ]
)
Row = tuple[str, str, int, int, int]
NEVER = Policy("never", theta=1.01, stop_ticks=1e9)
CROSS = Policy("crosser", theta=0.8, stop_ticks=1e9)

# Buy 4 joins behind 15 lots; 15 trade ahead of it, then 6 more: the order fills 4, all passive.
PASSIVE: list[Row] = [
    ("A", "B", 1, BID, 10),
    ("A", "B", 2, BID, 5),
    ("A", "A", 3, ASK, 50),
    ("A", "B", 4, BID, 20),
    ("F", "B", 1, BID, 10),
    ("C", "B", 1, BID, 10),
    ("F", "B", 2, BID, 5),
    ("C", "B", 2, BID, 5),
    ("F", "B", 4, BID, 6),
    ("M", "B", 4, BID, 14),
]
# Bid 90 against ask 5: the crossing rule lifts the ask for its 3 lots at once.
LEAN: list[Row] = [
    ("A", "B", 1, BID, 90),
    ("A", "A", 3, ASK, 5),
    ("N", "N", 0, 0, 0),
    ("N", "N", 0, 0, 0),
]


def recs(rows: list[Row]) -> np.ndarray:
    """One exchange event per row, 1 ms apart."""
    out = np.zeros(len(rows), dtype=DT)
    for i, (a, s, o, p, q) in enumerate(rows):
        out[i] = (a.encode(), s.encode(), o, p, q, F_LAST, 1_000_000 * (i + 1))
    return out


def life(rows: list[Row], t_arr: int, lots: int, pol: Policy) -> Lifetime:
    spec = OrderSpec("ZN", "20260105", t_arr, True, lots)
    rec = Recorder(t_arr, TK)
    orders = run(recs(rows), TK, [(t_arr, True, lots)], [pol], 500_000, trace=True, observer=rec)
    return lifetime._build(spec, "RK", [pol], orders, rec)


@pytest.mark.parametrize(
    ("rows", "t_arr", "lots", "pol"),
    [(PASSIVE, 3_000_000, 4, NEVER), (LEAN, 1_000_000, 3, CROSS)],
)
def test_trace_and_observer_do_not_change_the_replay(
    rows: list[Row], t_arr: int, lots: int, pol: Policy
) -> None:
    plain = run(recs(rows), TK, [(t_arr, True, lots)], [pol], 500_000)[0]
    rec = Recorder(t_arr, TK)
    seen = run(recs(rows), TK, [(t_arr, True, lots)], [pol], 500_000, trace=True, observer=rec)[0]
    for field in ("rem", "cash", "passive_qty", "t_done", "n_ioc", "n_miss", "n_join", "stopped"):
        assert getattr(plain, field) == getattr(seen, field), field
    assert plain.tr is None and seen.tr


def test_a_passive_order_is_logged_from_arrival_to_done() -> None:
    lt = life(PASSIVE, 3_000_000, 4, NEVER)
    r = lt.rules[0]
    ev = r.events
    assert list(ev["kind"])[:2] == ["arrive", "rest"] and ev["kind"].iloc[-1] == "done"
    rest = ev[ev["kind"] == "rest"].iloc[0]
    assert (rest["price"], rest["lots"], rest["ahead"]) == (6000, 4, 15)
    fills = ev[ev["kind"] == "fill"]
    assert fills["lots"].sum() == 4 and fills["passive"].all()
    assert (fills["price"] * fills["lots"]).sum() == r.order.cash
    # benchmark: bid 6000 x 15, ask 6001 x 50 -> weighted mid 6000 + 15 / 65; we bought at 6000
    assert lt.micro0 == pytest.approx(6000 + 15 / 65)
    assert r.cost_ticks == pytest.approx(-15 / 65)
    assert lt.summary().loc["never", "passive share"] == "100%"


def test_a_cross_is_logged_with_the_lots_it_took() -> None:
    lt = life(LEAN, 1_000_000, 3, CROSS)
    ev = lt.rules[0].events
    cross = ev[ev["kind"] == "cross"].iloc[0]
    assert (cross["price"], cross["lots"], cross["left"], cross["why"]) == (6001, 3, 0, "cross")
    took = ev[ev["kind"] == "fill"]
    assert len(took) == 1 and not took["passive"].iloc[0]
    assert (took["price"].iloc[0], took["lots"].iloc[0]) == (6001, 3)
    assert not (ev["kind"] == "rest").any()
    assert "far side at 0.05 of the touch" in cross["text"]  # 5 / (90 + 5)


def test_the_order_is_where_its_events_say_it_is() -> None:
    lt = life(PASSIVE, 3_000_000, 4, NEVER)
    r = lt.rules[0]
    at = _Life(r).at
    rest_s = float(r.events.loc[r.events["kind"] == "rest", "s"].iloc[0])
    assert at(-1.0) == (None, 0, 4)  # before the arrival
    assert at(rest_s) == (6000, 15, 4)  # at the back of the queue, the moment it rests
    assert at(rest_s + 0.0035)[:2] == (6000, 0)  # the 15 lots ahead have traded or gone
    assert at(r.dur_s) == (None, 0, 0)


@pytest.mark.parametrize(
    ("rows", "t_arr", "lots", "pol", "mark"),
    [
        (PASSIVE, 3_000_000, 4, NEVER, "passive fill"),
        (LEAN, 1_000_000, 3, CROSS, "lots taken by a cross"),
    ],
)
def test_the_figures_draw_the_order(
    rows: list[Row], t_arr: int, lots: int, pol: Policy, mark: str
) -> None:
    lt = life(rows, t_arr, lots, pol)
    fig = timeline(lt)
    names = [t.name for t in fig.data]
    assert mark in names and "weighted mid" in names and f"{pol.name} order resting" in names
    assert sum(t.type == "heatmap" for t in fig.data) == 2  # bids and asks
    s0, s1 = own_window(lt, lt.rules[0])
    assert tuple(fig.layout.xaxis.range) == (s0, s1) and s0 < 0 < lt.rules[0].dur_s < s1
    steps = ladder(lt)
    assert len(steps.frames) == len(steps.layout.sliders[0].steps) >= 3
    last = steps.frames[-1].layout.annotations[-1].text
    assert "done" in last and f"{lots} lots" in last
    json.loads(fig.to_json()), json.loads(steps.to_json())  # both serialise


def test_fmt_price() -> None:
    assert fmt_price(6837, "ZN") == "106-26.5"
    assert fmt_price(6837.36, "ZN", fine=True) == "106-26.680"
    assert fmt_price(3602, "ZB") == "112-18"
    assert fmt_price(107 * 64 - 0.001, "ZN") == "107-00.0"  # rounds up into the next point


def test_a_random_order_repeats_from_its_code() -> None:
    spec = random_order(3, day="20261102", roots=("ZN", "ZT"))
    assert eval(spec.code(), {"order": order}) == spec
    assert random_order(3, day="20261102", roots=("ZN", "ZT")) == spec


def test_a_day_outside_the_development_days_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifetime, "dev_days", lambda: ["20261102"])
    with pytest.raises(ValueError, match="not a development day"):
        lifetime.trace(order("ZN", "20261211", "10:00:00", "buy", lots=1))


def test_a_notebook_with_outputs_is_refused(tmp_path: Path) -> None:
    cell = {"cell_type": "code", "source": "1 + 1", "metadata": {}}
    clean = tmp_path / "clean.ipynb"
    clean.write_text(json.dumps({"cells": [{**cell, "outputs": [], "execution_count": None}]}))
    ran = tmp_path / "ran.ipynb"
    ran.write_text(json.dumps({"cells": [{**cell, "outputs": [{"text": "2"}]}]}))
    assert not has_outputs(clean) and has_outputs(ran)
    assert not has_outputs(tmp_path / "notes.txt")
