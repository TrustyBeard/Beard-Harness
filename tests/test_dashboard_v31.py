"""Two-step TDD suite for T24 (ARCHITECTURE.md §11.4) - committed red up-front;
stays red until dashboard.py lands the v3.1 routes, role-aware chat, advisory
compile mode, queue/progress state, and the completed page.

Loopback-only (127.0.0.1:0). Covers GET /api/roles, POST /api/schedule,
POST /api/queue/reorder (priority reassignment + run_now spawn), the 400/405
shapes, role-mode chat wiring incl. the frozen one-arg seam fallback, the
advisory compile mode (routing always through compile_project_continuation),
build_state queue/progress, and the full v3.1 HTML marker set.
"""
import copy
import json
import threading
import urllib.error
import urllib.request

import pytest

import architect_compiler
import config
import dashboard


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


def _get_text(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def _queue_file(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [
        {"name": "alpha", "path": "~/x/alpha", "tasks": "tasks.json",
         "priority": 2, "allow_expansion": False, "config_overrides": {}},
        {"name": "beta", "path": "~/x/beta", "tasks": "tasks.json",
         "priority": 1, "allow_expansion": True, "config_overrides": {}},
        {"name": "gamma", "path": "~/x/gamma", "tasks": "tasks.json",
         "priority": 3, "allow_expansion": False, "config_overrides": {}}]}),
        encoding="utf-8")
    return q


def test_index_serves_page(base_url):
    status, body = _get_text(base_url + "/")
    assert status == 200
    assert "fetch" in body
    assert "Architect Studio" in body


def test_roles_catalog(base_url):
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 200
    assert [r["role"] for r in body["roles"]] == [
        "planner_and_triage", "implementer", "deep_audit"]
    impl = next(r for r in body["roles"] if r["role"] == "implementer")
    assert impl["model"] == config.DEFAULT_CONFIG["roles"]["implementer"]["model"]
    assert impl["temperature"] == 0.7
    assert body["single_model_mode"] is False
    assert "model" in body["single_model"]


def test_post_only_routes_reject_get(base_url):
    for path in ("/api/schedule", "/api/queue/reorder"):
        status, body = _request("GET", base_url + path)
        assert status == 405, path
        assert body["error"] == "method not allowed"


def test_roles_reject_post(base_url):
    status, body = _request("POST", base_url + "/api/roles", {})
    assert status == 405
    assert body["error"] == "method not allowed"


def test_schedule_roundtrip(base_url, tmp_path):
    status, body = _request("POST", base_url + "/api/schedule", {"cutoff": "09:15"})
    assert status == 200 and body["ok"] is True
    assert body["runtime"]["schedule"]["cutoff"] == "09:15"
    rt = json.loads((tmp_path / ".harness_runtime.json").read_text(encoding="utf-8"))
    assert rt["schedule"]["cutoff"] == "09:15"
    status, body = _request("POST", base_url + "/api/schedule", {"no_cutoff": True})
    assert status == 200 and body["runtime"]["schedule"]["cutoff"] is None


def test_schedule_bad_shapes(base_url):
    for payload in ({}, {"cutoff": "25:00"}, {"cutoff": 5}, {"no_cutoff": "yes"},
                    {"cutoff": "1430"}, "notadict"):
        status, body = _request("POST", base_url + "/api/schedule", payload)
        assert status == 400, payload
        assert "error" in body
def test_queue_reorder_reassigns_priorities(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner", lambda: spawned.append(True))
    status, body = _request("POST", base_url + "/api/queue/reorder",
                            {"order": ["gamma", "alpha", "beta"], "run_now": True})
    assert status == 200
    assert body == {"ok": True, "projects": 3, "order": ["gamma", "alpha", "beta"]}
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [(p["name"], p["priority"]) for p in data["projects"]] == [
        ("gamma", 1), ("alpha", 2), ("beta", 3)]
    assert spawned == [True]


def test_queue_reorder_bad_shapes(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner", lambda: spawned.append(True))
    for payload in ({}, {"order": "alpha"}, {"order": []},
                    {"order": ["alpha", "beta", "ghost"]},
                    {"order": ["alpha", "beta"]},
                    {"order": ["alpha", "alpha", "beta", "gamma"]}):
        status, body = _request("POST", base_url + "/api/queue/reorder", payload)
        assert status == 400, payload
        assert "error" in body
    assert spawned == []


def test_chat_role_routing(monkeypatch, base_url):
    recorded = {}
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: recorded.setdefault("role", role))
    monkeypatch.setattr(dashboard, "resolve_endpoint",
                        lambda cfg, role: ("http://127.0.0.1:9/v1/chat/completions",
                                           role + "-model"))

    def fake_chat(url, model, messages, temperature=None, timeout=None, **kw):
        recorded["temperature"] = temperature
        return "r"

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "x"}],
                             "role": "deep_audit"})
    assert status == 200 and body == {"reply": "r"}
    assert recorded["role"] == "deep_audit"
    assert recorded["temperature"] == config.DEFAULT_CONFIG["roles"]["deep_audit"]["temperature"]


