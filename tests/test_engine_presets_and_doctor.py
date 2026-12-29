#!/usr/bin/env python3
"""Two-step TDD suite for ticket T68 (ARCHITECTURE.md §18 / HARNESS §27).

Engine quick-presets + roles_mode, local engine discovery, dynamic per-ticket
test caps, run_doctor + --doctor CLI, dashboard System Setup/model routes,
and the root setup.sh bootstrap. Hermetic: injected seams + loopback HTTP
(127.0.0.1:0) only; tmp_path targets; no sleeps; no external network.
"""
import copy
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler
import config
import dashboard
import harness

ROOT = Path(__file__).resolve().parent.parent

PRESET_NAMES = ("single_model_quickstart", "ollama", "lm_studio", "llama_cpp",
                "basalt_dual", "strata_rocm", "colibri")


def _model_file(base, name, payload):
    d = Path(base)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(payload), encoding="utf-8")


def _fake_run(script):
    """run_cmd seam: substring -> (rc, out); records every call."""
    calls = []

    def run(cmd, cwd=None, **kw):
        calls.append(([str(c) for c in cmd], str(cwd)))
        joined = " ".join(str(c) for c in cmd)
        for key, val in script.items():
            if key in joined:
                return val
        return (1, "")

    return run, calls


@pytest.fixture()
def srv(tmp_path):
    (tmp_path / "harness_config.json").write_text(
        json.dumps({"roles_mode": "manual"}), encoding="utf-8")
    server = dashboard.create_server("127.0.0.1", 0, root=str(tmp_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, tmp_path
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _url(server, path):
    return "http://127.0.0.1:%d%s" % (server.server_address[1], path)


def _post(server, path, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(_url(server, path), data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def _get(server, path):
    req = urllib.request.Request(_url(server, path), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


# --- Section A: config.discover_local_models --------------------------------

def test_discovery_registry_shape():
    dirs = config.DISCOVERY_SEARCH_DIRS
    assert isinstance(dirs, tuple) and dirs
    assert all(isinstance(d, str) and d.startswith("~") for d in dirs)
    endpoints = config.DISCOVERY_ENDPOINTS
    assert isinstance(endpoints, dict) and endpoints
    for engine, ports in endpoints.items():
        assert isinstance(engine, str) and engine
        assert isinstance(ports, tuple) and ports
        assert all(isinstance(p, int) and 0 < p < 65536 for p in ports)
    assert 11434 in endpoints["ollama"]
    assert 1234 in endpoints["lm_studio"]
    assert 8080 in endpoints["llama_cpp"]
    assert 8080 in endpoints["basalt"] and 8081 in endpoints["basalt"]
    assert 8080 in endpoints["strata"] and 8081 in endpoints["strata"]


def test_discover_scan_dirs_extraction_and_noise(tmp_path):
    base = tmp_path / "engines"
    _model_file(base / "basalt", "gemma.json", {
        "model_id": "gemma-4b", "engine": "basalt",
        "context_window": 32768, "supports_vision": True})
    _model_file(base / "strata", "qwen.json", {
        "id": "qwen3-8b", "context_length": 65536, "vision": False})
    _model_file(base / "basalt", "cache.cdx.json", {"model_id": "noise"})
    _model_file(base / "strata", "CMakePresets.json", {"model_id": "noise2"})
    (base / "basalt" / "broken.json").write_text("{not json", encoding="utf-8")
    models = config.discover_local_models(
        search_dirs=[str(base / "basalt"), str(base / "strata")],
        probe=lambda url: None)
    by_id = {m["model_id"]: m for m in models}
    assert set(by_id) == {"gemma-4b", "qwen3-8b"}
    assert by_id["gemma-4b"]["engine"] == "basalt"
    assert by_id["gemma-4b"]["context_window"] == 32768
    assert by_id["gemma-4b"]["supports_vision"] is True
    assert by_id["qwen3-8b"]["context_window"] == 65536
    assert by_id["qwen3-8b"]["supports_vision"] is False
    assert by_id["qwen3-8b"]["engine"] is None

def test_discover_missing_dirs_and_probe_errors_never_raise(tmp_path):
    models = config.discover_local_models(
        search_dirs=[str(tmp_path / "nope"), str(tmp_path / "also-nope")],
        probe=lambda url: None)
    assert models == []
    base = tmp_path / "one"
    _model_file(base, "m.json", {"model_id": "m1"})

    def bad_probe(url):
        raise OSError("refused")

    models = config.discover_local_models(search_dirs=[str(base)],
                                          probe=bad_probe)
    assert [m["model_id"] for m in models] == ["m1"]


def test_discover_endpoint_probe_seam_attribution():
    calls = []

    def probe(url):
        calls.append(url)
        if ":11434/" in url:
            return {"models": [{"name": "llama3-local"}, "mistral-small"]}
        if ":1234/" in url:
            return {"data": [{"id": "lmstudio-model"}]}
        return None

    models = config.discover_local_models(search_dirs=(), probe=probe)
    assert any(":11434/" in u for u in calls)
    assert any(":1234/" in u for u in calls)
    assert all(u.startswith("http://127.0.0.1:") for u in calls)
    by_id = {m["model_id"]: m for m in models}
    assert by_id["llama3-local"]["engine"] == "ollama"
    assert by_id["mistral-small"]["engine"] == "ollama"
    assert by_id["lmstudio-model"]["engine"] == "lm_studio"


# --- Section B: engine presets + roles_mode ----------------------------------

def test_engine_presets_all_apply_and_validate(tmp_path):
    assert set(config.ENGINE_PRESETS) == set(PRESET_NAMES)
    for name in PRESET_NAMES:
        merged = config.apply_engine_preset(name)
        assert isinstance(merged, dict)
        path = tmp_path / ("cfg_%s.json" % name)
        path.write_text(json.dumps(merged), encoding="utf-8")
        cfg = config.load_config(str(path))
        assert cfg["roles_mode"] in ("auto", "manual")
    ollama = config.apply_engine_preset("ollama")
    assert ollama["single_model_mode"] is True
    assert "11434" in ollama["single_model"]["url"]
    assert ollama["roles_mode"] == "auto"
    dual = config.apply_engine_preset("basalt_dual")
    assert dual["roles_mode"] == "manual"
    assert dual["backend"]["managed_by_harness"] is True


def test_apply_engine_preset_unknown_raises_and_input_untouched():
    with pytest.raises(ValueError):
        config.apply_engine_preset("does_not_exist")
    base = {"roles_mode": "manual", "single_model_mode": False}
    snapshot = json.dumps(base, sort_keys=True)
    merged = config.apply_engine_preset("ollama", cfg=base)
    assert json.dumps(base, sort_keys=True) == snapshot
    assert merged is not base


def test_roles_mode_inference_and_validation(tmp_path):
    assert config.DEFAULT_CONFIG["roles_mode"] == "manual"
    fresh = tmp_path / "fresh.json"
    fresh.write_text(json.dumps({"single_model_mode": True}), encoding="utf-8")
    assert config.load_config(str(fresh))["roles_mode"] == "auto"
    hand = tmp_path / "hand.json"
    hand.write_text(json.dumps({"roles": copy.deepcopy(config.DEFAULT_CONFIG["roles"])}),
                    encoding="utf-8")
    assert config.load_config(str(hand))["roles_mode"] == "manual"
    explicit = tmp_path / "explicit.json"
    explicit.write_text(json.dumps({"roles_mode": "auto"}), encoding="utf-8")
    assert config.load_config(str(explicit))["roles_mode"] == "auto"
    bogus = tmp_path / "bogus.json"
    bogus.write_text(json.dumps({"roles_mode": "bogus"}), encoding="utf-8")
    with pytest.raises(ValueError):
        config.load_config(str(bogus))


# --- Section C: dynamic per-ticket test caps ----------------------------------

def test_compute_ticket_test_cap_tiers():
    assert config.compute_ticket_test_cap(None) == (3, 5)
    assert config.compute_ticket_test_cap(0) == (3, 5)
    assert config.compute_ticket_test_cap(16384) == (3, 5)
    assert config.compute_ticket_test_cap(32768) == (3, 5)
    assert config.compute_ticket_test_cap(32769) == (5, 8)
    assert config.compute_ticket_test_cap(65536) == (5, 8)
    assert config.compute_ticket_test_cap(65537) == (8, 12)
    assert config.compute_ticket_test_cap(131072) == (8, 12)
    assert config.compute_ticket_test_cap("abc") == (3, 5)
    assert config.compute_ticket_test_cap(2.5) == (3, 5)
    assert config.compute_ticket_test_cap(True) == (3, 5)


def test_test_cap_injected_into_stage_prompts():
    arch = "# A\n"
    base_tasks = architect_compiler.build_tasks_prompt(arch, [])
    capped_tasks = architect_compiler.build_tasks_prompt(arch, [], test_cap=(5, 8))
    assert "Write 5-8 tests per new ticket." in capped_tasks
    assert "Write 5-8 tests per new ticket." not in base_tasks
    base_tests = architect_compiler.build_tests_prompt(arch, {"tickets": []})
    capped_tests = architect_compiler.build_tests_prompt(
        arch, {"tickets": []}, test_cap=(8, 12))
    assert "Write 8-12 tests per new ticket." in capped_tests
    assert "Write 8-12 tests per new ticket." not in base_tests


# --- Section D: run_doctor + --doctor CLI ------------------------------------

DOCTOR_CHECKS = ("python_version", "venv_pytest", "config_files",
                 "git_identity", "llm_endpoints", "target_configs", "gui_tools")


def test_run_doctor_all_ok(tmp_path):
    (tmp_path / "harness_config.json").write_text(
        json.dumps({"roles_mode": "manual"}), encoding="utf-8")
    (tmp_path / "projects_queue.json").write_text(
        json.dumps({"projects": []}), encoding="utf-8")
    script = {
        "pytest --version": (0, "pytest 8.3.2"),
        "config user.name": (0, "Test User"),
        "config user.email": (0, "test@example.com"),
    }
    run, calls = _fake_run(script)
    report = harness.run_doctor(
        root=tmp_path, run_cmd=run,
        probe_url=lambda url: {"data": [{"id": "local-m"}]},
        which=lambda tool: "/usr/bin/" + tool)
    assert report["ok"] is True
    names = {c["name"] for c in report["checks"]}
    assert set(DOCTOR_CHECKS) <= names
    statuses = {c["name"]: c["status"] for c in report["checks"]}
    for name in DOCTOR_CHECKS:
        assert statuses[name] == "ok", name
    assert any("pytest" in " ".join(c[0]) for c in calls)
    assert any("git" in " ".join(c[0]) for c in calls)
    assert report["lines"]


def test_run_doctor_warn_and_fail_paths(tmp_path):
    def boom(cmd, cwd=None, **kw):
        raise OSError("no git here")

    report = harness.run_doctor(root=tmp_path, run_cmd=boom,
                                probe_url=lambda url: None,
                                which=lambda tool: None)
    statuses = {c["name"]: c["status"] for c in report["checks"]}
    assert report["ok"] is False
    assert statuses["config_files"] == "fail"
    assert statuses["venv_pytest"] == "warn"
    assert statuses["git_identity"] == "warn"
    assert statuses["llm_endpoints"] == "warn"
    assert statuses["gui_tools"] == "warn"

    def bad_which(tool):
        raise RuntimeError("no which")

    report = harness.run_doctor(root=tmp_path, run_cmd=boom,
                                probe_url=lambda url: None,
                                which=bad_which)
    statuses = {c["name"]: c["status"] for c in report["checks"]}
    assert statuses["gui_tools"] == "warn"

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "harness_config.json").write_text('{"foo": 1}', encoding="utf-8")
    (tmp_path / "projects_queue.json").write_text(
        json.dumps({"projects": [{"path": str(proj)}]}), encoding="utf-8")
    report = harness.run_doctor(root=tmp_path, run_cmd=boom,
                                probe_url=lambda url: None,
                                which=lambda tool: None)
    statuses = {c["name"]: c["status"] for c in report["checks"]}
    assert statuses["target_configs"] == "warn"
    (proj / "harness_config.json").write_text("{corrupt", encoding="utf-8")
    report = harness.run_doctor(root=tmp_path, run_cmd=boom,
                                probe_url=lambda url: None,
                                which=lambda tool: None)
    statuses = {c["name"]: c["status"] for c in report["checks"]}
    assert statuses["target_configs"] == "warn"
    (proj / "harness_config.json").write_text(
        json.dumps({"roles": config.DEFAULT_CONFIG["roles"]}), encoding="utf-8")
    report = harness.run_doctor(root=tmp_path, run_cmd=boom,
                                probe_url=lambda url: None,
                                which=lambda tool: None)
    statuses = {c["name"]: c["status"] for c in report["checks"]}
    assert statuses["target_configs"] == "ok"


def test_run_doctor_structure_never_raises(tmp_path):
    report = harness.run_doctor(root=str(tmp_path / "missing-dir"))
    assert isinstance(report, dict)
    assert isinstance(report["ok"], bool)
    assert isinstance(report["checks"], list) and report["checks"]
    for check in report["checks"]:
        assert set(check) >= {"name", "status", "detail"}
        assert check["status"] in ("ok", "warn", "fail")
    assert isinstance(report["lines"], list) and report["lines"]


def test_main_doctor_cli_branch(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["harness.py", "--doctor"])
    recorded = {}

    def fake_doctor(root=None, **kw):
        recorded["root"] = str(root)
        return {"ok": True, "checks": [], "lines": ["all good", "second line"]}

    monkeypatch.setattr(harness, "run_doctor", fake_doctor)
    with pytest.raises(SystemExit) as exc:
        harness.main(repo_root=tmp_path)
    assert exc.value.code == 0
    assert recorded["root"] == str(tmp_path)
    out = capsys.readouterr().out
    assert "all good" in out and "second line" in out

    monkeypatch.setattr(
        harness, "run_doctor",
        lambda root=None, **kw: {"ok": False, "checks": [], "lines": ["broken"]})
    with pytest.raises(SystemExit) as exc2:
        harness.main(repo_root=tmp_path)
    assert exc2.value.code == 1


# --- Section E: dashboard routes + System Setup UI + setup.sh -----------------

def test_doctor_route_post_and_405(srv, monkeypatch):
    server, _root = srv
    monkeypatch.setattr(
        dashboard, "_doctor_report",
        lambda root: {"ok": True, "checks": [], "lines": ["l1"]})
    status, body = _post(server, "/api/doctor", {})
    assert status == 200 and body["ok"] is True and body["lines"] == ["l1"]
    gstatus, _ = _get(server, "/api/doctor")
    assert gstatus == 405

    def boom(root):
        raise RuntimeError("boom")

    monkeypatch.setattr(dashboard, "_doctor_report", boom)
    status2, _ = _post(server, "/api/doctor", {})
    assert status2 == 502


def test_models_discover_route(srv, monkeypatch):
    server, _root = srv
    monkeypatch.setattr(
        config, "discover_local_models",
        lambda search_dirs=None, probe=None: [
            {"model_id": "m1", "engine": "ollama",
             "source": "endpoint:ollama:11434"}])
    status, body = _post(server, "/api/models/discover", {})
    assert status == 200 and body["models"][0]["model_id"] == "m1"
    status2, _ = _post(server, "/api/models/discover",
                       {"search_dirs": "not-a-list"})
    assert status2 == 400
    status3, _ = _post(server, "/api/models/discover", {"search_dirs": [1]})
    assert status3 == 400
    status4, _ = _post(server, "/api/models/discover", None)
    assert status4 == 400
    gstatus, _ = _get(server, "/api/models/discover")
    assert gstatus == 405


def test_models_apply_preset_route(srv):
    server, root = srv
    status, body = _post(server, "/api/models/apply-preset",
                         {"preset": "ollama"})
    assert status == 200 and body["ok"] is True and body["preset"] == "ollama"
    cfg = config.load_config(str(root / "harness_config.json"))
    assert cfg["single_model_mode"] is True
    assert cfg["roles_mode"] == "auto"
    (root / "harness_config.json").write_text("{corrupt", encoding="utf-8")
    status2, body2 = _post(server, "/api/models/apply-preset",
                           {"preset": "llama_cpp"})
    assert status2 == 200 and body2["preset"] == "llama_cpp"
    cfg2 = config.load_config(str(root / "harness_config.json"))
    assert "8080" in cfg2["single_model"]["url"]
    status3, _ = _post(server, "/api/models/apply-preset", {"preset": "bogus"})
    assert status3 == 400
    status4, _ = _post(server, "/api/models/apply-preset", {})
    assert status4 == 400
    gstatus, _ = _get(server, "/api/models/apply-preset")
    assert gstatus == 405


def test_doctor_ui_and_i18n_markers():
    html = dashboard.index_html()
    assert 'id="doctor-btn"' in html
    assert 'id="doctor-output"' in html
    assert "Check System Setup" in html
    assert "checkSystemSetup(" in html
    assert "/api/doctor" in html
    catalog = dashboard.I18N_CATALOG
    for lang in ("en", "de", "es"):
        for key in ("doctor_btn", "doctor_running", "doctor_fail"):
            assert key in catalog[lang], (lang, key)


def test_setup_sh_present_and_documented():
    script = ROOT / "setup.sh"
    assert script.is_file(), "root setup.sh bootstrap script missing (T68)"
    text = script.read_text(encoding="utf-8")
    proc = subprocess.run(["sh", "-n", str(script)],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "/home/" not in text
    assert "setup.sh" in (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "setup.sh" in (ROOT / "README.md").read_text(encoding="utf-8")


# --- Section F: green-phase coverage drivers (T68 §18) -----------------------

def test_default_probe_success_and_failure():
    """Drives config._default_probe against a live loopback JSON server."""
    import http.server

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"data": [{"id": "probe-hit"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = "http://127.0.0.1:%d/v1/models" % server.server_address[1]
        assert config._default_probe(url) == {"data": [{"id": "probe-hit"}]}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    # closed port -> None, never raises
    assert config._default_probe("http://127.0.0.1:1/v1/models") is None


def test_ticket_test_cap_from_cfg():
    cfg = {"roles": {"implementer": {"context_window": 65536}}}
    assert architect_compiler._ticket_test_cap(cfg) == (5, 8)
    assert architect_compiler._ticket_test_cap({}) == (3, 5)
    assert architect_compiler._ticket_test_cap({"roles": {}}) == (3, 5)
    assert architect_compiler._ticket_test_cap(
        {"roles": {"implementer": {"context_window": 131072}}}) == (8, 12)


def test_doctor_report_seam_default(tmp_path, monkeypatch):
    """Drives the real dashboard._doctor_report seam body (lazy import)."""
    monkeypatch.setattr(harness, "run_doctor",
                        lambda root=None, **kw: {"ok": True, "checks": [],
                                                 "lines": ["x"]})
    out = dashboard._doctor_report(str(tmp_path))
    assert out == {"ok": True, "checks": [], "lines": ["x"]}


def test_compile_project_scales_test_cap_from_cfg(tmp_path):
    """End-to-end: compile_project injects the dynamic cap into stages 2+3."""
    arch_md = (
        "# Demo\n\n"
        "## Overview\nA demo project.\n\n"
        "## Directory Layout\ncore.py\n\n"
        "## Data & Schema Contracts\nNone.\n\n"
        "## Module Boundaries & Exact Function Signatures\n"
        "def func_a() -> int: ...\n\n"
        "## Error Handling & Invariants\nRaise ValueError.\n\n"
        "## Testability Rules\ntmp_path only, no sleeps.\n"
    )
    manifest = {
        "project_name": "demo",
        "tickets": [{
            "id": "T1", "title": "core module", "depends_on": [],
            "scope_files": ["core.py", "tests/test_core.py"],
            "spec_refs": ["ARCHITECTURE.md §3"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_core.py -q",
            "notes": "core.func_a",
        }],
    }
    test_src = "def test_core_passes():\n    assert True\n"
    prompts = []

    def chat(prompt):
        prompts.append(prompt)
        if "produce the project's tasks.json" in prompt:
            return "```json\n" + json.dumps(manifest) + "\n```"
        if "COMPLETE deterministic pytest suite" in prompt:
            return '<file path="tests/test_core.py">\n' + test_src + "</file>"
        return "```markdown\n" + arch_md + "```"

    def run(cmd, cwd, timeout=180):
        return (0, "collected 1 item")

    cfg = {"roles": {"implementer": {"context_window": 65536}}}
    ok, got, errors, written = architect_compiler.compile_project(
        cfg, [], str(tmp_path), chat, run)
    assert ok, errors
    assert got["project_name"] == "demo"
    stage2 = next(p for p in prompts
                  if "produce the project's tasks.json" in p)
    stage3 = next(p for p in prompts
                  if "COMPLETE deterministic pytest suite" in p)
    assert "Write 5-8 tests per new ticket." in stage2
    assert "Write 5-8 tests per new ticket." in stage3
