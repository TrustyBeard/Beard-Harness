"""T81 red suite: end-to-end Studio-to-Monitor workflow polish, queue
project removal (POST /api/queue/remove) & default "pending" ticket
status (ARCHITECTURE.md §31, HARNESS_ARCHITECTURE.md §40).

Two-Step TDD: committed red (tests + pending ticket) up front; green
lands config.effective_ticket_status + the harness consumers,
architect_compiler.remove_queue_entry + the queue-remove route/button,
the Studio label refresh + build-handoff banner, and the
shutdown_hook / atexit model-unload cleanup with POST /api/shutdown.
Hermetic: loopback 127.0.0.1:0 servers, tmp_path queues, scripted
seams, no network, no sleeps.
"""
import copy
import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness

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


def _queue_file(tmp_path, projects=None):
    q = tmp_path / "projects_queue.json"
    if projects is None:
        projects = [
            {"name": "alpha", "path": "~/x/alpha", "tasks": "tasks.json",
             "priority": 1, "allow_expansion": False, "config_overrides": {}},
            {"name": "beta", "path": "~/x/beta", "tasks": "tasks.json",
             "priority": 2, "allow_expansion": False, "config_overrides": {}},
        ]
    q.write_text(json.dumps({"projects": projects}), encoding="utf-8")
    return q


# --- Section A: effective_ticket_status + harness consumers -----------------

def test_effective_status_pure_defaults():
    assert config.effective_ticket_status({"id": "T1"}) == "pending"
    assert config.effective_ticket_status({"status": ""}) == "pending"
    assert config.effective_ticket_status({"status": None}) == "pending"
    for st in ("pending", "done", "blocked", "skipped_dep"):
        assert config.effective_ticket_status({"status": st}) == st
    assert config.effective_ticket_status("notadict") == ""
    assert config.effective_ticket_status(None) == ""


def _run_pass(monkeypatch, tmp_path, tickets):
    executed = []
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    monkeypatch.setattr(harness, "requeue_blocked_with_hints",
                        lambda *a, **k: False)
    monkeypatch.setattr(harness, "maybe_expand_scope", lambda *a, **k: [])
    monkeypatch.setattr(harness, "apply_runtime_overlay",
                        lambda cfg, root: cfg)
    monkeypatch.setattr(harness, "runtime_stop_requested", lambda root: False)
    monkeypatch.setattr(harness, "record_ticket_telemetry",
                        lambda *a, **k: None)
    monkeypatch.setattr(harness, "attach_scorecard", lambda t, a: None)

    def fake_execute(cfg, wt_dir, ticket, telemetry=None, manifest_data=None):
        executed.append(ticket["id"])
        return True, "ok", []

    monkeypatch.setattr(harness, "execute_ticket", fake_execute)
    manifest = {"project": "p", "description": "d", "tickets": tickets}
    harness.run_overnight_pass({}, str(tmp_path), manifest, tmp_path)
    return executed, manifest


def test_overnight_pass_executes_statusless_tickets(monkeypatch, tmp_path):
    tickets = [{"id": "T1", "title": "a", "scope_files": ["m.py"]},
               {"id": "T2", "title": "b", "status": "done",
                "result": "old", "scope_files": ["m.py"]},
               {"id": "T3", "title": "c", "status": "",
                "scope_files": ["m.py"]}]
    executed, manifest = _run_pass(monkeypatch, tmp_path, tickets)
    assert executed == ["T1", "T3"]
    assert manifest["tickets"][0]["status"] == "done"
    assert manifest["tickets"][2]["status"] == "done"
    assert manifest["tickets"][1]["result"] == "old"


def test_overnight_pass_done_ticket_never_rerun(monkeypatch, tmp_path):
    tickets = [{"id": "T1", "title": "a", "status": "done", "result": "x",
                "scope_files": ["m.py"]}]
    executed, _manifest = _run_pass(monkeypatch, tmp_path, tickets)
    assert executed == []


def _report_cfg():
    return {"clipping": {"result_tail": 2000, "doc_head": 9000},
            "runtime": {"chat_timeout_sec": 30},
            "roles": {"planner_and_triage": {
                "url": "http://plan/v1/chat/completions",
                "model": "plan-model", "temperature": 0.35}}}


