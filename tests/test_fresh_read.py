"""Exercise both fresh runners with temporary lists and markers, stopping before replay."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fresh_status
import playbook
import time_left

DAYS = [
    "20261215",
    "20261216",
    "20261217",
    "20261218",
    "20261221",
    "20261222",
    "20261223",
    "20270104",
    "20270105",
    "20270106",
    "20270107",
    "20270108",
    "20270111",
    "20270112",
    "20270113",
    "20270114",
    "20270115",
]


@pytest.fixture
def listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for runner in (playbook, time_left):
        monkeypatch.setattr(runner, "REPO", tmp_path)
        monkeypatch.setattr(runner, "replay", Mock())
        monkeypatch.setattr(runner, "dev_days", lambda: ["20261029"])
    registration = tmp_path / playbook.PREREG_FILE
    registration.parent.mkdir()
    registration.write_text("registered")
    path = tmp_path / "runs" / "fresh_days.txt"
    path.parent.mkdir()
    path.write_text("\n".join(DAYS))
    return path


def test_amended_calendar() -> None:
    assert fresh_status.registered_sessions() == DAYS


def test_status_reports_pulled_holidays_apart(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(fresh_status, "mbo_days", lambda: [DAYS[0], "20261224", "20261229"])
    monkeypatch.setattr(fresh_status, "paid_files", list)
    assert fresh_status.main() == 0
    lines = capsys.readouterr().out.splitlines()
    assert "in: 20261215" in lines
    assert "holiday dates in the folder: 20261224 20261229" in lines


@pytest.mark.parametrize(
    ("days", "message"),
    [
        ([], "at least 10"),
        (DAYS[:9], "at least 10"),
        (DAYS[:9] + DAYS[:1], "duplicate"),
        (DAYS + DAYS[:1], "duplicate"),
        (["20261214"], "look days"),
        (DAYS + ["20261214"], "look days"),
        (DAYS + ["20261224"], "holiday"),
        (DAYS + ["20261229"], "holiday"),
        (DAYS + ["20270101"], "holiday"),
        (DAYS + ["20261211"], "unregistered"),
        (DAYS + ["20261219"], "unregistered"),
        (DAYS + ["20270118"], "unregistered"),
        (DAYS + ["2027-01-04"], "unregistered"),
    ],
)
def test_both_runners_refuse_bad_lists_even_with_override(
    listed: Path, days: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    listed.write_text("\n".join(days))
    with pytest.raises(SystemExit, match=message):
        playbook.prereg(listed.parent / "out", "fresh", "move", override_reread=True)
    with pytest.raises(SystemExit, match=message):
        time_left.prereg_run(
            listed.with_suffix(".parquet"), str(listed), "move", override_reread=True
        )
    assert not (listed.parent / "registered_reads").exists()
    playbook.replay.assert_not_called()
    time_left.replay.assert_not_called()
    if message == "holiday":
        assert "report them separately" in capsys.readouterr().err


@pytest.mark.parametrize("n", [10, 17])
def test_once_per_registration_and_arrival_mode_even_if_output_changes(
    listed: Path, n: int, capsys: pytest.CaptureFixture[str]
) -> None:
    listed.write_text("\n".join(DAYS[:n]))
    runs = listed.parent
    for mode in ("time", "move", "move10"):
        args = [] if mode == "time" else [mode]
        for registration, runner, command, source in (
            ("strategy", playbook, "prereg", "fresh"),
            ("time_left", time_left, "prereg-run", str(listed)),
        ):
            output = runs / f"{registration}_{mode}"
            assert runner.main([command, str(output), source, *args]) == 0
            repeat = [command, str(output) + "_again", source, *args]
            with pytest.raises(SystemExit, match="--override-reread"):
                runner.main(repeat)
            assert runner.main([*repeat, "--override-reread"]) == 0
            log = runs / "registered_reads" / f"{registration}_{mode}.jsonl"
            first, override = map(json.loads, log.read_text().splitlines())
            assert first["days"] == override["days"] == DAYS[:n]
            assert first["override_reread"] is False
            assert override["override_reread"] is True
            assert override["started_utc"].endswith("+00:00")
            assert override["output"] == str(output.resolve()) + "_again"
    assert playbook.replay.call_count == 6 * len(playbook.PREREG_CELLS)
    assert time_left.replay.call_count == 6
    notes = capsys.readouterr().err
    assert notes.count("--override-reread logged") == 6
    assert ("prior owner approval" in notes) == (n < len(DAYS))


def test_failed_replay_consumes_read_and_a_different_list_cannot_reset_it(listed: Path) -> None:
    time_left.replay.side_effect = RuntimeError("interrupted")
    with pytest.raises(RuntimeError, match="interrupted"):
        time_left.prereg_run(listed.parent / "out.parquet", str(listed))
    listed.write_text("\n".join(DAYS[:10]))
    with pytest.raises(SystemExit, match="already claimed"):
        time_left.prereg_run(listed.parent / "other.parquet", str(listed))
    time_left.replay.assert_called_once()


def test_time_left_does_not_reuse_parts_from_a_different_read(listed: Path) -> None:
    out = listed.parent / "out.parquet"
    parts = out.with_suffix(".parts")
    parts.mkdir()
    (parts / "20261215_ZN.parquet").touch()
    with pytest.raises(SystemExit, match="unused output"):
        time_left.prereg_run(out, str(listed), "move")
    assert not (listed.parent / "registered_reads").exists()
    time_left.replay.assert_not_called()


def test_look_and_dev_are_separate_from_fresh_reads(listed: Path) -> None:
    out = listed.parent / "out"
    playbook.prereg(out, "dev")
    time_left.prereg_run(out, "dev")
    assert time_left.main(["look", str(out), "move"]) == 0
    time_left.replay.assert_called_with(out, grid=5, days=["20261214"], arr="move")
    assert not (listed.parent / "registered_reads").exists()


def test_dev_file_cannot_bypass_registration(listed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for runner in (playbook, time_left):
        monkeypatch.setattr(runner, "dev_days", lambda: DAYS)
    with pytest.raises(SystemExit, match="development days"):
        playbook.prereg(listed.parent / "out", "dev")
    with pytest.raises(SystemExit, match="development days"):
        time_left.prereg_run(listed.parent / "out", "dev")
