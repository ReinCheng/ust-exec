"""Which of the 17 registered fresh sessions are in the data folder, and did every pull cost $0.

Read-only. The sessions are those of `research/PREREG_STRATEGY_2026-12-14.md` and
`research/PREREG_TIME_LEFT_2026-12-13.md`: every full session from 2026-12-15 to 2027-01-15
without 2026-12-24 to 2027-01-01 (2026-12-14 became a look day in Amendment 1). The cost check reads the manifest that ust-alpha's download
script writes beside the data (one line per file, with the cost quoted just before the request).

    uv run --locked python scripts/fresh_status.py

Exit code 0 when no pulled file cost money, 1 otherwise. It never runs a replay: the registered
read is started by hand once all 17 sessions are in (`runs/fresh_days.txt`, then
`playbook.py prereg ... fresh`).
"""

from __future__ import annotations

import datetime as dt
import json
import sys

from ustexec.mbo import config_path, data_root, mbo_days

FIRST, LAST = dt.date(2026, 12, 15), dt.date(2027, 1, 15)
GAP = (dt.date(2026, 12, 24), dt.date(2027, 1, 1))  # left out by the registrations
LAST_USED_DAY = "20261211"
LOOK_DAYS = ("20261214",)
HOLIDAY_NOTE = (
    f"Holiday sessions {GAP[0]} through {GAP[1]} are excluded. If pulled, report them separately."
)


def registered_sessions() -> list[str]:
    out = []
    d = FIRST
    while d <= LAST:
        if d.weekday() < 5 and not GAP[0] <= d <= GAP[1]:
            out.append(d.strftime("%Y%m%d"))
        d += dt.timedelta(days=1)
    return out


def holiday_sessions() -> set[str]:
    return {
        (GAP[0] + dt.timedelta(days=i)).strftime("%Y%m%d")
        for i in range((GAP[1] - GAP[0]).days + 1)
    }


def paid_files() -> list[str]:
    """Manifest lines for MBO files after the last used day whose quoted cost was not zero."""
    manifest = data_root() / "databento" / "manifest.jsonl"
    mbo_rel = str(config_path("mbo").relative_to(data_root() / "databento"))
    bad = []
    for line in manifest.read_text().splitlines():
        rec = json.loads(line)
        rel = str(rec.get("relpath", ""))
        fresh = rel.startswith(mbo_rel) and rel.split("/")[-1][:8] > LAST_USED_DAY
        if fresh and float(rec.get("quoted_cost_usd", 0.0)) != 0.0:
            bad.append(f"{rel} quoted {rec.get('quoted_cost_usd')}")
    return bad


def main() -> int:
    sessions = registered_sessions()
    have = set(mbo_days())
    today = dt.datetime.now(dt.UTC).strftime("%Y%m%d")
    got = [s for s in sessions if s in have]
    missing_past = [s for s in sessions if s not in have and s < today]
    print(f"registered sessions: {len(sessions)}; in the folder: {len(got)}")
    print("in:", " ".join(got) or "-")
    print("past but missing:", " ".join(missing_past) or "-")
    oldest_free = (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=32)).strftime("%Y%m%d")
    at_risk = [s for s in missing_past if s <= oldest_free]
    if at_risk:
        print("OUT OF THE FREE WINDOW (would cost money, not pulled):", " ".join(at_risk))
    bad = paid_files()
    print("pulled files that cost money:", "; ".join(bad) or "none")
    print("look day 2026-12-14 (not registered):", "in" if "20261214" in have else "not yet")
    print(HOLIDAY_NOTE)
    if pulled := have & holiday_sessions():
        print("holiday dates in the folder:", " ".join(sorted(pulled)))
    if len(got) == len(sessions):
        print("ALL 17 SESSIONS IN: ready for the registered reads (start them by hand).")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
