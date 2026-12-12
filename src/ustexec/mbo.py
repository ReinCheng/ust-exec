"""Read Databento MBO day files (read-only, outside the repo) for one continuous symbol."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

import databento as db
import numpy as np

REPO = Path(__file__).resolve().parents[2]


def data_root() -> Path:
    env = os.environ.get("USTEXEC_DATA_ROOT")
    return Path(env).expanduser() if env else (REPO.parent / "ust-alpha" / "data")


def config_path(key: str) -> Path:
    cfg = tomllib.loads((REPO / "configs" / "data.toml").read_text())
    return data_root() / str(cfg["paths"][key])


def mbo_days() -> list[str]:
    """Available MBO days as YYYYMMDD strings, sorted."""
    return sorted(p.name.split(".")[0] for p in config_path("mbo").glob("*.dbn.zst"))


@dataclass(frozen=True, slots=True)
class DayRecords:
    day: str
    symbol: str
    instrument_id: int
    recs: np.ndarray  # structured array, Databento MBO fields, in feed order


def load_day(day: str, symbol: str) -> DayRecords:
    """All MBO records of one continuous symbol (for example ``ZN.v.0``) for one file day."""
    store = db.DBNStore.from_file(config_path("mbo") / f"{day}.dbn.zst")
    maps = store.metadata.mappings.get(symbol)
    if not maps:
        raise KeyError(f"{symbol} not in {day}")
    iid = int(maps[0]["symbol"])
    arr = store.to_ndarray()
    recs = arr[arr["instrument_id"] == iid]
    return DayRecords(day=day, symbol=symbol, instrument_id=iid, recs=np.ascontiguousarray(recs))
