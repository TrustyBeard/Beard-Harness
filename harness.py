# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""harness.py - core isolated-worktree execution engine (tickets T5-T7).

Config-driven: every machine fact comes from harness_config.json via config.py
(ARCHITECTURE.md §6.2 - no hardcoded user paths/models). Frozen contract
(tasks.json T5): execute_ticket(cfg, wt_dir, ticket) -> (ok, detail, attempts)
with AttemptRecord dicts per §3.1. BoA escalation/synthesis/re-scoping
(§3.2-§3.3, T6) and the four stdlib primitives' wiring (§3.5, T7) are
implemented here. The 5-stage expansion lifecycle (§16.1, T39), the
context-budget decomposition (§16.2, T40), the morning-report handoff
(§17.2, T41) and the telemetry ledger (§17.4, T43) land in v3.6.
"""
import ast
import datetime
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

import boa
import config
import repo_map
from server_ctl import (ensure_server, midstream_thermal_watch,
                        note_ticket_completed, stop_active_server)

FILE_BLOCK_RE = re.compile(r'<file\s+path="([^"]+)">\n?(.*?)\n?</file>', re.DOTALL)
# T71 (§21): surgical search/replace hunks alongside full-file blocks.
EDIT_BLOCK_RE = re.compile(
    r'<edit\s+path="([^"]+)">\s*<search>(.*?)</search>\s*'
    r'<replace>(.*?)</replace>\s*</edit>', re.DOTALL)
# T71 (§21): chunked reading - existing scope files over this line count ride
# as line-numbered windows + symbol index; context.chunk_lines overrides.
CHUNK_LINE_THRESHOLD = 400
CHUNK_CONTEXT_MARGIN = 60
ATTEMPTS_DIR = ".harness_attempts"
FULL_SUITE_CMD = ".venv/bin/python -m pytest -q"
_sleep = time.sleep  # test seam for thermal cooldowns
_monotonic = time.monotonic  # T88 (§38): test seam for per-ticket budgets
_log = print  # T89 (§39): test seam for plain-English domain messages
# T92 (§42): bounded domain-language event log (BASE_ARCHITECTURE.md
# section 20) - rotating logs/beard-harness.log under the 5 MB / 3-backup
# cap; domain lines ride stdout alongside the file.
_REPO_LOG_DIR = str(Path(__file__).resolve().parent / "logs")
_LOG_FILENAME = "beard-harness.log"
_LOG_MAX_BYTES = 5000000
_LOG_BACKUP_COUNT = 3

# T84 (§34): repo root for the midstream watchdog's overlay writes -
# run_overnight_pass sets it from repo_root; unit tests keep the
# worktree fallback (the seam itself decides whether anything happens).
_THERMAL_WATCH_ROOT = [None]

# --- v3.6 constants (§16-§17) ------------------------------------------------
EXPANSION_LIFECYCLE = ("plan", "review", "act", "test", "review_tests")
SUBSTEP_ID_RE = re.compile(r"^T\d+_s\d+$")
EXPANSION_ROADMAP_FILE = "EXPANSION_ROADMAP.md"
EXPANSION_STATE_FILE = ".harness_expansion.json"
ANALYTICS_FILE = ".harness_analytics.json"
REPORT_FILENAME = "MORNING_REPORT.md"
NEXT_STEP_HEADER = "## Next-Step Upgrade & Polish Prompt"
NEXT_STEP_CATEGORIES = ("Code Improvements & Refactoring",
                        "Intuitively Missed Features",
                        "Visual & General UX Polish")


def atomic_write(path, content):
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".",
                                    suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp_name, path)


# ---------------------------------------------------------------------------
# build-telemetry ledger (§17.4, T43): .harness_analytics.json
# ---------------------------------------------------------------------------

def load_analytics(root):
    """Read the cumulative telemetry ledger; missing/corrupt -> {}."""
    p = Path(root) / ANALYTICS_FILE
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def record_ticket_telemetry(root, ticket_id, prompt_tokens=0,
                            completion_tokens=0, elapsed_sec=0.0,
                            gpu_temp=None):
    """Accumulate one ticket-run's telemetry into .harness_analytics.json.

    Per ticket: runs, prompt/completion tokens (pure boa estimator), average
    tokens_per_sec, wall-clock elapsed_sec, and the peak GPU temperature.
    Returns the updated entry.
    """
    data = load_analytics(root)
    entry = data.get(ticket_id)
    if not isinstance(entry, dict):
        entry = {"runs": 0, "prompt_tokens": 0, "completion_tokens": 0,
                 "elapsed_sec": 0.0, "peak_gpu_temp_c": None,
                 "tokens_per_sec": 0.0}
    entry["runs"] = int(entry.get("runs", 0)) + 1
    entry["prompt_tokens"] = int(entry.get("prompt_tokens", 0)) + int(prompt_tokens)
    entry["completion_tokens"] = (int(entry.get("completion_tokens", 0))
                                  + int(completion_tokens))
    entry["elapsed_sec"] = round(float(entry.get("elapsed_sec", 0.0))
                                 + float(elapsed_sec), 3)
    if gpu_temp is not None:
        prev = entry.get("peak_gpu_temp_c")
        entry["peak_gpu_temp_c"] = (gpu_temp if prev is None
                                    else max(prev, gpu_temp))
    total_tokens = entry["prompt_tokens"] + entry["completion_tokens"]
    elapsed = float(entry.get("elapsed_sec", 0.0))
    entry["tokens_per_sec"] = (round(total_tokens / elapsed, 2)
                               if elapsed > 0 else 0.0)
    data[ticket_id] = entry
    atomic_write(Path(root) / ANALYTICS_FILE, json.dumps(data, indent=2))
    return entry


def _normalize_lesson(text, max_chars=160):
    """Collapse to one line (<=max_chars), stripping bullets/markdown headers."""
    if not isinstance(text, str):
        return ""
    line = " ".join(text.split())  # collapses newlines + whitespace
    line = re.sub(r"^(?:[-*•]\s*|\d+\.\s*|[-#]+\s*)", "", line).strip()
    return line[:max_chars].strip()


def append_lesson(wt_dir, ticket_id, lesson_text, max_lines=80):
    """Append one deduped, capped LESSONS.md line atomically; return bool."""
    lesson = _normalize_lesson(lesson_text)
    if not lesson:
        return False
    entry = f"- [{ticket_id}] {lesson}"
    path = Path(wt_dir) / "LESSONS.md"
    existing = []
    if path.exists():
        try:
            existing = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError:
            existing = []
    if entry in existing:
        return False
    existing.append(entry)
    if max_lines and len(existing) > max_lines:
        existing = existing[-max_lines:]
    atomic_write(path, "\n".join(existing) + "\n")
    return True


def append_changelog_entry(changelog_path, ticket_id, summary):
    """T88 (§38): prepend one newest-first entry under the
    '## [Unreleased]' heading of the project's CHANGELOG.md (Keep a
    Changelog format). Mirrors append_lesson's dedupe discipline: the
    same ticket id twice is a no-op. Never raises; returns True only
    when a line was actually written."""
    try:
        tid = str(ticket_id or "").strip()
        text = str(summary or "").strip()
        if not tid or not text:
            return False
        path = Path(changelog_path)
        entry = "- %s \u2014 %s" % (tid, text)
        lines = []
        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()
        for ln in lines:
            if ln.startswith("- %s " % tid):
                return False  # already recorded for this ticket
        heading = "## [Unreleased]"
        idx = None
        for i, ln in enumerate(lines):
            if ln.strip() == heading:
                idx = i
                break
        if idx is None:
            new_lines = ["# Changelog", "",
                         "All notable changes to this project are "
                         "documented in this file.", "",
                         heading, "", entry]
        else:
            insert_at = idx + 1
            while insert_at < len(lines) and not lines[insert_at].strip():
                insert_at += 1
            new_lines = lines[:insert_at] + [entry] + lines[insert_at:]
        atomic_write(path, "\n".join(new_lines) + "\n")
        return True
    except Exception:
        return False


def _extract_lesson(cfg, wt_dir, ticket, attempts):
    """Planner extraction of one <=160-char lesson after multi-attempt failure."""
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        tail = boa.clip((attempts[-1].get("output", "") if attempts else ""), 0,
                        cfg.get("clipping", {}).get("result_tail", 2000))
        prompt = (f"Ticket {ticket.get('id')} ({ticket.get('title', '')}) failed after "
                  f"{len(attempts)} attempts. Failure tail:\n```\n{tail}\n```\n"
                  "Reply with exactly one LESSONS.md lesson: a single line, at most "
                  "160 characters, stating a durable rule for future attempts. "
                  "No bullets, no explanation.")
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        lesson = _normalize_lesson(re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL))
        return append_lesson(wt_dir, ticket.get("id", ""), lesson) if lesson else False
    except Exception:
        return False


def read_runtime_overlay(root):
    """Re-read .harness_runtime.json at every checkpoint (§10.1); never cached."""
    return config.load_runtime_overlay(Path(root) / config.RUNTIME_FILE)


def apply_runtime_overlay(cfg, root):
    return config.apply_runtime_overlay(cfg, read_runtime_overlay(root))


def runtime_stop_requested(cfg_or_root=None):
    if isinstance(cfg_or_root, dict):
        return bool(cfg_or_root.get("stop_requested"))
    if cfg_or_root is not None:
        return bool(read_runtime_overlay(cfg_or_root).get("stop_requested"))
    return False


def write_current(root, ticket_id, status):
    """Write only 'current' to the overlay, preserving dashboard-owned keys."""
    return config.write_runtime_overlay(
        Path(root) / config.RUNTIME_FILE,
        {"current": {"ticket_id": ticket_id, "status": status}})


def create_prerun_checkpoint(repo_dir, tag_prefix="backup/pre-run",
                             confirm_dirty=False, timestamp=None):
    """T88 (§38): tag the repo's current HEAD so an overnight run can be
    rolled back with one click. Pure stdlib git, never raises and never
    pushes. A dirty tree is refused unless confirm_dirty is True (the tag
    would not capture uncommitted work). Returns the tag name
    (backup/pre-run-<YYYYMMDD-HHMMSS> by default) or "" when nothing
    could be tagged (not a repo, git failure, tag collision)."""
    try:
        repo = Path(repo_dir)
        if not repo.is_dir():
            return ""
        porcelain = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, timeout=30)
        if porcelain.returncode != 0:
            return ""
        if porcelain.stdout.strip() and not confirm_dirty:
            return ""
        if timestamp is None:
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        else:
            stamp = str(timestamp)
        tag = "%s-%s" % (tag_prefix, stamp)
        made = subprocess.run(
            ["git", "-C", str(repo), "tag", tag],
            capture_output=True, text=True, timeout=30)
        return tag if made.returncode == 0 else ""
    except Exception:
        return ""


def restore_prerun_checkpoint(repo_dir, tag_name, confirm_dirty=False):
    """T88 (§38): one-click restore to a pre-run checkpoint tag. Never
    raises, never pushes: the current HEAD is first tagged as a safety
    net (backup/pre-restore-<stamp>), then the working tree is hard-reset
    to tag_name. A dirty tree needs confirm_dirty. Returns an ok/error
    dict with a plain-English message on success."""
    try:
        tag = str(tag_name or "").strip()
        repo = Path(repo_dir)
        if not tag:
            return {"ok": False, "error": "no checkpoint tag was given"}
        if not repo.is_dir():
            return {"ok": False,
                    "error": "that folder is not a git repository"}
        known = subprocess.run(
            ["git", "-C", str(repo), "tag", "--list", tag],
            capture_output=True, text=True, timeout=30)
        if known.returncode != 0 or not known.stdout.strip():
            return {"ok": False,
                    "error": "checkpoint '%s' does not exist" % tag}
        dirty = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, timeout=30)
        if dirty.stdout.strip() and not confirm_dirty:
            return {"ok": False,
                    "error": "uncommitted changes are present - confirm "
                             "the restore to discard them"}
        safety = "backup/pre-restore-%s" % datetime.datetime.now().strftime(
            "%Y%m%d-%H%M%S")
        subprocess.run(
            ["git", "-C", str(repo), "tag", safety],
            capture_output=True, text=True, timeout=30)
        reset = subprocess.run(
            ["git", "-C", str(repo), "reset", "--hard", tag],
            capture_output=True, text=True, timeout=60)
        if reset.returncode != 0:
            return {"ok": False, "error": "the restore reset failed"}
        return {"ok": True, "restored_to": tag, "safety_tag": safety,
                "message": "Restored to checkpoint '%s'." % tag}
    except Exception:
        return {"ok": False, "error": "the checkpoint could not be restored"}


def get_gpu_temp(cfg):
    try:
        out = subprocess.check_output(
            cfg["thermal"]["poll_command"], text=True, timeout=5,
        ).strip()
        return int(out.splitlines()[0])
    except Exception:
        return None


def thermal_guard(cfg):
    """§6.7: run before every LLM call; config soft/hard limits + cooldowns."""
    thermal = cfg.get("thermal", {})
    if not thermal.get("enabled", False):
        return
    temp = get_gpu_temp(cfg)
    if temp is None:
        return
    if temp >= thermal["hard_limit_c"]:
        msg = (f"[thermal] GPU at {temp}C (>={thermal['hard_limit_c']}C hard limit); "
               f"cooling for {thermal['hard_cooldown_sec']}s...")
        print(msg)
        log_harness_event(msg)  # T92 (§42): bounded domain event log
        _sleep(thermal["hard_cooldown_sec"])
    elif temp >= thermal["soft_limit_c"]:
        msg = (f"[thermal] GPU at {temp}C (>={thermal['soft_limit_c']}C); "
               f"brief {thermal['soft_cooldown_sec']}s cooldown...")
        print(msg)
        log_harness_event(msg)  # T92 (§42): bounded domain event log
        _sleep(thermal["soft_cooldown_sec"])


_CMD_METACHARS = ";|&$`><\n\r"


def validate_executable_cmd(cmd):
    """T75 (§25, H-1/M-6): tokenized security gate for every shell-executed
    verify/regression/collect command. Returns None when ``cmd`` is a safe
    '<python> -m pytest ...' invocation, else a plain-English refusal reason.

    The overnight pass feeds these commands from compiler-emitted manifests,
    so this gate is the trust boundary between LLM-authored content and the
    shell: it rejects shell metacharacters, untokenizable strings, any
    invocation that is not '<python> -m pytest', non-python interpreters and
    '-c' code-execution tokens. Pure stdlib, never raises.
    """
    if not isinstance(cmd, str) or not cmd.strip():
        return "command must be a non-empty string"
    for ch in _CMD_METACHARS:
        if ch in cmd:
            return f"command contains shell metacharacter {ch!r}"
    try:
        argv = shlex.split(cmd)
    except ValueError as exc:
        return f"command is not shell-tokenizable: {exc}"
    if len(argv) < 3 or argv[1:3] != ["-m", "pytest"]:
        return "command must be '<python> -m pytest ...'"
    if any(token == "-c" for token in argv):
        return "command must not pass -c code to the interpreter"
    if not os.path.basename(argv[0]).startswith("python"):
        return f"command interpreter {argv[0]!r} is not a python executable"
    return None


def run_cmd(cmd, cwd, shell=False, timeout=180, env=None):
    if shell and isinstance(cmd, str):
        reason = validate_executable_cmd(cmd)
        if reason:
            return 125, f"command rejected by security gate: {reason}"
    proc = subprocess.Popen(
        cmd, cwd=cwd, shell=shell, text=True, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, (stdout + "\n" + stderr).strip()
    except subprocess.TimeoutExpired:
        # T97 (L-5): the child may exit in the race window between the
        # timeout and the kill - a vanished pid must never escape here.
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        return 124, f"Command timed out after {timeout}s and process group was killed."


# T61: identity anchor for the real runner. Unit tests inject fakes by
# monkeypatching ``harness.run_cmd``; the red-first precheck and the trace
# coverage gate must only enforce under the REAL runner, so both compare
# their ``runner`` argument against this import-time snapshot.
_REAL_RUN_CMD = run_cmd

# T61: injectable seam for the traced coverage run (None -> the real
# run_cmd). Unit tests inject a deterministic fake without spawning
# subprocesses.
coverage_runner = None

# T61: native stdlib trace coverage gate constants. The snippet re-runs the
# ticket's scoped pytest suite in-process under sys.settrace/threading.settrace
# and prints the executed-line map as JSON behind _COV_SENTINEL (pytest's own
# stdout noise precedes it; the gate scans for the sentinel line).
COVERAGE_TIMEOUT_SEC = 1800
_COV_SENTINEL = "@@HARNESS_COVERAGE@@"
_COVERAGE_SNIPPET = (
    "import json, os, sys, threading\n"
    "root_real = os.path.realpath(os.getcwd())\n"
    "executed = {}\n"
    "def _cov_tracer(frame, event, arg):\n"
    "    if event == 'line':\n"
    "        f = os.path.realpath(frame.f_code.co_filename)\n"
    "        executed.setdefault(f, set()).add(frame.f_lineno)\n"
    "    return _cov_tracer\n"
    "sys.settrace(_cov_tracer)\n"
    "threading.settrace(_cov_tracer)\n"
    "import pytest\n"
    "rc = pytest.main(['-q', '-p', 'no:cacheprovider'] + sys.argv[1:])\n"
    "sys.settrace(None)\n"
    "threading.settrace(None)\n"
    "out = {f: sorted(v) for f, v in executed.items()\n"
    "       if f.startswith(root_real)}\n"
    "print('" + _COV_SENTINEL + "' + json.dumps(out))\n"
)


def chat_completion(url, model, messages, temperature=1.0, timeout=1800,
                    max_tokens=None):
    body = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.95,
    }
    if max_tokens is not None:  # T49: optional wire-level output ceiling
        body["max_tokens"] = int(max_tokens)
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": "Bearer local"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def parse_cutoff(cutoff_str):
    hour, minute = cutoff_str.split(":")
    return int(hour), int(minute)


def past_cutoff(cfg):
    cutoff = cfg.get("schedule", {}).get("cutoff") if isinstance(cfg, dict) else None
    if not cutoff:
        return False  # §11.2: null/empty cutoff = "No Cutoff (Run Until Complete)"
    now = datetime.datetime.now()
    return (now.hour, now.minute) >= parse_cutoff(cutoff)


def setup_worktree(repo_root):
    repo_root = Path(repo_root)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    tag = f"pre-overnight-{stamp}"
    branch = f"agent/overnight-{stamp}"
    wt_dir = repo_root.parent / f"{repo_root.name}-overnight-{stamp}"
    run_cmd(["git", "tag", tag], cwd=repo_root)
    rc, out = run_cmd(["git", "worktree", "add", str(wt_dir), "-b", branch], cwd=repo_root)
    if rc != 0:
        raise RuntimeError(f"Failed to create worktree: {out}")
    import architect_compiler  # lazy: keeps the documented dep order intact
    architect_compiler.link_venv_into_worktree(repo_root, wt_dir)
    return wt_dir, branch


def verify_env(wt_dir):
    """Environment for running a ticket's verify_cmd inside the worktree.

    Callers must pass cwd=wt_dir so the relative `.venv/bin/python` in
    verify_cmd and PYTHONPATH="." resolve inside the worktree. Never
    resolve() the venv python symlink: it chains to the system interpreter
    (which has no pytest) - that broke every scoped verification in the
    seed's overnight runs.
    """
    wt_venv = Path(wt_dir) / ".venv"
    env = dict(os.environ)
    env["VIRTUAL_ENV"] = str(wt_venv)
    env["PATH"] = f"{wt_venv / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    env["PYTHONPATH"] = "."
    return env


# T89 (§39): cross-platform interpreter fallback for verify commands.
VERIFY_FALLBACK_MSG = ("No local .venv found in target project \u2014 running "
                       "tests with harness Python interpreter")
_VENV_INTERP_POSIX = ".venv/bin/python"
_VENV_INTERP_WIN = ".venv\\Scripts\\python.exe"
_BARE_PYTHON_RE = re.compile(r"^(python3?)(?=\s|$)")


def resolve_verify_cmd(verify_cmd, repo_dir, fallback_python=sys.executable):
    r"""T89 (§39): cross-platform interpreter fallback for verify commands.

    Rewrites a leading '.venv/bin/python' (POSIX) or
    '.venv\Scripts\python.exe' (Windows) token to the quoted
    ``fallback_python`` (default ``sys.executable`` - the harness
    interpreter already has pytest) when that interpreter does not exist
    inside ``repo_dir``, and rewrites a bare 'python'/'python3' token
    when the repo has no local '.venv' directory at all (verify_env
    cannot put a venv first on PATH then), so scoped verifies work out
    of the box on Windows, macOS and Linux without per-project venv
    setup. Every rewrite logs the plain-English VERIFY_FALLBACK_MSG
    through the injected ``_log`` seam. Non-string/empty commands pass
    through byte-identical; pure stdlib string operations - never raises.
    """
    if not isinstance(verify_cmd, str) or not verify_cmd.strip():
        return verify_cmd
    root = Path(str(repo_dir))
    lead = verify_cmd.lstrip()
    pad = verify_cmd[:len(verify_cmd) - len(lead)]
    fb = str(fallback_python) if fallback_python else str(sys.executable)
    quoted = shlex.quote(fb)
    for token, venv_py in (
            (_VENV_INTERP_POSIX, root / ".venv" / "bin" / "python"),
            (_VENV_INTERP_WIN, root / ".venv" / "Scripts" / "python.exe")):
        if (lead.startswith(token) and len(lead) > len(token)
                and lead[len(token)].isspace()):
            if not venv_py.exists():
                _log(VERIFY_FALLBACK_MSG)
                return pad + quoted + lead[len(token):]
    bare = _BARE_PYTHON_RE.match(lead)
    if bare and not (root / ".venv").exists():
        _log(VERIFY_FALLBACK_MSG)
        return pad + quoted + lead[bare.end():]
    return verify_cmd


def run_scoped_verify(wt_dir, ticket, timeout=180):
    """Run the ticket's verify_cmd inside the worktree, resolved to the
    harness interpreter when the repo checkout lacks the pinned venv
    interpreter (T89, §39 - the cross-platform successor of the T56
    §14.10 normalization) so rc=127 'command not found' can never hit
    scoped verifies. A plain non-repo cwd passes the command through
    byte-identical (the frozen FakeRunCmd exact-match scaffolds rely
    on this passthrough)."""
    cmd = ticket["verify_cmd"]
    if Path(str(wt_dir)).joinpath(".git").exists():
        cmd = resolve_verify_cmd(cmd, wt_dir)
    return run_cmd(cmd, cwd=wt_dir, shell=True,
                   env=verify_env(wt_dir), timeout=timeout)


def commit_scope(wt_dir, ticket, message=None, timeout=180,
                 manifest_data=None, result_summary=""):
    """Stage only the ticket's scope_files and commit them (path-scoped).

    T65 (§14.18): when ``manifest_data`` is handed through from the
    overnight pass (execute_ticket), the ticket is marked ``done`` with
    its clipped result summary, ``wt_dir/tasks.json`` is rewritten
    atomically, and tasks.json rides in the SAME ``git add`` as the
    scope files - one atomic per-ticket checkpoint commit, so an
    interruption, thermal stop or reboot can never lose completed
    ticket progress. Frozen callers that pass no manifest keep the
    byte-identical legacy shape.
    """
    stage_files = list(ticket["scope_files"])
    if manifest_data is not None:
        ticket["status"] = "done"
        ticket["result"] = str(result_summary)[-2000:]
        atomic_write(Path(wt_dir) / "tasks.json",
                     json.dumps(manifest_data, indent=2))
        if "tasks.json" not in stage_files:
            stage_files.append("tasks.json")
    add_rc, add_out = run_cmd(["git", "add", "--", *stage_files], cwd=wt_dir, timeout=timeout)
    if add_rc != 0:
        return False, f"git add failed: {add_out}"
    staged_rc, _ = run_cmd(["git", "diff", "--cached", "--quiet"], cwd=wt_dir, timeout=timeout)
    if staged_rc == 0:
        return True, f"already committed on HEAD ({', '.join(stage_files)})"
    msg = message or f"agent({ticket['id']}): {ticket['title']}"
    commit_rc, commit_out = run_cmd(["git", "commit", "-m", msg], cwd=wt_dir, timeout=timeout)
    if commit_rc != 0:
        return False, f"git commit failed: {commit_out}"
    return True, f"committed {', '.join(stage_files)}"


def extract_doc_paths(spec_refs, cfg):
    seen = []
    for ref in spec_refs or []:
        fname = ref.split()[0].strip()
        if fname and fname not in seen:
            seen.append(fname)
    for default_doc in cfg.get("context", {}).get("default_docs", []):
        if default_doc not in seen:
            seen.append(default_doc)
    return seen


# --- T71 (§21): chunked reading helpers -------------------------------------

CHUNKED_EDIT_INSTRUCTION = (
    " Some target files are large and shown as line-numbered windows "
    "('N| code') plus an 'L<n>:' symbol index. For those files output "
    "compact search/replace hunks: <edit path=\"relative/path.py\">"
    "<search>exact existing lines</search><replace>updated lines</replace>"
    "</edit> where the search block matches exactly one location in the "
    "file. Never output a full <file> block for a chunked file and never "
    "regenerate unchanged lines.")


def _chunk_threshold(cfg):
    """T71 (§21): positive-int context.chunk_lines override, default 400."""
    ctx = cfg.get("context") if isinstance(cfg, dict) else None
    value = ctx.get("chunk_lines") if isinstance(ctx, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return CHUNK_LINE_THRESHOLD


def _symbol_index(source):
    """T71 (§21): top-level 'L<n>: def/class' navigation index (stdlib ast)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append("L%d: def %s" % (node.lineno, node.name))
        elif isinstance(node, ast.ClassDef):
            out.append("L%d: class %s" % (node.lineno, node.name))
    return out


