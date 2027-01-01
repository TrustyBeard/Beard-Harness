# SPDX-License-Identifier: Apache-2.0
"""AR-004: dashboard configuration resolution, classification, fallback.

Regression/integration evidence for the restricted-operation contract:

* one authoritative resolution path - ``config.load_config`` stays the
  validity authority and the dashboard only classifies its outcome,
* missing/malformed/unreadable/invalid configuration is never
  represented as successfully resolved configuration,
* configuration-required operations fail with actionable diagnostics and
  their dependent side effects do not execute (invocation recording),
* independent operations keep working and demonstrably never consume
  configuration,
* the recovery binding stays explicitly distinguishable from a
  configured binding, and unsafe startup is refused with a diagnostic,
* deterioration and recovery of configuration validity are both
  recognized without restart (the startup-bound socket binding excepted),
* legitimate initialization and authorized optional defaults remain
  functional.

Per owner decision O-8 the UI tests are static wiring pins plus live API
evidence; they are not presented as proof of actual DOM behavior (manual
browser acceptance remains with the owner). All configuration fixtures
are isolated (tmp files, server-scoped sources, explicit injected cfgs);
no process-wide configuration state exists and the machine-local
``harness_config.json`` is never read (T100A precedent). Regression
tests below are expected RED against the pre-correction implementation
for the documented behavioral reasons; preservation/verification tests
pin behavior that already holds and are labeled as such.
"""
import copy
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import visual_qa


# --- helpers -----------------------------------------------------------------

def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _seeded_config(port=None, planner_model=None, planner_temperature=None):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    if port is not None:
        cfg["dashboard"]["port"] = port
    if planner_model is not None:
        cfg["roles"]["planner_and_triage"]["model"] = planner_model
    if planner_temperature is not None:
        cfg["roles"]["planner_and_triage"]["temperature"] = planner_temperature
    return cfg


def _write_config(path, data):
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data), encoding="utf-8")


def _request(method, url, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _fake_gpu_runner(cmd, timeout=None):
    return (0, "42, 1024, 8192")


def _start(srv):
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return thread


def _stop(srv, thread):
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _record_no_side_effects(monkeypatch):
    """Record (and never perform) every dependent side effect of a
    configuration-required dashboard operation."""
    calls = {"chat": [], "ensure_server": []}
    monkeypatch.setattr(dashboard, "thermal_guard",
                        lambda cfg: None, raising=False)
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw:
                        calls["ensure_server"].append(role))
    monkeypatch.setattr(dashboard, "chat_completion",
                        lambda *a, **k: calls["chat"].append((a, k)) or "ok")
    return calls


def _record_terminal_calls(monkeypatch):
    """Record terminal handoff calls (chat url/model, ensure_server cfg/role)
    and never perform network, model-server or subprocess side effects."""
    calls = {"chat": [], "ensure_server": []}
    monkeypatch.setattr(dashboard, "thermal_guard",
                        lambda cfg: None, raising=False)
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw:
                        calls["ensure_server"].append((cfg, role)))
    monkeypatch.setattr(dashboard, "chat_completion",
                        lambda url, model, messages, *a, **k:
                        calls["chat"].append((url, model)) or "ok")
    return calls


@pytest.fixture(autouse=True)
def hermetic_active_path_attr():
    """Keep red-first runs hermetic against the pre-correction implementation:
    if a process-wide ``_ACTIVE_CONFIG_PATH`` attribute exists, save and
    restore it so one test's server creation cannot leak into the next.
    After the correction removes the attribute this fixture is a no-op and
    never creates it (the structural guard test depends on that)."""
    had = hasattr(dashboard, "_ACTIVE_CONFIG_PATH")
    old = getattr(dashboard, "_ACTIVE_CONFIG_PATH", None)
    yield
    if had or hasattr(dashboard, "_ACTIVE_CONFIG_PATH"):
        dashboard._ACTIVE_CONFIG_PATH = old


@pytest.fixture()
def restricted_server(tmp_path):
    """A live file-based dashboard started on a malformed config file."""
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    srv = dashboard.create_server("127.0.0.1", 0, root=str(tmp_path),
                                  config_path=str(bad),
                                  gpu_runner=_fake_gpu_runner)
    thread = _start(srv)
    try:
        yield srv, "http://127.0.0.1:%d" % srv.server_address[1], bad
    finally:
        _stop(srv, thread)


@pytest.fixture()
def configured_server(tmp_path):
    """A live file-based dashboard on a valid seeded config (free port)."""
    port = _free_port()
    cfg_path = tmp_path / "harness_config.json"
    _write_config(cfg_path, _seeded_config(port=port))
    (tmp_path / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    srv = dashboard.create_server(root=str(tmp_path), config_path=str(cfg_path),
                                  gpu_runner=_fake_gpu_runner)
    thread = _start(srv)
    try:
        yield srv, "http://127.0.0.1:%d" % srv.server_address[1], cfg_path, port
    finally:
        _stop(srv, thread)


# --- classification (resolver level) ------------------------------------------

def test_missing_config_classified_with_remedy(tmp_path):
    missing = tmp_path / "absent.json"
    state = dashboard._resolve_config_state(str(missing))
    assert state.status == dashboard.CONFIG_MISSING
    assert state.cfg is None
    assert "absent.json" in state.error
    assert "setup.sh" in state.error


def test_malformed_config_classified(tmp_path):
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    state = dashboard._resolve_config_state(str(bad))
    assert state.status == dashboard.CONFIG_MALFORMED
    assert state.cfg is None
    assert "JSON" in state.error


def test_unreadable_directory_config_classified(tmp_path):
    directory = tmp_path / "config_dir"
    directory.mkdir()
    state = dashboard._resolve_config_state(str(directory))
    assert state.status == dashboard.CONFIG_UNREADABLE
    assert state.cfg is None


def test_unreadable_permission_classified_deterministic(tmp_path, monkeypatch):
    # Deterministic for any account (root included): no chmod and no
    # permission semantics of the pytest user. The loader contract raises
    # PermissionError for unreadable files; classification must map it.
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config())

    def _denied(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(config, "load_config", _denied)
    state = dashboard._resolve_config_state(str(cfg_file))
    assert state.status == dashboard.CONFIG_UNREADABLE
    assert state.cfg is None
    assert "permission" in state.error


def test_invalid_config_classified_with_validator_message(tmp_path):
    bad = tmp_path / "harness_config.json"
    _write_config(bad, {"dashboard": {"host": "127.0.0.1", "port": 99999}})
    state = dashboard._resolve_config_state(str(bad))
    assert state.status == dashboard.CONFIG_INVALID
    assert state.cfg is None
    assert "dashboard.port" in state.error


def test_unexpected_failure_is_not_a_validation_failure(tmp_path, monkeypatch):
    # Refinement 7: only the loader's actual contract (its ValueError
    # channel) is an authoritative validation failure; anything else is
    # classified as unexpected, never as "invalid".
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config())

    def _boom(path):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(config, "load_config", _boom)
    state = dashboard._resolve_config_state(str(cfg_file))
    assert state.status == dashboard.CONFIG_ERROR
    assert state.cfg is None
    assert "RuntimeError" in state.error


def test_valid_config_resolves_ok(tmp_path):
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config())
    state = dashboard._resolve_config_state(str(cfg_file))
    assert state.status == dashboard.CONFIG_OK
    assert state.ok
    assert isinstance(state.cfg, dict)
    assert state.error is None


def test_minimal_config_merges_authorized_defaults(tmp_path):
    # Legitimate initialization: an empty object is valid; load_config
    # merges the documented defaults, so optional keys never need to be
    # hand-authored.
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, {})
    state = dashboard._resolve_config_state(str(cfg_file))
    assert state.status == dashboard.CONFIG_OK
    assert state.cfg["roles"]["planner_and_triage"]["model"]
    assert (state.cfg["dashboard"]["port"]
            == config.DEFAULT_CONFIG["dashboard"]["port"])


# --- required seams block with actionable failure + nonexecution --------------

def test_chat_send_missing_config_actionable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # hermetic: no config file in the CWD
    calls = _record_no_side_effects(monkeypatch)
    with pytest.raises(dashboard.ConfigError) as excinfo:
        dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert excinfo.value.status == dashboard.CONFIG_MISSING
    assert "setup.sh" in str(excinfo.value)
    assert calls["chat"] == []
    assert calls["ensure_server"] == []


def test_chat_send_missing_config_message_is_actionable(tmp_path, monkeypatch):
    # Behavioral red-first variant: the old concealment raised
    # "unknown or invalid role" blaming the role instead of the config.
    monkeypatch.chdir(tmp_path)
    _record_no_side_effects(monkeypatch)
    try:
        dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    except Exception as exc:
        assert "harness config" in str(exc)
        assert "setup.sh" in str(exc)
    else:
        pytest.fail("missing configuration must not resolve silently")


