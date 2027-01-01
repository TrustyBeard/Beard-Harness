#!/usr/bin/env python3
"""tests/test_security_hardening.py - T75 pre-release hardening suite.

Two-Step TDD (red first). Every test pins one user-approved T75 finding
from the read-only security/concurrency/reliability audit (ARCHITECTURE.md
§25, HARNESS_ARCHITECTURE.md §34):

  A. H-1/M-6  tokenized command gate: harness.validate_executable_cmd +
              the run_cmd shell choke point (shlex tokenization, '<python>
              -m pytest' argv shape, shell-metacharacter + '-c' rejection,
              rc=125 fail-closed) covering verify_cmd/regression_cmd/
              sanity_collect_cmd.
  B. M-1      unique per-write temporaries (tempfile.mkstemp) across every
              atomic writer - a pre-existing fixed-name '.tmp' file is
              never clobbered.
  C. M-2      advisory-locked runtime-overlay read-modify-write: concurrent
              writers never lose updates; the lock releases on inner errors.
  D. M-3      serialized server_ctl lifecycle (RLock decorator): concurrent
              ensure_server calls spawn at most one model server.
  E. M-4      flock duplicate-spawn guard on dashboard.spawn_queue_runner
              (the child holds the lock via pass_fds; self-releasing).
  F. M-5      loopback-only dashboard bind unless dashboard.allow_non_loopback
              opts in + bounded score_project_health file walk.
  G. L-1      10 MB JSON request-body cap -> HTTP 413 on every POST.
  H. L-2      realpath containment in read_log_tail (symlink escape -> 400).

Hermetic: loopback sockets on port 0, monkeypatched seams, tmp_path roots;
no real subprocesses, no real model servers, no real sleeps beyond ~0.2s.
"""
import copy
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import threading

import pytest

import architect_compiler
import config
import dashboard
import harness
import server_ctl
import visual_qa

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------------
# shared fixtures/helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_server_ctl(monkeypatch):
    """server_ctl module globals start clean and are restored afterwards."""
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", None)
    monkeypatch.setattr(server_ctl, "ACTIVE_ROLE", None)
    monkeypatch.setattr(server_ctl, "TICKETS_SINCE_RESTART", 0)


def _managed_cfg(tmp_path):
    return {
        "single_model_mode": False,
        "backend": {
            "managed_by_harness": True, "binary": "llama-server",
            "serve_args": ["--port", "8080"], "engine_dir": str(tmp_path),
            "health_timeout_sec": 1, "health_poll_interval_sec": 0.01,
            "max_tickets_per_session": 12,
        },
        "roles": {"implementer": {
            "managed_by_harness": True,
            "managed": {"port": 8080, "engine_config": "engine.yaml"}}},
    }


class _FakeProc:
    pid = 4242

    def __init__(self, poll_rc=None, wait_exc=None):
        self._poll_rc = poll_rc
        self._wait_exc = wait_exc

    def poll(self):
        return self._poll_rc

    def wait(self, timeout=None):
        if self._wait_exc is not None:
            raise self._wait_exc
        return 0