def test_morning_report_renders_pending_not_question(tmp_path, monkeypatch):
    prompts = []

    def fake_chat(url, model, messages, **kw):
        prompts.append(messages)
        return "garbage - not planner JSON"

    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    manifest = {"project": "p", "description": "d", "tickets": [
        {"id": "T1", "title": "a"},
        {"id": "T2", "title": "b", "status": "done", "result": "Passed"},
        {"id": "T3", "title": "c", "status": "blocked", "result": "boom"},
    ]}
    text = harness.write_morning_report(_report_cfg(), tmp_path, manifest,
                                        "agent/overnight-x")
    assert "- T1 [pending]:" in text
    assert "[?]" not in text
    assert "- pending: 1" in text
    assert "- done: 1" in text
    assert "- blocked: 1" in text
    assert prompts and "- T1 [pending]:" in str(prompts[-1])


def test_t72_byte_stability_untouched():
    ticket = {"id": "T1", "title": "a", "depends_on": [],
              "scope_files": ["m.py"], "spec_refs": ["ARCHITECTURE.md §1"],
              "notes": "n", "verify_cmd": ".venv/bin/python -m pytest t.py -q"}
    m = {"project_name": "p", "tickets": [copy.deepcopy(ticket)]}
    snap = copy.deepcopy(m)
    out = config.normalize_manifest_ticket_ids(m)
    assert out == snap
    assert m == snap
    assert config.validate_manifest(out) == []


# --- Section B: remove_queue_entry ------------------------------------------

def test_remove_queue_entry_removes_by_path(tmp_path):
    q = _queue_file(tmp_path)
    assert ac.remove_queue_entry(str(q), "~/x/alpha") is True
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["beta"]
    assert data["projects"][0]["priority"] == 2
    assert not list(tmp_path.glob("*.tmp"))


def test_remove_queue_entry_unknown_path_false(tmp_path):
    q = _queue_file(tmp_path)
    before = q.read_text(encoding="utf-8")
    assert ac.remove_queue_entry(str(q), "~/x/ghost") is False
    assert q.read_text(encoding="utf-8") == before


def test_remove_queue_entry_missing_or_corrupt_file(tmp_path):
    assert ac.remove_queue_entry(str(tmp_path / "nope.json"), "~/x") is False
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert ac.remove_queue_entry(str(bad), "~/x") is False


def test_remove_queue_entry_list_shape(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps([
        {"name": "alpha", "path": "~/x/alpha"},
        {"name": "beta", "path": "~/x/beta"}]), encoding="utf-8")
    assert ac.remove_queue_entry(str(q), "~/x/alpha") is True
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["beta"]


def test_remove_queue_entry_bad_target_never_raises(tmp_path):
    q = _queue_file(tmp_path)
    for bad in (None, 42, "", "   ", ["x"]):
        assert ac.remove_queue_entry(str(q), bad) is False
    assert len(json.loads(q.read_text(encoding="utf-8"))["projects"]) == 2


