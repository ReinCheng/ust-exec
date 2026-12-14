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


def test_registered_read_refuses_used_days(tmp_path: Path) -> None:
    job = ("20261123", "ZN", 50.0, "RK", "final", 2, 1000, True)  # a test day, even registered
    with pytest.raises(ValueError):
        P.one(job)
    with pytest.raises(SystemExit):
        P.prereg(tmp_path, "test")


def test_stop_variants_never_sit_next_to_b1() -> None:
    assert P._is_stop("S2") and P._is_stop("C10S3") and P._is_stop("Sinf")
    assert not P._is_stop("B1") and not P._is_stop("C5") and not P._is_stop("SW1")
    with pytest.raises(ValueError):
        P.ladder(Path("."), "RK", 1800, ["B1", "S2"])
