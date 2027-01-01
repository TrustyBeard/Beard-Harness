"""Two-step TDD suite for ticket T94 (ARCHITECTURE.md §44 / HARNESS §53).

Live discovered-models picker on GET /api/roles + model_override routing
through POST /api/architect/chat / dashboard.architect_chat_send, the
bounded one-round <read_request> implementer inspection inside
execute_ticket, the cached 1-hop AST subgraph ticket-prompt repo context
(clean build_repo_map fallback), and first-class Colibri engine support
(discovery endpoint + engine preset + run_doctor probe + dashboard
label + Studio picker JS pins). Hermetic: injected seams + loopback
HTTP (127.0.0.1:0) only; tmp_path worktrees; no sleeps; no external
network.
"""
import copy
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler
import config
import dashboard
import harness
import repo_map


READ_RESULT_MARK = "<workspace_read_result>"
OVERRIDE = {"url": "http://127.0.0.1:8000/v1/chat/completions",
            "model": "colibri-local"}
COLIBRI_URL = "http://127.0.0.1:8000/v1/chat/completions"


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


def _msg(role, content):
    return {"role": role, "content": content}


GOOD_REPLY = '<file path="mod.py">\nVALUE: int = 1\n</file>\n'
READ_REQUEST_REPLY = ('Need the current file first.\n'
                      '<read_request>{"files": ["mod.py"]}</read_request>\n')


def _cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions",
                         "model": "local-model"},
        "roles": {
            "implementer": {"managed_by_harness": True,
                            "managed": {"port": 8081, "engine_config": "g.json"},
                            "url": "http://impl/v1/chat/completions",
                            "model": "impl-model",
                            "temperature": 0.7, "reasoning_effort": "medium"},
            "planner_and_triage": {"managed_by_harness": True,
                                   "managed": {"port": 8080,
                                               "engine_config": "q.json"},
                                   "url": "http://plan/v1/chat/completions",
                                   "model": "plan-model",
                                   "temperature": 0.35,
                                   "reasoning_effort": "high"},
            "deep_audit": {"managed_by_harness": True,
                           "managed": {"port": 8081, "engine_config": "ga.json"},
                           "url": "http://audit/v1/chat/completions",
                           "model": "audit-model",
                           "temperature": 0.7, "reasoning_effort": "high"},
        },
        "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 2},
        "schedule": {"cutoff": "23:59", "max_ticket_passes": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 15, "hard_cooldown_sec": 45,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": ["ARCHITECTURE.md"],
                    "extra_context_globs": [],
                    "repo_map": {"enabled": False, "max_chars": 12000,
                                 "include_globs": ["*.py"],
                                 "exclude_dirs": [".venv"]}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd":
                       ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "dashboard": {"host": "127.0.0.1", "port": 8090},
        "state_file": ".harness_state.json",
    }
    for section, kv in over.items():
        cfg[section].update(kv)
    return cfg


def _ticket(tid="T94", scope=("mod.py",), role=None):
    verify = ".venv/bin/python -m pytest tests/test_%s.py -q" % tid.lower()
    t = {"id": tid, "title": "title " + tid, "status": "pending",
         "depends_on": [], "scope_files": list(scope),
         "spec_refs": ["ARCHITECTURE.md §44"], "notes": "notes " + tid,
         "verify_cmd": verify}
    if role is not None:
        t["role"] = role
    return t


def _wt(tmp_path, files=None):
    wt = tmp_path / "wt"
    (wt / "tests").mkdir(parents=True)
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    for rel, body in (files or {}).items():
        p = wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return wt


class FakeRunCmd:
    """Stand-in for harness.run_cmd: records calls, scripts verify/git."""

    def __init__(self, verify_cmd, verify=None):
        self.verify_cmd = verify_cmd
        self.verify_script = verify
        self.calls = []
        self.commits = []
        self.staged = False

    def _next(self, default):
        if self.verify_script is None:
            return default
        if isinstance(self.verify_script, tuple):
            return self.verify_script
        if isinstance(self.verify_script, list) and self.verify_script:
            return (self.verify_script.pop(0)
                    if len(self.verify_script) > 1 else self.verify_script[0])
        return default

    def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
        c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        self.calls.append(c)
        if c == self.verify_cmd:
            return self._next((0, "1 passed in 0.01s\n"))
        if c.startswith("git add"):
            self.staged = True
            return (0, "")
        if c.startswith("git commit"):
            self.commits.append(c)
            self.staged = False
            return (0, "")
        return (0, "")


