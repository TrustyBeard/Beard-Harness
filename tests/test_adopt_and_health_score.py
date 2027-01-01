#!/usr/bin/env python3
"""Two-step TDD suite for ticket T69 (ARCHITECTURE.md §19 / HARNESS §28).

Zero-transcript adoption of existing projects, the stale target-config
guard, the bounded <docs> context section, and the Project Readiness
Score (score_project_health) + its dashboard routes/UI.

Hermetic: scripted chat seams, GIT_ENV hermetic git identity, loopback
HTTP (127.0.0.1:0), tmp_path targets, fake .venv python for the deep
traced-coverage fold. No sleeps; no external network.
"""
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard
import harness
import architect_compiler as ac

ROOT = Path(__file__).resolve().parent.parent

ARCH_MD = (
    "# Demo\n\n"
    "## Overview\nA demo project.\n\n"
    "## Directory Layout\ncore.py, cli.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\n"
    "def func_a() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)

NEW_MANIFEST = {
    "project_name": "new",
    "tickets": [{
        "id": "T1", "title": "new ticket", "depends_on": [],
        "scope_files": ["new.py", "tests/test_new.py"],
        "spec_refs": [],
        "verify_cmd": ".venv/bin/python -m pytest tests/test_new.py -q",
        "notes": "new.f",
    }],
}

VERIFY_CFG = {
    "verify": {"sanity_collect_cmd":
               f"{sys.executable} -m pytest --collect-only -q"},
}

HOST_CFG = {
    "verify": {"sanity_collect_cmd":
               f"{sys.executable} -m pytest --collect-only -q"},
    "backend": {"max_tickets_per_session": 12},
    "context": {"repo_map": {"max_chars": 12000}, "docs_max_chars": 8000},
    "roles": {"implementer": {"context_window": 32768},
              "planner_and_triage": {"context_window": 65536},
              "deep_audit": {"context_window": 65536}},
}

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


def _chat(replies):
    it = iter(replies)
    return lambda prompt: next(it)


def _replies(manifest):
    return [
        "```markdown\n" + ARCH_MD + "```",
        "```json\n" + json.dumps(manifest) + "```",
        '<file path="tests/test_new.py">\ndef test_new():\n'
        "    assert True\n</file>",
    ]


def _target(tmp_path, name="proj", extra_config=None):
    target = tmp_path / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "ARCHITECTURE.md").write_text("old arch\n", encoding="utf-8")
    if extra_config is not None:
        (target / "harness_config.json").write_text(
            json.dumps(extra_config), encoding="utf-8")
    return target


