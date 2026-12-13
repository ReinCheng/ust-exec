#!/usr/bin/env python3
"""Pre-commit hook: refuse to commit text that looks like an API key, token, password or a local
home-directory path (the repo is public; ``/Users/<name>/`` would publish the Mac user name).

A line that states one of the desk's private parameters is refused as well: the value from
``private/desk_algo.toml`` next to a word that names it (threshold, imbalance, trigger, stop), on a
line that also names B0, the desk or the replay. The check runs only where the private file exists
(the machine that commits); the pattern lives in memory and is never written anywhere.

A notebook is refused while it holds outputs: its figures and tables can show what must stay
private (the desk's parameters on a chart, a home path in a traceback). Clear them first:
``uv run --locked jupyter nbconvert --clear-output --inplace FILE``.

Usage: python3 scripts/scan_secrets.py FILE...   (exit 1 and name the file and line on a hit)
The value itself is never printed. Add `# secret-scan: ignore` at the end of a line that is a
known false positive (for example a pattern inside this file).
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

PATTERNS = [
    re.compile(r"DATABENTO_API_KEY\s*=\s*['\"]?[A-Za-z0-9-]{8,}"),  # secret-scan: ignore
    re.compile(r"\bdb-[A-Za-z0-9]{24,}\b"),  # Databento key format  # secret-scan: ignore
    re.compile(
        r"\b(?:sk-|xai-|AIza)[-_A-Za-z0-9]{20,}\b"
    ),  # OpenAI / xAI / Google  # secret-scan: ignore
    re.compile(  # secret-scan: ignore
        r"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*['\"][A-Za-z0-9_\-/+=]{16,}['\"]"
    ),
]
HOME_PATH = re.compile(r"(?:/Users|/home)/(?!runner/)[A-Za-z0-9._-]+/")  # secret-scan: ignore
DESK_FILE = Path(__file__).resolve().parents[1] / "private" / "desk_algo.toml"
DESK_CONTEXT = re.compile(r"(?i)\bB0\b|\bdesk|\breplay's")
THRESHOLD_WORD = r"(?:imbalance|theta|θ|threshold|trigger)"
SKIP_SUFFIXES = {".ipynb"}  # notebook outputs are large: only the home-path check runs on them


def _number(value: float) -> str:
    """Regex for ``value`` as a standalone number, with or without trailing zeros."""
    return rf"(?<![\w.]){re.escape(f'{value:g}')}0*(?![\w%])(?!\.\d)"


def desk_patterns(
    threshold: float | None = None, stop_ticks: float | None = None
) -> list[re.Pattern[str]]:
    """Patterns that match a desk parameter next to the word that names it.

    With no arguments the values come from the private file; without that file the list is empty.
    """
    if threshold is None and stop_ticks is None:
        try:
            b0 = tomllib.loads(DESK_FILE.read_text())["b0"]
        except OSError, KeyError, ValueError:
            return []
        threshold, stop_ticks = b0.get("imbalance_threshold"), b0.get("stop_ticks")
    out = []
    if isinstance(threshold, int | float):
        v = _number(float(threshold))
        out.append(
            re.compile(
                rf"(?i){THRESHOLD_WORD}[^.|\n]{{0,24}}?{v}|{v}[^.|\n]{{0,3}}?{THRESHOLD_WORD}"
            )
        )
    if isinstance(stop_ticks, int | float):
        v = _number(float(stop_ticks))
        out.append(
            re.compile(rf"(?i)\b(?:stop|adverse)[^.|\n]{{0,30}}?{v}\s*ticks?|stop_ticks\s*=\s*{v}")
        )
    return out


def states_desk_parameter(line: str, pats: list[re.Pattern[str]]) -> bool:
    """True if ``line`` names B0, the desk or the replay and gives one of its private values."""
    return bool(DESK_CONTEXT.search(line)) and any(p.search(line) for p in pats)


def scan(path: Path, desk: list[re.Pattern[str]] | None = None) -> list[int]:
    """Line numbers of ``path`` with a secret pattern, a local home path or a desk parameter."""
    if not path.is_file():
        return []
    try:
        text = path.read_text(errors="strict")
    except UnicodeDecodeError, OSError:
        return []  # binary file: the large-file and private-key hooks cover these
    pats = [HOME_PATH] if path.suffix in SKIP_SUFFIXES else [*PATTERNS, HOME_PATH]
    desk = desk_patterns() if desk is None else desk
    return [
        n
        for n, line in enumerate(text.splitlines(), 1)
        if "secret-scan: ignore" not in line
        and (any(p.search(line) for p in pats) or states_desk_parameter(line, desk))
    ]


def has_outputs(path: Path) -> bool:
    """True if ``path`` is a notebook with a cell that kept its output or its run number."""
    if path.suffix != ".ipynb" or not path.is_file():
        return False
    try:
        cells = json.loads(path.read_text()).get("cells", [])
    except ValueError, OSError:
        return True  # not readable as a notebook: refuse and let a person look
    return any(c.get("outputs") or c.get("execution_count") for c in cells)


def main(argv: list[str]) -> int:
    desk = desk_patterns()
    bad = [(f, n) for f in argv for n in scan(Path(f), desk)]
    for f, n in bad:
        print(f"possible secret, home path or desk parameter: {f}:{n} (value not shown)")
    full = [f for f in argv if has_outputs(Path(f))]
    for f in full:
        print(
            f"notebook with outputs: {f} (clear them: jupyter nbconvert --clear-output --inplace)"
        )
    return 1 if bad or full else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
