"""Two-Step TDD suite for T62 - committed red up-front; stays red until the
Reload Studio button + POST /api/server/restart endpoint land in dashboard.py.

Covers (ARCHITECTURE.md section 5, HARNESS_ARCHITECTURE.md section 22):
  A. the injectable _restart_server_fn seam (synchronous call, 200 shape),
  B. production-path safety: the root-guard 403 refusal for foreign roots,
     FakeTimer arming at 0.25 s for the harness root, and the _exec_self
     argv shape (os.execv is always patched - pytest never execs itself),
  C. the header #reload-studio-btn markup, the reloadStudio() JS polling /
     auto-reload handler, and the reload_studio i18n key parity,
  D. manifest entry validity + docs sync.

No test may ever spawn a real os.execv: the seam tests tripwire it, the
timer test swaps threading.Timer for a recording fake, and the argv test
patches os.execv before calling _exec_self.
"""
import copy
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = Path(dashboard.__file__).resolve().parent


@pytest.fixture(autouse=True)
def _reset_state():
    """Reset the T61 dashboard caches + the T62 restart seams (red-safe)."""
    cache = getattr(dashboard, "_INDEX_HTML_CACHE", None)
    if isinstance(cache, dict):
        cache["html"] = None
    gpu = getattr(dashboard, "_GPU_CACHE", None)
    if isinstance(gpu, dict):
        gpu["ts"] = 0.0
        gpu["result"] = None
    if hasattr(dashboard, "_RESTART_TIMER"):
        dashboard._RESTART_TIMER = None
    if hasattr(dashboard, "_restart_server_fn"):
        dashboard._restart_server_fn = None


def _live_server(root):
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG),
                                  root=str(root))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread


def _base_url(srv):
    return "http://127.0.0.1:%d" % srv.server_address[1]


