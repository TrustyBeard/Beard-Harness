# SPDX-License-Identifier: Apache-2.0
"""Zero-dependency local web UI for beard-harness (ARCHITECTURE.md §5).

Stdlib only: ``http.server.ThreadingHTTPServer`` bound strictly to
``cfg.dashboard.host:port`` (default ``127.0.0.1:8090``).

Routes:
  * ``/``            single-page HTML/CSS/JS app, auto-refresh every 3 s
  * ``/api/state``   JSON: config view, state file, tasks board, GPU, queue, progress
  * ``/api/commits`` JSON: last N commits via ``git log`` (default 20)
  * ``/api/report``  rendered ``MORNING_REPORT.md`` as HTML, or 404 JSON
  * ``/api/runtime`` GET/POST: the ``.harness_runtime.json`` overlay (§10.1)
  * ``/api/logs``    GET: bounded tail of a named log file (§10.4)
  * ``/api/roles``   GET: role catalog for the Studio selectors (§11.4)
  * ``/api/schedule`` POST: cutoff / No-Cutoff overlay write (§11.4)
  * ``/api/queue/reorder`` POST: reorder ``projects_queue.json`` (§11.4)
  * ``/api/architect/chat``    POST: Architect Studio chat (§8.1, §11.4)
  * ``/api/architect/compile`` POST: Architect Studio compile (§8.1, §11.4)
  * ``/api/architect/queue``   POST: Architect Studio queue (§8.1)
 * ``/api/architect/detect-self`` POST: probe whether the target folder is
     beard-harness itself (§13.3, §13.5)
 * ``/api/architect/custom-architecture`` POST: read/write the per-project
     rules file inside the user-chosen target (§13.4)
 * ``/api/architect/scan-prompts`` POST: enumerate the target's prompts/
     folder into dependency-ordered batch prompt records (§35)
 * ``/api/architect/batch-prompts`` POST: turn selected prompts/ files into
     depends_on-chained TDD tickets + a path-deduped queue entry (§35)
  * ``/api/merge``          POST: merge a finished agent build branch into a
    queued project with an automatic backup (§12.4)
  * ``/api/merge/rollback`` POST: undo the last merge via git reset (§12.4)

Read-only except for the explicit Architect Studio compile target and
``projects_queue.json`` (§8.1), and the §12.4 merge endpoints' explicit
queued-project targets (protected by an automatic backup + rollback).
The §13.4 rules endpoint writes exactly ``CUSTOM_ARCHITECTURE.md`` inside
the user-chosen target folder. The §35 batch-prompts endpoint appends
tickets to the target project's ``tasks.json`` inside the user-chosen
folder and enqueues that folder through the path-deduped queue seam.
"""

from __future__ import annotations

import argparse
import atexit
import config
import copy
import fcntl
import html as _html
import inspect
import json
import os
import re
import server_ctl
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import visual_qa
import write_guard
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DEFAULT_COMMITS",
    "MAX_COMMITS",
    "REPORT_FILENAME",
    "TASKS_FILENAME",
    "QUEUE_FILE",
    "DashboardHandler",
    "ConfigError",
    "ConfigState",
    "render_markdown",
    "markdown_to_html",
    "build_state",
    "get_state",
    "collect_state",
    "get_gpu_info",
    "gpu_info",
    "get_gpu_telemetry",
    "get_commits",
    "list_commits",
    "fetch_commits",
    "index_html",
    "load_i18n_catalog",
    "create_server",
    "make_server",
    "build_server",
    "serve",
    "run_server",
    "run_dashboard",
    "main",
    "architect_chat_send",
    "architect_compile",
    "architect_enqueue",
    "architect_detect_self",
    "architect_custom_architecture",
    "roles_catalog",
    "reorder_projects",
    "spawn_queue_runner",
    "chat_completion",
    "ensure_server",
    "resolve_endpoint",
    "MERGE_STATE_FILE",
    "read_merge_state",
    "write_merge_state",
    "find_merge_ready_projects",
    "merge_completed_build",
    "rollback_last_merge",
    "visual_qa_start",
    "visual_qa_stop",
    "visual_qa_stop_requested",
]

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8090
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_COMMITS = 20
MAX_COMMITS = 100
DEFAULT_STATE_FILE = ".harness_state.json"
REPORT_FILENAME = "MORNING_REPORT.md"
TASKS_FILENAME = "tasks.json"
QUEUE_FILE = "projects_queue.json"
_QUEUE_RUNNER_LOCK = Path(__file__).resolve().parent / ".queue_runner.lock"
_SHUTDOWN_GRACE_SEC = 0.3  # T81 (§31): flush grace before server.shutdown
_MAX_JSON_BODY_BYTES = 10 * 1024 * 1024
ANALYTICS_FILENAME = ".harness_analytics.json"

# T95 (§45): standalone zero-build UI assets (ui/index.html + styles.css +
# app.js + i18n/<lang>.json). The page itself stays fully inline (§11.5);
# these constants back the read-only /ui/ serving routes.
_UI_DIR = Path(__file__).resolve().parent / "ui"
_UI_ASSET_TYPES = {
    "/ui/styles.css": "text/css; charset=utf-8",
    "/ui/app.js": "text/javascript; charset=utf-8",
}
_UI_I18N_PATH_RE = re.compile(r"/ui/i18n/[a-z]{2}\.json")
# T78 (§28): live build narration feed + preserved-chat approve divider.
_INACTIVE_BUILD_FEED = {"active": False, "completed_count": 0,
                        "total_count": 0, "current_step_plain": "",
                        "milestone_updates": [], "pacing_note": "",
                        "eta": None}
_APPROVE_DIVIDER = ("Plan approved — building your project now. "
                    "Scroll up anytime to review our discussion or ask "
                    "questions below.")
NEXT_STEP_HEADER = "## Next-Step Upgrade & Polish Prompt"

# T95 (§45): pure-stdlib localization catalog (en/de/es). The translation
# tables live as standalone UTF-8 JSON files under ui/i18n/ and are
# aggregated at import time by load_i18n_catalog(); dashboard.I18N_CATALOG
# stays the aggregated {lang: table} dict, so every frozen parity and
# data-i18n resolution pin passes unchanged. Every key must exist in all
# three languages (tests/test_i18n_and_analytics.py pins completeness).
def load_i18n_catalog(i18n_dir=None):
    """Aggregate ui/i18n/*.json into {lang: table} (sorted scan; malformed
    or non-object files are skipped; a missing directory reads empty)."""
    directory = Path(i18n_dir) if i18n_dir else _UI_DIR / "i18n"
    catalog = {}
    for path in sorted(directory.glob("*.json")):
        try:
            table = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(table, dict):
            catalog[path.stem] = table
    return catalog


I18N_CATALOG = load_i18n_catalog()
GPU_TIMEOUT_SEC = 5
GIT_TIMEOUT_SEC = 30
MERGE_STATE_FILE = ".harness_merge_state.json"
_VQA_LOCK = threading.Lock()
_VQA_STOP_EVENT = None
_VQA_THREAD = None
_VQA_RUNNING = False
MERGE_BACKUP_ROOT = ".harness_backups"
_MERGE_BACKUP_FILES = ("ARCHITECTURE.md", "tasks.json")
MERGE_GATE_TIMEOUT_SEC = 600


# ---------------------------------------------------------------------------
# Config helpers (config module is optional; fall back to sane defaults)
# ---------------------------------------------------------------------------

try:  # pragma: no cover - config may not exist in some test setups
    import config as _config_module
except Exception:  # pragma: no cover
    _config_module = None

# Import the harness / server seams into the dashboard namespace so they
# remain module-level monkeypatchable (T14 default wiring).
try:
    from harness import chat_completion, thermal_guard
except Exception:  # pragma: no cover
    chat_completion = None

try:
    from server_ctl import ensure_server
except Exception:  # pragma: no cover
    ensure_server = None

try:
    from config import resolve_endpoint
except Exception:  # pragma: no cover
    try:
        resolve_endpoint = (
            _config_module.resolve_endpoint
            if _config_module is not None and hasattr(_config_module, "resolve_endpoint")
            else None
        )
    except Exception:
        resolve_endpoint = None

try:
    import architect_compiler as _architect_compiler_module
except Exception:  # pragma: no cover
    _architect_compiler_module = None


DEFAULT_CONFIG_PATH = "harness_config.json"

# AR-004 correction: the process-wide mutable active-path global was
# REMOVED. Configuration ownership is server-scoped: ``create_server``
# pins the effective source on the server object and every HTTP route
# consumes it explicitly. Direct (non-server) calls keep the stateless
# documented default below - one single authority, never a second one.

# AR-004 configuration classifications. Validity is judged solely by the
# authoritative ``config.load_config``; these labels only describe its
# outcome to the dashboard's consumers.
CONFIG_OK = "ok"
CONFIG_MISSING = "missing"
CONFIG_MALFORMED = "malformed"
CONFIG_UNREADABLE = "unreadable"
CONFIG_INVALID = "invalid"
CONFIG_ERROR = "error"


def _effective_config_path(path=None):
    """The path a file-based consumer resolves: the explicit argument
    wins, else the documented default (CWD-relative for direct calls).
    Stateless - no process-wide path is consulted (AR-004 correction)."""
    return path or DEFAULT_CONFIG_PATH


class ConfigState:
    """The outcome of one dashboard-side configuration resolution (AR-004).

    ``cfg`` is the resolved configuration dict only when ``status`` is
    ``ok``; it is None for every failure status, so invalid configuration
    is never represented as successfully resolved configuration.
    ``error`` carries the actionable diagnostic for failures."""

    __slots__ = ("status", "cfg", "error")

    def __init__(self, status, cfg=None, error=None):
        self.status = status
        self.cfg = cfg
        self.error = error

    @classmethod
    def resolved(cls, cfg):
        """An ``ok`` state carrying ``cfg`` (injected-cfg servers)."""
        return cls(CONFIG_OK, cfg=cfg)

    @property
    def ok(self):
        return self.status == CONFIG_OK


class ConfigError(RuntimeError):
    """A configuration prerequisite could not be established (AR-004).

    ``status`` names the failure classification; the message carries the
    actionable diagnostic. Required-operation seams raise it so existing
    handler error mappings surface it; optional consumers may catch it to
    apply an authorized consumption-time default."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _resolve_config_state(path=None):
    """Classify one configuration resolution (AR-004).

    Validity is judged solely by the authoritative ``config.load_config``
    (deep-merge + ``validate_config``); this function never redefines
    validity - it maps the loader's actual contract onto the dashboard
    classifications: FileNotFoundError -> missing; PermissionError /
    IsADirectoryError / other OSError -> unreadable;
    json.JSONDecodeError -> malformed; any other ValueError (the
    validator's channel) -> invalid; anything else -> error (unexpected,
    not an authoritative validation failure). Never raises."""
    resolved_path = _effective_config_path(path)
    loader = (getattr(_config_module, "load_config", None)
              if _config_module is not None else None)
    if loader is None:
        return ConfigState(CONFIG_ERROR, error=(
            "config module unavailable; cannot resolve harness configuration"))
    try:
        cfg = loader(resolved_path)
    except FileNotFoundError:
        return ConfigState(CONFIG_MISSING, error=(
            "harness config not found at %s - run ./setup.sh or copy "
            "harness_config.example.json to create it"
            % os.path.abspath(resolved_path)))
    except PermissionError as exc:
        return ConfigState(CONFIG_UNREADABLE, error=(
            "harness config %s is not readable (%s) - check the file "
            "permissions" % (os.path.abspath(resolved_path), exc)))
    except IsADirectoryError as exc:
        return ConfigState(CONFIG_UNREADABLE, error=(
            "harness config path %s is a directory, not a file"
            % os.path.abspath(resolved_path)))
    except OSError as exc:
        return ConfigState(CONFIG_UNREADABLE, error=(
            "harness config %s is not readable (%s)"
            % (os.path.abspath(resolved_path), exc)))
    except json.JSONDecodeError as exc:
        return ConfigState(CONFIG_MALFORMED, error=(
            "harness config %s is not valid JSON (line %d, column %d: %s)"
            % (os.path.abspath(resolved_path), exc.lineno, exc.colno, exc.msg)))
    except ValueError as exc:
        return ConfigState(CONFIG_INVALID, error=(
            "harness config %s: %s" % (os.path.abspath(resolved_path), exc)))
    except Exception as exc:
        return ConfigState(CONFIG_ERROR, error=(
            "unexpected failure resolving harness config %s (%s: %s)"
            % (os.path.abspath(resolved_path), type(exc).__name__, exc)))
    if not isinstance(cfg, dict):
        return ConfigState(CONFIG_ERROR, error=(
            "harness config %s resolved to a non-object (%s); the loader "
            "contract guarantees a dict"
            % (os.path.abspath(resolved_path), type(cfg).__name__)))
    return ConfigState(CONFIG_OK, cfg=cfg)


def _require_config(path=None):
    """The strict configuration seam (AR-004, O-3) for operations whose
    prerequisites cannot be established without valid configuration.

    Returns the resolved dict when ``ok``; otherwise raises ``ConfigError``
    with the classified, actionable diagnostic. Optional consumers may
    catch ``ConfigError`` to apply an authorized consumption-time
    default; a failure is never a resolved configuration."""
    state = _resolve_config_state(path)
    if not state.ok:
        raise ConfigError(state.status, state.error)
    return state.cfg


def _resolve_state_file(cfg, root, state_file=None):
    root = Path(root)
    if state_file:
        p = Path(state_file)
        return p if p.is_absolute() else root / p
    if isinstance(cfg, dict) and cfg.get("state_file"):
        p = Path(cfg["state_file"])
        return p if p.is_absolute() else root / p
    return root / DEFAULT_STATE_FILE


def _load_json_file(path, default=None):
    try:
        p = Path(path)
        if not p.is_file():
            return default
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Markdown renderer (minimal, stdlib only)
# ---------------------------------------------------------------------------

def _inline_format(text):
    escaped = _html.escape(str(text), quote=False)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return escaped


def render_markdown(md):
    """Render a small markdown subset to HTML.

    Supports headings, bullets, ordered lists, bold, inline code,
    fenced code blocks, horizontal rules and paragraphs. HTML in the
    source is escaped.
    """
    if not md:
        return ""
    parts = []
    list_type = None

    def flush_list():
        nonlocal list_type
        if list_type == "ul":
            parts.append("</ul>")
        elif list_type == "ol":
            parts.append("</ol>")
        list_type = None

    def start_list(kind):
        nonlocal list_type
        if list_type != kind:
            flush_list()
            parts.append(f"<{kind}>")
            list_type = kind

    in_code = False
    code_lines = []
    for line in str(md).splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                parts.append("<pre><code>" + _html.escape("\n".join(code_lines)) + "</code></pre>")
                code_lines = []
                in_code = False
            else:
                flush_list()
                in_code = True
                code_lines = []
            continue
        if in_code:
            code_lines.append(line)
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_list()
            level = len(heading.group(1))
            parts.append(f"<h{level}>{_inline_format(heading.group(2))}</h{level}>")
            continue
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        if bullet:
            start_list("ul")
            parts.append(f"<li>{_inline_format(bullet.group(1))}</li>")
            continue
        ordered = re.match(r"^\d+\.\s+(.*)$", stripped)
        if ordered:
            start_list("ol")
            parts.append(f"<li>{_inline_format(ordered.group(1))}</li>")
            continue
        if stripped in ("---", "***", "___"):
            flush_list()
            parts.append("<hr>")
            continue
        if not stripped:
            flush_list()
            continue
        flush_list()
        parts.append(f"<p>{_inline_format(stripped)}</p>")
    if in_code:
        parts.append("<pre><code>" + _html.escape("\n".join(code_lines)) + "</code></pre>")
    flush_list()
    return "\n".join(parts)


markdown_to_html = render_markdown


# ---------------------------------------------------------------------------
# GPU telemetry (injectable, graceful on failure)
# ---------------------------------------------------------------------------

def _gpu_unavailable(error=None):
    return {
        "available": False,
        "status": "unavailable",
        "temperature_c": None,
        "temperature": None,
        "memory_used_mb": None,
        "memory_used": None,
        "memory_total_mb": None,
        "memory_total": None,
        "error": str(error) if error else None,
    }


def _to_number(value):
    try:
        return int(value)
    except Exception:
        try:
            f = float(value)
            return int(f) if f.is_integer() else f
        except Exception:
            return None


def _call_runner(runner, cmd, timeout):
    try:
        return runner(cmd, timeout=timeout)
    except TypeError:
        return runner(cmd)


def _result_rc_out(result):
    if isinstance(result, tuple) and len(result) == 2:
        return result[0], result[1]
    return getattr(result, "returncode", 0), getattr(result, "stdout", "") or ""


# T61: short-lived TTL cache for the default (runner=None) nvidia-smi path.
# The dashboard auto-refreshes /api/state every 3 s; caching for 5 s cuts
# the subprocess churn in half without readings that age meaningfully.
# Injected runners are NEVER cached (frozen test seams rely on live calls).
_GPU_CACHE = {"ts": 0.0, "result": None}
_GPU_CACHE_TTL_SEC = 5.0


def _gpu_cache_fresh():
    """The cached GPU dict (a copy) when within the TTL, else None."""
    cached = _GPU_CACHE.get("result")
    if isinstance(cached, dict):
        try:
            age = time.monotonic() - float(_GPU_CACHE.get("ts", 0.0))
        except (TypeError, ValueError):
            return None
        if 0.0 <= age < _GPU_CACHE_TTL_SEC:
            return dict(cached)
    return None


def get_gpu_info(runner=None, timeout=GPU_TIMEOUT_SEC, cfg=None):
    """Query nvidia-smi; return a dict, never raising.

    ``runner`` is an injectable seam: a callable taking a command list
    (optionally with ``timeout=``) and returning either a
    ``CompletedProcess``-like object or a ``(rc, output)`` tuple.

    T61: the default path (``runner=None``) is memoized for
    ``_GPU_CACHE_TTL_SEC`` and hands back copies; injected runners always
    query live and are never cached. ``cfg`` is accepted for caller
    convenience and intentionally unused (frozen signature).
    """
    if runner is None:
        fresh = _gpu_cache_fresh()
        if fresh is not None:
            return fresh
        result = _query_gpu(None, timeout)
        _GPU_CACHE["ts"] = time.monotonic()
        _GPU_CACHE["result"] = result
        return dict(result)
    return _query_gpu(runner, timeout)


def _query_gpu(runner, timeout):
    """The uncached nvidia-smi query (the former get_gpu_info body)."""
    cmd = [
        "nvidia-smi",
        "--query-gpu=temperature.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    ]
    try:
        if runner is not None:
            result = _call_runner(runner, cmd, timeout)
        else:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout
            )
    except Exception as exc:
        return _gpu_unavailable(exc)
    rc, out = _result_rc_out(result)
    if rc != 0 or not str(out).strip():
        return _gpu_unavailable(str(out).strip() or "nvidia-smi failed")
    try:
        fields = str(out).strip().splitlines()[0].split(",")
        temp = _to_number(fields[0].strip()) if len(fields) >= 1 else None
        used = _to_number(fields[1].strip()) if len(fields) >= 2 else None
        total = _to_number(fields[2].strip()) if len(fields) >= 3 else None
    except Exception as exc:
        return _gpu_unavailable(exc)
    return {
        "available": True,
        "status": "ok",
        "temperature_c": temp,
        "temperature": temp,
        "memory_used_mb": used,
        "memory_used": used,
        "memory_total_mb": total,
        "memory_total": total,
        "error": None,
    }


gpu_info = get_gpu_info
get_gpu_telemetry = get_gpu_info


# ---------------------------------------------------------------------------
# Commits via git log (injectable)
# ---------------------------------------------------------------------------

def get_commits(n=DEFAULT_COMMITS, cwd=None, runner=None, timeout=GIT_TIMEOUT_SEC):
    """Return the last ``n`` commits as a list of dicts (never raises)."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 1 or n > MAX_COMMITS:
        raise ValueError("n must be an int between 1 and %d" % MAX_COMMITS)
    cmd = [
        "git",
        "log",
        "-n=%d" % n,
        "--no-pager",
        "--format=%H%x1f%h%x1f%s%x1f%ci%x1f%an",
    ]
    try:
        if runner is not None:
            result = _call_runner(runner, cmd, timeout)
        else:
            result = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
    except Exception:
        return []
    rc, out = _result_rc_out(result)
    if rc != 0:
        return []
    commits = []
    for line in str(out).splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f")
        if len(parts) == 5:
            full, short, subject, date, author = parts
        elif len(parts) >= 1:
            full = parts[0]
            short = full[:7]
            subject = parts[1] if len(parts) > 1 else ""
            date = parts[2] if len(parts) > 2 else ""
            author = parts[3] if len(parts) > 3 else ""
        else:
            continue
        commits.append({
            "hash": full,
            "short_hash": short,
            "subject": subject,
            "date": date,
            "author": author,
            "message": subject,
            "commit": full,
        })
    return commits