class FakeChat:
    """Stand-in for harness.chat_completion; records every call."""

    def __init__(self, replies=None, router=None):
        self.calls = []
        self.replies = list(replies or [])
        self.router = router

    def __call__(self, url, model, messages, temperature=1.0, timeout=1800):
        self.calls.append({"url": url, "model": model, "messages": list(messages),  # T94: snapshot at call time
                           "temperature": temperature})
        if self.router is not None:
            out = self.router(messages, len(self.calls))
            if out is not None:
                return out
        if self.replies:
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ""


@pytest.fixture(autouse=True)
def _seams(monkeypatch):
    """Patch harness LLM/server seams + deterministic clock (starts 00:00)."""
    import datetime as dt

    log = {"events": []}
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False:
                        log["events"].append(("ensure", role)))
    monkeypatch.setattr(harness, "note_ticket_completed",
                        lambda: log["events"].append(("note",)))
    monkeypatch.setattr(harness, "stop_active_server",
                        lambda cfg: log["events"].append(("stop",)))

    RealDateTime = dt.datetime  # capture the real class BEFORE patching

    class Clock:
        hour = 0
        minute = 0

        @staticmethod
        def now():
            return RealDateTime(2000, 1, 1, Clock.hour, Clock.minute)

        @classmethod
        def fromtimestamp(cls, timestamp, tz=None):
            # The loopback route tests serve HTTP while this
            # patched module attribute is active; email.utils
            # needs fromtimestamp on it.
            return RealDateTime.fromtimestamp(timestamp, tz)

    monkeypatch.setattr(harness.datetime, "datetime", Clock)
    log["clock"] = Clock
    return log


# ---------- A: GET /api/roles - additive discovered_models + labels ----------

def _catalog(monkeypatch, models):
    monkeypatch.setattr(config, "discover_local_models",
                        lambda *a, **kw: models)
    return dashboard.roles_catalog(copy.deepcopy(config.DEFAULT_CONFIG))


def test_roles_catalog_keeps_frozen_keys_and_adds_discovered(monkeypatch):
    body = _catalog(monkeypatch, [])
    assert [r["role"] for r in body["roles"]] == [
        "planner_and_triage", "implementer", "deep_audit"]
    assert body["single_model_mode"] is False
    assert "model" in body["single_model"]
    assert body["discovered_models"] == []


def test_discovered_models_url_enrichment_and_dir_source(monkeypatch):
    models = [
        {"model_id": "colibri-local", "engine": "colibri",
         "source": "endpoint:colibri:8000"},
        {"model_id": "dir-model", "engine": None, "source": "dir:/tmp/x"},
    ]
    body = _catalog(monkeypatch, models)
    by_id = {m["model_id"]: m for m in body["discovered_models"]}
    assert by_id["colibri-local"]["url"] == COLIBRI_URL
    assert by_id["colibri-local"]["engine"] == "colibri"
    assert by_id["dir-model"]["url"] is None


def test_discovered_models_capped(monkeypatch):
    models = [{"model_id": "m%d" % i, "engine": "ollama",
               "source": "endpoint:ollama:11434"} for i in range(30)]
    body = _catalog(monkeypatch, models)
    assert dashboard.DISCOVERED_MODELS_CAP == 24
    assert len(body["discovered_models"]) == dashboard.DISCOVERED_MODELS_CAP


