"""v3.6 T41 red suite: interactive scope expansion + morning-report
next-step prompt handoff (ARCHITECTURE.md §17.1-§17.2).

Two-Step TDD: committed red before architect_compiler.expand_architecture_scope,
harness.write_morning_report, dashboard.architect_expand_scope, the
/api/architect/expand-scope + /api/morning-prompt routes, extract_next_step_prompt
and the Expand Project Scope / morning-prompt UI land.
"""
import copy
import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness
import write_guard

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


def _git_repo(tmp_path, extra_files=None):
    repo = tmp_path / "target"
    repo.mkdir()
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    for rel, body in (extra_files or {}).items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    def git(*args):
        proc = subprocess.run(["git", *args], cwd=str(repo),
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    git("init", "-b", "main")
    git("config", "user.email", "test@test.local")
    git("config", "user.name", "test")
    git("add", "-A")
    git("commit", "-m", "seed")
    return repo


GOOD_ARCH = "\n".join([
    "# Expanded Architecture", "",
    "## Overview", "The project greets and now also fares users.", "",
    "## Directory Layout", "src/ and tests/.", "",
    "## Data & Schema Contracts", "None.", "",
    "## Module Boundaries & Exact Function Signatures",
    "greet(name) -> str; farewell(name) -> str", "",
    "## Error Handling & Invariants", "Raises ValueError on empty name.", "",
    "## Testability Rules", "Pure functions; tmp_path only.", ""])

GOOD_MANIFEST = {"project_name": "demo", "tickets": [
    {"id": "T1", "title": "greet", "depends_on": [],
     "scope_files": ["src/greet.py"],
     "verify_cmd": ".venv/bin/python -m pytest tests/test_greet.py -q",
     "notes": "greet returns hello", "spec_refs": ["ARCHITECTURE.md"]},
    {"id": "T2", "title": "farewell", "depends_on": ["T1"],
     "scope_files": ["src/farewell.py"],
     "verify_cmd": ".venv/bin/python -m pytest tests/test_farewell.py -q",
     "notes": "farewell returns goodbye", "spec_refs": ["ARCHITECTURE.md"]}]}

EXPANSION_CHAT_OUT = (
    '<file path="ARCHITECTURE.md">\n' + GOOD_ARCH + "\n</file>\n"
    '<file path="tasks.json">\n' + json.dumps(GOOD_MANIFEST) + "\n</file>\n"
)


@pytest.fixture()
def target_repo(tmp_path):
    """A git-repo target with an existing architecture + manifest."""
    return _git_repo(tmp_path, extra_files={
        "ARCHITECTURE.md": "# Old\n\n## Overview\nOld overview.\n",
        "tasks.json": json.dumps({"project": "demo", "description": "d",
                                  "tickets": []}),
    })


# --------------------------------------------------------------------------
# architect_compiler.expand_architecture_scope
# --------------------------------------------------------------------------

def test_expand_scope_isolates_validates_and_merges(target_repo):
    original = (target_repo / "ARCHITECTURE.md").read_text(encoding="utf-8")
    seen = {}

    def chat(prompt, **kwargs):
        # while the chat seam runs, the source checkout must be untouched
        seen["arch_during"] = (target_repo / "ARCHITECTURE.md").read_text(
            encoding="utf-8")
        seen["prompt"] = prompt
        return EXPANSION_CHAT_OUT

    result = ac.expand_architecture_scope(str(target_repo),
                                          "add a farewell feature", chat)
    assert result["ok"] is True
    assert result["merged"] is True
    assert "ARCHITECTURE.md" in result["written"]
    assert "tasks.json" in result["written"]
    assert result["backup_dir"]  # guarded backup happened
    assert seen["arch_during"] == original  # worktree isolation held
    assert "farewell feature" in seen["prompt"]  # ideas reached the planner
    merged_arch = (target_repo / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "farewell" in merged_arch
    merged_manifest = json.loads((target_repo / "tasks.json").read_text(
        encoding="utf-8"))
    assert [t["id"] for t in merged_manifest["tickets"]] == ["T1", "T2"]
    # workflow worktree cleaned up
    wts = subprocess.run(["git", "worktree", "list"], cwd=str(target_repo),
                         capture_output=True, text=True).stdout
    assert "compile-" not in wts


def test_expand_scope_invalid_output_reports_errors(target_repo):
    bad_arch = "# Bad\n\n## Overview\nno sections\n"
    chat_out = ('<file path="ARCHITECTURE.md">\n' + bad_arch + "\n</file>\n")

    def chat(prompt, **kwargs):
        return chat_out

    result = ac.expand_architecture_scope(str(target_repo), "ideas", chat)
    assert result["ok"] is False
    assert result["errors"]
    assert result["merged"] is False
    # the source checkout is untouched
    assert (target_repo / "ARCHITECTURE.md").read_text(
        encoding="utf-8").startswith("# Old")


def test_expand_scope_guard_blocks_before_any_write(target_repo, monkeypatch):
    def _blocked():
        raise write_guard.WriteGuardError("gate failed")
    monkeypatch.setattr(write_guard, "assert_write_guard_verified", _blocked)
    with pytest.raises(write_guard.WriteGuardError):
        ac.expand_architecture_scope(str(target_repo), "ideas",
                                     lambda p, **kw: EXPANSION_CHAT_OUT)


# --------------------------------------------------------------------------
# dashboard routes: /api/architect/expand-scope + /api/morning-prompt
# --------------------------------------------------------------------------

def test_expand_scope_route_shapes(base_url, monkeypatch):
    # 400 on an empty payload (live-probe safety: never 404/405/500)
    status, body = _request("POST", base_url + "/api/architect/expand-scope", {})
    assert status == 400
    assert body.get("status") == 400
    # 200 happy path through the stubbed seam
    monkeypatch.setattr(dashboard, "architect_expand_scope",
                        lambda payload, cfg=None: {"ok": True,
                                                   "written": ["ARCHITECTURE.md"],
                                                   "merged": True})
    status, body = _request("POST", base_url + "/api/architect/expand-scope",
                            {"target_path": "/tmp/x", "ideas": "add dark mode"})
    assert status == 200
    assert body["ok"] is True
    # 423 on a write-guard refusal
    def _blocked(payload, cfg=None):
        raise write_guard.WriteGuardError("gate failed")
    monkeypatch.setattr(dashboard, "architect_expand_scope", _blocked)
    status, body = _request("POST", base_url + "/api/architect/expand-scope",
                            {"target_path": "/tmp/x", "ideas": "x"})
    assert status == 423
    assert body["write_guard_blocked"] is True


def test_morning_prompt_route_empty_then_extracted(base_url, tmp_path):
    status, body = _request("GET", base_url + "/api/morning-prompt")
    assert status == 200
    assert body == {"prompt": ""}
    report = ("# Morning Report\n\n## Run Summary\nx\n\n"
              "## Next-Step Upgrade & Polish Prompt\n\n"
              "CLINE_PROMPT\ndo the thing\n\n## Other\ny\n")
    (tmp_path / "MORNING_REPORT.md").write_text(report, encoding="utf-8")
    status, body = _request("GET", base_url + "/api/morning-prompt")
    assert status == 200
    assert "do the thing" in body["prompt"]
    assert "## Other" not in body["prompt"]


def test_extract_next_step_prompt_is_pure():
    md = ("## A\nx\n\n## Next-Step Upgrade & Polish Prompt\n\n"
          "line1\nline2\n\n## B\ny\n")
    out = dashboard.extract_next_step_prompt(md)
    assert "line1" in out and "line2" in out
    assert "## B" not in out
    assert dashboard.extract_next_step_prompt("no section here") == ""
    assert dashboard.extract_next_step_prompt("") == ""


# --------------------------------------------------------------------------
# harness.write_morning_report + the next-step prompt handoff
# --------------------------------------------------------------------------

def _report_cfg():
    return {"clipping": {"result_tail": 2000, "doc_head": 9000},
            "runtime": {"chat_timeout_sec": 30},
            "roles": {"planner_and_triage": {
                "url": "http://plan/v1/chat/completions",
                "model": "plan-model", "temperature": 0.35}}}


PLANNER_PROMPT_OUT = """## Code Improvements & Refactoring
- tighten the loader
- simplify the compiler
## Intuitively Missed Features
- add a dark mode
- add export to CSV
- add keyboard shortcuts
## Visual & General UX Polish
- improve the empty states
"""


def test_write_morning_report_sections_and_prompt(tmp_path, monkeypatch):
    manifest = {"project": "p", "description": "d", "tickets": [
        {"id": "T1", "title": "a", "status": "done", "result": "Passed"},
        {"id": "T2", "title": "b", "status": "blocked", "result": "boom"},
        {"id": "T3", "title": "c", "status": "skipped_dep", "result": ""},
    ]}
    (tmp_path / "LESSONS.md").write_text(
        "- [T1] keep tests hermetic\n", encoding="utf-8")
    state = {"rounds": [{"round": 1, "base_sha": "abc1234",
                         "done_expanding": False,
                         "stages": {"plan": "ok", "review": "ok",
                                    "act": "T39", "test": "1 passed",
                                    "review_tests": "ok"},
                         "tickets": ["T39"]}]}
    (tmp_path / harness.EXPANSION_STATE_FILE).write_text(
        json.dumps(state), encoding="utf-8")
    prompts = []

    def fake_chat(url, model, messages, **kw):
        prompts.append(messages)
        return PLANNER_PROMPT_OUT

    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    harness.write_morning_report(_report_cfg(), tmp_path, manifest,
                                 "agent/overnight-x")
    text = (tmp_path / "MORNING_REPORT.md").read_text(encoding="utf-8")
    assert "Morning Report" in text
    # run summary counts
    assert "done" in text and "blocked" in text
    # expansion trace + checkpoint
    assert "expansion_round_1_base" in text
    assert "abc1234" in text
    for stage in harness.EXPANSION_LIFECYCLE:
        assert stage in text
    # next-step section present, capped at 5 items, categories honored
    assert "Next-Step Upgrade & Polish Prompt" in text
    section = dashboard.extract_next_step_prompt(text)
    assert "CLINE_PROMPT" in section
    bullets = [ln for ln in section.splitlines() if ln.startswith("- ")]
    assert 3 <= len(bullets) <= 5
    assert any("dark mode" in b for b in bullets)
    # the planner saw the blocked ticket and the LESSONS rejection, not T1's result
    prompt_text = str(prompts[-1])
    assert "T2" in prompt_text
    assert "keep tests hermetic" in prompt_text


def test_write_morning_report_falls_back_without_planner(tmp_path, monkeypatch):
    manifest = {"project": "p", "description": "d", "tickets": [
        {"id": "T2", "title": "b", "status": "blocked", "result": "boom"},
    ]}

    def _boom(*a, **kw):
        raise RuntimeError("planner offline")

    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "chat_completion", _boom)
    harness.write_morning_report(_report_cfg(), tmp_path, manifest,
                                 "agent/overnight-x")
    text = (tmp_path / "MORNING_REPORT.md").read_text(encoding="utf-8")
    assert "Next-Step Upgrade & Polish Prompt" in text
    section = dashboard.extract_next_step_prompt(text)
    assert "T2" in section  # deterministic fallback lists the blocked ticket


def test_write_morning_report_generic_fallback_without_blocked(tmp_path,
                                                               monkeypatch):
    manifest = {"project": "p", "description": "d",
                "tickets": [{"id": "T1", "title": "a", "status": "done",
                             "result": "Passed"}]}
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)

    def _boom(*a, **kw):
        raise RuntimeError("planner offline")

    monkeypatch.setattr(harness, "chat_completion", _boom)
    harness.write_morning_report(_report_cfg(), tmp_path, manifest,
                                 "agent/overnight-x")
    text = (tmp_path / "MORNING_REPORT.md").read_text(encoding="utf-8")
    section = dashboard.extract_next_step_prompt(text)
    bullets = [ln for ln in section.splitlines() if ln.startswith("- ")]
    assert len(bullets) == 1  # one generic polish item


# --------------------------------------------------------------------------
# dashboard UI markers for the handoff
# --------------------------------------------------------------------------

def test_dashboard_expansion_and_prompt_markers():
    html = dashboard.index_html()
    for marker in ('id="expand-scope-input"', 'id="expand-scope-target"',
                   'id="expand-scope-btn"', 'id="expand-scope-output"',
                   'id="morning-prompt-box"', "copyMorningPrompt",
                   "sendToExpandScope", "expandProjectScope"):
        assert marker in html, f"missing UI marker: {marker}"
    # both prompt boxes carry the Send-to-Expand-Scope handoff button
    assert html.count("sendToExpandScope(") >= 3  # 2 buttons + 1 definition
    assert 'id="report-card"' in html  # the morning card still exists


def test_new_route_literals_registered_in_source():
    src = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    assert '"/api/architect/expand-scope"' in src
    assert '"/api/morning-prompt"' in src