def _render_chunked_file(rel, lines, start, end):
    """T71 (§21): line-numbered window + symbol index for one oversized file.

    The tag carries a lines= attribute, so FILE_BLOCK_RE (which requires '>'
    directly after the path value) can never match a chunked window - an
    echoed window is never misapplied as a full-file write.
    """
    total = len(lines)
    start = max(1, start)
    end = min(end, total)
    window = "\n".join("%d| %s" % (i, lines[i - 1]) for i in range(start, end + 1))
    blob = '<file path="%s" lines="%d-%d">\n%s\n</file>' % (rel, start, end, window)
    symbols = _symbol_index("\n".join(lines))
    if symbols:
        blob += '\n<symbols path="%s">\n%s\n</symbols>' % (rel, "\n".join(symbols))
    return blob


def _parse_line_range(text):
    """T71 (§21): first numeric 'A-B' pair inside a sub-step line_range."""
    m = re.search(r"(\d+)\s*-\s*(\d+)", text or "")
    if not m:
        return None
    return max(1, int(m.group(1))), int(m.group(2))


def build_ticket_prompt(cfg, wt_dir, ticket, prior_summary="", repo_map_blob=None, polish_only=False):
    wt_dir = Path(wt_dir)
    doc_head = cfg.get("clipping", {}).get("doc_head", 9000)
    system_prompt = (
        "You are an autonomous software engineer executing a single scoped ticket.\n"
        "Output ONLY complete updated files wrapped in exact XML tags:\n"
        '<file path="relative/path.py">\n...full file contents...\n</file>\n'
        "Do not omit lines or use placeholders. Edit only the ticket's scope_files."
    )
    if polish_only:
        system_prompt += (
            " POLISH ONLY: make only non-functional clarity changes "
            "(comments, docstrings, naming, formatting) inside scope_files. "
            "Do not change behavior, signatures, or control flow."
        )
    static_docs = []
    seen_docs = set()

    def _add_doc(rel, text):
        if rel in seen_docs:
            return
        seen_docs.add(rel)
        static_docs.append(f'<doc path="{rel}">\n{boa.clip(text, doc_head, 0)}\n</doc>')

    for doc_rel in extract_doc_paths(ticket.get("spec_refs", []), cfg):
        p = wt_dir / doc_rel
        if p.exists():
            _add_doc(doc_rel, p.read_text(encoding="utf-8"))
    for glob in cfg.get("context", {}).get("extra_context_globs", []):
        for p in sorted(wt_dir.glob(glob)):
            if p.is_file():
                _add_doc(p.relative_to(wt_dir).as_posix(), p.read_text(encoding="utf-8"))
    for test_rel in re.findall(r"(tests/[^\s]+\.py)", ticket.get("verify_cmd", "")):
        tp = wt_dir / test_rel
        if tp.exists():
            _add_doc(test_rel, tp.read_text(encoding="utf-8"))
    if repo_map_blob:
        static_docs.append(f'<doc path="repo-map">\n{repo_map_blob}\n</doc>')

    target_blobs = []
    threshold = _chunk_threshold(cfg)
    chunked = False
    for f_rel in ticket["scope_files"]:
        p = wt_dir / f_rel
        if p.exists():
            body = p.read_text(encoding="utf-8")
            lines = body.splitlines()
            if len(lines) > threshold:
                # T71 (§21): oversized file -> line-numbered window + index
                chunked = True
                target_blobs.append(_render_chunked_file(f_rel, lines, 1, threshold))
                continue
        else:
            body = "# New file"
        target_blobs.append(f'<file path="{f_rel}">\n{body}\n</file>')

    if chunked:
        # T71 (§21): chunked mode mandates compact <edit> hunks
        system_prompt += CHUNKED_EDIT_INSTRUCTION

    user_parts = [
        "\n\n".join(static_docs),
        f"## Ticket {ticket['id']}: {ticket['title']}\n{ticket.get('notes', '')}",
        "## Target Files (Only Edit These)\n" + "\n\n".join(target_blobs),
    ]
    if prior_summary:
        user_parts.append(
            "## Summary of Prior Temperature Round Failures (Avoid Repeating)\n" + prior_summary
        )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(p for p in user_parts if p.strip())},
    ]


def _normalize_block(part):
    """Strip exactly one leading/trailing newline from an edit-block payload."""
    if part.startswith("\n"):
        part = part[1:]
    if part.endswith("\n"):
        part = part[:-1]
    return part


def _apply_edit_blocks(wt_dir, cleaned, allowed_files, problems_out):
    """T71 (§21): apply <edit> search/replace hunks with strict safety.

    Per file: edits apply sequentially to an in-memory buffer (a later
    search may match an earlier replace); any rejection (empty/zero-match/
    ambiguous search, failed pre-write syntax/JSON gate, no-op patch)
    discards that file's whole buffer - the file on disk is never corrupted
    and other files still write. Plain-English problems ride problems_out.
    """
    written = []
    per_file = {}
    order = []
    for rel_path, search, replace in EDIT_BLOCK_RE.findall(cleaned):
        rel_clean = rel_path.strip()
        if rel_clean not in allowed_files:
            continue
        dest = (wt_dir / rel_clean).resolve()
        if not str(dest).startswith(str(wt_dir.resolve())):
            continue
        if rel_clean not in per_file:
            p = wt_dir / rel_clean
            per_file[rel_clean] = [p.read_text(encoding="utf-8") if p.exists() else "", False]
            order.append(rel_clean)
        entry = per_file[rel_clean]
        if entry[1]:
            continue
        search = _normalize_block(search)
        replace = _normalize_block(replace)
        if not search:
            entry[1] = True
            if problems_out is not None:
                problems_out.append("edit to '%s': search block is empty - "
                                    "provide the exact existing lines to replace"
                                    % rel_clean)
            continue
        count = entry[0].count(search)
        if count == 0:
            entry[1] = True
            if problems_out is not None:
                problems_out.append("edit to '%s': search text not found in the "
                                    "current file (0 matches) - re-read the file "
                                    "and copy the exact lines" % rel_clean)
            continue
        if count > 1:
            entry[1] = True
            if problems_out is not None:
                problems_out.append("edit to '%s': search text matches %d "
                                    "locations (ambiguous) - include more "
                                    "surrounding lines to make it unique"
                                    % (rel_clean, count))
            continue
        entry[0] = entry[0].replace(search, replace, 1)
    for rel_clean in order:
        buffer, failed = per_file[rel_clean]
        if failed:
            continue
        original_path = wt_dir / rel_clean
        original_text = (original_path.read_text(encoding="utf-8")
                         if original_path.exists() else "")
        if buffer == original_text:
            if problems_out is not None:
                problems_out.append("edit to '%s': the patch made no change - "
                                    "the replace block is identical to the "
                                    "search block" % rel_clean)
            continue
        if rel_clean.endswith(".py"):
            ok, serr = boa.syntax_gate(buffer)
            if not ok:
                if problems_out is not None:
                    problems_out.append("edit to '%s': patched file is not "
                                        "valid Python: %s - edit reverted, the "
                                        "file is unchanged" % (rel_clean, serr))
                continue
        elif rel_clean.endswith(".json"):
            try:
                json.loads(buffer)
            except Exception as jexc:
                if problems_out is not None:
                    problems_out.append("edit to '%s': patched JSON is invalid: "
                                        "%s - edit reverted, the file is "
                                        "unchanged" % (rel_clean, jexc))
                continue
        dest = (wt_dir / rel_clean).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(dest, buffer)
        written.append(rel_clean)
    return written


def apply_file_blocks(wt_dir, response_text, allowed_files, problems_out=None):
    wt_dir = Path(wt_dir)
    cleaned = re.sub(r"<think>.*?</think>", "", response_text, flags=re.DOTALL).strip()
    written = []
    for rel_path, content in FILE_BLOCK_RE.findall(cleaned):
        rel_clean = rel_path.strip()
        if rel_clean not in allowed_files:
            continue
        dest = (wt_dir / rel_clean).resolve()
        if not str(dest).startswith(str(wt_dir.resolve())):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(dest, content + ("\n" if not content.endswith("\n") else ""))
        written.append(rel_clean)
    # T71 (§21): surgical <edit> hunks ride alongside the full-file blocks.
    written.extend(_apply_edit_blocks(wt_dir, cleaned, allowed_files, problems_out))
    # Fallback: standard fenced block on a single-file ticket.
    if not written and len(allowed_files) == 1:
        fenced = re.findall(r"```(?:python)?\n(.*?)\n```", cleaned, flags=re.DOTALL)
        if fenced:
            rel_clean = next(iter(allowed_files))
            dest = (wt_dir / rel_clean).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dest, max(fenced, key=len) + "\n")
            written.append(rel_clean)
    return written


def snapshot_attempt(wt_dir, ticket, temp, try_no):
    """Save this attempt's scope-file contents under .harness_attempts/ (§3.2).

    Returns the worktree-relative snapshot dir path (recorded as
    AttemptRecord["files"]); the dir is excluded from commits and from
    per-temp `git clean`.
    """
    wt_dir = Path(wt_dir)
    rel_dir = Path(ATTEMPTS_DIR) / ticket["id"] / f"{temp}-{try_no}"
    snap_dir = wt_dir / rel_dir
    snap_dir.mkdir(parents=True, exist_ok=True)
    for rel in ticket["scope_files"]:
        p = wt_dir / rel
        if p.exists():
            dest = snap_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dest, p.read_text(encoding="utf-8"))
    return rel_dir.as_posix()


def parse_failure_keys(out):
    """Test node ids from FAILED/ERROR lines (regression-gate keys, §3.5.3)."""
    keys = set()
    for ln in out.splitlines():
        m = re.match(r"^(?:FAILED|ERROR)\s+(\S+)", ln.strip())
        if m:
            keys.add(m.group(1))
    return keys


def capture_regression_baseline(cfg, wt_dir, ticket, timeout=180):
    """Baseline failure keys from verify.regression_cmd in the pristine worktree.

    Returns None when the gate is disabled (regression_cmd null) - then the
    scoped gate alone decides (§3.5.3).
    """
    reg_cmd = cfg.get("verify", {}).get("regression_cmd")
    if not reg_cmd:
        return None
    _, out = run_cmd(reg_cmd, cwd=wt_dir, shell=True, env=verify_env(wt_dir), timeout=timeout)
    return parse_failure_keys(out)


def _full_suite_checkpoint_cmd(wt_dir):
    """T67 (§3.5.3 sibling): normalize the periodic full-suite command.

    Same broken-symlink gate as run_scoped_verify (§14.10): the venv
    interpreter is rewritten to sys.executable only inside a repo
    checkout whose .venv/bin/python is missing; a non-repo cwd passes
    the command through byte-identical.
    """
    cmd = FULL_SUITE_CMD
    if Path(str(wt_dir)).joinpath(".git").exists():
        import architect_compiler  # lazy: keeps the documented dep order intact
        cmd = architect_compiler.normalize_verify_cmd(cmd, wt_dir)
    return cmd


def _full_suite_failure_keys(wt_dir, timeout=180):
    """Failure keys of one full-suite checkpoint run (T67, §3.5.3
    sibling). Read-only: checkpoints never block or roll back commits."""
    cmd = _full_suite_checkpoint_cmd(wt_dir)
    _, out = run_cmd(cmd, cwd=wt_dir, shell=True,
                     env=verify_env(wt_dir), timeout=timeout)
    return parse_failure_keys(out)


