"""Two-step TDD suite for tickets T31-T32 (ARCHITECTURE.md sections 13.2-13.6).

Committed red up front; stays red until the three-tier architecture
layering (BASE/HARNESS/CUSTOM rule files loaded during Stage 1-3
compilation), the beard-harness self-upgrade auto-detection, the
per-project rules endpoints, and the Studio badge/rules UI land. Pure
compiler checks plus loopback route probes - no sleeps, no network
(section 6.5). The LESSONS.md per-project isolation guards live in
tests/test_invariants.py (T32); this suite covers the layering that
must never leak them.
"""
import copy
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import boa
import config
import dashboard

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def base_url(tmp_path):
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG),
                                  root=str(tmp_path))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _request(method, url, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _script():
    html = dashboard.index_html()
    match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
    assert match, "index_html must contain a <script> block"
    return match.group(1)


# --- T31: three rule files at the repo root --------------------------------

def test_three_rule_files_exist_at_repo_root():
    for name in ("BASE_ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
                 "CUSTOM_ARCHITECTURE.md"):
        path = ROOT / name
        assert path.is_file(), "missing rule file: %s" % name
        assert path.read_text(encoding="utf-8").strip()


def test_base_rules_carry_the_harness_discipline():
    text = (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")
    low = text.lower()
    for anchor in ("two-step tdd", "tmp_path", "time.sleep", "git worktree",
                   "lessons.md", "pytest", "zero"):
        assert anchor in low, "base rules missing anchor: %s" % anchor


def test_harness_rules_encode_self_invariants():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    for module in ("config.py", "boa.py", "repo_map.py", "server_ctl.py",
                   "harness.py", "queue_runner.py", "dashboard.py",
                   "architect_compiler.py"):
        assert module in text
    low = text.lower()
    assert "standard library" in low
    assert "test_invariants.py" in text
    assert "<script>" in text
    assert "lessons.md" in low and "per-project" in low


def test_custom_seed_is_not_stdlib_only():
    text = (ROOT / "CUSTOM_ARCHITECTURE.md").read_text(encoding="utf-8")
    low = text.lower()
    for anchor in ("tech stack", "naming", "domain", "lessons.md"):
        assert anchor in low, "custom seed missing anchor: %s" % anchor
    assert "100% python standard library" not in low

# --- T31: self-upgrade auto-detection --------------------------------------

def test_detect_harness_self_target_repo_root():
    assert ac.detect_harness_self_target(str(ROOT)) is True


def test_detect_harness_self_target_sentinels_and_name(tmp_path):
    assert ac.detect_harness_self_target(str(tmp_path)) is False
    assert ac.detect_harness_self_target(str(tmp_path / "missing")) is False
    # T64 (§14.17): ALL three sentinels are required - a project that
    # shares a single helper module name is never a self-target.
    (tmp_path / "boa.py").write_text("# sentinel\n", encoding="utf-8")
    assert ac.detect_harness_self_target(str(tmp_path)) is False
    (tmp_path / "architect_compiler.py").write_text("# sentinel\n",
                                                    encoding="utf-8")
    assert ac.detect_harness_self_target(str(tmp_path)) is False
    (tmp_path / "server_ctl.py").write_text("# sentinel\n", encoding="utf-8")
    assert ac.detect_harness_self_target(str(tmp_path)) is True
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ac.detect_harness_self_target(str(empty)) is False
    assert ac.detect_harness_self_target(str(empty),
                                         project_name="beard-harness") is True


# --- T31: layer injection into the Stage 1-3 prompt builders ---------------

def _layers(**kw):
    base = {"base": "BASE-CANARY", "harness": None, "custom": None}
    base.update(kw)
    return base


def test_stage_prompt_builders_inject_layer_rules():
    layers = _layers(harness="HARNESS-CANARY", custom="CUSTOM-CANARY")
    prompts = (
        ac.build_architecture_prompt("idea", layers=layers),
        ac.build_tasks_prompt("arch", "idea", layers=layers),
        ac.build_tests_prompt("arch", {"tickets": []}, layers=layers),
    )
    for prompt in prompts:
        assert "<base_architecture_rules>" in prompt
        assert "BASE-CANARY" in prompt
        assert "<harness_architecture_rules>" in prompt
        assert "HARNESS-CANARY" in prompt
        assert "<custom_project_rules>" in prompt
        assert "CUSTOM-CANARY" in prompt


def test_stage_prompt_builders_default_to_no_layers():
    prompts = (
        ac.build_architecture_prompt("idea"),
        ac.build_tasks_prompt("arch", "idea"),
        ac.build_tests_prompt("arch", {"tickets": []}),
    )
    for prompt in prompts:
        assert "<base_architecture_rules>" not in prompt
        assert "<harness_architecture_rules>" not in prompt
        assert "<custom_project_rules>" not in prompt
    partial = ac.build_architecture_prompt("idea", layers=_layers())
    assert "BASE-CANARY" in partial
    assert "<harness_architecture_rules>" not in partial
    assert "<custom_project_rules>" not in partial


def test_custom_rules_are_clipped():
    layers = _layers(custom="C" * 12000)
    prompt = ac.build_architecture_prompt("idea", layers=layers)
    assert boa.MIDDLE_SEPARATOR in prompt
    assert "C" * 12000 not in prompt
    assert "C" * 8000 in prompt

# --- T31: compile_project end-to-end layer injection ------------------------

_STAGE1 = (
    "```markdown\n"
    "# Demo\n\n## Overview\nA demo.\n\n## Directory Layout\ncore.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\ndef f() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
    "```"
)
_STAGE2 = (
    "```json\n" + json.dumps({
        "project_name": "layers-demo",
        "tickets": [{"id": "T1", "title": "t", "depends_on": [],
                     "scope_files": ["a.py"], "spec_refs": [], "notes": "n",
                     "verify_cmd":
                         ".venv/bin/python -m pytest tests/test_a.py -q"}],
    }) + "```"
)
_STAGE3 = '<file path="tests/test_a.py">\ndef test_a():\n    assert True\n</file>'
_LAYER_CFG = {"runtime": {"cmd_timeout_sec": 60},
              "verify": {"sanity_collect_cmd": "true"}}


def _fake_run(cmd, cwd, timeout=180):
    return (0, "ok")


def _chat_recorder(seen):
    def chat(prompt):
        text = str(prompt)
        seen.append(text)
        if "COMPLETE deterministic pytest suite" in text:
            return _STAGE3
        if "produce the project's tasks.json" in text:
            return _STAGE2
        return _STAGE1
    return chat


def test_compile_project_injects_layers_by_target(tmp_path):
    seen = []
    ok, _manifest, errors, _written = ac.compile_project(
        _LAYER_CFG, "idea", str(tmp_path), _chat_recorder(seen),
        run_cmd=_fake_run)
    assert ok is True, errors
    assert len(seen) == 3
    for prompt in seen:
        assert "<base_architecture_rules>" in prompt
        assert "<harness_architecture_rules>" not in prompt  # foreign target
    (tmp_path / "CUSTOM_ARCHITECTURE.md").write_text("CUSTOM-CANARY\n",
                                                     encoding="utf-8")
    seen.clear()
    ok, _m, errors, _w = ac.compile_project(
        _LAYER_CFG, "idea", str(tmp_path), _chat_recorder(seen),
        run_cmd=_fake_run)
    assert ok is True, errors
    for prompt in seen:
        assert "<custom_project_rules>" in prompt
        assert "CUSTOM-CANARY" in prompt
    seen.clear()
    ok, _m, errors, _w = ac.compile_project(
        _LAYER_CFG, "idea", str(tmp_path), _chat_recorder(seen),
        run_cmd=_fake_run, custom_architecture="")
    assert ok is True, errors
    for prompt in seen:
        assert "<custom_project_rules>" not in prompt


def test_compile_project_self_target_activates_harness_rules(tmp_path):
    # T64 (§14.17): the self-target sentinel gate needs all three files.
    for name in ("boa.py", "architect_compiler.py", "server_ctl.py"):
        (tmp_path / name).write_text("# sentinel\n", encoding="utf-8")
    seen = []
    ok, _m, errors, _w = ac.compile_project(
        _LAYER_CFG, "idea", str(tmp_path), _chat_recorder(seen),
        run_cmd=_fake_run)
    assert ok is True, errors
    for prompt in seen:
        assert "<harness_architecture_rules>" in prompt


def test_resolve_custom_architecture_prefers_dest_then_source(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    src = tmp_path / "src"
    src.mkdir()
    assert ac.resolve_custom_architecture(str(dest), str(src)) == ""
    (dest / "CUSTOM_ARCHITECTURE.md").write_text("DEST-RULES\n",
                                                 encoding="utf-8")
    (src / "CUSTOM_ARCHITECTURE.md").write_text("SRC-RULES\n", encoding="utf-8")
    assert ac.resolve_custom_architecture(str(dest), str(src)) == "DEST-RULES\n"
    (dest / "CUSTOM_ARCHITECTURE.md").unlink()
    assert ac.resolve_custom_architecture(str(dest), str(src)) == "SRC-RULES\n"
    assert ac.resolve_custom_architecture(str(dest)) == ""


def test_load_custom_seed_matches_root_template():
    seed = ac.load_custom_seed()
    assert seed.strip()
    assert "LESSONS.md" in seed
    assert "100% Python standard library" not in seed.lower()

# --- T31: detect-self + custom-architecture routes --------------------------

def test_detect_self_endpoint(base_url, tmp_path):
    url = base_url + "/api/architect/detect-self"
    status, body = _request("POST", url, {"target_path": str(ROOT)})
    assert status == 200 and body == {"self_target": True}
    status, body = _request("POST", url, {"target_path": str(tmp_path)})
    assert status == 200 and body == {"self_target": False}
    status, body = _request("POST", url, {})
    assert status == 400 and "error" in body
    status, body = _request("POST", url, "notadict")
    assert status == 400 and "error" in body
    status, body = _request("GET", url)
    assert status == 405 and body["error"] == "method not allowed"


def test_custom_architecture_read_endpoint(base_url, tmp_path):
    status, body = _request(
        "POST", base_url + "/api/architect/custom-architecture",
        {"target_path": str(tmp_path)})
    assert status == 200 and body["ok"] is True
    assert body["exists"] is False and body["seed"] is True
    assert body["content"].strip()
    assert "LESSONS.md" in body["content"]


def test_custom_architecture_write_roundtrip(base_url, tmp_path):
    url = base_url + "/api/architect/custom-architecture"
    status, body = _request("POST", url, {"target_path": str(tmp_path),
                                          "action": "write",
                                          "content": "MY-RULES\n"})
    assert status == 200 and body["ok"] is True
    assert body["written"] == "CUSTOM_ARCHITECTURE.md"
    rules = tmp_path / "CUSTOM_ARCHITECTURE.md"
    assert rules.is_file()
    assert rules.read_text(encoding="utf-8") == "MY-RULES\n"
    status, body = _request("POST", url, {"target_path": str(tmp_path),
                                          "action": "read"})
    assert status == 200 and body["exists"] is True
    assert body["content"] == "MY-RULES\n" and body["seed"] is False


def test_custom_architecture_bad_shapes(base_url, tmp_path):
    url = base_url + "/api/architect/custom-architecture"
    for payload in ({}, {"target_path": str(tmp_path), "action": "write"},
                    {"target_path": str(tmp_path / "missing")},
                    {"target_path": 5}, "notadict",
                    {"target_path": str(tmp_path), "action": "nuke"}):
        status, body = _request("POST", url, payload)
        assert status == 400, payload
        assert "error" in body
    status, body = _request("GET", url)
    assert status == 405 and body["error"] == "method not allowed"


def test_custom_architecture_502_on_seam_failure(monkeypatch, base_url,
                                                 tmp_path):
    def boom(payload):
        raise OSError("disk on fire")

    monkeypatch.setattr(dashboard, "architect_custom_architecture", boom)
    status, body = _request(
        "POST", base_url + "/api/architect/custom-architecture",
        {"target_path": str(tmp_path)})
    assert status == 502 and "error" in body


# --- T31: Studio badge + project-rules UI ------------------------------------

def test_self_badge_marker_present_and_hidden():
    html = dashboard.index_html()
    assert "Self-upgrade detected — beard-harness strict rules active" in html
    match = re.search(r'<div id="self-badge"[^>]*>', html)
    assert match and "display:none" in match.group(0)


def test_custom_rules_ui_markers():
    html = dashboard.index_html()
    for marker in ('id="custom-arch"', 'id="custom-arch-apply"',
                   'id="custom-arch-output"', "Load Rules", "Save Rules",
                   "Use my project rules when building"):
        assert marker in html, "missing marker: %s" % marker


def test_custom_rules_js_wired():
    script = _script()
    for fn in ("detectSelfTarget", "loadCustomRules", "saveCustomRules"):
        assert ("function %s(" % fn) in script, "missing handler: %s" % fn
    assert 'fetch("/api/architect/detect-self"' in script
    assert 'fetch("/api/architect/custom-architecture"' in script
    assert re.search(
        r'custom_rules:\s*document\.getElementById\("custom-arch-apply"\)'
        r'\.checked', script)


# --- T31: the selectable-rules toggle reaches the compiler branch ------------

def test_conditional_custom_rules_branch(monkeypatch):
    calls = []

    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None,
                          **kw):
        calls.append(kw)
        return {"ok": True, "mode": "in_place", "target": "/x", "source": "/x",
                "branch": None, "backup_dir": None, "backed_up": [],
                "written": [], "errors": [], "merged": False}

    monkeypatch.setattr(ac, "compile_project_continuation", fake_continuation)
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    dashboard.architect_compile({"transcript": "idea", "target_path": "/x"})
    dashboard.architect_compile({"transcript": "idea", "target_path": "/x",
                                 "custom_rules": False})
    assert calls == [{}, {"custom_rules": False}]