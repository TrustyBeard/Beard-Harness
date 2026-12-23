"""T2 tests: server_ctl.py - config-driven server lifecycle manager.

Frozen API (tasks.json T2, ARCHITECTURE.md §1-§2, §6.7 single residency):
ensure_server, stop_active_server, note_ticket_completed, role_url.
Fake OpenAI-compatible health server on 127.0.0.1 with real urllib polling;
monkeypatched subprocess.Popen for launch/kill/recycle; module-level _sleep
indirection - no real waits, no GPU, no basalt binary, no external network.
"""
import json
import signal
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import server_ctl

ENGINE = "/tmp/beard-harness-engine"


def _cfg(port, single_model=False):
    return {
        "backend": {
            "host": "127.0.0.1",
            "managed_by_harness": True,
            "engine_dir": ENGINE,
            "binary": "bin/basalt",
            "serve_args": ["serve", "--config"],
            "health_timeout_sec": 2,
            "health_poll_interval_sec": 0.05,
            "stop_timeout_sec": 1,
            "max_tickets_per_session": 2,
        },
        "single_model_mode": single_model,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions", "model": "local-model"},
        "roles": {
            "implementer": {
                "managed_by_harness": True,
                "managed": {"port": port, "engine_config": "g32k.json"},
                "url": "http://127.0.0.1:8081/v1/chat/completions",
                "model": "impl-model",
                "temperature": 0.7,
            },
            "planner_and_triage": {
                "managed_by_harness": True,
                "managed": {"port": port, "engine_config": "q4.json"},
                "url": "http://127.0.0.1:8080/v1/chat/completions",
                "model": "plan-model",
                "temperature": 0.35,
            },
            "deep_audit": {
                "managed_by_harness": True,
                "managed": {"port": port, "engine_config": "g128k.json"},
                "url": "http://127.0.0.1:8081/v1/chat/completions",
                "model": "audit-model",
                "temperature": 0.7,
            },
        },
    }


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "fake-model"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture(autouse=True)
def _state_reset():
    server_ctl.ACTIVE_PROC = None
    server_ctl.ACTIVE_ROLE = None
    server_ctl.TICKETS_SINCE_RESTART = 0
    yield
    server_ctl.ACTIVE_PROC = None
    server_ctl.ACTIVE_ROLE = None
    server_ctl.TICKETS_SINCE_RESTART = 0