def _report_full_suite_checkpoint(regressions, since, end_of_pass=False):
    """Print the checkpoint record; regressions vs the pristine
    baseline are reported, never acted upon (§3.5.3 sibling, T67)."""
    where = "end of pass: " if end_of_pass else ""
    if regressions:
        msg = (f"[checkpoint] {where}REGRESSION: newly failing tests vs "
               f"pristine baseline: {', '.join(sorted(regressions))} "
               f"({since} ticket(s) since last checkpoint)")
    else:
        msg = (f"[checkpoint] {where}full suite clean "
               f"({since} ticket(s) since last checkpoint)")
    print(msg)
    log_harness_event(msg)  # T92 (§42): bounded domain event log


def select_top(attempts):
    """Most passed_count; ties broken by latest attempt (§3.2.4)."""
    best = None
    for rec in attempts:
        if best is None or rec.get("passed_count", 0) >= best.get("passed_count", 0):
            best = rec
    return best


def select_complement(attempts, top):
    """Highest-passing draft complementary to the top snapshot.

    pytest -q never lists passed test ids, so "passes tests the top draft
    missed" is operationalized as a different failure fingerprint (a
    different assertion surface) with passed_count > 0; ties -> latest.
    """
    if top is None:
        return None
    best = None
    for rec in attempts:
        if rec is top:
            continue
        if rec.get("passed_count", 0) <= 0:
            continue
        if rec.get("fingerprint") == top.get("fingerprint"):
            continue
        if best is None or rec.get("passed_count", 0) >= best.get("passed_count", 0):
            best = rec
    return best


def summarize_temp_failures(cfg, temp, failure_logs):
    """§3.2.3: planner reflection - 3-bullet root cause + 3 alternate strategies.

    Printed live with a [reflect] prefix and injected into the fresh context;
    never per-test micromanagement. Falls back to the clipped raw tail when
    the planner call fails.
    """
    combined = "\n---\n".join(f"Try {i}: {err[-900:]}" for i, err in enumerate(failure_logs, 1))
    prompt = (
        f"Concisely diagnose why these {len(failure_logs)} coding attempts failed "
        f"at temperature={temp}. Return: (1) a 3-bullet structural root-cause "
        "diagnosis, then (2) 3 distinct high-level alternate strategies "
        "(architectural alternatives, not per-test micromanagement) for the next round:\n\n"
        + combined
    )
    ensure_server(cfg, "planner_and_triage")
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    try:
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        summary = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        print(f"[reflect] temp={temp} root-cause diagnosis + alternate strategies:\n{summary}")
        return summary
    except Exception as exc:
        print(f"[reflect] temp={temp}: planner summary unavailable ({exc}); using raw failure tail")
        return boa.clip(combined, 0, cfg["clipping"]["result_tail"])


def _restore_top_snapshot(cfg, wt_dir, ticket, top):
    wt_dir = Path(wt_dir)
    snap = wt_dir / top.get("files", "")
    for rel in ticket["scope_files"]:
        p = snap / rel
        if p.exists():
            atomic_write(wt_dir / rel, p.read_text(encoding="utf-8"))
    committed, detail = commit_scope(
        wt_dir, ticket,
        message=f"boa(synthesis): {ticket['id']} top snapshot restored",
    )
    return True, (f"restored top snapshot (temp={top['temp']}, try={top['try']}, "
                  f"passed={top['passed_count']}) ({detail})")


def synthesize_best_boilerplate(cfg, wt_dir, ticket, attempts):
    """§3.2.4 / spec §3A.2: merge complementary drafts or restore the top snapshot.

    The result is path-scoped committed (`boa(synthesis): ...`) so it survives
    per-temp worktree resets and becomes the on-disk starting point for the
    next attempt and any re-scoped sub-tickets (§3.3).
    """
    wt_dir = Path(wt_dir)
    top = select_top(attempts)
    if top is None or top.get("passed_count", 0) <= 0:
        return False, "no partial progress; nothing to synthesize"
    comp = select_complement(attempts, top)
    if comp is None:
        return _restore_top_snapshot(cfg, wt_dir, ticket, top)

    def _draft_text(rec):
        snap = wt_dir / rec.get("files", "")
        parts = []
        for rel in ticket["scope_files"]:
            p = snap / rel
            if p.exists():
                parts.append(f'<file path="{rel}">\n{p.read_text(encoding="utf-8")}\n</file>')
        return "\n\n".join(parts)

    prompt = (
        f"Two coding attempts for ticket {ticket['id']} each pass a different subset "
        "of the tests (complementary drafts). Merge their passing logic into ONE "
        "valid, syntax-checked Python starting boilerplate for the scope files "
        "below. Output the complete merged files as <file path=...> blocks.\n\n"
        f"=== Top draft (temp={top['temp']}, try={top['try']}, passed={top['passed_count']}) ===\n"
        f"{_draft_text(top)}\n\n"
        f"=== Complementary draft (temp={comp['temp']}, try={comp['try']}, passed={comp['passed_count']}) ===\n"
        f"{_draft_text(comp)}"
    )
    ensure_server(cfg, "planner_and_triage")
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    try:
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        written = apply_file_blocks(wt_dir, raw, set(ticket["scope_files"]))
        broken = []
        for rel in written:
            ok, serr = boa.syntax_gate((wt_dir / rel).read_text(encoding="utf-8"))
            if not ok:
                broken.append(f"{rel}: {serr}")
        if written and not broken:
            committed, detail = commit_scope(
                wt_dir, ticket, message=f"boa(synthesis): {ticket['id']} merged draft",
            )
            return True, f"merged complementary drafts into boilerplate ({detail})"
    except Exception:
        pass
    return _restore_top_snapshot(cfg, wt_dir, ticket, top)


def attach_scorecard(ticket, attempts):
    """Persist the §3.1 scorecard summaries + high-water mark onto the ticket dict."""
    ticket["_attempts"] = [
        {"temp": a.get("temp"), "try": a.get("try"), "passed": a.get("passed"),
         "passed_count": a.get("passed_count", 0),
         "failed_count": a.get("failed_count", 0),
         "error_count": a.get("error_count", 0),
         "fingerprint": a.get("fingerprint", ""),
         "files": a.get("files", "")}
        for a in attempts
    ]
    best = None
    for a in attempts:
        if best is None or a.get("passed_count", 0) >= best.get("passed_count", 0):
            best = a
    if best is not None:
        ticket["best_passed_count"] = best.get("passed_count", 0)
        ticket["high_water"] = {"temp": best.get("temp"), "try": best.get("try")}
    return ticket


def _verify_test_paths(verify_cmd):
    """Repo-relative test paths referenced by a verify_cmd (T61).

    Tokenizes ``.venv/bin/python -m pytest <paths...> [flags]``: collection
    stops at the first flag token. Returns [] when no pytest invocation is
    found (callers treat that as vacuous).
    """
    tokens = str(verify_cmd or "").split()
    try:
        idx = tokens.index("pytest")
    except ValueError:
        return []
    paths = []
    for tok in tokens[idx + 1:]:
        if tok.startswith("-"):
            break
        paths.append(tok)
    return paths


def _nonexec_lines(source):
    """Lines that are not Python-executable (the proven t55/t60 heuristic).

    Blank/comment lines, docstring lines (a single-line docstring never
    fires a line event - it is data compiled into the code object) plus
    every fragment of a multi-line STRING token (e.g. the dashboard HTML
    template) are skipped when measuring coverage.
    """
    skip = set()
    for i, ln in enumerate(source.splitlines(), 1):
        s = ln.strip()
        if not s or s.startswith("#"):
            skip.add(i)
    try:
        import io
        import tokenize
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.STRING and tok.end[0] > tok.start[0]:
                skip.update(range(tok.start[0], tok.end[0] + 1))
    except Exception:
        pass
    try:
        tree = ast.parse(source)
    except SyntaxError:
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    skip.add(body[0].lineno)
    return skip


def _statement_spans(source):
    """(start, end) line spans of every ast.stmt node in ``source``."""
    tree = ast.parse(source)
    return [(n.lineno, n.end_lineno) for n in ast.walk(tree)
            if isinstance(n, ast.stmt)]


def _enclosing_span(spans, line):
    """Innermost statement span containing ``line``; None when absent."""
    best = None
    for s, e in spans:
        if s <= line <= e and (best is None or (e - s) < (best[1] - best[0])):
            best = (s, e)
    return best


def _red_first_precheck(wt_dir, ticket, cfg, runner):
    """T61 (§7): mechanical red-first gate - runs before any implementer
    token is spent.

    The ticket's verify_cmd test files must exist on disk inside the
    worktree and fail red (rc != 0); a ticket whose tests are missing or
    already green blocks execution with a plain-English message. Enforced
    only under the real runner (identity guard vs ``_REAL_RUN_CMD``) and
    never for polish_only mode. Returns (ok, detail).
    """
    if runner is not _REAL_RUN_CMD:
        return True, "red-first precheck skipped (injected runner seam)"
    if cfg.get("polish_only"):
        return True, "red-first precheck skipped (polish_only mode)"
    paths = _verify_test_paths(ticket.get("verify_cmd", ""))
    if not paths:
        return True, ("red-first precheck skipped (no test paths parsed "
                      "from verify_cmd)")
    missing = [p for p in paths if not (Path(wt_dir) / p).exists()]
    if missing:
        return False, ("Red-first gate: " + ", ".join(missing)
                       + " (referenced by " + str(ticket.get("id", "?"))
                       + "'s verify_cmd) do not exist yet. Write the failing "
                         "tests first and commit them before running the "
                         "implementer.")
    cto = cfg.get("runtime", {}).get("cmd_timeout_sec", 180)
    rc, _out = run_scoped_verify(wt_dir, ticket, timeout=cto)
    if rc == 0:
        return False, ("Red-first gate: " + str(ticket.get("id", "?"))
                       + "'s tests already pass (rc=0). Red-first TDD "
                         "requires failing tests before implementation - "
                         "revert the implementation or fix the tests.")
    return True, ("red-first precheck passed: %d test file(s) exist and fail "
                  "red (rc=%d)" % (len(paths), rc))


def _line_coverage_gate(wt_dir, ticket, cfg, runner, coverage_runner=None):
    """T61 (§7): native stdlib trace coverage gate - blocks the commit.

    Measures 100% coverage of the ticket's added/changed executable lines
    in its runtime .py scope_files by re-running the scoped pytest suite
    in-process under sys.settrace (the proven t55/t56/t60 mechanism, now
    owned by the harness). Added lines come from ``git diff -U0 HEAD``
    plus untracked files (all lines). Enforced only under the real runner
    (identity guard vs ``_REAL_RUN_CMD``) and only when the
    ``enforce_line_coverage`` config flag is true; ``coverage_runner`` is
    the injectable seam for the traced run. Returns (ok, detail).
    """
    if runner is not _REAL_RUN_CMD:
        return True, "coverage gate skipped (injected runner seam)"
    if not cfg.get("enforce_line_coverage", True):
        return True, "coverage gate skipped (enforce_line_coverage disabled)"
    wt = Path(wt_dir)
    cto = cfg.get("runtime", {}).get("cmd_timeout_sec", 180)
    targets = []
    for rel in ticket.get("scope_files", []) or []:
        rel = str(rel)
        if not rel.endswith(".py") or rel.startswith("tests/"):
            continue
        if rel.rsplit("/", 1)[-1].startswith("test_"):
            continue
        if (wt / rel).is_file():
            targets.append(rel)
    if not targets:
        return True, ("coverage gate: no runtime .py targets in scope_files "
                      "(vacuous pass)")
    test_paths = _verify_test_paths(ticket.get("verify_cmd", ""))
    if not test_paths:
        return True, ("coverage gate: no test paths parsed from verify_cmd "
                      "(vacuous pass)")
    rc, _out = runner(["git", "rev-parse", "HEAD"], cwd=str(wt), timeout=cto)
    if rc != 0:
        return False, ("coverage gate: could not read worktree git state "
                       "(git rev-parse HEAD failed)")
    added = {}
    for rel in targets:
        lines_added = set()
        st_rc, st_out = runner(["git", "status", "--porcelain", "--", rel],
                               cwd=str(wt), timeout=cto)
        status = ([ln for ln in (st_out or "").splitlines() if ln.strip()]
                  if st_rc == 0 else [])
        if any(ln.startswith("??") for ln in status):
            content = (wt / rel).read_text(encoding="utf-8",
                                           errors="replace")
            lines_added = set(range(1, len(content.splitlines()) + 1))
        elif status:
            d_rc, d_out = runner(["git", "diff", "-U0", "HEAD", "--", rel],
                                 cwd=str(wt), timeout=cto)
            if d_rc == 0:
                for m in re.finditer(
                        r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@",
                        d_out or "", re.M):
                    start = int(m.group(1))
                    count = int(m.group(2) or 1)
                    lines_added.update(range(start, start + count))
        added[rel] = lines_added
    runner_ = coverage_runner or runner
    cov_rc, cov_out = runner_(
        [".venv/bin/python", "-c", _COVERAGE_SNIPPET, *test_paths],
        cwd=str(wt), timeout=COVERAGE_TIMEOUT_SEC, env=verify_env(str(wt)))
    if cov_rc != 0:
        return False, ("coverage gate: the traced test run failed "
                       "(rc=%d)" % cov_rc)
    payload = None
    for ln in (cov_out or "").splitlines():
        if ln.startswith(_COV_SENTINEL):
            payload = ln[len(_COV_SENTINEL):]
            break
    try:
        covered = json.loads(payload) if payload is not None else None
    except ValueError:
        covered = None
    if not isinstance(covered, dict):
        return False, "coverage gate: could not parse traced coverage output"
    missing = []
    total_req = 0
    for rel in targets:
        lines_added = added.get(rel) or set()
        if not lines_added:
            continue
        content = (wt / rel).read_text(encoding="utf-8", errors="replace")
        try:
            spans = _statement_spans(content)
        except SyntaxError:
            continue
        skip = _nonexec_lines(content)
        key = os.path.realpath(str(wt / rel))
        cov_lines = set(covered.get(key) or covered.get(str(wt / rel)) or ())
        for ln_no in sorted(lines_added - skip):
            total_req += 1
            if ln_no in cov_lines:
                continue
            span = _enclosing_span(spans, ln_no)
            if span and any(x in cov_lines
                            for x in range(span[0], span[1] + 1)):
                continue  # fragment of an executed statement
            missing.append("%s:%d" % (rel, ln_no))
    if missing:
        return False, ("coverage gate: %d added executable line(s) "
                       "uncovered:\n" % len(missing)
                       + "\n".join(missing[:40]))
    return True, ("coverage gate: 100%% of %d added executable line(s) "
                  "covered" % total_req)


def _ticket_budget_hit(cfg, ticket, t0, tok):
    """T88 (§38): plain-English budget-breach line, or '' when within cap.

    Per-ticket runaway budgets (max_ticket_minutes / max_ticket_tokens,
    presence-conditional top-level config keys): a ticket that blows
    either cap is marked blocked and the queue moves on to the next
    ticket. 0 tokens means unlimited; missing keys keep the 15-minute /
    unlimited defaults. Total (never raises)."""
    minutes = cfg.get("max_ticket_minutes", 15) if isinstance(cfg, dict) else 15
    if not isinstance(minutes, int) or isinstance(minutes, bool):
        minutes = 15
    if minutes > 0 and (_monotonic() - t0) > minutes * 60:
        return ("Ticket %s exceeded its %d-minute budget \u2014 marking "
                "blocked and advancing to next ticket"
                % (ticket.get("id", "?"), minutes))
    cap = cfg.get("max_ticket_tokens", 0) if isinstance(cfg, dict) else 0
    if not isinstance(cap, int) or isinstance(cap, bool):
        cap = 0
    if cap > 0 and (int(tok.get("prompt", 0))
                    + int(tok.get("completion", 0))) > cap:
        return ("Ticket %s exceeded its %d-token budget \u2014 marking "
                "blocked and advancing to next ticket"
                % (ticket.get("id", "?"), cap))
    return ""


def _implementer_read_round(reply, wt_dir):
    """T94 (§44): the bounded one-round read-only inspection block.

    When the implementer's reply carries a <read_request>, fulfill it
    through the architect_compiler read helpers (write_guard sandbox
    enforced inside read_workspace_slice; policy refusals become inline
    notes the model can correct against) and return the grounded
    <workspace_read_result> user block; None when there is no request
    or anything goes wrong - never raises, so a broken protocol simply
    degrades to the frozen no-blocks path. The lazy import keeps the
    §1 module boundary.
    """
    try:
        import architect_compiler as _ac
        request = _ac.extract_read_request(reply)
        if request is None:
            return None
        return _ac.format_read_result_block(request, str(wt_dir))
    except Exception:
        return None


def _repo_context_blob(cfg, wt_dir, ticket):
    """T94 (§44): the ticket's repo-map context blob.

    Prefers the cached T93 1-hop AST symbol subgraph around the
    ticket's scope_files (unrelated modules never leak into the
    context) and falls back cleanly to the full T4 build_repo_map dump
    when scope_files is empty, the subgraph query yields nothing, or
    the query fails. Returns None when the repo map is disabled.
    """
    rm_cfg = cfg.get("context", {}).get("repo_map", {})
    if not rm_cfg.get("enabled", False):
        return None
    scope = [str(f) for f in (ticket.get("scope_files") or [])
             if str(f).strip()]
    if scope:
        try:
            blob = repo_map.query_relevant_subgraph(
                wt_dir, scope, max_hops=1, max_chars=4000)
        except Exception:
            blob = ""
        if blob:
            return blob
    return repo_map.build_repo_map(
        wt_dir,
        include_globs=rm_cfg.get("include_globs", ["*.py"]),
        exclude_dirs=rm_cfg.get("exclude_dirs", []),
        max_chars=rm_cfg.get("max_chars", 12000),
    )