list_commits = get_commits
fetch_commits = get_commits


# ---------------------------------------------------------------------------
# State / tasks board
# ---------------------------------------------------------------------------

def _load_manifest(root):
    path = Path(root) / TASKS_FILENAME
    if not path.is_file():
        return []
    data = _load_json_file(path, None)
    if isinstance(data, dict):
        tickets = data.get("tickets")
        return tickets if isinstance(tickets, list) else []
    if isinstance(data, list):
        return data
    return []


def _state_entry(state_data, ticket_id):
    if not isinstance(state_data, dict) or not ticket_id:
        return {}
    tickets = state_data.get("tickets")
    if isinstance(tickets, dict) and ticket_id in tickets and isinstance(tickets[ticket_id], dict):
        return tickets[ticket_id]
    if isinstance(tickets, list):
        for entry in tickets:
            if isinstance(entry, dict) and entry.get("id") == ticket_id:
                return entry
    entry = state_data.get(ticket_id)
    return entry if isinstance(entry, dict) else {}


def _ticket_view(ticket, state_data):
    if not isinstance(ticket, dict):
        return {"id": str(ticket), "title": str(ticket), "status": "pending",
                "high_water_mark": 0, "best_passed": 0, "failures": [],
                "failure_logs": [], "hints": [], "hint_logs": [],
                "notes": "", "result": "", "expandable": False}
    view = dict(ticket)
    ticket_id = view.get("id") or view.get("ticket_id") or ""
    entry = _state_entry(state_data, ticket_id)
    view["id"] = ticket_id
    view["title"] = view.get("title") or ticket_id
    view["status"] = view.get("status") or entry.get("status") or "pending"
    high = view.get("high_water_mark")
    if high is None:
        high = view.get("best_passed", entry.get("high_water_mark", entry.get("best_passed", 0)))
    view["high_water_mark"] = high
    view["best_passed"] = view.get("best_passed", high)
    failures = view.get("failures") or view.get("failure_logs") or view.get("failed_tests") or entry.get("failures") or []
    hints = view.get("hints") or view.get("hint_logs") or entry.get("hints") or []
    view["failures"] = failures
    view["failure_logs"] = failures
    view["hints"] = hints
    view["hint_logs"] = hints
    view["notes"] = view.get("notes") or entry.get("notes") or ""
    view["result"] = view.get("result") or entry.get("result") or ""
    view["expandable"] = bool(view["notes"] or view["result"] or failures or hints)
    return view


def weighted_progress(tasks):
    """Weighted progress: done 1, blocked 0.5, skipped 0.25, pending 0 (§10.4)."""
    if not tasks:
        return 0.0
    weights = {"done": 1.0, "blocked": 0.5, "skipped_dep": 0.25, "skipped": 0.25}
    return sum(weights.get((t.get("status") if isinstance(t, dict) else ""), 0.0) for t in tasks) / len(tasks)


def read_log_tail(root, name, lines=50):
    """Bounded log tail; returns (status, payload). Unsafe/absent -> 400/404."""
    if not name or "/" in name or "\\" in name or name.startswith(".") or ".." in name:
        return 400, {"error": "unsafe log name", "status": 400}
    root_resolved = Path(root).resolve()
    p = (root_resolved / name).resolve()
    if p.parent != root_resolved:
        return 400, {"error": "unsafe log name", "status": 400}
    if not p.is_file():
        return 404, {"error": "log not found", "status": 404}
    try:
        n = max(1, min(int(lines), 200))
        tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except Exception as exc:
        return 500, {"error": str(exc), "status": 500}
    return 200, {"name": name, "lines": tail}


def build_state(cfg=None, root=None, state_file=None, gpu_runner=None,
                config_path=None, config_state=None):
    """Build the /api/state payload.

    AR-004 (O-7): ``config_state`` (a ConfigState) describes the current
    configuration validity for this payload. ``config`` carries the
    resolved dict only when the state is ``ok``; otherwise it is null and
    ``config_status``/``config_error`` communicate the failure. Direct
    callers passing ``cfg`` keep the historical contract: the given dict
    is reported as resolved. With neither, the effective configuration
    path is resolved once for this payload."""
    if config_state is None:
        if isinstance(cfg, dict):
            config_state = ConfigState.resolved(cfg)
        else:
            config_state = _resolve_config_state(config_path)
    cfg = config_state.cfg
    root_path = Path(root) if root else Path.cwd()
    resolved = _resolve_state_file(cfg, root_path, state_file)
    state_data = _load_json_file(resolved, {})
    if state_data is None:
        state_data = {}
    tasks = [_ticket_view(t, state_data) for t in _load_manifest(root_path)]
    return {
        "config": cfg,
        "config_status": config_state.status,
        "config_error": config_state.error,
        "state": state_data,
        "tasks": tasks,
        "gpu": get_gpu_info(runner=gpu_runner),
        "root": str(root_path),
        "state_file": str(resolved),
        "runtime": config.load_runtime_overlay(root_path / config.RUNTIME_FILE),
        "queue": _load_queue_projects(root_path),
        "progress": weighted_progress(tasks),
        "merge_ready": find_merge_ready_projects(root_path),
        "last_merge": _last_unrolled_merge(root_path),
    }


get_state = build_state
collect_state = build_state


def _current_config_state(server):
    """The configuration state applicable to display and catalog endpoints
    (AR-004, O-5; correction: strictly server-scoped).

    A file-based server re-resolves per request so post-startup
    deterioration and recovery are both recognized; an injected-cfg
    server keeps its startup snapshot. The startup-bound socket binding
    (server.host/server.port) never changes with the file. A server
    object without a configuration source gets an explicit error state -
    it never silently borrows the process CWD (AR-004 correction)."""
    source = getattr(server, "config_source_path", None)
    if source is not None:
        return _resolve_config_state(source)
    state = getattr(server, "config_state", None)
    if isinstance(state, ConfigState):
        return state
    cfg = getattr(server, "config", None)
    if isinstance(cfg, dict):
        return ConfigState.resolved(cfg)
    return ConfigState(CONFIG_ERROR, error=(
        "server has no configuration source; refusing to resolve against "
        "the process working directory"))


def _server_operation_config(server):
    """Return ``(state, operation_config)`` for one server-owned request
    (AR-004 correction).

    File-based servers re-resolve their pinned source; the freshly
    resolved dict is already request-isolated. Injected-cfg servers hand
    out a deep copy of their startup snapshot, so no downstream consumer
    can ever mutate the server's configuration (owner requirement:
    verified with a deliberately mutating consumer)."""
    source = getattr(server, "config_source_path", None)
    if source is not None:
        state = _resolve_config_state(source)
        return state, (state.cfg if state.ok else None)
    state = _current_config_state(server)
    if not state.ok:
        return state, None
    return state, copy.deepcopy(state.cfg)


# ---------------------------------------------------------------------------
# Architect Studio defaults (§8.1) - module-level monkeypatchable seams
# ---------------------------------------------------------------------------

def _role_temperature(cfg, role, default=0.35):
    try:
        if isinstance(cfg, dict):
            roles = cfg.get("roles")
            if isinstance(roles, dict):
                role_cfg = roles.get(role)
                if isinstance(role_cfg, dict) and isinstance(role_cfg.get("temperature"), (int, float)):
                    return role_cfg["temperature"]
    except Exception:
        pass
    return default


def _chat_timeout(cfg):
    try:
        if isinstance(cfg, dict):
            runtime = cfg.get("runtime")
            if isinstance(runtime, dict) and isinstance(runtime.get("chat_timeout_sec"), (int, float)):
                return runtime["chat_timeout_sec"]
    except Exception:
        pass
    return 1800


def _planner_chat_completion(cfg, messages, role="planner_and_triage"):
    # T64 (§14.17): every dashboard LLM call - Studio brainstorming,
    # read-request rounds, compile stages and retries - passes the §6.7
    # thermal guard before it leaves the process. The module-level
    # thermal_guard seam (imported from harness above) is monkeypatchable;
    # a missing harness import simply skips the guard.
    _guard = globals().get("thermal_guard")
    if callable(_guard):
        _guard(cfg)
    _ensure = globals().get("ensure_server")
    if callable(_ensure):
        _ensure(cfg, role)
    _resolve = globals().get("resolve_endpoint")
    if not callable(_resolve):
        raise RuntimeError("resolve_endpoint unavailable")
    url, model = _resolve(cfg, role)
    _chat = globals().get("chat_completion")
    if not callable(_chat):
        raise RuntimeError("chat_completion unavailable")
    default_temp = 0.35 if role == "planner_and_triage" else 0.7
    extra = {}
    try:  # T48 (§8.2): signature-checked max_tokens passthrough, same
        # tolerance pattern as _chat_send_with_role (§11.4); inert until the
        # chat seam grows a max_tokens parameter (harness follow-up).
        _params = inspect.signature(_chat).parameters
        if ("max_tokens" in _params or any(
                p.kind is p.VAR_KEYWORD for p in _params.values())):
            extra["max_tokens"] = config.get_stage1_max_tokens(cfg)
    except (TypeError, ValueError):
        pass
    return _chat(
        url,
        model,
        messages,
        temperature=_role_temperature(cfg, role, default_temp),
        timeout=_chat_timeout(cfg),
        **extra,
    )


def studio_guide_endpoint(cfg):
    """T70 (§20): the studio_guide sidekick endpoint for lightweight
    Studio chat (auto mode + a discovered/configured small model), else
    None so the frozen planner_and_triage path stays. Never raises."""
    try:
        return config.resolve_studio_guide(cfg)
    except Exception:
        return None


def _guide_chat_completion(cfg, guide, messages):
    """T70 (§20): route a chat through the resolved studio_guide
    endpoint (loopback, unmanaged, low temperature)."""
    _chat = globals().get("chat_completion")
    url = guide.get("url")
    model = guide.get("model")
    if not callable(_chat) or not url or not model:
        raise RuntimeError("studio guide endpoint unavailable")
    return _chat(url, model, messages, guide.get("temperature", 0.2))


def _override_chat_completion(cfg, override, messages, role_name):
    """T94 (§44): route a Studio chat through an explicitly selected
    discovered-model endpoint (payload-supplied url + model). The role's
    configured temperature/timeout still apply; the §6.7 thermal guard
    rides every dashboard LLM call, but no managed server is started
    for an external loopback endpoint."""
    _guard = globals().get("thermal_guard")
    if callable(_guard):
        _guard(cfg)
    _chat = globals().get("chat_completion")
    if not callable(_chat):
        raise RuntimeError("chat_completion unavailable")
    default_temp = 0.35 if role_name == "planner_and_triage" else 0.7
    return _chat(override.get("url"), override.get("model"), messages,
                 temperature=_role_temperature(cfg, role_name, default_temp),
                 timeout=_chat_timeout(cfg))


def _planner_context_window(cfg):
    """The planner role's optional ``context_window`` config (T54, §14.9):
    missing, non-dict, or garbage values yield None (baseline budget).
    Never raises."""
    try:
        roles = cfg.get("roles") if isinstance(cfg, dict) else None
        role = (roles.get("planner_and_triage")
                if isinstance(roles, dict) else None)
        return role.get("context_window") if isinstance(role, dict) else None
    except Exception:
        return None


def _studio_context_block(target_path, cfg=None):
    """Bounded workspace-context block for Studio chat (T47, §14.4).

    '' when target_path is empty or does not point at an existing
    directory; '~' expanded via os.path.expanduser (mirrors
    architect_compile, §14.1). T54 (§14.9): the block budget scales with
    the planner role's optional ``context_window`` config via
    ``compute_studio_context_budget``; without the key (or on any config
    problem) the frozen 9000 baseline applies and the block stays
    byte-identical. Never raises.
    """
    if not target_path:
        return ""
    expanded = os.path.expanduser(str(target_path).strip())
    try:
        if cfg is None:
            try:
                cfg = _require_config()
            except ConfigError:
                cfg = None  # AR-004 (O-6): authorized consumption-time default
        budget_fn = getattr(_architect_compiler_module, "compute_studio_context_budget", None)
        max_chars = (budget_fn(_planner_context_window(cfg))
                     if callable(budget_fn) else _architect_compiler_module.STUDIO_CONTEXT_CLIP)
        return _architect_compiler_module.studio_context_block(expanded, max_chars=max_chars)
    except Exception:
        return ""


def _write_approved_plan_artifact(target_path, text):
    """Best-effort runtime handoff artifact (T50, §14.5): the distilled
    approved plan lands in the target's .harness_approved_plan.md (git
    ignored) so the build has an auditable on-disk spec. T65 (§14.18):
    the text is sanitized through sanitize_machine_facts first, so a raw
    machine path in the transcript can never block the §15.4 merge gate.
    Never raises."""
    try:
        root = os.path.expanduser(str(target_path).strip())
        os.makedirs(root, exist_ok=True)
        body = str(text)
        sanitize = getattr(_architect_compiler_module,
                           "sanitize_machine_facts", None)
        if callable(sanitize):
            try:
                body = sanitize(body)
            except Exception:
                pass
        with open(os.path.join(root, _architect_compiler_module.APPROVED_PLAN_FILE), "w",
                  encoding="utf-8") as fh:
            fh.write(body)
    except Exception:
        pass


def architect_approve_plan(payload):
    """Default approve-plan seam (T56, §14.10): record the user's plan
    approval server-side before the build starts. Distills the snapshot
    into the clean build spec and best-effort writes the
    .harness_approved_plan.md handoff artifact, so an approval survives
    a closed tab. Returns {ok, artifact_written, plan_chars}; raises
    ValueError on a bad-shape payload (mapped to HTTP 400 by the
    handler) - anything else propagates (mapped to HTTP 502)."""
    if (not isinstance(payload, dict)
            or not str(payload.get("target_path") or "").strip()
            or not payload.get("transcript")):
        raise ValueError("target_path and transcript are required")
    target_path = os.path.expanduser(str(payload.get("target_path")).strip())
    transcript = payload.get("transcript")
    distilled = _architect_compiler_module.distill_approved_plan(transcript)
    text = (distilled if isinstance(distilled, str) and distilled.strip()
            else transcript)
    _write_approved_plan_artifact(target_path, text)
    artifact_written = os.path.isfile(
        os.path.join(target_path, _architect_compiler_module.APPROVED_PLAN_FILE))
    return {"ok": True, "artifact_written": artifact_written,
            "plan_chars": len(str(text))}


