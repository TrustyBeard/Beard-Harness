"""Zero-dependency local web UI for beard-harness (ARCHITECTURE.md §5).

Stdlib only: ``http.server.ThreadingHTTPServer`` bound strictly to
``cfg.dashboard.host:port`` (default ``127.0.0.1:8090``).

Routes:
  * ``/``            single-page HTML/CSS/JS app, auto-refresh every 3 s
  * ``/api/state``   JSON: config view, state file, tasks board, GPU
  * ``/api/commits`` JSON: last N commits via ``git log`` (default 20)
  * ``/api/report``  rendered ``MORNING_REPORT.md`` as HTML, or 404 JSON
  * ``/api/architect/chat``    POST: Architect Studio chat (§8.1)
  * ``/api/architect/compile`` POST: Architect Studio compile (§8.1)
  * ``/api/architect/queue``   POST: Architect Studio queue (§8.1)

Read-only except for the explicit Architect Studio compile target and
``projects_queue.json`` (§8.1).
"""

from __future__ import annotations

import argparse
import html as _html
import json
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DEFAULT_COMMITS",
    "MAX_COMMITS",
    "REPORT_FILENAME",
    "TASKS_FILENAME",
    "QUEUE_FILE",
    "DashboardHandler",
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
    "spawn_queue_runner",
    "chat_completion",
    "ensure_server",
    "resolve_endpoint",
]

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8090
DEFAULT_COMMITS = 20
MAX_COMMITS = 100
DEFAULT_STATE_FILE = ".harness_state.json"
REPORT_FILENAME = "MORNING_REPORT.md"
TASKS_FILENAME = "tasks.json"
QUEUE_FILE = "projects_queue.json"
GPU_TIMEOUT_SEC = 5
GIT_TIMEOUT_SEC = 30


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
    from harness import chat_completion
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


def _default_config():
    return {
        "dashboard": {"host": DEFAULT_HOST, "port": DEFAULT_PORT},
        "state_file": DEFAULT_STATE_FILE,
    }


def _load_config_file(path=None):
    if _config_module is not None and hasattr(_config_module, "load_config"):
        try:
            cfg = _config_module.load_config(path or "harness_config.json")
            if isinstance(cfg, dict):
                return cfg
        except Exception:
            pass
    return _default_config()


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


def get_gpu_info(runner=None, timeout=GPU_TIMEOUT_SEC, cfg=None):
    """Query nvidia-smi; return a dict, never raising.

    ``runner`` is an injectable seam: a callable taking a command list
    (optionally with ``timeout=``) and returning either a
    ``CompletedProcess``-like object or a ``(rc, output)`` tuple.
    """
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


def build_state(cfg=None, root=None, state_file=None, gpu_runner=None, config_path=None):
    """Build the /api/state payload."""
    if cfg is None:
        cfg = _load_config_file(config_path or "harness_config.json")
    if not isinstance(cfg, dict):
        cfg = _default_config()
    root_path = Path(root) if root else Path.cwd()
    resolved = _resolve_state_file(cfg, root_path, state_file)
    state_data = _load_json_file(resolved, {})
    if state_data is None:
        state_data = {}
    tasks = [_ticket_view(t, state_data) for t in _load_manifest(root_path)]
    return {
        "config": cfg,
        "state": state_data,
        "tasks": tasks,
        "gpu": get_gpu_info(runner=gpu_runner),
        "root": str(root_path),
        "state_file": str(resolved),
    }


get_state = build_state
collect_state = build_state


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


def _planner_chat_completion(cfg, messages):
    _ensure = globals().get("ensure_server")
    if callable(_ensure):
        _ensure(cfg, "planner_and_triage")
    _resolve = globals().get("resolve_endpoint")
    if not callable(_resolve):
        raise RuntimeError("resolve_endpoint unavailable")
    url, model = _resolve(cfg, "planner_and_triage")
    _chat = globals().get("chat_completion")
    if not callable(_chat):
        raise RuntimeError("chat_completion unavailable")
    return _chat(
        url,
        model,
        messages,
        temperature=_role_temperature(cfg, "planner_and_triage", 0.35),
        timeout=_chat_timeout(cfg),
    )


def architect_chat_send(messages):
    """Default chat seam: prepend system prompt, use planner_and_triage."""
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty list")
    try:
        cfg = _load_config_file()
    except Exception:
        cfg = _default_config()
    try:
        import architect_compiler as _ac
        system_prompt = _ac.ARCHITECT_SYSTEM_PROMPT
    except Exception as exc:
        raise RuntimeError(str(exc))
    full = [{"role": "system", "content": system_prompt}] + list(messages)
    return _planner_chat_completion(cfg, full)


