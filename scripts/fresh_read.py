"""One registered fresh read per study and arrival mode, independent of the output path."""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Literal

import fresh_status

from ustexec.mbo import cap_ts_event


def read_options(args: list[str]) -> tuple[str, bool]:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("arrivals", nargs="?", default="time")
    parser.add_argument(
        "--override-reread", action="store_true", help="allow and log a repeat fresh read"
    )
    options = parser.parse_args(args)
    return options.arrivals, options.override_reread


def check_dev_days(days: list[str]) -> None:
    """The dev shortcut must not admit test or fresh sessions via an edited dev_days.txt."""
    if not days or any(
        len(day) != 8 or not day.isdigit() or not "20261029" <= day <= "20261121" for day in days
    ):
        raise SystemExit("dev requires the development days of research/PLAN.md section 3")


def claim_read(
    repo: Path,
    registration: Literal["strategy", "time_left"],
    arrivals: str,
    days: list[str],
    output: Path,
    *,
    override_reread: bool = False,
) -> None:
    """Validate the entire list, then reserve the read before any sampling or replay.

    The marker survives a failed attempt. An override only bypasses that marker.
    """
    print(fresh_status.HOLIDAY_NOTE, file=sys.stderr)
    selected = set(days)
    calendar = set(fresh_status.registered_sessions())
    if holidays := selected & fresh_status.holiday_sessions():
        raise SystemExit(f"holiday sessions must be reported separately: {sorted(holidays)}")
    if look := selected.intersection(fresh_status.LOOK_DAYS):
        raise SystemExit(f"look days are not part of the registered read: {sorted(look)}")
    if extra := selected - calendar:
        raise SystemExit(f"unregistered sessions: {sorted(extra)}")
    if len(days) != len(selected):
        raise SystemExit("duplicate sessions in the registered list")
    if len(selected) < 10:
        raise SystemExit("a registered read requires at least 10 sessions")
    if selected < calendar:
        print(
            f"Short window ({len(selected)} of {len(calendar)} sessions). "
            "The registration requires prior owner approval and a written day list.",
            file=sys.stderr,
        )

    marker = repo / "runs" / "registered_reads" / f"{registration}_{arrivals}.jsonl"
    marker.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "started_utc": dt.datetime.now(dt.UTC).isoformat(),
        "registration": registration,
        "arrivals": arrivals,
        "days": days,
        "output": str(output.resolve()),
        "cap_ts_event": cap_ts_event(),
        "override_reread": override_reread,
    }
    try:
        # Exclusive creation keeps two ordinary launches from both claiming the first read.
        with marker.open("a" if override_reread else "x") as log:
            log.write(json.dumps(entry) + "\n")
    except FileExistsError:
        raise SystemExit(f"read already claimed in {marker}. A repeat requires --override-reread")
    if override_reread:
        print(f"WARNING: --override-reread logged in {marker}", file=sys.stderr)
