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


def event_cache_dir() -> Path:
    """Folder of the ``ts_event`` side caches (beside the record caches, never mixed with them)."""
    c = cache_dir()
    return c.with_name(c.name + "_ev")


def build_event_cache(day: str, symbols: list[str]) -> None:
    """Cache the matching-engine time (``ts_event``) of every record of each listed symbol, in the
    order of ``load_day``. Checked against the record cache when there is one."""
    folder = event_cache_dir()
    have = {p.name.split("_")[1] for p in folder.glob(f"{day}_*.npy")}
    todo = [s for s in symbols if s not in have]
    if not todo:
        return
    folder.mkdir(parents=True, exist_ok=True)
    for d in _from_store(day, todo).values():
        ev = np.ascontiguousarray(d.recs["ts_event"].astype(np.int64))
        recv = d.recs["ts_recv"].astype(np.int64)
        if int((ev > recv).sum()):
            raise ValueError(f"{day} {d.symbol}: ts_event after ts_recv on some records")
        hit = sorted(cache_dir().glob(f"{day}_{d.symbol}_*.npy"))
        if hit and not np.array_equal(np.load(hit[0])["ts_recv"].astype(np.int64), recv):
            raise ValueError(f"{day} {d.symbol}: record cache and day file disagree")
        tmp = folder / f".{d.day}_{d.symbol}_{os.getpid()}.npy"
        np.save(tmp, ev)
        tmp.rename(folder / f"{d.day}_{d.symbol}_{d.instrument_id}.npy")


def load_event_ts(day: str, symbol: str) -> np.ndarray:
    """``ts_event`` (ns) of every record of ``load_day(day, symbol)``, same order (``sim.run``'s
    exchange clock). Read from the side cache, which is built from the day file on a miss."""
    if not any(event_cache_dir().glob(f"{day}_{symbol}_*.npy")):
        build_event_cache(day, [symbol])
    out: np.ndarray = np.load(min(event_cache_dir().glob(f"{day}_{symbol}_*.npy")))
    return out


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
