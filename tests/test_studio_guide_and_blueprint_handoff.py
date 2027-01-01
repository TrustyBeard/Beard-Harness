"""Two-step TDD suite for ticket T70 (ARCHITECTURE.md §20 / HARNESS §29).

The studio_guide sidekick resolver, the strict Two-Step TDD prompt
generator + /api/architect/format-prompt, the approveAndBuild one-click
continuity pins, and the seamless blueprint auto-merge handoff
(sanitize -> bypass merge -> worktree remove -> queue + spawn).

Hermetic: real-git tmp repos with a hermetic git identity, loopback HTTP
(127.0.0.1:0), recording spy over real subprocess git calls, monkeypatched
seams. No sleeps; no external network.
"""
import copy
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard
import write_guard
import architect_compiler as ac

GUIDE_MODELS = [{"model_id": "llama3:8b", "engine": "ollama",
                 "context_window": 8192, "supports_vision": None,
                 "source": "endpoint:ollama:11434"}]

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Beard Harness Test",
    "GIT_AUTHOR_EMAIL": "test@harness.invalid",
    "GIT_COMMITTER_NAME": "Beard Harness Test",
    "GIT_COMMITTER_EMAIL": "test@harness.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


@pytest.fixture(autouse=True)
def _hermetic_git_env(monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)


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


def _js_fn(name):
    script = _script()
    match = re.search(r"function %s\(\)\s*\{(.*?)\n\}" % name,
                      script, re.DOTALL)
    assert match, "function %s not found in the script block" % name
    return match.group(1)


def _git(cwd, *args):
    proc = subprocess.run(["git"] + list(args), cwd=str(cwd),
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _head(cwd):
    return _git(cwd, "rev-parse", "HEAD")


def _spy_run(calls):
    def spy(cmd, cwd, timeout=180):
        calls.append([str(c) for c in cmd])
        proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                              capture_output=True, text=True, timeout=timeout)
        out = proc.stdout or ""
        if proc.returncode != 0 and proc.stderr:
            out = (out + "\n" + proc.stderr).strip()
        return proc.returncode, out
    return spy