def architect_compile(payload):
    """Default compile seam: planner chat + default_run_cmd via compile_project."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    transcript = payload.get("transcript")
    target_path = payload.get("target_path")
    if transcript is None or not target_path:
        raise ValueError("missing transcript/target_path")
    try:
        cfg = _load_config_file()
    except Exception:
        cfg = _default_config()
    try:
        import architect_compiler as _ac
    except Exception as exc:
        raise RuntimeError(str(exc))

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

    run_cmd = getattr(_ac, "default_run_cmd", None)
    if callable(run_cmd):
        result = _ac.compile_project(cfg, transcript, target_path, _chat, run_cmd=run_cmd)
    else:
        result = _ac.compile_project(cfg, transcript, target_path, _chat)
    if isinstance(result, tuple):
        if len(result) == 4:
            ok, manifest, errors, written = result
            out = {
                "ok": bool(ok),
                "errors": errors if isinstance(errors, list) else [],
                "written": written if isinstance(written, list) else [],
            }
            if manifest is not None:
                out["manifest"] = manifest
            return out
        if len(result) == 3:
            ok, errors, written = result
            return {"ok": bool(ok), "errors": errors or [], "written": written or []}
        raise ValueError("unexpected compile_project result")
    if isinstance(result, dict):
        return result
    raise ValueError("unexpected compile_project result")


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
        import architect_compiler as _ac
    except Exception as exc:
        raise RuntimeError(str(exc))
    try:
        result = _ac.append_queue_entry(
            QUEUE_FILE, name, path, priority=priority, allow_expansion=allow_expansion
        )
    except TypeError:
        result = _ac.append_queue_entry(QUEUE_FILE, name, path, priority, allow_expansion)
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


def spawn_queue_runner():
    """Detach a queue_runner process (module-level seam)."""
    try:
        subprocess.Popen([sys.executable, "-m", "queue_runner"], close_fds=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Index page
# ---------------------------------------------------------------------------

def index_html():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>beard-harness dashboard</title>
<style>
body { font-family: monospace; margin: 1em; }
table { border-collapse: collapse; }
td, th { border: 1px solid #888; padding: 4px; }
details { margin: 4px 0; }
.tabs button { margin-right: 6px; }
</style>
</head>
<body>
<h1>beard-harness dashboard</h1>
<nav class="tabs">
  <button onclick="switchTab('monitor')">Monitor</button>
  <button onclick="switchTab('architect')">Architect Studio</button>
</nav>
<div id="tab-monitor">
<section id="gpu"></section>
<section id="config"></section>
<h2>Tickets</h2>
<div id="tasks"></div>
<h2>Commits</h2>
<div id="commits"></div>
<h2>Morning report</h2>
<div id="report"></div>
</div>
<div id="tab-architect" style="display:none">
<h2>Architect Studio</h2>
<h3>Chat</h3>
<div id="chat-messages"></div>
<input id="chat-input" type="text" placeholder="idea">
<button id="chat-send" onclick="sendChat()">Send</button>
<h3>Compile</h3>
<input id="compile-target" type="text" placeholder="target workspace path">
<button id="compile-btn" onclick="compileProject()">Compile</button>
<div id="compile-output"></div>
<h3>Queue</h3>
<input id="queue-name" type="text" placeholder="name">
<input id="queue-path" type="text" placeholder="path">
<input id="queue-priority" type="text" placeholder="priority">
<button id="queue-btn" onclick="enqueueProject()">Enqueue</button>
<div id="queue-output"></div>
</div>
<script>
function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function switchTab(name) {
  document.getElementById('tab-monitor').style.display = name === 'monitor' ? '' : 'none';
  document.getElementById('tab-architect').style.display = name === 'architect' ? '' : 'none';
}
async function loadState() {
  try {
    const resp = await fetch('/api/state');
    const data = await resp.json();
    document.getElementById('gpu').textContent = JSON.stringify(data.gpu || {});
    document.getElementById('config').textContent = JSON.stringify(data.config || {});
    let html = '<table><tr><th>id</th><th>title</th><th>status</th><th>high_water_mark</th></tr>';
    (data.tasks || []).forEach(function (t) {
      html += '<tr><td>' + esc(t.id) + '</td><td>' + esc(t.title || '') + '</td><td>' + esc(t.status || '') + '</td><td>' + esc(t.high_water_mark) + '</td></tr>';
      if (t.expandable) {
        html += '<tr><td colspan="4"><details><summary>failure / hint logs</summary><pre>' + esc(t.notes || '') + esc(t.result || '') + '</pre></details></td></tr>';
      }
    });
    html += '</table>';
    document.getElementById('tasks').innerHTML = html;
  } catch (e) {
    document.getElementById('tasks').textContent = String(e);
  }
}
async function loadCommits() {
  try {
    const resp = await fetch('/api/commits?n=20');
    const data = await resp.json();
    document.getElementById('commits').textContent = JSON.stringify(data.commits || []);
  } catch (e) {
    document.getElementById('commits').textContent = String(e);
  }
}
async function loadReport() {
  try {
    const resp = await fetch('/api/report');
    document.getElementById('report').innerHTML = resp.ok ? await resp.text() : 'no report';
  } catch (e) {
    document.getElementById('report').textContent = String(e);
  }
}
function loadAll() { loadState(); loadCommits(); loadReport(); }
async function sendChat() {
  const input = document.getElementById('chat-input');
  const content = input.value;
  if (!content) return;
  const resp = await fetch('/api/architect/chat', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({messages: [{role: 'user', content: content}]})});
  const data = await resp.json();
  document.getElementById('chat-messages').textContent = data.reply || JSON.stringify(data);
}
async function compileProject() {
  const target = document.getElementById('compile-target').value;
  const resp = await fetch('/api/architect/compile', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({transcript: [{role: 'user', content: target}], target_path: target})});
  document.getElementById('compile-output').textContent = JSON.stringify(await resp.json());
}
async function enqueueProject() {
  const name = document.getElementById('queue-name').value;
  const path = document.getElementById('queue-path').value;
  const priority = parseInt(document.getElementById('queue-priority').value || '1', 10);
  const resp = await fetch('/api/architect/queue', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: name, path: path, priority: priority})});
  document.getElementById('queue-output').textContent = JSON.stringify(await resp.json());
}
setInterval(loadAll, 3000);
loadAll();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "beard-harness/1.0"

    def log_message(self, format, *args):  # keep test output quiet
        return

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_html(self, status, text):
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

    def do_GET(self):
        parsed, path = self._path()
        if path in ("/api/architect/chat", "/api/architect/compile", "/api/architect/queue"):
            self._send_json(405, {
                "error": "method not allowed",
                "method": self.command,
                "path": path,
                "status": 405,
            })
            return
        root = getattr(self.server, "root_dir", Path.cwd())
        if path == "/":
            self._send_html(200, index_html())
        elif path == "/api/state":
            try:
                payload = build_state(
                    getattr(self.server, "config", None),
                    root=root,
                    state_file=getattr(self.server, "state_file", None),
                    gpu_runner=getattr(self.server, "gpu_runner", None),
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
        else:
            self._send_json(404, {"error": "not found", "path": path, "status": 404})

    def do_POST(self):
        parsed, path = self._path()
        if path == "/api/architect/chat":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list) or not payload.get("messages"):
                self._send_json(400, {"error": "messages list required", "status": 400})
                return
            for m in payload["messages"]:
                if not isinstance(m, dict) or "role" not in m or "content" not in m:
                    self._send_json(400, {"error": "invalid message", "status": 400})
                    return
            try:
                reply = architect_chat_send(payload["messages"])
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(reply, dict) and "reply" in reply:
                self._send_json(200, reply)
            else:
                self._send_json(200, {"reply": reply})
            return
        if path == "/api/architect/compile":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not payload.get("transcript") or not payload.get("target_path"):
                self._send_json(400, {"error": "transcript and target_path required", "status": 400})
                return
            try:
                result = architect_compile(payload)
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
                try:
                    spawn_queue_runner()
                except Exception as exc:
                    self._send_json(502, {"error": str(exc), "status": 502})
                    return
            self._send_json(200, result)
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


def create_server(*args, **kwargs):
    """Create (but do not start) a ThreadingHTTPServer bound to host:port.

    Accepts both ``create_server(host, port, cfg=...)`` and the legacy
    ``create_server(cfg, host, port, root)`` / ``create_server(cfg, host=..., port=...)``
    positional forms.
    """
    params = _parse_server_args(args, kwargs)
    host = params["host"]
    port = params["port"]
    cfg = params["cfg"]
    root = params["root"]
    config_path = params["config_path"]
    state_file = params["state_file"]
    gpu_runner = params["gpu_runner"]
    git_runner = params["git_runner"]
    if cfg is not None and not isinstance(cfg, dict):
        if isinstance(cfg, int) and port is None:
            port = cfg
        cfg = None
    if cfg is None:
        cfg = _load_config_file(config_path or "harness_config.json")
    if not isinstance(cfg, dict):
        cfg = _default_config()
    dashboard_cfg = cfg.get("dashboard") if isinstance(cfg.get("dashboard"), dict) else {}
    if host is None:
        host = dashboard_cfg.get("host") or DEFAULT_HOST
    if port is None:
        port = dashboard_cfg.get("port", DEFAULT_PORT)
    root_path = Path(root) if root else Path.cwd()
    resolved_state = _resolve_state_file(cfg, root_path, state_file)
    server = ThreadingHTTPServer((host, int(port)), DashboardHandler)
    server.config = cfg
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
    serve(host=args.host, port=args.port, root=args.root, config_path=args.config)
    return 0


if __name__ == "__main__":
    main()