def test_compile_missing_config_blocks_before_compiler(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    compiled = []
    monkeypatch.setattr(ac, "compile_project_continuation",
                        lambda *a, **k: compiled.append(a) or {"ok": True})
    monkeypatch.setattr(ac, "default_run_cmd", lambda *a, **k: (0, ""))
    _record_no_side_effects(monkeypatch)
    with pytest.raises(dashboard.ConfigError):
        dashboard.architect_compile({"transcript": "idea",
                                     "target_path": str(tmp_path)})
    assert compiled == []


def test_adopt_missing_config_blocks_before_compiler(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    adopted = []
    monkeypatch.setattr(ac, "adopt_existing_project",
                        lambda t, c, run_cmd=None:
                        adopted.append(t) or {"ok": True})
    monkeypatch.setattr(ac, "default_run_cmd", lambda *a, **k: (0, ""))
    _record_no_side_effects(monkeypatch)
    with pytest.raises(dashboard.ConfigError):
        dashboard.architect_adopt({"target_path": str(tmp_path)})
    assert adopted == []


def test_expand_scope_missing_config_blocks_before_compiler(tmp_path, monkeypatch):
    # Contrast with the retired concealment expectation in
    # test_v36_coverage_gaps: a configuration failure blocks the
    # operation instead of continuing on silent defaults.
    monkeypatch.chdir(tmp_path)
    expanded = []
    monkeypatch.setattr(ac, "expand_architecture_scope",
                        lambda target, ideas, chat, run_cmd=None, **kw:
                        expanded.append(target) or {"ok": True})
    monkeypatch.setattr(ac, "default_run_cmd", lambda *a, **k: (0, ""))
    _record_no_side_effects(monkeypatch)
    with pytest.raises(dashboard.ConfigError):
        dashboard.architect_expand_scope({"target_path": str(tmp_path),
                                          "ideas": "x"})
    assert expanded == []


def test_visual_qa_start_invalid_config_returns_actionable_failure(
        tmp_path, monkeypatch):
    # O-4: invalid required configuration prevents dependent Visual QA
    # execution - no degraded or role-less walkthrough starts. Direct
    # calls keep the actionable-dict contract (the HTTP route contract
    # is the unified 502, pinned separately below).
    monkeypatch.chdir(tmp_path)
    bad = tmp_path / "harness_config.json"
    _write_config(bad, {"dashboard": {"host": "127.0.0.1", "port": 99999}})
    walked = []
    monkeypatch.setattr(visual_qa, "run_visual_qa",
                        lambda **kw: walked.append(kw) or {"ok": True})
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: walked.append(("server", role)))
    out = dashboard.visual_qa_start({}, root=str(tmp_path))
    assert out["ok"] is False
    assert out["started"] is False
    assert out["config_status"] == dashboard.CONFIG_INVALID
    assert "dashboard.port" in out["error"]
    assert walked == []
    assert dashboard._VQA_RUNNING is False


def test_chat_http_502_names_the_configuration_problem(restricted_server,
                                                       monkeypatch):
    srv, base_url, bad = restricted_server
    calls = _record_no_side_effects(monkeypatch)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}]})
    # Exact endpoint contract: the unified configuration-failure 502 body.
    assert status == 502
    assert "harness config" in body["error"]
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert set(body.keys()) == {"error", "config_status", "status"}
    assert calls["chat"] == []
    assert calls["ensure_server"] == []


# --- API representation (O-7) and independent data ----------------------------

def test_api_state_reports_config_error_and_preserves_independent_data(
        restricted_server, tmp_path):
    srv, base_url, bad = restricted_server
    (tmp_path / "tasks.json").write_text(json.dumps(
        {"tickets": [{"id": "T1", "title": "seed"}]}), encoding="utf-8")
    status, body = _request("GET", base_url + "/api/state")
    assert status == 200
    assert body["config"] is None
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert "harness config" in body["config_error"]
    # Independent monitoring data survives the configuration failure.
    assert body["tasks"][0]["id"] == "T1"
    assert isinstance(body["progress"], float)
    assert body["gpu"]["available"] is True
    assert body["gpu"]["temperature_c"] == 42


def test_api_roles_blocks_on_invalid_config(restricted_server):
    srv, base_url, bad = restricted_server
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 502
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert "harness config" in body["error"]


def test_api_roles_serves_catalog_with_valid_config(configured_server):
    srv, base_url, cfg_path, port = configured_server
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 200
    planner = [r for r in body["roles"]
               if r["role"] == "planner_and_triage"]
    assert planner and planner[0]["model"]


def test_build_state_invalid_config_is_null_not_defaults(tmp_path):
    bad = tmp_path / "harness_config.json"
    _write_config(bad, {"dashboard": {"host": "127.0.0.1", "port": 99999}})
    (tmp_path / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    data = dashboard.build_state(root=str(tmp_path), config_path=str(bad),
                                 gpu_runner=_fake_gpu_runner)
    assert data["config"] is None
    assert data["config_status"] == dashboard.CONFIG_INVALID
    assert "dashboard.port" in data["config_error"]


def test_build_state_missing_config_still_serves_tasks(tmp_path):
    (tmp_path / "tasks.json").write_text(json.dumps(
        {"tickets": [{"id": "T2", "title": "x"}]}), encoding="utf-8")
    data = dashboard.build_state(root=str(tmp_path),
                                 config_path=str(tmp_path / "absent.json"),
                                 gpu_runner=_fake_gpu_runner)
    assert data["config"] is None
    assert data["config_status"] == dashboard.CONFIG_MISSING
    assert data["tasks"][0]["id"] == "T2"


def test_build_state_valid_config_reported(tmp_path):
    port = _free_port()
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config(port=port))
    data = dashboard.build_state(root=str(tmp_path), config_path=str(cfg_file),
                                 gpu_runner=_fake_gpu_runner)
    assert data["config"]["dashboard"]["port"] == port
    assert data["config_status"] == dashboard.CONFIG_OK
    assert data["config_error"] is None


def test_build_state_injected_cfg_contract_preserved(tmp_path):
    cfg = {"dashboard": {"host": "127.0.0.1", "port": 0},
           "state_file": ".harness_state.json"}
    data = dashboard.build_state(cfg=cfg, root=str(tmp_path),
                                 gpu_runner=_fake_gpu_runner)
    assert data["config"] == cfg
    assert data["config_status"] == dashboard.CONFIG_OK
    assert data["config_error"] is None


# --- binding: recovery vs configured vs refused -------------------------------

def test_restricted_binding_is_documented_defaults_and_labeled(
        tmp_path, monkeypatch):
    port = _free_port()
    monkeypatch.setattr(dashboard, "DEFAULT_PORT", port)
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    srv = dashboard.create_server(root=str(tmp_path), config_path=str(bad))
    try:
        # Recovery binding: the documented loopback constants, never
        # values from the invalid file; explicitly labeled restricted.
        assert srv.host == dashboard.DEFAULT_HOST
        assert srv.port == port
        assert srv.config is None
        assert srv.config_state.status == dashboard.CONFIG_MALFORMED
    finally:
        srv.server_close()


def test_configured_binding_uses_config_values(tmp_path):
    port = _free_port()
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config(port=port))
    srv = dashboard.create_server(root=str(tmp_path), config_path=str(cfg_file))
    try:
        assert srv.host == "127.0.0.1"
        assert srv.port == port
        assert isinstance(srv.config, dict)
        assert srv.config_state.status == dashboard.CONFIG_OK
        assert srv.config_source_path == str(cfg_file)
    finally:
        srv.server_close()


def test_explicit_override_precedes_recovery_binding(tmp_path):
    port = _free_port()
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    srv = dashboard.create_server(host="127.0.0.1", port=port,
                                  root=str(tmp_path), config_path=str(bad))
    try:
        assert srv.port == port
        assert srv.config is None  # the override does not launder the failure
        assert srv.config_state.status == dashboard.CONFIG_MALFORMED
    finally:
        srv.server_close()


def test_non_loopback_binding_still_refused(tmp_path):
    # Safeguard preservation (refinement 5): the loopback-only gate still
    # applies to recovery-mode and explicit overrides alike.
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    with pytest.raises(ValueError):
        dashboard.create_server(host="0.0.0.0", port=0, root=str(tmp_path),
                                config_path=str(bad))
    cfg_file = tmp_path / "valid.json"
    _write_config(cfg_file, _seeded_config())
    with pytest.raises(ValueError):
        dashboard.create_server(host="0.0.0.0", port=0, root=str(tmp_path),
                                config_path=str(cfg_file))


def test_startup_refusal_occupied_recovery_port(tmp_path, monkeypatch,
                                                capsys):
    occupied = _free_port()
    sock = socket.socket()
    sock.bind(("127.0.0.1", occupied))
    try:
        monkeypatch.setattr(dashboard, "DEFAULT_PORT", occupied)
        bad = tmp_path / "harness_config.json"
        _write_config(bad, "{not json")
        rc = dashboard.main(["--config", str(bad)])
        assert rc == 1
        assert "startup refused" in capsys.readouterr().err
    finally:
        sock.close()


def test_startup_refusal_occupied_configured_port(tmp_path, capsys):
    occupied = _free_port()
    sock = socket.socket()
    sock.bind(("127.0.0.1", occupied))
    try:
        cfg_file = tmp_path / "harness_config.json"
        _write_config(cfg_file, _seeded_config(port=occupied))
        rc = dashboard.main(["--config", str(cfg_file)])
        assert rc == 1
        assert "startup refused" in capsys.readouterr().err
    finally:
        sock.close()


# --- lifecycle: deterioration and recovery without restart (O-5) -------------

def test_deterioration_and_recovery_recognized_without_restart(
        configured_server):
    srv, base_url, cfg_path, port = configured_server
    # Startup: valid.
    status, body = _request("GET", base_url + "/api/state")
    assert status == 200
    assert body["config_status"] == dashboard.CONFIG_OK
    # Deterioration: the file becomes invalid after successful startup;
    # the Monitor must not keep reporting stale validity.
    _write_config(cfg_path, "{now broken")
    status, body = _request("GET", base_url + "/api/state")
    assert body["config"] is None
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert "harness config" in body["config_error"]
    status, _body = _request("GET", base_url + "/api/roles")
    assert status == 502
    # The startup-bound socket binding is untouched by either transition.
    assert srv.port == port
    assert srv.host == "127.0.0.1"
    # Recovery: the corrected file is recognized without a restart.
    _write_config(cfg_path, _seeded_config(port=port))
    status, body = _request("GET", base_url + "/api/state")
    assert body["config_status"] == dashboard.CONFIG_OK
    assert body["config"]["dashboard"]["port"] == port
    status, _body = _request("GET", base_url + "/api/roles")
    assert status == 200


# --- independent state-modifying operations (refinement 4) --------------------

