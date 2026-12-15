"""The statistics of scripts/playbook.py, and what its registered read refuses."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import playbook as P


def _series(values: dict[str, list[float]]) -> pd.Series:
    rows = [(day, i, v) for day, vs in values.items() for i, v in enumerate(vs)]
    idx = pd.MultiIndex.from_tuples([(d, i) for d, i, _ in rows], names=["day", "n"])
    return pd.Series([v for _, _, v in rows], index=idx)


def test_boot_is_centred_on_the_order_mean_when_days_differ_in_size() -> None:
    # day a: 1 order at 10; day b: 9 orders at 0. Mean over orders 1.0, mean of day means 5.0.
    s = _series({"a": [10.0], "b": [0.0] * 9})
    lo, hi = P.boot(s)
    assert lo <= s.mean() <= hi
    assert hi <= 10.0 and lo >= 0.0
    # equal days: every draw's mean is a mean of day means
    t = _series({"a": [1.0, 1.0], "b": [3.0, 3.0]})
    lo, hi = P.boot(t)
    assert (lo, hi) == (1.0, 3.0) or lo < 2.0 < hi


def test_worst5_takes_exactly_five_percent() -> None:
    v = pd.Series([0.0] * 90 + [1.0] * 10)  # ties at the cut
    assert P.worst5(v) == 1.0  # 5 orders, all at 1.0
    w = pd.Series(np.arange(100, dtype=float))
    assert P.worst5(w) == pytest.approx(np.mean([95, 96, 97, 98, 99]))


def test_sign_p_is_exact_and_one_sided() -> None:
    all_neg = _series({f"d{i}": [-1.0] for i in range(10)})
    assert P.sign_p(all_neg) == pytest.approx(1 / 2**10)
    mixed = _series({"a": [-1.0], "b": [1.0]})
    assert P.sign_p(mixed) == pytest.approx(0.75)  # sums -2, 0, 0, 2: three of four <= 0
    with pytest.raises(ValueError):
        P.sign_p(_series({f"d{i}": [0.0] for i in range(21)}))


def test_registered_read_refuses_used_days(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(P, "dev_days", lambda: ["20261029"])
    job = ("20261123", "ZN", 50.0, "RK", "final", 2, 1000, True, "time", 0.0)
    with pytest.raises(ValueError, match="development days"):
        P.one(job)
    with pytest.raises(SystemExit):
        P.prereg(tmp_path, "test")


def test_stop_variants_never_sit_next_to_b1() -> None:
    assert P._is_stop("S2") and P._is_stop("C10S3") and P._is_stop("Sinf")
    assert not P._is_stop("B1") and not P._is_stop("C5") and not P._is_stop("SW1")
    with pytest.raises(ValueError):
        P.ladder(Path("."), "RK", 1800, ["B1", "S2"])


def test_trade_ticks_are_stamped_at_the_end_of_their_exchange_event() -> None:
    import ticks

    from ustexec.sim import F_LAST

    # event 1: trade record at 100, its last record at 105; event 2: one record, trade, at 200
    ts = np.array([100, 100, 105, 150, 200], dtype=np.int64)
    action = np.array([b"T", b"F", b"C", b"A", b"T"])
    flags = np.array([0, 0, F_LAST, F_LAST, F_LAST], dtype=np.uint8)
    end, mid = ticks.trade_ticks(ts, action, flags)
    assert end.tolist() == [105, 200]
    assert mid.tolist() == [100, 200]


def test_tick_arrivals_keep_each_tick_once_as_pairs_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ticks

    t = np.array([1_000, 2_000, 3_000], dtype=np.int64)
    monkeypatch.setattr(ticks, "load", lambda day, root, kind: t)
    arr = ticks.arrivals_on_ticks("20261104", "ZN", "trade", 1.0, [7])
    assert arr == [(x + 1, side, 7) for x in t.tolist() for side in (True, False)]
    assert ticks.arrivals_on_ticks("20261104", "ZN", "trade", 0.0, [7]) == []
    # several sizes: per instant, per size, buy then sell (the layout of the clock arrivals)
    two = ticks.arrivals_on_ticks("20261104", "ZN", "move", 1.0, [3, 5])
    assert two[:4] == [(1_001, True, 3), (1_001, False, 3), (1_001, True, 5), (1_001, False, 5)]
    # the delayed mode stays within 10 s of a tick and is reproducible
    a1 = ticks.arrivals_on_ticks("20261104", "ZN", "trade10", 1.0, [7])
    assert a1 == ticks.arrivals_on_ticks("20261104", "ZN", "trade10", 1.0, [7])
    assert all(1 <= x - 1_000 < 10_000_002_001 for x, _, _ in a1)
    with pytest.raises(ValueError, match="tick mode"):
        ticks.arrivals_on_ticks("20261104", "ZN", "volume", 1.0, [7])


def test_registered_reads_take_only_the_clock_or_the_registered_tick_mode() -> None:
    with pytest.raises(ValueError, match="clock or on move"):
        P.one(("20261214", "ZN", 1.0, "RK", "final", 2, 1000, True, "trade", 0.1))
    with pytest.raises(SystemExit, match="time, move or move10"):
        P.prereg(Path("runs/never"), "fresh", "trade")


def test_a_look_day_is_never_part_of_a_registered_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = tmp_path / "runs" / "fresh_days.txt"
    listed.parent.mkdir()
    listed.write_text("20261214\n20261215\n")
    (tmp_path / P.PREREG_FILE).parent.mkdir(parents=True)
    (tmp_path / P.PREREG_FILE).write_text("registered")
    monkeypatch.setattr(P, "REPO", tmp_path)
    with pytest.raises(SystemExit, match="look days"):
        P.prereg(tmp_path / "out", "fresh", "move")


def test_weighted_sign_flip_matches_the_order_weighted_mean() -> None:
    # equal days: identical to the day-mean test
    s = _series({"a": [-1.0, -1.0], "b": [-2.0, 0.0], "c": [0.5, -0.5]})
    assert P.sign_p_weighted(s) == P.sign_p(s)
    # unequal days: a big negative day dominates the order-weighted mean but not the day mean
    t = _series({"a": [-1.0] * 9, "b": [2.0], "c": [1.0]})
    assert t.mean() < 0
    assert P.sign_p_weighted(t) < P.sign_p(t)


@pytest.mark.parametrize(
    ("arr", "expected"), [("move", 0.5), ("move10", 0.5), ("time", 0.875), (None, 0.875)]
)
def test_verdict_and_registration_use_the_same_sign_test(
    arr: str | None,
    expected: float,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The busy day outweighs both quiet days together only when flipping sums.
    diffs = _series({"a": [-1.0] * 9, "b": [2.0], "c": [1.0]})
    rows = [
        ("ZN", day, i, True, f"{rule}@1800", 0.2 + diff, 1.0)
        for (day, i), x in diffs.items()
        for rule, diff in (("B0", 0.0), ("B1", 0.0), ("B2", x), ("B2v", x))
    ]
    data = pd.DataFrame(rows, columns=[*P.KEY, "rule", "cost_ticks", "dur_s"])
    if arr is not None:
        data["arr"] = arr
    data.to_parquet(tmp_path / "final_RK_50k.parquet")
    monkeypatch.setattr(P, "dev_days", list)
    assert P.main(["verdict", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    line = next(s for s in output.splitlines() if s.strip().startswith("1800s "))
    assert line.count(f"{expected:.5f}") == 2  # B2 - B0 and the half-cost gap
    assert f"p {expected:.5f}, Holm" in output  # registered B2v - B0
