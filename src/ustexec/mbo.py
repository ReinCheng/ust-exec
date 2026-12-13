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


CACHE_FIELDS = ("ts_recv", "order_id", "price", "size", "flags", "action", "side")


def cache_dir() -> Path:
    """Folder of per-symbol day caches (derived from the read-only day files; git-ignored)."""
    env = os.environ.get("USTEXEC_CACHE_DIR")
    return Path(env).expanduser() if env else (REPO / "runs" / "cache" / "mbo")


def _from_store(day: str, symbols: list[str]) -> dict[str, DayRecords]:
    store = db.DBNStore.from_file(config_path("mbo") / f"{day}.dbn.zst")
    arr = store.to_ndarray()
    out = {}
    for symbol in symbols:
        maps = store.metadata.mappings.get(symbol)
        if not maps:
            raise KeyError(f"{symbol} not in {day}")
        iid = int(maps[0]["symbol"])
        recs = arr[arr["instrument_id"] == iid]
        out[symbol] = DayRecords(
            day=day, symbol=symbol, instrument_id=iid, recs=np.ascontiguousarray(recs)
        )
    return out


def _write_cache(d: DayRecords) -> None:
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    slim = np.empty(len(d.recs), dtype=[(n, d.recs.dtype[n]) for n in CACHE_FIELDS])
    for n in CACHE_FIELDS:
        slim[n] = d.recs[n]
    tmp = folder / f".{d.day}_{d.symbol}_{os.getpid()}.npy"
    np.save(tmp, slim)
    tmp.rename(
        folder / f"{d.day}_{d.symbol}_{d.instrument_id}.npy"
    )  # atomic: readers never see half a file


def build_cache(day: str, symbols: list[str]) -> None:
    """Decode one day file once and cache every listed symbol that is in it."""
    have = {p.name.split("_")[1] for p in cache_dir().glob(f"{day}_*.npy")}
    todo = [s for s in symbols if s not in have]
    if todo:
        for d in _from_store(day, todo).values():
            _write_cache(d)


def load_day(day: str, symbol: str) -> DayRecords:
    """All MBO records of one continuous symbol (for example ``ZN.v.0``) for one file day.

    Reads a per-symbol cache when there is one (only the fields in CACHE_FIELDS, same order and
    values as the day file), and writes it on a miss.
    """
    hit = sorted(cache_dir().glob(f"{day}_{symbol}_*.npy"))
    if hit:
        iid = int(hit[0].stem.rsplit("_", 1)[1])
        return DayRecords(day=day, symbol=symbol, instrument_id=iid, recs=np.load(hit[0]))
    d = _from_store(day, [symbol])[symbol]
    _write_cache(d)
    return d