def _make_blueprint_repo(tmp_path, name="proj", branch="agent/compile-x"):
    """A clean main branch + an agent blueprint branch carrying raw
    machine-fact literals in both handoff artifacts. The literal is
    synthesized (string concatenation) so this test file itself stays
    hygiene-clean."""
    machine_home = "/home/" + "machineowner"
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "ARCHITECTURE.md").write_text("# arch base\n", encoding="utf-8")
    (repo / ".harness_approved_plan.md").write_text("plan base\n",
                                                    encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", branch)
    (repo / "ARCHITECTURE.md").write_text(
        "# arch agent\nhome: " + machine_home + "/proj\n", encoding="utf-8")
    (repo / ".harness_approved_plan.md").write_text(
        "agent plan\nhome: " + machine_home + "/plan\n", encoding="utf-8")
    (repo / "core.py").write_text("CORE = True\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "agent blueprint")
    _git(repo, "checkout", "main")
    return repo

# --- Section A: studio_guide sidekick resolver --------------------------------

def test_resolve_studio_guide_auto_small_model():
    """auto mode + a discovered endpoint model <= 32768 ctx -> guide."""
    guide = config.resolve_studio_guide({"roles_mode": "auto"},
                                        models=GUIDE_MODELS)
    assert isinstance(guide, dict)
    assert guide["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert guide["model"] == "llama3:8b"
    assert guide["temperature"] == config.STUDIO_GUIDE["temperature"]
    assert guide["managed_by_harness"] is False


def test_resolve_studio_guide_role_context_source():
    """A configured role with a small context_window feeds the guide too."""
    cfg = {"roles_mode": "auto", "roles": {
        "implementer": {"context_window": 16384,
                        "url": "http://127.0.0.1:8081/v1/chat/completions",
                        "model": "small-local"},
        "planner_and_triage": {"context_window": 131072,
                               "url": "http://127.0.0.1:8080/v1/chat/completions",
                               "model": "big-local"}}}
    guide = config.resolve_studio_guide(cfg, models=[])
    assert guide["url"] == "http://127.0.0.1:8081/v1/chat/completions"
    assert guide["model"] == "small-local"
    cfg2 = {"roles_mode": "auto", "roles": {
        "implementer": {"context_window": 32768, "model": "m2",
                        "managed": {"port": 8082}}}}
    guide2 = config.resolve_studio_guide(cfg2, models=[])
    assert guide2["url"] == "http://127.0.0.1:8082/v1/chat/completions"


def test_resolve_studio_guide_idle_missing_falls_back():
    """No small model anywhere -> None (the caller falls back)."""
    auto = {"roles_mode": "auto"}
    assert config.resolve_studio_guide(auto, models=[]) is None
    big = [{"model_id": "big", "context_window": 131072,
            "source": "endpoint:x:1234"}]
    assert config.resolve_studio_guide(auto, models=big) is None
    dir_model = [{"model_id": "dir-m", "context_window": 8192,
                  "source": "dir:/home/x/models.json"}]
    assert config.resolve_studio_guide(auto, models=dir_model) is None
    junk = [None, "x", 42, {"model_id": "", "context_window": 8192,
                            "source": "endpoint:x:1"},
            {"model_id": "m", "context_window": "8192",
             "source": "endpoint:x:1"},
            {"model_id": "m", "context_window": 8192,
             "source": "endpoint:x:notaport"}]
    assert config.resolve_studio_guide(auto, models=junk) is None


def test_resolve_studio_guide_manual_no_override():
    cfg = {"roles_mode": "manual", "roles": {
        "implementer": {"context_window": 4096, "url": "u", "model": "m"}}}
    assert config.resolve_studio_guide(cfg, models=GUIDE_MODELS) is None
    assert config.resolve_studio_guide({"roles_mode": None},
                                       models=GUIDE_MODELS) is None
    assert config.resolve_studio_guide({}, models=GUIDE_MODELS) is None


def test_studio_guide_constants_and_never_raises():
    assert set(config.DEFAULT_CONFIG["roles"]) == {
        "implementer", "planner_and_triage", "deep_audit", "visual_qa"}
    assert "studio_guide" not in config.DEFAULT_CONFIG["roles"]
    assert config.STUDIO_GUIDE_ROLE == "studio_guide"
    assert config.STUDIO_GUIDE_MAX_CONTEXT == 32768
    assert "url" not in config.STUDIO_GUIDE
    assert "model" not in config.STUDIO_GUIDE
    for bad in (None, "x", 42, [], {"roles_mode": "auto"}):
        assert config.resolve_studio_guide(bad, models=[]) is None


# --- Section B: strict TDD prompt generator + format-prompt -------------------

def test_build_strict_tdd_prompt_shape():
    layers = {"base": "BASE RULE TEXT", "harness": "HARNESS RULE TEXT"}
    prompt = ac.build_strict_tdd_prompt("Build a CLI todo app", layers)
    assert "<strict_tdd_request>" in prompt
    assert "Build a CLI todo app" in prompt
    assert "<base_architecture_rules>" in prompt
    assert "BASE RULE TEXT" in prompt
    assert "<harness_architecture_rules>" in prompt
    assert "HARNESS RULE TEXT" in prompt
    assert "<file_inspection_tools>" in prompt
    assert "## RED Suite Design" in prompt
    assert "## GREEN Plan" in prompt
    assert "## Gates" in prompt
    assert "<workspace_read_result>" not in prompt


def test_build_strict_tdd_prompt_read_results():
    prompt = ac.build_strict_tdd_prompt("idea", None,
                                        read_results=["core.py: def f(): ..."])
    assert "<workspace_read_result>" in prompt
    assert "core.py" in prompt
    str_prompt = ac.build_strict_tdd_prompt("idea", None,
                                            read_results="raw text")
    assert "<workspace_read_result>" in str_prompt
    for empty in (None, [], "", "   "):
        p = ac.build_strict_tdd_prompt("idea", None, read_results=empty)
        assert "<workspace_read_result>" not in p
    # garbage request degrades, never raises
    assert "## Gates" in ac.build_strict_tdd_prompt(None, None)


def test_strict_tdd_prompt_plan_card_compat():
    prompt = ac.build_strict_tdd_prompt(
        "Build a notes CLI with tests/test_notes.py", {"base": "BASE RULE TEXT"})
    out = ac.distill_approved_plan([{"role": "user", "content": prompt}])
    assert isinstance(out, str) and out.startswith("# Approved Plan")
    # frozen ARCHITECT_SYSTEM_PROMPT substrings stay untouched
    low = ac.ARCHITECT_SYSTEM_PROMPT.lower()
    assert "base_architecture.md section 10" in low
    assert "base_architecture.md sections 11 through 13" in low


def test_format_prompt_route_and_ui(base_url, monkeypatch):
    monkeypatch.setattr(dashboard, "architect_format_prompt",
                        lambda payload: {"ok": True, "prompt": "P"})
    status, body = _request("POST", base_url + "/api/architect/format-prompt",
                            {"request": "Build X"})
    assert status == 200 and body["prompt"] == "P"
    status, _ = _request("POST", base_url + "/api/architect/format-prompt", {})
    assert status == 400
    status, _ = _request("POST", base_url + "/api/architect/format-prompt",
                         {"request": 5})
    assert status == 400

    def boom(payload):
        raise RuntimeError("seam down")

    monkeypatch.setattr(dashboard, "architect_format_prompt", boom)
    status, _ = _request("POST", base_url + "/api/architect/format-prompt",
                         {"request": "x"})
    assert status == 502
    status, _ = _request("GET", base_url + "/api/architect/format-prompt")
    assert status == 405
    html = dashboard.index_html()
    assert 'id="format-prompt-btn"' in html
    assert 'id="format-prompt-output"' in html
    assert "formatPrompt(" in html
    catalog = dashboard.I18N_CATALOG
    for lang in ("en", "de", "es"):
        for key in ("format_prompt_btn", "format_prompt_running",
                    "format_prompt_fail"):
            assert key in catalog[lang], (lang, key)


def test_format_prompt_seam_body(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "_require_config", lambda: {})
    out = dashboard.architect_format_prompt(
        {"request": "Build a CLI todo app", "target_path": str(tmp_path)})
    assert out["ok"] is True
    assert "## RED Suite Design" in out["prompt"]
    assert "Build a CLI todo app" in out["prompt"]
    with pytest.raises(ValueError):
        dashboard.architect_format_prompt("not-a-dict")
    with pytest.raises(ValueError):
        dashboard.architect_format_prompt({"request": "  "})


# --- Section C: approveAndBuild one-click continuity --------------------------

def test_approve_chain_js_frozen():
    script = _script()
    html = dashboard.index_html()
    approve = _js_fn("approvePlan")
    assert "approveAndBuild()" in approve
    aab = _js_fn("approveAndBuild")
    assert '"/api/architect/approve-plan"' in aab
    assert "compileProject()" in aab
    assert aab.index("/api/architect/approve-plan") < aab.index("compileProject()")
    assert 'onclick="approvePlan()"' in html
    assert 'onclick="compileProject()"' in html
    assert re.search(r"function compileProject\(\)", script)
    assert script.count("chatHistory = []") == 2  # T56 frozen pin


def test_compile_project_handoff_order():
    script = _script()
    cp = _js_fn("compileProject")
    assert 'indexOf("agent/compile-")' in cp
    assert "handoffCompiledBlueprint(" in cp
    assert cp.index("handoffCompiledBlueprint(") < cp.index("enqueueProject()")
    match = re.search(
        r"async function handoffCompiledBlueprint\((.*?)\)\s*\{(.*?)\n\}",
        script, re.DOTALL)
    assert match, "handoffCompiledBlueprint must exist"
    body = match.group(2)
    assert '"/api/architect/handoff"' in body
    assert "project_path" in body and "worktree_path" in body


def test_one_click_no_second_click_regression():
    cp = _js_fn("compileProject")
    assert cp.count('"/api/architect/compile"') == 1
    assert "confirm(" not in cp
    for stage in ("Stage 1 - Architecture", "Stage 2 - Task Plan",
                  "Stage 3 - Red Tests"):
        assert stage in cp
    assert _js_fn("approveAndBuild").count("compileProject()") == 1


# --- Section D: blueprint auto-merge handoff -----------------------------------

def test_merge_bypass_flag_opt_in(tmp_path):
    """The bypass is opt-in: no flag / False -> frozen block; True -> merge."""
    repo_a = _make_blueprint_repo(tmp_path, name="a")
    pre = _head(repo_a)
    r = dashboard.merge_completed_build(
        {"project_path": str(repo_a), "test_cmd": "false"},
        run_cmd=_spy_run([]), root=str(tmp_path))
    assert r["ok"] is False and "not passing" in r["error"].lower()
    assert _head(repo_a) == pre
    repo_b = _make_blueprint_repo(tmp_path, name="b")
    r = dashboard.merge_completed_build(
        {"project_path": str(repo_b), "test_cmd": "false",
         "blueprint_bypass": False},
        run_cmd=_spy_run([]), root=str(tmp_path))
    assert r["ok"] is False
    repo_c = _make_blueprint_repo(tmp_path, name="c")
    r = dashboard.merge_completed_build(
        {"project_path": str(repo_c), "test_cmd": "false",
         "blueprint_bypass": True},
        run_cmd=_spy_run([]), root=str(tmp_path))
    assert r["ok"] is True and r["gate"] == "bypassed"
    assert (repo_c / "core.py").is_file()


def test_handoff_sanitizes_merges_and_removes_worktree(tmp_path, monkeypatch):
    repo = _make_blueprint_repo(tmp_path)
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", str(wt), "agent/compile-x")
    calls = []
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner",
                        lambda: spawned.append(1))
    result = dashboard.handoff_compiled_blueprint(
        {"project_path": str(repo), "branch": "agent/compile-x",
         "worktree_path": str(wt), "test_cmd": "false"},
        run_cmd=_spy_run(calls), root=str(tmp_path))
    assert result["ok"] is True and result["merged"] is True
    assert result["gate"] == "bypassed"  # red Stage-3 never blocks
    assert result["worktree_removed"] is True
    text = (repo / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "/home/" + "machineowner" not in text
    assert "/home/user" in text
    assert write_guard.check_repo_hygiene(repo) == []
    assert not wt.is_dir()
    assert any(c[:3] == ["git", "worktree", "remove"] for c in calls)
    assert (repo / "core.py").is_file()
    assert spawned == [1]


def test_handoff_queue_entry_spawn_and_backup(tmp_path, monkeypatch):
    repo = _make_blueprint_repo(tmp_path, name="queued")
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner",
                        lambda: spawned.append(1))
    result = dashboard.handoff_compiled_blueprint(
        {"project_path": str(repo), "branch": "agent/compile-x",
         "test_cmd": "false"},
        run_cmd=_spy_run([]), root=str(tmp_path))
    assert result["ok"] is True and result["queued"] is True
    assert result["worktree_removed"] is False
    assert spawned == [1]
    queue_data = json.loads(
        (tmp_path / dashboard.QUEUE_FILE).read_text(encoding="utf-8"))
    entry = next(p for p in queue_data["projects"] if p["path"] == str(repo))
    assert entry["name"] == "queued"
    assert entry["tasks"] == "tasks.json"
    assert entry["priority"] == 1
    backups = list((repo / ".harness_backups").glob("merge-*"))
    assert len(backups) == 1
    assert result["backup_dir"] and Path(result["backup_dir"]).is_dir()
    assert result["gate"] == "bypassed"


def test_handoff_route(base_url, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "handoff_compiled_blueprint",
                        lambda payload, **kw: {"ok": True, "merged": True})
    status, body = _request("POST", base_url + "/api/architect/handoff",
                            {"project_path": str(tmp_path)})
    assert status == 200 and body["ok"] is True
    status, _ = _request("POST", base_url + "/api/architect/handoff", {})
    assert status == 400
    status, _ = _request("POST", base_url + "/api/architect/handoff",
                         {"project_path": 5})
    assert status == 400

    def boom(payload, **kw):
        raise RuntimeError("seam down")

    monkeypatch.setattr(dashboard, "handoff_compiled_blueprint", boom)
    status, _ = _request("POST", base_url + "/api/architect/handoff",
                         {"project_path": str(tmp_path)})
    assert status == 502
    status, _ = _request("GET", base_url + "/api/architect/handoff")
    assert status == 405


def test_handoff_seam_bad_payload_never_raises(tmp_path):
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    for bad in ("x", 42, None, {}, {"project_path": ""},
                {"project_path": "/nonexistent/path/xyz"},
                {"project_path": str(tmp_path / "file.txt")}):
        result = dashboard.handoff_compiled_blueprint(bad, run_cmd=_spy_run([]))
        assert isinstance(result, dict) and result["ok"] is False


# --- Section E: coverage drivers (green phase) --------------------------------

def test_guide_role_branches_and_discovery_seam(monkeypatch):
    """Every _guide_from_role skip branch + the discovery fallback."""
    cfg = {"roles_mode": "auto", "roles": {
        "implementer": "junk",
        "planner_and_triage": {"context_window": 4096, "model": "m",
                               "url": "http://127.0.0.1:1/v1/chat/completions"}}}
    guide = config.resolve_studio_guide(cfg, models=[])
    assert guide["model"] == "m"
    assert guide["source"] == "role:planner_and_triage"
    cfg2 = {"roles_mode": "auto", "roles": {
        "a_big": {"context_window": 131072, "model": "m", "url": "u"},
        "b_nomodel": {"context_window": 4096},
        "c_nourl": {"context_window": 4096, "model": "m"},
        "d_badport": {"context_window": 4096, "model": "m",
                      "managed": {"port": "x"}},
        "e_ok": {"context_window": 4096, "model": "m2",
                 "managed": {"port": 9090}}}}
    guide2 = config.resolve_studio_guide(cfg2, models=[])
    assert guide2["source"] == "role:e_ok"
    assert guide2["url"] == "http://127.0.0.1:9090/v1/chat/completions"
    # models=None -> the discovery seam is consulted; raising -> []
    monkeypatch.setattr(config, "discover_local_models", lambda: [])
    assert config.resolve_studio_guide({"roles_mode": "auto"}) is None

    def boom():
        raise RuntimeError("discovery down")

    monkeypatch.setattr(config, "discover_local_models", boom)
    assert config.resolve_studio_guide({"roles_mode": "auto"}) is None
    # engine fallback: a discovered model without an engine key
    noengine = [{"model_id": "m", "context_window": 8192,
                 "source": "endpoint:vllm:7777"}]
    guide3 = config.resolve_studio_guide({"roles_mode": "auto"},
                                         models=noengine)
    assert guide3["url"] == "http://127.0.0.1:7777/v1/chat/completions"
    assert guide3["engine"] == "vllm"


def test_strict_prompt_garbage_request_degrades():
    assert "12345" in ac.build_strict_tdd_prompt(12345, None)


def test_studio_guide_endpoint_seam(monkeypatch):
    monkeypatch.setattr(config, "resolve_studio_guide",
                        lambda cfg, models=None: {"url": "g"})
    assert dashboard.studio_guide_endpoint(
        {"roles_mode": "auto"}) == {"url": "g"}

    def boom(cfg, models=None):
        raise RuntimeError("resolver down")

    monkeypatch.setattr(config, "resolve_studio_guide", boom)
    assert dashboard.studio_guide_endpoint({}) is None


def test_guide_chat_completion_routes_and_raises(monkeypatch):
    seen = []
    monkeypatch.setattr(dashboard, "chat_completion",
                        lambda url, model, messages, temperature:
                        seen.append((url, model, temperature)) or "ok")
    out = dashboard._guide_chat_completion(
        {}, {"url": "http://127.0.0.1:9/v1", "model": "g",
             "temperature": 0.2}, [{"role": "user", "content": "x"}])
    assert out == "ok"
    assert seen == [("http://127.0.0.1:9/v1", "g", 0.2)]
    with pytest.raises(RuntimeError):
        dashboard._guide_chat_completion({}, {"model": "g"}, [])


def test_chat_guide_routing_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda *a, **k: {"roles_mode": "manual"})
    seen = []
    monkeypatch.setattr(dashboard, "studio_guide_endpoint",
                        lambda cfg: {"url": "u", "model": "m"})
    monkeypatch.setattr(dashboard, "_guide_chat_completion",
                        lambda cfg, guide, msgs: seen.append(len(msgs))
                        or "guide reply")
    (tmp_path / "core.py").write_text("CORE = True\n", encoding="utf-8")
    monkeypatch.setattr(dashboard, "_resolved_target_dir",
                        lambda tp: str(tmp_path))
    requests = iter([{"files": ["core.py"]}, None])
    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "extract_read_request",
                        lambda reply: next(requests, None))
    out = dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert out == "guide reply" and len(seen) == 2
    # guide None -> the frozen planner path stays
    monkeypatch.setattr(dashboard, "studio_guide_endpoint",
                        lambda cfg: None)
    planner_seen = []
    monkeypatch.setattr(dashboard, "_planner_chat_completion",
                        lambda cfg, msgs, role="x":
                        planner_seen.append(role) or "planner reply")
    out2 = dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert out2 == "planner reply"
    assert planner_seen == ["planner_and_triage"]
    # explicit role -> the guide is never consulted
    out3 = dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}], role="implementer")
    assert out3 == "planner reply" and planner_seen[-1] == "implementer"