def _raw_request(port, head):
    """Send raw header bytes (no body), half-close, read the full response."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        sock.sendall(head)
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        sock.close()


@pytest.fixture
def http_server(tmp_path):
    # AR-004: dashboard.port inside an injected configuration must be a
    # real port - the ephemeral bind stays in the explicit port=0 below.
    cfg = {"dashboard": {"host": "127.0.0.1"},
           "state_file": ".harness_state.json"}
    server = dashboard.create_server(cfg, host="127.0.0.1", port=0,
                                     root=tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------------------
# A. H-1/M-6 - tokenized command gate
# ---------------------------------------------------------------------------

def test_validator_accepts_canonical_venv_pytest_cmd():
    assert harness.validate_executable_cmd(
        ".venv/bin/python -m pytest tests/test_x.py -q") is None


def test_validator_accepts_normalized_sys_executable_cmd():
    assert harness.validate_executable_cmd(
        "%s -m pytest tests/ -q" % sys.executable) is None


def test_validator_rejects_every_shell_metacharacter():
    for ch in (";", "|", "&", "$", "`", ">", "<", "\n", "\r"):
        cmd = ".venv/bin/python -m pytest a%sb -q" % ch
        reason = harness.validate_executable_cmd(cmd)
        assert reason and "metacharacter" in reason, ch


def test_validator_rejects_non_pytest_shapes():
    assert harness.validate_executable_cmd("pytest tests/test_x.py -q")
    assert harness.validate_executable_cmd("python -m unittest -v")
    assert harness.validate_executable_cmd(".venv/bin/python -m")


def test_validator_rejects_non_python_interpreter():
    reason = harness.validate_executable_cmd("bash -m pytest x.py -q")
    assert reason and "python executable" in reason


def test_validator_rejects_dash_c_code_execution():
    reason = harness.validate_executable_cmd(
        ".venv/bin/python -m pytest -c evil.ini -q")
    assert reason and "-c" in reason


def test_validator_rejects_unbalanced_quotes():
    reason = harness.validate_executable_cmd(
        ".venv/bin/python -m pytest 'tests -q")
    assert reason and "tokenizable" in reason


def test_validator_rejects_non_string_and_blank():
    for bad in (None, 42, "", "   "):
        assert harness.validate_executable_cmd(bad)


def test_run_cmd_gate_blocks_metacharacter_shell_string(monkeypatch, tmp_path):
    marker = tmp_path / "pwned"

    def _boom(*args, **kwargs):
        marker.write_text("executed")
        raise AssertionError("rejected command must never reach Popen")

    monkeypatch.setattr(harness.subprocess, "Popen", _boom)
    rc, out = harness.run_cmd("echo hi; touch %s" % marker,
                              cwd=str(tmp_path), shell=True)
    assert rc == 125
    assert "security gate" in out
    assert not marker.exists()


def test_run_cmd_gate_allows_valid_pytest_shell_string(monkeypatch):
    seen = {}

    class _Ok:
        returncode = 0

        def communicate(self, timeout=None):
            return ("ok", "")

    def _fake_popen(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Ok()

    monkeypatch.setattr(harness.subprocess, "Popen", _fake_popen)
    rc, out = harness.run_cmd(".venv/bin/python -m pytest tests/ -q",
                              cwd=".", shell=True)
    assert (rc, out) == (0, "ok")
    assert seen["cmd"] == ".venv/bin/python -m pytest tests/ -q"


def test_run_cmd_gate_skips_list_commands(monkeypatch):
    seen = {}

    class _Ok:
        returncode = 0

        def communicate(self, timeout=None):
            return ("", "")

    def _fake_popen(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Ok()

    monkeypatch.setattr(harness.subprocess, "Popen", _fake_popen)
    rc, _ = harness.run_cmd(["git", "status"], cwd=".")
    assert rc == 0
    assert seen["cmd"] == ["git", "status"]


# ---------------------------------------------------------------------------
# B. M-1 - unique per-write temporaries (stale fixed-name .tmp never clobbered)
# ---------------------------------------------------------------------------

def test_harness_atomic_write_leaves_fixed_tmp_untouched(tmp_path):
    target = tmp_path / "f.txt"
    stale = tmp_path / "f.txt.tmp"
    stale.write_text("STALE")
    harness.atomic_write(target, "fresh")
    assert target.read_text() == "fresh"
    assert stale.read_text() == "STALE"


def test_overlay_write_leaves_fixed_tmp_untouched(tmp_path):
    path = tmp_path / ".harness_runtime.json"
    stale = tmp_path / ".harness_runtime.json.tmp"
    stale.write_text("STALE")
    config.write_runtime_overlay(path, {"stop_requested": True})
    assert json.loads(path.read_text()) == {"stop_requested": True}
    assert stale.read_text() == "STALE"


def test_reorder_projects_leaves_fixed_tmp_untouched(monkeypatch, tmp_path):
    queue = tmp_path / "projects_queue.json"
    queue.write_text(json.dumps({"projects": [
        {"name": "a", "path": "/tmp/a", "priority": 1},
        {"name": "b", "path": "/tmp/b", "priority": 2}]}))
    stale = tmp_path / "projects_queue.json.tmp"
    stale.write_text("STALE")
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue))
    result = dashboard.reorder_projects(["b", "a"])
    assert result["ok"] is True
    data = json.loads(queue.read_text())
    assert [p["name"] for p in data["projects"]] == ["b", "a"]
    assert [p["priority"] for p in data["projects"]] == [1, 2]
    assert stale.read_text() == "STALE"


def test_write_merge_state_leaves_fixed_tmp_untouched(tmp_path):
    state = {"merges": [{"id": "m1"}]}
    stale = tmp_path / ".harness_merge_state.json.tmp"
    stale.write_text("STALE")
    dashboard.write_merge_state(state, root=tmp_path)
    assert dashboard.read_merge_state(root=tmp_path)["merges"][0]["id"] == "m1"
    assert stale.read_text() == "STALE"


def test_visual_qa_write_state_leaves_fixed_tmp_untouched(tmp_path):
    stale = tmp_path / (visual_qa.VISUAL_QA_STATE_FILE + ".tmp")
    stale.write_text("STALE")
    visual_qa.write_state({"running": True, "total": 2}, tmp_path)
    back = visual_qa.read_state(tmp_path)
    assert back["running"] is True
    assert stale.read_text() == "STALE"


def test_visual_qa_atomic_write_text_leaves_fixed_tmp_untouched(tmp_path):
    target = tmp_path / "report.md"
    stale = tmp_path / "report.md.tmp"
    stale.write_text("STALE")
    visual_qa._atomic_write_text(target, "fresh")
    assert target.read_text() == "fresh"
    assert stale.read_text() == "STALE"


def test_compiler_atomic_write_text_leaves_fixed_tmp_untouched(tmp_path):
    target = tmp_path / "USER_PROFILE.md"
    stale = tmp_path / "USER_PROFILE.md.tmp"
    stale.write_text("STALE")
    architect_compiler.atomic_write_text(target, "fresh")
    assert target.read_text() == "fresh"
    assert stale.read_text() == "STALE"


def test_compiler_atomic_write_json_leaves_fixed_tmp_untouched(tmp_path):
    target = tmp_path / "tasks.json"
    stale = tmp_path / "tasks.json.tmp"
    stale.write_text("STALE")
    architect_compiler._atomic_write_json(target, {"tickets": []})
    assert json.loads(target.read_text()) == {"tickets": []}
    assert stale.read_text() == "STALE"


# ---------------------------------------------------------------------------
# C. M-2 - advisory-locked overlay read-modify-write
# ---------------------------------------------------------------------------

def test_concurrent_overlay_writers_lose_no_updates(monkeypatch, tmp_path):
    path = tmp_path / ".harness_runtime.json"
    real_load = config.load_runtime_overlay
    barrier = threading.Barrier(4)

    def slow_load(p=None):
        try:
            barrier.wait(timeout=0.3)
        except threading.BrokenBarrierError:
            pass
        return real_load(p)

    monkeypatch.setattr(config, "load_runtime_overlay", slow_load)
    payloads = [
        {"current": {"ticket_id": "T1", "status": "pending"}},
        {"stop_requested": True},
        {"polish_only": True},
        {"expansion": {"enabled": True, "rounds_max": 2}},
    ]
    errors = []

    def writer(i):
        try:
            config.write_runtime_overlay(path, payloads[i])
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,))
               for i in range(len(payloads))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert errors == []
    final = config.load_runtime_overlay(path)
    for key in ("current", "stop_requested", "polish_only", "expansion"):
        assert key in final, key


def test_overlay_write_creates_sibling_lockfile(tmp_path):
    path = tmp_path / ".harness_runtime.json"
    config.write_runtime_overlay(path, {"stop_requested": True})
    assert (tmp_path / ".harness_runtime.json.lock").exists()


def test_overlay_lock_releases_after_inner_failure(monkeypatch, tmp_path):
    path = tmp_path / ".harness_runtime.json"
    real_merge = config._deep_merge
    state = {"boom": False}

    def flaky_merge(base, extra):
        if not state["boom"]:
            state["boom"] = True
            raise RuntimeError("boom")
        return real_merge(base, extra)

    monkeypatch.setattr(config, "_deep_merge", flaky_merge)
    with pytest.raises(RuntimeError):
        config.write_runtime_overlay(path, {"stop_requested": True})
    result = config.write_runtime_overlay(path, {"stop_requested": False})
    assert result["stop_requested"] is False


# ---------------------------------------------------------------------------
# D. M-3 - serialized server_ctl lifecycle
# ---------------------------------------------------------------------------

def test_ensure_server_is_serialized_under_a_lock(monkeypatch, tmp_path,
                                                  clean_server_ctl):
    calls = []
    barrier = threading.Barrier(2)

    def slow_expand(path):
        try:
            barrier.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass
        return path

    monkeypatch.setattr(server_ctl.os.path, "expanduser", slow_expand)

    def fake_popen(cmd, cwd=None, start_new_session=False):
        calls.append(cmd)
        return _FakeProc()

    monkeypatch.setattr(server_ctl.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(server_ctl, "wait_for_health",
                        lambda cfg, role: None)
    monkeypatch.setattr(server_ctl, "_sleep", lambda seconds: None)
    cfg = _managed_cfg(tmp_path)
    threads = [threading.Thread(target=server_ctl.ensure_server,
                                args=(cfg, "implementer"))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert len(calls) == 1


def test_ensure_server_reuses_healthy_resident(monkeypatch, tmp_path,
                                               clean_server_ctl):
    calls = []
    monkeypatch.setattr(server_ctl.subprocess, "Popen",
                        lambda cmd, **kw: calls.append(cmd) or _FakeProc())
    monkeypatch.setattr(server_ctl, "wait_for_health",
                        lambda cfg, role: None)
    monkeypatch.setattr(server_ctl, "_sleep", lambda seconds: None)
    cfg = _managed_cfg(tmp_path)
    server_ctl.ensure_server(cfg, "implementer")
    server_ctl.ensure_server(cfg, "implementer")
    assert len(calls) == 1


def test_ensure_server_noops_for_externally_managed(monkeypatch, tmp_path,
                                                    clean_server_ctl):
    monkeypatch.setattr(server_ctl.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("must not spawn"))
    cfg = _managed_cfg(tmp_path)
    cfg["single_model_mode"] = True
    server_ctl.ensure_server(cfg, "implementer")
    cfg["single_model_mode"] = False
    cfg["backend"]["managed_by_harness"] = False
    server_ctl.ensure_server(cfg, "implementer")


def test_stop_active_server_sigterms_and_resets(monkeypatch, clean_server_ctl):
    killed = []
    monkeypatch.setattr(server_ctl.os, "getpgid", lambda pid: 777)
    monkeypatch.setattr(server_ctl.os, "killpg",
                        lambda pgid, sig: killed.append(sig))
    monkeypatch.setattr(server_ctl, "_sleep", lambda seconds: None)
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _FakeProc())
    monkeypatch.setattr(server_ctl, "ACTIVE_ROLE", "implementer")
    server_ctl.stop_active_server({})
    assert killed == [signal.SIGTERM]
    assert server_ctl.ACTIVE_PROC is None
    assert server_ctl.ACTIVE_ROLE is None
    assert server_ctl.TICKETS_SINCE_RESTART == 0


def test_stop_active_server_escalates_to_sigkill(monkeypatch, clean_server_ctl):
    killed = []
    monkeypatch.setattr(server_ctl.os, "getpgid", lambda pid: 777)
    monkeypatch.setattr(server_ctl.os, "killpg",
                        lambda pgid, sig: killed.append(sig))
    monkeypatch.setattr(server_ctl, "_sleep", lambda seconds: None)
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC",
                        _FakeProc(wait_exc=subprocess.TimeoutExpired("c", 1)))
    monkeypatch.setattr(server_ctl, "ACTIVE_ROLE", "implementer")
    server_ctl.stop_active_server({})
    assert killed == [signal.SIGTERM, signal.SIGKILL]


def test_stop_active_server_tolerates_killpg_oserror(monkeypatch,
                                                     clean_server_ctl):
    def _raise(pgid, sig):
        raise OSError("no such process")

    monkeypatch.setattr(server_ctl.os, "getpgid", lambda pid: 777)
    monkeypatch.setattr(server_ctl.os, "killpg", _raise)
    monkeypatch.setattr(server_ctl, "_sleep", lambda seconds: None)
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC",
                        _FakeProc(wait_exc=subprocess.TimeoutExpired("c", 1)))
    monkeypatch.setattr(server_ctl, "ACTIVE_ROLE", "implementer")
    server_ctl.stop_active_server({})
    assert server_ctl.ACTIVE_PROC is None


def test_stop_active_server_skips_signals_for_exited_proc(monkeypatch,
                                                          clean_server_ctl):
    killed = []
    monkeypatch.setattr(server_ctl.os, "killpg",
                        lambda pgid, sig: killed.append(sig))
    monkeypatch.setattr(server_ctl, "_sleep", lambda seconds: None)
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _FakeProc(poll_rc=1))
    monkeypatch.setattr(server_ctl, "ACTIVE_ROLE", "implementer")
    server_ctl.stop_active_server({})
    assert killed == []
    assert server_ctl.ACTIVE_PROC is None


def test_stop_active_server_noop_when_nothing_resident(monkeypatch,
                                                       clean_server_ctl):
    monkeypatch.setattr(server_ctl, "_sleep",
                        lambda s: pytest.fail("settle sleep must not run"))
    server_ctl.stop_active_server({})


def test_note_ticket_completed_increments_under_lock(clean_server_ctl):
    server_ctl.note_ticket_completed()
    server_ctl.note_ticket_completed()
    server_ctl.note_ticket_completed()
    assert server_ctl.TICKETS_SINCE_RESTART == 3


# ---------------------------------------------------------------------------
# E. M-4 - flock duplicate-spawn guard on spawn_queue_runner
# ---------------------------------------------------------------------------

def test_spawn_queue_runner_refuses_when_a_runner_holds_the_lock(
        monkeypatch, tmp_path):
    lock = tmp_path / ".queue_runner.lock"
    monkeypatch.setattr(dashboard, "_QUEUE_RUNNER_LOCK", lock)
    spawned = []
    monkeypatch.setattr(dashboard.subprocess, "Popen",
                        lambda cmd, **kw: spawned.append((cmd, kw)))
    with open(lock, "a+") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert dashboard.spawn_queue_runner() is False
    assert spawned == []
    assert dashboard.spawn_queue_runner() is True
    assert len(spawned) == 1
    cmd, kwargs = spawned[0]
    assert cmd == [sys.executable, "-m", "queue_runner"]
    assert "pass_fds" in kwargs
    assert lock.read_text() == str(os.getpid())


def test_spawn_queue_runner_returns_false_when_popen_fails(
        monkeypatch, tmp_path):
    lock = tmp_path / ".queue_runner.lock"
    monkeypatch.setattr(dashboard, "_QUEUE_RUNNER_LOCK", lock)

    def _fail(cmd, **kwargs):
        raise OSError("spawn blocked")

    monkeypatch.setattr(dashboard.subprocess, "Popen", _fail)
    assert dashboard.spawn_queue_runner() is False
    monkeypatch.setattr(dashboard.subprocess, "Popen",
                        lambda cmd, **kw: object())
    assert dashboard.spawn_queue_runner() is True


# ---------------------------------------------------------------------------
# F. M-5 - loopback-only bind + bounded health-score walk
# ---------------------------------------------------------------------------

def test_validate_bind_host_accepts_loopback_forms():
    for host in ("127.0.0.1", "localhost", "::1"):
        assert dashboard.validate_bind_host(host) is None


def test_validate_bind_host_rejects_non_loopback_without_optin():
    for host in ("0.0.0.0", "192.168.1.50", "example.com", ""):
        reason = dashboard.validate_bind_host(host)
        assert reason and "allow_non_loopback" in reason, host


def test_validate_bind_host_allows_explicit_optin():
    assert dashboard.validate_bind_host("0.0.0.0",
                                        allow_non_loopback=True) is None


def test_create_server_refuses_non_loopback_bind(tmp_path):
    # AR-004: the ephemeral bind stays in the explicit port=0 argument;
    # dashboard.port inside an injected configuration must be a real port.
    cfg = {"dashboard": {"host": "0.0.0.0"},
           "state_file": ".harness_state.json"}
    with pytest.raises(ValueError) as excinfo:
        dashboard.create_server(cfg, host=None, port=0, root=tmp_path)
    assert "allow_non_loopback" in str(excinfo.value)


def test_create_server_allows_opted_in_non_loopback(tmp_path):
    cfg = {"dashboard": {"host": "0.0.0.0",
                         "allow_non_loopback": True},
           "state_file": ".harness_state.json"}
    server = dashboard.create_server(cfg, host=None, port=0, root=tmp_path)
    try:
        assert server.host == "0.0.0.0"
    finally:
        server.server_close()


def test_create_server_defaults_to_loopback(tmp_path):
    # AR-004: no host in the injected configuration; the ephemeral bind
    # stays in the explicit port=0 argument (dashboard.port must be a
    # real port inside an injected configuration).
    cfg = {"dashboard": {}, "state_file": ".harness_state.json"}
    server = dashboard.create_server(cfg, host=None, port=0, root=tmp_path)
    try:
        assert server.host == "127.0.0.1"
    finally:
        server.server_close()


def test_validate_config_rejects_non_bool_allow_non_loopback():
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["dashboard"]["allow_non_loopback"] = "yes"
    errs = config._validate_config(cfg)
    assert any("allow_non_loopback" in e for e in errs)
    cfg["dashboard"]["allow_non_loopback"] = True
    assert not any("allow_non_loopback" in e
                   for e in config._validate_config(cfg))


def _counting_health_read(monkeypatch, tmp_path, file_count, cap):
    for i in range(file_count):
        (tmp_path / ("mod_%d.py" % i)).write_text("x = %d\n" % i)
    monkeypatch.setattr(harness, "_HEALTH_MAX_FILES", cap)
    real_read = harness._health_read
    reads = []

    def counting_read(path):
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(harness, "_health_read", counting_read)
    return reads


def test_health_score_walk_stops_at_the_file_cap(monkeypatch, tmp_path):
    reads = _counting_health_read(monkeypatch, tmp_path, 10, 3)
    result = harness.score_project_health(str(tmp_path))
    assert result["ok"] is True
    assert len(reads) < 20


def test_health_score_under_cap_scans_every_file(monkeypatch, tmp_path):
    reads = _counting_health_read(monkeypatch, tmp_path, 4, 100)
    result = harness.score_project_health(str(tmp_path))
    assert result["ok"] is True
    assert len(reads) >= 8


# ---------------------------------------------------------------------------
# G. L-1 - 10 MB JSON request-body cap -> HTTP 413
# ---------------------------------------------------------------------------

def test_post_over_body_cap_returns_413(http_server, monkeypatch):
    monkeypatch.setattr(dashboard, "_MAX_JSON_BODY_BYTES", 16)
    _, port = http_server
    head = (b"POST /api/queue/reorder HTTP/1.0\r\nHost: x\r\n"
            b"Content-Length: 99\r\n\r\n")
    response = _raw_request(port, head)
    status_line = response.split(b"\r\n")[0]
    assert b"413" in status_line
    assert b"request body too large" in response


def test_post_under_cap_still_routes_normally(http_server):
    _, port = http_server
    head = (b"POST /api/queue/reorder HTTP/1.0\r\nHost: x\r\n"
            b"Content-Length: 2\r\n\r\n{}")
    response = _raw_request(port, head)
    status_line = response.split(b"\r\n")[0]
    assert b"400" in status_line
    assert b"413" not in status_line


def test_post_non_numeric_content_length_falls_through(http_server):
    _, port = http_server
    head = (b"POST /api/queue/reorder HTTP/1.0\r\nHost: x\r\n"
            b"Content-Length: abc\r\n\r\n")
    response = _raw_request(port, head)
    status_line = response.split(b"\r\n")[0]
    assert b"400" in status_line


# ---------------------------------------------------------------------------
# H. L-2 - realpath containment in read_log_tail
# ---------------------------------------------------------------------------

def test_read_log_tail_refuses_symlink_escape(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.log"
    outside.write_text("secret\n")
    os.symlink(outside, root / "run.log")
    status, payload = dashboard.read_log_tail(str(root), "run.log")
    assert status == 400
    assert payload["status"] == 400


def test_read_log_tail_reads_plain_logs(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "run.log").write_text("a\nb\nc\n")
    status, payload = dashboard.read_log_tail(str(root), "run.log", lines=2)
    assert status == 200
    assert payload["lines"] == ["b", "c"]


def test_read_log_tail_rejects_traversal_names(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    for bad in ("../escape.log", "sub/x.log", ".hidden", "back\\slash.log"):
        status, _ = dashboard.read_log_tail(str(root), bad)
        assert status == 400, bad


# ---------------------------------------------------------------------------
# Pins - repo hygiene & documentation for the T75 hardening
# ---------------------------------------------------------------------------

def test_gitignore_covers_t75_runtime_artifacts():
    with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
        content = fh.read()
    assert ".queue_runner.lock" in content
    assert ".harness_runtime.json.lock" in content


def test_docs_record_the_security_hardening():
    with open(os.path.join(ROOT, "ARCHITECTURE.md"), encoding="utf-8") as fh:
        arch = fh.read()
    assert "## 25." in arch
    with open(os.path.join(ROOT, "HARNESS_ARCHITECTURE.md"),
              encoding="utf-8") as fh:
        harness_doc = fh.read()
    assert "## 34." in harness_doc