def test_discovered_models_discovery_failure_degrades(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("discovery down")

    monkeypatch.setattr(config, "discover_local_models", boom)
    body = dashboard.roles_catalog(copy.deepcopy(config.DEFAULT_CONFIG))
    assert body["discovered_models"] == []


def test_discovered_models_malformed_entries_skipped(monkeypatch):
    models = [None, "str", {"model_id": ""}, {"model_id": "  "},
              {"model_id": "ok", "engine": "ollama",
               "source": "endpoint:ollama:11434"}]
    body = _catalog(monkeypatch, models)
    assert [m["model_id"] for m in body["discovered_models"]] == ["ok"]


def test_preset_labels_payload_has_colibri_label(monkeypatch):
    body = _catalog(monkeypatch, [])
    assert body["preset_labels"]["colibri"] == (
        "Colibri (VRAM + RAM + NVMe MoE)")


def test_roles_route_serves_discovered_models(base_url, monkeypatch):
    monkeypatch.setattr(config, "discover_local_models",
                        lambda *a, **kw: [
                            {"model_id": "colibri-local", "engine": "colibri",
                             "source": "endpoint:colibri:8000"}])
    status, body = _request("GET", base_url + "/api/roles")
    assert status == 200
    assert body["discovered_models"][0]["model_id"] == "colibri-local"
    assert body["discovered_models"][0]["url"] == COLIBRI_URL


# ---------- B: model_override routing (seam + route + JS-free pins) ----------

def _chat_recorder(monkeypatch):
    """Hermetic chat seam: records the routed endpoint; resolve_endpoint
    explodes so any managed-role resolution during an override fails loud."""
    recorded = {}

    def fake_chat(url, model, messages, temperature=None, timeout=None, **kw):
        recorded["url"] = url
        recorded["model"] = model
        recorded["temperature"] = temperature
        recorded["messages"] = messages
        return "override-reply"

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    monkeypatch.setattr(dashboard, "thermal_guard", lambda cfg: None)

    def boom(cfg, role):
        raise AssertionError("resolve_endpoint must not run for an override")

    monkeypatch.setattr(dashboard, "resolve_endpoint", boom)
    return recorded


def test_override_routes_chat_to_selected_endpoint(monkeypatch,
                                                   hermetic_config):
    recorded = _chat_recorder(monkeypatch)
    reply = dashboard.architect_chat_send(
        [_msg("user", "idea")], model_override=dict(OVERRIDE))
    assert reply == "override-reply"
    assert recorded["url"] == OVERRIDE["url"]
    assert recorded["model"] == OVERRIDE["model"]
    # role=None keeps the frozen planner_and_triage temperature default.
    assert recorded["temperature"] == 0.35


def test_override_suppresses_studio_guide(monkeypatch, hermetic_config):
    recorded = _chat_recorder(monkeypatch)
    monkeypatch.setattr(dashboard, "studio_guide_endpoint",
                        lambda cfg: {"url": "http://guide/v1/chat/completions",
                                     "model": "guide-model",
                                     "temperature": 0.2})
    dashboard.architect_chat_send([_msg("user", "idea")],
                                  model_override=dict(OVERRIDE))
    assert recorded["url"] == OVERRIDE["url"]
    assert recorded["model"] == OVERRIDE["model"]


def test_override_malformed_raises_value_error(monkeypatch):
    _chat_recorder(monkeypatch)
    for bad in ("nope", 42, {}, {"url": ""}, {"url": "  "},
                {"url": "u", "model": "  "}, {"url": 5, "model": "m"},
                {"model": "m"}):
        with pytest.raises(ValueError):
            dashboard.architect_chat_send([_msg("user", "idea")],
                                          model_override=bad)


def test_override_omitted_keeps_frozen_planner_path(monkeypatch,
                                                    hermetic_config):
    recorded = {}

    def fake_chat(url, model, messages, temperature=None, timeout=None, **kw):
        recorded["url"] = url
        recorded["model"] = model
        return "planner-reply"

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    monkeypatch.setattr(dashboard, "thermal_guard", lambda cfg: None)
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: None)
    monkeypatch.setattr(dashboard, "resolve_endpoint",
                        lambda cfg, role:
                        ("http://127.0.0.1:9/v1/chat/completions", "m"))
    reply = dashboard.architect_chat_send([_msg("user", "idea")])
    assert reply == "planner-reply"
    assert recorded["url"] == "http://127.0.0.1:9/v1/chat/completions"
    assert recorded["model"] == "m"


def test_chat_route_400_on_malformed_override(base_url):
    for bad in ("nope", {}, {"url": ""}, {"url": "u", "model": ""},
                {"url": 5, "model": "m"}):
        status, body = _request("POST", base_url + "/api/architect/chat",
                                {"messages": [_msg("user", "idea")],
                                 "model_override": bad})
        assert status == 400, bad
        assert "error" in body


