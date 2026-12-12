#!/usr/bin/env python3
"""usage.py - one-screen token and quota report for Codex, Grok, Gemini (agy) and Claude.

Run:  make usage            (or: python3 .claude/skills/ai-fleet/scripts/usage.py [--json])

Reads the local files the CLIs already write and sends nothing itself. One exception: when Grok's
weekly reading is older than 30 minutes it starts the `grok` TUI for about a second, and grok then
contacts its own server to refresh the reading (skip with --no-refresh). Standard library only, so
it runs with any python3 >= 3.9.

| tool   | tokens                                   | 5-hour / weekly limit                          |
|--------|------------------------------------------|------------------------------------------------|
| codex  | ~/.codex/sessions/**/rollout-*.jsonl     | `rate_limits` in the newest token_count event  |
| grok   | ~/.grok/sessions/*/*/usage.json          | weekly %: last "billing: fetched credits config"|
|        |                                          | in ~/.grok/logs/unified.jsonl; the interactive |
|        |                                          | grok writes it on start-up, so a reading older |
|        |                                          | than 30 min is refreshed by starting it briefly|
| gemini | not stored locally (runs are counted)    | only in the Antigravity app (Settings > Models)|
| claude | ~/.claude/projects/**/*.jsonl            | only on claude.ai (Settings > Usage)           |

Token windows are rolling (last 5 hours, last 7 days). Limit windows and reset times are the
provider's own, as last recorded.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import select
import shutil
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
H5, D7 = timedelta(hours=5), timedelta(days=7)


@dataclass
class Tokens:
    total: int = 0
    cached: int = 0
    output: int = 0

    def add(self, total: int, cached: int, output: int) -> None:
        self.total += total
        self.cached += cached
        self.output += output


@dataclass
class Limit:
    name: str  # "5-hour" | "weekly"
    used_percent: float | None = None
    resets_at: datetime | None = None
    as_of: datetime | None = None
    note: str = ""


@dataclass
class Report:
    tool: str
    models: list[str] = field(default_factory=list)
    plan: str = ""
    tokens_5h: Tokens = field(default_factory=Tokens)
    tokens_7d: Tokens = field(default_factory=Tokens)
    runs_5h: int = 0
    runs_7d: int = 0
    limits: list[Limit] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def parse_ts(s: str) -> datetime:
    """ISO-8601 (with Z or offset) to an aware UTC datetime."""
    s = s.strip().replace("Z", "+00:00")
    m = re.match(r"(.*\.\d{6})\d*(.*)$", s)  # trim nanoseconds to microseconds
    if m:
        s = m.group(1) + m.group(2)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _recent(paths: list[Path], since: datetime) -> list[Path]:
    cut = since.timestamp()
    return [p for p in paths if p.is_file() and p.stat().st_mtime >= cut]


# --------------------------------------------------------------------------------------- codex
def codex(now: datetime, root: Path = HOME / ".codex" / "sessions") -> Report:
    r = Report("codex")
    models: Counter[str] = Counter()
    latest: tuple[datetime, dict] | None = None
    for f in _recent(sorted(root.rglob("rollout-*.jsonl")), now - D7 - timedelta(days=1)):
        prev_total = 0
        model = ""
        for ln in f.read_text(errors="replace").splitlines():
            if '"turn_context"' in ln and not model:
                p = json.loads(ln).get("payload", {})
                model = (
                    f"{p.get('model', '?')} ({p.get('effort') or p.get('reasoning_effort') or '-'})"
                )
            if '"token_count"' not in ln:
                continue
            ev = json.loads(ln)
            ts = parse_ts(ev["timestamp"])
            pl = ev.get("payload", {})
            info = pl.get("info") or {}
            tot = info.get("total_token_usage") or {}
            if tot:
                d_total = int(tot.get("total_tokens", 0)) - prev_total
                last = info.get("last_token_usage") or {}
                if d_total > 0:
                    cached = int(last.get("cached_input_tokens", 0))
                    out = int(last.get("output_tokens", 0))
                    for win, bucket in ((H5, r.tokens_5h), (D7, r.tokens_7d)):
                        if ts >= now - win:
                            bucket.add(d_total, cached, out)
                prev_total = int(tot.get("total_tokens", 0))
            if pl.get("rate_limits") and (latest is None or ts > latest[0]):
                latest = (ts, pl["rate_limits"])
        if model and f.stat().st_mtime >= (now - D7).timestamp():
            models[model] += 1
    r.models = [m for m, _ in models.most_common()]
    if latest:
        ts, rl = latest
        r.plan = str(rl.get("plan_type") or "")
        for key, name in (("primary", "5-hour"), ("secondary", "weekly")):
            w = rl.get(key) or {}
            if not w:
                continue
            resets = (
                datetime.fromtimestamp(int(w["resets_at"]), timezone.utc)
                if w.get("resets_at")
                else None
            )
            lim = Limit(name, float(w.get("used_percent", 0.0)), resets, ts)
            if resets and resets <= now:
                lim.note = "window has reset since this reading; usage restarts from 0%"
            r.limits.append(lim)
    else:
        r.notes.append("no Codex session with rate-limit data in the last 8 days")
    return r


# ---------------------------------------------------------------------------------------- grok
def grok(now: datetime, home: Path = HOME / ".grok") -> Report:
    r = Report("grok")
    models: Counter[str] = Counter()
    for f in _recent(
        sorted((home / "sessions").glob("*/*/usage.json")), now - D7 - timedelta(days=1)
    ):
        try:
            u = json.loads(f.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        effort = ""
        summ = f.with_name("summary.json")
        if summ.is_file():
            try:
                effort = json.loads(summ.read_text()).get("reasoning_effort", "")
            except json.JSONDecodeError:
                effort = ""
        ended = [parse_ts(t["endedAt"]) for t in u.get("turns", [])]
        for t, ts in zip(u.get("turns", []), ended):
            for win, bucket in ((H5, r.tokens_5h), (D7, r.tokens_7d)):
                if ts >= now - win:
                    bucket.add(int(t.get("totalTokens", 0)), int(t.get("cachedReadTokens", 0)),
                               int(t.get("outputTokens", 0)))  # fmt: skip
            if ts >= now - D7:
                models[f"{t.get('primaryModelId', '?')} ({effort or '-'})"] += 1
        r.runs_7d += int(any(ts >= now - D7 for ts in ended))
        r.runs_5h += int(any(ts >= now - H5 for ts in ended))
    r.models = [m for m, _ in models.most_common()]
    r.limits.append(Limit("5-hour", note="Grok has no 5-hour window (weekly credit pool only)"))
    r.limits.append(grok_weekly(home / "logs" / "unified.jsonl", now))
    return r


def grok_weekly(log: Path, now: datetime) -> Limit:
    lim = Limit("weekly", note="no reading yet: open `grok` and run /usage once to record it")
    if not log.is_file():
        return lim
    last = ""
    for ln in log.read_text(errors="replace").splitlines():
        if "billing: fetched credits config" in ln:
            last = ln
    if not last:
        return lim
    ev = json.loads(last)
    cfg = ev.get("ctx", {}).get("config", {})
    period = cfg.get("currentPeriod", {})
    lim.used_percent = float(cfg.get("creditUsagePercent", 0.0))
    lim.resets_at = parse_ts(period["end"]) if period.get("end") else None
    lim.as_of = parse_ts(ev["ts"])
    tier = ev.get("ctx", {}).get("subscriptionTier", "")
    lim.note = (
        f"{tier}; refreshed by starting grok briefly when older than 30 min "
        "(use --no-refresh to skip)"
    )
    if lim.resets_at and lim.resets_at <= now:
        lim.note = "week has reset since this reading; usage restarts from 0%"
    return lim


GROK_STALE = timedelta(minutes=30)


def _reaped(pid: int, wait: float) -> bool:
    """Reap ``pid`` if it exits within ``wait`` seconds (never blocks longer)."""
    end = time.time() + wait
    while time.time() < end:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return True
        if done:
            return True
        time.sleep(0.1)
    return False


def refresh_grok(home: Path = HOME / ".grok", wait: float = 20.0) -> bool:
    """Start the interactive grok for a few seconds so it logs a fresh weekly-credit reading.

    The TUI fetches the billing config on start-up; headless runs never do. It is started in a
    pseudo-terminal, sent nothing but Ctrl-C, and killed. Returns True if a new reading appeared.
    """
    import pty
    import signal

    binp = shutil.which("grok") or str(home / "bin" / "grok")
    if not Path(binp).is_file():
        return False
    log = home / "logs" / "unified.jsonl"
    before = log.stat().st_size if log.is_file() else 0
    pid, fd = pty.fork()
    if pid == 0:  # child: become the TUI
        os.environ.setdefault("TERM", "xterm-256color")
        os.execv(binp, [binp])
    found = False
    end = time.time() + wait
    try:
        while time.time() < end and not found:
            r, _, _ = select.select([fd], [], [], 0.5)
            if r:
                try:
                    os.read(fd, 65536)
                except OSError:
                    break
            if log.is_file() and log.stat().st_size > before:
                with log.open(errors="replace") as fh:
                    fh.seek(before)
                    found = "billing: fetched credits config" in fh.read()
    finally:
        # close our end first: on macOS a dying process can wait for unread terminal output
        os.close(fd)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sig)
            if _reaped(pid, 1.5):
                break
    return found


# -------------------------------------------------------------------------------------- gemini
_AGY_LOG = re.compile(r"cli-(\d{8})_(\d{6})\.log$")
_AGY_LABEL = re.compile(r'label="([^"]+)"')


def gemini(now: datetime, home: Path = HOME / ".gemini" / "antigravity-cli") -> Report:
    r = Report("gemini")
    models: Counter[str] = Counter()
    local = datetime.now().astimezone().tzinfo
    last_start: datetime | None = None
    for f in sorted((home / "log").glob("cli-*.log")):
        m = _AGY_LOG.search(f.name)
        if not m:
            continue
        start = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=local)
        if start < now - D7:
            continue
        label, ran = "", False
        for ln in f.read_text(errors="replace").splitlines():
            if "model override" in ln:
                hit = _AGY_LABEL.search(ln)
                label = hit.group(1) if hit else label
            ran = ran or "conversation=" in ln
        if not (label and ran):
            continue  # a CLI start that never ran a conversation (e.g. `agy models`)
        if last_start and (start - last_start).total_seconds() < 10:
            continue  # one agy start writes two log files a second apart
        last_start = start
        models[label] += 1
        r.runs_7d += 1
        r.runs_5h += int(start >= now - H5)
    r.models = [m for m, _ in models.most_common()]
    r.notes.append("tokens are not stored locally by the Antigravity CLI; runs are counted instead")
    note = "only shown in the Antigravity app: Settings > Models (Models & Usage)"
    r.limits += [Limit("5-hour", note=note), Limit("weekly", note=note)]
    return r


# -------------------------------------------------------------------------------------- claude
def claude(now: datetime, root: Path = HOME / ".claude" / "projects") -> Report:
    r = Report("claude")
    models: Counter[str] = Counter()
    seen: set[str] = set()
    for f in _recent(sorted(root.rglob("*.jsonl")), now - D7):
        with f.open(errors="replace") as fh:
            for ln in fh:
                if '"usage"' not in ln or '"assistant"' not in ln:
                    continue
                try:
                    ev = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                msg = ev.get("message") or {}
                u = msg.get("usage")
                key = f"{msg.get('id')}:{ev.get('requestId')}"
                if not u or key in seen or not ev.get("timestamp"):
                    continue
                seen.add(key)
                ts = parse_ts(ev["timestamp"])
                cached = int(u.get("cache_read_input_tokens", 0))
                total = (int(u.get("input_tokens", 0)) + int(u.get("cache_creation_input_tokens", 0))
                         + cached + int(u.get("output_tokens", 0)))  # fmt: skip
                for win, bucket in ((H5, r.tokens_5h), (D7, r.tokens_7d)):
                    if ts >= now - win:
                        bucket.add(total, cached, int(u.get("output_tokens", 0)))
                if ts >= now - D7 and msg.get("model"):
                    models[str(msg["model"])] += 1
    r.models = [m for m, _ in models.most_common() if not m.startswith("<")]
    note = "only shown on claude.ai: Settings > Usage (or the desktop app's usage page)"
    r.limits += [Limit("5-hour", note=note), Limit("weekly", note=note)]
    return r


# -------------------------------------------------------------------------------------- output
def human(n: int) -> str:
    for unit, k in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if n >= k:
            return f"{n / k:.1f}{unit}"
    return str(n)


def until(dt: datetime, now: datetime) -> str:
    s = int((dt - now).total_seconds())
    if s <= 0:
        return "passed"
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    return (f"{d}d {h}h" if d else f"{h}h {rem // 60}m") if s >= 60 else "<1m"


def local(dt: datetime) -> str:
    return dt.astimezone().strftime("%a %m-%d %H:%M")


def render(reports: list[Report], now: datetime) -> str:
    out = [f"AI usage  (now {local(now)} local; token windows are rolling)", ""]
    for r in reports:
        head = f"{r.tool.upper():7s} {', '.join(r.models[:3]) or 'no runs in 7 days'}"
        out.append(head + (f"   [plan: {r.plan}]" if r.plan else ""))
        if r.tokens_7d.total or r.tool != "gemini":
            for lab, t in (("last 5h", r.tokens_5h), ("last 7d", r.tokens_7d)):
                out.append(f"  tokens {lab}: {human(t.total):>7s}  (cached in {human(t.cached)}, "
                           f"out {human(t.output)})")  # fmt: skip
        if r.runs_7d or r.tool in {"gemini", "grok"}:
            out.append(f"  runs   last 5h: {r.runs_5h}   last 7d: {r.runs_7d}")
        for lim in r.limits:
            if lim.used_percent is None:
                out.append(f"  {lim.name:7s} limit: {lim.note}")
                continue
            line = f"  {lim.name:7s} limit: {lim.used_percent:5.1f}% used"
            if lim.resets_at:
                line += f", resets {local(lim.resets_at)} (in {until(lim.resets_at, now)})"
            if lim.as_of:
                line += f"  [as of {local(lim.as_of)}]"
            out.append(line)
            if lim.note:
                out.append(f"                 note: {lim.note}")
        out += [f"  note: {n}" for n in r.notes]
        out.append("")
    return "\n".join(out)


def collect(now: datetime) -> list[Report]:
    reports = []
    for fn in (codex, grok, gemini, claude):
        try:
            reports.append(fn(now))
        except Exception as e:  # noqa: PERF203 - one failing reader must not stop the others
            reports.append(Report(fn.__name__, notes=[f"could not read: {type(e).__name__}: {e}"]))
    return reports


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--no-refresh", action="store_true",
                    help="never start grok to refresh a stale weekly reading")  # fmt: skip
    ap.add_argument("--refresh", action="store_true", help="refresh Grok's weekly reading now")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    week = grok_weekly(HOME / ".grok" / "logs" / "unified.jsonl", now)
    stale = week.as_of is None or now - week.as_of > GROK_STALE
    if a.refresh or (stale and not a.no_refresh):
        print(
            "refreshing Grok's weekly reading (starts grok for a few seconds)...", file=sys.stderr
        )
        refresh_grok()
        now = datetime.now(timezone.utc)
    reports = collect(now)
    if a.json:
        print(json.dumps([asdict(r) for r in reports], default=str, indent=2))
    else:
        print(render(reports, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
