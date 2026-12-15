"""Exchange-time cache tests using synthetic records only."""

import json
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from ustexec import mbo

DAY = "20000103"
LATE, CLEAN = "ZN.v.0", "ZF.v.0"


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setenv("USTEXEC_CACHE_DIR", str(tmp_path / "mbo"))
    monkeypatch.delenv("USTEXEC_CAP_TS_EVENT", raising=False)
    dtype = [("ts_event", "u8"), ("ts_recv", "u8")]
    data = {
        LATE: mbo.DayRecords(
            DAY, LATE, 1, np.array([(8, 10), (23, 20), (25, 25), (50, 30)], dtype=dtype)
        ),
        CLEAN: mbo.DayRecords(DAY, CLEAN, 2, np.array([(8, 10), (20, 20)], dtype=dtype)),
    }
    source = Mock(side_effect=lambda day, symbols: {s: data[s] for s in symbols})
    monkeypatch.setattr(mbo, "_from_store", source)
    return source


def test_strict_clock_refuses_late_stamps_and_preserves_clean_ones(store: Mock) -> None:
    with pytest.raises(ValueError, match="ts_event after ts_recv"):
        mbo.build_event_cache(DAY, [LATE])
    assert not list(mbo.event_cache_dir().iterdir())
    np.testing.assert_array_equal(mbo.load_event_ts(DAY, CLEAN), [8, 20])
    assert not list(mbo.event_cache_dir().glob("*.json"))


def test_cap_counts_each_symbol_and_cannot_leak_into_strict_loads(
    store: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    strict = mbo.event_cache_dir()
    monkeypatch.setenv("USTEXEC_CAP_TS_EVENT", "1")
    mbo.build_event_cache(DAY, [LATE, CLEAN])
    folder = mbo.event_cache_dir()
    assert folder != strict
    np.testing.assert_array_equal(mbo.load_event_ts(DAY, LATE), [8, 20, 25, 30])
    np.testing.assert_array_equal(mbo.load_event_ts(DAY, CLEAN), [8, 20])
    mbo.build_event_cache(DAY, [CLEAN, LATE])
    store.assert_called_once_with(DAY, [LATE, CLEAN])
    for symbol, iid, total, count in [(LATE, 1, 4, 2), (CLEAN, 2, 2, 0)]:
        assert json.loads((folder / f"{DAY}_{symbol}_{iid}.json").read_text()) == {
            "day": DAY,
            "symbol": symbol,
            "records": total,
            "capped": count,
        }
    monkeypatch.setenv("USTEXEC_CAP_TS_EVENT", "0")
    with pytest.raises(ValueError, match="ts_event after ts_recv"):
        mbo.load_event_ts(DAY, LATE)


def test_capped_cache_needs_its_counts_and_matching_receive_times(
    store: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("USTEXEC_CAP_TS_EVENT", "1")
    folder = mbo.event_cache_dir()
    folder.mkdir()
    np.save(folder / f"{DAY}_{LATE}_1.npy", [999])
    np.testing.assert_array_equal(mbo.load_event_ts(DAY, LATE), [8, 20, 25, 30])
    assert (folder / f"{DAY}_{LATE}_1.json").is_file()

    mbo.cache_dir().mkdir()
    np.save(mbo.cache_dir() / f"{DAY}_{CLEAN}_2.npy", np.array([(9,)], dtype=[("ts_recv", "u8")]))
    with pytest.raises(ValueError, match="record cache and day file disagree"):
        mbo.build_event_cache(DAY, [CLEAN])
    assert not list(folder.glob(f"{DAY}_{CLEAN}_*"))