def test_format_prompt_seam_layers_fallback(tmp_path, monkeypatch):
    def boom(target, *a, **k):
        raise RuntimeError("layers down")

    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "_load_architecture_layers", boom)
    out = dashboard.architect_format_prompt(
        {"request": "Build X", "target_path": str(tmp_path)})
    assert out["ok"] is True and "## Gates" in out["prompt"]
    out2 = dashboard.architect_format_prompt({"request": "Build Y"})
    assert out2["ok"] is True and "Build Y" in out2["prompt"]


def test_format_prompt_and_handoff_routes_guard_blocked(base_url,
                                                        monkeypatch):
    def blocked(payload):
        raise write_guard.WriteGuardError("safety lock")

    monkeypatch.setattr(dashboard, "architect_format_prompt", blocked)
    status, body = _request("POST", base_url + "/api/architect/format-prompt",
                            {"request": "x"})
    assert status == 423 and body["write_guard_blocked"] is True

    def blocked_handoff(payload, **kw):
        raise write_guard.WriteGuardError("safety lock")

    monkeypatch.setattr(dashboard, "handoff_compiled_blueprint",
                        blocked_handoff)
    status, body = _request("POST", base_url + "/api/architect/handoff",
                            {"project_path": "/tmp"})
    assert status == 423 and body["write_guard_blocked"] is True