def execute_ticket(cfg, wt_dir, ticket, telemetry=None, manifest_data=None):
    """Frozen contract (T5): (ok, detail, attempts) for one ticket.

    attempts is a list of AttemptRecord dicts (§3.1): temp, try, passed,
    passed_count, failed_count, skipped_count, error_count, fingerprint,
    output (clipped), files (snapshot dir). Escalation (§3.2), synthesis
    (§3.2.4), the primitives' wiring (§3.5) and cutoff halting are all here.

    v3.6 additions (both backward-compatible): the optional ``telemetry``
    dict keyword (§17.4) is filled with prompt_tokens / completion_tokens /
    elapsed_sec / peak_gpu_temp_c on the normal exits; the §16.2
    context-budget gate may decompose an over-budget or stalled ticket into
    surgical sub-steps before/while escalating.

    T65 (§14.18): the optional ``manifest_data`` keyword is handed to
    commit_scope on every verify-pass commit, so the ticket's done-status
    and result summary ride the SAME atomic per-ticket commit as the scope
    files (frozen callers keep the legacy shape).
    """
    _t0 = _monotonic()
    _tok = {"prompt": 0, "completion": 0}
    _peak = [get_gpu_temp(cfg)]

    def _fill_telemetry():
        if telemetry is None:
            return
        telemetry["prompt_tokens"] = _tok["prompt"]
        telemetry["completion_tokens"] = _tok["completion"]
        telemetry["elapsed_sec"] = round(_monotonic() - _t0, 3)
        telemetry["peak_gpu_temp_c"] = _peak[0]

    wt_dir = Path(wt_dir)
    if runtime_stop_requested(cfg):
        return False, "Halted: stop_requested in runtime overlay.", []
    clipping = cfg["clipping"]
    zero_skip = cfg["verify"]["zero_skip_patterns"]
    temps = cfg["escalation"]["temperatures"]
    tries = cfg["escalation"]["tries_per_temp"]
    cto = cfg["runtime"]["cmd_timeout_sec"]
    attempts = []

    # 1. Pre-check shortcut: scope files already present and scoped verify passes.
    if all((wt_dir / f).exists() for f in ticket["scope_files"]):
        pre_rc, pre_out = run_scoped_verify(wt_dir, ticket, timeout=cto)
        pre = boa.parse_verify_output(pre_rc, pre_out, zero_skip)
        if pre["passed"]:
            committed, detail = commit_scope(
                wt_dir, ticket, timeout=cto, manifest_data=manifest_data,
                result_summary=("Already verified on branch "
                                "(pre-check shortcut, 0 LLM tokens)."))
            _fill_telemetry()
            return True, f"Already verified on branch (0 LLM tokens used) ({detail})", []

    # T61 (§7): mechanical red-first gate - the ticket's verify_cmd test
    # files must exist and fail red before any implementer token is spent
    # (the real-runner identity guard + polish_only exemption live in the
    # helper, so unit tests with injected seams fall through unchanged).
    rf_ok, rf_detail = _red_first_precheck(wt_dir, ticket, cfg, run_cmd)
    if not rf_ok:
        _fill_telemetry()
        return False, rf_detail, []

    # §16.2 context-budget gate: an over-budget prompt is decomposed into
    # surgical sub-steps BEFORE any implementer token is spent.
    budget = cfg["escalation"].get("max_implementer_tokens", 16000)
    probe_messages = build_ticket_prompt(cfg, wt_dir, ticket,
                                         polish_only=bool(cfg.get("polish_only")))
    estimated = estimate_prompt_tokens(probe_messages)
    if estimated > budget:
        sub_steps = decompose_ticket(cfg, wt_dir, ticket)
        if sub_steps:
            ok, detail, sub_attempts = _run_substeps(
                cfg, wt_dir, ticket, sub_steps,
                reason="prompt budget %d > %d" % (estimated, budget),
                tok=_tok, manifest_data=manifest_data)
            attempts.extend(sub_attempts)
            _fill_telemetry()
            return ok, detail, attempts

    role = ticket.get("role") or "implementer"
    if role not in config.REQUIRED_ROLES:
        print(f"[warn] ticket {ticket.get('id')}: unknown role {role!r}; "
              "falling back to implementer")
        role = "implementer"
    impl_url, impl_model = config.resolve_endpoint(cfg, role)
    ensure_server(cfg, role)
    baseline = capture_regression_baseline(cfg, wt_dir, ticket, timeout=cto)

    # T94 (§44): the cached 1-hop AST subgraph around the ticket's scope
    # files, with the clean T4 build_repo_map fallback inside the helper.
    repo_blob = _repo_context_blob(cfg, wt_dir, ticket)

    rolling_summary = ""
    last_error = ""
    best = None  # {temp, try, passed_count} high-water mark (§3.2.5)
    temp_failures = []
    edit_sigs = []  # T92 (§42): cross-temperature edit signatures

    for temp in temps:
        if past_cutoff(cfg):
            return False, "Halted due to cutoff time during temperature escalation.", attempts
        run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir, timeout=cto)
        # T88 (§38): the changelog + runtime overlay are harness-owned
        # untracked artifacts - exclude them so the per-attempt reset can
        # never wipe mid-pass progress.
        run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ATTEMPTS_DIR,
                 "-e", "CHANGELOG.md", "-e", ".harness_runtime.json"],
                cwd=wt_dir, timeout=cto)
        messages = build_ticket_prompt(cfg, wt_dir, ticket,
                                       prior_summary=rolling_summary, repo_map_blob=repo_blob,
                                       polish_only=bool(cfg.get("polish_only")))
        temp_failures = []
        prev_fp = ""

        for try_no in range(1, tries + 1):
            # T94 (§44): at most one read-only inspection round per attempt.
            read_round_used = False
            if runtime_stop_requested(cfg):
                return False, "Halted: stop_requested in runtime overlay.", attempts
            if past_cutoff(cfg):
                return False, "Halted due to cutoff time during temperature escalation.", attempts
            # T88 (§38): per-ticket runaway budget guard - a ticket that
            # blows its time or token cap is marked blocked and the queue
            # moves on to the next ticket.
            budget_hit = _ticket_budget_hit(cfg, ticket, _t0, _tok)
            if budget_hit:
                _fill_telemetry()
                return False, budget_hit, attempts
            thermal_guard(cfg)
            with midstream_thermal_watch(cfg, _THERMAL_WATCH_ROOT[0] or wt_dir):
                reply = chat_completion(impl_url, impl_model, messages, temperature=temp,
                                        timeout=cfg["runtime"]["chat_timeout_sec"])
            _tok["prompt"] += estimate_prompt_tokens(messages)
            _tok["completion"] += boa.estimate_token_count(reply or "")
            _sample = get_gpu_temp(cfg)
            if _sample is not None:
                _peak[0] = _sample if _peak[0] is None else max(_peak[0], _sample)
            # T94 (§44): bounded one-round read-only implementer inspection
            # - a <read_request> in the reply is fulfilled once per attempt
            # through the compiler's sandboxed helpers; zero extra calls
            # without a request; the helper never raises, so a broken
            # protocol degrades to the frozen no-blocks path below.
            if role == "implementer" and not read_round_used:
                read_block = _implementer_read_round(reply, wt_dir)
                if read_block is not None:
                    read_round_used = True
                    messages.append({"role": "assistant", "content": reply})
                    messages.append({"role": "user", "content": read_block})
                    _tok["prompt"] += estimate_prompt_tokens(messages)
                    with midstream_thermal_watch(
                            cfg, _THERMAL_WATCH_ROOT[0] or wt_dir):
                        reply = chat_completion(
                            impl_url, impl_model, messages, temperature=temp,
                            timeout=cfg["runtime"]["chat_timeout_sec"])
                    _tok["completion"] += boa.estimate_token_count(reply or "")
            problems = []
            written = apply_file_blocks(wt_dir, reply, set(ticket["scope_files"]),
                                        problems_out=problems)
            if not written:
                if problems:
                    # T71 (§21): plain-English edit rejections feed the retry
                    err = "Edit blocks rejected: " + "; ".join(problems)
                else:
                    err = "Model produced no valid <file path=...> blocks for scope_files."
                attempts.append({"temp": temp, "try": try_no, "passed": False,
                                 "passed_count": 0, "failed_count": 0, "skipped_count": 0,
                                 "error_count": 0, "fingerprint": "", "output": err, "files": ""})
                temp_failures.append(err)
                last_error = err
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": f"Error: {err} Output complete files in <file> tags."})
                continue

            # §3.5.2 syntax pre-gate: broken source never reaches pytest (<1ms).
            broken = []
            for rel in written:
                if rel.endswith(".py"):
                    ok, serr = boa.syntax_gate((wt_dir / rel).read_text(encoding="utf-8"))
                    if not ok:
                        broken.append(f"{rel}: {serr}")
                elif rel.endswith(".json"):
                    try:
                        json.loads((wt_dir / rel).read_text(encoding="utf-8"))
                    except Exception as jexc:
                        broken.append(f"{rel}: JSON error: {jexc}")
            if broken:
                err = "SyntaxError: " + "; ".join(broken)
                attempts.append({"temp": temp, "try": try_no, "passed": False,
                                 "passed_count": 0, "failed_count": 0, "skipped_count": 0,
                                 "error_count": 0, "fingerprint": "", "output": err,
                                 "files": snapshot_attempt(wt_dir, ticket, temp, try_no)})
                temp_failures.append(err)
                last_error = err
                print(f"  [fail] temp={temp}, try {try_no}/{tries}: {err}")
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": f"Error: {err}\nFix the syntax and output complete <file> blocks."})
                continue

            snap = snapshot_attempt(wt_dir, ticket, temp, try_no)
            rc, out = run_scoped_verify(wt_dir, ticket, timeout=cto)
            parsed = boa.parse_verify_output(rc, out, zero_skip)
            eff_out = out
            if parsed["violation"]:
                eff_out = parsed["violation"] + " (tests skipped instead of running):\n" + out
            rec = {"temp": temp, "try": try_no, "passed": parsed["passed"],
                   "passed_count": parsed["passed_count"], "failed_count": parsed["failed_count"],
                   "skipped_count": parsed["skipped_count"], "error_count": parsed["error_count"],
                   "fingerprint": "", "files": snap,
                   "output": boa.clip_pytest_output(eff_out, clipping["pytest_head"],
                                                    clipping["pytest_tail"])}
            if not parsed["passed"]:
                rec["fingerprint"] = boa.failure_fingerprint(eff_out)
            attempts.append(rec)
            if best is None or rec["passed_count"] > best["passed_count"]:
                best = {"temp": temp, "try": try_no, "passed_count": rec["passed_count"]}

            if parsed["passed"]:
                # §3.5.3 regression gate: only NEW failures vs baseline block the commit.
                if baseline is not None:
                    _, reg_out = run_cmd(cfg["verify"]["regression_cmd"], cwd=wt_dir, shell=True,
                                         env=verify_env(wt_dir), timeout=cto)
                    regressions = parse_failure_keys(reg_out) - baseline
                    if regressions:
                        rec["passed"] = False
                        rec["fingerprint"] = boa.failure_fingerprint(eff_out + reg_out)
                        reg_msg = ("REGRESSION: newly failing tests vs baseline: "
                                   + ", ".join(sorted(regressions)))
                        rec["output"] = boa.clip_pytest_output(
                            reg_msg + "\n" + rec["output"],
                            clipping["pytest_head"], clipping["pytest_tail"])
                        temp_failures.append(reg_msg)
                        last_error = reg_msg
                        print(f"  [fail] temp={temp}, try {try_no}/{tries}: {reg_msg}")
                        messages.append({"role": "assistant", "content": reply})
                        messages.append({"role": "user",
                                         "content": f"{reg_msg}\nFix the regressed tests and output complete <file> blocks."})
                        continue
                # T61: native stdlib trace coverage gate - 100% of the
                # ticket's added/changed executable runtime lines must be
                # covered before the commit lands (real-runner identity
                # guard + enforce_line_coverage flag; injectable seam).
                cov_ok, cov_detail = _line_coverage_gate(
                    wt_dir, ticket, cfg, run_cmd,
                    coverage_runner=coverage_runner)
                if not cov_ok:
                    rec["passed"] = False
                    rec["fingerprint"] = boa.failure_fingerprint(cov_detail)
                    rec["output"] = boa.clip_pytest_output(
                        cov_detail + "\n" + rec["output"],
                        clipping["pytest_head"], clipping["pytest_tail"])
                    temp_failures.append(cov_detail)
                    last_error = cov_detail
                    print(f"  [fail] temp={temp}, try {try_no}/{tries}: {cov_detail}")
                    messages.append({"role": "assistant", "content": reply})
                    messages.append({"role": "user",
                                     "content": (cov_detail + "\nFix the "
                                                 "coverage gaps and output "
                                                 "complete <file> blocks.")})
                    continue
                committed, commit_detail = commit_scope(
                    wt_dir, ticket, timeout=cto, manifest_data=manifest_data,
                    result_summary=("Passed scoped verification and hygiene "
                                    "gates (temp=%s, try %d/%d)."
                                    % (temp, try_no, tries)))
                if committed:
                    note_ticket_completed()
                    hw = (f" [high-water temp={best['temp']}, try={best['try']}, "
                          f"passed={best['passed_count']}]")
                    _fill_telemetry()
                    return True, (f"Passed on temp={temp}, try {try_no}/{tries} "
                                  f"({commit_detail}){hw}"), attempts
                eff_out = f"VERIFY PASSED BUT COMMIT FAILED:\n{commit_detail}"
                rec["passed"] = False
                rec["fingerprint"] = boa.failure_fingerprint(eff_out)
                rec["output"] = boa.clip_pytest_output(eff_out, clipping["pytest_head"],
                                                       clipping["pytest_tail"])
                temp_failures.append(rec["output"])
                last_error = rec["output"]
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": f"Verification passed but commit failed:\n{commit_detail}\nRetry."})
                continue

            temp_failures.append(rec["output"])
            last_error = rec["output"]
            print(f"  [fail] temp={temp}, try {try_no}/{tries}:")
            print("\n".join(rec["output"].splitlines()[-6:]))
            if try_no < tries:
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": (f"Verification `{ticket['verify_cmd']}` failed "
                                             f"(try {try_no}/{tries} at temp={temp}):\n```\n{rec['output']}\n```\n"
                                             "Fix all errors and output complete <file> blocks.")})
            # §3.5.4 stuck-loop breaker: identical fingerprint twice at this temp.
            fp = rec["fingerprint"]
            if fp and fp == prev_fp:
                print(f"  [fingerprint] temp={temp}: identical failure signature on consecutive "
                      "attempts; breaking early to escalate.")
                break
            prev_fp = fp
            # T92 (§42): hash-based repeat-edit loop guard - the same
            # normalized patch + failure signature recurring across
            # attempts (any temperature) escalates early instead of
            # burning GPU tokens on the identical edit.
            sig = compute_edit_signature(
                _read_snapshot_contents(wt_dir, rec["files"]),
                rec["fingerprint"])
            if detect_repeat_edit_loop(edit_sigs, sig):
                loop_msg = ("Detected repeated identical patch on %s "
                            "\u2014 escalating early to save GPU time"
                            % ticket["id"])
                _log(loop_msg)
                log_harness_event(loop_msg)
                break
            if sig:
                edit_sigs.append(sig)

        # T88 (§38): post-loop budget guard - covers single-try configs
        # where the top-of-loop guard never gets a second iteration.
        budget_hit = _ticket_budget_hit(cfg, ticket, _t0, _tok)
        if budget_hit:
            _fill_telemetry()
            return False, budget_hit, attempts

        # §16.2 stall trigger: the first temperature exhausted with zero
        # passing progress -> try a surgical decomposition before escalating.
        if temp == temps[0] and not any(a.get("passed_count", 0) > 0
                                        for a in attempts):
            sub_steps = decompose_ticket(cfg, wt_dir, ticket)
            if sub_steps:
                ok, detail, sub_attempts = _run_substeps(
                    cfg, wt_dir, ticket, sub_steps,
                    reason="stalled at first temperature", tok=_tok,
                    manifest_data=manifest_data)
                attempts.extend(sub_attempts)
                if ok:
                    _fill_telemetry()
                    return True, detail, attempts

        # §3.2.3/§3.2.4 escalation boundary: reflect, then synthesize when partial.
        if temp != temps[-1]:
            print(f"  [escalate] temp={temp} exhausted; reflecting before the next temp...")
            summary = summarize_temp_failures(cfg, temp, temp_failures)
            rolling_summary = (rolling_summary + f"\n### Failures at temp={temp}\n" + summary).strip()[-3500:]
            if best is not None and best["passed_count"] > 0:
                synthesize_best_boilerplate(cfg, wt_dir, ticket, attempts)
            ensure_server(cfg, role)

    # Final failure: reflect + synthesize when partial progress exists (§3.2.3-4).
    if best is not None and best["passed_count"] > 0:
        summarize_temp_failures(cfg, temps[-1], temp_failures)
        synthesize_best_boilerplate(cfg, wt_dir, ticket, attempts)
    run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir, timeout=cto)
    # T88 (§38): keep the harness-owned untracked artifacts across the
    # final-failure reset (see the per-attempt clean above).
    run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ATTEMPTS_DIR,
             "-e", "CHANGELOG.md", "-e", ".harness_runtime.json"],
            cwd=wt_dir, timeout=cto)
    if attempts:
        _extract_lesson(cfg, wt_dir, ticket, attempts)
    note_ticket_completed()
    detail = last_error[-3000:]
    if best is not None:
        detail += (f"\n[high-water temp={best['temp']}, try={best['try']}, "
                   f"passed={best['passed_count']}]")
    _fill_telemetry()
    return False, detail, attempts


def _nonempty_str(v):
    return isinstance(v, str) and bool(v.strip())


