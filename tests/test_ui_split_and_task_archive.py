"""Two-step TDD suite for T95 (ARCHITECTURE.md §45, HARNESS_ARCHITECTURE.md §54) -
committed red up-front; stays red until the zero-build ui/ asset extraction and
the historical tasks_archive.json rotation land in the green phase.

Sections:
  A. standalone ui/ assets on disk + byte-faithful index_html() assembly
  B. /ui/ static serving (allowlist, traversal 400, missing 404, MIME types)
  C. load_i18n_catalog() aggregation + I18N_CATALOG file parity
  D. config.archive_completed_tickets rotation semantics
  E. archive-aware numbering (validate_manifest archived_ids, compiler
     prior-ids scan, batch-prompts max id) + the config flag validation
  F. opt-in harness rotation hook (maybe_archive_manifest + the
     run_overnight_pass auto_archive_completed seam)

Loopback-only live server fixtures (127.0.0.1:0, §6.5); tmp_path everywhere;
zero real sleeps; zero skips; no external network. Hygiene-safe per T46:
machine-fact fixtures use tmp_path or synthetic values only.
"""
import copy
import http.client
import json
import subprocess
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
UI_DIR = ROOT / "ui"


# ---------------------------------------------------------------------------
# A. standalone ui/ assets on disk + index_html() assembly
# ---------------------------------------------------------------------------

def test_ui_asset_files_exist_on_disk():
    for rel in ("index.html", "styles.css", "app.js",
                "i18n/en.json", "i18n/de.json", "i18n/es.json"):
        assert (UI_DIR / rel).is_file(), "ui/%s missing" % rel


def test_index_html_assembles_the_inline_page():
    html = dashboard.index_html()
    assert html.startswith("<!DOCTYPE html>")
    assert html.rstrip().endswith("</html>")
    assert html.count("<script>") == 1
    assert html.count("</script>") == 1
    assert "<style>" in html and "</style>" in html
    for token in ("__UI_STYLES__", "__UI_SCRIPT__", "__I18N_CATALOG__"):
        assert token not in html, "placeholder %s leaked into the page" % token
    css = (UI_DIR / "styles.css").read_text(encoding="utf-8")
    js = (UI_DIR / "app.js").read_text(encoding="utf-8")
    assert css in html
    langs = sorted(dashboard.I18N_CATALOG,
                   key=lambda lang: (lang != "en", lang))
    embedded = json.dumps({lang: dashboard.I18N_CATALOG[lang]
                           for lang in langs}, ensure_ascii=False)
    assert js.replace("__I18N_CATALOG__", embedded) in html
    template = (UI_DIR / "index.html").read_text(encoding="utf-8")
    assert "__UI_STYLES__" in template and "__UI_SCRIPT__" in template


def test_dashboard_source_is_pure_python():
    src = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    # the inline HTML/CSS/JS bodies moved out to ui/ (T95)
    assert "function applyLanguage" not in src
    assert ":root {" not in src
    assert "<!DOCTYPE html>" not in src
    # the route literals the integrity suite scans for stay registered
    assert '"/api/state"' in src


# ---------------------------------------------------------------------------
# B. /ui/ static serving
# ---------------------------------------------------------------------------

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