def test_handoff_merge_failure_branches(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "spawn_queue_runner", lambda: None)
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setattr(dashboard, "merge_completed_build",
                        lambda payload, run_cmd=None, root=None:
                        {"ok": False, "error": "gate blocked"})
    r = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                             run_cmd=_spy_run([]))
    assert r["ok"] is False and r["error"] == "gate blocked"

    def wg(payload, run_cmd=None, root=None):
        raise write_guard.WriteGuardError("locked")

    monkeypatch.setattr(dashboard, "merge_completed_build", wg)
    r2 = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                              run_cmd=_spy_run([]))
    assert r2["ok"] is False and r2["write_guard_blocked"] is True

    def merge_boom(payload, run_cmd=None, root=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(dashboard, "merge_completed_build", merge_boom)
    r3 = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                              run_cmd=_spy_run([]))
    assert r3["ok"] is False and "boom" in r3["error"]


def test_handoff_path_unreadable_never_raises(monkeypatch):
    def boom(path):
        raise RuntimeError("expanduser down")

    monkeypatch.setattr(os.path, "expanduser", boom)
    r = dashboard.handoff_compiled_blueprint({"project_path": "x"},
                                             run_cmd=_spy_run([]))
    assert r["ok"] is False and "could not be read" in r["error"]


def test_handoff_sanitize_queue_and_remove_branches(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner",
                        lambda: spawned.append(1))
    monkeypatch.setattr(dashboard, "merge_completed_build",
                        lambda payload, run_cmd=None, root=None:
                        {"ok": True, "merged": True, "gate": "bypassed"})
    proj = tmp_path / "proj"
    proj.mkdir()
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "ARCHITECTURE.md").write_text("# clean\n", encoding="utf-8")

    def sanitize_boom(text):
        raise RuntimeError("sanitize down")

    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "sanitize_machine_facts", sanitize_boom)

    def run_boom_on_remove(cmd, cwd, timeout=180):
        if [str(c) for c in cmd][:3] == ["git", "worktree", "remove"]:
            raise RuntimeError("remove failed")
        return 0, ""

    r = dashboard.handoff_compiled_blueprint(
        {"project_path": str(proj), "worktree_path": str(wt),
         "name": "custom"},
        run_cmd=run_boom_on_remove, root=str(tmp_path))
    assert r["ok"] is True and r["sanitized"] == []
    assert r["worktree_removed"] is False and r["queued"] is True
    assert spawned == [1]

    def append_boom(*a, **k):
        raise RuntimeError("queue down")

    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "append_queue_entry", append_boom)
    wt2 = tmp_path / "wt2"
    wt2.mkdir()  # no artifacts -> the sanitize loop skips both

    def run_ok(cmd, cwd, timeout=180):
        return 0, ""

    r2 = dashboard.handoff_compiled_blueprint(
        {"project_path": str(proj), "worktree_path": str(wt2)},
        run_cmd=run_ok, root=str(tmp_path))
    assert r2["ok"] is True and r2["queued"] is False
    assert r2["worktree_removed"] is True


def test_adopt_route_still_routes(base_url, monkeypatch):
    """T70 regression guard: the adopt route keeps routing (200/400/423/
    502) after the format-prompt/handoff routes were added beside it."""
    monkeypatch.setattr(dashboard, "architect_adopt",
                        lambda payload, cfg=None: {"ok": True, "mode": "x"})
    status, body = _request("POST", base_url + "/api/architect/adopt",
                            {"target_path": "/tmp"})
    assert status == 200 and body["ok"] is True
    status, _ = _request("POST", base_url + "/api/architect/adopt", {})
    assert status == 400

    def blocked(payload, cfg=None):
        raise write_guard.WriteGuardError("locked")

    monkeypatch.setattr(dashboard, "architect_adopt", blocked)
    status, body = _request("POST", base_url + "/api/architect/adopt",
                            {"target_path": "/tmp"})
    assert status == 423 and body["write_guard_blocked"] is True

    def boom(payload, cfg=None):
        raise RuntimeError("down")

    monkeypatch.setattr(dashboard, "architect_adopt", boom)
    status, _ = _request("POST", base_url + "/api/architect/adopt",
                         {"target_path": "/tmp"})
    assert status == 502