def requeue_blocked_with_hints(cfg, wt_dir, manifest_data, pass_num):
    """§3.3: hints + AUTOMATIC STUCK-TICKET RE-SCOPING between passes.

    For every blocked ticket the planner_and_triage role returns strict JSON
    choosing EITHER a 4-bullet [Root-Cause Hint] OR a split into two smaller
    dependency-ordered sub-tickets (<parent>a -> <parent>b) sharing scope_files
    and starting from the synthesized Best-of-Attempts boilerplate on disk.
    Split-eligible: still blocked after Pass 1 with partial progress
    (best_passed_count > 0) or high complexity. Malformed verdicts fall back
    to hint-only; a split that fails revalidation is reverted.
    """
    # T73 (§23): the dynamic pass cap - open v1.0 criteria raise the
    # effective max_ticket_passes (never below the configured value).
    budget = compute_dynamic_run_budget(
        cfg, manifest_data, _read_vision_md(wt_dir))
    if pass_num >= budget["max_ticket_passes"] or past_cutoff(cfg):
        return False
    tickets = manifest_data["tickets"]
    blocked = [t for t in tickets if t.get("status") == "blocked"]
    if not blocked:
        return False
    ensure_server(cfg, "planner_and_triage")
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    clipping = cfg["clipping"]
    print(f"=== Pass {pass_num} finished with {len(blocked)} blocked ticket(s); "
          f"planner hints/re-scoping before Pass {pass_num + 1}... ===")

    for t in blocked:
        atts = t.get("_attempts", [])
        best_passed = t.get("best_passed_count", 0) or 0
        if not best_passed:
            best_passed = max((a.get("passed_count", 0) for a in atts), default=0)
        worst_failed = max((a.get("failed_count", 0) for a in atts), default=0)
        worst_total = max((a.get("passed_count", 0) + a.get("failed_count", 0)
                           + a.get("error_count", 0) for a in atts), default=0)
        force_split = worst_failed >= 8 or worst_total > 10  # §11.3 broad-failure threshold
        if best_passed > 0:
            # §3.3: synthesis before the requeue so the next pass starts from
            # the merged/top boilerplate already on disk.
            synthesize_best_boilerplate(cfg, wt_dir, t, t.get("_attempts", []))
        eligible = (pass_num >= 1 and not cfg.get("polish_only")
                    and (best_passed > 0 or force_split
                         or len(t.get("scope_files", [])) > 2
                         or len(t.get("notes", "")) > 800))
        err_tail = boa.clip(t.get("result", ""), 0, clipping["result_tail"])
        if eligible:
            prompt = (
                f"Ticket {t['id']} ({t['title']}) is still blocked after Pass {pass_num}.\n"
                f"Best attempt passed {best_passed} test(s); recent failure tail:\n```\n{err_tail}\n```\n"
                "Reply with strict JSON choosing ONE action:\n"
                '{"action": "hint", "hint": "4-bullet root-cause diagnosis + exact fix checklist"}\n'
                '{"action": "split", "reason": "...", "sub_a": "instructions to solve the first half '
                'of the assertions", "sub_b": "instructions to solve the second half"}\n'
                "A split replaces the ticket with two smaller dependency-ordered sub-tickets "
                "(<id>a then <id>b) sharing its scope_files, each starting from the "
                "best-of-attempts boilerplate already on disk."
            )
        else:
            prompt = (
                f"Ticket {t['id']} ({t['title']}) failed Pass {pass_num} with error:\n"
                f"```\n{err_tail}\n```\n"
                "Give a concise 4-bullet root-cause diagnosis and exact fix checklist so the "
                "next coding pass succeeds immediately."
            )
        try:
            raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                                  temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
            cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        except Exception:
            cleaned = ""
        hint_text = cleaned or err_tail
        verdict = None
        if eligible and cleaned:
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if m:
                try:
                    verdict = json.loads(m.group(0))
                except Exception:
                    verdict = None
        split = None
        if eligible and isinstance(verdict, dict):
            if verdict.get("action") == "split" \
                    and _nonempty_str(verdict.get("sub_a")) and _nonempty_str(verdict.get("sub_b")):
                split = verdict
            elif verdict.get("action") == "hint" and _nonempty_str(verdict.get("hint")):
                hint_text = verdict["hint"].strip()
        if eligible and force_split and split is None:
            # §11.3: broad failures must split - a hint-only, malformed, or
            # failed planner verdict is replaced by a synthesized fallback.
            split = {
                "action": "split",
                "reason": ("forced broad failure (%d failed / %d total tests)"
                           % (worst_failed, worst_total)),
                "sub_a": ("Forced split of %s (broad failure: %d failed, %d total). "
                          "Implement the first half of the failing assertions in the "
                          "scope files; keep everything else unchanged."
                          % (t["id"], worst_failed, worst_total)),
                "sub_b": ("Forced split part b of %s: implement the remaining failing "
                          "assertions from the parent failure tail, starting from the "
                          "Best-of-Attempts boilerplate on disk." % t["id"]),
            }

        if split is not None:
            idx = tickets.index(t)
            parent_id = t["id"]
            sa_id, sb_id = parent_id + "a", parent_id + "b"
            common = {
                "status": "pending",
                "scope_files": list(t.get("scope_files", [])),
                "spec_refs": list(t.get("spec_refs", [])),
                "verify_cmd": t.get("verify_cmd", ""),
            }
            sub_a = {"id": sa_id, "title": f"{t.get('title', '')} (part a)",
                     "depends_on": list(t.get("depends_on", [])),
                     "notes": (t.get("notes", "") + f"\n\n[Split part a of {parent_id}]: "
                               + split["sub_a"].strip()).strip(), **common}
            sub_b = {"id": sb_id, "title": f"{t.get('title', '')} (part b)",
                     "depends_on": [sa_id],
                     "notes": (t.get("notes", "") + f"\n\n[Split part b of {parent_id}]: "
                               + split["sub_b"].strip()).strip(), **common}
            original = list(tickets)
            tickets[idx:idx + 1] = [sub_a, sub_b]
            errs = config.validate_manifest(manifest_data, allow_subticket_suffix=True)
            if errs:
                tickets[:] = original  # revert; fall back to hint
                split = None
                print(f"[rescope] {parent_id} split reverted (manifest invalid: {'; '.join(errs)}); using hint")
            else:
                print(f"[rescope] {parent_id} split into {sa_id} -> {sb_id}: {split.get('reason', '')}")
                continue

        t["notes"] = (t.get("notes", "") + f"\n\n[hint] Root-Cause Hint (Pass {pass_num}):\n{hint_text}").strip()
        t["status"] = "pending"

    for t in tickets:
        if t.get("status") == "skipped_dep":
            t["status"] = "pending"
    return True


# ---------------------------------------------------------------------------
# §16.2 context budget + surgical sub-step decomposition (T40)
# ---------------------------------------------------------------------------

def estimate_prompt_tokens(prompt, scope_files=None, root=None):
    """Estimated tokens for one implementer prompt (§16.2 budget gate).

    ``prompt`` may be a string or a list of chat messages; ``scope_files``
    (relative to ``root``) add their on-disk contents when present. Pure
    counting on the boa estimator: no network, no subprocess.
    """
    if isinstance(prompt, str):
        parts = [prompt]
    else:
        parts = [str(m.get("content", "")) for m in prompt
                 if isinstance(m, dict)]
    total = sum(boa.estimate_token_count(p) for p in parts)
    if root is not None and scope_files:
        base = Path(root)
        for rel in scope_files:
            p = base / rel
            if p.is_file():
                try:
                    total += boa.estimate_token_count(
                        p.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    return total


def decompose_ticket(cfg, wt_dir, ticket):
    """§16.2: the planner decomposes an over-budget/stalled ticket into 2-4
    surgical sub-steps. Returns a list of sub-step dicts or None when the
    verdict is malformed/unavailable (the caller keeps normal escalation).
    """
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        files_blob = "\n".join("- " + f for f in ticket.get("scope_files", []))
        prompt = (
            f"Ticket {ticket.get('id')} ({ticket.get('title', '')}) exceeds the "
            f"implementer context budget or is stalled. Decompose it into 2-4 "
            f"surgical sub-steps. scope_files:\n{files_blob}\n"
            "Reply with strict JSON only:\n"
            '{"sub_steps": [{"id": "<parent-id>_s1", "instruction": "exact edit '
            'instruction", "files": ["subset of scope_files"], "line_range": '
            '"e.g. lines 40-80 or a function name"}]}\n'
            "Ids must match ^T\\d+_s\\d+$ and run sequentially from _s1."
        )
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp,
                              timeout=cfg["runtime"]["chat_timeout_sec"])
        cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL).strip()
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not m:
            return None
        verdict = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(verdict, dict):
        return None
    sub_steps = verdict.get("sub_steps")
    if not isinstance(sub_steps, list) or not sub_steps:
        return None
    scope = set(ticket.get("scope_files", []))
    validated = []
    for i, step in enumerate(sub_steps, 1):
        if not isinstance(step, dict):
            return None
        sid = step.get("id")
        if (not _nonempty_str(sid) or not SUBSTEP_ID_RE.fullmatch(sid)
                or sid != "%s_s%d" % (ticket.get("id"), i)):
            return None
        files = step.get("files")
        if not isinstance(files, list) or not files or not set(files) <= scope:
            return None
        instruction = step.get("instruction")
        if not _nonempty_str(instruction):
            return None
        validated.append({"id": sid, "instruction": instruction.strip(),
                          "files": list(files),
                          "line_range": str(step.get("line_range", "") or "")})
    return validated


def build_substep_prompt(cfg, wt_dir, ticket, substep, prior_summary=""):
    """§16.2: the minimal-slice prompt - only the sub-step's files plus the
    exact instruction/line-range; never the full scope-file dump."""
    wt_dir = Path(wt_dir)
    system_prompt = (
        "You are an autonomous software engineer executing one surgical "
        "sub-step of a larger ticket.\n"
        "Output ONLY complete updated files wrapped in exact XML tags:\n"
        '<file path="relative/path.py">\n...full file contents...\n</file>\n'
        "Edit only the files listed for this sub-step."
    )
    slices = []
    threshold = _chunk_threshold(cfg)
    chunked = False
    range_parsed = _parse_line_range(substep.get("line_range"))
    for rel in substep["files"]:
        p = wt_dir / rel
        if p.exists():
            body = p.read_text(encoding="utf-8")
            lines = body.splitlines()
            if len(lines) > threshold:
                # T71 (§21): oversized file -> range window (± margin) or head
                chunked = True
                if range_parsed:
                    start = range_parsed[0] - CHUNK_CONTEXT_MARGIN
                    end = range_parsed[1] + CHUNK_CONTEXT_MARGIN
                else:
                    start, end = 1, threshold
                slices.append(_render_chunked_file(rel, lines, start, end))
                continue
        else:
            body = "# New file"
        slices.append(f'<file path="{rel}">\n{body}\n</file>')
    range_hint = (f" Focus on {substep['line_range']}."
                  if substep.get("line_range") else "")
    if chunked:
        # T71 (§21): chunked mode mandates compact <edit> hunks
        system_prompt += CHUNKED_EDIT_INSTRUCTION
    user_parts = [
        f"## Sub-step {substep['id']} of ticket {ticket.get('id')}: "
        f"{ticket.get('title', '')}\n{substep['instruction']}{range_hint}",
        "## Files For This Sub-Step (Only Edit These)\n" + "\n\n".join(slices),
    ]
    if prior_summary:
        user_parts.append("## Prior Sub-Step Failures (Avoid Repeating)\n"
                          + prior_summary)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(p for p in user_parts if p.strip())},
    ]


def _failed_attempt(temp, try_no, err):
    return {"temp": temp, "try": try_no, "passed": False, "passed_count": 0,
            "failed_count": 0, "skipped_count": 0, "error_count": 0,
            "fingerprint": "", "output": err, "files": ""}


def _commit_substep_checkpoint(wt_dir, ticket, step, timeout=180):
    """T65 (§14.18): checkpoint-commit one passing sub-step onto the
    worktree branch (``checkpoint: <id>_sN``) before the next sub-step
    starts, so a retry or ``git reset --hard HEAD`` on a later sub-step
    never wipes earlier sub-steps' passing code. Best effort - the final
    umbrella commit still guards correctness, so a checkpoint failure
    never fails the ticket."""
    pseudo = {"id": step["id"],
              "title": "%s sub-step" % ticket.get("id", ""),
              "scope_files": list(step["files"])}
    return commit_scope(wt_dir, pseudo, message="checkpoint: %s" % step["id"],
                        timeout=timeout)


def _run_substeps(cfg, wt_dir, ticket, sub_steps, reason="", tok=None,
                  manifest_data=None):
    """Execute sub-steps sequentially with minimal-slice prompts; the full
    verify_cmd runs once at the end so the overarching suite stays green.
    T65 (§14.18): every passing sub-step is checkpoint-committed
    (``checkpoint: <id>_sN``) immediately, and a failing sub-step rolls
    the worktree back to the last checkpoint before the next one starts.
    Returns (ok, detail, attempts) in the frozen §3.1 record shape."""
    wt_dir = Path(wt_dir)
    temp = cfg["escalation"]["temperatures"][0]
    role = ticket.get("role") or "implementer"
    if role not in config.REQUIRED_ROLES:
        role = "implementer"
    impl_url, impl_model = config.resolve_endpoint(cfg, role)
    ensure_server(cfg, role)
    clipping = cfg["clipping"]
    zero_skip = cfg["verify"]["zero_skip_patterns"]
    cto = cfg["runtime"]["cmd_timeout_sec"]
    attempts = []
    prior_summary = ""
    for idx, step in enumerate(sub_steps, 1):
        if runtime_stop_requested(cfg) or past_cutoff(cfg):
            return False, "Halted during sub-step execution.", attempts
        thermal_guard(cfg)
        messages = build_substep_prompt(cfg, wt_dir, ticket, step,
                                        prior_summary=prior_summary)
        with midstream_thermal_watch(cfg, _THERMAL_WATCH_ROOT[0] or wt_dir):
            reply = chat_completion(impl_url, impl_model, messages, temperature=temp,
                                    timeout=cfg["runtime"]["chat_timeout_sec"])
        if tok is not None:
            tok["prompt"] += estimate_prompt_tokens(messages)
            tok["completion"] += boa.estimate_token_count(reply or "")
        problems = []
        written = apply_file_blocks(wt_dir, reply, set(step["files"]),
                                    problems_out=problems)
        err = ""
        if not written:
            if problems:
                # T71 (§21): plain-English edit rejections feed the retry
                err = (f"Sub-step {step['id']}: edit blocks rejected: "
                       + "; ".join(problems))
            else:
                err = f"Sub-step {step['id']}: no valid <file> blocks for {step['files']}."
        else:
            broken = []
            for rel in written:
                if rel.endswith(".py"):
                    ok, serr = boa.syntax_gate(
                        (wt_dir / rel).read_text(encoding="utf-8"))
                    if not ok:
                        broken.append(f"{rel}: {serr}")
            if broken:
                err = f"Sub-step {step['id']}: SyntaxError: " + "; ".join(broken)
        if err:
            attempts.append(_failed_attempt(temp, idx, err))
            prior_summary = (prior_summary + f"\n### {step['id']}: {err}"
                             ).strip()[-2000:]
            # T65 (§14.18): roll the broken edit back to the last passing
            # checkpoint so a retry never wipes earlier sub-steps'
            # committed code (best effort; inert under injected seams).
            run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir, timeout=cto)
            run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ATTEMPTS_DIR],
                    cwd=wt_dir, timeout=cto)
            continue
        # T65 (§14.18): checkpoint this passing sub-step immediately.
        _commit_substep_checkpoint(wt_dir, ticket, step, timeout=cto)
        attempts.append({"temp": temp, "try": idx, "passed": True,
                         "passed_count": 0, "failed_count": 0,
                         "skipped_count": 0, "error_count": 0,
                         "fingerprint": "", "files": "",
                         "output": f"sub-step {step['id']} applied "
                                   f"({', '.join(written)})"})
    # Final full-suite verification keeps the overarching suite green (§16.2).
    rc, out = run_scoped_verify(wt_dir, ticket, timeout=cto)
    parsed = boa.parse_verify_output(rc, out, zero_skip)
    rec = {"temp": temp, "try": len(sub_steps) + 1, "passed": parsed["passed"],
           "passed_count": parsed["passed_count"],
           "failed_count": parsed["failed_count"],
           "skipped_count": parsed["skipped_count"],
           "error_count": parsed["error_count"], "fingerprint": "",
           "files": "",
           "output": boa.clip_pytest_output(out, clipping["pytest_head"],
                                            clipping["pytest_tail"])}
    attempts.append(rec)
    suffix = f" ({reason})" if reason else ""
    if parsed["passed"]:
        committed, detail = commit_scope(
            wt_dir, ticket,
            message=f"boa(decompose): {ticket.get('id')} sub-steps applied",
            manifest_data=manifest_data,
            result_summary=("Decomposed into %d sub-step(s); full verify "
                            "passed." % len(sub_steps)))
        if committed:
            note_ticket_completed()
            return True, (f"Decomposed into {len(sub_steps)} sub-step(s){suffix}; "
                          f"full verify passed ({detail})"), attempts
        rec["passed"] = False
        rec["output"] = ("VERIFY PASSED BUT COMMIT FAILED: " + detail
                         + "\n" + rec["output"])
        return False, rec["output"][-3000:], attempts
    return False, rec["output"][-3000:], attempts


# ---------------------------------------------------------------------------
# §16.1 the 5-stage expansion lifecycle (T39)
# ---------------------------------------------------------------------------

def _load_expansion_state(wt_dir):
    p = Path(wt_dir) / EXPANSION_STATE_FILE
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"rounds": []}
    return (data if isinstance(data, dict) and isinstance(data.get("rounds"), list)
            else {"rounds": []})


def _save_expansion_state(wt_dir, state):
    atomic_write(Path(wt_dir) / EXPANSION_STATE_FILE, json.dumps(state, indent=2))


def _append_report_lines(wt_dir, lines):
    """Append live trace lines to MORNING_REPORT.md (created when absent)."""
    p = Path(wt_dir) / REPORT_FILENAME
    existing = p.read_text(encoding="utf-8") if p.is_file() else ""
    chunk = "\n".join(lines)
    if existing.strip():
        existing = existing.rstrip("\n") + "\n\n" + chunk + "\n"
    else:
        existing = chunk + "\n"
    atomic_write(p, existing)


def _append_round_trace(wt_dir, entry, round_num):
    lines = [f"### expansion_round_{round_num}_base {entry.get('base_sha', '')}",
             ""]
    for stage in EXPANSION_LIFECYCLE:
        lines.append("- %s: %s" % (stage,
                                   (entry.get("stages") or {}).get(stage, "-")))
    lines.append("")
    _append_report_lines(wt_dir, lines)


def plan_expansion(cfg, wt_dir, manifest_data, round_num):
    """§16.1 stage 1 (Plan): the planner drafts EXPANSION_ROADMAP.md plus the
    next milestone tickets, or declares saturation. A planner outage always
    saturates - scope is never expanded on a failed planner call."""
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        wt_dir = Path(wt_dir)
        arch = ""
        p = wt_dir / "ARCHITECTURE.md"
        if p.is_file():
            arch = boa.clip(p.read_text(encoding="utf-8"),
                            cfg["clipping"]["doc_head"], 0)
        tickets_blob = json.dumps(
            [{"id": t.get("id"), "title": t.get("title"),
              "status": t.get("status")}
             for t in manifest_data.get("tickets", [])], indent=1)
        report_tail = ""
        rp = wt_dir / REPORT_FILENAME
        if rp.is_file():
            report_tail = boa.clip(rp.read_text(encoding="utf-8"), 0,
                                   cfg["clipping"]["result_tail"])
        prompt = (
            f"Expansion round {round_num}: plan the next milestone for this "
            "project.\n"
            f"## ARCHITECTURE.md (head)\n{arch}\n"
            f"## Current tickets\n{tickets_blob}\n"
            f"## Morning report tail\n{report_tail}\n"
            "Reply with strict JSON only:\n"
            '{"done_expanding": false, "roadmap_md": "...markdown...", '
            '"tickets": [{"id": "T<n> continuing the sequence", "title": "...", '
            '"depends_on": [...], "scope_files": ["implementation files only"], '
            '"verify_cmd": ".venv/bin/python -m pytest tests/test_x.py -q", '
            '"notes": "explicit acceptance criteria; at most 12 tests", '
            '"test_count": 8}]}\n'
            "If no high-value work remains, reply "
            '{"done_expanding": true} instead.'
        )
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp,
                              timeout=cfg["runtime"]["chat_timeout_sec"])
        cleaned = re.sub(r"<think>.*?</think>", "", raw or "",
                         flags=re.DOTALL).strip()
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not m:
            return {"done_expanding": True, "tickets": [], "roadmap": ""}
        verdict = json.loads(m.group(0))
        if not isinstance(verdict, dict) or verdict.get("done_expanding") is True:
            return {"done_expanding": True, "tickets": [], "roadmap": ""}
        tickets = verdict.get("tickets")
        if not isinstance(tickets, list):
            tickets = []
        roadmap = str(verdict.get("roadmap_md", "") or "")
        if roadmap:
            atomic_write(wt_dir / EXPANSION_ROADMAP_FILE,
                         roadmap if roadmap.endswith("\n") else roadmap + "\n")
        return {"done_expanding": False, "tickets": tickets, "roadmap": roadmap}
    except Exception as exc:
        print(f"[expand] planner unavailable ({exc}); round treated as saturated")
        return {"done_expanding": True, "tickets": [], "roadmap": ""}