def test_queue_reorder_never_consumes_configuration(restricted_server,
                                                    tmp_path, monkeypatch):
    srv, base_url, bad = restricted_server
    queue_file = tmp_path / "projects_queue.json"
    queue_file.write_text(json.dumps({"projects": [
        {"name": "p1", "path": str(tmp_path / "p1"), "tasks": "tasks.json",
         "priority": 1, "allow_expansion": False, "config_overrides": {}},
        {"name": "p2", "path": str(tmp_path / "p2"), "tasks": "tasks.json",
         "priority": 2, "allow_expansion": False, "config_overrides": {}}]}),
        encoding="utf-8")
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))

    def _no_config_read(*a, **k):
        raise AssertionError("independent operation consumed configuration")

    monkeypatch.setattr(dashboard, "_resolve_config_state", _no_config_read,
                        raising=False)
    monkeypatch.setattr(dashboard, "_require_config", _no_config_read,
                        raising=False)
    status, body = _request("POST", base_url + "/api/queue/reorder",
                            {"order": ["p2", "p1"]})
    assert status == 200
    assert body["ok"] is True
    assert body["order"] == ["p2", "p1"]


def test_schedule_overlay_write_never_consumes_configuration(
        restricted_server, tmp_path, monkeypatch):
    srv, base_url, bad = restricted_server

    def _no_config_read(*a, **k):
        raise AssertionError("independent operation consumed configuration")

    monkeypatch.setattr(dashboard, "_resolve_config_state", _no_config_read,
                        raising=False)
    monkeypatch.setattr(dashboard, "_require_config", _no_config_read,
                        raising=False)
    status, body = _request("POST", base_url + "/api/schedule",
                            {"cutoff": "09:00"})
    assert status == 200
    assert body["ok"] is True
    overlay = json.loads((tmp_path / config.RUNTIME_FILE).read_text(
        encoding="utf-8"))
    assert overlay["schedule"]["cutoff"] == "09:00"


# --- server-scoped source pinning (correction safeguard) ----------------------

def test_create_server_pins_absolute_source_and_no_global_exists(tmp_path):
    # Preservation half: an explicit absolute config_path is pinned on the
    # server object. Structural-guard half (NOT behavioral red-first
    # evidence): the process-wide mutable path must not exist.
    custom = tmp_path / "custom_config.json"
    _write_config(custom, "{not json")
    srv = dashboard.create_server(host="127.0.0.1", port=0, root=str(tmp_path),
                                  config_path=str(custom))
    try:
        assert Path(srv.config_source_path).is_absolute()
        assert str(Path(srv.config_source_path).resolve()) == \
            str(Path(str(custom)).resolve())
        assert not hasattr(dashboard, "_ACTIVE_CONFIG_PATH")
    finally:
        srv.server_close()


# --- positive: the real configuration handoff ---------------------------------

def test_valid_config_reaches_the_chat_consumer(tmp_path, monkeypatch):
    # Real handoff evidence: seeded config -> real load_config -> real
    # resolve_endpoint -> recorded terminal chat call. Only the network
    # seam and the guard/server seams are doubled. Isolation: the CWD
    # holds the seeded file (no process-wide state is involved).
    port = _free_port()
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config(
        port=port, planner_model="seeded-planner-model",
        planner_temperature=0.123))
    recorded = {}
    monkeypatch.setattr(dashboard, "thermal_guard",
                        lambda cfg: None, raising=False)
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: None)

    def fake_chat(url, model, messages, temperature=None, timeout=None, **kw):
        recorded.update(url=url, model=model, temperature=temperature,
                        timeout=timeout)
        return "ok"

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert recorded["model"] == "seeded-planner-model"
    assert recorded["temperature"] == 0.123
    assert recorded["url"].endswith("/v1/chat/completions")


# --- AR-004 correction: server-scoped configuration ownership -----------------
#
# Regression tests are expected RED against the pre-correction implementation
# for the documented behavioral reasons (cross-server contamination through
# the process-wide active path, silent non-propagation, aliasing of injected
# configuration, hidden CWD authority, misleading startup diagnostics).
# Preservation/verification tests pin behavior that already holds; they are
# labeled as such and are expected GREEN in both the red-first and the
# corrected runs.


def _chat_payload():
    return {"messages": [{"role": "user", "content": "hi"}]}