def _file_tools_block(target_path):
    """Bounded file-inspection protocol block for Studio chat (T51, §14.6).

    '' when target_path is empty or does not point at an existing
    directory; '~' expanded (mirrors _studio_context_block, §14.4).
    Never raises.
    """
    if not target_path:
        return ""
    expanded = os.path.expanduser(str(target_path).strip())
    try:
        if not os.path.isdir(expanded):
            return ""
        return _architect_compiler_module.file_tools_prompt_block()
    except Exception:
        return ""


def _resolved_target_dir(target_path):
    """Expanded existing-directory target for the T51 read loop, else ''."""
    if not target_path:
        return ""
    expanded = os.path.expanduser(str(target_path).strip())
    return expanded if os.path.isdir(expanded) else ""


def _last_user_text(messages):
    """The content of the most recent user message, or '' (T73, §23)."""
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content")
            return content if isinstance(content, str) else ""
    return ""


def _user_profile_context(target_path, goal_text=""):
    """T74 (§24): <user_profile> + <ecosystem_defaults> block for Studio
    chat; '' when no target folder is active (the frozen target_path=None
    prompt shape never sees it). Never raises."""
    if not target_path:
        return ""
    try:
        expanded = os.path.expanduser(str(target_path).strip())
        if not os.path.isdir(expanded):
            return ""
        return _architect_compiler_module.user_profile_context_block(
            expanded, goal_text=goal_text)
    except Exception:
        return ""


def _harness_root_dir():
    """T93 (§43): the harness root directory carrying user_preferences.md
    (the module's own directory - the same resolution as the T88 self-mode
    USER_GUIDE root). Pure path math; never raises."""
    return os.path.dirname(os.path.abspath(__file__))


def _preferences_file_name(cfg=None):
    """T93 (§43): the configured user_preferences_file document name from
    the effective config; None degrades to the compiler default.
    AR-004 (O-6): an unresolvable configuration applies the authorized
    consumption-time default (None) explicitly; invalid configuration is
    never treated as a resolved configuration."""
    if cfg is None:
        try:
            cfg = _require_config()
        except ConfigError:
            cfg = None
    if isinstance(cfg, dict):
        cand = cfg.get("user_preferences_file")
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    return None


def _user_preferences_context(cfg=None):
    """T93 (§43): the cross-project [User Preferences] block for the
    Studio system prompt - it rides every chat regardless of target_path
    (cross-project by design); '' when user_preferences.md is missing,
    unreadable or whitespace-only, so the frozen target_path=None prompt
    shape never sees it without a document. Never raises."""
    try:
        return _architect_compiler_module.user_preferences_context_block(
            _harness_root_dir(), file_name=_preferences_file_name(cfg))
    except Exception:
        return ""


def _live_build_context(target_path):
    """T78 (§28): <live_build_status> block for Studio chat while a build
    is active on the target folder; '' when no target folder is active or
    nothing is being built (the frozen target_path=None prompt shape never
    sees it). Never raises."""
    if not target_path:
        return ""
    try:
        expanded = os.path.expanduser(str(target_path).strip())
        if not os.path.isdir(expanded):
            return ""
        return _architect_compiler_module.live_build_context_block(expanded)
    except Exception:
        return ""


def _user_guide_block(target_path, last_user_text="", guide_root=None):
    """T88 (§38): bounded USER_GUIDE.md excerpt for the Studio system
    prompt. Target mode: strictly ``target_dir / USER_GUIDE.md``.
    Self-mode (no target): question-gated - the block only rides the
    prompt when the user actually asks a question, so the frozen
    target_path=None prompt shape never sees it otherwise. Never raises."""
    try:
        target_dir = _resolved_target_dir(target_path)
        if target_dir:
            guide = os.path.join(target_dir, "USER_GUIDE.md")
        else:
            if "?" not in (last_user_text or ""):
                return ""
            base = str(guide_root
                       or os.path.dirname(os.path.abspath(__file__)))
            guide = os.path.join(base, "USER_GUIDE.md")
        if not os.path.isfile(guide):
            return ""
        with open(guide, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        excerpt = text[:6000]
        return ("<user_guide>\nThe project's USER_GUIDE.md (plain-English "
                "end-user guide) currently says:\n" + excerpt
                + "\n</user_guide>")
    except Exception:
        return ""


def restore_checkpoint(payload=None, root=None):
    """T88 (§38): one-click pre-run checkpoint restore seam for the
    Monitor's Restore button. Resolves the target folder (payload
    project override, else the server root) and the checkpoint tag
    (payload tag override, else the overlay's latest_checkpoint), then
    delegates to harness.restore_prerun_checkpoint. Never raises."""
    try:
        payload = payload if isinstance(payload, dict) else {}
        target = str(payload.get("project") or root or "").strip()
        if not target or not os.path.isdir(target):
            return {"ok": False,
                    "error": "no project folder to restore was given"}
        tag = str(payload.get("tag") or "").strip()
        if not tag:
            overlay = config.load_runtime_overlay(
                os.path.join(target, config.RUNTIME_FILE))
            tag = str(overlay.get("latest_checkpoint") or "").strip()
        if not tag:
            return {"ok": False,
                    "error": "no pre-run checkpoint has been recorded yet"}
        import harness as _harness
        result = _harness.restore_prerun_checkpoint(target, tag)
        if not isinstance(result, dict):
            result = {"ok": False, "error": "invalid restore result"}
        return result
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def architect_chat_send(messages, role=None, target_path=None,
                        model_override=None, cfg=None):
    """Default chat seam: prepend system prompt, route to ``role``.

    ``role`` defaults to planner_and_triage; the frozen one-arg call
    ``architect_chat_send(messages)`` keeps working (§11.4). An optional
    ``target_path`` (T47, §14.4) points the chat at an existing project
    folder: its bounded workspace context is appended to the system
    prompt; empty/missing paths keep the frozen exact-prompt shape.
    When the target is an existing directory, T51 (§14.6) also appends
    the read-only file-inspection protocol block and runs up to
    ``MAX_CHAT_READ_ROUNDS`` grounded inspection rounds before returning.
    T94 (§44): an optional ``model_override`` ({"url", "model"}) from
    the Studio discovered-models picker routes the chat through that
    explicit loopback endpoint instead of the configured role.
    """
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty list")
    if role is not None and (not isinstance(role, str)
                             or role not in config.REQUIRED_ROLES):
        raise ValueError("invalid role: %r" % (role,))
    # T94 (§44): the picker override must be a dict with non-empty
    # string url + model; anything else is a ValueError (the HTTP route
    # pre-validates to a 400, mirroring the role handling).
    if model_override is not None and not (
            isinstance(model_override, dict)
            and isinstance(model_override.get("url"), str)
            and model_override.get("url", "").strip()
            and isinstance(model_override.get("model"), str)
            and model_override.get("model", "").strip()):
        raise ValueError("invalid model_override: expected {'url': ..., "
                         "'model': ...}")
    if cfg is None:
        cfg = _require_config()  # AR-004 (O-3): configuration-required op
    elif not isinstance(cfg, dict):
        # AR-004 correction: an explicitly supplied operational
        # configuration must be a resolved dict; junk is never consumed.
        raise ValueError("cfg must be a resolved configuration dict")
    try:
        system_prompt = _architect_compiler_module.ARCHITECT_SYSTEM_PROMPT
    except Exception as exc:
        raise RuntimeError(str(exc))
    block = _studio_context_block(target_path, cfg)
    if block:
        system_prompt = system_prompt + "\n\n" + block
    tools_block = _file_tools_block(target_path)
    if tools_block:
        system_prompt = system_prompt + "\n\n" + tools_block
    # T74 (§24): communication memory + autonomous stack defaults ride the
    # Studio system prompt only when a target folder is active; the frozen
    # target_path=None prompt shape never sees them.
    profile_block = _user_profile_context(target_path,
                                          _last_user_text(messages))
    if profile_block:
        system_prompt = system_prompt + "\n\n" + profile_block
    # T78 (§28): live build narration rides the Studio system prompt only
    # when a build is active on the target folder; the frozen
    # target_path=None prompt shape never sees it.
    live_block = _live_build_context(target_path)
    if live_block:
        system_prompt = system_prompt + "\n\n" + live_block
    # T88 (§38): the living USER_GUIDE excerpt rides the Studio system
    # prompt for an active target folder; in self-mode it only rides when
    # the user actually asks a question (the frozen target_path=None
    # prompt shape never sees it otherwise).
    guide_block = _user_guide_block(target_path, _last_user_text(messages))
    if guide_block:
        system_prompt = system_prompt + "\n\n" + guide_block
    # T93 (§43): cross-project user preferences - a "remember that I
    # prefer ..." statement is stored before the dispatch so the fresh
    # preference rides the very same prompt, then the bounded [User
    # Preferences] block rides every Studio chat regardless of
    # target_path (a missing/empty document keeps the frozen shape
    # byte-identical).
    remember_clause = _architect_compiler_module.extract_preference_statement(
        _last_user_text(messages))
    if remember_clause:
        changed = False
        try:
            changed = _architect_compiler_module.remember_user_preference(
                _harness_root_dir(), remember_clause,
                file_name=_preferences_file_name(cfg))
        except Exception:
            changed = False
        if changed:
            pref_msg = "Remembered your preference: " + remember_clause
            print(pref_msg)
            import harness as _harness
            _harness.log_harness_event(pref_msg)
    prefs_block = _user_preferences_context(cfg)
    if prefs_block:
        system_prompt = system_prompt + "\n\n" + prefs_block
    # T73 (§23): decisive "just build it" fast-track - an actionable goal
    # with an active target folder locks discovery immediately; the frozen
    # target_path=None prompt shape never sees the clause.
    if (_resolved_target_dir(target_path)
            and _architect_compiler_module.is_actionable_goal(
                _last_user_text(messages))):
        system_prompt = (system_prompt
                         + _architect_compiler_module.JUST_BUILD_IT_CLAUSE)
    full = [{"role": "system", "content": system_prompt}] + list(messages)
    # T92 (§42): compact the Studio context before the first planner
    # dispatch so a long brainstorming transcript can never blow the
    # VRAM context budget; frozen short chats stay byte-identical.
    compacted = _architect_compiler_module.compact_studio_history(full)
    folded = (sum(1 for m in full
                  if not (isinstance(m, dict) and m.get("role") == "system"))
              - sum(1 for m in compacted
                    if not (isinstance(m, dict) and m.get("role") == "system")))
    if folded > 0:
        compact_msg = ("Compacted %d earlier Studio turns to keep VRAM "
                       "context fast" % folded)
        print(compact_msg)
        import harness as _harness
        _harness.log_harness_event(compact_msg)
    full = compacted
    role_name = role or "planner_and_triage"
    # T70 (§20): the studio_guide sidekick - lightweight chat routing
    # (auto mode + a discovered/configured small model) while no explicit
    # role was chosen; manual mode or garbage keep the frozen
    # planner_and_triage path. T94 (§44): an explicit model_override
    # from the Studio picker wins over the sidekick entirely.
    guide = studio_guide_endpoint(cfg) if role is None else None
    if model_override is not None:
        guide = None

    def _route_chat(msgs):
        if model_override is not None:
            return _override_chat_completion(cfg, model_override, msgs,
                                             role_name)
        if isinstance(guide, dict):
            return _guide_chat_completion(cfg, guide, msgs)
        return _planner_chat_completion(cfg, msgs, role_name)

    reply = _route_chat(full)
    # T51 (§14.6): bounded read-only inspection loop - purely reads, zero
    # mutations; the protocol block never reaches the user. T82 (§32):
    # <list_dir> rounds ride the same cap; <read_request> keeps precedence
    # when a reply carries both tags.
    target_dir = _resolved_target_dir(target_path)
    rounds = 0
    max_rounds = getattr(_architect_compiler_module, "MAX_CHAT_READ_ROUNDS", 3)
    while target_dir and rounds < max_rounds:
        request = _architect_compiler_module.extract_read_request(reply)
        list_path = None
        if not request:
            list_path = _architect_compiler_module.extract_list_dir_request(reply)
        if not request and list_path is None:
            break
        rounds += 1
        if request:
            result = _architect_compiler_module.format_read_result_block(request, target_dir)
        else:
            result = _architect_compiler_module.format_list_dir_result_block(list_path, target_dir)
        full = full + [{"role": "assistant", "content": reply},
                       {"role": "user", "content": result}]
        reply = _route_chat(full)
    if isinstance(reply, str):
        reply = _architect_compiler_module.strip_read_request(reply)
        # T53 (§14.8): conversational vision evolution - a <vision_update>
        # block is saved to the target's VISION.md (best effort; the guard
        # may refuse) and the tag is always stripped from the visible reply.
        if target_dir:
            try:
                update = _architect_compiler_module.extract_vision_update(reply)
                if update is not None:
                    try:
                        # T58 (§14.13): repair minor model formatting
                        # drift before saving; an unrepairable payload
                        # falls back to the raw text (frozen T53
                        # behavior - never refused, never crashed on).
                        _architect_compiler_module.write_vision_md(
                            target_dir,
                            _architect_compiler_module.normalize_vision_md(update) or update)
                    except Exception:
                        pass
                reply = _architect_compiler_module.strip_vision_update(reply)
            except Exception:
                pass
    return reply


def _chat_send_with_role(messages, role, target_path=None, model_override=None,
                         cfg=None):
    """Call the architect_chat_send seam with an optional role, an
    optional target_path (T47) and an optional model_override (T94),
    tolerating the frozen one-arg signature (§11.4): signature-checked,
    never double-called; a seam without the override parameter simply
    drops it so the frozen degradations stay green.

    AR-004 correction: an explicitly supplied ``cfg`` (the owning
    server's resolved configuration) is propagated to the seam when its
    signature accepts it; a seam that cannot accept it makes dispatch
    fail loudly - explicit configuration is never silently dropped and
    the seam is never left to substitute an independent resolution.
    """
    fn = globals()["architect_chat_send"]
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    has_role = ("role" in params
                or any(p.kind == p.VAR_POSITIONAL for p in params.values()))
    has_tp = ("target_path" in params
              or any(p.kind == p.VAR_KEYWORD for p in params.values()))
    has_mo = ("model_override" in params
              or any(p.kind is p.VAR_KEYWORD for p in params.values()))
    has_cfg = ("cfg" in params
               or any(p.kind == p.VAR_KEYWORD for p in params.values()))
    if cfg is not None and not has_cfg:
        raise RuntimeError(
            "chat seam cannot accept explicit configuration; refusing to "
            "drop the server-owned config or substitute independent "
            "resolution")
    cfg_kw = {"cfg": cfg} if cfg is not None else {}
    if model_override and has_mo:
        if target_path and has_tp and has_role:
            return fn(messages, role, target_path=target_path,
                      model_override=model_override, **cfg_kw)
        if has_role:
            return fn(messages, role, model_override=model_override, **cfg_kw)
        return fn(messages, model_override=model_override, **cfg_kw)
    if target_path and has_tp:
        if has_role:
            return fn(messages, role, target_path=target_path, **cfg_kw)
        return fn(messages, target_path=target_path, **cfg_kw)
    if role is None:
        return fn(messages, **cfg_kw)
    if has_role:
        return fn(messages, role, **cfg_kw)
    return fn(messages, **cfg_kw)


def architect_adopt(payload, cfg=None):
    """T69 (§19) default adopt seam: zero-transcript adoption routed
    through adopt_existing_project (worktree + agent/compile-* branch,
    backup, stale-config guard, merge)."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(str(payload.get("target_path") or "").strip())
    if not target_path:
        raise ValueError("missing target_path")
    if cfg is None:
        cfg = _require_config()  # AR-004 (O-3): configuration-required op
    elif not isinstance(cfg, dict):
        # AR-004 correction: an explicitly supplied operational
        # configuration must be a resolved dict; junk is never consumed.
        raise ValueError("cfg must be a resolved configuration dict")

    def _chat(prompt, **kwargs):
        msgs = ([{"role": "user", "content": prompt}]
                if isinstance(prompt, str)
                else list(prompt) if isinstance(prompt, list)
                else [{"role": "user", "content": str(prompt)}])
        return _planner_chat_completion(cfg, msgs)

    adopt = getattr(_architect_compiler_module, "adopt_existing_project", None)
    run_cmd = getattr(_architect_compiler_module, "default_run_cmd", None)
    if not callable(adopt) or not callable(run_cmd):
        raise RuntimeError("adopt_existing_project unavailable")
    result = adopt(target_path, _chat, run_cmd=run_cmd)
    return result if isinstance(result, dict) else {"ok": False, "result": result}


def architect_format_prompt(payload):
    """T70 (§20) default format-prompt seam: the strict Two-Step TDD
    prompt from the user request + the target's rule layers."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    request = payload.get("request")
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request required")
    target = os.path.expanduser(str(payload.get("target_path") or "").strip())
    layers = {}
    if target and os.path.isdir(target):
        try:
            layers = (_architect_compiler_module._load_architecture_layers(
                target)) or {}
        except Exception:
            layers = {}
    prompt = _architect_compiler_module.build_strict_tdd_prompt(
        request.strip(), layers)
    return {"ok": True, "prompt": prompt}


def architect_compile(payload, cfg=None):
    """Default compile seam (§6.3/§11.4): always route through
    compile_project_continuation (prepare_target worktree isolation); never
    call compile_project directly. "mode" is advisory UI state only."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    transcript = payload.get("transcript")
    target_path = os.path.expanduser(str(payload.get("target_path") or "").strip())
    if transcript is None or not target_path:
        raise ValueError("missing transcript/target_path")
    if cfg is None:
        cfg = _require_config()  # AR-004 (O-3): configuration-required op
    elif not isinstance(cfg, dict):
        # AR-004 correction: an explicitly supplied operational
        # configuration must be a resolved dict; junk is never consumed.
        raise ValueError("cfg must be a resolved configuration dict")

    def _chat(prompt, **kwargs):
        if isinstance(prompt, str):
            msgs = [{"role": "user", "content": prompt}]
        elif isinstance(prompt, list):
            msgs = list(prompt)
        elif isinstance(prompt, dict):
            msgs = [prompt]
        else:
            msgs = [{"role": "user", "content": str(prompt)}]
        return _planner_chat_completion(cfg, msgs)

    run_cmd = getattr(_architect_compiler_module, "default_run_cmd", None)
    continuation = getattr(_architect_compiler_module, "compile_project_continuation", None)
    if not callable(continuation) or not callable(run_cmd):
        raise RuntimeError("compile_project_continuation unavailable")
    # T50 (§14.5): an approved-plan handoff distills the snapshot into a
    # clean build spec first; the raw-transcript path stays frozen.
    if bool(payload.get("approved_plan")):
        try:
            distilled = _architect_compiler_module.distill_approved_plan(transcript)
        except Exception:
            distilled = ""
        if isinstance(distilled, str) and distilled.strip():
            transcript = distilled
            _write_approved_plan_artifact(target_path, transcript)
    mode = payload.get("mode")
    if mode not in ("new", "existing"):
        mode = None  # advisory UI state only (§11.4); routing never changes
    # §13.4: the Studio rules checkbox maps to custom_rules; false routes
    # through the forced-off continuation branch, while the default call
    # keeps the frozen five-positional-argument shape intact.
    if payload.get("custom_rules") is False:
        result = continuation(cfg, transcript, target_path, _chat,
                              run_cmd=run_cmd, custom_rules=False)
    else:
        result = continuation(cfg, transcript, target_path, _chat, run_cmd=run_cmd)
    if isinstance(result, tuple):
        raise ValueError("unexpected compile result")
    if isinstance(result, dict):
        out = dict(result)
        # Surface continuation details even if the compiler only returned
        # target/mode: worktree_path (worktree dest), backup_dir, branch.
        if not out.get("worktree_path"):
            out["worktree_path"] = out.get("target") if out.get("mode") == "worktree" else None
        out.setdefault("backup_dir", None)
        out.setdefault("branch", None)
        if mode:
            out["requested_mode"] = mode
        return out
    raise ValueError("unexpected compile result")


def architect_publish_blueprints(payload):
    """Default publish seam (T52, §14.7): validates the payload shape
    and delegates to architect_compiler.publish_blueprints_to_branch.
    Local commits only - this seam never pushes (§14.7 no-push
    invariant). Out of __all__ per the architect_expand_scope
    precedent."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(
        str(payload.get("target_path") or "").strip())
    if not target_path:
        raise ValueError("target_path required")
    if not os.path.isdir(target_path):
        raise ValueError("target_path is not an existing directory")
    publish = getattr(_architect_compiler_module, "publish_blueprints_to_branch", None)
    if not callable(publish):
        raise RuntimeError("publish_blueprints_to_branch unavailable")
    return publish(target_path)