def test_remove_queue_entry_write_failure_false(tmp_path, monkeypatch):
    q = _queue_file(tmp_path)

    def boom(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(ac, "_atomic_write_json", boom)
    assert ac.remove_queue_entry(str(q), "~/x/alpha") is False
    assert len(json.loads(q.read_text(encoding="utf-8"))["projects"]) == 2


def test_remove_queue_entry_scalar_json_false(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text("42", encoding="utf-8")
    assert ac.remove_queue_entry(str(q), "~/x") is False


# --- Section C: /api/queue/remove route + Monitor UI -------------------------

def test_queue_remove_route_removes_and_counts(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    status, body = _request("POST", base_url + "/api/queue/remove",
                            {"path": "~/x/alpha"})
    assert status == 200
    assert body == {"ok": True, "removed": True, "projects": 1}
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["beta"]


def test_queue_remove_unknown_path(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    status, body = _request("POST", base_url + "/api/queue/remove",
                            {"path": "~/x/ghost"})
    assert status == 200
    assert body == {"ok": True, "removed": False, "projects": 2}


def test_queue_remove_bad_shapes(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    for payload in ({}, {"path": 42}, {"path": ""}, {"path": "  "}, "str"):
        status, _body = _request("POST", base_url + "/api/queue/remove",
                                 payload)
        assert status == 400, payload
    assert len(json.loads(q.read_text(encoding="utf-8"))["projects"]) == 2


def test_queue_remove_get_is_405(base_url):
    status, body = _request("GET", base_url + "/api/queue/remove")
    assert status == 405
    assert body["error"] == "method not allowed"


def test_remove_queue_project_seam_never_raises(monkeypatch, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    assert dashboard._remove_queue_project("~/x/alpha") is True
    assert dashboard._remove_queue_project("~/x/ghost") is False

    def raiser(*a):
        raise RuntimeError("boom")

    monkeypatch.setattr(dashboard, "_architect_compiler_module",
                        types.SimpleNamespace(remove_queue_entry=raiser))
    assert dashboard._remove_queue_project("~/x/beta") is False
    monkeypatch.setattr(dashboard, "_architect_compiler_module", None)
    assert dashboard._remove_queue_project("~/x/beta") is False


def test_queue_remove_ui_wired():
    html = dashboard.index_html()
    assert "let queuePaths = [];" in html
    assert "function removeQueueProject(i)" in html
    assert 'fetch("/api/queue/remove"' in html
    assert 'uiText("remove_project")' in html
    assert "&#10005;" in html
    assert "queuePaths[i]" in html


def test_remove_project_key_in_all_catalogs():
    en = dashboard.I18N_CATALOG["en"]
    assert en["remove_project"]
    for lang in ("de", "es"):
        assert dashboard.I18N_CATALOG[lang]["remove_project"]


# --- Section D: Studio label refresh + build-handoff banner ------------------

def test_studio_label_catalog_values():
    en = dashboard.I18N_CATALOG["en"]
    assert en["build_project_files"] == "Generate Plan & Tests"
    assert en["approve_plan_reset"] == "Approve & Start Full Build →"
    assert en["run_now_btn"] == "Start / Resume Code Build"
    assert en["view_build_banner"] == "View Live Code Build in Monitor →"
    for lang in ("de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        for key in ("build_project_files", "approve_plan_reset",
                    "run_now_btn", "view_build_banner",
                    "remove_project", "stop_all_unload"):
            assert table[key].strip(), (lang, key)
        missing = [k for k in en if k not in table]
        extra = [k for k in table if k not in en]
        assert not missing and not extra


def test_frozen_button_ids_kept():
    html = dashboard.index_html()
    for bid in ("compile-btn", "approve-plan-btn", "runner-btn"):
        assert 'id="%s"' % bid in html
    assert 'id="runner-btn" data-i18n="run_now_btn"' in html
    assert 'data-i18n="build_project_files" onclick="compileProject()"' in html
    assert 'data-i18n="approve_plan_reset" onclick="approvePlan()"' in html


def test_build_handoff_banner_wired():
    html = dashboard.index_html()
    assert "build-handoff-banner" in html
    assert ".build-handoff-banner {" in html
    m = re.search(r"async function compileProject\(\)\s*\{(.*?)\n\}",
                  html, re.S)
    assert m
    body = m.group(1)
    assert "build-handoff-banner" in body
    assert body.index("enqueueProject();") < body.index("build-handoff-banner")
    assert "switchTab('monitor')" in body
    assert 'uiText("view_build_banner")' in body


# --- Section E: graceful shutdown + stop-all ----------------------------------

def test_shutdown_route_requires_confirm(monkeypatch, base_url):
    calls = []
    monkeypatch.setattr(dashboard, "shutdown_hook",
                        lambda server: calls.append(server))
    status, _body = _request("POST", base_url + "/api/shutdown", {})
    assert status == 400
    status, _body = _request("POST", base_url + "/api/shutdown",
                             {"confirm": False})
    assert status == 400
    assert calls == []
    status, body = _request("POST", base_url + "/api/shutdown",
                            {"confirm": True})
    assert status == 200
    assert body == {"ok": True, "stopping": True}
    assert len(calls) == 1


def test_shutdown_get_is_405(base_url):
    status, body = _request("GET", base_url + "/api/shutdown")
    assert status == 405
    assert body["error"] == "method not allowed"


def test_default_shutdown_hook_stops_run_and_model(tmp_path, monkeypatch):
    stopped = []
    monkeypatch.setattr(dashboard.server_ctl, "stop_active_server",
                        lambda cfg: stopped.append(cfg))
    timers = []

    class Timer:
        def __init__(self, delay, fn):
            timers.append((delay, fn))

        def start(self):
            pass

    shutdowns = []
    server = types.SimpleNamespace(config={"backend": {}},
                                   root_dir=tmp_path,
                                   shutdown=lambda: shutdowns.append(True))
    dashboard.shutdown_hook(server, _timer=Timer)
    rt = json.loads(
        (tmp_path / ".harness_runtime.json").read_text(encoding="utf-8"))
    assert rt["stop_requested"] is True
    assert stopped == [{"backend": {}}]
    assert len(timers) == 1


def test_default_shutdown_hook_survives_seam_failures(tmp_path, monkeypatch):
    def boom_overlay(*a, **k):
        raise ValueError("bad overlay")

    def boom_stop(cfg):
        raise RuntimeError("no proc")

    monkeypatch.setattr(config, "write_runtime_overlay", boom_overlay)
    monkeypatch.setattr(dashboard.server_ctl, "stop_active_server", boom_stop)
    timers = []

    class Timer:
        def __init__(self, delay, fn):
            timers.append((delay, fn))

        def start(self):
            pass

    server = types.SimpleNamespace(config={}, root_dir=tmp_path,
                                   shutdown=lambda: None)
    dashboard.shutdown_hook(server, _timer=Timer)
    assert len(timers) == 1


def test_atexit_cleanup_calls_stop_and_swallows(monkeypatch):
    calls = []
    monkeypatch.setattr(dashboard.server_ctl, "stop_active_server",
                        lambda cfg: calls.append(cfg))
    dashboard._atexit_cleanup({"a": 1})
    assert calls == [{"a": 1}]

    def raiser(cfg):
        raise RuntimeError("boom")

    monkeypatch.setattr(dashboard.server_ctl, "stop_active_server", raiser)
    dashboard._atexit_cleanup({})  # must not raise


def test_atexit_safety_with_no_resident_server(monkeypatch):
    monkeypatch.setattr(dashboard.server_ctl, "ACTIVE_PROC", None)
    monkeypatch.setattr(dashboard.server_ctl, "ACTIVE_ROLE", None)
    dashboard._atexit_cleanup({})  # real stop: no-op, never raises


def test_create_server_registers_atexit_cleanup(tmp_path, monkeypatch):
    registered = []

    class FakeAtexit:
        @staticmethod
        def register(fn, *args):
            registered.append((fn, args))

    monkeypatch.setattr(dashboard, "atexit", FakeAtexit)
    srv = dashboard.create_server("127.0.0.1", 0, cfg={}, root=str(tmp_path))
    try:
        assert registered and registered[-1][0] is dashboard._atexit_cleanup
        # AR-004 (D1): the injected {} is deep-merged onto the documented
        # defaults before ownership, so the registered cleanup guard
        # carries the merged effective configuration - equal to the
        # defaults, but an owned snapshot rather than the module object.
        registered_cfg = registered[-1][1][0]
        assert isinstance(registered_cfg, dict)
        assert registered_cfg == config.DEFAULT_CONFIG
        assert registered_cfg is not config.DEFAULT_CONFIG
    finally:
        srv.server_close()


def test_stop_all_button_wired():
    html = dashboard.index_html()
    assert 'id="stop-all-btn"' in html
    assert 'data-i18n="stop_all_unload"' in html
    assert 'onclick="stopAllAndUnload()"' in html
    assert "function stopAllAndUnload(" in html
    assert 'fetch("/api/shutdown"' in html
    assert "confirm: true" in html


# --- Section F: docs, manifest & hygiene --------------------------------------

def test_manifest_t81_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    ids = [t["id"] for t in data["tickets"]]
    assert "T81" in ids
    t81 = data["tickets"][ids.index("T81")]
    assert t81["status"] in ("pending", "done")
    assert t81["depends_on"] == ["T80"]
    assert t81["scope_files"] == [
        "config.py", "architect_compiler.py", "harness.py", "dashboard.py",
        "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md", "tasks.json",
        "tests/test_workflow_ux_polish.py"]
    assert t81["verify_cmd"] == (
        ".venv/bin/python -m pytest tests/test_workflow_ux_polish.py -q")
    assert t81["spec_refs"] == ["ARCHITECTURE.md §31",
                                "HARNESS_ARCHITECTURE.md §40"]
    assert config.validate_manifest(data) == []


def test_architecture_doc_mentions_t81():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 31." in text
    assert "/api/queue/remove" in text
    assert "/api/shutdown" in text
    assert "effective_ticket_status" in text
    assert "remove_queue_entry" in text


def test_harness_arch_doc_mentions_t81():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 40." in text
    assert "T81" in text


def test_repo_hygiene_clean():
    import write_guard
    assert write_guard.check_repo_hygiene(ROOT) == []
