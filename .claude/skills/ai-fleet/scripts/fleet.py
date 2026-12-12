#!/usr/bin/env python3
"""fleet.py - drive Codex CLI, Grok Build CLI and Antigravity (agy) headless from Claude.

Claude is the orchestrator; these are workers. Every run is saved under
<project>/runs/<stamp>_<tag>/<agent>.md (final answer) and <agent>.log (stderr/stdout).

Examples
  fleet.py --agent grok --tag lit-ofi --prompt "Find papers on ..."
  fleet.py --all --tag review --prompt-file brief.md --context src/signal.py
  fleet.py --agent codex --mode edit --tag impl-ofi --prompt-file brief.md
  echo "question" | fleet.py --agent agy --agent grok

Modes
  read  (default) analysis / research / review. No file edits.
        codex: -s read-only | grok: --permission-mode plan --allow Fetch --deny Read(.env*) | agy: --mode plan --sandbox
  edit  bounded implementation inside --cwd. Inspect `git diff` afterwards.
        codex: -s workspace-write | grok: --permission-mode acceptEdits | agy: --mode accept-edits
Dangerous bypass flags are never used.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

BIN_CANDIDATES = {
    "codex": ["codex", "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"],
    "grok": ["grok", str(Path.home() / ".grok/bin/grok")],
    "agy": ["agy", "/Applications/Gemini.app/Contents/Helpers/agy"],
}
AGENTS = list(BIN_CANDIDATES)

# Model floor policy (user requirement, 2026-11-27). Fail closed: never fall back to a weaker model.
#   codex: GPT-6.2-Sol, effort >= high       grok: grok-4.7, effort >= high
#   agy:   Gemini 4 Neon High or better (offered on the user's Google AI Pro sign-in since 2026-11-28)
DEFAULT_MODEL = {"codex": "gpt-6.2-sol", "grok": "grok-4.7", "agy": "gemini-4-neon-high"}
DEFAULT_EFFORT = {
    "codex": "xhigh",
    "grok": "high",
    "agy": None,
}  # agy effort is part of the model id
ALLOWED_MODELS = {
    "codex": {"gpt-6.2-sol"},
    "grok": {"grok-4.7"},
    # claude-opus-5-5-high: owner approved 2026-12-01 (Antigravity Claude pool, separate quota)
    "agy": {"gemini-4-neon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"},
}
EFFORT_FLOOR = ["high", "xhigh", "max", "ultra"]
# --preset research: the highest effort each CLI accepts (probed 2026-11-30). The user requires it
# for every signal study. Codex "ultra" adds automatic sub-delegation; "max" is its deepest single
# reasoning level. Grok tops out at xhigh. Gemini's effort is the model id.
PRESETS = {
    "research": {
        "effort": {"codex": "max", "grok": "xhigh", "agy": None},
        "model": {"agy": "gemini-4-neon-high"},  # owner 2026-12-02: Antigravity on Neon High
    }
}


def check_policy(agent: str, model: str, effort: str | None) -> str | None:
    """Return an error string if the model/effort violates the floor policy."""
    if os.environ.get("FLEET_ALLOW_ANY_MODEL") == "1":
        return None
    if model not in ALLOWED_MODELS[agent]:
        return (
            f"model '{model}' is below the policy floor; allowed: {sorted(ALLOWED_MODELS[agent])}"
        )
    if effort and effort not in EFFORT_FLOOR:
        return f"effort '{effort}' is below the policy floor (high or above)"
    return None


def agy_has_model(binp: str, model: str) -> bool:
    try:
        out = subprocess.run(
            [binp, "models"], capture_output=True, text=True, timeout=60, env=worker_env()
        ).stdout
    except Exception:
        return False
    return any(line.split("\t")[0].strip() == model for line in out.splitlines())


PROJECT_ROOT = Path(__file__).resolve().parents[4]  # .claude/skills/ai-fleet/scripts/fleet.py


def find_bin(agent: str) -> str | None:
    env = os.environ.get(f"FLEET_{agent.upper()}_BIN")
    if env and Path(env).exists():
        return env
    for c in BIN_CANDIDATES[agent]:
        p = shutil.which(c) if "/" not in c else (c if Path(c).exists() else None)
        if p:
            return p
    return None


SECRET_GLOBS = (".env", "**/.env", ".env.*", "**/.env.*")
# environment variables never passed to a worker (workers authenticate from their own config files)
SECRET_ENV = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|SESSION|COOKIE|AUTH", re.IGNORECASE)


def worker_env() -> dict:
    """The parent environment minus anything that looks like a secret."""
    return {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}


def secret_files(cwd: Path) -> list[str]:
    """Secret-looking files inside the workspace (workers may read the whole tree)."""
    hits = []
    for pat in (".env", ".env.*", "*.pem", "*.key", "secrets.*"):
        hits += [str(f.relative_to(cwd)) for f in cwd.glob(pat) if f.is_file()]
    return sorted(set(hits) - {".env.example"})


def glob_match(path: str, pattern: str) -> bool:
    """Path glob where `*` stays inside one directory and `**` spans directories."""
    rx = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            rx += ".*"
            i += 2
        elif pattern[i] == "*":
            rx += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            rx += "[^/]"
            i += 1
        else:
            rx += re.escape(pattern[i])
            i += 1
    return re.fullmatch(rx, path) is not None


READ_PREAMBLE = (
    "HEADLESS RUN: answer fully in your final message. Do not run shell/terminal "
    "commands (they are auto-denied and end the run), do not write files, do not create plans or "
    "ask for approval. Use your built-in web search / URL reading / file reading tools only.\n\n"
)


SKILLS_DIR = Path(".claude/skills")
MEMORY_DIR = Path(".agents/memory")  # one standing-memory file per worker, maintained by Claude


def agent_memory(cwd: Path, agent: str) -> str:
    """The worker's standing memory (``.agents/memory/<agent>.md``), wrapped for the prompt, or ""."""
    f = cwd / MEMORY_DIR / f"{agent}.md"
    if not f.is_file():
        return ""
    return f'<your_standing_memory file="{f.relative_to(cwd)}">\n{f.read_text()}</your_standing_memory>\n\n'