def architect_vision_read(target_path):
    """Default vision-read seam (T53, §14.8): the target's VISION.md
    contents plus existence, for the Studio drawer. Out of __all__ per the
    architect_publish_blueprints precedent."""
    target_path = os.path.expanduser(str(target_path or "").strip())
    if not target_path:
        raise ValueError("target_path required")
    if not os.path.isdir(target_path):
        raise ValueError("target_path is not an existing directory")
    content = _architect_compiler_module.load_vision_md(target_path)
    return {"ok": True, "exists": bool(content.strip()),
            "content": content, "target_path": target_path}


def architect_vision_write(payload):
    """Default vision-write seam (T53, §14.8): guarded atomic write of
    VISION.md inside the user-chosen target. Out of __all__ per the
    architect_publish_blueprints precedent."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(
        str(payload.get("target_path") or "").strip())
    if not target_path:
        raise ValueError("target_path required")
    if not os.path.isdir(target_path):
        raise ValueError("target_path is not an existing directory")
    content = payload.get("content")
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    _architect_compiler_module.write_vision_md(target_path, content)
    return {"ok": True, "written": _architect_compiler_module.VISION_FILE,
            "target_path": target_path}


def architect_enqueue(payload):
    """Default queue seam: append_queue_entry on QUEUE_FILE, dedupe by path.

    Normalizes whatever ``append_queue_entry`` returns (dict with a
    ``projects`` list, int, list, tuple, ...) into the §8.1 shape
    ``{"queued": True, "projects": <int count>, "duplicate": <bool>}``.
    The authoritative count is re-read from the queue file after the
    append, so a ``projects`` list returned by the compiler is never
    leaked into the response.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    name = payload.get("name")
    path = payload.get("path")
    if not name or not path:
        raise ValueError("name and path required")
    priority = payload.get("priority", 1)
    allow_expansion = payload.get("allow_expansion", False)
    existing_data = _load_json_file(QUEUE_FILE, None)
    existing_projects = []
    if isinstance(existing_data, dict) and isinstance(existing_data.get("projects"), list):
        existing_projects = existing_data["projects"]
    elif isinstance(existing_data, list):
        existing_projects = existing_data
    duplicate = any(
        isinstance(p, dict) and p.get("path") == path for p in existing_projects
    )
    if duplicate:
        return {"queued": True, "projects": len(existing_projects), "duplicate": True}
    try:
        result = _architect_compiler_module.append_queue_entry(
            QUEUE_FILE, name, path, priority=priority, allow_expansion=allow_expansion
        )
    except TypeError:
        result = _architect_compiler_module.append_queue_entry(QUEUE_FILE, name, path, priority, allow_expansion)
    # T87 §37: read-back verification - the entry must be confirmable on
    # disk before the route reports success (a seam predating the verifier
    # keeps the legacy trust-the-append behavior).
    verify = getattr(_architect_compiler_module, "queue_entry_present", None)
    if callable(verify) and not verify(QUEUE_FILE, path):
        raise ValueError("the queue entry for " + str(path)
                         + " could not be confirmed in the queue file")
    # Extract duplicate flag, if the compiler reports one.
    result_duplicate = False
    if isinstance(result, dict) and "duplicate" in result:
        result_duplicate = bool(result["duplicate"])
    elif isinstance(result, tuple) and len(result) >= 2 and isinstance(result[1], bool):
        result_duplicate = result[1]
    # Authoritative count from the queue file on disk, reconciled
    # with any count reported by the compiler (e.g. a mock that
    # returns a list without writing the file).
    after_data = _load_json_file(QUEUE_FILE, None)
    after_count = None
    if isinstance(after_data, dict) and isinstance(after_data.get("projects"), list):
        after_count = len(after_data["projects"])
    elif isinstance(after_data, list):
        after_count = len(after_data)
    result_count = None
    if isinstance(result, dict) and isinstance(result.get("projects"), list):
        result_count = len(result["projects"])
    elif isinstance(result, dict) and isinstance(result.get("projects"), int):
        result_count = result["projects"]
    elif isinstance(result, list):
        result_count = len(result)
    elif isinstance(result, tuple) and len(result) >= 1 and isinstance(result[0], int):
        result_count = result[0]
    elif isinstance(result, int):
        result_count = result
    candidates = [c for c in (after_count, result_count) if isinstance(c, int)]
    if candidates:
        count = max(candidates)
        if count < len(existing_projects) + 1:
            count = len(existing_projects) + 1
    else:
        count = len(existing_projects) + 1
    return {"queued": True, "projects": count, "duplicate": result_duplicate}


def architect_detect_self(payload):
    """Default detect-self seam (§13.3/§13.5): probe whether the target
    folder is beard-harness itself."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    target = os.path.expanduser(target.strip())
    return {"self_target": bool(
        _architect_compiler_module.detect_harness_self_target(target))}


def architect_scan_prompts(payload):
    """T85 (§35): scan seam - enumerate the target's prompts/ folder into
    dependency-ordered batch prompt records. Raises only for payload
    validation; the compiler scanner itself is total and never raises."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    prompts = _architect_compiler_module.scan_prompts_folder(target.strip())
    return {"ok": True, "prompts": prompts}


def _max_ticket_number(tickets):
    """T95 (§45): the highest ^T\\d+$ number among ticket dicts (0 when
    none carry a usable id)."""
    max_num = 0
    for t in tickets or ():
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if isinstance(tid, str):
            m = re.fullmatch(r"T(\d+)", tid)
            if m:
                max_num = max(max_num, int(m.group(1)))
    return max_num


def architect_batch_prompts(payload):
    """T85 (§35): batch seam - turn the selected prompts/ files into
    sequential depends_on-chained TDD tickets inside the target project's
    tasks.json (ids continue from the existing max; prompt files already
    covered are skipped via their notes marker) and enqueue the directory
    exactly once through the path-dedupe queue seam - never colliding
    duplicate queue entries for the same project directory."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    selected = payload.get("selected")
    if not isinstance(selected, list) or not selected:
        raise ValueError("select at least one prompt file")
    root = Path(os.path.expanduser(target.strip()))
    if not root.is_dir():
        raise ValueError("project folder not found")
    prompts = _architect_compiler_module.scan_prompts_folder(str(root))
    wanted = {str(s).strip() for s in selected if isinstance(s, str)}
    chosen = [p for p in prompts if p["file"] in wanted]
    tasks_path = root / "tasks.json"
    data = _load_json_file(str(tasks_path), None)
    if isinstance(data, dict) and isinstance(data.get("tickets"), list):
        manifest = data
        if not manifest.get("project_name"):
            manifest["project_name"] = root.name
    elif isinstance(data, list):
        manifest = {"project_name": root.name, "tickets": data}
    else:
        manifest = {"project_name": root.name, "tickets": []}
    tickets = manifest["tickets"]
    covered = set()
    max_num = 0
    for t in tickets:
        if not isinstance(t, dict):
            continue
        notes = t.get("notes") if isinstance(t.get("notes"), str) else ""
        for p in chosen:
            if ("prompts/%s" % p["file"]) in notes:
                covered.add(p["file"])
        tid = t.get("id")
        if isinstance(tid, str):
            m = re.fullmatch(r"T(\d+)", tid)
            if m:
                max_num = max(max_num, int(m.group(1)))
    # T95 (§45): archived tickets keep the id sequence collision-free.
    archive_data = _load_json_file(str(root / "tasks_archive.json"), None)
    if isinstance(archive_data, dict):
        max_num = max(max_num,
                      _max_ticket_number(archive_data.get("archived_tickets")))
    file_to_ticket = {}
    new_tickets = []
    next_num = max_num + 1
    prev_id = None
    for p in chosen:
        if p["file"] in covered:
            continue
        tid = "T%d" % next_num
        next_num += 1
        deps = []
        if prev_id is not None:
            deps.append(prev_id)
        for d in p.get("depends_on") or []:
            mapped = file_to_ticket.get(d)
            if mapped and mapped not in deps:
                deps.append(mapped)
        stem = re.sub(r"[^a-z0-9]+", "_",
                      p["file"].rsplit(".", 1)[0].lower()).strip("_") or "prompt"
        test_path = "tests/test_%s.py" % stem
        new_tickets.append({
            "id": tid,
            "title": p.get("title") or p["file"],
            "status": "pending",
            "depends_on": deps,
            "scope_files": [test_path],
            "spec_refs": [],
            "verify_cmd": ".venv/bin/python -m pytest %s -q" % test_path,
            "notes": ("Batch prompt %s: %s (prompts/%s)"
                      % (p["file"], p.get("summary", ""), p["file"])),
        })
        file_to_ticket[p["file"]] = tid
        prev_id = tid
    if new_tickets:
        tickets.extend(new_tickets)
        _architect_compiler_module.atomic_write_text(
            tasks_path,
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    queue_result = architect_enqueue({
        "name": root.name or str(root),
        "path": str(root),
        "priority": 1,
        "allow_expansion": False,
    })
    return {"ok": True, "queued": True, "added": len(new_tickets),
            "tickets": [t["id"] for t in new_tickets],
            "duplicate": bool(queue_result.get("duplicate"))}


def _chat_batch_prompts_flag(messages, target_path):
    """T85 (§35): auto-trigger the full prompts/ batch when the user points
    Studio at a folder with prompt files and gives an explicit go-ahead.
    Pure; never raises; False keeps the frozen exact-body {"reply": ...}
    chat pins byte-green (the flag is only emitted when True)."""
    if not isinstance(target_path, str) or not target_path.strip():
        return False
    prompts = _architect_compiler_module.scan_prompts_folder(target_path.strip())
    if not prompts:
        return False
    return bool(_architect_compiler_module.has_explicit_build_approval(
        _last_user_text(messages)))


def architect_custom_architecture(payload):
    """Default per-project rules seam (§13.4): read or atomically write
    exactly <target>/CUSTOM_ARCHITECTURE.md inside the user-chosen folder.
    Read defaults to the project's file, or the seed template when the
    project has none yet; write requires a string content."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    root = Path(os.path.expanduser(target.strip()))
    if not root.is_dir():
        raise ValueError("project folder not found")
    action = payload.get("action") or "read"
    if action not in ("read", "write"):
        raise ValueError("action must be read or write")
    rules_file = root / "CUSTOM_ARCHITECTURE.md"
    if action == "write":
        content = payload.get("content")
        if not isinstance(content, str):
            raise ValueError("content required for write")
        # §15.1: overwriting CUSTOM_ARCHITECTURE.md is a guarded write.
        write_guard.assert_write_guard_verified()
        _architect_compiler_module.atomic_write_text(rules_file, content)
        return {"ok": True, "written": "CUSTOM_ARCHITECTURE.md",
                "target_path": str(root)}
    if rules_file.is_file():
        try:
            content = rules_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
        return {"ok": True, "exists": True, "content": content,
                "seed": False, "target_path": str(root)}
    return {"ok": True, "exists": False, "content": _architect_compiler_module.load_custom_seed(),
            "seed": True, "target_path": str(root)}


def visual_qa_start(payload=None, root=None, cfg=None):
    """§15.2/§15.3: launch the native GUI walkthrough on a daemon thread.

    Ensures the visual_qa VLM server when the role is harness-managed, then
    runs visual_qa.run_visual_qa in the background with a stop event so the
    dashboard's Stop Test control cancels mid-walkthrough.
    """
    global _VQA_STOP_EVENT, _VQA_THREAD, _VQA_RUNNING
    root_path = root or str(Path.cwd())
    if cfg is None:
        try:
            cfg = _require_config()
        except ConfigError as exc:
            # AR-004 (O-4): invalid required configuration must not
            # start a degraded or role-less walkthrough; report the
            # actionable failure instead (direct-call contract).
            return {"ok": False, "started": False,
                    "error": str(exc), "config_status": exc.status}
    elif not isinstance(cfg, dict):
        # AR-004 correction: an explicitly supplied operational
        # configuration must be a resolved dict; junk is never consumed.
        raise ValueError("cfg must be a resolved configuration dict")
    with _VQA_LOCK:
        if _VQA_RUNNING:
            return {"ok": True, "started": False, "already_running": True}
        try:
            role = config.get_role(cfg, visual_qa.VLM_ROLE)
        except ValueError:
            role = None
        _VQA_STOP_EVENT = threading.Event()
        _VQA_RUNNING = True

        def _work():
            global _VQA_RUNNING
            backend = cfg.get("backend") if isinstance(cfg.get("backend"), dict) else {}
            url = str((payload or {}).get("url") or backend.get("url") or "")
            if isinstance(role, dict) and role.get("managed_by_harness"):
                try:
                    ensure_server(cfg, visual_qa.VLM_ROLE)
                except Exception:
                    pass  # the walkthrough surfaces VLM failures per step
            try:
                visual_qa.run_visual_qa(cfg=cfg, root=root_path, url=url,
                                        stop_event=_VQA_STOP_EVENT)
            except Exception:
                pass
            finally:
                with _VQA_LOCK:
                    _VQA_RUNNING = False

        _VQA_THREAD = threading.Thread(target=_work, daemon=True,
                                       name="visual-qa-walkthrough")
        _VQA_THREAD.start()
    return {"ok": True, "started": True}


def visual_qa_stop():
    """§15.3: request the live walkthrough to stop after its current step."""
    with _VQA_LOCK:
        event = _VQA_STOP_EVENT
    if event is not None:
        event.set()
    return {"ok": True, "stopping": True}


def visual_qa_stop_requested():
    """True once Stop Test has been pressed for the active walkthrough."""
    with _VQA_LOCK:
        event = _VQA_STOP_EVENT
    return bool(event is not None and event.is_set())


# AR-004: actionable diagnostic returned when a configuration-dependent
# queue runner launch is blocked because the owning dashboard
# configuration is not resolvable/valid. The persisted queue edit stands.
_RUNNER_BLOCKED_WARNING = (
    "queue runner not started: dashboard configuration is %s: %s - "
    "the queue edit was persisted; fix the dashboard configuration to run "
    "the queue")