def _post(url, payload=None):
    data = json.dumps(payload if payload is not None else {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _tripwire(*args, **kwargs):
    raise AssertionError("os.execv must never run inside the test process")


# --- A. Injected seam: synchronous call, 200 shape --------------------------

def test_restart_seam_invoked_once_and_responds(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(os, "execv", _tripwire)
    monkeypatch.setattr(dashboard, "_restart_server_fn",
                        lambda: calls.append(1), raising=False)
    srv, thread = _live_server(tmp_path)
    try:
        status, body = _post(_base_url(srv) + "/api/server/restart")
        assert status == 200
        assert body == {"ok": True, "restarting": True}
        assert len(calls) == 1, "the injected seam must be called exactly once"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_restart_seam_is_synchronous(tmp_path, monkeypatch):
    seen = {}

    def seam():
        seen["timer"] = getattr(dashboard, "_RESTART_TIMER", "missing")

    monkeypatch.setattr(dashboard, "_restart_server_fn", seam, raising=False)
    srv, thread = _live_server(tmp_path)
    try:
        status, body = _post(_base_url(srv) + "/api/server/restart")
        assert status == 200
        assert body == {"ok": True, "restarting": True}
        assert seen.get("timer") is None, (
            "the seam path must call synchronously and arm no timer")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


# --- B. Production-path safety: root guard, FakeTimer, argv shape ------------

def test_restart_refused_for_foreign_root(tmp_path, monkeypatch):
    # The frozen loopback probe (test_dashboard_ui_integrity) POSTs this
    # route against a tmp_path-rooted fixture server: it must get a clean
    # refusal, never a 0.25 s os.execv timer inside pytest.
    monkeypatch.setattr(os, "execv", _tripwire)
    srv, thread = _live_server(tmp_path)
    try:
        status, body = _post(_base_url(srv) + "/api/server/restart")
        assert status == 403
        assert body.get("ok") is False
        assert body.get("restarting") is False
        assert "error" in body
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


class _FakeTimer:
    """Recording stand-in for threading.Timer (never fires for real)."""

    instances = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval = interval
        self.function = function
        self.args = args or []
        self.kwargs = kwargs or {}
        self.daemon = False
        self.started = False
        self.cancelled = False
        _FakeTimer.instances.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


def test_restart_timer_armed_for_harness_root(monkeypatch):
    _FakeTimer.instances = []
    monkeypatch.setattr(threading, "Timer", _FakeTimer)
    exec_self = getattr(dashboard, "_exec_self", None)
    assert callable(exec_self), "dashboard._exec_self must exist"
    srv, thread = _live_server(REPO_ROOT)
    try:
        status, body = _post(_base_url(srv) + "/api/server/restart")
        assert status == 200
        assert body == {"ok": True, "restarting": True}
        assert len(_FakeTimer.instances) == 1, "exactly one timer must arm"
        timer = _FakeTimer.instances[0]
        assert timer.interval == 0.25
        assert timer.function is exec_self
        assert timer.daemon is True
        assert timer.started is True
        assert getattr(dashboard, "_RESTART_TIMER", None) is timer
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_exec_self_argv_shape(monkeypatch):
    exec_self = getattr(dashboard, "_exec_self", None)
    assert callable(exec_self), "dashboard._exec_self must exist"
    seen = {}

    def fake_execv(path, argv):
        seen["path"] = path
        seen["argv"] = argv

    monkeypatch.setattr(os, "execv", fake_execv)
    exec_self()
    assert seen["path"] == sys.executable
    assert seen["argv"] == [sys.executable, *sys.argv]


# --- C. Header button, reloadStudio() JS, i18n parity ------------------------

def _script_block():
    html = dashboard.index_html()
    blocks = re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
    assert len(blocks) == 1, "index_html must keep exactly one <script> block"
    return blocks[0], html


def test_reload_button_present_in_header():
    _script, html = _script_block()
    header = html[html.index("<header>"):html.index("</header>")]
    assert 'id="reload-studio-btn"' in header
    assert 'aria-label="Reload Studio server"' in header
    assert 'data-i18n="reload_studio"' in header
    assert 'onclick="reloadStudio()"' in header


def test_reload_js_defined_and_polls():
    script, _html = _script_block()
    m = re.search(r"async function reloadStudio\(\)\s*\{(.*?)\n\}",
                  script, re.DOTALL)
    assert m, "reloadStudio() must be defined as an async function"
    body = m.group(1)
    assert 'fetch("/api/server/restart"' in body
    assert 'method: "POST"' in body
    assert "/api/state" in body
    assert "300" in body
    assert "location.reload()" in body
    assert "Reloading Studio..." in body


def test_reload_i18n_key_all_languages():
    catalog = dashboard.I18N_CATALOG
    assert set(catalog) == {"en", "de", "es"}
    en_keys = set(catalog["en"])
    for lang in ("de", "es"):
        assert set(catalog[lang]) == en_keys, (
            "i18n key sets must stay identical across languages")
    for lang in ("en", "de", "es"):
        assert "reload_studio" in catalog[lang]
        assert catalog[lang]["reload_studio"].strip()
    _script, html = _script_block()
    for key in re.findall(r'data-i18n="([^"]+)"', html):
        assert key in en_keys, "data-i18n key %r missing from the catalog" % key


def test_restart_route_literal_registered():
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/server/restart"' in src


# --- D. Manifest + docs sync --------------------------------------------------

def _manifest():
    return json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))


def test_t62_manifest_entry():
    data = _manifest()
    entry = next((t for t in data["tickets"] if t.get("id") == "T62"), None)
    assert entry is not None, "tasks.json must carry the T62 entry"
    assert entry["status"] in ("pending", "done")
    assert entry.get("depends_on") == ["T61"]
    assert entry.get("scope_files") == [
        "dashboard.py", "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
        "tasks.json", "tests/test_studio_reload.py"]
    assert "tests/test_studio_reload.py" in entry.get("verify_cmd", "")


def test_manifest_validates():
    assert config.validate_manifest(_manifest()) == []


def test_docs_mention_the_restart_endpoint():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "/api/server/restart" in arch
    harness_doc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 22." in harness_doc
    assert "T62" in harness_doc