def test_two_valid_servers_http_operations_isolated(tmp_path, monkeypatch):
    # Regression: under the pre-fix process-wide active path the last
    # created server hijacked the earlier server's operations.
    monkeypatch.chdir(tmp_path)
    root_a = tmp_path / "root_a"
    root_b = tmp_path / "root_b"
    root_a.mkdir()
    root_b.mkdir()
    cfg_a = root_a / "harness_config.json"
    cfg_b = root_b / "harness_config.json"
    _write_config(cfg_a, _seeded_config(planner_model="model-A"))
    _write_config(cfg_b, _seeded_config(planner_model="model-B"))
    for root in (root_a, root_b):
        (root / "tasks.json").write_text(
            json.dumps({"tickets": []}), encoding="utf-8")
    srv_a = dashboard.create_server(host="127.0.0.1", port=0, root=str(root_a),
                                    config_path=str(cfg_a),
                                    gpu_runner=_fake_gpu_runner)
    srv_b = dashboard.create_server(host="127.0.0.1", port=0, root=str(root_b),
                                    config_path=str(cfg_b),
                                    gpu_runner=_fake_gpu_runner)
    calls = _record_terminal_calls(monkeypatch)
    th_a = _start(srv_a)
    th_b = _start(srv_b)
    try:
        url_a = "http://127.0.0.1:%d" % srv_a.server_address[1]
        url_b = "http://127.0.0.1:%d" % srv_b.server_address[1]
        status, _body = _request("POST", url_a + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "model-A"
        status, _body = _request("POST", url_b + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "model-B"
    finally:
        _stop(srv_a, th_a)
        _stop(srv_b, th_b)


def test_explicit_path_server_then_default_path_server(tmp_path, monkeypatch):
    # Regression: the default-path server must own its startup-CWD source;
    # it must never inherit whatever path the process-wide state last
    # recorded for another server.
    home = tmp_path / "home"
    home.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    _write_config(home / "harness_config.json",
                  _seeded_config(planner_model="default-model"))
    explicit = tmp_path / "explicit.json"
    _write_config(explicit, _seeded_config(planner_model="explicit-model"))
    (home / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    monkeypatch.chdir(home)
    srv_explicit = dashboard.create_server(
        host="127.0.0.1", port=0, root=str(home), config_path=str(explicit),
        gpu_runner=_fake_gpu_runner)
    srv_default = dashboard.create_server(
        host="127.0.0.1", port=0, root=str(home), gpu_runner=_fake_gpu_runner)
    monkeypatch.chdir(other)  # CWD moves after startup; sources must not
    calls = _record_terminal_calls(monkeypatch)
    th_e = _start(srv_explicit)
    th_d = _start(srv_default)
    try:
        url_e = "http://127.0.0.1:%d" % srv_explicit.server_address[1]
        url_d = "http://127.0.0.1:%d" % srv_default.server_address[1]
        status, _body = _request("POST", url_e + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "explicit-model"
        status, _body = _request("POST", url_d + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "default-model"
    finally:
        _stop(srv_explicit, th_e)
        _stop(srv_default, th_d)


def test_failed_creation_does_not_affect_existing_server(tmp_path, monkeypatch):
    # Regression: a failed create_server attempt must not touch any
    # configuration state of an already-running server. The pre-fix
    # implementation recorded the failed attempt's path process-wide
    # before raising, poisoning the existing server.
    home = tmp_path / "home"
    home.mkdir()
    _write_config(home / "harness_config.json",
                  _seeded_config(planner_model="survivor-model"))
    (home / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    poison = tmp_path / "poison.json"
    _write_config(poison, _seeded_config(planner_model="poison-model"))
    monkeypatch.chdir(home)
    srv = dashboard.create_server(host="127.0.0.1", port=0, root=str(home),
                                  gpu_runner=_fake_gpu_runner)
    th = _start(srv)
    calls = _record_terminal_calls(monkeypatch)
    occupied = _free_port()
    sock = socket.socket()
    sock.bind(("127.0.0.1", occupied))
    try:
        # Refusal 1: non-loopback host with a valid poison file.
        with pytest.raises(ValueError):
            dashboard.create_server(host="0.0.0.0", port=0, root=str(home),
                                    config_path=str(poison))
        # Refusal 2: occupied port.
        with pytest.raises(OSError):
            dashboard.create_server(host="127.0.0.1", port=occupied,
                                    root=str(home), config_path=str(poison),
                                    gpu_runner=_fake_gpu_runner)
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv.server_address[1], _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "survivor-model"
    finally:
        sock.close()
        _stop(srv, th)


def test_valid_then_malformed_pair_http(tmp_path, monkeypatch):
    # Regression (scenario order 1): the valid server created first must
    # keep serving its own valid configuration after a malformed server
    # is created. Pre-fix: the malformed path became the process-wide
    # active path and blocked the valid server's operations.
    valid_root = tmp_path / "valid_root"
    bad_root = tmp_path / "bad_root"
    valid_root.mkdir()
    bad_root.mkdir()
    cfg_file = valid_root / "harness_config.json"
    _write_config(cfg_file, _seeded_config(planner_model="valid-model"))
    bad_file = bad_root / "harness_config.json"
    _write_config(bad_file, "{not json")
    monkeypatch.chdir(tmp_path)
    srv_valid = dashboard.create_server(host="127.0.0.1", port=0,
                                        root=str(valid_root),
                                        config_path=str(cfg_file),
                                        gpu_runner=_fake_gpu_runner)
    srv_bad = dashboard.create_server(host="127.0.0.1", port=0,
                                      root=str(bad_root),
                                      config_path=str(bad_file),
                                      gpu_runner=_fake_gpu_runner)
    calls = _record_terminal_calls(monkeypatch)
    th_v = _start(srv_valid)
    th_b = _start(srv_bad)
    try:
        url_v = "http://127.0.0.1:%d" % srv_valid.server_address[1]
        url_b = "http://127.0.0.1:%d" % srv_bad.server_address[1]
        status, _body = _request("POST", url_v + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "valid-model"
        status, body = _request("POST", url_b + "/api/architect/chat",
                                _chat_payload())
        assert status == 502
        assert body["config_status"] == dashboard.CONFIG_MALFORMED
    finally:
        _stop(srv_valid, th_v)
        _stop(srv_bad, th_b)


def test_malformed_then_valid_pair_http(tmp_path, monkeypatch):
    # Regression (scenario order 2): the restricted server stays
    # restricted even after a valid server is created. Pre-fix: the
    # valid path silently replaced the malformed one and the restricted
    # server's operations succeeded with the wrong configuration.
    bad_root = tmp_path / "bad_root"
    valid_root = tmp_path / "valid_root"
    bad_root.mkdir()
    valid_root.mkdir()
    bad_file = bad_root / "harness_config.json"
    _write_config(bad_file, "{not json")
    cfg_file = valid_root / "harness_config.json"
    _write_config(cfg_file, _seeded_config(planner_model="valid-model"))
    monkeypatch.chdir(tmp_path)
    srv_bad = dashboard.create_server(host="127.0.0.1", port=0,
                                      root=str(bad_root),
                                      config_path=str(bad_file),
                                      gpu_runner=_fake_gpu_runner)
    srv_valid = dashboard.create_server(host="127.0.0.1", port=0,
                                        root=str(valid_root),
                                        config_path=str(cfg_file),
                                        gpu_runner=_fake_gpu_runner)
    calls = _record_terminal_calls(monkeypatch)
    th_b = _start(srv_bad)
    th_v = _start(srv_valid)
    try:
        url_b = "http://127.0.0.1:%d" % srv_bad.server_address[1]
        url_v = "http://127.0.0.1:%d" % srv_valid.server_address[1]
        status, body = _request("POST", url_b + "/api/architect/chat",
                                _chat_payload())
        assert status == 502
        assert body["config_status"] == dashboard.CONFIG_MALFORMED
        assert calls["chat"] == []
        status, _body = _request("POST", url_v + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "valid-model"
    finally:
        _stop(srv_bad, th_b)
        _stop(srv_valid, th_v)


def test_cwd_change_does_not_redirect_explicit_path_server(tmp_path,
                                                           monkeypatch):
    # Preservation: an explicit absolute source never depended on the
    # CWD. Expected GREEN against the pre-fix implementation as well.
    home = tmp_path / "home"
    home.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    cfg_file = home / "pinned.json"
    _write_config(cfg_file, _seeded_config(planner_model="pinned-model"))
    _write_config(other / "harness_config.json",
                  _seeded_config(planner_model="moved-model"))
    (home / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    monkeypatch.chdir(home)
    srv = dashboard.create_server(host="127.0.0.1", port=0, root=str(home),
                                  config_path=str(cfg_file),
                                  gpu_runner=_fake_gpu_runner)
    monkeypatch.chdir(other)
    calls = _record_terminal_calls(monkeypatch)
    th = _start(srv)
    try:
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv.server_address[1], _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "pinned-model"
    finally:
        _stop(srv, th)


def test_cwd_change_does_not_redirect_default_path_server(tmp_path,
                                                          monkeypatch):
    # Regression: the default-path server pins its startup-CWD source;
    # the pre-fix implementation re-resolved the relative default
    # against the CURRENT CWD on every request.
    home = tmp_path / "home"
    home.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    _write_config(home / "harness_config.json",
                  _seeded_config(planner_model="startup-home-model"))
    _write_config(other / "harness_config.json",
                  _seeded_config(planner_model="moved-model"))
    (home / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    monkeypatch.chdir(home)
    srv = dashboard.create_server(host="127.0.0.1", port=0, root=str(home),
                                  gpu_runner=_fake_gpu_runner)
    monkeypatch.chdir(other)
    calls = _record_terminal_calls(monkeypatch)
    th = _start(srv)
    try:
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv.server_address[1], _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "startup-home-model"
    finally:
        _stop(srv, th)


def test_sequential_explicit_path_servers_do_not_interfere(tmp_path,
                                                           monkeypatch):
    # Preservation (owner requirement 3): this scenario already passes
    # against the pre-fix implementation (the second creation records its
    # own path, which happens to be the right one for the second server).
    # Recorded as a preservation test, NOT as red-first evidence.
    root1 = tmp_path / "root1"
    root2 = tmp_path / "root2"
    root1.mkdir()
    root2.mkdir()
    cfg1 = root1 / "harness_config.json"
    cfg2 = root2 / "harness_config.json"
    _write_config(cfg1, _seeded_config(planner_model="seq-1-model"))
    _write_config(cfg2, _seeded_config(planner_model="seq-2-model"))
    monkeypatch.chdir(tmp_path)
    srv1 = dashboard.create_server(host="127.0.0.1", port=0, root=str(root1),
                                   config_path=str(cfg1),
                                   gpu_runner=_fake_gpu_runner)
    calls = _record_terminal_calls(monkeypatch)
    th1 = _start(srv1)
    try:
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv1.server_address[1], _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "seq-1-model"
    finally:
        _stop(srv1, th1)
    srv2 = dashboard.create_server(host="127.0.0.1", port=0, root=str(root2),
                                   config_path=str(cfg2),
                                   gpu_runner=_fake_gpu_runner)
    th2 = _start(srv2)
    try:
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv2.server_address[1], _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "seq-2-model"
    finally:
        _stop(srv2, th2)


def test_injected_cfg_server_operations_use_injected_config(tmp_path,
                                                            monkeypatch):
    # Regression: an injected-cfg server's operations must consume the
    # injected configuration. Pre-fix: the module-level seams resolved
    # against the CWD default and failed (or worse, consumed someone
    # else's configuration).
    monkeypatch.chdir(tmp_path)  # hermetic: no config file in the CWD
    cfg = _seeded_config(planner_model="injected-model")
    (tmp_path / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    srv = dashboard.create_server(host="127.0.0.1", port=0,
                                  root=str(tmp_path), cfg=cfg,
                                  gpu_runner=_fake_gpu_runner)
    th = _start(srv)
    calls = _record_terminal_calls(monkeypatch)
    try:
        url = "http://127.0.0.1:%d" % srv.server_address[1]
        status, body = _request("GET", url + "/api/state")
        assert status == 200
        assert body["config_status"] == dashboard.CONFIG_OK
        status, _body = _request("POST", url + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "injected-model"
        assert calls["ensure_server"]
        assert calls["ensure_server"][-1][0]["roles"][
            "planner_and_triage"]["model"] == "injected-model"
    finally:
        _stop(srv, th)


def test_http_recovery_cycle_with_recorded_terminal_calls(configured_server,
                                                          monkeypatch):
    # Verification: the full deterioration->recovery cycle at HTTP level
    # with recorded terminal handoff calls. Expected GREEN (operation-
    # level preservation of the O-5 lifecycle contract).
    srv, base_url, cfg_path, port = configured_server
    calls = _record_terminal_calls(monkeypatch)
    expected_model = \
        config.DEFAULT_CONFIG["roles"]["planner_and_triage"]["model"]
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             _chat_payload())
    assert status == 200
    assert calls["chat"][-1][1] == expected_model
    # Deterioration: the file becomes malformed after successful startup.
    _write_config(cfg_path, "{broken")
    status, body = _request("GET", base_url + "/api/state")
    assert status == 200
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert body["config"] is None
    assert "harness config" in body["config_error"]
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 502
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    chat_count = len(calls["chat"])
    status, body = _request("POST", base_url + "/api/architect/chat",
                            _chat_payload())
    assert status == 502
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert len(calls["chat"]) == chat_count  # no terminal call happened
    # Recovery: the corrected file is recognized without a restart.
    _write_config(cfg_path, _seeded_config(port=port))
    status, body = _request("GET", base_url + "/api/state")
    assert body["config_status"] == dashboard.CONFIG_OK
    assert body["config_error"] is None
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             _chat_payload())
    assert status == 200
    assert calls["chat"][-1][1] == expected_model
    # The startup-bound socket binding is untouched by every transition.
    assert srv.host == "127.0.0.1"
    assert srv.port == port


def test_dispatch_propagates_owned_config_to_accepting_seam(tmp_path,
                                                            monkeypatch):
    # Regression: the owning server's resolved configuration must reach a
    # seam that accepts it. Pre-fix: the dispatcher had no propagation at
    # all - a cfg-accepting seam received nothing.
    home = tmp_path / "home"
    home.mkdir()
    cfg_path = home / "harness_config.json"
    _write_config(cfg_path, _seeded_config(planner_model="dispatch-model"))
    (home / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)  # CWD holds no config: any independent
    # resolution fails loudly instead of succeeding by luck
    srv = dashboard.create_server(host="127.0.0.1", port=0, root=str(home),
                                  config_path=str(cfg_path),
                                  gpu_runner=_fake_gpu_runner)
    received = []

    def seam(messages, role=None, target_path=None, model_override=None,
             cfg=None):
        received.append(cfg)
        return {"reply": "ok"}

    monkeypatch.setattr(dashboard, "architect_chat_send", seam)
    th = _start(srv)
    try:
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv.server_address[1], _chat_payload())
        assert status == 200
        assert received and received[0] is not None
        assert received[0]["roles"]["planner_and_triage"]["model"] == \
            "dispatch-model"
    finally:
        _stop(srv, th)


def test_dispatch_refuses_config_less_seam_loudly(tmp_path, monkeypatch):
    # Regression: when the owning server has configuration and the seam
    # cannot accept it, dispatch must fail loudly - never silently drop
    # the explicit configuration and never let the seam substitute an
    # independent resolution.
    home = tmp_path / "home"
    home.mkdir()
    cfg_path = home / "harness_config.json"
    _write_config(cfg_path, _seeded_config(planner_model="dispatch-model"))
    (home / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    srv = dashboard.create_server(host="127.0.0.1", port=0, root=str(home),
                                  config_path=str(cfg_path),
                                  gpu_runner=_fake_gpu_runner)

    def seam(messages):
        return {"reply": "legacy"}

    monkeypatch.setattr(dashboard, "architect_chat_send", seam)
    th = _start(srv)
    try:
        status, body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv.server_address[1], _chat_payload())
        assert status == 502
        assert "config" in body["error"].lower()
    finally:
        _stop(srv, th)


def test_dispatch_cfg_none_preserves_frozen_direct_calls(monkeypatch):
    # Preservation: direct calls without explicit configuration keep the
    # frozen adaptive seam behavior (a one-arg seam still works).
    seen = []
    monkeypatch.setattr(dashboard, "architect_chat_send",
                        lambda messages: seen.append(messages) or "legacy")
    out = dashboard._chat_send_with_role(
        [{"role": "user", "content": "x"}], None)
    assert out == "legacy"
    assert seen == [[{"role": "user", "content": "x"}]]


def test_injected_cfg_caller_mutation_isolated(tmp_path, monkeypatch):
    # Regression: the injected configuration is the caller's object; the
    # server must own an isolated snapshot. Pre-fix: the server aliased
    # the caller's dict, so post-creation caller mutation reached the
    # server's display and operations.
    monkeypatch.chdir(tmp_path)
    cfg = _seeded_config(planner_model="original-model")
    srv = dashboard.create_server(host="127.0.0.1", port=0,
                                  root=str(tmp_path), cfg=cfg,
                                  gpu_runner=_fake_gpu_runner)
    cfg["roles"]["planner_and_triage"]["model"] = "MUTATED"
    cfg["junk_injected_after_creation"] = True
    # Aliasing evidence first: the server's snapshot must be isolated
    # from the caller's object even before any operation runs.
    assert srv.config["roles"]["planner_and_triage"]["model"] == \
        "original-model"
    assert "junk_injected_after_creation" not in srv.config
    th = _start(srv)
    calls = _record_terminal_calls(monkeypatch)
    try:
        status, _body = _request(
            "POST", "http://127.0.0.1:%d/api/architect/chat"
            % srv.server_address[1], _chat_payload())
        assert status == 200
        assert calls["chat"][-1][1] == "original-model"
        assert srv.config["roles"]["planner_and_triage"]["model"] == \
            "original-model"
        assert "junk_injected_after_creation" not in srv.config
    finally:
        _stop(srv, th)


def test_mutating_consumer_cannot_corrupt_server_snapshot(tmp_path,
                                                          monkeypatch):
    # Regression (owner requirement 1 - verified with a DELIBERATELY
    # mutating consumer, not merely a well-behaved one): every operation
    # receives an isolated copy of the server's snapshot; mutating it can
    # never corrupt the server or the next operation.
    monkeypatch.chdir(tmp_path)
    cfg = _seeded_config(planner_model="snapshot-model")
    srv = dashboard.create_server(host="127.0.0.1", port=0,
                                  root=str(tmp_path), cfg=cfg,
                                  gpu_runner=_fake_gpu_runner)
    received = []
    seen_models = []  # model value AT RECEIPT (before any mutation)

    def mutating_seam(messages, role=None, target_path=None,
                      model_override=None, cfg=None):
        received.append(cfg)
        seen_models.append(cfg["roles"]["planner_and_triage"]["model"]
                           if isinstance(cfg, dict) else None)
        if isinstance(cfg, dict):
            cfg["roles"]["planner_and_triage"]["model"] = "CORRUPTED"
            cfg["roles"]["planner_and_triage"]["url"] = "http://corrupt"
        return {"reply": "ok"}

    monkeypatch.setattr(dashboard, "architect_chat_send", mutating_seam)
    th = _start(srv)
    try:
        url = "http://127.0.0.1:%d" % srv.server_address[1]
        status, _body = _request("POST", url + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert received and received[0] is not None
        assert seen_models[0] == "snapshot-model"
        # The server's snapshot is untouched by the consumer's mutation.
        assert srv.config["roles"]["planner_and_triage"]["model"] == \
            "snapshot-model"
        assert srv.config["roles"]["planner_and_triage"]["url"] != \
            "http://corrupt"
        # The next operation receives a fresh, unmutated isolated copy.
        status, _body = _request("POST", url + "/api/architect/chat",
                                 _chat_payload())
        assert status == 200
        assert received[1] is not None
        assert received[1] is not received[0]
        assert seen_models[1] == "snapshot-model"
        assert srv.config["roles"]["planner_and_triage"]["model"] == \
            "snapshot-model"
    finally:
        _stop(srv, th)


def test_invalid_injected_config_classified_invalid_http(tmp_path,
                                                         monkeypatch,
                                                         capsys):
    # Regression: injected configuration meets the same authority as a
    # file - merged onto the documented defaults and validated. Pre-fix:
    # ANY injected dict was reported as resolved ok, partial or not.
    monkeypatch.chdir(tmp_path)
    bad = _seeded_config()
    bad["roles"]["planner_and_triage"]["model"] = ""
    srv = dashboard.create_server(host="127.0.0.1", port=0,
                                  root=str(tmp_path), cfg=bad,
                                  gpu_runner=_fake_gpu_runner)
    th = _start(srv)
    try:
        url = "http://127.0.0.1:%d" % srv.server_address[1]
        status, body = _request("GET", url + "/api/state")
        assert status == 200
        assert body["config_status"] == dashboard.CONFIG_INVALID
        assert body["config"] is None
        assert "model" in body["config_error"]
        status, body = _request("POST", url + "/api/architect/chat",
                                _chat_payload())
        assert status == 502
        assert body["config_status"] == dashboard.CONFIG_INVALID
    finally:
        _stop(srv, th)


def test_unexpected_injected_validation_failure_is_not_invalid(
        tmp_path, monkeypatch, capsys):
    # Regression (owner requirement 2): an unexpected implementation
    # failure inside the injected-configuration pipeline is classified
    # as an error - never concealed as ordinary invalid configuration.
    monkeypatch.chdir(tmp_path)
    srv = dashboard.create_server(host="127.0.0.1", port=0,
                                  root=str(tmp_path),
                                  cfg={"escalation": 5},
                                  gpu_runner=_fake_gpu_runner)
    th = _start(srv)
    try:
        status, body = _request(
            "GET", "http://127.0.0.1:%d/api/state" % srv.server_address[1])
        assert status == 200
        assert body["config_status"] == dashboard.CONFIG_ERROR
        assert body["config"] is None
        assert "unexpected" in body["config_error"].lower()
    finally:
        _stop(srv, th)


def test_non_object_injected_config_classified_invalid(tmp_path, monkeypatch,
                                                       capsys):
    # Regression (owner requirement 2): a non-object injected
    # configuration is a failed injection - classified invalid, never
    # silently replaced by a file-based fallback.
    monkeypatch.chdir(tmp_path)
    srv = dashboard.create_server(host="127.0.0.1", port=0,
                                  root=str(tmp_path), cfg="junk",
                                  gpu_runner=_fake_gpu_runner)
    try:
        assert srv.config_state.status == dashboard.CONFIG_INVALID
        assert srv.config is None
        assert srv.config_source_path is None
    finally:
        srv.server_close()


def test_legacy_int_cfg_form_preserved(tmp_path, monkeypatch):
    # Preservation: the legacy int-cfg port form still sets the port and
    # falls through to file-based resolution (no config file in the CWD).
    monkeypatch.chdir(tmp_path)
    port = _free_port()
    srv = dashboard.create_server(cfg=port, host="127.0.0.1",
                                  root=str(tmp_path),
                                  gpu_runner=_fake_gpu_runner)
    try:
        assert srv.port == port
        assert srv.config_state.status == dashboard.CONFIG_MISSING
        assert srv.config is None
    finally:
        srv.server_close()


def test_server_without_source_has_no_cwd_fallback(tmp_path, monkeypatch):
    # Regression: a server object without a configuration source must
    # surface an explicit error state - it must never silently borrow
    # the process CWD's configuration.
    _write_config(tmp_path / "harness_config.json", _seeded_config())
    monkeypatch.chdir(tmp_path)  # a VALID config exists in the CWD; the
    # pre-fix fallback would report ok from it
    state = dashboard._current_config_state(object())
    assert state.status == dashboard.CONFIG_ERROR
    assert state.cfg is None


def test_restricted_warning_names_provenance_state_file_and_restart(
        tmp_path, monkeypatch, capsys):
    # Regression: the pre-fix warning labeled the resolved binding the
    # "documented loopback default" even when an explicit override
    # supplied it, and never named the startup-bound state file or the
    # configuration source.
    port = _free_port()
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    srv = dashboard.create_server(port=port, root=str(tmp_path),
                                  config_path=str(bad),
                                  gpu_runner=_fake_gpu_runner)
    try:
        err = capsys.readouterr().err
        assert "port %d (explicit override)" % port in err
        assert "host 127.0.0.1 (documented loopback default)" in err
        assert "malformed" in err
        assert str(bad) in err
        assert str(tmp_path / ".harness_state.json") in err
        assert "restart" in err
    finally:
        srv.server_close()


def test_restricted_warning_host_explicit_port_documented(
        tmp_path, monkeypatch, capsys):
    # Regression: per-field provenance - overriding only the host must
    # not relabel the port (and vice versa).
    port = _free_port()
    monkeypatch.setattr(dashboard, "DEFAULT_PORT", port)
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    srv = dashboard.create_server(host="127.0.0.1", root=str(tmp_path),
                                  config_path=str(bad),
                                  gpu_runner=_fake_gpu_runner)
    try:
        err = capsys.readouterr().err
        assert "host 127.0.0.1 (explicit override)" in err
        assert "port %d (documented default)" % port in err
    finally:
        srv.server_close()


def test_restricted_warning_no_overrides_names_defaults_and_state_file(
        tmp_path, monkeypatch, capsys):
    # Regression: without overrides both fields are documented defaults,
    # and the startup-bound state file plus configuration source are
    # named even though no binding override exists.
    port = _free_port()
    monkeypatch.setattr(dashboard, "DEFAULT_PORT", port)
    bad = tmp_path / "harness_config.json"
    _write_config(bad, "{not json")
    srv = dashboard.create_server(root=str(tmp_path), config_path=str(bad),
                                  gpu_runner=_fake_gpu_runner)
    try:
        err = capsys.readouterr().err
        assert "documented loopback default" in err
        assert "port %d (documented default)" % port in err
        assert str(tmp_path / ".harness_state.json") in err
        assert str(bad) in err
    finally:
        srv.server_close()


def test_valid_config_startup_warns_no_restricted_mode(tmp_path, capsys):
    # Preservation: a valid configuration starts silently - the warning
    # exists only for the restricted state.
    port = _free_port()
    cfg_file = tmp_path / "harness_config.json"
    _write_config(cfg_file, _seeded_config(port=port))
    srv = dashboard.create_server(root=str(tmp_path),
                                  config_path=str(cfg_file))
    try:
        err = capsys.readouterr().err
        assert "restricted" not in err
    finally:
        srv.server_close()


def test_enqueue_persists_to_disk_and_response_matches(configured_server,
                                                       tmp_path, monkeypatch):
    # Verification: enqueue is configuration-independent; the response
    # matches the persisted queue state. Expected GREEN (preserved
    # existing behavior).
    srv, base_url, cfg_path, port = configured_server
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    proj = tmp_path / "proj1"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "proj1", "path": str(proj)})
    assert status == 200
    assert body["queued"] is True
    assert body["projects"] == 1
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert len(projects) == body["projects"] == 1
    assert projects[0]["name"] == "proj1"
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "proj1", "path": str(proj)})
    assert status == 200
    assert body["duplicate"] is True
    assert body["projects"] == 1


def test_enqueue_under_restricted_config_still_persists(restricted_server,
                                                        tmp_path, monkeypatch):
    # Verification: queue operations never consume configuration; even a
    # restricted server persists the enqueue honestly.
    srv, base_url, bad = restricted_server
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    proj = tmp_path / "proj2"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "proj2", "path": str(proj)})
    assert status == 200
    assert body["queued"] is True
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert [p["name"] for p in projects] == ["proj2"]


def test_reorder_persists_order_and_priorities(configured_server, tmp_path,
                                               monkeypatch):
    # Verification: reorder writes the new order and priorities to disk.
    srv, base_url, cfg_path, port = configured_server
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    queue_file.write_text(json.dumps({"projects": [
        {"name": "p1", "path": str(tmp_path / "p1"), "tasks": "tasks.json",
         "priority": 1, "allow_expansion": False, "config_overrides": {}},
        {"name": "p2", "path": str(tmp_path / "p2"), "tasks": "tasks.json",
         "priority": 2, "allow_expansion": False, "config_overrides": {}}]}),
        encoding="utf-8")
    status, body = _request("POST", base_url + "/api/queue/reorder",
                            {"order": ["p2", "p1"]})
    assert status == 200
    assert body["ok"] is True
    assert body["order"] == ["p2", "p1"]
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert [p["name"] for p in projects] == ["p2", "p1"]
    assert [p["priority"] for p in projects] == [1, 2]


def test_visual_qa_run_http_config_failure_unified_502(restricted_server,
                                                       monkeypatch):
    # Regression: the HTTP route answers the unified exact-endpoint 502;
    # the pre-fix route returned 200 with the direct-call failure dict,
    # which the UI silently swallowed (it only inspected
    # write_guard_blocked).
    srv, base_url, bad = restricted_server
    walked = []
    monkeypatch.setattr(visual_qa, "run_visual_qa",
                        lambda **kw: walked.append(kw) or {"ok": True})
    status, body = _request("POST", base_url + "/api/visual-qa/run", {})
    assert status == 502
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert body["status"] == 502
    assert "harness config" in body["error"]
    assert walked == []
    assert dashboard._VQA_RUNNING is False


def test_visual_qa_run_http_uses_server_config(configured_server,
                                               monkeypatch):
    # Verification: with valid server configuration the route starts the
    # walkthrough (doubled seams) and reports success.
    srv, base_url, cfg_path, port = configured_server
    walked = []
    monkeypatch.setattr(visual_qa, "run_visual_qa",
                        lambda **kw: walked.append(kw) or {"ok": True})
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: None)
    monkeypatch.setattr(dashboard, "thermal_guard",
                        lambda cfg: None, raising=False)
    status, body = _request("POST", base_url + "/api/visual-qa/run", {})
    assert status == 200
    assert body.get("ok") is True
    deadline = time.time() + 5
    while dashboard._VQA_RUNNING and time.time() < deadline:
        time.sleep(0.05)
    assert dashboard._VQA_RUNNING is False


def test_no_process_wide_active_config_path_exists():
    # Structural guard (NOT behavioral red-first evidence): the
    # correction must not reintroduce process-wide mutable
    # configuration state; the autouse hermetic fixture above never
    # creates the attribute.
    assert not hasattr(dashboard, "_ACTIVE_CONFIG_PATH")


# --- UI communication (O-8: static wiring pins, NOT DOM-behavior proof) -------

def test_status_banner_wiring_is_present_in_the_served_page():
    html = dashboard.index_html()
    assert 'id="status-banner"' in html
    script = re.search(r"<script>(.*?)</script>", html,
                       re.DOTALL).group(1)
    assert "config_error" in script
    assert "status-banner" in script


def test_null_config_safe_ui_consumer_guards_pinned():
    source = (dashboard._UI_DIR / "app.js").read_text(encoding="utf-8")
    # Every data.config consumer keeps its null-safe guard so a
    # configuration failure (config: null) can never throw in the UI.
    assert "data.config || {}" in source
    assert "(data && data.config) || {}" in source


def test_visual_qa_error_surface_is_wired():
    # Static wiring pin (O-8): the Visual QA run handler must surface a
    # non-ok server response (e.g. the unified 502 configuration failure)
    # instead of silently polling as if the run had started. Pre-fix it
    # only inspected write_guard_blocked.
    source = (dashboard._UI_DIR / "app.js").read_text(encoding="utf-8")
    assert "resp.ok === false" in source
    assert "could not start" in source


# --- queue runner launch: configuration-dependent execution (AR-004) ----------

def _record_spawn(monkeypatch):
    """Record spawn_queue_runner invocations without launching anything."""
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner",
                        lambda: spawned.append(True) or True)
    return spawned


def test_architect_queue_run_now_blocked_when_config_invalid(restricted_server,
                                                             tmp_path,
                                                             monkeypatch):
    # Regression: the enqueue itself is independent queue editing and keeps
    # persisting, but the runner launch is configuration-dependent
    # execution: under a restricted server it is blocked with an actionable
    # diagnostic instead of launching. Expected RED pre-fix (the runner was
    # spawned unconditionally).
    srv, base_url, bad = restricted_server
    spawned = _record_spawn(monkeypatch)
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    proj = tmp_path / "projx"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "projx", "path": str(proj),
                             "run_now": True})
    # independent editing + persistence preserved
    assert status == 200
    assert body["queued"] is True
    assert body["projects"] == 1
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert [p["name"] for p in projects] == ["projx"]
    # configuration-dependent execution blocked with a diagnostic
    assert spawned == []
    assert body["runner_started"] is False
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert "queue runner not started" in body["runner_warning"]
    assert "configuration" in body["runner_warning"]