def skill_index(cwd: Path) -> list[tuple[str, str, Path]]:
    """(name, description, path) for every project skill under <cwd>/.claude/skills."""
    out = []
    for f in sorted((cwd / SKILLS_DIR).glob("*/SKILL.md")):
        meta = {}
        lines = f.read_text().splitlines()
        if lines and lines[0].strip() == "---":
            for ln in lines[1:]:
                if ln.strip() == "---":
                    break
                k, _, v = ln.partition(":")
                meta[k.strip()] = v.strip()
        out.append((meta.get("name", f.parent.name), meta.get("description", ""), f))
    return out


def project_context(cwd: Path, with_rules: bool, skills: list[str]) -> str:
    """Project rules, skill index and inlined skills, for workers that do not load them.

    Grok loads project files only for folders the user trusted in Grok, so it always gets
    AGENTS.md and the skill index from here. `--skill NAME` inlines a full SKILL.md for
    every agent, so a brief does not depend on a worker finding the skill on its own.
    """
    idx = skill_index(cwd)
    names = {n for n, _, _ in idx}
    unknown = sorted(set(skills) - names)
    if unknown:
        raise SystemExit(f"unknown --skill {unknown}; have {sorted(names)}")
    parts = []
    if with_rules and (cwd / "AGENTS.md").exists():
        parts.append(
            f'<project_rules file="AGENTS.md">\n{(cwd / "AGENTS.md").read_text()}</project_rules>'
        )
        lst = "\n".join(f"- {n} ({p.relative_to(cwd)}): {d}" for n, d, p in idx if n != "ai-fleet")
        parts.append(
            f"<project_skills>\nRead the SKILL.md of any skill that fits the task.\n{lst}\n</project_skills>"
        )
    for n, _, p in idx:
        if n in skills:
            parts.append(f'<skill name="{n}">\n{p.read_text()}</skill>')
    return "\n\n".join(parts) + ("\n\n" if parts else "")


# edit-mode extras for study workspaces (set from --grok-sandbox/--grok-allow/--agy-allow/--add-dir)
GROK_EDIT: dict[str, Any] = {"sandbox": "", "allow": []}
AGY_EDIT: dict[str, Any] = {"allow": [], "dirs": []}