def test_chat_route_override_passthrough(base_url, monkeypatch):
    recorded = _chat_recorder(monkeypatch)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [_msg("user", "idea")],
                             "model_override": dict(OVERRIDE)})
    assert status == 200
    assert body == {"reply": "override-reply"}
    assert recorded["url"] == OVERRIDE["url"]
    assert recorded["model"] == OVERRIDE["model"]


def test_chat_send_with_role_override_passthrough(monkeypatch,
                                                  hermetic_config):
    recorded = _chat_recorder(monkeypatch)
    reply = dashboard._chat_send_with_role(
        [_msg("user", "idea")], None, None, dict(OVERRIDE))
    assert reply == "override-reply"
    assert recorded["url"] == OVERRIDE["url"]


def test_chat_send_with_role_degrades_for_frozen_seams(monkeypatch):
    monkeypatch.setattr(dashboard, "architect_chat_send",
                        lambda messages: "frozen")
    assert dashboard._chat_send_with_role([_msg("user", "hi")],
                                          None) == "frozen"
    # A seam without the model_override parameter degrades to the frozen
    # call instead of raising TypeError (T47 tolerance pattern).
    monkeypatch.setattr(
        dashboard, "architect_chat_send",
        lambda messages, role=None, target_path=None: "no-mo")
    assert dashboard._chat_send_with_role(
        [_msg("user", "hi")], None, None, dict(OVERRIDE)) == "no-mo"


def test_chat_send_with_role_override_without_role_param(monkeypatch):
    # A seam with **kwargs but no explicit role parameter still routes the
    # override (the frozen role is dropped, never crashes).
    monkeypatch.setattr(
        dashboard, "architect_chat_send",
        lambda messages, **kw: "mo-"
        + (kw.get("model_override") or {}).get("model", ""))
    assert dashboard._chat_send_with_role(
        [_msg("user", "hi")], None, None, dict(OVERRIDE)) == "mo-colibri-local"


def test_chat_send_with_role_override_with_target_and_role(monkeypatch):
    seen = {}

    def fake(messages, role=None, target_path=None, model_override=None):
        seen["role"] = role
        seen["target_path"] = target_path
        seen["model_override"] = model_override
        return "full"

    monkeypatch.setattr(dashboard, "architect_chat_send", fake)
    ov = dict(OVERRIDE)
    assert dashboard._chat_send_with_role(
        [_msg("user", "hi")], "implementer", "/tmp/x", ov) == "full"
    assert seen == {"role": "implementer", "target_path": "/tmp/x",
                    "model_override": ov}


def test_override_chat_completion_without_chat_seam(monkeypatch):
    monkeypatch.setattr(dashboard, "chat_completion", None)
    monkeypatch.setattr(dashboard, "thermal_guard", lambda cfg: None)
    with pytest.raises(RuntimeError):
        dashboard.architect_chat_send([_msg("user", "idea")],
                                      model_override=dict(OVERRIDE))


# ---------- C: bounded 1-round <read_request> implementer inspection ----------

def _grounded_calls(chat):
    """Chat calls whose message history carries the grounded block.

    FakeChat records the live messages list, so later loop appends
    move the tail - the block is located anywhere in the history.
    """
    return [c for c in chat.calls
            if any(READ_RESULT_MARK in str(m.get("content", ""))
                   for m in c["messages"] if isinstance(m, dict))]


def test_read_round_helper_no_tag_is_none(tmp_path):
    wt = _wt(tmp_path)
    assert harness._implementer_read_round("plain reply", str(wt)) is None


def test_read_round_helper_returns_grounded_block(tmp_path):
    wt = _wt(tmp_path, {"mod.py": "VALUE: int = 7\n"})
    block = harness._implementer_read_round(READ_REQUEST_REPLY, str(wt))
    assert block is not None
    assert READ_RESULT_MARK in block
    assert "VALUE: int = 7" in block


def test_read_round_helper_never_raises(monkeypatch, tmp_path):
    wt = _wt(tmp_path)

    def boom(text):
        raise RuntimeError("compiler down")

    monkeypatch.setattr(architect_compiler, "extract_read_request", boom)
    assert harness._implementer_read_round(READ_REQUEST_REPLY, str(wt)) is None


