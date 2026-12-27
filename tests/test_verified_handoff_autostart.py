"""T87 red suite: Verified Blueprint Queue Handoff + auto runner start.

Two-Step TDD, committed red up-front; stays red until the T87 green
implementation lands (ARCHITECTURE.md §37, HARNESS_ARCHITECTURE.md §46):

A. architect_compiler.queue_entry_present - pure read-back verifier
   (present/absent, bad targets, missing/corrupt file, list+dict
   shapes, strip, never raises)
B. handoff_compiled_blueprint - the queue write is read back through
   the compiler seam; spawn_queue_runner runs only once the entry is
   confirmed; queue_verified/runner_started/handoff_warning keys; the
   frozen ok-True-on-append-failure seam contract stays; a stub seam
   predating the verifier keeps the legacy trust-the-append behavior
C. routes - POST /api/architect/handoff answers 409 with a plain-
   English warning on an unverified queue (200 passthrough carries
   runner_started); POST /api/architect/queue answers 502 when the
   entry cannot be confirmed; the frozen exact-body success shape is
   byte-unchanged
D. UI static pins - renderQueue disables #runner-btn on an empty
   queue + localized queue_empty_hint beside the frozen "Nothing
   queued yet" note; handoffCompiledBlueprint renders the warning as
   err-text; runner-btn tag + startQueueRunner empty guard intact
E. i18n - queue_empty_hint in en/de/es + strict parity
F. docs (section 37/46 + section-1 rows) + tasks.json T87 shape +
   manifest validate

Loopback-only route probes (127.0.0.1:0); tmp_path fixtures;
monkeypatched seams; no real processes, no sleeps.
"""
import copy
import json
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler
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


def _html():
    return dashboard.index_html()


def _wire_handoff_seams(monkeypatch, tmp_path, spawn_result=True):
    """Ok-merge seam + spawn recorder; the real append/read-back runs on
    the tmp queue file (root=tmp_path)."""
    spawned = []

    def spawn():
        spawned.append(spawn_result)
        return spawn_result

    monkeypatch.setattr(dashboard, "spawn_queue_runner", spawn)
    monkeypatch.setattr(dashboard, "merge_completed_build",
                        lambda payload, run_cmd=None, root=None:
                        {"ok": True, "merged": True, "gate": "bypassed"})
    proj = tmp_path / "proj"
    proj.mkdir()
    return proj, spawned

# --- A. compiler read-back verifier ------------------------------------------

def test_queue_entry_present_confirms_and_rejects(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [{"name": "a", "path": "/tmp/x/a"}]}),
                 encoding="utf-8")
    assert hasattr(architect_compiler, "queue_entry_present")
    assert architect_compiler.queue_entry_present(str(q), "/tmp/x/a") is True
    assert architect_compiler.queue_entry_present(str(q), "/tmp/x/b") is False


def test_queue_entry_present_rejects_bad_targets(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [{"path": "/tmp/x/a"}]}),
                 encoding="utf-8")
    for bad in (None, 42, "", "   ", ["/tmp/x/a"]):
        assert architect_compiler.queue_entry_present(str(q), bad) is False


def test_queue_entry_present_missing_or_corrupt_file(tmp_path):
    missing = tmp_path / "nope.json"
    assert (architect_compiler.queue_entry_present(
        str(missing), "/tmp/x/a") is False)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json{{", encoding="utf-8")
    assert (architect_compiler.queue_entry_present(
        str(bad), "/tmp/x/a") is False)


def test_queue_entry_present_shapes_and_strip(tmp_path):
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps([{"path": "/tmp/x/a"}]), encoding="utf-8")
    assert (architect_compiler.queue_entry_present(
        str(bare), "  /tmp/x/a  ") is True)
    wrong_shape = tmp_path / "wrong.json"
    wrong_shape.write_text(json.dumps({"projects": "not-a-list"}),
                           encoding="utf-8")
    assert (architect_compiler.queue_entry_present(
        str(wrong_shape), "/tmp/x/a") is False)
    mixed = tmp_path / "mixed.json"
    mixed.write_text(json.dumps({"projects": ["str-item",
                                              {"path": "/tmp/x/a"}]}),
                     encoding="utf-8")
    assert (architect_compiler.queue_entry_present(
        str(mixed), "/tmp/x/a") is True)

# --- B. handoff seam: verified queue handoff ---------------------------------

def test_handoff_verified_queue_spawns_runner(tmp_path, monkeypatch):
    proj, spawned = _wire_handoff_seams(monkeypatch, tmp_path)
    r = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                             root=str(tmp_path))
    assert r["ok"] is True
    assert r["queued"] is True
    assert r.get("queue_verified") is True
    assert r.get("runner_started") is True
    assert spawned == [True]
    qdata = json.loads(
        (tmp_path / dashboard.QUEUE_FILE).read_text(encoding="utf-8"))
    assert any(p["path"] == str(proj) for p in qdata["projects"])


