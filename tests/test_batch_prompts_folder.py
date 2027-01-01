"""T85 red suite: batch prompts/ folder builder (ARCHITECTURE.md section 35,
HARNESS_ARCHITECTURE.md section 44).

Two-Step TDD: committed red before the universal TDD/coverage default prompt
blocks (ARCHITECT_SYSTEM_PROMPT + build_tasks_prompt), the
architect_compiler.scan_prompts_folder dependency-ordered prompts/ scanner,
the dashboard scan-prompts/batch-prompts seams + routes + Studio checklist
panel + explicit-go-ahead auto-trigger land in the green phase.

Sections: A the prompts/ folder scanner, B universal engineering defaults in
the compiler prompts, C dashboard seams/routes/Studio wiring + chat
auto-trigger, D integration (i18n parity, DOM pins, docs, ticket).
Loopback-only live server fixture (127.0.0.1:0, §6.5); tmp_path everywhere;
zero real sleeps; zero skips; no external network.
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

ROOT = Path(__file__).resolve().parent.parent

BATCH_I18N_KEYS = ("batch_prompts_btn", "batch_prompts_scan",
                   "batch_prompts_queue", "batch_prompts_none",
                   "batch_prompts_done")

T85_SCOPE_FILES = ["architect_compiler.py", "dashboard.py",
                   "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
                   "tasks.json", "tests/test_batch_prompts_folder.py"]


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------

@pytest.fixture()
def base_url():
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG))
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


def _project(tmp_path, prompts=None, subdir="prompts", tasks=None):
    """A target project folder; optional prompts/ files + tasks.json."""
    root = Path(tmp_path) / "proj"
    root.mkdir(parents=True, exist_ok=True)
    if prompts is not None:
        pdir = root / subdir
        pdir.mkdir(parents=True, exist_ok=True)
        for name, text in prompts.items():
            (pdir / name).write_text(text, encoding="utf-8")
    if tasks is not None:
        body = tasks if isinstance(tasks, str) else json.dumps(tasks)
        (root / "tasks.json").write_text(body, encoding="utf-8")
    return root


def _scan(root, *args):
    return architect_compiler.scan_prompts_folder(str(root), *args)


def _ticket(tid, notes="n"):
    return {"id": tid, "title": "t " + tid, "depends_on": [],
            "scope_files": ["a.py"], "spec_refs": [], "notes": notes,
            "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q"}

# ---------------------------------------------------------------------------
# A: scan_prompts_folder - the dependency-ordered prompts/ scanner
# ---------------------------------------------------------------------------

def test_scan_missing_prompts_dir_returns_empty(tmp_path):
    root = _project(tmp_path)
    assert _scan(root) == []


def test_scan_bad_inputs_return_empty(tmp_path):
    assert _scan(None) == []
    assert _scan("") == []
    assert _scan(123) == []
    assert _scan(tmp_path / "nope") == []
    plain = tmp_path / "plain.txt"
    plain.write_text("x", encoding="utf-8")
    assert _scan(plain) == []
    file_prompts = tmp_path / "fp"
    file_prompts.mkdir()
    (file_prompts / "prompts").write_text("x", encoding="utf-8")
    assert _scan(file_prompts) == []


def test_scan_filters_extensions(tmp_path):
    root = _project(tmp_path, prompts={
        "keep1.md": "First idea.\n", "keep2.txt": "Second idea.\n",
        "keep3.MD": "Third idea.\n", "skip1.py": "x = 1\n",
        "skip2.csv": "a,b\n", "skip3": "no suffix\n"})
    files = [p["file"] for p in _scan(root)]
    assert files == ["keep1.md", "keep2.txt", "keep3.MD"]


def test_scan_strips_stop_wait_for_approval_directive(tmp_path):
    root = _project(tmp_path, prompts={
        "a.md": ("Build the settings screen.\n"
                 "STOP - READ-ONLY: wait for approval before modifying "
                 "any files.\n"
                 "Wait for approval before touching anything.\n")})
    rec = _scan(root)[0]
    assert "Build the settings screen." in rec["summary"]
    assert "STOP" not in rec["summary"]
    assert "approval" not in rec["summary"].lower()


def test_scan_title_from_heading(tmp_path):
    root = _project(tmp_path,
                    prompts={"a.md": "# My Title\nBody text here.\n"})
    assert _scan(root)[0]["title"] == "My Title"


def test_scan_title_fallbacks(tmp_path):
    root = _project(tmp_path, prompts={
        "first.md": "First line here.\n# Later heading\n",
        "empty.md": "",
        "blank.md": "   \n\n"})
    recs = {p["file"]: p for p in _scan(root)}
    assert recs["first.md"]["title"] == "First line here."
    assert recs["empty.md"]["title"] == "empty"
    assert recs["blank.md"]["title"] == "blank"


def test_scan_summary_clip(tmp_path):
    root = _project(tmp_path,
                    prompts={"a.md": "word " * 300 + "\n"})
    rec = _scan(root)[0]
    assert len(rec["summary"]) <= 200
    assert rec["summary"].startswith("word word")


def test_scan_dependency_by_owned_filename(tmp_path):
    root = _project(tmp_path, prompts={
        "01_config.md": "Add config.py with the thermal keys.\n",
        "02_ui.md": "The settings screen reads config.py values.\n"})
    recs = _scan(root)
    assert [p["file"] for p in recs] == ["01_config.md", "02_ui.md"]
    assert recs[0]["depends_on"] == []
    assert recs[1]["depends_on"] == ["01_config.md"]


def test_scan_dependency_by_layer_keyword(tmp_path):
    root = _project(tmp_path, prompts={
        "01_i18n.md": "Add the i18n translation catalog.\n",
        "02_screen.md": "The settings screen uses the i18n catalog.\n"})
    recs = _scan(root)
    assert [p["file"] for p in recs] == ["01_i18n.md", "02_screen.md"]
    assert recs[1]["depends_on"] == ["01_i18n.md"]


def test_scan_owner_exempt_from_layer_dependency(tmp_path):
    root = _project(tmp_path, prompts={
        "a.md": ("Add the config schema.\n"
                 "Also show config values in the UI.\n")})
    rec = _scan(root)[0]
    assert rec["depends_on"] == []


def test_scan_independent_prompts_alphabetical(tmp_path):
    root = _project(tmp_path, prompts={
        "02_b.md": "Build the b screen.\n",
        "01_a.md": "Build the a screen.\n"})
    assert [p["file"] for p in _scan(root)] == ["01_a.md", "02_b.md"]

def test_scan_cycle_breaks_alphabetically(tmp_path):
    root = _project(tmp_path, prompts={
        "a.md": "Add b.md helper.\nThe screen imports a.md.\n",
        "b.md": "Add a.md module.\nThe panel imports b.md.\n"})
    recs = _scan(root)
    assert [p["file"] for p in recs] == ["a.md", "b.md"]
    assert recs[0]["depends_on"] == ["b.md"]
    assert recs[1]["depends_on"] == ["a.md"]


def test_scan_containment_refusals(tmp_path):
    root = _project(tmp_path, prompts={"a.md": "Build a.\n"})
    assert _scan(root, "../etc") == []
    assert _scan(root, "/etc") == []


def test_scan_skips_symlink_escape(tmp_path):
    root = tmp_path / "proj"
    pdir = root / "prompts"
    pdir.mkdir(parents=True)
    (pdir / "ok.md").write_text("Keep me.\n", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("secret content\n", encoding="utf-8")
    (pdir / "escape.md").symlink_to(outside)
    recs = _scan(root)
    assert [p["file"] for p in recs] == ["ok.md"]


def test_scan_skips_unreadable_file(tmp_path):
    root = tmp_path / "proj"
    pdir = root / "prompts"
    pdir.mkdir(parents=True)
    (pdir / "good.md").write_text("Good content.\n", encoding="utf-8")
    (pdir / "broken.md").symlink_to(pdir / "ghost.md")
    recs = _scan(root)
    assert [p["file"] for p in recs] == ["good.md"]


def test_scan_prunes_sensitive_and_hidden_names(tmp_path):
    root = tmp_path / "proj"
    pdir = root / "prompts"
    pdir.mkdir(parents=True)
    (pdir / "a.md").write_text("Build a.\n", encoding="utf-8")
    (pdir / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (pdir / "notes.key").write_text("key\n", encoding="utf-8")
    (pdir / "harness_config.json").write_text("{}", encoding="utf-8")
    (pdir / ".hidden.md").write_text("hidden\n", encoding="utf-8")
    assert [p["file"] for p in _scan(root)] == ["a.md"]


def test_scan_ignores_subdirectories(tmp_path):
    root = tmp_path / "proj"
    pdir = root / "prompts"
    (pdir / "sub").mkdir(parents=True)
    (pdir / "sub" / "inner.md").write_text("inner\n", encoding="utf-8")
    (pdir / "top.md").write_text("top\n", encoding="utf-8")
    assert [p["file"] for p in _scan(root)] == ["top.md"]


def test_scan_subdir_parameter_and_blank_default(tmp_path):
    root = tmp_path / "proj"
    sdir = root / "specs"
    sdir.mkdir(parents=True)
    (sdir / "s.md").write_text("Spec idea.\n", encoding="utf-8")
    pdir = root / "prompts"
    pdir.mkdir()
    (pdir / "p.md").write_text("Prompt idea.\n", encoding="utf-8")
    assert [p["file"] for p in _scan(root, "specs")] == ["s.md"]
    assert [p["file"] for p in _scan(root, "")] == ["p.md"]


def test_scan_record_shape(tmp_path):
    root = _project(tmp_path, prompts={"a.md": "Build a module.\n"})
    rec = _scan(root)[0]
    assert set(rec) == {"file", "title", "summary", "depends_on"}
    assert isinstance(rec["file"], str)
    assert isinstance(rec["title"], str)
    assert isinstance(rec["summary"], str)
    assert isinstance(rec["depends_on"], list)

# ---------------------------------------------------------------------------
# B: universal engineering defaults in the compiler prompts
# ---------------------------------------------------------------------------

def test_system_prompt_carries_universal_defaults():
    prompt = architect_compiler.ARCHITECT_SYSTEM_PROMPT
    for needle in ("Two-Step TDD", "red tests", "green implementation",
                   "sequential depends_on chaining", "tasks.json",
                   "colliding duplicate queue entries",
                   "100% stdlib trace line coverage",
                   "zero skipped tests"):
        assert needle in prompt, needle


def test_system_prompt_growth_is_append_only():
    prompt = architect_compiler.ARCHITECT_SYSTEM_PROMPT
    assert prompt.startswith(
        "You are the Systems Architect of beard-harness")
    # T88: append-only is an ordering contract - later tickets keep
    # appending AFTER the universal-defaults clause, so pin its position
    # relative to the frozen earlier clauses instead of a fixed tail
    # window (a fixed window breaks on every subsequent append).
    assert prompt.index("zero skipped tests") > prompt.index(
        "BASE_ARCHITECTURE.md section 20 logging baseline")


def test_system_prompt_frozen_blocks_survive_the_append():
    prompt = architect_compiler.ARCHITECT_SYSTEM_PROMPT
    assert architect_compiler.CONSENSUS_OPENING in prompt
    assert architect_compiler.CONSENSUS_CLOSING in prompt
    assert "BASE_ARCHITECTURE.md section 20 logging baseline" in prompt
    assert "domain-language" in prompt
    assert "<spec>" in prompt
    assert "just build it" in prompt
    assert "Respect the red lines of BASE_ARCHITECTURE.md section 19" in prompt


def test_build_tasks_prompt_carries_universal_default_rules():
    out = architect_compiler.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("Two-Step TDD", "red tests first",
                   "sequential depends_on", "tasks.json",
                   "colliding duplicate queue entries",
                   "100% stdlib trace line coverage",
                   "zero skipped tests"):
        assert needle in out, needle


def test_build_tasks_prompt_frozen_rules_survive():
    out = architect_compiler.build_tasks_prompt("## ARCH\n", "a transcript")
    assert r"ids match ^T\d+$" in out
    assert "scope_files are repo-relative paths, non-empty" in out
    assert config.VERIFY_PREFIX in out
    assert "spec_refs point at the ARCHITECTURE.md sections" in out
    assert "depends_on may only reference tickets defined EARLIER" in out

# ---------------------------------------------------------------------------
# C: dashboard seams, routes, chat auto-trigger
# ---------------------------------------------------------------------------

def test_scan_seam_rejects_bad_payloads():
    with pytest.raises(ValueError):
        dashboard.architect_scan_prompts(None)
    with pytest.raises(ValueError):
        dashboard.architect_scan_prompts({})
    with pytest.raises(ValueError):
        dashboard.architect_scan_prompts({"target_path": "  "})


def test_scan_seam_returns_ordered_prompts(tmp_path):
    root = _project(tmp_path, prompts={
        "01_config.md": "Add config.py with the thermal keys.\n",
        "02_ui.md": "The settings screen reads config.py values.\n"})
    out = dashboard.architect_scan_prompts({"target_path": str(root)})
    assert out["ok"] is True
    assert [p["file"] for p in out["prompts"]] == ["01_config.md",
                                                   "02_ui.md"]


def test_batch_seam_rejects_bad_payloads(tmp_path):
    root = _project(tmp_path, prompts={"a.md": "Build a.\n"})
    with pytest.raises(ValueError):
        dashboard.architect_batch_prompts(None)
    with pytest.raises(ValueError):
        dashboard.architect_batch_prompts({"selected": ["a.md"]})
    with pytest.raises(ValueError):
        dashboard.architect_batch_prompts({"target_path": str(root)})
    with pytest.raises(ValueError):
        dashboard.architect_batch_prompts({"target_path": str(root),
                                           "selected": []})
    with pytest.raises(ValueError):
        dashboard.architect_batch_prompts({"target_path": str(root),
                                           "selected": "a.md"})
    with pytest.raises(ValueError):
        dashboard.architect_batch_prompts(
            {"target_path": str(tmp_path / "nope"), "selected": ["a.md"]})


def test_batch_seam_appends_dependency_chained_tickets(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = _project(
        tmp_path,
        prompts={"01_config.md": "Add config.py with the keys.\n",
                 "02_ui.md": "The settings screen reads config.py.\n",
                 "03_api.md": "The api client reads config.py too.\n"},
        tasks={"project_name": "proj", "tickets": [_ticket("T1")]})
    out = dashboard.architect_batch_prompts(
        {"target_path": str(root),
         "selected": ["03_api.md", "02_ui.md", "01_config.md"]})
    assert out["ok"] is True
    assert out["added"] == 3
    assert out["tickets"] == ["T2", "T3", "T4"]
    assert out["duplicate"] is False
    data = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == ["T1", "T2", "T3", "T4"]
    assert tickets[1]["depends_on"] == []
    assert tickets[2]["depends_on"] == ["T2"]
    # T4 chains onto T3 (sequential) AND maps its file-level dep onto T2.
    assert tickets[3]["depends_on"] == ["T3", "T2"]
    assert "prompts/01_config.md" in tickets[1]["notes"]
    assert "prompts/02_ui.md" in tickets[2]["notes"]
    assert "prompts/03_api.md" in tickets[3]["notes"]


def test_batch_seam_continues_ids_from_max(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = _project(tmp_path, prompts={"a.md": "Build a module.\n"},
                    tasks={"project_name": "proj",
                           "tickets": [_ticket("T2"), _ticket("T10")]})
    out = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md"]})
    assert out["tickets"] == ["T11"]

def test_batch_seam_is_idempotent_per_prompt_file(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = _project(tmp_path, prompts={"a.md": "Build a module.\n"})
    first = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md"]})
    assert first["added"] == 1
    second = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md"]})
    assert second["added"] == 0
    assert second["tickets"] == []
    assert second["duplicate"] is True
    data = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    assert len(data["tickets"]) == 1


def test_batch_seam_ignores_unknown_selections(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = _project(tmp_path, prompts={"a.md": "Build a module.\n"})
    out = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md", "nope.md"]})
    assert out["added"] == 1
    assert out["tickets"] == ["T1"]


def test_batch_seam_handles_manifest_forms(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    # no tasks.json yet -> minimal manifest created
    r1 = _project(tmp_path / "a", prompts={"x.md": "Build x.\n"})
    out1 = dashboard.architect_batch_prompts(
        {"target_path": str(r1), "selected": ["x.md"]})
    assert out1["added"] == 1
    data1 = json.loads((r1 / "tasks.json").read_text(encoding="utf-8"))
    assert data1["project_name"] == "proj"
    assert len(data1["tickets"]) == 1
    # bare-list tasks.json -> wrapped, old ticket preserved
    r2 = _project(tmp_path / "b", prompts={"y.md": "Build y.\n"},
                  tasks=[_ticket("T1")])
    out2 = dashboard.architect_batch_prompts(
        {"target_path": str(r2), "selected": ["y.md"]})
    assert out2["added"] == 1
    data2 = json.loads((r2 / "tasks.json").read_text(encoding="utf-8"))
    assert isinstance(data2, dict)
    assert [t["id"] for t in data2["tickets"]] == ["T1", "T2"]
    # corrupt tasks.json -> fresh minimal manifest
    r3 = _project(tmp_path / "c", prompts={"z.md": "Build z.\n"},
                  tasks="{not json")
    out3 = dashboard.architect_batch_prompts(
        {"target_path": str(r3), "selected": ["z.md"]})
    assert out3["added"] == 1
    data3 = json.loads((r3 / "tasks.json").read_text(encoding="utf-8"))
    assert len(data3["tickets"]) == 1
    # dict manifest without project_name + a non-dict junk entry
    r4 = _project(tmp_path / "d", prompts={"w.md": "Build w.\n"},
                  tasks={"tickets": ["junk", _ticket("T3")]})
    out4 = dashboard.architect_batch_prompts(
        {"target_path": str(r4), "selected": ["w.md"]})
    assert out4["added"] == 1
    assert out4["tickets"] == ["T4"]
    data4 = json.loads((r4 / "tasks.json").read_text(encoding="utf-8"))
    assert data4["project_name"] == "proj"
    assert [t["id"] for t in data4["tickets"] if isinstance(t, dict)] == [
        "T3", "T4"]


def test_batch_seam_ticket_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = _project(tmp_path,
                    prompts={"01_config.md": "Add config.py with keys.\n"})
    dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["01_config.md"]})
    data = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    t = data["tickets"][-1]
    assert re.fullmatch(r"T\d+", t["id"])
    assert t["status"] == "pending"
    assert t["title"] == "Add config.py with keys."
    assert t["scope_files"] == ["tests/test_01_config.py"]
    assert t["verify_cmd"] == (".venv/bin/python -m pytest "
                               "tests/test_01_config.py -q")
    assert isinstance(t["depends_on"], list)
    assert "prompts/01_config.md" in t["notes"]


def test_batch_seam_enqueues_directory_once(tmp_path, monkeypatch):
    qfile = tmp_path / "queue.json"
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(qfile))
    root = _project(tmp_path, prompts={"a.md": "Build a.\n"})
    first = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md"]})
    assert first["duplicate"] is False
    qdata = json.loads(qfile.read_text(encoding="utf-8"))
    projects = qdata["projects"] if isinstance(qdata, dict) else qdata
    assert len(projects) == 1
    assert str(root) in json.dumps(projects)
    second = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md"]})
    assert second["duplicate"] is True
    qdata2 = json.loads(qfile.read_text(encoding="utf-8"))
    projects2 = qdata2["projects"] if isinstance(qdata2, dict) else qdata2
    assert len(projects2) == 1

def test_chat_batch_flag_requires_prompts_and_approval(tmp_path):
    msgs = [{"role": "user", "content": "just build it"}]
    root = _project(tmp_path, prompts={"a.md": "Build a.\n"})
    assert dashboard._chat_batch_prompts_flag(msgs, str(root)) is True
    empty = _project(tmp_path / "e")
    assert dashboard._chat_batch_prompts_flag(msgs, str(empty)) is False
    assert dashboard._chat_batch_prompts_flag(
        [{"role": "user", "content": "tell me more"}], str(root)) is False
    assert dashboard._chat_batch_prompts_flag(msgs, None) is False
    assert dashboard._chat_batch_prompts_flag(msgs, "  ") is False


def test_chat_route_emits_batch_flag_only_when_triggered(monkeypatch,
                                                         base_url, tmp_path):
    root = _project(tmp_path, prompts={"a.md": "Build a.\n"})
    plain = _project(tmp_path / "plain")
    monkeypatch.setattr(dashboard, "_chat_send_with_role",
                        lambda messages, role, target_path=None,
                        cfg=None: {"reply": "done"})
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}],
                             "target_path": str(root)})
    assert status == 200
    assert body["reply"] == "done"
    assert body["batch_prompts"] is True
    monkeypatch.setattr(dashboard, "_chat_send_with_role",
                        lambda messages, role, target_path=None,
                        cfg=None: "strdone")
    status, body2 = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user",
                                            "content": "just build it"}],
                              "target_path": str(root)})
    assert status == 200
    assert body2 == {"reply": "strdone", "batch_prompts": True}
    status, body3 = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user",
                                            "content": "just build it"}],
                              "target_path": str(plain)})
    assert status == 200
    assert body3 == {"reply": "strdone"}
    monkeypatch.setattr(dashboard, "_chat_send_with_role",
                        lambda messages, role, target_path=None,
                        cfg=None:
                        {"reply": "<spec>plan</spec>"})
    status, body4 = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user",
                                            "content": "just build it"}],
                              "target_path": str(root)})
    assert status == 200
    assert body4["auto_build"] is True
    assert body4["batch_prompts"] is True


def test_scan_and_batch_routes_over_http(base_url, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = _project(tmp_path, prompts={"a.md": "Build a module.\n"})
    status, body = _request("POST", base_url + "/api/architect/scan-prompts",
                            {"target_path": str(root)})
    assert status == 200 and body["ok"] is True
    assert body["prompts"][0]["file"] == "a.md"
    status, body = _request("POST", base_url + "/api/architect/scan-prompts",
                            {})
    assert status == 400 and "error" in body
    status, body = _request("POST", base_url + "/api/architect/batch-prompts",
                            {"target_path": str(root), "selected": ["a.md"]})
    assert status == 200 and body["ok"] is True and body["added"] == 1


def test_batch_routes_get_is_405(base_url):
    for route in ("/api/architect/scan-prompts", "/api/architect/batch-prompts"):
        status, body = _request("GET", base_url + route)
        assert status == 405 and "error" in body, route


def test_batch_route_rejects_empty_payload(base_url):
    status, body = _request("POST", base_url + "/api/architect/batch-prompts",
                            {})
    assert status == 400 and "error" in body


def test_batch_routes_map_seam_failures_to_502(monkeypatch, base_url):
    def boom(payload):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(dashboard, "architect_scan_prompts", boom)
    status, body = _request("POST", base_url + "/api/architect/scan-prompts",
                            {"target_path": "/tmp"})
    assert status == 502 and "error" in body
    monkeypatch.setattr(dashboard, "architect_batch_prompts", boom)
    status, body = _request("POST", base_url + "/api/architect/batch-prompts",
                            {"target_path": "/tmp", "selected": ["a.md"]})
    assert status == 502 and "error" in body

# ---------------------------------------------------------------------------
# D: integration - i18n parity, DOM pins, docs, ticket
# ---------------------------------------------------------------------------

def test_batch_prompts_i18n_keys_present_in_all_languages():
    catalog = dashboard.I18N_CATALOG
    for lang in ("en", "de", "es"):
        for key in BATCH_I18N_KEYS:
            assert key in catalog[lang], (lang, key)
            assert isinstance(catalog[lang][key], str)
            assert catalog[lang][key].strip()


def test_i18n_catalog_key_sets_stay_parallel():
    catalog = dashboard.I18N_CATALOG
    assert set(catalog) == {"en", "de", "es"}
    assert set(catalog["en"]) == set(catalog["de"]) == set(catalog["es"])


def test_batch_prompts_dom_wiring():
    html = dashboard.index_html()
    for dom_id in ("batch-prompts-btn", "batch-prompts-panel",
                   "batch-prompts-list", "batch-prompts-queue-btn",
                   "batch-prompts-output"):
        assert 'id="%s"' % dom_id in html, dom_id
    assert 'onclick="openBatchPrompts()"' in html
    assert 'onclick="queueBatchPrompts()"' in html
    assert "function openBatchPrompts" in html
    assert "function queueBatchPrompts" in html
    assert html.count("<script>") == 1


def test_batch_prompts_route_literals_registered():
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/architect/scan-prompts"' in src
    assert '"/api/architect/batch-prompts"' in src


def test_batch_prompts_data_i18n_keys_resolve():
    html = dashboard.index_html()
    keys = set(re.findall(r'data-i18n="(batch_prompts_[a-z_]+)"', html))
    assert keys, "expected data-i18n attributes on the batch UI"
    en = dashboard.I18N_CATALOG["en"]
    for key in keys:
        assert key in en and en[key].strip(), key


def test_architecture_doc_covers_batch_prompts():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 35." in text
    assert "scan_prompts_folder" in text
    assert "batch-prompts" in text
    assert "T85" in text


def test_harness_architecture_doc_covers_batch_prompts():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 44." in text
    assert "scan_prompts_folder" in text


def test_tasks_json_t85_present_and_done():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    matches = [t for t in data["tickets"] if t.get("id") == "T85"]
    assert len(matches) == 1
    t = matches[0]
    assert t["status"] == "done"
    assert "T84" in t["depends_on"]
    assert t["scope_files"] == T85_SCOPE_FILES
    assert t["verify_cmd"].startswith(".venv/bin/python -m pytest")
    assert t["verify_cmd"].endswith("-q")
    assert isinstance(t.get("result"), str)
    assert t["result"].strip()


def test_repo_manifest_stays_valid():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    assert config.validate_manifest({"tickets": data["tickets"]}) == []