def build_cmd(
    agent: str,
    binp: str,
    mode: str,
    cwd: Path,
    prompt: str,
    out: Path,
    model: str | None,
    effort: str | None,
    timeout: int,
) -> tuple[list[str], str | None]:
    """Return (argv, stdin_text)."""
    if agent == "codex":
        cmd = [
            binp,
            "exec",
            "-s",
            "read-only" if mode == "read" else "workspace-write",
            "--skip-git-repo-check",
            "--color",
            "never",
            "-C",
            str(cwd),
            "-o",
            str(out),
        ]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-c", f'model_reasoning_effort="{effort}"']
        return cmd + ["-"], prompt
    if agent == "grok":
        if mode == "read":  # plan mode auto-denies shell (e.g. curl) and the run then stops early
            prompt = READ_PREAMBLE + prompt
        cmd = [
            binp,
            "-p",
            prompt,
            "--cwd",
            str(cwd),
            "--no-memory",
            "--output-format",
            "plain",
            "--permission-mode",
            "plan" if mode == "read" else "acceptEdits",
            # never read secrets; read mode may fetch web pages without a (headless-fatal) prompt
            *[f"--deny=Read({g})" for g in SECRET_GLOBS],
            *(["--allow", "Fetch"] if mode == "read" else []),
            # edit mode only: OS sandbox profile + narrowly allowed commands (study workspaces)
            *(
                ["--sandbox", GROK_EDIT["sandbox"]]
                if mode == "edit" and GROK_EDIT["sandbox"]
                else []
            ),
            *[f"--allow={r}" for r in (GROK_EDIT["allow"] if mode == "edit" else [])],
        ]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["--reasoning-effort", effort]
        return cmd, None
    if agent == "agy":
        if mode == "read":  # headless agy auto-denies shell; keep it on built-in tools
            prompt = READ_PREAMBLE + prompt
        cmd = [binp, "-p", prompt, "--add-dir", str(cwd), "--print-timeout", f"{timeout}s"]
        cmd += ["--mode", "plan", "--sandbox"] if mode == "read" else ["--mode", "accept-edits"]
        if mode == "edit":
            for d in AGY_EDIT["dirs"]:
                cmd += ["--add-dir", str(d)]
            if AGY_EDIT["allow"]:  # agy matches the executable name: command(uv), command(make)
                rules = [f"command({c})" for c in AGY_EDIT["allow"]]
                cmd += ["--sandbox", "--settings", json.dumps({"permissions": {"allow": rules}})]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        return cmd, None
    raise ValueError(agent)


EDIT_CONTRACT = """
CONTRIBUTION CONTRACT (binding; your work is rejected otherwise):
- Read AGENTS.md and CONTRIBUTING.md in the repo root first and follow them exactly.
- Write modern Python 3.15 (pandas 3, numpy 2) as CONTRIBUTING.md section 2a says: builtin generics, X | None,
  pathlib, dataclasses, comprehensions, default_rng, no chained assignment; run Python via `uv run --locked python`.
- You may create or modify ONLY these paths (globs): {allow}. Touch nothing else.
- Do not commit, push, create branches, or touch .env / credentials / data/.
- Before finishing run: make format && make check   (ruff, mypy --strict, pytest). Fix until it passes.
- Final message: list every file you changed, the `make check` result, and any open doubts.
"""


def git_dirty(cwd: Path) -> dict[str, str]:
    """{dirty path: content hash} so a change to an already-dirty file is still detected."""
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        capture_output=True,
        text=True,
        cwd=str(cwd),
    ).stdout
    snap = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip().split(" -> ")[-1]
        f = cwd / path
        snap[path] = hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "deleted"
    return snap


def run_gate(cwd: Path, run_dir: Path, before: dict[str, str], allow: list[str]) -> dict:
    """After an edit run: find changed files, refuse out-of-scope changes, then run `make check`.

    `make check` executes worker code, so it only runs when every change is inside --allow.
    Out-of-scope changes are left in place for Claude to inspect (never auto-reverted).
    """
    after = git_dirty(cwd)
    changed = sorted(p for p, h in after.items() if before.get(p) != h)
    changed += sorted(p for p in before if p not in after)  # reverted or committed by the worker
    out_of_scope = [f for f in changed if not any(glob_match(f, g) for g in allow)]
    rc: int | None = None
    if out_of_scope:
        (run_dir / "gate.log").write_text("make check NOT run: out-of-scope changes\n")
    else:
        p = subprocess.run(
            ["make", "check"], capture_output=True, text=True, cwd=str(cwd), timeout=1800,
            env=worker_env(),
        )  # fmt: skip
        rc = p.returncode
        (run_dir / "gate.log").write_text(p.stdout + "\n" + p.stderr)
    gate = {
        "changed": changed,
        "out_of_scope": out_of_scope,
        "make_check_rc": rc,
        "passed": rc == 0 and not out_of_scope,
    }
    (run_dir / "gate.json").write_text(json.dumps(gate, indent=2))
    return gate


