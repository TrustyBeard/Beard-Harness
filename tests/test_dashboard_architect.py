"""Two-step TDD suite for T14 (dashboard.py Architect Studio) - committed red
up-front; it stays red until T11+T14 land (ARCHITECTURE.md §6.5/§8.1).

Loopback-only: the server fixture binds 127.0.0.1:0 (§6.5 allows loopback
servers/clients for the dashboard). No external network, no real sleeps.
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
def base_url():
    srv = dashboard.create_server("127.0.0.1", 0, cfg=copy.deepcopy(config.DEFAULT_CONFIG))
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


def test_page_has_architect_studio_tab(base_url):
    status, body = _get_text(base_url + "/")
    assert status == 200
    assert "Architect Studio" in body


def test_chat_returns_reply(monkeypatch, base_url):
    seen = {}

    def fake_send(messages, cfg=None):
        # AR-004: the route propagates the server-owned configuration to
        # the seam; a single-positional-arg direct call still works.
        seen["messages"] = messages
        seen["cfg"] = cfg
        return "fake-reply"

    monkeypatch.setattr(dashboard, "architect_chat_send", fake_send)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "idea"}]})
    assert status == 200 and body == {"reply": "fake-reply"}
    assert seen["messages"] == [{"role": "user", "content": "idea"}]
    assert isinstance(seen["cfg"], dict) and seen["cfg"]


def test_chat_default_wiring_uses_planner_and_system_prompt(monkeypatch, base_url):
    recorded = {}
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: recorded.setdefault("role", role))
    monkeypatch.setattr(dashboard, "resolve_endpoint",
                        lambda cfg, role: ("http://127.0.0.1:9/v1/chat/completions", "m"))

    def fake_chat(url, model, messages, temperature=None, timeout=None, **kw):
        recorded["messages"] = messages
        return "planner-reply"

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "idea"}]})
    assert status == 200 and body["reply"] == "planner-reply"
    assert recorded["role"] == "planner_and_triage"
    first = recorded["messages"][0]
    assert first["role"] == "system"
    assert first["content"] == architect_compiler.ARCHITECT_SYSTEM_PROMPT


def test_chat_400_on_bad_body(base_url):
    status, body = _request("POST", base_url + "/api/architect/chat", {})
    assert status == 400 and "error" in body


def test_chat_502_on_model_failure(monkeypatch, base_url):
    def boom(messages, cfg=None):
        raise RuntimeError("model down")

    monkeypatch.setattr(dashboard, "architect_chat_send", boom)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "x"}]})
    assert status == 502 and "error" in body


def test_chat_get_is_405(base_url):
    status, body = _request("GET", base_url + "/api/architect/chat")
    assert status == 405 and "error" in body


def test_compile_ok(monkeypatch, base_url, tmp_path):
    recorded = {}

    def fake_compile(payload, cfg=None):
        recorded["payload"] = payload
        recorded["cfg"] = cfg
        return {"ok": True, "errors": [], "written": ["ARCHITECTURE.md"]}

    monkeypatch.setattr(dashboard, "architect_compile", fake_compile)
    target = str(tmp_path / "proj")
    print("debug", target)
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": [{"role": "user", "content": "idea"}],
                             "target_path": target})
    assert status == 200
    assert body["ok"] is True and body["written"] == ["ARCHITECTURE.md"]
    assert recorded["payload"]["target_path"] == target
    # AR-004: the route propagates the server-owned configuration.
    assert isinstance(recorded["cfg"], dict) and recorded["cfg"]


def test_compile_result_surfaces_worktree_backup_branch(monkeypatch,
                                                        hermetic_config):
    # architect_compile must normalize a continuation dict so callers/JS
    # get backup_dir, worktree_path and branch (even if the compiler
    # only returned target/mode).
    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None):
        return {"ok": True, "mode": "worktree", "target": "/wt/branch",
                "source": "/src", "branch": "agent/compile-1",
                "backup_dir": "/src/.harness_backups/compile-1",
                "written": ["ARCHITECTURE.md"], "errors": []}
    monkeypatch.setattr(architect_compiler, "compile_project_continuation", fake_continuation)
    out = dashboard.architect_compile({"transcript": "idea", "target_path": "/src"})
    assert out["backup_dir"] == "/src/.harness_backups/compile-1"
    assert out["branch"] == "agent/compile-1"
    assert out["worktree_path"] == "/wt/branch"


def test_page_compile_js_surfaces_backup_branch_and_queue_worktree():
    html = dashboard.index_html()
    assert "compile-output" in html
    assert "worktree_path" in html
    assert "backup_dir" in html
    assert "git diff" in html
    assert "cleanup" in html.lower()

def test_compile_400_missing_fields(base_url):
    status, body = _request("POST", base_url + "/api/architect/compile", {})
    assert status == 400 and "error" in body


def test_compile_502_on_failure(monkeypatch, base_url, tmp_path):
    def boom(payload, cfg=None):
        raise RuntimeError("compile exploded")

    monkeypatch.setattr(dashboard, "architect_compile", boom)
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": "idea", "target_path": str(tmp_path / "x")})
    assert status == 502 and "error" in body


def test_queue_appends_entry(monkeypatch, base_url, tmp_path):
    qfile = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(qfile))
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "proj", "path": "~/projects/proj", "priority": 2})
    assert status == 200
    assert body == {"queued": True, "projects": 1, "duplicate": False}
    data = json.loads(qfile.read_text(encoding="utf-8"))
    assert data["projects"][0]["name"] == "proj"


def test_queue_duplicate(monkeypatch, base_url, tmp_path):
    qfile = tmp_path / "projects_queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(qfile))
    payload = {"name": "proj", "path": "~/projects/proj"}
    _request("POST", base_url + "/api/architect/queue", payload)
    status, body = _request("POST", base_url + "/api/architect/queue", payload)
    assert status == 200 and body["duplicate"] is True and body["projects"] == 1


def test_queue_400_missing_path(base_url):
    status, body = _request("POST", base_url + "/api/architect/queue", {"name": "x"})
    assert status == 400 and "error" in body


def test_queue_run_now_spawns_runner(monkeypatch, base_url, tmp_path):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "projects_queue.json"))
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner", lambda: spawned.append(True))
    _request("POST", base_url + "/api/architect/queue",
             {"name": "p", "path": "~/x", "run_now": True})
    assert spawned == [True]
    spawned.clear()
    _request("POST", base_url + "/api/architect/queue", {"name": "p2", "path": "~/y"})
    assert spawned == []


# --- T47: context-aware chat wiring (ARCHITECTURE.md §8.1/§14.4) -----------

def test_sendchat_js_posts_target_path():
    html = dashboard.index_html()
    start = html.index("async function sendChat()")
    end = html.index("async function compileProject()")
    body = html[start:end]
    assert 'getElementById("compile-target")' in body
    assert "body.target_path" in body


def test_chat_handler_forwards_target_path_to_seam(monkeypatch, base_url,
                                                   tmp_path):
    recorded = {}

    def fake_send(messages, target_path=None, cfg=None):
        recorded["messages"] = messages
        recorded["target_path"] = target_path
        recorded["cfg"] = cfg
        return "fake-reply"

    monkeypatch.setattr(dashboard, "architect_chat_send", fake_send)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "idea"}],
                             "target_path": str(tmp_path)})
    assert status == 200 and body == {"reply": "fake-reply"}
    assert recorded["target_path"] == str(tmp_path)
    # AR-004: the route propagates the server-owned configuration.
    assert isinstance(recorded["cfg"], dict) and recorded["cfg"]