def test_chat_invalid_role_400(base_url):
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "x"}],
                             "role": "auditor"})
    assert status == 400 and "error" in body


def test_chat_frozen_one_arg_seam(monkeypatch, base_url):
    seen = []
    seen_cfg = []

    def fake_send(messages, cfg=None):
        # AR-004: the additive trailing cfg parameter extends the frozen
        # seam; a single-positional-arg direct call still works.
        seen.append(messages)
        seen_cfg.append(cfg)
        return "legacy-reply"

    monkeypatch.setattr(dashboard, "architect_chat_send", fake_send)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "x"}],
                             "role": "implementer"})
    assert status == 200 and body == {"reply": "legacy-reply"}
    assert seen == [[{"role": "user", "content": "x"}]]
    # AR-004: the server-owned configuration is propagated to the seam.
    assert isinstance(seen_cfg[0], dict) and seen_cfg[0]
    # AR-004: over HTTP a genuinely config-less seam is now refused
    # loudly (the frozen one-arg contract remains for direct calls).
    monkeypatch.setattr(dashboard, "architect_chat_send",
                        lambda messages: "legacy-reply")
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "x"}],
                             "role": "implementer"})
    assert status == 502 and body["status"] == 502
    assert "config" in body["error"]


def test_compile_mode_advisory_always_continuation(monkeypatch, base_url, tmp_path):
    calls = []

    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None):
        calls.append(("continuation", str(target_path)))
        return {"ok": True, "mode": "worktree", "target": "/wt/x", "source": "/src",
                "branch": "agent/compile-x",
                "backup_dir": "/src/.harness_backups/compile-x",
                "written": ["ARCHITECTURE.md"], "errors": []}

    def fake_compile(*args, **kwargs):
        calls.append(("direct",))
        return (True, None, [], [])

    monkeypatch.setattr(architect_compiler, "compile_project_continuation", fake_continuation)
    monkeypatch.setattr(architect_compiler, "compile_project", fake_compile)
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    target = str(tmp_path / "proj")
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": "idea", "target_path": target, "mode": "new"})
    assert status == 200 and body["ok"] is True
    assert calls == [("continuation", target)]
    assert body["requested_mode"] == "new"
def test_build_state_embeds_queue_and_progress(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "projects_queue.json"))
    (tmp_path / "projects_queue.json").write_text(json.dumps({"projects": [
        {"name": "p2", "path": "~/x", "tasks": "tasks.json", "priority": 2,
         "allow_expansion": False, "config_overrides": {}},
        {"name": "p1", "path": "~/y", "tasks": "tasks.json", "priority": 1,
         "allow_expansion": True, "config_overrides": {}}]}), encoding="utf-8")
    (tmp_path / "tasks.json").write_text(json.dumps({"tickets": [
        {"id": "T1", "title": "a", "status": "done"},
        {"id": "T2", "title": "b", "status": "blocked"},
        {"id": "T3", "title": "c", "status": "skipped_dep"},
        {"id": "T4", "title": "d", "status": "pending"}]}), encoding="utf-8")
    cfg = {"dashboard": {"host": "127.0.0.1", "port": 0},
           "state_file": ".harness_state.json"}
    data = dashboard.build_state(cfg, root=tmp_path, gpu_runner=None)
    assert data["progress"] == pytest.approx(1.75 / 4)
    assert [p["name"] for p in data["queue"]] == ["p1", "p2"]


def test_index_html_v31_markers():
    html = dashboard.index_html()
    low = html.lower()
    for marker in ("architect studio", "monitor", "show completed", "draggable",
                   "status banner", "render guard", "progress", "api/roles",
                   "api/schedule", "api/queue/reorder", "model role", "no cutoff",
                   "stop after current attempt", "polish only", "compile-output",
                   "worktree_path", "backup_dir", "git diff", "cleanup",
                   "/api/state", "/api/commits", "/api/report", "3000",
                   "start queue runner"):
        assert marker in low, marker
    assert "http://" not in html
    assert "https://" not in html
    assert "<script src" not in html
    assert "<link" not in html
    assert html.count("<script>") == 1