def test_handoff_runner_already_running_reports_false(tmp_path, monkeypatch):
    proj, spawned = _wire_handoff_seams(monkeypatch, tmp_path,
                                        spawn_result=False)
    r = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                             root=str(tmp_path))
    assert r.get("queue_verified") is True
    assert r.get("runner_started") is False
    assert spawned == [False]


def test_handoff_append_failure_never_spawns(tmp_path, monkeypatch):
    proj, spawned = _wire_handoff_seams(monkeypatch, tmp_path)

    def append_boom(*a, **k):
        raise RuntimeError("queue down")

    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "append_queue_entry", append_boom)
    r = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                             root=str(tmp_path))
    assert r["ok"] is True  # frozen contract: the merge stays successful
    assert r["queued"] is False
    assert r.get("queue_verified") is False
    assert r.get("runner_started") is False
    assert spawned == []  # T87: no runner for an unverified queue
    warning = r.get("handoff_warning") or ""
    assert str(proj) in warning
    assert "merge" in warning.lower()
    assert "queue" in warning.lower()
    assert "not started" in warning.lower()


def test_handoff_unconfirmed_entry_never_spawns(tmp_path, monkeypatch):
    proj, spawned = _wire_handoff_seams(monkeypatch, tmp_path)
    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "queue_entry_present", lambda *a, **k: False,
                        raising=False)
    r = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                             root=str(tmp_path))
    assert r["ok"] is True
    assert r["queued"] is True
    assert r.get("queue_verified") is False
    assert r.get("runner_started") is False
    assert spawned == []
    assert str(proj) in (r.get("handoff_warning") or "")


def test_handoff_stub_seam_without_verifier_trusts_append(tmp_path,
                                                          monkeypatch):
    proj, spawned = _wire_handoff_seams(monkeypatch, tmp_path)
    stub = types.ModuleType("ac_stub")
    stub.append_queue_entry = lambda *a, **k: {"projects": [],
                                               "duplicate": False}
    monkeypatch.setattr(dashboard, "_architect_compiler_module", stub)
    r = dashboard.handoff_compiled_blueprint({"project_path": str(proj)},
                                             root=str(tmp_path))
    assert r["queued"] is True
    assert r.get("queue_verified") is True
    assert r.get("runner_started") is True
    assert spawned == [True]

# --- C. routes: 409 handoff / 502 enqueue read-back --------------------------

def test_handoff_route_200_passthrough_runner_started(base_url, tmp_path,
                                                      monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner",
                        lambda: (spawned.append(True), True)[1])
    monkeypatch.setattr(dashboard, "merge_completed_build",
                        lambda payload, run_cmd=None, root=None:
                        {"ok": True, "merged": True})
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/handoff",
                            {"project_path": str(proj)})
    assert status == 200
    assert body["ok"] is True
    assert body.get("queue_verified") is True
    assert body.get("runner_started") is True
    assert spawned == [True]


def test_handoff_route_409_on_unverified_queue(base_url, tmp_path,
                                               monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    spawned = []
    monkeypatch.setattr(dashboard, "spawn_queue_runner",
                        lambda: spawned.append(True))
    monkeypatch.setattr(dashboard, "merge_completed_build",
                        lambda payload, run_cmd=None, root=None:
                        {"ok": True, "merged": True})
    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "queue_entry_present", lambda *a, **k: False,
                        raising=False)
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/handoff",
                            {"project_path": str(proj)})
    assert status == 409
    assert body["ok"] is False
    assert body.get("queue_verified") is False
    assert str(proj) in body.get("error", "")
    assert spawned == []