@pytest.fixture(autouse=True)
def _injectables(monkeypatch):
    seams = {"sleeps": [], "kills": []}
    monkeypatch.setattr(server_ctl, "_sleep", lambda s: seams["sleeps"].append(s))
    monkeypatch.setattr(server_ctl.os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(server_ctl.os, "killpg", lambda pgid, sig: seams["kills"].append((pgid, sig)))
    return seams


@pytest.fixture
def health_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


class FakeProc:
    def __init__(self, cmd, cwd=None, start_new_session=False, dead=False, dead_code=1, **kw):
        self.cmd = cmd
        self.cwd = cwd
        self.start_new_session = start_new_session
        self.kw = kw
        self.pid = 424242
        self.alive = not dead
        self.returncode = dead_code if dead else None

    def poll(self):
        return None if self.alive else self.returncode

    def wait(self, timeout=None):
        self.alive = False
        self.returncode = 0
        return 0


@pytest.fixture
def fake_popen(monkeypatch):
    launched = []

    def _popen(cmd, cwd=None, **kw):
        proc = FakeProc(cmd, cwd=cwd, **kw)
        launched.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", _popen)
    return launched


# ---------- role_url ----------

def test_role_url_explicit(_injectables):
    cfg = _cfg(8081)
    assert server_ctl.role_url(cfg, "implementer") == "http://127.0.0.1:8081/v1/chat/completions"


def test_role_url_derived_from_managed_port(_injectables):
    cfg = _cfg(9101)
    del cfg["roles"]["implementer"]["url"]
    assert server_ctl.role_url(cfg, "implementer") == "http://127.0.0.1:9101/v1/chat/completions"


def test_role_url_single_model_mode(_injectables):
    cfg = _cfg(9101, single_model=True)
    assert server_ctl.role_url(cfg, "implementer") == cfg["single_model"]["url"]
    assert server_ctl.role_url(cfg, "planner_and_triage") == cfg["single_model"]["url"]


def test_unknown_role_raises(_injectables):
    cfg = _cfg(9101)
    with pytest.raises(ValueError):
        server_ctl.role_url(cfg, "auditor")
    with pytest.raises(ValueError):
        server_ctl.ensure_server(cfg, "auditor")


# ---------- ensure_server ----------

def test_ensure_server_launches_with_config_cmd(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)
    server_ctl.ensure_server(cfg, "implementer")
    assert len(fake_popen) == 1
    proc = fake_popen[0]
    assert proc.cmd == ["bin/basalt", "serve", "--config", ENGINE + "/g32k.json"]
    assert proc.cwd == ENGINE
    assert proc.start_new_session is True
    assert server_ctl.ACTIVE_ROLE == "implementer"
    assert server_ctl.ACTIVE_PROC is proc


def test_ensure_server_reuses_same_role(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)
    server_ctl.ensure_server(cfg, "implementer")
    server_ctl.ensure_server(cfg, "implementer")
    assert len(fake_popen) == 1
    assert _injectables["kills"] == []  # reuse must not stop anything


def test_ensure_server_force_restart(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)
    server_ctl.ensure_server(cfg, "implementer")
    server_ctl.ensure_server(cfg, "implementer", force_restart=True)
    assert len(fake_popen) == 2
    assert (424242, signal.SIGTERM) in _injectables["kills"]


def test_session_recycling(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)  # max_tickets_per_session = 2
    server_ctl.ensure_server(cfg, "implementer")
    server_ctl.note_ticket_completed()
    server_ctl.note_ticket_completed()
    assert server_ctl.TICKETS_SINCE_RESTART == 2
    server_ctl.ensure_server(cfg, "implementer")  # recycled
    assert len(fake_popen) == 2
    assert server_ctl.TICKETS_SINCE_RESTART == 0


def test_role_switch_replaces_server(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)
    server_ctl.ensure_server(cfg, "implementer")
    server_ctl.ensure_server(cfg, "planner_and_triage")
    assert len(fake_popen) == 2
    assert server_ctl.ACTIVE_ROLE == "planner_and_triage"


def test_noop_single_model_mode(fake_popen, _injectables):
    cfg = _cfg(9101, single_model=True)
    server_ctl.ensure_server(cfg, "implementer")
    server_ctl.stop_active_server(cfg)
    assert fake_popen == []
    assert server_ctl.ACTIVE_ROLE is None
    assert _injectables["sleeps"] == []  # true no-op: no settle sleep


def test_noop_role_unmanaged(fake_popen, _injectables):
    cfg = _cfg(9101)
    cfg["roles"]["implementer"]["managed_by_harness"] = False
    server_ctl.ensure_server(cfg, "implementer")
    assert fake_popen == []


def test_noop_backend_unmanaged(fake_popen, _injectables):
    cfg = _cfg(9101)
    cfg["backend"]["managed_by_harness"] = False
    server_ctl.ensure_server(cfg, "planner_and_triage")
    assert fake_popen == []


def test_early_exit_raises_runtime_error(monkeypatch, _injectables):
    def _dead_popen(cmd, cwd=None, **kw):
        return FakeProc(cmd, cwd=cwd, dead=True, dead_code=3)

    monkeypatch.setattr(subprocess, "Popen", _dead_popen)
    cfg = _cfg(9101)
    cfg["backend"]["health_timeout_sec"] = 1
    with pytest.raises(RuntimeError):
        server_ctl.ensure_server(cfg, "implementer")


def test_health_timeout_raises(fake_popen, _injectables):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = _cfg(port)
    cfg["backend"]["health_timeout_sec"] = 0.2
    cfg["backend"]["health_poll_interval_sec"] = 0.01
    with pytest.raises(TimeoutError):
        server_ctl.ensure_server(cfg, "implementer")


# ---------- stop / note ----------

def test_stop_sends_sigterm_and_resets(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)
    server_ctl.ensure_server(cfg, "implementer")
    proc = server_ctl.ACTIVE_PROC
    server_ctl.note_ticket_completed()
    server_ctl.stop_active_server(cfg)
    assert (proc.pid, signal.SIGTERM) in _injectables["kills"]
    assert all(sig != signal.SIGKILL for _, sig in _injectables["kills"])
    assert server_ctl.ACTIVE_PROC is None
    assert server_ctl.ACTIVE_ROLE is None
    assert server_ctl.TICKETS_SINCE_RESTART == 0
    assert server_ctl.SETTLE_SLEEP_SEC in _injectables["sleeps"]


def test_stop_escalates_to_sigkill_on_wait_timeout(health_server, fake_popen, _injectables):
    cfg = _cfg(health_server)
    server_ctl.ensure_server(cfg, "implementer")
    proc = server_ctl.ACTIVE_PROC

    def _stuck_wait(timeout=None):
        raise subprocess.TimeoutExpired(cmd="basalt", timeout=timeout)

    proc.wait = _stuck_wait
    server_ctl.stop_active_server(cfg)
    sigs = [sig for _, sig in _injectables["kills"]]
    assert sigs[0] == signal.SIGTERM
    assert signal.SIGKILL in sigs


def test_stop_without_active_server_is_noop(fake_popen, _injectables):
    cfg = _cfg(9101)
    server_ctl.stop_active_server(cfg)
    assert fake_popen == []
    assert _injectables["kills"] == []
    assert _injectables["sleeps"] == []


def test_note_ticket_completed_counts():
    server_ctl.note_ticket_completed()
    server_ctl.note_ticket_completed()
    server_ctl.note_ticket_completed()
    assert server_ctl.TICKETS_SINCE_RESTART == 3