def _expansion_critique(cfg, revised):
    """Planner review-critique gate; 'accept'|'revise'|'split'|None. A
    malformed or failed critique returns None (deterministic verdict only);
    'revise' behaves like 'accept' - only 'split' lowers the split bar."""
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        blob = json.dumps([{k: t.get(k) for k in ("id", "title", "scope_files",
                                                  "verify_cmd", "test_count")}
                           for t in revised], indent=1)
        prompt = (
            "Review this expansion plan for scope overlap, hidden coupling, "
            "or complexity:\n" + blob + "\n"
            'Reply with strict JSON: {"verdict": "accept"|"revise"|"split", '
            '"notes": "..."}'
        )
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp,
                              timeout=cfg["runtime"]["chat_timeout_sec"])
        cleaned = re.sub(r"<think>.*?</think>", "", raw or "",
                         flags=re.DOTALL).strip()
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not m:
            return None
        verdict = json.loads(m.group(0))
        v = verdict.get("verdict") if isinstance(verdict, dict) else None
        return v if v in ("accept", "revise", "split") else None
    except Exception:
        return None


def _split_plan_ticket(t):
    """§16.1 complexity cap: one bloated plan ticket becomes two sequential
    runtime-only sub-steps; the manifest-visible id stays ^T\\d+$."""
    tid = t.get("id", "?")
    scope = list(t.get("scope_files", []))
    return [
        {"id": tid + "_s1",
         "instruction": ("First half of the acceptance criteria for %s: "
                         "implement and verify the core path only; keep every "
                         "other file unchanged." % tid),
         "files": scope, "line_range": ""},
        {"id": tid + "_s2",
         "instruction": ("Second half of the acceptance criteria for %s: "
                         "complete the remaining acceptance criteria on top "
                         "of the first half; the full verify_cmd must pass "
                         "at the end." % tid),
         "files": scope, "line_range": ""},
    ]


def _plan_has_cycle(graph):
    state = {}

    def visit(node):
        if state.get(node) == 1:
            return True
        if state.get(node) == 2:
            return False
        state[node] = 1
        for dep in graph.get(node, []):
            if visit(dep):
                return True
        state[node] = 2
        return False

    return any(visit(node) for node in graph)


def validate_expansion_plan(new_tickets, manifest_data, cfg):
    """§16.1 stage 2 (Review): deterministic gates first (unique ^T\\d+$ ids,
    non-overlapping scope_files, verify_cmd prefix/tests/-q rules, legal
    acyclic depends_on), then the planner critique gate and the complexity
    cap. Returns (errors, revised); bloated tickets carry runtime-only
    sub_steps and keep their manifest-valid parent id."""
    errors = []
    existing_ids = {t.get("id") for t in manifest_data.get("tickets", [])
                    if isinstance(t, dict)}
    seen = set()
    scope_owner = {}
    revised = []
    for i, t in enumerate(new_tickets):
        if not isinstance(t, dict):
            errors.append(f"plan ticket {i}: must be an object")
            continue
        tid = t.get("id")
        if not _nonempty_str(tid) or not config.TICKET_ID_RE.fullmatch(tid):
            errors.append(f"plan ticket {i}: id {tid!r} invalid "
                          "(pattern ^T\\d+$)")
            continue
        if tid in existing_ids or tid in seen:
            errors.append(f"plan ticket {tid}: duplicate id")
            continue
        seen.add(tid)
        scope = t.get("scope_files")
        if (not isinstance(scope, list) or not scope
                or not all(_nonempty_str(s) for s in scope)):
            errors.append(f"plan ticket {tid}: scope_files must be a "
                          "non-empty list of strings")
            continue
        bad = [s for s in scope if s in scope_owner]
        if bad:
            errors.append(f"plan ticket {tid}: scope_files overlap with "
                          f"{scope_owner[bad[0]]} on {bad}")
            continue
        for s in scope:
            scope_owner[s] = tid
        verify = t.get("verify_cmd")
        v = verify.strip() if _nonempty_str(verify) else ""
        if (not v.startswith(config.VERIFY_PREFIX) or not v.endswith("-q")
                or "tests/" not in v):
            errors.append(f"plan ticket {tid}: verify_cmd must start with "
                          f"{config.VERIFY_PREFIX!r}, reference tests/, and "
                          "end with '-q'")
            continue
        deps = t.get("depends_on", [])
        if not isinstance(deps, list) or not all(_nonempty_str(d) for d in deps):
            errors.append(f"plan ticket {tid}: depends_on must be a list "
                          "of strings")
            continue
        revised.append(dict(t))
    all_ids = existing_ids | seen
    for t in revised:
        for d in t.get("depends_on", []):
            if d not in all_ids:
                errors.append(f"plan ticket {t['id']}: depends_on unknown "
                              f"id {d!r}")
    graph = {t["id"]: [d for d in t.get("depends_on", []) if d in seen]
             for t in revised}
    if _plan_has_cycle(graph):
        errors.append("plan tickets: dependency cycle among "
                      + ", ".join(sorted(graph)))
    if not errors:
        critique = _expansion_critique(cfg, revised)
        split_bar_notes = 600 if critique == "split" else 1200
        split_bar_tests = 6 if critique == "split" else 12
        for t in revised:
            notes = str(t.get("notes", "") or "")
            tc = t.get("test_count")
            tc_int = tc if isinstance(tc, int) and not isinstance(tc, bool) else None
            bloat = ((tc_int is not None and tc_int > split_bar_tests)
                     or len(notes) > split_bar_notes)
            if bloat:
                t["sub_steps"] = _split_plan_ticket(t)
    return errors, revised


def commit_expansion_red_tests(cfg, wt_dir, round_num, tickets):
    """§16.1 stage 3 (Act, red first): author complete test suites through
    the planner seam, gate them (validate_test_source + collect-only), and
    commit `test(expand-<round>): ...`. A gate failure leaves no commit."""
    import architect_compiler  # lazy: keeps the documented dep order intact
    wt_dir = Path(wt_dir)
    errors = []
    written = []
    cto = cfg["runtime"]["cmd_timeout_sec"]
    for t in tickets:
        tid = t.get("id", "?")
        candidates = re.findall(r"(tests/[^\s]+\.py)", t.get("verify_cmd", ""))
        rel = candidates[0] if candidates else f"tests/test_{tid.lower()}.py"
        try:
            ensure_server(cfg, "planner_and_triage")
            url, model = config.resolve_endpoint(cfg, "planner_and_triage")
            role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
            prompt = (
                f"Ticket {tid} ({t.get('title', '')}) acceptance criteria:\n"
                f"{t.get('notes', '')}\n"
                f"Write the COMPLETE pytest suite for {rel} (the file its "
                "verify_cmd runs). Reply with the raw Python source only - no "
                "markdown fences, no explanation. Use tmp_path for filesystem "
                "state; never call time.sleep; never hardcode root paths."
            )
            raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                                  temperature=role_temp,
                                  timeout=cfg["runtime"]["chat_timeout_sec"])
            src = re.sub(r"<think>.*?</think>", "", raw or "",
                         flags=re.DOTALL).strip()
            fence = re.match(r"^```[a-zA-Z0-9_]*\n(.*)\n```$", src,
                             flags=re.DOTALL)
            if fence:
                src = fence.group(1).strip()
        except Exception as exc:
            errors.append(f"{tid}: planner unavailable ({exc})")
            continue
        verrors = architect_compiler.validate_test_source(src)
        if verrors:
            errors.append(f"{tid}: {rel}: " + "; ".join(verrors))
            continue
        dest = wt_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(dest, src + ("\n" if not src.endswith("\n") else ""))
        written.append(rel)
    if errors or not written:
        if not errors:
            errors.append("no test files were authored")
        return {"ok": False, "errors": errors, "written": written}
    rc, out = run_cmd(architect_compiler.normalize_verify_cmd(
        cfg["verify"]["sanity_collect_cmd"], str(wt_dir)), cwd=wt_dir,
        shell=True, env=verify_env(wt_dir), timeout=cto)
    if rc != 0:
        return {"ok": False,
                "errors": ["collect-only gate failed: " + boa.clip(out, 0, 500)],
                "written": written}
    msg = "test(expand-%d): %s" % (
        round_num, ", ".join(t.get("id", "?") for t in tickets))
    add_rc, add_out = run_cmd(["git", "add", "--", *written], cwd=wt_dir,
                              timeout=cto)
    if add_rc != 0:
        return {"ok": False, "errors": ["git add failed: " + add_out],
                "written": written}
    commit_rc, commit_out = run_cmd(["git", "commit", "-m", msg], cwd=wt_dir,
                                    timeout=cto)
    if commit_rc != 0:
        return {"ok": False, "errors": ["git commit failed: " + commit_out],
                "written": written}
    return {"ok": True, "errors": [], "written": written}


def _scan_expansion_tests(cfg, wt_dir, tickets):
    """AST + pytest verification: every public function in the round's
    scope_files is exercised by some test source, no trivial 'assert True',
    and every scoped verify reports 0 skipped (§16.1 stage 5)."""
    wt_dir = Path(wt_dir)
    issues = []
    test_sources = []
    tests_dir = wt_dir / "tests"
    if tests_dir.is_dir():
        for p in sorted(tests_dir.rglob("*.py")):
            if p.is_file():
                try:
                    test_sources.append(
                        p.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    joined = "\n".join(test_sources)
    for src in test_sources:
        if re.search(r"\bassert\s+True\b", src):
            issues.append("trivial assertion: a test file contains "
                          "'assert True'")
    for t in tickets:
        tid = t.get("id", "?")
        for rel in t.get("scope_files", []):
            p = wt_dir / rel
            if not p.is_file() or not rel.endswith(".py"):
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                issues.append(f"{tid}: {rel}: syntax error: {exc}")
                continue
            for node in ast.walk(tree):
                if (isinstance(node, ast.FunctionDef)
                        and not node.name.startswith("_")
                        and node.name not in joined):
                    issues.append(f"{tid}: public function {node.name} ({rel}) "
                                  "is not exercised by any test")
        rc, out = run_scoped_verify(wt_dir, t,
                                    timeout=cfg["runtime"]["cmd_timeout_sec"])
        parsed = boa.parse_verify_output(rc, out,
                                         cfg["verify"]["zero_skip_patterns"])
        if parsed["skipped_count"] > 0 or parsed["violation"]:
            issues.append(f"{tid}: scoped verify reports skipped tests "
                          f"(skipped={parsed['skipped_count']})")
    return {"ok": not issues, "issues": issues, "retried": False}


def _harden_expansion_tests(cfg, wt_dir, tickets, issues):
    """The ONE targeted retry: regenerate only the flagged test files."""
    import architect_compiler  # lazy: keeps the documented dep order intact
    wt_dir = Path(wt_dir)
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        rewritten = False
        done = set()
        for t in tickets:
            for rel in re.findall(r"(tests/[^\s]+\.py)", t.get("verify_cmd", "")):
                if rel in done:
                    continue
                done.add(rel)
                p = wt_dir / rel
                current = p.read_text(encoding="utf-8") if p.is_file() else ""
                prompt = (
                    f"Ticket {t.get('id', '?')}'s test file {rel} was flagged "
                    "by review-tests:\n"
                    + "\n".join("- " + i for i in issues)
                    + f"\nCurrent source:\n{current}\n"
                    "Reply with the COMPLETE hardened pytest source for this "
                    "file only (raw Python, no fences): every public function "
                    "exercised, zero trivial assertions, zero skips."
                )
                raw = chat_completion(
                    url, model, [{"role": "user", "content": prompt}],
                    temperature=role_temp,
                    timeout=cfg["runtime"]["chat_timeout_sec"])
                src = re.sub(r"<think>.*?</think>", "", raw or "",
                             flags=re.DOTALL).strip()
                if not src:
                    continue
                if architect_compiler.validate_test_source(src):
                    continue  # a malformed rewrite never replaces a real file
                p.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(p, src + ("\n" if not src.endswith("\n") else ""))
                rewritten = True
        return rewritten
    except Exception:
        return False


def review_expansion_tests(cfg, wt_dir, tickets):
    """§16.1 stage 5 (Review-Tests): scan, then at most one targeted
    test-hardening retry before the round is marked done."""
    result = _scan_expansion_tests(cfg, wt_dir, tickets)
    if result["ok"]:
        return result
    if _harden_expansion_tests(cfg, wt_dir, tickets, result["issues"]):
        result = _scan_expansion_tests(cfg, wt_dir, tickets)
        result["retried"] = True
    return result


def run_expansion_ticket(cfg, wt_dir, ticket, round_num):
    """§16.1 stage 4 (Test): execute ONE expansion ticket in its own
    isolated worktree (branch agent/expand-<round>-<id>); merge green with
    --no-ff, discard a stalled branch+worktree so earlier greens stay clean.
    Returns {"ok", "detail", "branch", "attempts"}."""
    wt_dir = Path(wt_dir)
    tid = ticket.get("id", "?")
    branch = f"agent/expand-{round_num}-{tid}"
    isolated = wt_dir.parent / f"{wt_dir.name}-expand-{round_num}-{tid}"
    cto = cfg["runtime"]["cmd_timeout_sec"]
    rc, out = run_cmd(["git", "worktree", "add", str(isolated), "-b", branch],
                      cwd=wt_dir, timeout=cto)
    if rc != 0:
        return {"ok": False, "detail": "worktree isolation failed: " + out,
                "branch": branch, "attempts": []}
    try:
        shared_venv = wt_dir / ".venv"
        if shared_venv.exists() and not (isolated / ".venv").exists():
            (isolated / ".venv").symlink_to(shared_venv)
        if ticket.get("sub_steps"):
            ok, detail, attempts = _run_substeps(
                cfg, isolated, ticket, ticket["sub_steps"],
                reason="stage-2 complexity split")
        else:
            ok, detail, attempts = execute_ticket(cfg, isolated, ticket)
    except Exception as exc:  # isolation guarantees wt_dir stays pristine
        ok, detail, attempts = False, f"expansion ticket crashed: {exc}", []
    if ok:
        rc, out = run_cmd(["git", "merge", "--no-ff", branch], cwd=wt_dir,
                          timeout=cto)
        if rc != 0:
            run_cmd(["git", "worktree", "remove", "--force", str(isolated)],
                    cwd=wt_dir, timeout=cto)
            return {"ok": False, "detail": "merge failed: " + out,
                    "branch": branch, "attempts": attempts}
        run_cmd(["git", "worktree", "remove", "--force", str(isolated)],
                cwd=wt_dir, timeout=cto)
        run_cmd(["git", "branch", "-D", branch], cwd=wt_dir, timeout=cto)
        return {"ok": True, "detail": detail, "branch": branch,
                "attempts": attempts}
    # stalled: discard branch and worktree so the checkpoint stays untouched
    run_cmd(["git", "worktree", "remove", "--force", str(isolated)],
            cwd=wt_dir, timeout=cto)
    run_cmd(["git", "branch", "-D", branch], cwd=wt_dir, timeout=cto)
    return {"ok": False, "detail": detail, "branch": branch,
            "attempts": attempts}


# T73 (§23): vision-driven dynamic run horizon. DEFAULT_CONFIG keeps the
# frozen rounds_max 4 / max_ticket_passes 3; an active VISION.md with
# unchecked v1.0 ship criteria expands the effective horizon (never below
# the configured values) until the vision is ship-ready or plan_expansion
# reports saturation.
DYNAMIC_ROUNDS_MAX = 12
DYNAMIC_TICKET_PASSES_MAX = 5
_VISION_STOPWORDS = frozenset({
    "with", "that", "this", "from", "have", "been", "said", "does",
    "will", "when", "what", "they", "their", "which", "about", "into",
    "over", "then", "than", "onto", "must", "should", "would", "could"})


def _read_vision_md(wt_dir):
    """The target's VISION.md text, or '' when absent/unreadable (T73)."""
    try:
        path = Path(wt_dir) / "VISION.md"
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


def compute_dynamic_run_budget(cfg, manifest_data, vision_md):
    """T73 (§23): the effective run budget for one expansion cycle.

    No VISION.md (or all v1.0 criteria checked) -> the configured
    rounds_max / max_ticket_passes ride through unchanged. At least one
    unchecked In-Scope MVP criterion -> the effective rounds_max expands
    up to DYNAMIC_ROUNDS_MAX and max_ticket_passes up to
    DYNAMIC_TICKET_PASSES_MAX, never below the configured values.
    ``manifest_data`` is accepted for call-site symmetry (ticket-status
    aware check-off is a future refinement). Garbage cfg degrades to the
    frozen defaults; never raises.
    """
    cfg = cfg if isinstance(cfg, dict) else {}
    exp = cfg.get("expansion")
    exp = exp if isinstance(exp, dict) else {}
    sched = cfg.get("schedule")
    sched = sched if isinstance(sched, dict) else {}
    try:
        rounds = int(exp.get("rounds_max", 0))
    except (TypeError, ValueError):
        rounds = 0
    try:
        passes = int(sched.get("max_ticket_passes", 3))
    except (TypeError, ValueError):
        passes = 3
    try:
        import architect_compiler
        total, checked = architect_compiler.vision_ship_criteria(vision_md)
    except Exception:
        total = 0
        checked = 0
    if total - checked <= 0:
        return {"rounds_max": rounds, "max_ticket_passes": passes}
    return {"rounds_max": max(rounds, DYNAMIC_ROUNDS_MAX),
            "max_ticket_passes": max(passes, DYNAMIC_TICKET_PASSES_MAX)}


def _vision_ship_ready_safe(vision_md):
    """True only for a VISION.md whose v1.0 criteria all exist and are
    checked (T73); empty text or import/parse failures degrade to False."""
    if not str(vision_md or "").strip():
        return False
    try:
        import architect_compiler
        return architect_compiler.vision_ship_ready(vision_md)
    except Exception:
        return False


def check_off_vision_criteria(wt_dir, tickets):
    """T73 (§23): check off completed VISION.md ship criteria.

    Deterministic: a criterion line inside the In-Scope MVP section is
    marked [x] when at least 2 of its significant tokens (>= 4 chars,
    lowercased, stopwords excluded) appear in the done tickets'
    title+notes. Guarded atomic write; missing/unreadable VISION.md -> 0;
    never raises. Returns the number of criteria checked off.
    """
    try:
        path = Path(wt_dir) / "VISION.md"
        text = (path.read_text(encoding="utf-8", errors="replace")
                if path.is_file() else "")
    except OSError:
        return 0
    blob = " ".join(
        "%s %s" % (t.get("title", ""), t.get("notes", ""))
        for t in (tickets or []) if isinstance(t, dict)).lower()
    if not blob.strip():
        return 0
    in_section = False
    checked = 0
    out_lines = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("## "):
            in_section = "In-Scope MVP" in line
            out_lines.append(line)
            continue
        if in_section and stripped.startswith("- [ ]"):
            body = stripped[5:].lower()
            toks = [tok for tok in re.split(r"[^a-z0-9]+", body)
                    if len(tok) >= 4 and tok not in _VISION_STOPWORDS]
            if toks and sum(1 for tok in toks if tok in blob) >= 2:
                line = line.replace("- [ ]", "- [x]", 1)
                checked += 1
        out_lines.append(line)
    if checked:
        trailing = "\n" if text.endswith("\n") else ""
        try:
            atomic_write(path, "\n".join(out_lines) + trailing)
        except OSError:
            return 0
    return checked


def run_expansion_round(cfg, wt_dir, manifest_data, round_num):
    """§16.1: one full 5-stage expansion round. Returns the tickets added to
    the runtime manifest (empty on saturation, cutoff, rounds_max, gates)."""
    exp = cfg.get("expansion", {})
    wt_dir = Path(wt_dir)
    # T73 (§23): vision-driven dynamic horizon - open v1.0 criteria expand
    # the effective rounds_max; a ship-ready vision stops expanding.
    vision_md = _read_vision_md(wt_dir)
    budget = compute_dynamic_run_budget(cfg, manifest_data, vision_md)
    if (not exp.get("enabled", False) or cfg.get("polish_only")
            or past_cutoff(cfg) or round_num > budget["rounds_max"]):
        return []
    if _vision_ship_ready_safe(vision_md):
        return []
    cto = cfg["runtime"]["cmd_timeout_sec"]
    state = _load_expansion_state(wt_dir)
    entry = {"round": round_num, "base_sha": "", "stages": {},
             "tickets": [], "done_expanding": False}
    state["rounds"].append(entry)

    # checkpoint: the SHA a stalled ticket can never dirty (§16.1)
    rc, out = run_cmd(["git", "rev-parse", "HEAD"], cwd=wt_dir, timeout=cto)
    entry["base_sha"] = out.strip() if rc == 0 else ""

    # stage 1: plan
    plan = plan_expansion(cfg, wt_dir, manifest_data, round_num)
    if plan.get("done_expanding"):
        entry["done_expanding"] = True
        entry["stages"]["plan"] = "done_expanding (saturation)"
        _save_expansion_state(wt_dir, state)
        _append_round_trace(wt_dir, entry, round_num)
        return []
    plan_tickets = plan.get("tickets") or []
    entry["stages"]["plan"] = (f"{len(plan_tickets)} ticket(s) proposed"
                               if plan_tickets else "no tickets proposed")
    if not plan_tickets:
        _save_expansion_state(wt_dir, state)
        _append_round_trace(wt_dir, entry, round_num)
        return []

    # stage 2: review
    errs, revised = validate_expansion_plan(plan_tickets, manifest_data, cfg)
    if errs:
        entry["stages"]["review"] = "rejected: " + "; ".join(errs)[:500]
        _save_expansion_state(wt_dir, state)
        _append_round_trace(wt_dir, entry, round_num)
        return []
    entry["stages"]["review"] = f"{len(revised)} ticket(s) approved"

    # stage 3: act (red first)
    gate = commit_expansion_red_tests(cfg, wt_dir, round_num, revised)
    if not gate.get("ok"):
        entry["stages"]["act"] = ("red-commit gate failed: "
                                  + "; ".join(gate.get("errors", []))[:500])
        _save_expansion_state(wt_dir, state)
        _append_round_trace(wt_dir, entry, round_num)
        return []
    entry["stages"]["act"] = "red tests committed: " + ", ".join(
        gate.get("written", []))

    # stage 4: test (per-ticket isolated worktrees)
    manifest_data.setdefault("tickets", []).extend(revised)
    for t in revised:
        t.setdefault("status", "pending")
        t.setdefault("result", "")
    results = []
    for t in revised:
        res = run_expansion_ticket(cfg, wt_dir, t, round_num)
        t["status"] = "done" if res["ok"] else "blocked"
        t["result"] = str(res["detail"])[:2000]
        results.append((t.get("id", "?"), res["ok"]))
    entry["stages"]["test"] = "; ".join(
        f"{tid}:{'ok' if ok else 'stalled'}" for tid, ok in results)
    entry["tickets"] = [t.get("id", "?") for t in revised]

    # stage 5: review-tests
    review = review_expansion_tests(cfg, wt_dir, revised)
    if not review["ok"]:
        for t in revised:
            t["result"] = (str(t.get("result", "")) + " | review-issues: "
                           + "; ".join(review["issues"])[:800])
    entry["stages"]["review_tests"] = (
        "ok" if review["ok"]
        else "issues: " + "; ".join(review["issues"])[:500])
    # T73 (§23): deterministic vision check-off for the tickets completed
    # this round (guarded atomic write; the frozen gates are unchanged).
    done_this_round = [t for t in revised if t.get("status") == "done"]
    checked = (check_off_vision_criteria(wt_dir, done_this_round)
               if done_this_round else 0)
    entry["vision_checked_off"] = checked
    _save_expansion_state(wt_dir, state)
    _append_round_trace(wt_dir, entry, round_num)
    return revised


def maybe_expand_scope(cfg, wt_dir, manifest_data, round_num):
    """§16.1: the expansion hook. Delegates to the 5-stage
    run_expansion_round; returns the tickets added to the manifest (empty on
    saturation, cutoff, rounds_max, polish_only, or a failed gate)."""
    return run_expansion_round(cfg, wt_dir, manifest_data, round_num)


def run_morning_triage(cfg, wt_dir, manifest_data, branch):
    """Triage: for blocked LOCAL/SYSTEMIC tickets, extract 1-2 planner lessons."""
    tickets = manifest_data.get("tickets", [])
    done = sum(1 for t in tickets if t.get("status") == "done")
    blocked = sum(1 for t in tickets if t.get("status") == "blocked")
    skipped = sum(1 for t in tickets if t.get("status") == "skipped_dep")
    print(f"[triage] done={done} blocked={blocked} skipped={skipped} branch={branch}")
    candidates = [t for t in tickets if t.get("status") == "blocked" and
                  re.search(r"LOCAL|SYSTEMIC", " ".join(
                      str(t.get(k, "")) for k in ("result", "notes", "title")), re.I)]
    if not candidates:
        return
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    except Exception:
        return
    for t in candidates:
        prompt = (f"Ticket {t.get('id')} ({t.get('title', '')}) is blocked: "
                  f"{t.get('result', '')} {t.get('notes', '')}\n"
                  "Reply with 1-2 LESSONS.md lessons, one per line, each at most "
                  "160 characters, stating durable rules for future attempts.")
        try:
            raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                                  temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        except Exception:
            continue
        cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL)
        for line in cleaned.splitlines()[:2]:
            append_lesson(wt_dir, t.get("id", ""), line)