def test_architect_queue_run_now_spawns_runner_when_config_valid(
        configured_server, tmp_path, monkeypatch):
    # Verification (preservation): on a healthy server the frozen dispatch
    # is unchanged - the runner spawns and the exact success body stays
    # byte-identical (no diagnostic fields added). Expected GREEN.
    srv, base_url, cfg_path, port = configured_server
    spawned = _record_spawn(monkeypatch)
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    proj = tmp_path / "projh"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "projh", "path": str(proj),
                             "run_now": True})
    assert status == 200
    assert body == {"queued": True, "projects": 1, "duplicate": False}
    assert spawned == [True]
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert [p["name"] for p in projects] == ["projh"]


def test_queue_reorder_run_now_blocked_when_config_invalid(restricted_server,
                                                           tmp_path,
                                                           monkeypatch):
    # Regression: same contract for /api/queue/reorder with run_now - the
    # persisted reorder stands, the runner launch is blocked with an
    # actionable diagnostic. Expected RED pre-fix.
    srv, base_url, bad = restricted_server
    spawned = _record_spawn(monkeypatch)
    queue_file = tmp_path / "projects_queue.json"
    queue_file.write_text(json.dumps({"projects": [
        {"name": "p1", "path": str(tmp_path / "p1"), "tasks": "tasks.json",
         "priority": 1, "allow_expansion": False, "config_overrides": {}},
        {"name": "p2", "path": str(tmp_path / "p2"), "tasks": "tasks.json",
         "priority": 2, "allow_expansion": False, "config_overrides": {}}]}),
        encoding="utf-8")
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    status, body = _request("POST", base_url + "/api/queue/reorder",
                            {"order": ["p2", "p1"], "run_now": True})
    # independent editing + persistence preserved
    assert status == 200
    assert body["ok"] is True
    assert body["order"] == ["p2", "p1"]
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert [p["name"] for p in projects] == ["p2", "p1"]
    # configuration-dependent execution blocked with a diagnostic
    assert spawned == []
    assert body["runner_started"] is False
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert "queue runner not started" in body["runner_warning"]


