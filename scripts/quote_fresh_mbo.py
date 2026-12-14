"""Free Databento quotes for the fresh order-book (MBO) sessions the registered tests need.

Metadata calls only (`get_dataset_range`, `get_cost`, `get_billable_size`, `get_record_count`):
nothing is downloaded and no credit is spent. The symbol set is the one already held (eight
Treasury roots, front and second contract, as in ust-alpha's wave D). Three sets of UTC days:
`fresh` (2026-12-12 to today), `edge` (28 to 37 days back: where the plan's free depth window
ends and what a missed day would cost) and `recent` (five held sessions, for the size of a
session).

The key is never printed or written. Run it in ust-alpha's environment, which loads the key from
outside both repos (`ustalpha.data.databento_ingest.load_key`); elsewhere the databento client
reads `DATABENTO_API_KEY` from the environment:

    cd ../ust-alpha && uv run --locked python ../ust-exec/scripts/quote_fresh_mbo.py OUT.csv
"""

from __future__ import annotations

import csv
import datetime as dt
import importlib
import sys
from pathlib import Path
from typing import Any

import databento as db

DATASET = "GLBX.MDP3"
UST = ("ZT", "Z3N", "ZF", "ZN", "TN", "TWE", "ZB", "UB")
FRONT2 = [f"{r}.v.{i}" for r in UST for i in (0, 1)]
FIRST_FRESH = dt.date(2026, 12, 12)  # the first UTC day after the last session any study has read


def _key() -> str:
    try:
        ingest = importlib.import_module("ustalpha.data.databento_ingest")
    except ImportError:
        return ""
    key: str = ingest.load_key()
    return key


def _rows(
    client: db.Historical, key: str, label: str, days: list[dt.date], cap: str
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for d in days:
        start = d.isoformat()
        end = min((d + dt.timedelta(days=1)).isoformat(), cap)
        if end <= start:
            continue
        kw: dict[str, Any] = {"dataset": DATASET, "symbols": FRONT2, "stype_in": "continuous", "schema": "mbo",
              "start": start, "end": end}  # fmt: skip
        row: dict[str, object] = {"set": label, "start": start, "end": end, "weekday": d.strftime("%a"),
                                  "cost_usd": "", "billable_gb": "", "records": "", "error": ""}  # fmt: skip
        try:
            row["cost_usd"] = round(float(client.metadata.get_cost(**kw)), 2)
            row["billable_gb"] = round(client.metadata.get_billable_size(**kw) / 1e9, 3)
            row["records"] = client.metadata.get_record_count(**kw)
        except Exception as e:  # noqa: BLE001  (report the failure and go on)
            msg = str(e).replace(key, "<key>") if key else str(e)
            row["error"] = f"{type(e).__name__}: {msg[:200]}"
        rows.append(row)
        print(
            f"{label:6s} {start} {row['weekday']} ${row['cost_usd']!s:>8} {row['billable_gb']!s:>7} GB {row['error']}"
        )
    return rows


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0 if argv and argv[0] in {"-h", "--help"} else 2
    key = _key()
    client = db.Historical(key) if key else db.Historical()
    rng = client.metadata.get_dataset_range(dataset=DATASET)
    cap = str(rng.get("end", ""))[:19] or dt.datetime.now(dt.UTC).date().isoformat()
    print("dataset end:", cap)
    today = dt.datetime.now(dt.UTC).date()
    fresh = [FIRST_FRESH + dt.timedelta(days=i) for i in range((today - FIRST_FRESH).days + 1)]
    edge = [today - dt.timedelta(days=n) for n in range(37, 27, -1)]
    recent = [today - dt.timedelta(days=n) for n in range(7, 2, -1)]
    rows = _rows(client, key, "fresh", fresh, cap) + _rows(client, key, "edge", edge, cap)
    rows += _rows(client, key, "recent", recent, cap)
    out = Path(argv[0])
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("written", out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