@pytest.fixture()
def srv(tmp_path):
    (tmp_path / "harness_config.json").write_text(
        json.dumps({"roles_mode": "manual"}), encoding="utf-8")
    server = dashboard.create_server(
        "127.0.0.1", 0, root=str(tmp_path),
        config_path=str(tmp_path / "harness_config.json"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, tmp_path
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _url(server, path):
    return "http://127.0.0.1:%d%s" % (server.server_address[1], path)


def _post(server, path, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(_url(server, path), data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def _get(server, path):
    req = urllib.request.Request(_url(server, path), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()

# --- Section A: adopt_existing_project ---------------------------------------

def test_adopt_records_zero_transcript_prompts(tmp_path, monkeypatch):
    target = _target(tmp_path)
    monkeypatch.setattr(config, "load_config",
                        lambda path="harness_config.json": dict(VERIFY_CFG))
    prompts = []
    replies = list(_replies(NEW_MANIFEST))

    def chat(prompt):
        prompts.append(prompt)
        return replies[len(prompts) - 1]

    out = ac.adopt_existing_project(str(target), chat)
    assert out["ok"], out
    assert len(prompts) >= 3
    stage2 = next(p for p in prompts
                  if "produce the project's tasks.json" in p)
    assert "<transcript>" in stage2
    assert out.get("merged") is True


def test_adopt_non_repo_target_merges(tmp_path, monkeypatch):
    target = _target(tmp_path)
    monkeypatch.setattr(config, "load_config",
                        lambda path="harness_config.json": dict(VERIFY_CFG))
    out = ac.adopt_existing_project(str(target), _chat(_replies(NEW_MANIFEST)))
    assert out["ok"], out
    assert (target / "tasks.json").exists()
    assert out.get("merged") is True


def test_adopt_reports_top_context_role(tmp_path, monkeypatch):
    target = _target(tmp_path)
    fake_cfg = dict(VERIFY_CFG)
    fake_cfg["roles"] = {"implementer": {"context_window": 32768},
                         "planner_and_triage": {"context_window": 131072},
                         "deep_audit": {"context_window": 0}}
    monkeypatch.setattr(config, "load_config",
                        lambda path="harness_config.json": fake_cfg)
    out = ac.adopt_existing_project(str(target), _chat(_replies(NEW_MANIFEST)))
    assert out["ok"], out
    assert out["role"] == "planner_and_triage"


def test_top_context_role_selection():
    cfg = {"roles": {"implementer": {"context_window": 32768},
                     "planner_and_triage": {"context_window": 131072},
                     "deep_audit": {},
                     "visual_qa": {"context_window": 0}}}
    assert ac._top_context_role(cfg) == "planner_and_triage"
    assert ac._top_context_role({}) is None
    assert ac._top_context_role(
        {"roles": {"a": {"context_window": 0},
                   "b": {"context_window": -5}}}) is None
    assert ac._top_context_role(None) is None


def test_adopt_guards_stale_config_first(tmp_path, monkeypatch):
    target = _target(tmp_path, extra_config={
        "backend": {"max_tickets_per_session": 999}})
    fake_cfg = dict(HOST_CFG)
    monkeypatch.setattr(config, "load_config",
                        lambda path="harness_config.json": fake_cfg)
    out = ac.adopt_existing_project(str(target), _chat(_replies(NEW_MANIFEST)))
    assert out["ok"], out
    assert not (target / "harness_config.json").exists()
    backups = list((target / ".harness_backups").glob("harness_config.*.bak"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8"))[
        "backend"]["max_tickets_per_session"] == 999


# --- Section B: guard_stale_target_config ------------------------------------

def test_guard_no_config_and_malformed(tmp_path):
    target = tmp_path / "bare"
    target.mkdir()
    out = ac.guard_stale_target_config(str(target), HOST_CFG)
    assert out["ok"] is True and out["guarded"] is False
    assert out["backup"] is None and out["reasons"] == []

    stale = tmp_path / "malformed"
    stale.mkdir()
    (stale / "harness_config.json").write_text("{corrupt", encoding="utf-8")
    out = ac.guard_stale_target_config(str(stale), HOST_CFG)
    assert out["ok"] is True and out["guarded"] is True
    assert out["reasons"]
    backups = list((stale / ".harness_backups").glob("harness_config.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{corrupt"
    assert not (stale / "harness_config.json").exists()


def test_guard_host_exceeding_backend_limit(tmp_path):
    target = _target(tmp_path, extra_config={
        "backend": {"max_tickets_per_session": 24}})
    out = ac.guard_stale_target_config(str(target), HOST_CFG)
    assert out["guarded"] is True
    assert any("max_tickets_per_session" in r for r in out["reasons"])
    assert not (target / "harness_config.json").exists()
    # within host limits -> kept untouched
    kept = _target(tmp_path, name="kept", extra_config={
        "backend": {"max_tickets_per_session": 5}})
    out = ac.guard_stale_target_config(str(kept), HOST_CFG)
    assert out["guarded"] is False and out["reasons"] == []
    assert (kept / "harness_config.json").exists()


def test_guard_role_and_context_limits(tmp_path):
    target = _target(tmp_path, extra_config={
        "roles": {"implementer": {"context_window": 999999}},
        "context": {"docs_max_chars": 99999}})
    out = ac.guard_stale_target_config(str(target), HOST_CFG)
    assert out["guarded"] is True
    joined = " | ".join(out["reasons"])
    assert "context_window" in joined and "docs_max_chars" in joined


# --- Section C: bounded <docs> context ----------------------------------------

def test_docs_max_chars_config(tmp_path):
    assert config.DEFAULT_CONFIG["context"]["docs_max_chars"] == 8000
    assert ac._docs_context_cap() == 8000
    for bad in (0, -1, "8000", 2.5, True):
        cfg_file = tmp_path / ("bad_%s.json" % abs(hash(bad)))
        cfg_file.write_text(
            json.dumps({"context": {"docs_max_chars": bad}}),
            encoding="utf-8")
        with pytest.raises(ValueError):
            config.load_config(str(cfg_file))


def test_existing_context_block_docs_cap():
    block = ac._existing_context_block({"docs_md": "D" * 20000})
    assert "<docs>" in block and "</docs>" in block
    inner = block.split("<docs>\n", 1)[1].split("\n</docs>", 1)[0]
    # boa.clip budget rides within the wrapper tags; assert a close cap.
    assert len(inner) <= 8200
    assert "<docs>" not in ac._existing_context_block({"architecture_md": "# a\n"})
    assert "<docs>" not in ac._existing_context_block({"docs_md": ""})


def test_studio_block_docs_only_when_present(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "ARCHITECTURE.md").write_text("# A\n## Overview\nx\n",
                                          encoding="utf-8")
    base = ac.studio_context_block(str(proj))
    assert "<docs>" not in base
    docs = proj / "docs"
    docs.mkdir()
    (docs / "API.md").write_text("D" * 20000, encoding="utf-8")
    with_docs = ac.studio_context_block(str(proj))
    assert "<docs>" in with_docs and "</docs>" in with_docs
    inner = with_docs.split("<docs>\n", 1)[1].split("\n</docs>", 1)[0]
    # boa.clip budget rides within the wrapper tags; assert a close cap.
    assert len(inner) <= 8200


# --- Section D: score_project_health ------------------------------------------

def test_score_perfect_project(tmp_path):
    target = tmp_path / "proj"
    (target / "tests").mkdir(parents=True)
    (target / "core.py").write_text("def func_a():\n    return 1\n",
                                    encoding="utf-8")
    (target / "tests" / "test_core.py").write_text(
        "import core\n\n\ndef test_core():\n    assert core.func_a() == 1\n",
        encoding="utf-8")
    (target / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    s = harness.score_project_health(str(target))
    assert s["ok"] is True
    assert s["components"] == {"pairing": 30, "ast_hygiene": 30,
                               "graph_integrity": 20, "gitignore": 20}
    assert s["score"] == 100
    assert s["traced_coverage"] is None and s["deep"] is False


def test_score_degraded_components(tmp_path):
    target = tmp_path / "proj"
    (target / "tests").mkdir(parents=True)
    (target / "core.py").write_text("def func_a():\n    return 1\n",
                                    encoding="utf-8")
    (target / "tests" / "test_core.py").write_text(
        "import core\n\n\ndef test_core():\n    assert core.func_a() == 1\n",
        encoding="utf-8")
    (target / "tests" / "test_ghost.py").write_text(
        "def test_ghost():\n    assert True\n", encoding="utf-8")
    (target / "broken.py").write_text("def f(:\n", encoding="utf-8")
    (target / "pkg.py").write_text("from missing_pkg.mod import x\n",
                                   encoding="utf-8")
    s = harness.score_project_health(str(target))
    assert s["components"] == {"pairing": 15, "ast_hygiene": 24,
                               "graph_integrity": 10, "gitignore": 0}
    assert s["score"] == 49


def test_score_deep_traced_coverage(tmp_path):
    target = tmp_path / "proj"
    (target / "tests").mkdir(parents=True)
    (target / "core.py").write_text("".join("x = %d\n" % i for i in range(10)),
                                    encoding="utf-8")
    (target / "tests" / "test_core.py").write_text(
        "def test_core():\n    assert True\n", encoding="utf-8")
    (target / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    base = harness.score_project_health(str(target))
    assert base["score"] == 100
    deep = harness.score_project_health(str(target), deep=True)
    assert deep["traced_coverage"] is None
    assert deep["score"] == 100  # no venv machinery -> base stands
    venv_bin = target / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    key_core = os.path.realpath(str(target / "core.py"))
    key_test = os.path.realpath(str(target / "tests" / "test_core.py"))
    payload = json.dumps({key_core: [1, 2, 3, 4, 5], key_test: []})
    fake = venv_bin / "python"
    fake.write_text("#!/bin/sh\nprintf '%s%s\\n'\n"
                    % (harness._COV_SENTINEL, payload), encoding="utf-8")
    fake.chmod(0o755)
    deep = harness.score_project_health(str(target), deep=True)
    traced = round(100.0 * 5 / 12, 1)  # core.py 10 lines + test 2 lines
    assert deep["traced_coverage"] == traced
    assert deep["score"] == int(round(100 * 0.8 + traced * 0.2))
    # corrupt sentinel output degrades gracefully to the base score
    fake.write_text("#!/bin/sh\necho garbage\n", encoding="utf-8")
    fake.chmod(0o755)
    deep2 = harness.score_project_health(str(target), deep=True)
    assert deep2["traced_coverage"] is None
    assert deep2["score"] == 100


def test_score_missing_target(tmp_path):
    s = harness.score_project_health(str(tmp_path / "nope"))
    assert s["ok"] is False
    assert s["score"] == 0
    assert s["components"] == {"pairing": 0, "ast_hygiene": 0,
                               "graph_integrity": 0, "gitignore": 0}
    assert s["traced_coverage"] is None


# --- Section E: dashboard routes + UI ------------------------------------------

def test_adopt_route(srv, monkeypatch):
    server, root = srv
    seen_cfg = []

    def fake_adopt(payload, cfg=None):
        # AR-004: the route propagates the server-owned configuration to
        # the seam; the explicit cfg parameter extends the frozen double.
        seen_cfg.append(cfg)
        return {"ok": True, "mode": "worktree",
                "merged": True, "role": None}

    monkeypatch.setattr(dashboard, "architect_adopt", fake_adopt)
    status, body = _post(server, "/api/architect/adopt",
                         {"target_path": str(root)})
    assert status == 200 and body["ok"] is True
    assert seen_cfg == [server.config]
    status2, _ = _post(server, "/api/architect/adopt", {})
    assert status2 == 400
    status3, _ = _post(server, "/api/architect/adopt", {"target_path": 5})
    assert status3 == 400

    def boom(payload, cfg=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(dashboard, "architect_adopt", boom)
    status4, _ = _post(server, "/api/architect/adopt",
                       {"target_path": str(root)})
    assert status4 == 502

    def guarded(payload, cfg=None):
        raise dashboard.write_guard.WriteGuardError("locked")

    monkeypatch.setattr(dashboard, "architect_adopt", guarded)
    status5, _ = _post(server, "/api/architect/adopt",
                       {"target_path": str(root)})
    assert status5 == 423
    gstatus, _ = _get(server, "/api/architect/adopt")
    assert gstatus == 405


def test_health_score_route(srv):
    server, root = srv
    status, raw = _get(server, "/api/health-score")
    assert status == 200
    body = json.loads(raw.decode("utf-8"))
    assert body["ok"] is True and body["score"] == 80
    proj = root / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "core.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (proj / "tests" / "test_core.py").write_text(
        "def test_f():\n    assert True\n", encoding="utf-8")
    (proj / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    status2, raw2 = _get(server, "/api/health-score?target=" + str(proj))
    assert status2 == 200
    body2 = json.loads(raw2.decode("utf-8"))
    assert body2["score"] == 100
    status3, _ = _post(server, "/api/health-score", {})
    assert status3 == 405


def test_adopt_ui_and_i18n_markers():
    html = dashboard.index_html()
    assert 'id="adopt-btn"' in html
    assert 'id="adopt-output"' in html
    assert "adoptProject(" in html
    assert 'id="readiness-score"' in html
    assert "refreshHealthScore(" in html
    assert "/api/architect/adopt" in html
    assert "/api/health-score" in html
    catalog = dashboard.I18N_CATALOG
    for lang in ("en", "de", "es"):
        for key in ("adopt_btn", "adopt_running", "adopt_fail",
                    "readiness_title", "readiness_sub", "readiness_fail"):
            assert key in catalog[lang], (lang, key)


# --- Section F: continuation guard wiring --------------------------------------

def test_continuation_guards_stale_target_config(tmp_path):
    target = _target(tmp_path, extra_config={
        "backend": {"max_tickets_per_session": 999}})
    out = ac.compile_project_continuation(HOST_CFG, "idea", str(target),
                                          _chat(_replies(NEW_MANIFEST)))
    assert out["ok"], out
    assert not (target / "harness_config.json").exists()
    backups = list((target / ".harness_backups").glob("harness_config.*.bak"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8"))[
        "backend"]["max_tickets_per_session"] == 999


# --- Section G: green-phase coverage drivers (T69 §19) ------------------------

def _fake_venv_python(target, script):
    venv_bin = target / ".venv" / "bin"
    venv_bin.mkdir(parents=True, exist_ok=True)
    fake = venv_bin / "python"
    fake.write_text(script, encoding="utf-8")
    fake.chmod(0o755)
    return fake


def test_guard_unreadable_config(tmp_path):
    """Drives guard_stale_target_config's OSError read branch."""
    target = _target(tmp_path)
    cfg_path = target / "harness_config.json"
    cfg_path.write_text("{}", encoding="utf-8")
    cfg_path.chmod(0o000)
    try:
        out = ac.guard_stale_target_config(str(target), HOST_CFG)
    finally:
        cfg_path.chmod(0o644)
    assert out == {"ok": True, "guarded": False, "backup": None,
                   "reasons": []}


def test_score_dotted_imports_resolve(tmp_path):
    """Drives score_project_health's resolving dotted-import branch."""
    target = tmp_path / "proj"
    target.mkdir()
    (target / "pkg").mkdir()
    (target / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (target / "pkg" / "mod.py").write_text("y = 1\n", encoding="utf-8")
    (target / "main.py").write_text(
        "from pkg.mod import y\nfrom pkg import y\nimport pkg\n",
        encoding="utf-8")
    (target / ".gitignore").write_text("x\n", encoding="utf-8")
    s = harness.score_project_health(str(target))
    assert s["components"]["graph_integrity"] == 20
    assert s["components"]["pairing"] == 30  # vacuously full: no tests
    assert s["components"]["ast_hygiene"] == 30


def test_score_deep_subprocess_and_payload_errors(tmp_path):
    """Drives the deep fold's subprocess-OSError + corrupt-payload branches."""
    target = tmp_path / "proj"
    (target / "tests").mkdir(parents=True)
    (target / "core.py").write_text("x = 1\n", encoding="utf-8")
    (target / "tests" / "test_core.py").write_text(
        "def test_core():\n    assert True\n", encoding="utf-8")
    (target / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    # non-executable venv python -> subprocess OSError -> None
    venv_bin = target / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    blocked = venv_bin / "python"
    blocked.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    blocked.chmod(0o644)
    deep = harness.score_project_health(str(target), deep=True)
    assert deep["traced_coverage"] is None and deep["score"] == 100
    # sentinel present but corrupt JSON -> ValueError branch -> None
    _fake_venv_python(target, "#!/bin/sh\nprintf '%s%s\\n'\n"
                      % (harness._COV_SENTINEL, "{corrupt json"))
    deep2 = harness.score_project_health(str(target), deep=True)
    assert deep2["traced_coverage"] is None and deep2["score"] == 100


def test_score_deep_skip_lines_and_zero_executable(tmp_path):
    """Drives the skip-continue and zero-executable branches of the fold."""
    # a payload-tracked file whose lines are all comments/docstrings
    target = tmp_path / "proj"
    (target / "tests").mkdir(parents=True)
    doc_py = target / "doc.py"
    doc_py.write_text('"""doc only"""\n# comment\n', encoding="utf-8")
    (target / "tests" / "test_doc.py").write_text(
        "def test_doc():\n    assert True\n", encoding="utf-8")
    (target / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    key_doc = os.path.realpath(str(doc_py))
    _fake_venv_python(target, "#!/bin/sh\nprintf '%s%s\\n'\n"
                      % (harness._COV_SENTINEL,
                         json.dumps({key_doc: [1, 2]})))
    deep = harness.score_project_health(str(target), deep=True)
    # every payload-tracked file is non-executable -> fold unmeasurable
    assert deep["traced_coverage"] is None
    assert deep["score"] == 100


def test_score_deep_untracked_file_skipped(tmp_path):
    """A payload-missing file hits the fold's never-seen continue branch."""
    target = tmp_path / "proj"
    (target / "tests").mkdir(parents=True)
    (target / "core.py").write_text("x = 1\n", encoding="utf-8")
    (target / "extra.py").write_text("z = 2\n", encoding="utf-8")
    (target / "tests" / "test_core.py").write_text(
        "def test_core():\n    assert True\n", encoding="utf-8")
    (target / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    key_core = os.path.realpath(str(target / "core.py"))
    key_test = os.path.realpath(str(target / "tests" / "test_core.py"))
    _fake_venv_python(target, "#!/bin/sh\nprintf '%s%s\\n'\n"
                      % (harness._COV_SENTINEL,
                         json.dumps({key_core: [1], key_test: []})))
    deep = harness.score_project_health(str(target), deep=True)
    assert deep["traced_coverage"] == round(100.0 * 1 / 3, 1)  # 33.3


def test_architect_adopt_seam_body(tmp_path, monkeypatch):
    """Drives the real dashboard.architect_adopt seam body end to end."""
    monkeypatch.setattr(dashboard, "_require_config", lambda: {})
    monkeypatch.setattr(dashboard, "_planner_chat_completion",
                        lambda cfg, msgs, role=None: "chat-reply")
    chats = []

    def fake_adopt(target_path, chat, run_cmd=None):
        chats.extend([chat("str-prompt"), chat([{"role": "user",
                                                 "content": "m"}]),
                      chat(42)])
        return {"ok": True, "merged": True}

    monkeypatch.setattr(ac, "adopt_existing_project", fake_adopt)
    monkeypatch.setattr(ac, "default_run_cmd",
                        lambda *a, **k: (0, ""))
    out = dashboard.architect_adopt({"target_path": str(tmp_path)})
    assert out == {"ok": True, "merged": True}
    assert chats == ["chat-reply"] * 3  # all three _chat shape branches
    with pytest.raises(ValueError):
        dashboard.architect_adopt("not-a-dict")
    with pytest.raises(ValueError):
        dashboard.architect_adopt({"target_path": "  "})

    def config_boom():
        raise dashboard.ConfigError(dashboard.CONFIG_ERROR, "no config")

    # AR-004 (O-3): the retired concealment expectation (a failing
    # config load silently continuing on _default_config() and returning
    # ok) is replaced by an actionable block of the required operation.
    monkeypatch.setattr(dashboard, "_require_config", config_boom)
    with pytest.raises(dashboard.ConfigError):
        dashboard.architect_adopt({"target_path": str(tmp_path)})
    monkeypatch.setattr(dashboard, "_require_config", lambda: {})
    monkeypatch.setattr(ac, "adopt_existing_project",
                        lambda t, c, run_cmd=None: "junk")
    assert dashboard.architect_adopt(
        {"target_path": str(tmp_path)}) == {"ok": False, "result": "junk"}
    monkeypatch.setattr(ac, "adopt_existing_project", None)
    with pytest.raises(RuntimeError):
        dashboard.architect_adopt({"target_path": str(tmp_path)})