def test_queue_route_502_on_unconfirmed_entry(base_url, tmp_path,
                                              monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "queue_entry_present", lambda *a, **k: False,
                        raising=False)
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "p", "path": "~/projects/p"})
    assert status == 502
    assert "could not be confirmed" in body.get("error", "")


def test_queue_route_success_body_unchanged(base_url, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    status, body = _request("POST", base_url + "/api/architect/queue",
                            {"name": "proj", "path": "~/projects/proj",
                             "priority": 2})
    assert status == 200
    assert body == {"queued": True, "projects": 1, "duplicate": False}


def test_enqueue_stub_seam_without_verifier_keeps_legacy(monkeypatch):
    seen = []

    def fake_append(*args, **kw):
        seen.append(args)
        return {"projects": [{"path": args[2]}], "duplicate": False}

    stub = types.ModuleType("ac_stub")
    stub.append_queue_entry = fake_append
    monkeypatch.setattr(dashboard, "_architect_compiler_module", stub)
    result = dashboard.architect_enqueue(
        {"name": "t87-probe", "path": "/tmp/t87_probe_unique_path_xyz"})
    assert result["queued"] is True
    assert result["duplicate"] is False
    assert len(seen) == 1

# --- D. UI static pins --------------------------------------------------------

def test_render_queue_disables_runner_on_empty():
    html = _html()
    start = html.index("function renderQueue(")
    end = html.index("async function loadCommits()")
    body = html[start:end]
    assert "Nothing queued yet" in body  # frozen empty-state line stays
    assert "Open the Architect Studio" in body
    assert 'getElementById("runner-btn")' in body
    assert "runnerBtn.disabled = !projects.length" in body
    assert 'uiText("queue_empty_hint")' in body


def test_handoff_js_warns_on_failed_verification():
    html = _html()
    start = html.index("async function handoffCompiledBlueprint")
    end = html.index("async function compileProject()")
    body = html[start:end]
    assert "Blueprint handoff complete" in body  # frozen success banner
    assert "res.error" in body
    assert "err-text" in body


def test_runner_button_tag_and_start_guard_intact():
    html = _html()
    assert 'id="runner-btn" data-i18n="run_now_btn"' in html
    assert 'onclick="startQueueRunner()"' in html
    start = html.index("function startQueueRunner()")
    end = html.index("function loadLogs()")
    assert "Queue is empty - nothing to run." in html[start:end]


# --- E. i18n ------------------------------------------------------------------

def test_queue_empty_hint_in_all_catalogs():
    en = dashboard.I18N_CATALOG["en"]
    assert "queue_empty_hint" in en
    assert en["queue_empty_hint"].strip()
    assert "Architect Studio" in en["queue_empty_hint"]
    for lang in ("de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        assert table["queue_empty_hint"].strip()
        missing = [k for k in en if k not in table]
        extra = [k for k in table if k not in en]
        assert not missing and not extra


# --- F. docs + manifest ---------------------------------------------------------

def test_docs_sections_and_rows():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 37." in arch
    assert "queue_entry_present" in arch
    harness_doc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 46." in harness_doc
    assert "T87" in harness_doc
    dash_rows = [ln for ln in arch.splitlines()
                 if ln.startswith("| `dashboard.py`")]
    assert dash_rows and "T87" in dash_rows[0]
    comp_rows = [ln for ln in arch.splitlines()
                 if ln.startswith("| `architect_compiler.py`")]
    assert comp_rows and "T87" in comp_rows[0]


def test_t87_ticket_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"]
    # T88: count-independent per the T86 pattern - appending a later
    # ticket must never break this pin.
    matches = [t for t in tickets if t.get("id") == "T87"]
    assert len(matches) == 1
    t87 = matches[0]
    assert t87["depends_on"] == ["T86"]
    assert "dashboard.py" in t87["scope_files"]
    assert "tests/test_verified_handoff_autostart.py" in t87["scope_files"]
    assert (t87["verify_cmd"] == ".venv/bin/python -m pytest "
                                 "tests/test_verified_handoff_autostart.py -q")
    assert config.validate_manifest(data) == []