def test_queue_reorder_run_now_spawns_runner_when_config_valid(
        configured_server, tmp_path, monkeypatch):
    # Verification (preservation): healthy dispatch unchanged - the spawn
    # runs and the exact success body stays byte-identical. Expected GREEN.
    srv, base_url, cfg_path, port = configured_server
    spawned = _record_spawn(monkeypatch)
    queue_file = tmp_path / "projects_queue.json"
    queue_file.write_text(json.dumps({"projects": [
        {"name": "p1", "path": str(tmp_path / "p1"), "tasks": "tasks.json",
         "priority": 1, "allow_expansion": False, "config_overrides": {}},
        {"name": "p2", "path": str(tmp_path / "p2"), "tasks": "tasks.json",
         "priority": 2, "allow_expansion": False, "config_overrides": {}}]}),
        encoding="utf-8")
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    status, body = _request("POST", base_url + "/api/queue/reorder",
                            {"order": ["p2", "p1"], "run_now": True})
    assert status == 200
    assert body == {"ok": True, "projects": 2, "order": ["p2", "p1"]}
    assert spawned == [True]
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert [p["name"] for p in projects] == ["p2", "p1"]


def test_handoff_blocked_when_config_invalid(restricted_server, tmp_path,
                                             monkeypatch):
    # Regression: the blueprint handoff is configuration-dependent
    # execution (merge + queue handoff + runner spawn). Under a restricted
    # server the route answers the unified 502 diagnostic and none of the
    # dependent side effects execute. Expected RED pre-fix (the handoff ran
    # and the runner was spawned).
    srv, base_url, bad = restricted_server
    spawned = _record_spawn(monkeypatch)
    handoff_calls = []

    def _rec_handoff(payload):
        handoff_calls.append(payload)
        return {"ok": True, "handoff": True, "queue_verified": True,
                "runner_started": True}

    monkeypatch.setattr(dashboard, "handoff_compiled_blueprint", _rec_handoff)
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    proj = tmp_path / "projh2"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/handoff",
                            {"project_path": str(proj)})
    assert status == 502
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    assert body["status"] == 502
    assert body["error"]  # actionable diagnostic text present
    assert handoff_calls == []       # execution never ran
    assert spawned == []             # runner never spawned
    assert not queue_file.exists()   # no queue side effects