def test_execute_ticket_read_round_grounds_the_retry(tmp_path, _seams,
                                                     monkeypatch):
    wt = _wt(tmp_path, {"mod.py": "VALUE: int = 0\n"})
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"],
                      verify=[(1, "1 failed in 0.2s\nFAILED x - boom\n"),
                              (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=[READ_REQUEST_REPLY, GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(
        _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1}), wt, t)
    assert ok is True
    assert len(chat.calls) == 2
    follow = chat.calls[1]["messages"]
    assert follow[-1]["role"] == "user"
    assert READ_RESULT_MARK in follow[-1]["content"]
    assert "VALUE: int = 0" in follow[-1]["content"]
    assert follow[-2]["role"] == "assistant"
    assert "<read_request>" in follow[-2]["content"]


def test_read_round_capped_per_attempt(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path, {"mod.py": "VALUE: int = 0\n"})
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(1, "1 failed in 0.2s\n"))
    chat = FakeChat(router=lambda messages, n: READ_REQUEST_REPLY)
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(
        _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1}), wt, t)
    assert ok is False
    # Exactly ONE grounded round for the single attempt, even though the
    # model keeps asking for more context.
    assert len(_grounded_calls(chat)) == 1
    assert len(chat.calls) >= 2


def test_no_read_request_zero_extra_calls(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path, {"mod.py": "VALUE: int = 0\n"})
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"],
                      verify=[(1, "1 failed in 0.2s\n"),
                              (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(
        _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1}), wt, t)
    assert ok is True
    assert len(chat.calls) == 1
    assert _grounded_calls(chat) == []


def test_read_round_sandbox_refusals_env_and_traversal(tmp_path, _seams,
                                                       monkeypatch):
    wt = _wt(tmp_path, {"mod.py": "VALUE: int = 0\n", ".env": "SECRET=1\n"})
    (tmp_path / "outside.py").write_text("OUTSIDE_SECRET=1\n",
                                         encoding="utf-8")
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"],
                      verify=[(1, "1 failed in 0.2s\n"),
                              (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=[
        '<read_request>{"files": [".env", "../outside.py"]}</read_request>',
        GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(
        _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1}), wt, t)
    assert ok is True
    block = chat.calls[1]["messages"][-1]["content"]
    assert READ_RESULT_MARK in block
    assert block.count("could not read") == 2
    assert "SECRET=1" not in block
    assert "OUTSIDE_SECRET=1" not in block


def test_read_round_implementer_gate_only(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path, {"mod.py": "VALUE: int = 0\n"})
    t = _ticket(role="deep_audit")
    fake = FakeRunCmd(t["verify_cmd"], verify=(1, "1 failed in 0.2s\n"))
    chat = FakeChat(router=lambda messages, n: READ_REQUEST_REPLY)
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(
        _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1}), wt, t)
    assert ok is False
    # A non-implementer role never gets a grounded inspection round.
    assert _grounded_calls(chat) == []


# ---------- D: cached 1-hop AST subgraph ticket-prompt repo context ----------