def spawn_queue_runner():
    """Detach a queue_runner process unless one is already resident (T75 §25,
    M-4). The lock file is held by the spawned child (pass_fds), so a second
    spawn while a runner is alive is refused and the lock self-releases when
    the runner exits. Returns True when a runner was spawned, False when one
    is already running or the spawn failed."""
    lock = open(_QUEUE_RUNNER_LOCK, "a+")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return False
    try:
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        subprocess.Popen([sys.executable, "-m", "queue_runner"],
                         close_fds=True, pass_fds=(lock.fileno(),))
    except Exception:
        lock.close()
        return False
    lock.close()
    return True


# ---------------------------------------------------------------------------
# Roles catalog + queue reorder helpers (§11.4)
# ---------------------------------------------------------------------------

ROLE_ORDER = ("planner_and_triage", "implementer", "deep_audit")

# T94 (§44): display labels for the 1-click engine presets (Studio
# vocabulary); additive metadata only - the presets live in
# config.ENGINE_PRESETS.
PRESET_LABELS = {"colibri": "Colibri (VRAM + RAM + NVMe MoE)"}

# T94 (§44): hard cap for the live discovered-models picker payload -
# bounds the /api/roles response regardless of how many local models
# are reachable.
DISCOVERED_MODELS_CAP = 24


def _discover_local_models():
    """T94 seam: the live discovery call; monkeypatchable in tests."""
    return config.discover_local_models()


def _discovered_models_payload(discover_fn=None):
    """T94 (§44): the discovered-models list for the Studio picker.

    Endpoint-sourced models carry their loopback chat URL (parsed from
    the endpoint:<engine>:<port> source) so the frontend can route a
    model_override; directory-sourced models keep url None. Never
    raises - any discovery failure degrades to [].
    """
    fn = discover_fn if callable(discover_fn) else _discover_local_models
    try:
        models = fn()
    except Exception:
        models = []
    out = []
    for model in models if isinstance(models, list) else []:
        if not isinstance(model, dict):
            continue
        model_id = model.get("model_id")
        if not (isinstance(model_id, str) and model_id.strip()):
            continue
        source = (model.get("source")
                  if isinstance(model.get("source"), str) else "")
        url = None
        if source.startswith("endpoint:"):
            port = source.rsplit(":", 1)[-1]
            if port.isdigit():
                url = "http://127.0.0.1:%s/v1/chat/completions" % port
        engine = (model.get("engine")
                  if isinstance(model.get("engine"), str) else None)
        out.append({"model_id": model_id, "engine": engine,
                    "url": url, "source": source})
        if len(out) >= DISCOVERED_MODELS_CAP:
            break
    return out


def roles_catalog(cfg):
    """GET /api/roles payload (§11.4): role catalog for the Studio Model Role
    Selector dropdowns, plus the single_model_mode flag/model."""
    roles_out = []
    roles = cfg.get("roles") if isinstance(cfg, dict) else None
    for name in ROLE_ORDER:
        r = roles.get(name) if isinstance(roles, dict) else None
        if isinstance(r, dict):
            roles_out.append({"role": name, "model": r.get("model"),
                              "temperature": r.get("temperature")})
    sm = cfg.get("single_model") if isinstance(cfg, dict) else None
    return {
        "roles": roles_out,
        "single_model_mode": bool(cfg.get("single_model_mode")) if isinstance(cfg, dict) else False,
        "single_model": {"model": sm.get("model")} if isinstance(sm, dict) else {"model": None},
        # T94 (§44): additive keys - the frozen roles/single_model
        # pins above stay byte-identical.
        "discovered_models": _discovered_models_payload(),
        "preset_labels": dict(PRESET_LABELS),
    }


def _queue_projects_from(data):
    projects = []
    if isinstance(data, dict) and isinstance(data.get("projects"), list):
        projects = [p for p in data["projects"] if isinstance(p, dict)]
    elif isinstance(data, list):
        projects = [p for p in data if isinstance(p, dict)]
    return projects


def _priority_of(p):
    v = p.get("priority")
    return v if isinstance(v, int) and not isinstance(v, bool) else 999


def _load_queue_projects(root):
    """Priority-sorted queue view for build_state (QUEUE_FILE may be absolute
    in tests; pathlib lets an absolute name win over the root)."""
    data = _load_json_file(Path(root) / QUEUE_FILE, None)
    return sorted(_queue_projects_from(data),
                  key=lambda p: (_priority_of(p), str(p.get("name", ""))))


def reorder_projects(order):
    """Rewrite QUEUE_FILE in the given name order; priorities reassigned 1..N.

    Returns {"ok": True, "projects": count, "order": [...]} or
    {"ok": False, "error": ...} for unknown/missing/duplicate names (§11.4).
    """
    if not isinstance(order, list) or not order \
            or not all(isinstance(x, str) and x for x in order):
        return {"ok": False, "error": "order must be a non-empty list of names"}
    data = _load_json_file(QUEUE_FILE, None)
    projects = _queue_projects_from(data)
    by_name = {}
    for p in projects:
        n = p.get("name")
        if isinstance(n, str) and n and n not in by_name:
            by_name[n] = p
    unknown = [n for n in order if n not in by_name]
    missing = sorted(n for n in by_name if n not in set(order))
    dupes = len(set(order)) != len(order)
    if unknown or missing or dupes:
        errs = []
        if unknown:
            errs.append("unknown names: " + ", ".join(unknown))
        if missing:
            errs.append("missing names: " + ", ".join(missing))
        if dupes:
            errs.append("duplicate names in order")
        return {"ok": False, "error": "; ".join(errs)}
    new_projects = []
    for i, name in enumerate(order, 1):
        p = dict(by_name[name])
        p["priority"] = i
        new_projects.append(p)
    try:
        p = Path(QUEUE_FILE)
        fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".",
                                        suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"projects": new_projects}, indent=2))
        os.replace(tmp_name, p)
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "projects": len(new_projects), "order": list(order)}


# ---------------------------------------------------------------------------
# Merge loop (§12.4) - finished agent build branches into queued projects
# ---------------------------------------------------------------------------

def _merge_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _merge_default_run_cmd(cmd, cwd, timeout=180):
    proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                          capture_output=True, text=True, timeout=timeout)
    out = proc.stdout or ""
    if proc.returncode != 0 and proc.stderr:
        out = (out + "\n" + proc.stderr).strip()
    return proc.returncode, out


def read_merge_state(root=None):
    """The .harness_merge_state.json merge journal (§12.4)."""
    path = Path(root) / MERGE_STATE_FILE if root else Path(MERGE_STATE_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"merges": []}
    if not isinstance(data, dict) or not isinstance(data.get("merges"), list):
        return {"merges": []}
    return data


def write_merge_state(state, root=None):
    path = Path(root) / MERGE_STATE_FILE if root else Path(MERGE_STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                    prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, indent=2))
    os.replace(tmp_name, path)


def _last_unrolled_merge(root=None):
    for entry in reversed(read_merge_state(root).get("merges", [])):
        if isinstance(entry, dict) and not entry.get("rolled_back"):
            return entry
    return None


def _pick_build_branch(branches):
    """T65 (§14.18): prefer the newest green ``agent/overnight-*``
    implementation branch; fall back to the newest ``agent/compile-*``
    blueprint branch (frozen compatibility) or any other ``agent/*``
    branch. Blueprint branches are already merged back into the source
    checkout by compile_project_continuation, so they only surface as
    merge-ready when no real overnight build exists."""
    ordered = ([b for b in branches if b.startswith("agent/overnight-")]
               + [b for b in branches if b.startswith("agent/compile-")]
               + [b for b in branches
                  if not b.startswith(("agent/overnight-", "agent/compile-"))])
    return ordered[0] if ordered else None


def _sanitize_approved_plan_artifact(project):
    """Best-effort in-place sanitize of the target's approved-plan
    artifact (T65, §14.18): a legacy raw-machine-literal file (git
    ignored, but hygiene-scanned) must never block the §15.4 merge gate.
    Returns True when the file was rewritten; never raises."""
    try:
        artifact = Path(project) / _architect_compiler_module.APPROVED_PLAN_FILE
        if not artifact.is_file():
            return False
        sanitize = getattr(_architect_compiler_module,
                           "sanitize_machine_facts", None)
        if not callable(sanitize):
            return False
        text = artifact.read_text(encoding="utf-8", errors="replace")
        cleaned = sanitize(text)
        if cleaned != text:
            artifact.write_text(cleaned, encoding="utf-8")
            return True
        return False
    except Exception:
        return False


def find_merge_ready_projects(root=None, run_cmd=None):
    """Queued projects that own at least one agent/* build branch (§12.4)."""
    run = run_cmd or _merge_default_run_cmd
    root_path = Path(root) if root else Path.cwd()
    ready = []
    for proj in _load_queue_projects(root_path):
        name = proj.get("name")
        raw = proj.get("path")
        if not isinstance(name, str) or not isinstance(raw, str) or not raw.strip():
            continue
        try:
            target = Path(os.path.expanduser(raw.strip()))
        except Exception:
            continue
        if not target.is_dir():
            continue
        try:
            rc, out = run(["git", "for-each-ref", "--sort=-committerdate",
                           "--format=%(refname:short)", "refs/heads/agent/"],
                          cwd=str(target), timeout=GIT_TIMEOUT_SEC)
        except Exception:
            continue
        if rc != 0:
            continue
        branches = [ln.strip() for ln in out.splitlines() if ln.strip()]
        pick = _pick_build_branch(branches)
        if pick:
            ready.append({"name": name, "path": raw.strip(),
                          "branch": pick})
    return ready


def _backup_project_for_merge(project, stamp):
    backup_dir = project / MERGE_BACKUP_ROOT / ("merge-" + stamp)
    sources = [rel for rel in _MERGE_BACKUP_FILES if (project / rel).is_file()]
    tests_dir = project / "tests"
    if tests_dir.is_dir():
        sources.extend(str(p.relative_to(project))
                       for p in sorted(tests_dir.rglob("*.py")) if p.is_file())
    if not sources:
        return None
    try:
        for rel in sources:
            dest = backup_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(project / rel, dest)
    except OSError:
        pass
    return str(backup_dir) if backup_dir.is_dir() else None