def test_handoff_valid_config_dispatches_runner(configured_server, tmp_path,
                                                monkeypatch):
    # Verification (preservation): on a healthy server the handoff still
    # merges, queues, verifies and spawns - the frozen T87 dispatch is
    # unchanged by the configuration gate. Expected GREEN.
    srv, base_url, cfg_path, port = configured_server
    spawned = []

    def spawn():
        spawned.append(True)
        return True

    monkeypatch.setattr(dashboard, "spawn_queue_runner", spawn)
    monkeypatch.setattr(dashboard, "merge_completed_build",
                        lambda payload, run_cmd=None, root=None:
                        {"ok": True, "merged": True, "gate": "bypassed"})
    queue_file = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(queue_file))
    proj = tmp_path / "projh3"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/handoff",
                            {"project_path": str(proj)})
    assert status == 200
    assert body["ok"] is True and body["handoff"] is True
    assert body["queue_verified"] is True
    assert body["runner_started"] is True
    assert spawned == [True]
    on_disk = json.loads(queue_file.read_text(encoding="utf-8"))
    projects = on_disk["projects"] if isinstance(on_disk, dict) else on_disk
    assert len(projects) == 1


# --- AR-004 browser-acceptance UI lifecycle pins (static wiring, O-8) ----------
# No JS runtime exists in the suite: these pins prove the corrective code
# paths are wired into the served asset, NOT DOM behavior (browser
# acceptance remains the behavioral proof).


def _ui_source():
    return (dashboard._UI_DIR / "app.js").read_text(encoding="utf-8")


def _fn_body(source, header):
    """The source text of one top-level function beginning at ``header``."""
    start = source.index(header)
    m = re.search(r"\n(?:async )?function ", source[start + len(header):])
    end = start + len(header) + (m.start() if m else len(source))
    return source[start:end]


def test_visual_qa_refusal_lifecycle_is_wired():
    # Regression (browser acceptance defect 1): the launch refusal is an
    # operation outcome, not execution state - periodic polling must never
    # erase it, and outstanding in-flight requests must not either.
    source = _ui_source()
    assert "visualQaRefusal" in source
    assert "visualQaPollGen" in source
    # a retained refusal is not overwritten by state rendering: the guard
    # precedes every status write
    render = _fn_body(source, "function renderVisualQaState")
    assert "visualQaRefusal" in render
    assert render.index("visualQaRefusal") < render.index("status.textContent")
    # an outstanding in-flight poll is discarded via the generation guard
    poll = _fn_body(source, "async function pollVisualQaState")
    assert "visualQaPollGen" in poll
    # the refusal branch of runVisualQa returns before ANY polling is
    # scheduled (pre-fix it polled unconditionally and idle state erased
    # the refusal within one second)
    run = _fn_body(source, "async function runVisualQa")
    assert run.index("return") < run.index("setInterval")
    # stop dismissal keeps the no-run claim available; the final bounded
    # lifecycle correction grounds it in authoritative execution state
    # (pinned in the correction section below)
    stop = _fn_body(source, "async function stopVisualQa")
    assert "No walkthrough is running" in stop


def test_model_selection_availability_follows_config_status():
    # Regression (browser acceptance defect 2 + requirement 1): selection
    # availability responds to authoritative configuration deterioration
    # AND recovery - not merely to a failed catalog fetch.
    source = _ui_source()
    assert "lastConfigStatus" in source
    assert "setRolesUnavailable" in source
    state = _fn_body(source, "async function loadState")
    # deterioration: an invalid authoritative status disables the select
    assert "config_status" in state
    assert "setRolesUnavailable" in state
    # recovery: a not-ok -> ok transition repopulates automatically
    assert "loadRoles" in state
    roles = _fn_body(source, "async function loadRoles")
    # a failed catalog load keeps the retained options (never empties)
    # and the failure guard precedes the innerHTML write
    assert "setRolesUnavailable" in roles
    assert roles.index("setRolesUnavailable") < roles.index("sel.innerHTML")
    # an outstanding catalog response must not re-enable selection
    # against a newer invalid configuration state
    assert "lastConfigStatus" in roles
    assert "setRolesAvailable" in roles


def test_established_model_selection_is_preserved_not_substituted():
    # Requirement 2: an established selection (a configured role value or
    # an explicit discovered::<id> selection) is restored when available;
    # when it is gone the condition is communicated and an explicit
    # replacement is required - never a silent first-option fallback.
    source = _ui_source()
    assert "CHAT_ROLE_UNAVAILABLE" in source
    roles = _fn_body(source, "async function loadRoles")
    assert "chatRoleEstablished" in roles
    assert "prevValue" in roles
    chat = _fn_body(source, "async function sendChat")
    # sending is blocked while the lost-selection sentinel is selected
    assert "CHAT_ROLE_UNAVAILABLE" in chat


def test_runner_warning_lifecycle_is_wired():
    # Requirement 3 + AR-004 presentation correction: the blocked-runner
    # diagnostic is presented in the dedicated queue-pane outcome element
    # (#runner-output, adjacent to the runner controls, independent of
    # the collapsible Advanced section). It survives polling and ordinary
    # queue edits; a subsequent runner request supersedes it only under
    # BOTH HTTP-level and application-level success, never claiming that
    # execution is running; a failed or unexpected subsequent request
    # communicates its actual outcome.
    #
    # Pin replacement note (owner-authorized): the former assertion
    # `"queue runner not started" in sq` froze an implementation-specific
    # mechanism - DOM content sniffing, needed only while the warning
    # shared #runtime-output with unrelated runtime diagnostics. The
    # underlying verification obligation (supersede without a "running"
    # claim) is preserved by the outcome-based pins below.
    source = _ui_source()
    sq = _fn_body(source, "function submitQueueOrder")
    assert "runner_started" in sq
    assert "runner_warning" in sq
    # the outcome is presented through the dedicated queue-pane element,
    # not through the shared Advanced runtime diagnostics box
    assert "runner-output" in sq
    # supersede requires HTTP-level AND application-level success under
    # the frozen contract; a refusal-shaped body never clears
    assert "result.ok" in sq
    assert "data.ok === true" in sq
    assert "data.runner_started !== false" in sq
    # the success path only clears the retained outcome - the frozen
    # healthy body carries no runner_started field, so a successful
    # request must never print a "running" claim
    assert 'out.textContent = ""' in sq
    # a failed or unexpected request communicates its actual outcome
    # (server diagnostic first, honest fallbacks otherwise)
    assert "(data && data.error)" in sq
    assert "unexpected response" in sq
    # no duplicated mutable warning state: the DOM outcome element is
    # the single source; no module-level mirror variable exists
    assert "runnerWarning" not in source
    # negative pins: no polling/render path overwrites the outcome
    # element or #runtime-output (the GUI Tester defect class must not
    # recur in the queue output)
    for header in ("async function loadState", "function renderQueue",
                   "function loadRuntimeState",
                   "async function pollVisualQaState"):
        body = _fn_body(source, header)
        assert "runtime-output" not in body
        assert "runner-output" not in body


def test_runner_outcome_element_lives_in_queue_pane():
    # AR-004 presentation correction (browser acceptance): the queue
    # runner operation outcome is presented inside the queue pane,
    # adjacent to its initiating controls (#runner-btn) and outside the
    # collapsible Advanced section, so a refused launch is visible
    # without expanding Advanced. Expected RED pre-correction (no
    # dedicated outcome element existed; the warning was routed to
    # #runtime-output inside #advanced).
    html = dashboard.index_html()
    assert 'id="runner-output"' in html
    i_btn = html.index('id="runner-btn"')
    i_out = html.index('id="runner-output"')
    i_list = html.index('id="queue-list"')
    i_adv = html.index('<details id="advanced"')
    # adjacent to the initiating controls, still inside the queue pane
    # before the list, and definitively outside the Advanced disclosure
    assert i_btn < i_out < i_list < i_adv
    m = re.search(r'<div id="runner-output"[^>]*>', html)
    assert m, "the queue-pane outcome element is missing"
    tag = m.group(0)
    assert 'class="status-box"' in tag
    # dynamically presented outcomes are announced, not merely painted
    assert 'role="status"' in tag
    assert 'aria-live="polite"' in tag
    # Preservation: unrelated runtime diagnostics keep their existing
    # location inside the collapsible Advanced section.
    i_runtime = html.index('id="runtime-output"')
    assert i_runtime > i_adv
# --- AR-004 final bounded lifecycle corrections -------------------------------
#
# Evidence taxonomy (O-8): static wiring pins inspect the served UI asset
# source and are NOT DOM-behavior proof (browser acceptance remains with
# the owner); runtime behavioral evidence exercises the live dashboard
# API. Both corrected defects are browser-runtime defects, so their
# red-first evidence is static wiring; the server-side surfaces the
# corrections rely on are pinned with live API evidence and labeled as
# verification (expected GREEN against the pre-correction implementation
# as well - no backend contract changes).


# --- correction 1: model catalog recovery -------------------------------------