def _pkg_repo(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text(
        "from pkg.b import beta\n\ndef alpha():\n    return beta()\n",
        encoding="utf-8")
    (root / "pkg" / "b.py").write_text("def beta():\n    return 2\n",
                                       encoding="utf-8")
    (root / "pkg" / "unrelated.py").write_text("def gamma():\n    return 3\n",
                                               encoding="utf-8")
    return root


def _rm_cfg(enabled=True, **over):
    return _cfg(
        context={"repo_map": {"enabled": enabled, "max_chars": 12000,
                              "include_globs": ["*.py"],
                              "exclude_dirs": [".venv", "__pycache__"]}},
        **over)


def test_repo_context_prefers_subgraph_for_scope_files(tmp_path):
    root = _pkg_repo(tmp_path)
    t = _ticket(scope=("pkg/a.py",))
    blob = harness._repo_context_blob(_rm_cfg(), str(root), t)
    assert "pkg/a.py: def alpha():" in blob
    assert "pkg/b.py: def beta():" in blob
    # Unrelated modules never leak into the ticket context.
    assert "unrelated" not in blob


def test_repo_context_falls_back_for_empty_scope(tmp_path):
    root = _pkg_repo(tmp_path)
    t = _ticket(scope=())
    blob = harness._repo_context_blob(_rm_cfg(), str(root), t)
    assert blob and "unrelated" in blob


def test_repo_context_falls_back_for_unknown_targets(tmp_path):
    root = _pkg_repo(tmp_path)
    t = _ticket(scope=("notes.md",))
    blob = harness._repo_context_blob(_rm_cfg(), str(root), t)
    assert blob and "unrelated" in blob


def test_repo_context_disabled_returns_none(tmp_path):
    root = _pkg_repo(tmp_path)
    t = _ticket(scope=("pkg/a.py",))
    assert harness._repo_context_blob(_rm_cfg(enabled=False), str(root),
                                      t) is None


def test_repo_context_query_failure_falls_back(tmp_path, monkeypatch):
    root = _pkg_repo(tmp_path)
    t = _ticket(scope=("pkg/a.py",))

    def boom(*a, **kw):
        raise RuntimeError("graph down")

    monkeypatch.setattr(repo_map, "query_relevant_subgraph", boom)
    blob = harness._repo_context_blob(_rm_cfg(), str(root), t)
    assert blob and "unrelated" in blob


def test_execute_ticket_repo_context_wiring(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path, {"mod.py": "def value() -> int:\n    return 1\n"})
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"],
                      verify=[(1, "1 failed in 0.2s\n"),
                              (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=[
        '<file path="mod.py">\ndef value() -> int:\n    return 2\n</file>\n'])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(
        _rm_cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1}),
        wt, t)
    assert ok is True
    prompt = chat.calls[0]["messages"][-1]["content"]
    assert '<doc path="repo-map">' in prompt
    assert "mod.py: def value" in prompt


# ---------- E: Colibri first-class engine support ----------

def test_colibri_discovery_endpoint_registered():
    assert config.DISCOVERY_ENDPOINTS["colibri"] == (8000,)
    # Frozen engine pins stay intact.
    assert 11434 in config.DISCOVERY_ENDPOINTS["ollama"]
    assert 1234 in config.DISCOVERY_ENDPOINTS["lm_studio"]
    assert 8080 in config.DISCOVERY_ENDPOINTS["llama_cpp"]
    assert 8080 in config.DISCOVERY_ENDPOINTS["basalt"]


def test_colibri_preset_applies_and_validates(tmp_path):
    merged = config.apply_engine_preset("colibri")
    assert merged["roles_mode"] == "manual"
    assert merged["single_model_mode"] is False
    assert merged["backend"]["managed_by_harness"] is False
    for role in ("implementer", "planner_and_triage", "deep_audit",
                 "visual_qa", "studio_guide"):
        r = merged["roles"][role]
        assert r["url"] == COLIBRI_URL
        assert r["model"] == "colibri-local"
        assert r["managed_by_harness"] is False
    assert merged["roles"]["studio_guide"]["context_window"] == 32768
    assert merged["runtime"]["chat_timeout_sec"] == 1800
    assert merged["runtime"]["cmd_timeout_sec"] == 180
    path = tmp_path / "cfg_colibri.json"
    path.write_text(json.dumps(merged), encoding="utf-8")
    loaded = config.load_config(str(path))
    assert loaded["roles"]["implementer"]["url"] == COLIBRI_URL


def test_colibri_preset_in_registry():
    assert "colibri" in config.ENGINE_PRESETS
    assert set(config.ENGINE_PRESETS) >= {
        "single_model_quickstart", "ollama", "lm_studio", "llama_cpp",
        "basalt_dual", "strata_rocm", "colibri"}


def test_doctor_probes_colibri_port(tmp_path):
    urls = []

    def rec(url):
        urls.append(url)
        return None

    def boom(*a, **kw):
        raise RuntimeError("no git here")

    report = harness.run_doctor(root=str(tmp_path), run_cmd=boom,
                                probe_url=rec, which=lambda tool: None)
    assert any(":8000/v1/models" in u for u in urls)
    assert any(":11434/v1/models" in u for u in urls)
    assert any(c["name"] == "llm_endpoints" for c in report["checks"])