# ---------------------------------------------------------------------------
# §17.2 morning report + next-step prompt handoff (T41)
# ---------------------------------------------------------------------------

_CATEGORY_LINE_RE = re.compile(r"^#{2,4}\s*(?:\d+[.)]\s*)?(.+?)\s*$")
_BULLET_LINE_RE = re.compile(r"^[-*]\s+(.*)$")


def _parse_categorized_items(raw):
    """Parse the planner's categorized markdown into (category, item) pairs,
    capped at 5 high-impact items total (§17.2)."""
    items = []
    current = None
    for ln in (raw or "").splitlines():
        stripped = ln.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            m = _CATEGORY_LINE_RE.match(stripped)
            name = (m.group(1) if m else stripped.lstrip("# ").strip()).lower()
            current = None
            for cat in NEXT_STEP_CATEGORIES:
                if cat.lower() in name:
                    current = cat
                    break
            continue
        m = _BULLET_LINE_RE.match(stripped)
        if m and current is not None:
            items.append((current, m.group(1).strip()))
    return items[:5]


def _render_next_step_items(items):
    lines = []
    current = None
    for cat, item in items:
        if cat != current:
            if current is not None:
                lines.append("")
            lines.append("### " + cat)
            current = cat
        lines.append("- " + item)
    return "\n".join(lines)


def _fallback_next_step_items(candidates):
    """Deterministic handoff when the planner is unavailable: one item per
    blocked/open ticket (capped), or a single generic polish item."""
    items = []
    for t in candidates[:5]:
        items.append((NEXT_STEP_CATEGORIES[0],
                      "Review ticket %s (%s): %s" % (
                          t.get("id", "?"), t.get("status", "?"),
                          boa.clip(str(t.get("result", "") or "(no result)"),
                                   0, 160))))
    if not items:
        items.append((NEXT_STEP_CATEGORIES[0],
                      "Polish pass: review the weakest module against "
                      "LESSONS.md and tighten its tests."))
    return items


def _build_next_step_prompt(cfg, wt_dir, manifest_data):
    """The planner-authored CLINE_PROMPT handoff; deterministic fallback
    offline. Skips done tickets and feeds LESSONS.md rejections back in."""
    tickets = (manifest_data.get("tickets", [])
               if isinstance(manifest_data, dict) else [])
    candidates = [t for t in tickets if t.get("status") != "done"]
    lessons = []
    lp = Path(wt_dir) / "LESSONS.md"
    if lp.is_file():
        try:
            lessons = [ln.strip() for ln in
                       lp.read_text(encoding="utf-8").splitlines()
                       if ln.strip().startswith("- ")]
        except OSError:
            lessons = []
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        blob = "\n".join(
            "- %s [%s]: %s" % (t.get("id", "?"), config.effective_ticket_status(t),
                               boa.clip(str(t.get("result", "") or ""), 0, 200))
            for t in candidates) or "- (no open tickets)"
        lessons_blob = "\n".join(lessons) or "- (none)"
        prompt = (
            "CLINE_PROMPT\n"
            "You are continuing this project's autonomous upgrade. Based on "
            "the run below, propose the NEXT-STEP Upgrade & Polish work.\n"
            f"## Open tickets\n{blob}\n"
            "## Rejected approaches (LESSONS.md - do NOT repeat)\n"
            f"{lessons_blob}\n"
            "Propose 3-5 high-impact items IN TOTAL, categorized under "
            "exactly these three headings (markdown ## headers, one bullet "
            "per item): Code Improvements & Refactoring; Intuitively "
            "Missed Features; Visual & General UX Polish. Skip already-done "
            "tickets."
        )
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp,
                              timeout=cfg["runtime"]["chat_timeout_sec"])
        items = _parse_categorized_items(raw or "")
    except Exception:
        items = []
    if not items:
        items = _fallback_next_step_items(candidates)
    return "CLINE_PROMPT\n" + _render_next_step_items(items)


def write_morning_report(cfg, wt_dir, manifest_data, branch):
    """§17.2: write MORNING_REPORT.md - run summary, the 5-stage expansion
    trace with expansion_round_<N>_base checkpoints, and the Next-Step
    Upgrade & Polish Prompt handoff. Returns the report text."""
    wt_dir = Path(wt_dir)
    tickets = (manifest_data.get("tickets", [])
               if isinstance(manifest_data, dict) else [])
    done = [t for t in tickets if t.get("status") == "done"]
    blocked = [t for t in tickets if t.get("status") == "blocked"]
    skipped = [t for t in tickets if t.get("status") == "skipped_dep"]
    pending = [t for t in tickets
               if config.effective_ticket_status(t) == "pending"]
    lines = ["# Morning Report", "", f"Branch: {branch}", "",
             "## Run Summary", "",
             f"- done: {len(done)}",
             f"- blocked: {len(blocked)}",
             f"- skipped: {len(skipped)}",
             f"- pending: {len(pending)}", ""]
    for t in tickets:
        lines.append("- %s [%s]: %s" % (
            t.get("id", "?"), config.effective_ticket_status(t),
            boa.clip(str(t.get("result", "") or ""), 0, 300)))
    lines += ["", "## Expansion Rounds", ""]
    rounds = _load_expansion_state(wt_dir).get("rounds") or []
    if not rounds:
        lines.append("- no expansion rounds ran")
    for r in rounds:
        n = r.get("round")
        suffix = " (done_expanding)" if r.get("done_expanding") else ""
        lines.append("- expansion_round_%s_base %s%s" % (
            n, r.get("base_sha", ""), suffix))
        for stage in EXPANSION_LIFECYCLE:
            lines.append("  - %s: %s" % (
                stage, (r.get("stages") or {}).get(stage, "-")))
    lines += ["", NEXT_STEP_HEADER, "",
              _build_next_step_prompt(cfg, wt_dir, manifest_data), ""]
    text = "\n".join(lines)
    atomic_write(wt_dir / REPORT_FILENAME, text)
    return text