def test_failed_catalog_load_invalidates_freshness_for_retry():
    # Regression (static wiring evidence; RED pre-correction): a failed
    # catalog request must invalidate catalog freshness so subsequent
    # healthy configuration polls retry the request. Pre-fix the flag was
    # only ever CLAIMED on success: a failure after a successful load
    # (e.g. during a deterioration->recovery transition) poisoned
    # freshness permanently, the healthy-poll retry branch never fired
    # again, and the select stayed disabled despite a healthy
    # configuration.
    source = _ui_source()
    roles = _fn_body(source, "async function loadRoles")
    # BOTH failure paths (the non-ok/malformed guard and the transport
    # catch) invalidate freshness alongside the fail-closed disable.
    assert roles.count("rolesCatalogLoaded = false") == 2
    guard = roles.index("resp.ok === false")
    first_invalid = roles.index("rolesCatalogLoaded = false")
    first_disable = roles.index("setRolesUnavailable")
    assert guard < first_invalid < first_disable
    caught = roles.index("catch (e)")
    second_invalid = roles.index("rolesCatalogLoaded = false", caught)
    second_disable = roles.index("setRolesUnavailable", caught)
    assert caught < second_invalid < second_disable
    # Preservation (static wiring): freshness is still only claimed on
    # success, and the healthy-poll retry branch in loadState is intact.
    assert "rolesCatalogLoaded = true" in roles
    state = _fn_body(source, "async function loadState")
    assert "!rolesCatalogLoaded" in state


def test_catalog_retry_preserves_selection_intent_and_config_authority():
    # Preservation (static wiring evidence; expected GREEN
    # pre-correction as well): the freshness correction must not erode
    # the two established contracts - the failure path keeps the
    # retained catalog (the established selection intent stays
    # restorable by exact match after a successful retry), and
    # availability stays configuration-authoritative (never re-enabled
    # by a catalog response against a deteriorated configuration).
    source = _ui_source()
    roles = _fn_body(source, "async function loadRoles")
    # the fail-closed disable precedes any option write: the retained
    # catalog - and the selection intent it carries - survives a failed
    # request
    assert roles.index("setRolesUnavailable") < roles.index("sel.innerHTML")
    assert "prevValue" in roles            # intent restored by exact match
    assert "chatRoleEstablished" in roles  # established selection tracked
    # availability follows the authoritative configuration status
    assert "lastConfigStatus" in roles
    assert "setRolesAvailable" in roles


def test_catalog_request_is_retryable_against_the_server(configured_server):
    # Runtime behavioral evidence (verification, expected GREEN
    # pre-correction as well - no backend contract changes): the failed
    # catalog request that the correction retries IS retryable against
    # the server - the degraded window answers the unified 502 and the
    # recovered configuration serves the catalog again. The client-side
    # retry trigger (freshness invalidation) is static wiring evidence,
    # pinned in the test above.
    srv, base_url, cfg_path, port = configured_server
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 200
    assert body["roles"]
    _write_config(cfg_path, "{broken")
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 502
    assert body["config_status"] == dashboard.CONFIG_MALFORMED
    _write_config(cfg_path, _seeded_config(port=port))
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 200
    planner = [r for r in body["roles"]
               if r["role"] == "planner_and_triage"]
    assert planner and planner[0]["model"]


# --- correction 2: GUI tester stop --------------------------------------------


def test_gui_tester_stop_reaches_server_despite_retained_refusal():
    # Regression (static wiring evidence; RED pre-correction): a refused
    # launch is not proof that no execution exists, so a retained
    # refusal must never gate the independent Stop request. Pre-fix
    # stopVisualQa returned inside the refusal branch BEFORE the stop
    # request - the server never received the independent Stop.
    source = _ui_source()
    stop = _fn_body(source, "async function stopVisualQa")
    i_stop = stop.index("/api/visual-qa/stop")
    # no early return may precede the stop request: the refusal branch
    # must not short-circuit the independent Stop
    assert "return" not in stop[:i_stop]
    # the retained refusal is still dismissed by the stop operation
    # (visibility contract: retained until a subsequent operation)
    assert "visualQaRefusal = null" in stop
    # asynchronous response protections preserved: the dismissal bumps
    # the generation counter so outstanding state polls are invalidated
    assert "visualQaPollGen" in stop


def test_no_walkthrough_running_claim_requires_execution_state_evidence():
    # Regression (static wiring evidence; RED pre-correction): any claim
    # that no walkthrough is running must be supported by authoritative
    # execution-state evidence. Pre-fix the claim was asserted from the
    # retained refusal alone and the state endpoint was never consulted.
    source = _ui_source()
    stop = _fn_body(source, "async function stopVisualQa")
    assert "/api/visual-qa/state" in stop
    i_state = stop.index("/api/visual-qa/state")
    i_claim = stop.index("No walkthrough is running")
    # the claim is made only after the authoritative state read...
    assert i_state < i_claim
    # ...and is gated on the state's execution evidence. A state that
    # still reports a running execution (the refusal masked one) is
    # surfaced and polled instead of claimed absent.
    assert "setInterval" in stop
    assert "pollVisualQaState" in stop
    # Review strengthening (RED against the reviewed handler): an
    # execution-state claim requires HTTP success AND an explicit
    # boolean state.running - absent or malformed evidence was treated
    # as not-running (a false absence claim).
    assert "resp.ok" in stop
    assert stop.index("resp.ok") < i_claim
    assert 'typeof state.running !== "boolean"' in stop
    assert stop.index('typeof state.running') < i_claim
    assert "state.running === true" in stop
    # Only the explicit boolean false establishes the not-running outcome.
    assert "state.running === false" in stop
    # Review strengthening (RED against the reviewed handler): an
    # unsuccessful or malformed state response surfaces unconfirmed
    # execution state - never a false absence claim and never an
    # indefinite stopping claim (the stopping acknowledgement is not
    # left standing on failed evidence).
    assert stop.count("Execution state unconfirmed") == 1
    assert stop.index("Execution state unconfirmed") > i_state


def test_independent_stop_reaches_server_after_refused_launch(
        restricted_server, monkeypatch):
    # Runtime behavioral evidence (verification, expected GREEN
    # pre-correction as well - no backend contract changes): the server
    # side of correction 2. After a launch refusal (the unified 502
    # configuration failure), the independent Stop request still
    # reaches the server and is answered under the frozen contract; the
    # persisted state endpoint answers with authoritative execution
    # evidence at all times. The client-side gating defect is static
    # wiring evidence, pinned above.
    srv, base_url, bad = restricted_server
    monkeypatch.setattr(dashboard, "_VQA_STOP_EVENT", None)
    walked = []
    monkeypatch.setattr(visual_qa, "run_visual_qa",
                        lambda **kw: walked.append(kw) or {"ok": True})
    status, body = _request("POST", base_url + "/api/visual-qa/run", {})
    assert status == 502          # the launch refusal the UI retains
    assert walked == []
    # the independent Stop reaches the server despite the refusal
    status, body = _request("POST", base_url + "/api/visual-qa/stop", {})
    assert status == 200
    assert body["ok"] is True and body["stopping"] is True
    # authoritative execution-state evidence: no execution exists
    status, body = _request("GET", base_url + "/api/visual-qa/state")
    assert status == 200
    assert body["running"] is False
# --- AR-004 review finding: unified Stop outcome reconciliation ----------------
#
# Confirmed runtime defect: after a successful Stop established that no
# walkthrough is running, pressing Stop again produced an indefinite
# "Stopping after the current step..." message - the server answered
# the independent Stop with HTTP 200, but no subsequent execution-state
# request occurred because the evidence read was gated on a previously
# retained refusal.


def test_stop_outcome_reconciliation_is_unified():
    # Regression (static wiring evidence; RED pre-fix): the Stop
    # outcome reconciliation is unified regardless of whether a launch
    # refusal was previously retained - every Stop press reads the
    # authoritative state and resolves truthfully; no active polling
    # loop is assumed to exist (a repeated Stop while idle has none).
    source = _ui_source()
    stop = _fn_body(source, "async function stopVisualQa")
    # the refusal-conditional gate is gone: reconciliation never
    # depends on a previously retained refusal
    assert "hadRefusal" not in stop
    # the only returns left are the two generation guards inside the
    # evidence path - no dispatch-conditional early return can skip
    # the reconciliation (pre-fix: three returns, the extra one gated
    # the evidence read on hadRefusal)
    assert stop.count("return;") == 2
    assert stop.count("gen !== visualQaPollGen") == 2
    # preservation: the independent Stop dispatch precedes the
    # authoritative state read in one unconditional flow
    i_stop = stop.index("/api/visual-qa/stop")
    i_state = stop.index("/api/visual-qa/state")
    assert i_stop < i_state
    # preservation (pinned in full above and below): refusal dismissal,
    # evidence validation and generation protections are intact, and an
    # active execution still resumes the polling loop
    assert "visualQaRefusal = null" in stop
    assert "resp.ok" in stop
    assert 'typeof state.running !== "boolean"' in stop
    assert "setInterval" in stop
    assert "pollVisualQaState" in stop


def test_repeated_idle_stop_stays_answerable_with_evidence(configured_server,
                                                           monkeypatch):
    # Runtime behavioral evidence (verification, expected GREEN
    # pre-fix as well - no backend contract changes): the server side
    # of the unified reconciliation. A repeated Stop while idle is
    # answered under the frozen contract every time, and the
    # authoritative state endpoint supplies the explicit boolean
    # execution evidence the reconciled handler consumes on every
    # press - first or repeated - so each Stop has truthful
    # reconciliation input. The client-side gating defect (no
    # execution-state request after a non-refusal Stop) is static
    # wiring evidence, pinned above.
    srv, base_url, cfg_path, port = configured_server
    monkeypatch.setattr(dashboard, "_VQA_STOP_EVENT", None)
    for _attempt in (1, 2, 3):
        status, body = _request("POST", base_url + "/api/visual-qa/stop", {})
        assert status == 200
        assert body["ok"] is True and body["stopping"] is True
        status, state = _request("GET", base_url + "/api/visual-qa/state")
        assert status == 200
        # explicit boolean execution evidence: idle resolves truthfully
        assert state["running"] is False