def _get_raw(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _port_of(base):
    return int(base.rsplit(":", 1)[1])


def _raw_get(base_url, raw_path):
    conn = http.client.HTTPConnection("127.0.0.1", _port_of(base_url),
                                      timeout=5)
    try:
        conn.putrequest("GET", raw_path)
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, body
    finally:
        conn.close()


def test_ui_assets_serve_with_mime_types(base_url):
    status, headers, body = _get_raw(base_url + "/ui/styles.css")
    assert status == 200
    assert headers["Content-Type"].startswith("text/css")
    assert body == (UI_DIR / "styles.css").read_bytes()
    status, headers, _ = _get_raw(base_url + "/ui/app.js")
    assert status == 200
    assert headers["Content-Type"].startswith("text/javascript")
    status, headers, body = _get_raw(base_url + "/ui/i18n/en.json")
    assert status == 200
    assert headers["Content-Type"].startswith("application/json")
    assert json.loads(body.decode("utf-8")) == dashboard.I18N_CATALOG["en"]


def test_ui_traversal_and_malformed_paths_rejected(base_url):
    status, _ = _raw_get(base_url, "/ui/../../dashboard.py")
    assert status == 400
    status, _ = _raw_get(base_url, "/ui/i18n/../../tasks.json")
    assert status == 400
    status, _ = _raw_get(base_url, "/ui/%2e%2e/config.py")
    assert status == 400


def test_ui_unknown_asset_is_404(base_url):
    status = _get_raw(base_url + "/ui/notes.txt")[0]
    assert status == 404
    status = _get_raw(base_url + "/ui/i18n/english.json")[0]
    assert status == 404
    status = _get_raw(base_url + "/ui/i18n/en.json/extra")[0]
    assert status == 404


def test_ui_missing_asset_is_404(base_url, tmp_path, monkeypatch):
    empty = tmp_path / "empty-ui"
    empty.mkdir()
    monkeypatch.setattr(dashboard, "_UI_DIR", empty)
    status = _get_raw(base_url + "/ui/styles.css")[0]
    assert status == 404


def test_ui_symlink_escape_is_rejected(base_url, tmp_path, monkeypatch):
    fake_ui = tmp_path / "fake-ui"
    fake_ui.mkdir()
    outside = tmp_path / "outside.css"
    outside.write_text("body{}\n", encoding="utf-8")
    (fake_ui / "styles.css").symlink_to(outside)
    monkeypatch.setattr(dashboard, "_UI_DIR", fake_ui)
    status = _get_raw(base_url + "/ui/styles.css")[0]
    assert status == 400


# ---------------------------------------------------------------------------
# C. load_i18n_catalog() aggregation + file parity
# ---------------------------------------------------------------------------

def test_load_i18n_catalog_aggregates_the_files():
    catalog = dashboard.load_i18n_catalog()
    assert set(catalog) == {"en", "de", "es"}
    assert catalog == dashboard.I18N_CATALOG
    for lang in ("en", "de", "es"):
        table = json.loads((UI_DIR / "i18n" / (lang + ".json"))
                           .read_text(encoding="utf-8"))
        assert table == dashboard.I18N_CATALOG[lang]
        assert table  # non-empty


def test_load_i18n_catalog_skips_bad_files(tmp_path):
    (tmp_path / "fr.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "list.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "it.json").write_text(json.dumps({"greet": "ciao"}),
                                      encoding="utf-8")
    catalog = dashboard.load_i18n_catalog(tmp_path)
    assert set(catalog) == {"it"}


def test_load_i18n_catalog_missing_directory(tmp_path):
    assert dashboard.load_i18n_catalog(tmp_path / "nope") == {}


# ---------------------------------------------------------------------------
# D. config.archive_completed_tickets rotation semantics
# ---------------------------------------------------------------------------

def _done_ticket(num, status="done"):
    return {"id": "T%d" % num, "title": "ticket %d" % num,
            "status": status, "depends_on": [],
            "scope_files": ["a.py"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q",
            "notes": "n"}


def _write_manifest(path, tickets, project="proj"):
    path.write_text(json.dumps({"project": project, "description": "d",
                                "tickets": tickets}, indent=2),
                    encoding="utf-8")
    return path


def test_archive_moves_older_done_tickets(tmp_path):
    tasks = _write_manifest(tmp_path / "tasks.json",
                            [_done_ticket(i) for i in range(1, 16)]
                            + [_done_ticket(16, status="pending")])
    archive = tmp_path / "tasks_archive.json"
    result = config.archive_completed_tickets(tasks, archive, keep_recent=10)
    assert result["ok"] is True
    assert result["error"] is None
    assert set(result["moved"]) == {"T1", "T2", "T3", "T4", "T5"}
    assert set(result["kept"]) == {"T%d" % i for i in range(6, 16)}
    remaining = json.loads(tasks.read_text(encoding="utf-8"))["tickets"]
    ids = [t["id"] for t in remaining]
    # original order preserved; pendings never move
    assert ids == ["T%d" % i for i in range(6, 16)] + ["T16"]
    arch = json.loads(archive.read_text(encoding="utf-8"))
    assert list(arch) == ["archived_tickets"]
    assert {t["id"] for t in arch["archived_tickets"]} == \
        {"T1", "T2", "T3", "T4", "T5"}
    # atomic: no .tmp residue
    assert not list(tmp_path.glob("*.tmp"))


def test_archive_idempotent_and_merge_across_rotations(tmp_path):
    tasks = _write_manifest(tmp_path / "tasks.json",
                            [_done_ticket(i) for i in range(1, 13)])
    archive = tmp_path / "tasks_archive.json"
    first = config.archive_completed_tickets(tasks, archive, keep_recent=10)
    assert set(first["moved"]) == {"T1", "T2"}
    second = config.archive_completed_tickets(tasks, archive, keep_recent=10)
    assert second["ok"] is True
    assert second["moved"] == []  # idempotent: nothing left to move
    # more done tickets land, then rotate again: the archive accumulates
    manifest = json.loads(tasks.read_text(encoding="utf-8"))
    manifest["tickets"].extend([_done_ticket(13), _done_ticket(14)])
    _write_manifest(tmp_path / "tasks.json", manifest["tickets"])
    third = config.archive_completed_tickets(tasks, archive, keep_recent=10)
    assert set(third["moved"]) == {"T3", "T4"}
    arch = json.loads(archive.read_text(encoding="utf-8"))
    assert [t["id"] for t in arch["archived_tickets"]] == \
        ["T1", "T2", "T3", "T4"]


def test_archive_no_move_writes_nothing(tmp_path):
    tasks = _write_manifest(tmp_path / "tasks.json",
                            [_done_ticket(i) for i in range(1, 4)])
    archive = tmp_path / "tasks_archive.json"
    result = config.archive_completed_tickets(tasks, archive, keep_recent=10)
    assert result == {"ok": True, "moved": [], "kept": ["T3", "T2", "T1"],
                      "error": None}
    assert not archive.exists()


def test_archive_skips_invalid_ids_and_bad_keep_recent(tmp_path):
    tasks = _write_manifest(tmp_path / "tasks.json",
                            [_done_ticket(i) for i in range(1, 13)]
                            + [{"id": "Tx", "status": "done",
                                "title": "odd", "depends_on": [],
                                "scope_files": ["a.py"],
                                "verify_cmd": ".venv/bin/python -m pytest "
                                              "tests/test_a.py -q",
                                "notes": "n"},
                               {"id": 7, "status": "done"},
                               "junk"])
    archive = tmp_path / "tasks_archive.json"
    result = config.archive_completed_tickets(tasks, archive, keep_recent=10)
    assert set(result["moved"]) == {"T1", "T2"}
    remaining = json.loads(tasks.read_text(encoding="utf-8"))["tickets"]
    remaining_ids = [t["id"] if isinstance(t, dict) else t for t in remaining]
    assert "Tx" in remaining_ids and 7 in remaining_ids
    assert "junk" in remaining_ids
    # a bad keep_recent falls back to the 10 default (never raises)
    result2 = config.archive_completed_tickets(tasks, archive,
                                               keep_recent="abc")
    assert result2["ok"] is True
    assert result2["moved"] == []


def test_archive_unreadable_inputs_return_error_dicts(tmp_path):
    archive = tmp_path / "a.json"
    missing = config.archive_completed_tickets(tmp_path / "nope.json", archive)
    assert missing["ok"] is False
    assert missing["moved"] == [] and missing["error"]
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    corrupt = config.archive_completed_tickets(bad, archive)
    assert corrupt["ok"] is False
    notickets = tmp_path / "nt.json"
    notickets.write_text(json.dumps({"project": "p"}), encoding="utf-8")
    shape = config.archive_completed_tickets(notickets, archive)
    assert shape["ok"] is False
    notlist = tmp_path / "nl.json"
    notlist.write_text(json.dumps([1, 2]), encoding="utf-8")
    assert config.archive_completed_tickets(notlist, archive)["ok"] is False
    assert not archive.exists()  # error paths never write


# ---------------------------------------------------------------------------
# E. archive-aware numbering + the config flag
# ---------------------------------------------------------------------------

def test_validate_manifest_accepts_archived_dep_ids():
    ticket = {"id": "T2", "title": "t", "status": "pending",
              "depends_on": ["T1"], "scope_files": ["a.py"],
              "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q",
              "notes": "n"}
    manifest = {"tickets": [ticket]}
    # frozen behavior: an id missing from the manifest is rejected
    errs = config.validate_manifest(manifest)
    assert errs == ["ticket T2: depends_on unknown id T1"]
    # T95: archived ids satisfy the dependency
    assert config.validate_manifest(manifest, archived_ids=["T1"]) == []
    # non-string entries are skipped, strings still honored
    assert config.validate_manifest(manifest,
                                    archived_ids=[7, None, "T1"]) == []


def test_manifest_prior_ids_and_numbering_scan_the_archive():
    assert architect_compiler._manifest_prior_ids(None) is None
    assert architect_compiler._manifest_prior_ids({}) is None
    assert architect_compiler._manifest_prior_ids({"tasks_json": "junk"}) \
        is None
    assert architect_compiler._manifest_prior_ids(
        {"tasks_json": {"tickets": []}}) is None
    ctx = {"tasks_json": {"tickets": [{"id": "T5"}, "junk"]},
           "tasks_archive_json": {"archived_tickets": [{"id": "T12"}, 3]}}
    prior = architect_compiler._manifest_prior_ids(ctx)
    assert set(prior) == {"T5", "T12"}
    manifest = {"tickets": [{"id": "oops", "depends_on": []}]}
    out = config.normalize_manifest_ticket_ids(manifest, existing_ids=prior)
    assert out["tickets"][0]["id"] == "T13"


def test_load_existing_context_reads_the_archive(tmp_path):
    (tmp_path / "tasks.json").write_text(
        json.dumps({"tickets": [{"id": "T5"}]}), encoding="utf-8")
    (tmp_path / "tasks_archive.json").write_text(
        json.dumps({"archived_tickets": [{"id": "T12"}]}), encoding="utf-8")
    ctx = architect_compiler.load_existing_context(str(tmp_path))
    assert ctx is not None
    assert ctx["tasks_archive_json"]["archived_tickets"][0]["id"] == "T12"
    prior = architect_compiler._manifest_prior_ids(ctx)
    assert set(prior) == {"T5", "T12"}


def test_load_existing_context_corrupt_archive_never_raises(tmp_path):
    (tmp_path / "tasks_archive.json").write_text("{oops", encoding="utf-8")
    ctx = architect_compiler.load_existing_context(str(tmp_path))
    assert ctx is None or "tasks_archive_json" not in ctx


def test_batch_prompts_max_id_scans_the_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(tmp_path / "queue.json"))
    root = tmp_path / "proj"
    (root / "prompts").mkdir(parents=True)
    (root / "prompts" / "a.md").write_text("Build a module.\n",
                                           encoding="utf-8")
    (root / "tasks.json").write_text(
        json.dumps({"project_name": "proj",
                    "tickets": [{"id": "T2", "title": "t", "depends_on": [],
                                 "scope_files": ["a.py"], "notes": "n",
                                 "verify_cmd": ".venv/bin/python -m pytest "
                                               "tests/test_a.py -q"}]}),
        encoding="utf-8")
    (root / "tasks_archive.json").write_text(
        json.dumps({"archived_tickets": [{"id": "T10"}, "junk",
                                         {"id": 5}]}), encoding="utf-8")
    out = dashboard.architect_batch_prompts(
        {"target_path": str(root), "selected": ["a.md"]})
    assert out["ok"] is True
    assert out["tickets"] == ["T11"]  # continues above the archived max


def test_auto_archive_completed_config_key():
    assert config.DEFAULT_CONFIG["auto_archive_completed"] is False
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["auto_archive_completed"] = "yes"
    errs = config._validate_config(cfg)
    assert any("auto_archive_completed" in e for e in errs)
    cfg["auto_archive_completed"] = True
    assert not any("auto_archive_completed" in e
                   for e in config._validate_config(cfg))


# ---------------------------------------------------------------------------
# F. opt-in harness rotation hook
# ---------------------------------------------------------------------------

def test_maybe_archive_manifest_flag_off_passthrough(tmp_path):
    manifest = {"tickets": [{"id": "T1", "status": "done"}]}
    out, rotation = harness.maybe_archive_manifest({}, tmp_path, manifest)
    assert out is manifest and rotation is None
    out, rotation = harness.maybe_archive_manifest(
        {"auto_archive_completed": False}, tmp_path, manifest)
    assert out is manifest and rotation is None
    out, rotation = harness.maybe_archive_manifest(None, tmp_path, manifest)
    assert out is manifest and rotation is None


def test_maybe_archive_manifest_flag_on_rotates(tmp_path):
    (tmp_path / "tasks.json").write_text(
        json.dumps({"project": "p",
                    "tickets": [_done_ticket(i) for i in range(1, 13)]}),
        encoding="utf-8")
    manifest, rotation = harness.maybe_archive_manifest(
        {"auto_archive_completed": True}, tmp_path, {"tickets": []})
    assert rotation["ok"] is True
    assert set(rotation["moved"]) == {"T1", "T2"}
    on_disk = json.loads((tmp_path / "tasks.json").read_text(encoding="utf-8"))
    assert [t["id"] for t in on_disk["tickets"]] == \
        ["T%d" % i for i in range(3, 13)]
    assert [t["id"] for t in manifest["tickets"]] == \
        ["T%d" % i for i in range(3, 13)]


def test_maybe_archive_manifest_flag_on_missing_tasks(tmp_path):
    manifest = {"tickets": []}
    out, rotation = harness.maybe_archive_manifest(
        {"auto_archive_completed": True}, tmp_path, manifest)
    assert out is manifest
    assert rotation["ok"] is False


def test_maybe_archive_manifest_reload_failure_keeps_original(tmp_path,
                                                              monkeypatch):
    monkeypatch.setattr(
        config, "archive_completed_tickets",
        lambda *a, **k: {"ok": True, "moved": [], "kept": [], "error": None})
    manifest = {"tickets": []}
    out, rotation = harness.maybe_archive_manifest(
        {"auto_archive_completed": True}, tmp_path, manifest)
    assert out is manifest
    assert rotation["ok"] is True


def _git(repo, *args):
    proc = subprocess.run(["git"] + list(args), cwd=str(repo),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _pass_cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"],
                    "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://local/v1/chat/completions",
                         "model": "local-model"},
        "roles": {
            "implementer": {"url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7},
            "planner_and_triage": {"url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35},
            "deep_audit": {"url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.7},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 1,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": None, "max_ticket_passes": 1},
        "expansion": {"enabled": False, "rounds_max": 0},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 0, "hard_cooldown_sec": 0,
                    "poll_command": ["/bin/false"]},
        "runtime": {"cmd_timeout_sec": 30, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd":
                       ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "polish_only": False,
    }
    cfg.update(over)
    return cfg


def test_run_overnight_pass_rotates_when_flag_enabled(tmp_path, monkeypatch):
    for var, value in (("GIT_AUTHOR_NAME", "T95"),
                       ("GIT_AUTHOR_EMAIL", "t95@localhost"),
                       ("GIT_COMMITTER_NAME", "T95"),
                       ("GIT_COMMITTER_EMAIL", "t95@localhost")):
        monkeypatch.setenv(var, value)
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    tickets = [_done_ticket(i) for i in range(1, 13)]
    (repo / "tasks.json").write_text(
        json.dumps({"project": "p", "description": "d", "tickets": tickets},
                   indent=2), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "tasks")
    harness.run_overnight_pass(
        _pass_cfg(auto_archive_completed=True), repo, {"tickets": []}, repo)
    archive = repo / "tasks_archive.json"
    assert archive.is_file()
    ids = [t["id"] for t in
           json.loads(archive.read_text(encoding="utf-8"))["archived_tickets"]]
    assert set(ids) == {"T1", "T2"}
    on_disk = json.loads((repo / "tasks.json").read_text(encoding="utf-8"))
    assert len(on_disk["tickets"]) == 10