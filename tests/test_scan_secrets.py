"""The pre-commit scanner refuses a line that states a desk parameter (made-up values here)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from scan_secrets import desk_patterns, scan, states_desk_parameter

PATS = desk_patterns(threshold=0.77, stop_ticks=3.0)


def test_a_line_that_gives_the_desk_threshold_is_refused() -> None:
    assert states_desk_parameter("In the B0 tail (imbalance >= 0.77: 0.9 ZN)", PATS)
    assert states_desk_parameter("the replay's 0.770 threshold", PATS)
    assert states_desk_parameter("B0 sweeps at an adverse move of 3 ticks", PATS)
    assert states_desk_parameter("desk rule: stop_ticks = 3", PATS)


def test_other_numbers_and_other_lines_pass() -> None:
    assert not states_desk_parameter("In the B0 tail (imbalance >= 0.95: 0.77 of moves)", PATS)
    assert not states_desk_parameter("| imbalance >= 0.77 | 0.91 | 0.16 |", PATS)  # a grid row
    assert not states_desk_parameter("B0 costs 0.77 mbp; the threshold is private", PATS)
    assert not states_desk_parameter("B0 saves 3 ticks in 1000", PATS)
    assert not states_desk_parameter("B0 crosses when imbalance >= 0.775", PATS)


def test_scan_reports_the_line_and_honours_the_ignore_mark(tmp_path: Path) -> None:
    f = tmp_path / "note.md"
    f.write_text(
        "B0 is the desk's rule.\n"
        "B0 crosses at imbalance 0.77.\n"
        "B0 crosses at imbalance 0.77.  # secret-scan: ignore\n"
    )
    assert scan(f, PATS) == [2]
    assert scan(f, []) == []