def run_one(agent: str, a, prompt: str, run_dir: Path) -> dict:
    binp = find_bin(agent)
    res = {"agent": agent, "ok": False, "out": None, "secs": 0.0, "error": None}
    if not binp:
        res["error"] = "binary not found"
        return res
    out = run_dir / f"{agent}.md"
    log = run_dir / f"{agent}.log"
    pre = PRESETS.get(a.preset or "", {})
    model = getattr(a, f"{agent}_model") or pre.get("model", {}).get(agent) or DEFAULT_MODEL[agent]
    effort = a.effort or pre.get("effort", {}).get(agent) or DEFAULT_EFFORT[agent]
    if agent == "agy":
        effort = None
    res["model"], res["effort"] = model, effort
    err = check_policy(agent, model, effort)
    if not err and agent == "agy" and not agy_has_model(binp, model):
        err = (
            f"'{model}' is not offered to the current agy sign-in (check `agy models` and the "
            "Antigravity quota page). Refusing to fall back."
        )
    if err:
        res["error"] = "POLICY: " + err
        return res
    prompt = agent_memory(a.cwd, agent) + project_context(a.cwd, agent == "grok", a.skill) + prompt
    (run_dir / f"{agent}.prompt.md").write_text(prompt)
    cmd, stdin = build_cmd(agent, binp, a.mode, a.cwd, prompt, out, model, effort, a.timeout)
    t0 = time.time()
    try:
        p = subprocess.run(
            cmd,
            input=stdin,
            capture_output=True,
            text=True,
            cwd=str(a.cwd),
            timeout=a.timeout + 30,
            env=worker_env(),
        )
        log.write_text(f"$ {' '.join(cmd[:3])} ...\n--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}")
        if agent != "codex":  # codex writes -o itself
            out.write_text(p.stdout.strip() + "\n")
        res["ok"] = p.returncode == 0 and out.exists() and out.stat().st_size > 1
        if not res["ok"]:
            res["error"] = f"rc={p.returncode}: {(p.stderr or p.stdout)[-400:]}"
    except subprocess.TimeoutExpired as e:
        log.write_text(f"TIMEOUT after {a.timeout}s\n{e.stdout or ''}\n{e.stderr or ''}")
        res["error"] = f"timeout {a.timeout}s"
    res["secs"] = round(time.time() - t0, 1)
    res["out"] = str(out) if out.exists() else None
    return res


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--agent", action="append", choices=AGENTS, help="repeatable")
    ap.add_argument("--all", action="store_true", help="codex + grok + agy in parallel")
    ap.add_argument("--mode", choices=["read", "edit"], default="read")
    ap.add_argument("--prompt")
    ap.add_argument("--prompt-file", type=Path)
    ap.add_argument(
        "--context",
        type=Path,
        action="append",
        default=[],
        help="file(s) whose contents are appended to the prompt",
    )
    ap.add_argument(
        "--skill",
        action="append",
        default=[],
        help="project skill to inline in the brief for every agent (repeatable)",
    )
    ap.add_argument("--cwd", type=Path, default=PROJECT_ROOT)
    ap.add_argument("--tag", default="task")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per agent")
    ap.add_argument(
        "--effort", help="reasoning effort passed to every agent (low|medium|high|xhigh)"
    )
    ap.add_argument(
        "--grok-sandbox",
        default="",
        help="edit mode: Grok OS sandbox profile (e.g. a profile in <cwd>/.grok/sandbox.toml)",
    )
    ap.add_argument(
        "--grok-allow",
        action="append",
        default=[],
        help='edit mode: Grok permission allow rule, e.g. "Bash(uv run --locked --offline python*)"',
    )
    ap.add_argument(
        "--agy-allow",
        action="append",
        default=[],
        help="edit mode: executable Gemini may run headless (e.g. uv, make); implies --sandbox",
    )
    ap.add_argument(
        "--add-dir",
        action="append",
        default=[],
        type=Path,
        help="edit mode: extra directory Gemini may read (e.g. a study data extract)",
    )
    ap.add_argument(
        "--preset",
        choices=sorted(PRESETS),
        help="research = highest effort per agent (codex max, grok xhigh); Antigravity on Gemini Neon High (owner 2026-12-02)",
    )
    for ag in AGENTS:
        ap.add_argument(f"--{ag}-model")
    ap.add_argument("--runs-dir", type=Path, default=PROJECT_ROOT / "runs")
    ap.add_argument(
        "--allow",
        action="append",
        default=[],
        help="edit mode: glob of paths the worker may change (repeatable, required)",
    )
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--doctor", action="store_true", help="show resolved binaries and exit")
    a = ap.parse_args()
    if any(r.strip() in {"Bash", "Bash(*)", "Bash(**)"} for r in a.grok_allow):
        ap.error("--grok-allow must name specific commands, never all of Bash")
    GROK_EDIT["sandbox"], GROK_EDIT["allow"] = a.grok_sandbox, list(a.grok_allow)
    if any(c in {"bash", "sh", "zsh", "python", "python3", "env", "sudo"} for c in a.agy_allow):
        ap.error("--agy-allow names a shell or interpreter; allow specific tools (uv, make)")
    AGY_EDIT["allow"], AGY_EDIT["dirs"] = list(a.agy_allow), list(a.add_dir)

    if a.doctor:
        for ag in AGENTS:
            b = find_bin(ag)
            pre = PRESETS.get(a.preset or "", {})
            m = getattr(a, f"{ag}_model") or pre.get("model", {}).get(ag) or DEFAULT_MODEL[ag]
            e = (
                None
                if ag == "agy"
                else (a.effort or pre.get("effort", {}).get(ag) or DEFAULT_EFFORT[ag])
            )
            pol = check_policy(ag, m, e) or "ok"
            if pol == "ok" and ag == "agy" and b:
                pol = "ok" if agy_has_model(b, m) else "NOT AVAILABLE to current sign-in"
            print(f"{ag:6s} model={m:22s} effort={e!s:6s} policy={pol}  bin={b or 'NOT FOUND'}")
        print("skills: " + ", ".join(n for n, _, _ in skill_index(a.cwd.resolve())))
        print("grok gets AGENTS.md + skill index injected (it loads project files only if trusted)")
        return 0

    agents = AGENTS if a.all else (a.agent or [])
    if not agents:
        ap.error("pick --agent ... or --all")
    if a.prompt_file:
        prompt = a.prompt_file.read_text()
    elif a.prompt:
        prompt = a.prompt
    elif not sys.stdin.isatty():
        prompt = sys.stdin.read()
    else:
        ap.error("no prompt")
    a.cwd = a.cwd.resolve()
    for c in a.context:
        rc_ = c.resolve()
        rel = rc_.relative_to(a.cwd) if rc_.is_relative_to(a.cwd) else None
        if rel is None or any(glob_match(str(rel), g) for g in SECRET_GLOBS):
            ap.error(f"--context {c}: only non-secret files inside {a.cwd} may be attached")
        prompt += f'\n\n<file path="{c}">\n{c.read_text()}\n</file>'
    leaks = secret_files(a.cwd)
    if leaks:
        ap.error(
            f"secret-looking files inside the workspace {leaks}: workers can read the whole tree. "
            "Keep secrets outside the repo (e.g. ~/.config/ust-alpha/secrets.env)."
        )
    before: dict[str, str] = {}
    if a.mode == "edit":
        if len(agents) != 1:
            ap.error("edit mode takes exactly one agent (parallel writers would collide)")
        if not a.allow:
            ap.error("edit mode needs --allow <glob> for every path the worker may change")
        prompt += EDIT_CONTRACT.format(allow=", ".join(a.allow))
        before = git_dirty(a.cwd)

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}"
    run_dir = a.runs_dir / f"{stamp}_{a.tag}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "prompt.md").write_text(prompt)

    with cf.ThreadPoolExecutor(len(agents)) as ex:
        results = list(ex.map(lambda ag: run_one(ag, a, prompt, run_dir), agents))
    if a.mode == "edit":  # inspect the tree even when the worker failed or timed out
        results[0]["gate"] = run_gate(a.cwd, run_dir, before, a.allow)
        if not results[0]["gate"]["passed"]:
            results[0]["error"] = (
                f"GATE FAILED: make check rc={results[0]['gate']['make_check_rc']}, "
                f"out_of_scope={results[0]['gate']['out_of_scope']}"
            )
        elif not results[0]["ok"]:  # gate passed; the worker itself failed (quota, timeout, crash)
            results[0]["error"] = (
                f"WORKER FAILED (gate passed): {results[0].get('error') or 'see the agent log'}"
            )
        results[0]["ok"] = results[0]["ok"] and results[0]["gate"]["passed"]
    (run_dir / "summary.json").write_text(json.dumps(results, indent=2))

    if a.json:
        print(json.dumps({"run_dir": str(run_dir), "results": results}, indent=2))
    else:
        print(f"run_dir: {run_dir}")
        for r in results:
            print(
                f"[{'OK ' if r['ok'] else 'ERR'}] {r['agent']:5s} {r.get('model', '')}/{r.get('effort') or '-'} "
                f"{r['secs']:>7}s  {r['out'] or ''}  {r['error'] or ''}"
            )
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