def maybe_archive_manifest(cfg, repo_root, manifest_data):
    """T95 (§45): opt-in historical rotation seam. When the
    presence-conditional ``auto_archive_completed`` config flag is true,
    older done tickets move from <repo_root>/tasks.json into
    <repo_root>/tasks_archive.json (config.archive_completed_tickets,
    keep_recent=10) and the refreshed manifest is returned; the default-off
    path passes the manifest through untouched. Never raises. Returns
    (manifest_data, rotation) with rotation None unless the flag fired.
    """
    if (not isinstance(cfg, dict)
            or cfg.get("auto_archive_completed") is not True):
        return manifest_data, None
    root = Path(repo_root)
    rotation = config.archive_completed_tickets(
        root / "tasks.json", root / "tasks_archive.json")
    if not rotation.get("ok"):
        return manifest_data, rotation
    try:
        refreshed = json.loads(
            (root / "tasks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return manifest_data, rotation
    return refreshed, rotation


def run_overnight_pass(cfg, repo_root, manifest_data, wt_dir):
    """§3: the overnight per-ticket execution loop (T65 extraction of the
    main() body - behavior-identical). T65 (§14.18): the live manifest is
    handed through execute_ticket -> commit_scope, so every passing
    ticket's done-status + result summary rides its own atomic git commit
    and an interruption can never lose completed ticket progress."""
    # T95 (§45): opt-in historical rotation - when the presence-conditional
    # auto_archive_completed flag is true, older done tickets move into
    # tasks_archive.json and the pass runs on the refreshed manifest.
    manifest_data, _rotation = maybe_archive_manifest(cfg, repo_root,
                                                      manifest_data)
    _THERMAL_WATCH_ROOT[0] = str(repo_root)  # T84 (§34): overlay target
    wt_dir = Path(wt_dir)
    wt_tasks_path = wt_dir / "tasks.json"
    # T88 (§38): tag a pre-run checkpoint before the pass touches anything
    # and record it in the runtime overlay so the dashboard can offer a
    # one-click restore. A dirty tree simply skips the tag (never blocks
    # the run); the flat overlay key rides the T75 write path.
    cp_tag = create_prerun_checkpoint(repo_root)
    if cp_tag:
        config.write_runtime_overlay(
            Path(repo_root) / config.RUNTIME_FILE,
            {"latest_checkpoint": cp_tag})
        print(f"[pre-run] checkpoint {cp_tag} recorded")
    tickets = manifest_data["tickets"]
    pass_num = 1
    expansion_round = 0
    # T67 (§3.5.3 sibling): periodic baseline-diff full-suite
    # checkpoints. Every completed ticket runs ONLY its fast scoped
    # verify_cmd; the full suite runs at a pristine baseline (pre-
    # existing reds from pending tickets' red-first suites are
    # ignored), every full_suite_interval completed tickets, and once
    # at end of pass when tickets landed since the last checkpoint.
    # A missing/0 key disables checkpoints (hand-built fixture cfg
    # dicts keep the frozen T65 shape byte-identical).
    interval = cfg.get("verify", {}).get("full_suite_interval", 0) or 0
    cto = cfg.get("runtime", {}).get("cmd_timeout_sec", 180)
    since_checkpoint = 0
    suite_baseline = set()
    if interval > 0:
        suite_baseline = _full_suite_failure_keys(wt_dir, timeout=cto)
        print(f"[checkpoint] pristine full-suite baseline captured: "
              f"{len(suite_baseline)} pre-existing failure key(s) "
              f"will be ignored")
    while not past_cutoff(cfg):
        pending = [t for t in tickets
                  if config.effective_ticket_status(t) == "pending"]
        if not pending:
            if requeue_blocked_with_hints(cfg, wt_dir, manifest_data, pass_num):
                pass_num += 1
                atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                continue
            added = maybe_expand_scope(cfg, wt_dir, manifest_data,
                                       expansion_round)
            expansion_round += 1
            if not added:
                break
            tickets.extend(added)
            atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
            continue
        for ticket in pending:
            cfg = apply_runtime_overlay(cfg, repo_root)
            if runtime_stop_requested(repo_root):
                print("stop_requested in runtime overlay; halting.")
                break
            if past_cutoff(cfg):
                print(f"Reached {cfg['schedule']['cutoff']} cutoff; halting ticket execution.")
                break
            done_ids = {t["id"] for t in tickets if t.get("status") == "done"}
            unmet = [d for d in ticket.get("depends_on", []) if d not in done_ids]
            if unmet:
                ticket["status"] = "skipped_dep"
                ticket["result"] = f"Skipped due to unmet dependencies: {unmet}"
                atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                print(f"=== Skipping {ticket['id']} (unmet deps: {unmet}) ===")
                continue
            print(f"=== Running {ticket['id']}: {ticket['title']} ===")
            telemetry = {}
            ok, detail, attempts = execute_ticket(cfg, wt_dir, ticket,
                                                  telemetry=telemetry,
                                                  manifest_data=manifest_data)
            record_ticket_telemetry(
                repo_root, ticket["id"],
                prompt_tokens=telemetry.get("prompt_tokens", 0),
                completion_tokens=telemetry.get("completion_tokens", 0),
                elapsed_sec=telemetry.get("elapsed_sec", 0.0),
                gpu_temp=telemetry.get("peak_gpu_temp_c"))
            ticket["status"] = "done" if ok else "blocked"
            ticket["result"] = detail
            attach_scorecard(ticket, attempts)
            atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
            print(f" -> {ticket['status'].upper()}: {detail}")
            if ok:
                # T88 (§38): one human-readable entry per completed
                # ticket (dedupe keeps re-runs idempotent); the
                # end-of-pass docs commit lands it for real.
                append_changelog_entry(wt_dir / "CHANGELOG.md",
                                       ticket.get("id", ""),
                                       ticket.get("title", ""))
            if ok and interval > 0:
                since_checkpoint += 1
                if since_checkpoint >= interval:
                    regressions = (_full_suite_failure_keys(wt_dir,
                                                            timeout=cto)
                                   - suite_baseline)
                    _report_full_suite_checkpoint(regressions,
                                                  since_checkpoint)
                    since_checkpoint = 0

    # T67: end-of-pass checkpoint - only when tickets landed since
    # the last checkpoint (§3.5.3 sibling).
    if interval > 0 and since_checkpoint > 0:
        regressions = (_full_suite_failure_keys(wt_dir, timeout=cto)
                       - suite_baseline)
        _report_full_suite_checkpoint(regressions, since_checkpoint,
                                      end_of_pass=True)
    # T88 (§38): land the changelog entries collected this pass so they
    # ride a real commit - an untracked file would never reach the merge.
    # Best-effort: a no-op commit (nothing new) simply fails and is
    # ignored; the entries stay on disk either way.
    if (wt_dir / "CHANGELOG.md").exists():
        run_cmd(["git", "add", "--", "CHANGELOG.md"], cwd=wt_dir,
                timeout=cto)
        run_cmd(["git", "commit", "-m",
                 "docs: changelog entries for completed tickets"],
                cwd=wt_dir, timeout=cto)


def _cli_config_path(argv):
    """Explicit ``--config <path>`` value from ``argv``, or None when the
    flag is absent (legacy on-disk resolution in main() then applies).

    Raises ValueError when ``--config`` is present without a usable
    value - a missing value, a flag token in value position, or an
    empty/whitespace-only path: an explicitly supplied but malformed
    config argument must fail loudly, never silently fall back to an
    on-disk configuration source.
    """
    for i, tok in enumerate(argv):
        if tok == "--config":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("--config requires a path argument")
            if not argv[i + 1].strip():
                raise ValueError("--config requires a non-empty path argument")
            return argv[i + 1]
    return None


def main(repo_root=None, config_path=None):
    repo_root = Path(repo_root) if repo_root else Path.cwd()
    # T68 (§18): --doctor runs before any config load - checking the config
    # files is itself one of the diagnostics.
    if "--doctor" in sys.argv[1:]:
        report = run_doctor(root=repo_root)
        for line in report["lines"]:
            print(line)
        raise SystemExit(0 if report["ok"] else 1)
    # T77 (§27): --pre-release-audit <target> mirrors the --doctor precedent -
    # one-shot static audit before any config load.
    if "--pre-release-audit" in sys.argv[1:]:
        raise SystemExit(_run_pre_release_audit_cli(repo_root))
    if config_path:
        cfg_path = Path(config_path)
    elif (repo_root / "harness_config.json").exists():
        cfg_path = repo_root / "harness_config.json"
    else:
        cfg_path = Path(__file__).resolve().parent / "harness_config.json"
    cfg = config.load_config(str(cfg_path))
    tasks_path = repo_root / "tasks.json"
    if not tasks_path.exists():
        raise FileNotFoundError("tasks.json not found in repository root.")
    manifest_data = json.loads(tasks_path.read_text(encoding="utf-8"))
    wt_dir, branch = setup_worktree(repo_root)
    # T61: setup_worktree() already links the shared .venv into the
    # worktree (and excludes it via .git/info/exclude) through
    # link_venv_into_worktree - the redundant fallback is gone.
    try:
        run_overnight_pass(cfg, repo_root, manifest_data, wt_dir)
        run_morning_triage(cfg, wt_dir, manifest_data, branch)
        write_morning_report(cfg, wt_dir, manifest_data, branch)
        print(f"Worktree: {wt_dir} (branch {branch})")
    finally:
        stop_active_server(cfg)


# ---------------------------------------------------------------------------
# T69 (§19): Project Readiness Score (score_project_health).
# ---------------------------------------------------------------------------

_HEALTH_EXCLUDE_DIRS = frozenset({".venv", ".git", "__pycache__", ".worktrees",
                                  ".harness_backups", ".harness_attempts",
                                  "node_modules", "build", "dist"})
_HEALTH_MAX_FILES = 4000
_HEALTH_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+([A-Za-z_][A-Za-z0-9_.]*)\s+import|import\s+([A-Za-z_][A-Za-z0-9_.]*))", re.M)


def _health_read(path):
    """Read text for scoring; any OSError -> '' (never raises)."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def score_project_health(target_dir, deep=False):
    """T69 (§19): Project Readiness Score for a target checkout.

    Weighted components: pairing 30 (tests/test_<name>.py paired with a
    <name>.py source stem; vacuously full when no tests exist),
    ast_hygiene 30 (ast.parse ratio), graph_integrity 20 (bare-local +
    dotted imports resolve on disk; vacuously full), gitignore 20
    (non-empty .gitignore). deep=True additionally folds in a traced
    coverage signal: when the target carries .venv/bin/python + tests/,
    its suite runs under the trace snippet and the executed-line
    fraction blends in (score = round(base * 0.8 + traced * 0.2));
    when the signal is unmeasurable the base score stands. A missing
    target scores ok=False with zeros. Never raises."""
    target = Path(str(target_dir))
    empty = {"pairing": 0, "ast_hygiene": 0, "graph_integrity": 0,
             "gitignore": 0}
    if not target.is_dir():
        return {"ok": False, "score": 0, "base_score": 0,
                "components": empty, "traced_coverage": None,
                "deep": bool(deep), "target": str(target)}
    py_files = []
    test_files = []
    for dirpath, dirnames, filenames in os.walk(str(target)):
        dirnames[:] = sorted(name for name in dirnames
                             if name not in _HEALTH_EXCLUDE_DIRS)
        is_tests = os.path.relpath(dirpath, str(target)) == "tests"
        for name in sorted(filenames):
            if len(py_files) >= _HEALTH_MAX_FILES:
                dirnames[:] = []
                break
            if name.endswith(".py"):
                path = Path(dirpath) / name
                py_files.append(path)
                if is_tests and name.startswith("test_"):
                    test_files.append(path)
    source_stems = {p.stem for p in py_files if p not in test_files}
    if not test_files:
        pairing = 30
    else:
        paired = sum(1 for t in test_files
                     if t.stem[len("test_"):] in source_stems)
        pairing = int(round(30 * paired / len(test_files)))
    parseable = 0
    for path in py_files:
        try:
            ast.parse(_health_read(path))
            parseable += 1
        except SyntaxError:
            pass
    ast_score = (30 if not py_files
                 else int(round(30 * parseable / len(py_files))))
    local_names = {p.stem for p in py_files}
    imports_total = 0
    imports_ok = 0
    for path in py_files:
        for match in _HEALTH_IMPORT_RE.finditer(_health_read(path)):
            name = match.group(1) or match.group(2)
            parts = name.split(".")
            if len(parts) > 1:
                imports_total += 1
                rel = target.joinpath(*parts)
                if (Path(str(rel) + ".py").is_file()
                        or (rel / "__init__.py").is_file()):
                    imports_ok += 1
            elif name in local_names:
                imports_total += 1
                imports_ok += 1
    graph_score = (20 if not imports_total
                   else int(round(20 * imports_ok / imports_total)))
    gitignore_score = 20 if _health_read(target / ".gitignore").strip() else 0
    base = pairing + ast_score + graph_score + gitignore_score
    traced = None
    if deep:
        traced = _deep_traced_coverage(target)
    score = (int(round(base * 0.8 + traced * 0.2)) if traced is not None
             else base)
    return {"ok": True, "score": score, "base_score": base,
            "components": {"pairing": pairing, "ast_hygiene": ast_score,
                           "graph_integrity": graph_score,
                           "gitignore": gitignore_score},
            "traced_coverage": traced, "deep": bool(deep),
            "target": str(target)}


def _deep_traced_coverage(target):
    """T69 (§19) deep fold: traced executed-line fraction for a target
    checkout through its own .venv/bin/python; None when the signal is
    unmeasurable (no venv machinery, no tests, or no sentinel payload)."""
    python_bin = Path(str(target)) / ".venv" / "bin" / "python"
    tests_dir = Path(str(target)) / "tests"
    if not python_bin.is_file() or not tests_dir.is_dir():
        return None
    cmd = [str(python_bin), "-c", _COVERAGE_SNIPPET, "-q",
           "-p", "no:cacheprovider", str(tests_dir)]
    try:
        result = subprocess.run(cmd, cwd=str(target), text=True,
                                capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = (result.stdout or "") + (result.stderr or "")
    payload = None
    for line in output.splitlines():
        if line.startswith(_COV_SENTINEL):
            payload = line[len(_COV_SENTINEL):]
            break
    try:
        covered = json.loads(payload) if payload else None
    except ValueError:
        covered = None
    if not isinstance(covered, dict):
        return None
    executed_total = 0
    covered_total = 0
    for dirpath, dirnames, filenames in os.walk(str(target)):
        dirnames[:] = [name for name in dirnames
                       if name not in _HEALTH_EXCLUDE_DIRS]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = Path(dirpath) / name
            cov = None
            for key in (os.path.realpath(str(path)), str(path),
                        str(path.resolve())):
                if key in covered:
                    cov = covered[key]
                    break
            if cov is None:
                continue  # the traced run never saw this file
            content = _health_read(path)
            skip = _nonexec_lines(content)
            cov_set = set(cov)
            for ln_no in range(1, len(content.splitlines()) + 1):
                if ln_no in skip:
                    continue
                executed_total += 1
                if ln_no in cov_set:
                    covered_total += 1
    if executed_total <= 0:
        return None
    return round(100.0 * covered_total / executed_total, 1)
# ---------------------------------------------------------------------------
# T68 (§18): one-shot environment diagnostics (run_doctor / --doctor).
# Mirrors BASE_ARCHITECTURE.md §15 (startup binary checks with install
# hints) - plain-English per-check statuses, injected seams, never raises.
# ---------------------------------------------------------------------------

DOCTOR_GUI_TOOLS = ("scrot", "grim", "import", "xdotool", "ydotool")


def _safe_json_load(path):
    """Parse a JSON file; any OSError/ValueError -> None (§18 doctor)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _run_pre_release_audit_cli(repo_root):
    """T77 (§27): --pre-release-audit <target> CLI hook (doctor precedent).

    Prints the audit result as single-line JSON; returns 0 when the target
    is release-ready, 1 otherwise. Never raises.
    """
    import write_guard
    argv = sys.argv[1:]
    target = None
    if "--pre-release-audit" in argv:
        idx = argv.index("--pre-release-audit")
        if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
            target = argv[idx + 1]
    result = write_guard.run_pre_release_audit(target or str(repo_root))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


def run_doctor(root=None, run_cmd=None, probe_url=None, which=None):
    """T68 (§18): one-shot environment diagnostics.

    Returns {"ok": bool, "checks": [{"name", "status", "detail"}],
    "lines": [str]} - ok is False when any check fails. The run_cmd /
    probe_url / which seams keep tests hermetic; every failing check
    degrades to a warn/fail entry instead of raising.
    """
    root_path = Path(root) if root else Path.cwd()
    run = run_cmd if run_cmd is not None else _REAL_RUN_CMD
    which_fn = which if which is not None else shutil.which
    probe_fn = probe_url if callable(probe_url) else None
    checks = []

    def _add(name, fn):
        try:
            status, detail = fn()
        except Exception:
            status, detail = "warn", "check failed"
        checks.append({"name": name, "status": status, "detail": detail})

    def _python():
        return ("ok" if sys.version_info >= (3, 10) else "fail",
                "Python %d.%d detected" % sys.version_info[:2])

    def _venv():
        rc, out = run([str(root_path / ".venv" / "bin" / "python"), "-m",
                       "pytest", "--version"], cwd=str(root_path))
        text = str(out).strip()
        return ("ok" if rc == 0 else "warn",
                text.splitlines()[0] if rc == 0 and text
                else "pytest not runnable in .venv")

    def _files():
        has_cfg = (root_path / "harness_config.json").exists()
        has_queue = (root_path / "projects_queue.json").exists()
        status = ("ok" if has_cfg and has_queue
                  else ("fail" if not has_cfg else "warn"))
        detail = "harness_config.json %s; projects_queue.json %s" % (
            "present" if has_cfg else "MISSING - run setup.sh",
            "present" if has_queue else "missing (optional)")
        return status, detail

    def _git():
        rc1, name_out = run(["git", "config", "user.name"], cwd=str(root_path))
        rc2, email_out = run(["git", "config", "user.email"], cwd=str(root_path))
        named = (rc1 == 0 and rc2 == 0 and str(name_out).strip()
                 and str(email_out).strip())
        return ("ok" if named else "warn",
                "git identity: %s" % str(name_out).strip() if named
                else "git user.name/user.email not configured")

    def _endpoints():
        found = config.discover_local_models(search_dirs=(), probe=probe_fn)
        return ("ok" if found else "warn",
                "%d local model endpoint(s) detected" % len(found))

    def _targets():
        stale = []
        queue_data = _safe_json_load(root_path / "projects_queue.json")
        projects = (queue_data.get("projects")
                    if isinstance(queue_data, dict) else None)
        for project in projects if isinstance(projects, list) else []:
            entry = (str(project.get("path") or "")
                     if isinstance(project, dict) else "")
            target_cfg = (_safe_json_load(root_path / entry / "harness_config.json")
                          if entry else None)
            roles = target_cfg.get("roles") if isinstance(target_cfg, dict) else None
            if not isinstance(roles, dict) or any(
                    role not in roles for role in config.REQUIRED_ROLES):
                stale.append(entry)
        return ("warn" if stale else "ok",
                ("stale target config(s): " + ", ".join(stale)) if stale
                else "no stale target configs")

    def _gui():
        found = []
        for tool in DOCTOR_GUI_TOOLS:
            try:
                located = which_fn(tool)
            except Exception:
                located = None
            if located:
                found.append(tool)
        return ("ok" if found else "warn",
                ("GUI tools found: " + ", ".join(found)) if found
                else "no GUI automation tools (native visual QA drivers unavailable)")

    _add("python_version", _python)
    _add("venv_pytest", _venv)
    _add("config_files", _files)
    _add("git_identity", _git)
    _add("llm_endpoints", _endpoints)
    _add("target_configs", _targets)
    _add("gui_tools", _gui)
    ok = all(check["status"] != "fail" for check in checks)
    lines = ["%s: %s - %s" % (c["name"], c["status"], c["detail"])
             for c in checks]
    lines.append("doctor: %s" % ("all checks passed" if ok
                                 else "issues found - see checks above"))
    return {"ok": ok, "checks": checks, "lines": lines}


# --- T92 (§42): repeat-edit loop guard + bounded domain event log -----------

def log_harness_event(message, log_dir=None):
    """T92 (§42): append one plain-English domain line to the bounded
    rotating logs/beard-harness.log (BASE_ARCHITECTURE.md section 20).

    Secret-shaped tokens are masked via the reused write_guard
    HYGIENE_SECRET_RES shapes + mask_secret before they ever reach the
    file (fail-closed: a masking problem never writes an unmasked line);
    RotatingFileHandler caps the file at _LOG_MAX_BYTES with
    _LOG_BACKUP_COUNT backups. Never raises - returns True only when a
    line was actually written.
    """
    try:
        text = str(message or "").strip()
        if not text:
            return False
        directory = Path(log_dir) if log_dir else Path(_REPO_LOG_DIR)
        directory.mkdir(parents=True, exist_ok=True)
        import write_guard
        for regex in write_guard.HYGIENE_SECRET_RES:
            text = regex.sub(lambda m: write_guard.mask_secret(m.group(0)),
                             text)
        handler = RotatingFileHandler(str(directory / _LOG_FILENAME),
                                      maxBytes=_LOG_MAX_BYTES,
                                      backupCount=_LOG_BACKUP_COUNT,
                                      encoding="utf-8")
        try:
            handler.emit(logging.LogRecord(
                "harness", logging.INFO, __file__, 0, text, None, None))
        finally:
            handler.close()
        return True
    except Exception:
        return False


def compute_edit_signature(file_contents, failure_summary):
    """T92 (§42): SHA-256 signature over normalized candidate file
    contents + the failure test summary (the attempt's failure
    fingerprint).

    Per-file normalization: CRLF -> LF and per-line trailing-whitespace
    strip, then a per-file SHA-256; paths sorted so dict ordering never
    matters. Empty contents AND empty summary -> "" (the falsy
    convention failure_fingerprint follows). Pure; never raises.
    """
    fp = failure_summary if isinstance(failure_summary, str) else ""
    if not isinstance(file_contents, dict) or not file_contents:
        files_blob = ""
    else:
        parts = []
        for rel in sorted(file_contents):
            content = file_contents[rel]
            if not isinstance(content, str):
                content = str(content or "")
            normalized = content.replace("\r\n", "\n")
            normalized = "\n".join(
                ln.rstrip() for ln in normalized.split("\n")).rstrip()
            parts.append("%s %s" % (rel, hashlib.sha256(
                normalized.encode("utf-8", "replace")).hexdigest()))
        files_blob = "\n".join(parts)
    if not files_blob and not fp:
        return ""
    return hashlib.sha256(
        (files_blob + "\n" + fp).encode("utf-8", "replace")).hexdigest()


def detect_repeat_edit_loop(attempt_signatures, current_sig):
    """T92 (§42): True when ``current_sig`` repeats a signature already
    seen on earlier attempts (cross-temperature, unlike the §3.5.4
    consecutive-fingerprint breaker). Total function: non-strings /
    non-lists degrade to False; never raises.
    """
    if not isinstance(current_sig, str) or not current_sig:
        return False
    if not isinstance(attempt_signatures, list):
        return False
    return current_sig in attempt_signatures


def _read_snapshot_contents(wt_dir, rel_dir):
    """T92 (§42): {rel_path: text} for every file under one attempt's
    snapshot dir; {} on any problem (missing dir, bad args). Feeds
    compute_edit_signature on the verify-failure path.
    """
    try:
        if not rel_dir:
            return {}
        root = Path(wt_dir) / rel_dir
        if not root.is_dir():
            return {}
        out = {}
        for path in sorted(root.rglob("*")):
            if path.is_file():
                out[str(path.relative_to(root))] = path.read_text(
                    encoding="utf-8", errors="replace")
        return out
    except Exception:
        return {}


if __name__ == "__main__":
    _argv = sys.argv[1:]
    if "--doctor" in _argv or "--pre-release-audit" in _argv:
        # Existing internal scans handle these one-shot modes before any
        # config load; a config argument is irrelevant to them.
        main()
    else:
        try:
            _explicit_cfg = _cli_config_path(_argv)
        except ValueError as _exc:
            print(f"harness.py: {_exc}", file=sys.stderr)
            raise SystemExit(2)
        main(config_path=_explicit_cfg)