def merge_completed_build(payload, run_cmd=None, root=None):
    """Merge a finished agent/* build branch into a queued project (§12.4).

    Validates the target, refuses a dirty tracked tree, resolves the branch
    (payload or newest agent/*), optionally gates on test_cmd inside an
    isolated worktree, backs the project up automatically, records the
    merge journal entry, then merges with --no-ff (aborting on conflict).
    """
    # §15.1: the runtime overwrite-protection safety lock must pass
    # before any merge byte touches disk (write_guard gate).
    write_guard.assert_write_guard_verified()
    run = run_cmd or _merge_default_run_cmd
    if not isinstance(payload, dict):
        return {"ok": False, "error": "The merge request was malformed."}
    raw_path = payload.get("project_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False, "error": "Choose a project folder first."}
    try:
        project = Path(os.path.expanduser(raw_path.strip()))
    except Exception as exc:
        return {"ok": False,
                "error": "That project folder path could not be read: " + str(exc)}
    if not project.is_dir():
        return {"ok": False, "error": "That project folder does not exist."}
    # T65 (§14.18): a legacy raw-machine-literal approved-plan artifact
    # (git-ignored, but hygiene-scanned) must never block the merge -
    # sanitize its machine names/secrets in place, best effort.
    _sanitize_approved_plan_artifact(project)
    # §15.4 (T45): refuse the merge while the target repo carries raw
    # machine-fact literals (secrets / non-generic home paths), so a
    # hygiene violation can never ride an agent branch into a project.
    hygiene = write_guard.check_repo_hygiene(project)
    if hygiene:
        first = hygiene[0]
        raise write_guard.WriteGuardError(
            "Repository hygiene check failed: %d raw machine-fact "
            "literal(s) found (first: %s:%s %s %s). Remove them or build "
            "fixtures synthetically (string concatenation), then try "
            "again." % (len(hygiene), first[0], first[1], first[2],
                        first[3]))
    rc, out = run(["git", "rev-parse", "--is-inside-work-tree"],
                  cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0 or out.strip() != "true":
        return {"ok": False, "error": "That folder is not a git project yet."}
    rc, out = run(["git", "status", "--porcelain", "--untracked-files=no"],
                  cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False, "error": "The project state could not be checked."}
    if out.strip():
        return {"ok": False,
                "error": "Your project has unsaved changes. Commit or stash them before merging."}
    branch = payload.get("branch")
    if isinstance(branch, str) and branch.strip():
        branch = branch.strip()
    else:
        rc, out = run(["git", "for-each-ref", "--sort=-committerdate",
                       "--format=%(refname:short)", "refs/heads/agent/"],
                      cwd=str(project), timeout=GIT_TIMEOUT_SEC)
        lines = [ln.strip() for ln in out.splitlines()
                 if ln.strip()] if rc == 0 else []
        # T65 (§14.18): prefer the green overnight build branch over a
        # stale agent/compile-* blueprint branch.
        branch = _pick_build_branch(lines)
        if not branch:
            return {"ok": False,
                    "error": "No finished build was found for this project."}
    rc, _out = run(["git", "rev-parse", "--verify", "--quiet", branch],
                   cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False, "error": "That build branch no longer exists."}
    gate = "skipped"
    test_cmd = payload.get("test_cmd")
    # T70 (§20): the blueprint bypass is strictly opt-in - only an
    # explicit blueprint_bypass True records gate "bypassed" and skips
    # the Stage-3 test gate (the seamless handoff's intentionally red
    # tests must never block the blueprint merge). Frozen default: no
    # bypass - the gate runs exactly as before.
    if payload.get("blueprint_bypass") is True:
        gate = "bypassed"
    elif isinstance(test_cmd, str) and test_cmd.strip():
        try:
            worktree = tempfile.mkdtemp(prefix="harness-merge-gate-")
            os.rmdir(worktree)
        except OSError:
            worktree = None
        if not worktree:
            return {"ok": False,
                    "error": "The build could not be prepared for its final test check."}
        rc, _out = run(["git", "worktree", "add", "--detach", worktree, branch],
                       cwd=str(project), timeout=GIT_TIMEOUT_SEC)
        if rc != 0:
            return {"ok": False,
                    "error": "The build could not be prepared for its final test check."}
        try:
            grc, _gout = run(shlex.split(test_cmd.strip()), cwd=worktree,
                             timeout=MERGE_GATE_TIMEOUT_SEC)
        finally:
            try:
                run(["git", "worktree", "remove", "--force", worktree],
                    cwd=str(project), timeout=GIT_TIMEOUT_SEC)
            except Exception:
                pass
        if grc != 0:
            return {"ok": False,
                    "error": "The finished build is not passing its tests yet - nothing was changed."}
        gate = "passed"
    rc, out = run(["git", "rev-parse", "HEAD"], cwd=str(project),
                  timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False, "error": "The project history could not be read."}
    pre_merge_head = out.strip()
    stamp = _merge_stamp()
    backup_dir = _backup_project_for_merge(project, stamp)
    rc, _out = run(["git", "merge", "--no-ff", branch,
                    "-m", "Merge finished build " + branch],
                   cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        try:
            run(["git", "merge", "--abort"], cwd=str(project),
                timeout=GIT_TIMEOUT_SEC)
        except Exception:
            pass
        return {"ok": False,
                "error": "The build could not be merged cleanly - your project is unchanged."}
    rc, out = run(["git", "rev-parse", "HEAD"], cwd=str(project),
                  timeout=GIT_TIMEOUT_SEC)
    merge_head = out.strip() if rc == 0 else ""
    state = read_merge_state(root)
    state.setdefault("merges", []).append({
        "project_path": raw_path.strip(), "branch": branch,
        "pre_merge_head": pre_merge_head, "merge_head": merge_head,
        "backup_dir": backup_dir, "merged_at": stamp, "rolled_back": False,
    })
    write_merge_state(state, root)
    return {"ok": True, "merged": True, "project_path": raw_path.strip(),
            "branch": branch, "pre_merge_head": pre_merge_head,
            "merge_head": merge_head, "backup_dir": backup_dir,
            "gate": gate,
            "message": "Merged the finished build into your project. A backup was made and you can undo this with Undo Last Merge."}


def handoff_compiled_blueprint(payload, run_cmd=None, root=None):
    """T70 (§20): the seamless blueprint handoff after a compile.

    Sanitizes machine facts in the worktree's blueprint artifacts
    (approved plan + ARCHITECTURE.md, committing on the agent branch),
    merges with the strictly opt-in blueprint bypass (the intentionally
    red Stage-3 tests never block), removes the compile worktree,
    appends the queue entry, reads it back through the compiler seam
    and only then spawns the queue runner (T87 §37). The merge
    backup stays intact. Never raises on bad payloads."""
    run = run_cmd or _merge_default_run_cmd
    if not isinstance(payload, dict):
        return {"ok": False, "error": "The handoff request was malformed."}
    raw_path = payload.get("project_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False, "error": "Choose a project folder first."}
    try:
        project = Path(os.path.expanduser(raw_path.strip()))
    except Exception:
        return {"ok": False,
                "error": "That project folder path could not be read."}
    if not project.is_dir():
        return {"ok": False, "error": "That project folder does not exist."}
    worktree_raw = payload.get("worktree_path")
    worktree_path = (os.path.expanduser(str(worktree_raw).strip())
                     if isinstance(worktree_raw, str)
                     and worktree_raw.strip() else None)
    # 1) sanitize the blueprint artifacts on the agent branch (worktree)
    sanitized = []
    if worktree_path and Path(worktree_path).is_dir():
        sanitize = getattr(_architect_compiler_module,
                           "sanitize_machine_facts", None)
        for rel in (_architect_compiler_module.APPROVED_PLAN_FILE,
                    "ARCHITECTURE.md"):
            path = Path(worktree_path) / rel
            if not (callable(sanitize) and path.is_file()):
                continue
            try:
                original = path.read_text(encoding="utf-8", errors="replace")
                cleaned = sanitize(original)
                if cleaned != original:
                    path.write_text(cleaned, encoding="utf-8")
                    run(["git", "add", "--", rel], cwd=worktree_path,
                        timeout=GIT_TIMEOUT_SEC)
                    run(["git", "commit", "-m",
                         "architect: sanitize blueprint artifacts"],
                        cwd=worktree_path, timeout=GIT_TIMEOUT_SEC)
                    sanitized.append(rel)
            except Exception:
                pass  # best effort - the bypass merge still proceeds
    # 2) merge with the strictly opt-in blueprint bypass (the red
    #    Stage-3 tests of a blueprint must never block the handoff)
    merge_payload = {"project_path": raw_path.strip(),
                     "blueprint_bypass": True}
    branch = payload.get("branch")
    if isinstance(branch, str) and branch.strip():
        merge_payload["branch"] = branch.strip()
    test_cmd = payload.get("test_cmd")
    if isinstance(test_cmd, str) and test_cmd.strip():
        merge_payload["test_cmd"] = test_cmd
    try:
        merge_result = merge_completed_build(merge_payload, run_cmd=run,
                                             root=root)
    except write_guard.WriteGuardError as exc:
        return {"ok": False, "write_guard_blocked": True,
                "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not (isinstance(merge_result, dict) and merge_result.get("ok")):
        return (merge_result if isinstance(merge_result, dict)
                else {"ok": False, "error": "The merge failed."})
    # 3) remove the compile worktree (recorded through run_cmd)
    worktree_removed = False
    if worktree_path:
        try:
            rc, _out = run(["git", "worktree", "remove", "--force",
                            worktree_path], cwd=str(project),
                           timeout=GIT_TIMEOUT_SEC)
            worktree_removed = (rc == 0)
        except Exception:
            pass
    # 4) queue the project (T87 §37: the write is read back through the
    #    compiler seam; the runner only starts once the entry is confirmed)
    queued = False
    queue_verified = False
    try:
        name = payload.get("name")
        if not (isinstance(name, str) and name.strip()):
            name = project.name
        queue_path = (str(Path(root) / QUEUE_FILE) if root else QUEUE_FILE)
        _architect_compiler_module.append_queue_entry(
            queue_path, name, str(project), priority=1,
            allow_expansion=False)
        queued = True
        verify = getattr(_architect_compiler_module, "queue_entry_present",
                         None)
        if callable(verify):
            queue_verified = bool(verify(queue_path, str(project)))
        else:
            queue_verified = True  # seam predates T87: trust the append
    except Exception:
        pass
    runner_started = False
    if queue_verified:
        runner_started = bool(spawn_queue_runner())
    result = dict(merge_result)
    result["handoff"] = True
    result["sanitized"] = sanitized
    result["worktree_removed"] = worktree_removed
    result["queued"] = queued
    result["queue_verified"] = queue_verified
    result["runner_started"] = runner_started
    if not queue_verified:
        result["handoff_warning"] = (
            "The blueprint merge completed, but the queue entry for "
            + str(project) + " could not be confirmed in the queue file - "
            "the runner was not started. Retry the handoff or add the "
            "project from the Monitor queue.")
    return result


def rollback_last_merge(payload=None, run_cmd=None, root=None):
    """Undo the most recent merge via git reset to the pre-merge head (§12.4).

    Refuses when there is no un-rolled-back entry, the tracked tree is
    dirty, or HEAD has moved past the recorded merge commit (protecting
    later work). On success the entry is marked rolled_back.
    """
    # §15.1: undoing a merge overwrites disk - guard first.
    write_guard.assert_write_guard_verified()
    run = run_cmd or _merge_default_run_cmd
    state = read_merge_state(root)
    merges = state.get("merges", [])
    entry = None
    for i in range(len(merges) - 1, -1, -1):
        m = merges[i]
        if isinstance(m, dict) and not m.get("rolled_back"):
            entry = m
            break
    if entry is None:
        return {"ok": False, "error": "There is no merge to undo yet."}
    raw_path = entry.get("project_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False,
                "error": "The merged project folder could not be found."}
    try:
        project = Path(os.path.expanduser(raw_path.strip()))
    except Exception:
        project = None
    if project is None or not project.is_dir():
        return {"ok": False,
                "error": "The merged project folder could not be found."}
    rc, out = run(["git", "status", "--porcelain", "--untracked-files=no"],
                  cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0 or out.strip():
        return {"ok": False,
                "error": "Your project has unsaved changes. Commit or stash them before undoing the merge."}
    rc, out = run(["git", "rev-parse", "HEAD"], cwd=str(project),
                  timeout=GIT_TIMEOUT_SEC)
    head = out.strip() if rc == 0 else ""
    if head != entry.get("merge_head"):
        return {"ok": False,
                "error": "Other changes were made after that merge - undo is only available right after it."}
    pre = entry.get("pre_merge_head")
    rc, _out = run(["git", "reset", "--hard", str(pre)], cwd=str(project),
                   timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False,
                "error": "The undo could not be completed. Your backup is still available."}
    entry["rolled_back"] = True
    entry["rolled_back_at"] = _merge_stamp()
    write_merge_state(state, root)
    return {"ok": True, "rolled_back": True, "project_path": raw_path.strip(),
            "restored_to": pre,
            "message": "Undid the last merge - your project is back the way it was."}


# ---------------------------------------------------------------------------
# Index page
# ---------------------------------------------------------------------------

def read_analytics(root):
    """Read the telemetry ledger written by harness.record_ticket_telemetry
    (§17.4); missing/corrupt file -> {}."""
    p = Path(root) / ANALYTICS_FILENAME
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def extract_next_step_prompt(md):
    """Pure (§17.2): the Next-Step Upgrade & Polish Prompt section of a
    morning report; "" when the report or the section is missing. Stops at
    the next level-2 heading so embedded ### category headers survive."""
    if not isinstance(md, str) or NEXT_STEP_HEADER not in md:
        return ""
    start = md.index(NEXT_STEP_HEADER)
    rest = md[start + len(NEXT_STEP_HEADER):]
    nxt = re.search(r"^##\s", rest, re.MULTILINE)
    body = rest[:nxt.start()] if nxt else rest
    return body.strip()


def architect_expand_scope(payload, cfg=None):
    """Default scope-expansion seam (§17.1): route through
    architect_compiler.expand_architecture_scope with the planner chat
    seam; the source checkout is only ever touched by the guarded merge."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(str(payload.get("target_path") or "").strip())
    ideas = payload.get("ideas")
    if ideas is None:
        ideas = payload.get("feature_ideas")
    if isinstance(ideas, list):
        ideas = "\n".join(str(x) for x in ideas)
    ideas = str(ideas or "").strip()
    if not target_path or not ideas:
        raise ValueError("target_path and ideas required")
    if cfg is None:
        cfg = _require_config()  # AR-004 (O-3): configuration-required op
    elif not isinstance(cfg, dict):
        # AR-004 correction: an explicitly supplied operational
        # configuration must be a resolved dict; junk is never consumed.
        raise ValueError("cfg must be a resolved configuration dict")

    def _chat(prompt, **kwargs):
        return _planner_chat_completion(
            cfg, [{"role": "user", "content": str(prompt)}])

    force = bool(payload.get("force_override"))
    if force:
        return _architect_compiler_module.expand_architecture_scope(target_path, ideas, _chat,
                                             run_cmd=_architect_compiler_module.default_run_cmd,
                                             force_override=True)
    return _architect_compiler_module.expand_architecture_scope(target_path, ideas, _chat,
                                         run_cmd=_architect_compiler_module.default_run_cmd)


# T61: the page template is static per process; rebuilding ~200 KB of HTML
# plus the I18N catalog JSON on every GET / (3 s auto-refresh) is pure
# waste. The memo hands back the exact same bytes every time.
_INDEX_HTML_CACHE = {"html": None}


def _doctor_report(root):
    """T68 (§18): harness doctor seam (lazy import, monkeypatch-friendly).

    The Monitor System Setup card POSTs /api/doctor; this indirection keeps
    the dashboard -> harness dependency to the single run_doctor call (§1
    charter amendment: dashboard reaches harness through injected seams).
    """
    import harness
    return harness.run_doctor(root=root)


def architect_pre_release_audit(target_path):
    """T77 (§27): pre-release audit seam (lazy import, monkeypatch-friendly).

    The Studio Pre-Release Audit card POSTs /api/pre-release-audit; this
    indirection keeps the dashboard -> write_guard dependency to the
    single audit call (§1 charter: modules reach each other through
    injected seams).
    """
    import write_guard
    return write_guard.run_pre_release_audit(target_path)


def architect_build_feed(target_path):
    """T78 (§28): live build narration seam (monkeypatch-friendly, never
    raises).

    The Studio narration poll GETs the build-feed route; this indirection
    keeps the dashboard -> architect_compiler narration dependency to a
    single call (§1 charter: modules reach each other through injected
    seams).
    """
    try:
        expanded = os.path.expanduser(str(target_path).strip()) \
            if target_path else ""
        if not expanded or not os.path.isdir(expanded):
            return dict(_INACTIVE_BUILD_FEED)
        return _architect_compiler_module.narrate_build_progress(expanded)
    except Exception:
        return dict(_INACTIVE_BUILD_FEED)


def _read_ui_asset(name):
    """T95 (§45): one standalone ui/ asset as text. The assembled page is
    memoized in _INDEX_HTML_CACHE, so the per-call reads stay cheap."""
    return (_UI_DIR / name).read_text(encoding="utf-8")


def index_html():
    """The single-page Monitor + Architect Studio app (§5, §8.1, §10.4, §11.4).

    T95 (§45): the page shell, stylesheet and script now live as standalone
    zero-build assets under ui/ (index.html + styles.css + app.js); this
    shim assembles them into the one inline page the frozen §11.5 integrity
    pins expect - exactly one <script> block, inline assets only, no
    external URLs - with the I18N catalog JSON injected into the script.
    Every DOM id referenced from JS exists in the markup and every onclick
    handler is defined in the script (enforced by
    tests/test_dashboard_ui_integrity.py, §11.5).
    """
    cached = _INDEX_HTML_CACHE.get("html")
    if isinstance(cached, str) and cached:
        return cached
    # T95 (§45): the embedded I18N object keeps the default language (en)
    # first and the rest alphabetically - the assembled page then stays
    # byte-identical to the frozen inline original.
    catalog_json = json.dumps(
        {lang: I18N_CATALOG[lang]
         for lang in sorted(I18N_CATALOG,
                            key=lambda lang: (lang != "en", lang))},
        ensure_ascii=False)
    out = (_read_ui_asset("index.html")
           .replace("__UI_STYLES__", _read_ui_asset("styles.css"))
           .replace("__UI_SCRIPT__", _read_ui_asset("app.js"))
           .replace("__I18N_CATALOG__", catalog_json))
    _INDEX_HTML_CACHE["html"] = out
    return out


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

def _safe_error_text(value):
    """T97 (L-1): mask hygiene-shaped literals (machine home paths and
    secret tokens - §15.4 rule reuse) before an error string leaves the
    server; plain text passes through byte-identical. Never raises."""
    text = str(value or "")
    if not text:
        return ""
    try:
        for regex in (write_guard.HYGIENE_HOME_RE,
                      write_guard.HYGIENE_USERS_RE,
                      write_guard.HYGIENE_WINDOWS_RE):
            text = regex.sub("[redacted]", text)
        for regex in write_guard.HYGIENE_SECRET_RES:
            text = regex.sub(lambda m: write_guard.mask_secret(m.group(0)),
                             text)
    except Exception:
        pass
    return text


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "beard-harness/1.0"
    sys_version = ""           # T97 (L-6): no Python version disclosure
    _response_started = False  # T97 (L-2): response-started guard

    def log_message(self, format, *args):  # keep test output quiet
        return

    def _handle_route_exception(self, exc):
        """T97 (L-2): catch-all so a route exception still answers with a
        masked JSON 500 instead of a bare connection reset; once the
        response already started, the connection is simply dropped."""
        if self._response_started:
            try:
                self.close_connection = True
            except Exception:
                pass
            return
        try:
            self._send_json(500, {"error": _safe_error_text(exc),
                                  "status": 500})
        except Exception:
            pass

    def _send_json(self, status, payload):
        # T97 (L-1): 5xx bodies never carry raw machine facts.
        self._response_started = True
        if status >= 500 and isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, str):
                payload = dict(payload, error=_safe_error_text(err))
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_html(self, status, text):
        self._response_started = True
        body = str(text).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _path(self):
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/") or "/"
        return parsed, path

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0:
            return None
        try:
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def _send_asset(self, status, text, content_type):
        """T95 (§45): utf-8 asset response with an explicit Content-Type."""
        self._response_started = True
        body = str(text).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve_ui_asset(self, path):
        """T95 (§45): allowlisted read-only /ui/ static serving. 400 on
        traversal/malformed paths (write_guard containment as the backstop),
        404 on non-allowlisted or missing assets."""
        unquoted = unquote(path)
        if (".." in unquoted.split("/") or "%" in path
                or any(ord(ch) < 32 for ch in path)):
            self._send_json(400, {"error": "malformed ui asset path",
                                  "status": 400, "path": path})
            return
        ctype = _UI_ASSET_TYPES.get(path)
        if ctype is None and _UI_I18N_PATH_RE.fullmatch(path):
            ctype = "application/json; charset=utf-8"
        if ctype is None:
            self._send_json(404, {"error": "unknown ui asset",
                                  "status": 404, "path": path})
            return
        try:
            resolved = write_guard.safe_workspace_read_path(
                str(_UI_DIR), path[len("/ui/"):])
        except write_guard.WriteGuardError:
            self._send_json(400, {"error": "refused ui asset path",
                                  "status": 400, "path": path})
            return
        try:
            body = resolved.read_text(encoding="utf-8")
        except OSError:
            self._send_json(404, {"error": "ui asset not found",
                                  "status": 404, "path": path})
            return
        self._send_asset(200, body, ctype)

    def do_GET(self):
        # T97 (L-2): catch-all wrapper around the route dispatch.
        try:
            self._dispatch_GET()
        except Exception as exc:
            self._handle_route_exception(exc)

    def _dispatch_GET(self):
        parsed, path = self._path()
        if path in ("/api/architect/chat", "/api/architect/compile",
                    "/api/architect/approve-plan",
                    "/api/architect/queue", "/api/architect/detect-self",
                    "/api/architect/custom-architecture",
                    "/api/architect/expand-scope", "/api/schedule",
                    "/api/queue/reorder", "/api/queue/remove",
                    "/api/shutdown", "/api/merge", "/api/merge/rollback",
                    "/api/visual-qa/run", "/api/visual-qa/stop",
                    "/api/doctor", "/api/models/discover",
                    "/api/models/apply-preset",
                    "/api/architect/adopt",
                    "/api/architect/format-prompt",
                    "/api/architect/handoff",
                    "/api/architect/scan-prompts",
                    "/api/architect/batch-prompts",
                    "/api/checkpoint/restore",
                    "/api/pre-release-audit"):
            self._send_json(405, {
                "error": "method not allowed",
                "method": self.command,
                "path": path,
                "status": 405,
            })
            return
        root = getattr(self.server, "root_dir", Path.cwd())
        if path == "/api/architect/build-feed":
            qs = parse_qs(parsed.query)
            raw_target = (qs.get("target_path") or [""])[0].strip()
            self._send_json(200, architect_build_feed(raw_target or str(root)))
            return
        if path == "/api/health-score":
            qs = parse_qs(parsed.query)
            raw_target = (qs.get("target") or [str(root)])[0]
            import harness
            self._send_json(200,
                            harness.score_project_health(
                                os.path.expanduser(str(raw_target))))
            return
        if path == "/":
            self._send_html(200, index_html())
        elif path == "/api/state":
            try:
                payload = build_state(
                    root=root,
                    state_file=getattr(self.server, "state_file", None),
                    gpu_runner=getattr(self.server, "gpu_runner", None),
                    config_state=_current_config_state(self.server),
                )
            except Exception as exc:
                self._send_json(500, {"error": str(exc), "status": 500})
                return
            self._send_json(200, payload)
        elif path == "/api/commits":
            raw = parse_qs(parsed.query).get("n", ["20"])[0]
            try:
                n = int(raw)
            except Exception:
                self._send_json(400, {"error": "invalid n", "status": 400})
                return
            if n < 1 or n > MAX_COMMITS:
                self._send_json(400, {"error": "n out of bounds", "status": 400})
                return
            try:
                commits = get_commits(n, cwd=root, runner=getattr(self.server, "git_runner", None))
            except Exception as exc:
                self._send_json(500, {"error": str(exc), "status": 500})
                return
            self._send_json(200, {"commits": commits, "count": len(commits), "n": n})
        elif path == "/api/logs":
            qs = parse_qs(parsed.query)
            name = qs.get("name", [None])[0]
            try:
                n = int(qs.get("lines", ["50"])[0])
            except Exception:
                n = 50
            status, payload = read_log_tail(root, name, n)
            self._send_json(status, payload)
        elif path == "/api/runtime":
            self._send_json(200, config.load_runtime_overlay(root / config.RUNTIME_FILE))
        elif path == "/api/roles":
            state = _current_config_state(self.server)
            if not state.ok:
                # AR-004 (O-5): a failed resolution must not report a
                # stale or empty catalog as if it were valid.
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            self._send_json(200, roles_catalog(state.cfg))
        elif path == "/api/report":
            report_path = Path(root) / REPORT_FILENAME
            if not report_path.is_file():
                self._send_json(404, {"error": "report not found", "status": 404})
                return
            try:
                text = report_path.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:
                self._send_json(500, {"error": str(exc), "status": 500})
                return
            self._send_html(200, render_markdown(text))
        elif path == "/api/visual-qa/state":
            self._send_json(200, visual_qa.read_state(root))
        elif path == "/api/morning-prompt":
            report_path = Path(root) / REPORT_FILENAME
            prompt = ""
            if report_path.is_file():
                try:
                    prompt = extract_next_step_prompt(
                        report_path.read_text(encoding="utf-8",
                                              errors="replace"))
                except OSError:
                    prompt = ""
            self._send_json(200, {"prompt": prompt})
        elif path == "/api/architect/vision":
            qs = parse_qs(parsed.query)
            target_path = (qs.get("target_path") or [""])[0]
            try:
                result = architect_vision_read(target_path)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
        elif path == "/api/analytics":
            self._send_json(200, {"analytics": read_analytics(root)})
        elif path == "/api/hygiene":
            findings = write_guard.check_repo_hygiene(root)
            self._send_json(200, {
                "ok": not findings,
                "count": len(findings),
                "findings": [{"file": file_, "line": line_no,
                              "kind": kind, "text": text}
                             for file_, line_no, kind, text
                             in findings[:50]],
            })
        elif path == "/api/user-profile":
            # T74 (§24): household communication profile read endpoint.
            qs = parse_qs(parsed.query)
            raw_profile = (qs.get("profile") or ["default"])[0]
            name = _architect_compiler_module.normalize_profile_name(
                raw_profile)
            if name is None:
                self._send_json(400, {"error": "invalid profile name",
                                      "status": 400})
                return
            root = getattr(self.server, "root_dir", Path.cwd())
            profile_file = _architect_compiler_module.user_profile_path(
                root, name)
            content = _architect_compiler_module.load_user_profile(
                root, name)
            self._send_json(200, {"ok": True, "profile": name,
                                  "exists": profile_file.is_file(),
                                  "content": content})
        elif path == "/api/user-preferences":
            # T93 (§43): cross-project user preferences read endpoint.
            root = getattr(self.server, "root_dir", Path.cwd())
            file_name = _preferences_file_name()
            pref_file = _architect_compiler_module.user_preferences_path(
                root, file_name)
            content = _architect_compiler_module.load_user_preferences(
                root, file_name)
            self._send_json(200, {"ok": True,
                                  "exists": pref_file.is_file(),
                                  "content": content})
        elif path.startswith("/ui/"):
            self._serve_ui_asset(path)
        else:
            self._send_json(404, {"error": "not found", "path": path, "status": 404})

    def _body_too_large(self):
        """T75 (§25, L-1): Content-Length guard shared by every POST route."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return False
        return length > _MAX_JSON_BODY_BYTES

    def do_POST(self):
        # T97 (L-2): catch-all wrapper around the route dispatch.
        try:
            self._dispatch_POST()
        except Exception as exc:
            self._handle_route_exception(exc)

    def _dispatch_POST(self):
        if self._body_too_large():
            self._send_json(413, {"error": "request body too large",
                                  "status": 413})
            self.close_connection = True
            return
        parsed, path = self._path()
        if path == "/api/pre-release-audit":
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "invalid JSON body",
                                      "status": 400})
                return
            target = payload.get("target_path")
            if not isinstance(target, str) or not target.strip():
                self._send_json(400, {"error": "target_path must be a "
                                               "non-empty string",
                                      "status": 400})
                return
            self._send_json(200, architect_pre_release_audit(
                target.strip()))
            return
        if path == "/api/architect/build-feed":
            self._send_json(405, {"error": "method not allowed",
                                  "method": self.command,
                                  "path": path,
                                  "status": 405})
            return
        if path == "/api/runtime":
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if not isinstance(payload, dict) or config.validate_runtime_overlay(payload):
                self._send_json(400, {"error": "invalid runtime overlay", "status": 400})
                return
            try:
                merged = config.write_runtime_overlay(root / config.RUNTIME_FILE, payload)
            except ValueError:
                self._send_json(400, {"error": "invalid runtime overlay", "status": 400})
                return
            self._send_json(200, {"ok": True, "runtime": merged})
            return
        if path == "/api/schedule":
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "cutoff or no_cutoff required",
                                      "status": 400})
                return
            if payload.get("no_cutoff") is True:
                overlay = {"schedule": {"cutoff": None}}
            elif "cutoff" in payload and (isinstance(payload["cutoff"], str)
                                          or payload["cutoff"] is None):
                overlay = {"schedule": {"cutoff": payload["cutoff"]}}
            else:
                self._send_json(400, {"error": "cutoff must be HH:MM or no_cutoff true",
                                      "status": 400})
                return
            try:
                merged = config.write_runtime_overlay(root / config.RUNTIME_FILE, overlay)
            except ValueError:
                self._send_json(400, {"error": "invalid schedule payload", "status": 400})
                return
            self._send_json(200, {"ok": True, "runtime": merged})
            return
        if path == "/api/queue/reorder":
            payload = self._read_json_body()
            order = payload.get("order") if isinstance(payload, dict) else None
            result = reorder_projects(order)
            if not result.get("ok"):
                self._send_json(400, {"error": result.get("error", "invalid order"),
                                      "status": 400})
                return
            body = {"ok": True, "projects": result["projects"],
                    "order": result["order"]}
            if isinstance(payload, dict) and payload.get("run_now"):
                # AR-004: launching the queue runner is configuration-
                # dependent execution. The persisted reorder is preserved
                # (independent queue editing stays intact); under a
                # restricted configuration the launch is blocked with an
                # actionable diagnostic instead.
                state, _op_cfg = _server_operation_config(self.server)
                if state.ok:
                    try:
                        spawn_queue_runner()
                    except Exception as exc:
                        self._send_json(502, {"error": str(exc), "status": 502})
                        return
                else:
                    body["runner_started"] = False
                    body["config_status"] = state.status
                    body["runner_warning"] = _RUNNER_BLOCKED_WARNING % (
                        state.status, state.error)
            self._send_json(200, body)
            return
        if path == "/api/queue/remove":
            payload = self._read_json_body()
            target = payload.get("path") if isinstance(payload, dict) else None
            if not isinstance(target, str) or not target.strip():
                self._send_json(400, {"error": "path must be a "
                                      "non-empty string",
                                      "status": 400})
                return
            removed = _remove_queue_project(target.strip())
            remaining = len(_queue_projects_from(
                _load_json_file(QUEUE_FILE, None)))
            self._send_json(200, {"ok": True, "removed": removed,
                                  "projects": remaining})
            return
        if path == "/api/shutdown":
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or payload.get("confirm") is not True):
                self._send_json(400, {"error": "confirm must be true",
                                      "status": 400})
                return
            self._send_json(200, {"ok": True, "stopping": True})
            shutdown_hook(self.server)
            return
        if path == "/api/architect/chat":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list) or not payload.get("messages"):
                self._send_json(400, {"error": "messages list required", "status": 400})
                return
            for m in payload["messages"]:
                if not isinstance(m, dict) or "role" not in m or "content" not in m:
                    self._send_json(400, {"error": "invalid message", "status": 400})
                    return
            role = payload.get("role")
            if role is not None and (not isinstance(role, str)
                                     or role not in config.REQUIRED_ROLES):
                self._send_json(400, {"error": "invalid role", "status": 400})
                return
            target_path = payload.get("target_path")
            # T94 (§44): the live discovered-models picker sends an
            # explicit {url, model} override; omitted keeps the frozen
            # role routing, malformed shapes are a 400 (never a 502).
            model_override = payload.get("model_override")
            if model_override is not None and not (
                    isinstance(model_override, dict)
                    and isinstance(model_override.get("url"), str)
                    and model_override.get("url", "").strip()
                    and isinstance(model_override.get("model"), str)
                    and model_override.get("model", "").strip()):
                self._send_json(400, {"error": "model_override must carry "
                                              "non-empty url and model",
                                      "status": 400})
                return
            extra = ({"model_override": model_override}
                     if model_override is not None else {})
            state, op_cfg = _server_operation_config(self.server)
            if not state.ok:
                # AR-004 correction: unified exact-endpoint contract.
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            try:
                reply = _chat_send_with_role(payload["messages"], role,
                                             target_path, cfg=op_cfg,
                                             **extra)
            except ConfigError as exc:
                self._send_json(502, {"error": str(exc),
                                      "config_status": exc.status,
                                      "status": 502})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            reply_text = reply.get("reply") if isinstance(reply, dict) else reply
            # T80 (§30): the explicit go-ahead auto-build flag. Emitted
            # only when True so the frozen exact-body {"reply": ...} pins
            # stay byte-green; the Studio UI triggers approvePlan()
            # deterministically on data.auto_build === true.
            auto_build = bool(isinstance(target_path, str)
                              and target_path.strip()
                              and isinstance(reply_text, str)
                              and "<spec>" in reply_text
                              and _architect_compiler_module
                              .has_explicit_build_approval(
                                  _last_user_text(payload["messages"])))
            # T85 (§35): the batch prompts/ auto-trigger flag - emitted
            # only when True (same frozen-body discipline as auto_build);
            # the Studio UI queues the full prompts/ batch on
            # data.batch_prompts === true.
            batch_prompts = _chat_batch_prompts_flag(
                payload["messages"], target_path)
            if isinstance(target_path, str) and target_path.strip():
                _architect_compiler_module.save_chat_transcript(
                    target_path.strip(),
                    list(payload["messages"])
                    + [{"role": "assistant", "content": str(reply_text)}])
            if isinstance(reply, dict) and "reply" in reply:
                if auto_build or batch_prompts:
                    reply = dict(reply)
                    if auto_build:
                        reply["auto_build"] = True
                    if batch_prompts:
                        reply["batch_prompts"] = True
                self._send_json(200, reply)
            else:
                body = {"reply": reply}
                if auto_build:
                    body["auto_build"] = True
                if batch_prompts:
                    body["batch_prompts"] = True
                self._send_json(200, body)
            return
        if path == "/api/architect/adopt":
            payload = self._read_json_body()
            target = (payload.get("target_path")
                      if isinstance(payload, dict) else None)
            if not isinstance(target, str) or not target.strip():
                self._send_json(400, {"error": "target_path required",
                                      "status": 400})
                return
            state, op_cfg = _server_operation_config(self.server)
            if not state.ok:
                # AR-004 correction: unified exact-endpoint contract.
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            try:
                result = architect_adopt(payload, cfg=op_cfg)
            except ConfigError as exc:
                self._send_json(502, {"error": str(exc),
                                      "config_status": exc.status,
                                      "status": 502})
                return
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/format-prompt":
            payload = self._read_json_body()
            request = (payload.get("request")
                       if isinstance(payload, dict) else None)
            if not isinstance(request, str) or not request.strip():
                self._send_json(400, {"error": "request required",
                                      "status": 400})
                return
            try:
                result = architect_format_prompt(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/handoff":
            payload = self._read_json_body()
            project_path = (payload.get("project_path")
                            if isinstance(payload, dict) else None)
            if not isinstance(project_path, str) or not project_path.strip():
                self._send_json(400, {"error": "project_path required",
                                      "status": 400})
                return
            state, _op_cfg = _server_operation_config(self.server)
            if not state.ok:
                # AR-004: the blueprint handoff is configuration-dependent
                # execution (merge, queue handoff and runner spawn); block
                # it with the unified exact-endpoint diagnostic.
                # Independent queue editing routes keep working.
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            try:
                result = handoff_compiled_blueprint(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if (isinstance(result, dict)
                    and result.get("queue_verified") is False):
                self._send_json(409, dict(result, ok=False,
                                          error=(result.get("handoff_warning")
                                                 or "The queue handoff failed."),
                                          status=409))
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/compile":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not payload.get("transcript") or not payload.get("target_path"):
                self._send_json(400, {"error": "transcript and target_path required", "status": 400})
                return
            state, op_cfg = _server_operation_config(self.server)
            if not state.ok:
                # AR-004 correction: unified exact-endpoint contract.
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            try:
                result = architect_compile(payload, cfg=op_cfg)
            except ConfigError as exc:
                self._send_json(502, {"error": str(exc),
                                      "config_status": exc.status,
                                      "status": 502})
                return
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(result, tuple):
                if len(result) == 4:
                    ok, manifest, errors, written = result
                    out = {"ok": bool(ok), "errors": errors or [], "written": written or []}
                    if manifest is not None:
                        out["manifest"] = manifest
                    self._send_json(200, out)
                elif len(result) == 3:
                    ok, errors, written = result
                    self._send_json(200, {"ok": bool(ok), "errors": errors or [], "written": written or []})
                else:
                    self._send_json(502, {"error": "invalid compile result", "status": 502})
                return
            if isinstance(result, dict):
                self._send_json(200, result)
            else:
                self._send_json(502, {"error": "invalid compile result", "status": 502})
            return
        if path == "/api/architect/approve-plan":
            payload = self._read_json_body()
            try:
                result = architect_approve_plan(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            _approve_target = str(
                payload.get("target_path") or "").strip() \
                if isinstance(payload, dict) else ""
            if _approve_target:
                _architect_compiler_module.save_chat_transcript(
                    _approve_target,
                    _architect_compiler_module.load_chat_transcript(
                        _approve_target)
                    + [{"role": "assistant", "content": _APPROVE_DIVIDER}])
            self._send_json(200, result)
            return
        if path == "/api/architect/publish-blueprints":
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not str(payload.get("target_path") or "").strip()):
                self._send_json(400, {"error": "target_path required",
                                      "status": 400})
                return
            try:
                result = architect_publish_blueprints(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(result, dict):
                self._send_json(200, result)
            else:
                self._send_json(502, {"error": "invalid publish result",
                                      "status": 502})
            return
        if path == "/api/architect/vision":
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not str(payload.get("target_path") or "").strip()
                    or not isinstance(payload.get("content"), str)):
                self._send_json(400, {"error": "target_path and content required",
                                      "status": 400})
                return
            try:
                result = architect_vision_write(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(result, dict):
                self._send_json(200, result)
            else:
                self._send_json(502, {"error": "invalid vision result",
                                      "status": 502})
            return
        if path == "/api/architect/expand-scope":
            payload = self._read_json_body()
            ideas = payload.get("ideas") if isinstance(payload, dict) else None
            if ideas is None and isinstance(payload, dict):
                ideas = payload.get("feature_ideas")
            if (not isinstance(payload, dict)
                    or not str(payload.get("target_path") or "").strip()
                    or not str(ideas or "").strip()):
                self._send_json(400, {"error": "target_path and ideas required",
                                      "status": 400})
                return
            state, op_cfg = _server_operation_config(self.server)
            if not state.ok:
                # AR-004 correction: unified exact-endpoint contract.
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            try:
                result = architect_expand_scope(payload, cfg=op_cfg)
            except ConfigError as exc:
                self._send_json(502, {"error": str(exc),
                                      "config_status": exc.status,
                                      "status": 502})
                return
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result if isinstance(result, dict)
                            else {"ok": bool(result)})
            return
        if path == "/api/architect/queue":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not payload.get("name") or not payload.get("path"):
                self._send_json(400, {"error": "name and path required", "status": 400})
                return
            try:
                result = architect_enqueue(payload)
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if not isinstance(result, dict):
                self._send_json(502, {"error": "invalid queue result", "status": 502})
                return
            if payload.get("run_now"):
                # AR-004: launching the queue runner is configuration-
                # dependent execution. The persisted enqueue is preserved
                # (independent queue editing stays intact); under a
                # restricted configuration the launch is blocked with an
                # actionable diagnostic instead.
                state, _op_cfg = _server_operation_config(self.server)
                if state.ok:
                    try:
                        spawn_queue_runner()
                    except Exception as exc:
                        self._send_json(502, {"error": str(exc), "status": 502})
                        return
                else:
                    result = dict(result)
                    result["runner_started"] = False
                    result["config_status"] = state.status
                    result["runner_warning"] = _RUNNER_BLOCKED_WARNING % (
                        state.status, state.error)
            self._send_json(200, result)
            return
        if path == "/api/architect/detect-self":
            payload = self._read_json_body()
            try:
                result = architect_detect_self(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/scan-prompts":
            payload = self._read_json_body()
            try:
                result = architect_scan_prompts(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/batch-prompts":
            payload = self._read_json_body()
            try:
                result = architect_batch_prompts(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/custom-architecture":
            payload = self._read_json_body()
            try:
                result = architect_custom_architecture(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/merge":
            payload = self._read_json_body()
            pp = payload.get("project_path") if isinstance(payload, dict) else None
            if not isinstance(pp, str) or not pp.strip():
                self._send_json(400, {
                    "error": "project_path required (non-empty string)",
                    "status": 400,
                })
                return
            try:
                result = merge_completed_build(
                    payload, root=getattr(self.server, "root_dir", None))
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if not isinstance(result, dict):
                self._send_json(502, {"error": "invalid merge result", "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/merge/rollback":
            try:
                result = rollback_last_merge(
                    root=getattr(self.server, "root_dir", None))
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if not isinstance(result, dict):
                self._send_json(502, {"error": "invalid rollback result", "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/checkpoint/restore":
            # T88 (§38): one-click pre-run checkpoint restore from the
            # Monitor; 409 carries the plain-English refusal.
            result = restore_checkpoint(
                self._read_json_body(),
                root=getattr(self.server, "root_dir", None))
            if result.get("ok"):
                self._send_json(200, result)
            else:
                self._send_json(409, {"ok": False,
                                      "error": result.get("error",
                                                          "restore failed"),
                                      "status": 409})
            return
        if path == "/api/visual-qa/run":
            state, op_cfg = _server_operation_config(self.server)
            if not state.ok:
                # AR-004 correction: unified exact-endpoint contract (the
                # direct-call actionable dict remains the module-seam
                # contract; the route never swallows it as a 200).
                self._send_json(502, {"error": state.error,
                                      "config_status": state.status,
                                      "status": 502})
                return
            self._send_json(200, visual_qa_start(self._read_json_body(),
                                                 cfg=op_cfg))
            return
        if path == "/api/visual-qa/stop":
            self._send_json(200, visual_qa_stop())
            return
        if path == "/api/server/restart":
            seam = _restart_server_fn
            if seam is not None:
                seam()
                self._send_json(200, {"ok": True, "restarting": True})
                return
            if not _restart_target_ok(self.server):
                self._send_json(403, {"ok": False, "restarting": False,
                                      "error": "restart allowed only for the harness server root",
                                      "status": 403})
                return
            _arm_restart_timer()
            self._send_json(200, {"ok": True, "restarting": True})
            return
        if path == "/api/doctor":
            root = getattr(self.server, "root_dir", Path.cwd())
            try:
                report = _doctor_report(root)
            except Exception:
                self._send_json(502, {"error": "doctor failed", "status": 502})
                return
            self._send_json(200, report)
            return
        if path == "/api/models/discover":
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "invalid payload", "status": 400})
                return
            search_dirs = payload.get("search_dirs")
            if search_dirs is not None and (
                    not isinstance(search_dirs, list)
                    or not all(isinstance(item, str) for item in search_dirs)):
                self._send_json(400, {"error": "search_dirs must be a list of strings",
                                      "status": 400})
                return
            models = config.discover_local_models(search_dirs=search_dirs)
            self._send_json(200, {"ok": True, "models": models})
            return
        if path == "/api/models/apply-preset":
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            preset = payload.get("preset") if isinstance(payload, dict) else None
            if not isinstance(preset, str) or preset not in config.ENGINE_PRESETS:
                self._send_json(400, {"error": "unknown engine preset",
                                      "status": 400})
                return
            cfg_path = root / "harness_config.json"
            try:
                current = json.loads(cfg_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = None
            if not isinstance(current, dict):
                current = copy.deepcopy(config.DEFAULT_CONFIG)
            merged = config.apply_engine_preset(preset, cfg=current)
            # T97 (M-1): atomic unique-tmp + overlay-flock write seam.
            config.write_config_json(cfg_path, merged)
            self._send_json(200, {"ok": True, "preset": preset,
                                  "roles_mode": merged.get("roles_mode")})
            return
        if path == "/api/user-profile":
            # T74 (§24): household communication profile save endpoint.
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not isinstance(payload.get("content"), str)):
                self._send_json(400, {"error": "content string required",
                                      "status": 400})
                return
            raw_profile = payload.get("profile", "default")
            if not isinstance(raw_profile, str):
                self._send_json(400, {"error": "profile must be a string",
                                      "status": 400})
                return
            name = _architect_compiler_module.normalize_profile_name(
                raw_profile)
            if name is None:
                self._send_json(400, {"error": "invalid profile name",
                                      "status": 400})
                return
            if not _architect_compiler_module.save_user_profile(
                    root, payload["content"], name):
                self._send_json(502, {"error": "profile save failed",
                                      "status": 502})
                return
            self._send_json(200, {"ok": True, "profile": name})
            return
        if path == "/api/user-preferences":
            # T93 (§43): cross-project user preferences save endpoint.
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not isinstance(payload.get("content"), str)):
                self._send_json(400, {"error": "content string required",
                                      "status": 400})
                return
            if not _architect_compiler_module.save_user_preferences(
                    root, payload["content"], _preferences_file_name()):
                self._send_json(502, {"error": "preferences save failed",
                                      "status": 502})
                return
            self._send_json(200, {"ok": True})
            return
        self._send_json(405, {
            "error": "method not allowed",
            "method": self.command,
            "path": path,
            "status": 405,
        })

    def _non_get(self):
        _, path = self._path()
        self._send_json(405, {
            "error": "method not allowed",
            "method": self.command,
            "path": path,
            "status": 405,
        })

    do_PUT = _non_get
    do_DELETE = _non_get
    do_PATCH = _non_get
    do_HEAD = _non_get
    do_OPTIONS = _non_get


# ---------------------------------------------------------------------------
# T62: Reload Studio - in-place process restart
# ---------------------------------------------------------------------------
# A self-upgraded beard-harness instance reloads its Python process with one
# click: the route answers 200 first, then a 0.25 s daemon timer replaces the
# process via os.execv so the JSON response flushes cleanly to the browser.
# The root guard refuses to arm the timer for foreign fixture/test servers
# (the frozen loopback probe serves tmp_path roots), and tests inject
# _restart_server_fn to observe the seam without ever exec-ing.

_restart_server_fn = None   # test seam: synchronous callable replaces the timer path
_RESTART_DELAY_SEC = 0.25   # seconds between the 200 response and the exec
_RESTART_TIMER = None       # the armed timer (tests inspect it)
_HARNESS_ROOT = Path(__file__).resolve().parent


def _restart_target_ok(server):
    """True only when this server serves the harness repo root itself."""
    root = getattr(server, "root_dir", None)
    return root is not None and Path(root).resolve() == _HARNESS_ROOT


def _exec_self():
    """Replace the process in-place with the same interpreter + argv."""
    os.execv(sys.executable, [sys.executable, *sys.argv])


def _arm_restart_timer():
    timer = threading.Timer(_RESTART_DELAY_SEC, _exec_self)
    timer.daemon = True
    timer.start()
    # Traced assignment: a bare `global _RESTART_TIMER` statement emits no
    # bytecode and so never fires a trace line event (the T61 coverage gate
    # would count it as an uncovered executable line).
    globals()["_RESTART_TIMER"] = timer
    return timer


# ---------------------------------------------------------------------------
# Server construction / entry points
# ---------------------------------------------------------------------------

def _parse_server_args(args, kwargs):
    """Parse flexible create_server/serve arguments.

    Supports, among others:
      * create_server(cfg, host=..., port=..., root=...)
      * create_server(host, port, cfg, root)
      * create_server(cfg, host, port, root)
      * create_server(host=..., port=..., cfg=..., root=...)
      * create_server(cfg)
    """
    kw = dict(kwargs)
    host = kw.pop("host", None)
    port = kw.pop("port", None)
    cfg = kw.pop("cfg", None)
    if cfg is None and "config" in kw:
        cfg = kw.pop("config")
    root = kw.pop("root", None)
    config_path = kw.pop("config_path", None)
    state_file = kw.pop("state_file", None)
    gpu_runner = kw.pop("gpu_runner", None)
    git_runner = kw.pop("git_runner", None)

    pos_host = pos_port = pos_cfg = pos_root = None
    if args:
        if isinstance(args[0], dict):
            mapping = ["cfg", "host", "port", "root"]
            for idx, val in enumerate(args):
                if idx >= len(mapping):
                    break
                field = mapping[idx]
                if field == "cfg":
                    pos_cfg = val
                elif field == "host":
                    if isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    else:
                        pos_host = val
                elif field == "port":
                    if isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    elif isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, dict):
                        pos_cfg = val
                    else:
                        pos_host = val
                elif field == "root":
                    pos_root = val
        else:
            mapping = ["host", "port", "cfg", "root"]
            for idx, val in enumerate(args):
                if idx >= len(mapping):
                    break
                field = mapping[idx]
                if field == "host":
                    if isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    else:
                        pos_host = val
                elif field == "port":
                    if isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    elif isinstance(val, dict):
                        pos_cfg = val
                    elif isinstance(val, Path):
                        pos_root = val
                    else:
                        pos_port = val
                elif field == "cfg":
                    if isinstance(val, dict):
                        pos_cfg = val
                    elif isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    else:
                        pos_host = val
                elif field == "root":
                    pos_root = val
    if host is None:
        host = pos_host
    if port is None:
        port = pos_port
    if cfg is None:
        cfg = pos_cfg
    if root is None:
        root = pos_root
    return {
        "host": host,
        "port": port,
        "cfg": cfg,
        "root": root,
        "config_path": config_path,
        "state_file": state_file,
        "gpu_runner": gpu_runner,
        "git_runner": git_runner,
    }


def validate_bind_host(host, allow_non_loopback=False):
    """T75 (§25, M-5): the dashboard binds loopback-only unless the config
    explicitly opts in. Returns None when binding is allowed, else the
    plain-English refusal reason."""
    if host in LOOPBACK_HOSTS or allow_non_loopback:
        return None
    return (f"dashboard host {host!r} is not loopback; set "
            "dashboard.allow_non_loopback=true to opt in explicitly")


def _remove_queue_project(path_str):
    """T81 (§31): remove one queued project by path via the compiler seam.

    Returns True when an entry was removed, False when the path is not
    queued, the queue file is unreadable, or the compiler module is
    unavailable. Never raises.
    """
    if _architect_compiler_module is None:
        return False
    try:
        return bool(_architect_compiler_module.remove_queue_entry(
            QUEUE_FILE, path_str))
    except Exception:
        return False


def shutdown_hook(server, _timer=threading.Timer):
    """T81 (§31): stop the run, unload the resident model, shut down.

    Writes ``stop_requested`` into the runtime overlay (the queue runner
    halts at the next ticket boundary), stops any resident model server
    via ``server_ctl.stop_active_server`` so VRAM is never orphaned, and
    schedules a clean ``server.shutdown`` after the HTTP response has
    been sent. Module-level seam: tests monkeypatch this (or inject
    ``_timer``) instead of letting a real shutdown end the test runner.
    """
    cfg = getattr(server, "config", None)
    root = Path(getattr(server, "root_dir", None) or Path.cwd())
    try:
        config.write_runtime_overlay(
            root / config.RUNTIME_FILE, {"stop_requested": True})
    except Exception:
        pass
    try:
        server_ctl.stop_active_server(cfg if isinstance(cfg, dict) else {})
    except Exception:
        pass
    _timer(_SHUTDOWN_GRACE_SEC, server.shutdown).start()


def _atexit_cleanup(cfg):
    """T81 (§31): atexit guard - never orphan a resident model server."""
    try:
        server_ctl.stop_active_server(cfg if isinstance(cfg, dict) else {})
    except Exception:
        pass


_ATEXIT_ARMED = False   # T97 (L-4): bounded atexit registration
_ATEXIT_MODULE = None   # the atexit module the guard was armed against


def _register_atexit_cleanup(cfg):
    """T97 (L-4): arm the model-server cleanup atexit guard exactly once
    per process, so long-lived serve/test processes never accumulate one
    atexit entry per create_server call. The identity check on the atexit
    module keeps injected fake-atexit test seams registering normally.
    Returns True when this call armed the guard."""
    global _ATEXIT_ARMED, _ATEXIT_MODULE
    if _ATEXIT_ARMED and _ATEXIT_MODULE is atexit:
        return False
    atexit.register(_atexit_cleanup, cfg)
    _ATEXIT_ARMED = True
    _ATEXIT_MODULE = atexit
    return True


def create_server(*args, **kwargs):
    """Create (but do not start) a ThreadingHTTPServer bound to host:port.

    Accepts both ``create_server(host, port, cfg=...)`` and the legacy
    ``create_server(cfg, host, port, root)`` / ``create_server(cfg, host=..., port=...)``
    positional forms.

    AR-004 correction: configuration ownership is server-scoped. A
    file-based server pins its absolute effective source at startup - a
    later CWD change never redirects it. Explicit CLI/API host/port keep
    their precedence; an invalid file falls back to the documented
    loopback recovery binding (warned on stderr with per-field
    provenance, labeled restricted). Non-loopback binds are refused
    unless explicitly authorized in config. An injected cfg dict meets
    the same authority as a file: deep-merged onto the documented
    defaults and validated through the single ``config.py`` pipeline,
    then owned as an isolated snapshot. No process-wide configuration
    state is written."""
    params = _parse_server_args(args, kwargs)
    host = params["host"]
    port = params["port"]
    cfg = params["cfg"]
    root = params["root"]
    config_path = params["config_path"]
    state_file = params["state_file"]
    gpu_runner = params["gpu_runner"]
    git_runner = params["git_runner"]
    legacy_int_port = False
    injected_error = None
    if cfg is not None and not isinstance(cfg, dict):
        if isinstance(cfg, int) and not isinstance(cfg, bool) and port is None:
            port = cfg  # legacy int-cfg port form (preserved)
            legacy_int_port = True
            cfg = None
        else:
            # AR-004 correction: a non-object injection is a failed
            # injection - classified, never silently replaced by a
            # file-based fallback.
            injected_error = ("injected configuration must be an object "
                              "(got %s)" % type(cfg).__name__)
            cfg = None
    config_state = None
    config_source_path = None
    if injected_error is not None:
        config_state = ConfigState(CONFIG_INVALID, error=injected_error)
    elif cfg is None:
        # AR-004 (O-1/O-5, correction): resolve once at startup and pin
        # the absolute source on the server for its whole lifetime.
        # Explicit CLI/API host/port keep their precedence; an invalid
        # file falls back to the documented loopback recovery binding
        # and the server stays operational in an explicitly labeled
        # restricted state.
        config_source_path = str(
            Path(config_path or DEFAULT_CONFIG_PATH).resolve())
        config_state = _resolve_config_state(config_source_path)
        cfg = config_state.cfg
    else:
        # AR-004 correction: injected configuration goes through the
        # same single authority as a file - ``config._deep_merge``
        # (which deep-copies, so the caller's object is never aliased)
        # followed by ``config.validate_config``. Unexpected
        # implementation failures are classified as errors, never
        # concealed as ordinary invalid configuration.
        try:
            merged = config._deep_merge(config.DEFAULT_CONFIG, cfg)
            errs = config.validate_config(merged)
        except Exception as exc:
            config_state = ConfigState(CONFIG_ERROR, error=(
                "unexpected injected-configuration failure (%s: %s)"
                % (type(exc).__name__, exc)))
            merged = None
        else:
            if errs:
                config_state = ConfigState(CONFIG_INVALID, error=(
                    "invalid injected configuration: "
                    + "; ".join(errs)))
            else:
                config_state = ConfigState.resolved(merged)
        cfg = config_state.cfg
    dashboard_cfg = (cfg.get("dashboard")
                     if isinstance(cfg, dict)
                     and isinstance(cfg.get("dashboard"), dict)
                     else {})
    if host is None:
        host = dashboard_cfg.get("host") or DEFAULT_HOST
    if port is None:
        port = dashboard_cfg.get("port", DEFAULT_PORT)
    host_err = validate_bind_host(
        host, bool(dashboard_cfg.get("allow_non_loopback")))
    if host_err:
        raise ValueError(host_err)
    root_path = Path(root) if root else Path.cwd()
    resolved_state = _resolve_state_file(cfg, root_path, state_file)
    if config_state is not None and not config_state.ok:
        # AR-004 correction: the startup diagnostic distinguishes the
        # actual binding (with per-field provenance), the unavailable
        # configuration values, and the startup-bound state file.
        host_origin = ("explicit override" if params["host"] is not None
                       else "documented loopback default")
        port_origin = ("explicit override"
                       if (params["port"] is not None or legacy_int_port)
                       else "documented default")
        sys.stderr.write(
            "warning: dashboard configuration is %s: %s\n"
            "warning: configuration source: %s\n"
            "warning: dashboard starting in restricted mode; "
            "configuration-required operations are blocked until the "
            "configuration is fixed\n"
            "warning: actual binding: host %s (%s), port %s (%s)\n"
            "warning: startup-bound state file: %s - the binding and the "
            "state file are fixed at startup; repairing the "
            "configuration does not rebind (restart required)\n"
            % (config_state.status, config_state.error,
               config_source_path or "injected configuration",
               host, host_origin, port, port_origin, resolved_state))
    _register_atexit_cleanup(cfg)
    server = ThreadingHTTPServer((host, int(port)), DashboardHandler)
    server.config = cfg
    server.config_state = config_state
    server.config_source_path = config_source_path
    server.root_dir = root_path
    server.state_file = resolved_state
    server.gpu_runner = gpu_runner
    server.git_runner = git_runner
    server.config_path = config_path
    server.host = host
    server.port = server.server_address[1]
    return server


make_server = create_server
build_server = create_server


def serve(*args, **kwargs):
    """Serve forever; KeyboardInterrupt shuts down cleanly."""
    params = _parse_server_args(args, kwargs)
    server = create_server(
        host=params["host"],
        port=params["port"],
        cfg=params["cfg"],
        root=params["root"],
        config_path=params["config_path"],
        state_file=params["state_file"],
        gpu_runner=params["gpu_runner"],
        git_runner=params["git_runner"],
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server


run_server = serve
run_dashboard = serve


def main(argv=None):
    parser = argparse.ArgumentParser(description="beard-harness dashboard")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--root", default=None)
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    try:
        serve(host=args.host, port=args.port, root=args.root, config_path=args.config)
    except OSError as exc:
        # AR-004 (O-1): a failed bind is refused with an actionable
        # diagnostic instead of a raw traceback.
        sys.stderr.write(
            "dashboard startup refused: %s\n"
            "hint: the bind address may already be in use; stop the "
            "occupying process or select a different dashboard.port / "
            "--port\n" % (exc,))
        return 1
    except ValueError as exc:
        sys.stderr.write("dashboard startup refused: %s\n" % (exc,))
        return 1
    return 0


if __name__ == "__main__":
    main()