def test_doctor_colibri_model_attributed(tmp_path):
    def rec(url):
        if ":8000/" in url:
            return {"data": [{"id": "colibri-local"}]}
        return None

    def boom(*a, **kw):
        raise RuntimeError("no git here")

    report = harness.run_doctor(root=str(tmp_path), run_cmd=boom,
                                probe_url=rec, which=lambda tool: None)
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["llm_endpoints"]["status"] == "ok"
    assert "1 local model" in by_name["llm_endpoints"]["detail"]


def test_studio_picker_js_pins():
    html = dashboard.index_html()
    q = chr(92) + chr(34)  # JS-escaped quote as the raw page shows it
    assert ("optgroup label=" + q + "Discovered Models" + q + ">") in html
    assert "discovered::" in html
    assert "model_override" in html
    assert "data-url" in html
    # The frozen dropdown control id stays intact.
    assert 'getElementById("chat-role")' in html


# --- discovered-model option construction: JS validity regression (AR-004) ----

# Sample discovered-model facts used to evaluate the option-construction
# statement; esc() is identity here because the samples carry no HTML
# special characters (the real esc() call sites are untouched).
_OPTION_ESC_SAMPLES = {
    "m.model_id": "colibri-local",
    "m.url": COLIBRI_URL,
    'm.engine || "local"': "vLLM",
}


def _eval_js_concat(statement):
    """Evaluate one JS ``+``-concatenation of double-quoted string literals
    and ``esc(...)`` calls with the sample facts above. Raises AssertionError
    on any character that is not whitespace, ``+``, a valid string literal or
    an ``esc(...)`` call - e.g. the original defect's bare backslash sitting
    outside a string literal (a JavaScript SyntaxError in the served page)."""
    parts = []
    i = 0
    n = len(statement)
    while i < n:
        char = statement[i]
        if char in " \t\n\r":
            i += 1
            continue
        if char == "+":
            i += 1
            continue
        if char == '"':
            buf = []
            j = i + 1
            while j < n:
                ch = statement[j]
                if ch == "\\":
                    if j + 1 >= n:
                        raise AssertionError(
                            "truncated escape in JS string literal")
                    nxt = statement[j + 1]
                    buf.append({'"': '"', "\\": "\\",
                                "n": "\n", "t": "\t"}.get(nxt, nxt))
                    j += 2
                    continue
                if ch == '"':
                    break
                buf.append(ch)
                j += 1
            if j >= n:
                raise AssertionError("unterminated JS string literal in the "
                                     "discovered-model option construction")
            parts.append("".join(buf))
            i = j + 1
            continue
        if statement.startswith("esc(", i):
            close = statement.find(")", i)
            if close < 0:
                raise AssertionError("unterminated esc(...) call")
            arg = statement[i + 4:close].strip()
            if arg not in _OPTION_ESC_SAMPLES:
                raise AssertionError("unexpected esc() argument %r - update "
                                     "the sample facts" % arg)
            parts.append(_OPTION_ESC_SAMPLES[arg])
            i = close + 1
            continue
        raise AssertionError(
            "discovered-model option construction is not valid JS: unexpected "
            "character %r at offset %d" % (char, i))
    return "".join(parts)


def test_discovered_model_option_construction_is_valid_js():
    # Regression: the original construction carried a bare backslash outside
    # a string literal (\">\") - a JavaScript SyntaxError at the served page
    # that broke the whole Studio script - and it closed the value attribute
    # before the model id, so the option value/data-url/label were malformed.
    # The statement must tokenize cleanly as JS string literals + esc() calls
    # and produce exactly the correct option markup (value "discovered::<id>",
    # data-url attribute, "<id> - <engine>" label). Expected RED pre-fix.
    script = dashboard.index_html()
    match = re.search(r"discoveredHtml \+=(.*?);", script, re.DOTALL)
    assert match, "discovered-model option construction not found"
    option_html = _eval_js_concat(match.group(1))
    assert option_html == (
        '<option value="discovered::colibri-local"'
        ' data-url="' + COLIBRI_URL + '"'
        '>colibri-local - vLLM</option>')
