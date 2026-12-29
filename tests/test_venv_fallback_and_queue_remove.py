"""T89 red suite: target-repo .venv interpreter fallback + persistent
queue removal (ARCHITECTURE.md §39, HARNESS_ARCHITECTURE.md §48).

Two-Step TDD: committed red (tests + pending ticket) up front; green lands
harness.resolve_verify_cmd (+ the _log seam and the run_scoped_verify
wiring), the build_tasks_prompt cross-platform clause + the
_manifest_for_validation accommodation, the normalized remove_queue_entry
path matching (_queue_path_keys / _queue_paths_match) and the
removeQueueProject removed===true re-render + localized
queue_remove_failed err-text warning (en/de/es strict parity). Hermetic:
deterministic tmp_path repos/queues, scripted seams, no network, no sleeps.
"""
import copy
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness

ROOT = Path(__file__).resolve().parent.parent

WIN_VENV_CMD = ".venv\\Scripts\\python.exe -m pytest tests/t.py -q"
FALLBACK = "/opt/harness-py/bin/python"
FALLBACK_MSG = ("No local .venv found in target project "
                "\u2014 running tests with harness Python interpreter")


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


def _logs(monkeypatch):
    seen = []
    monkeypatch.setattr(harness, "_log", seen.append)
    return seen


def _capture_run(monkeypatch):
    captured = []

    def fake_run(cmd, cwd=None, shell=False, timeout=180, env=None):
        captured.append((cmd, env))
        return 0, "ok"

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    return captured


# --- Section A: resolve_verify_cmd (pure interpreter fallback) --------------

def test_fallback_message_is_plain_english():
    assert harness.VERIFY_FALLBACK_MSG == FALLBACK_MSG


def test_resolve_posix_venv_missing_rewrites(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    cmd = ".venv/bin/python -m pytest tests/t.py -q"
    out = harness.resolve_verify_cmd(cmd, str(tmp_path),
                                     fallback_python=FALLBACK)
    assert out == FALLBACK + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_resolve_posix_venv_present_identical(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "python").write_text("")
    cmd = ".venv/bin/python -m pytest tests/t.py -q"
    assert harness.resolve_verify_cmd(cmd, str(tmp_path)) == cmd
    assert seen == []


def test_resolve_windows_venv_missing_rewrites(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    out = harness.resolve_verify_cmd(WIN_VENV_CMD, str(tmp_path),
                                     fallback_python=FALLBACK)
    assert out == FALLBACK + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_resolve_windows_venv_present_identical(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    (tmp_path / ".venv" / "Scripts" / "python.exe").write_text("")
    out = harness.resolve_verify_cmd(WIN_VENV_CMD, str(tmp_path))
    assert out == WIN_VENV_CMD
    assert seen == []


def test_resolve_bare_python_no_venv_rewrites(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    out = harness.resolve_verify_cmd("python -m pytest tests/t.py -q",
                                     str(tmp_path), fallback_python=FALLBACK)
    assert out == FALLBACK + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_resolve_bare_python3_no_venv_rewrites(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    out = harness.resolve_verify_cmd("python3 -m pytest tests/t.py -q",
                                     str(tmp_path), fallback_python=FALLBACK)
    assert out == FALLBACK + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_resolve_bare_python_with_venv_identical(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    (tmp_path / ".venv").mkdir()
    cmd = "python -m pytest tests/t.py -q"
    assert harness.resolve_verify_cmd(cmd, str(tmp_path)) == cmd
    assert seen == []


def test_resolve_fallback_quoted_when_spaced(tmp_path):
    out = harness.resolve_verify_cmd(
        ".venv/bin/python -m pytest tests/t.py -q", str(tmp_path),
        fallback_python="/opt/my python/bin/python")
    assert out == "'/opt/my python/bin/python' -m pytest tests/t.py -q"


def test_resolve_nonstring_passthrough(tmp_path):
    for bad in (None, 42, "", "   "):
        assert harness.resolve_verify_cmd(bad, str(tmp_path)) == bad


def test_resolve_absolute_python_passthrough(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    exe = sys.executable + " -m pytest tests/t.py -q"
    assert harness.resolve_verify_cmd(exe, str(tmp_path)) == exe
    assert seen == []


def test_resolve_missing_repo_dir_still_rewrites(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    out = harness.resolve_verify_cmd(
        ".venv/bin/python -m pytest tests/t.py -q",
        str(tmp_path / "nope"), fallback_python=FALLBACK)
    assert out == FALLBACK + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_resolve_falsy_fallback_uses_sys_executable(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    out = harness.resolve_verify_cmd(
        ".venv/bin/python -m pytest tests/t.py -q", str(tmp_path),
        fallback_python=None)
    assert out == sys.executable + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_resolve_python3_venv_token_untouched(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    cmd = ".venv/bin/python3 -m pytest tests/t.py -q"
    assert harness.resolve_verify_cmd(cmd, str(tmp_path)) == cmd
    assert seen == []


def test_resolve_leading_whitespace_preserved(tmp_path, monkeypatch):
    seen = _logs(monkeypatch)
    out = harness.resolve_verify_cmd(
        "  .venv/bin/python -m pytest tests/t.py -q", str(tmp_path),
        fallback_python=FALLBACK)
    assert out == "  " + FALLBACK + " -m pytest tests/t.py -q"


# --- Section B: run_scoped_verify wiring (T56 .git gate preserved) ----------

def test_wiring_repo_no_venv_rewrites_posix(tmp_path, monkeypatch):
    captured = _capture_run(monkeypatch)
    seen = _logs(monkeypatch)
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)
    harness.run_scoped_verify(
        wt, {"verify_cmd": ".venv/bin/python -m pytest tests/t.py -q"})
    assert captured[-1][0] == sys.executable + " -m pytest tests/t.py -q"
    assert seen == [FALLBACK_MSG]


def test_wiring_repo_no_venv_rewrites_windows(tmp_path, monkeypatch):
    captured = _capture_run(monkeypatch)
    _logs(monkeypatch)
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)
    harness.run_scoped_verify(wt, {"verify_cmd": WIN_VENV_CMD})
    assert captured[-1][0] == sys.executable + " -m pytest tests/t.py -q"


def test_wiring_repo_no_venv_rewrites_bare(tmp_path, monkeypatch):
    captured = _capture_run(monkeypatch)
    _logs(monkeypatch)
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)
    harness.run_scoped_verify(
        wt, {"verify_cmd": "python -m pytest tests/t.py -q"})
    assert captured[-1][0] == sys.executable + " -m pytest tests/t.py -q"


def test_wiring_plain_cwd_passthrough(tmp_path, monkeypatch):
    captured = _capture_run(monkeypatch)
    seen = _logs(monkeypatch)
    plain = tmp_path / "plain"
    plain.mkdir()
    harness.run_scoped_verify(plain, {"verify_cmd": WIN_VENV_CMD})
    assert captured[-1][0] == WIN_VENV_CMD
    assert seen == []


def test_wiring_repo_with_venv_identical(tmp_path, monkeypatch):
    captured = _capture_run(monkeypatch)
    seen = _logs(monkeypatch)
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)
    (wt / ".venv" / "bin").mkdir(parents=True)
    (wt / ".venv" / "bin" / "python").write_text("")
    cmd = ".venv/bin/python -m pytest tests/t.py -q"
    harness.run_scoped_verify(wt, {"verify_cmd": cmd})
    assert captured[-1][0] == cmd
    assert seen == []


def test_wiring_verify_env_applied(tmp_path, monkeypatch):
    captured = _capture_run(monkeypatch)
    _logs(monkeypatch)
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)
    harness.run_scoped_verify(
        wt, {"verify_cmd": "python -m pytest tests/t.py -q"})
    env = captured[-1][1]
    assert env["PYTHONPATH"] == "."
    assert env["PATH"].startswith(str(wt / ".venv" / "bin") + os.pathsep)


# --- Section C: tasks prompt clause + manifest validation -------------------

def _valid_manifest(verify_cmd):
    return {"project_name": "p", "tickets": [{
        "id": "T1", "title": "t", "depends_on": [],
        "scope_files": ["m.py"], "spec_refs": ["ARCHITECTURE.md §1"],
        "verify_cmd": verify_cmd, "notes": "n"}]}


def test_tasks_prompt_cross_platform_clause():
    prompt = ac.build_tasks_prompt("# Architecture\nGoals", [])
    assert "cross-platform rule (T89)" in prompt
    assert "no existing .venv directory" in prompt
    assert "portable 'python -m pytest ... -q'" in prompt
    assert ".venv/bin/python -m pytest" in prompt
    assert "ends with '-q'" in prompt


def test_manifest_accepts_portable_prefix():
    manifest = _valid_manifest("python -m pytest tests/t.py -q")
    assert ac.validate_project_manifest(manifest) == []


def test_manifest_accepts_python3_prefix():
    manifest = _valid_manifest("python3 -m pytest tests/t.py -q")
    assert ac.validate_project_manifest(manifest) == []


def test_manifest_accepts_windows_venv_prefix():
    assert ac.validate_project_manifest(_valid_manifest(WIN_VENV_CMD)) == []


def test_manifest_rejects_garbage_prefix():
    errs = ac.validate_project_manifest(
        _valid_manifest("ruby -m pytest tests/t.py -q"))
    assert any("verify_cmd" in e for e in errs)


def test_manifest_rejects_missing_dash_q():
    errs = ac.validate_project_manifest(
        _valid_manifest("python -m pytest tests/t.py"))
    assert any("verify_cmd" in e for e in errs)


def test_manifest_still_rejects_filter_and_bare_cmd():
    errs = ac.validate_project_manifest(
        _valid_manifest("python -m pytest tests/t.py -q -k x"))
    assert any("-k" in e for e in errs)
    errs2 = ac.validate_project_manifest(_valid_manifest("python -m pytest -q"))
    assert any("tests/" in e for e in errs2)


def test_config_manifest_rules_untouched():
    alt = _valid_manifest("python -m pytest tests/t.py -q")
    assert config.validate_manifest(alt)
    strict = _valid_manifest(".venv/bin/python -m pytest tests/t.py -q")
    assert config.validate_manifest(strict) == []


def test_manifest_for_validation_helper():
    manifest = _valid_manifest("python -m pytest tests/t.py -q")
    out = ac._manifest_for_validation(manifest)
    assert out["tickets"][0]["verify_cmd"].startswith(config.VERIFY_PREFIX)
    frozen = "python -m pytest tests/t.py -q"
    assert manifest["tickets"][0]["verify_cmd"] == frozen
    same = _valid_manifest("ruby -m pytest tests/t.py -q")
    assert ac._manifest_for_validation(same) == same
    assert ac._manifest_for_validation({"tickets": "x"}) == {"tickets": "x"}


# --- Section D: remove_queue_entry path normalization -----------------------

def test_remove_tilde_entry_by_expanded_target(tmp_path):
    q = _queue_file(tmp_path)
    target = os.path.expanduser("~/x/alpha")
    assert ac.remove_queue_entry(str(q), target) is True
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["beta"]


def test_remove_expanded_entry_by_tilde_target(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [
        {"name": "alpha", "path": os.path.expanduser("~/x/alpha")}]}),
        encoding="utf-8")
    assert ac.remove_queue_entry(str(q), "~/x/alpha") is True
    assert json.loads(q.read_text(encoding="utf-8"))["projects"] == []


def test_remove_trailing_slash_match(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [
        {"name": "alpha", "path": str(tmp_path / "proj") + "/"}]}),
        encoding="utf-8")
    assert ac.remove_queue_entry(str(q), str(tmp_path / "proj")) is True


def test_remove_symlink_realpath_match(tmp_path):
    real = tmp_path / "real_proj"
    real.mkdir()
    link = tmp_path / "link_proj"
    link.symlink_to(real)
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [
        {"name": "alpha", "path": str(link)}]}), encoding="utf-8")
    assert ac.remove_queue_entry(str(q), str(real)) is True
    q2 = tmp_path / "q2.json"
    q2.write_text(json.dumps({"projects": [
        {"name": "alpha", "path": str(real)}]}), encoding="utf-8")
    assert ac.remove_queue_entry(str(q2), str(link)) is True


def test_remove_expanded_ghost_still_false(tmp_path):
    q = _queue_file(tmp_path)
    before = q.read_text(encoding="utf-8")
    assert ac.remove_queue_entry(
        str(q), os.path.expanduser("~/x/ghost")) is False
    assert q.read_text(encoding="utf-8") == before


def test_remove_nonstring_entry_never_removed(tmp_path):
    q = tmp_path / "projects_queue.json"
    q.write_text(json.dumps({"projects": [
        {"name": "weird", "path": 42},
        {"name": "alpha", "path": "~/x/alpha"}]}), encoding="utf-8")
    assert ac.remove_queue_entry(str(q), "~/x/alpha") is True
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["weird"]


def test_queue_entry_present_stays_exact(tmp_path):
    q = _queue_file(tmp_path)
    assert ac.queue_entry_present(str(q), "~/x/alpha") is True
    assert ac.queue_entry_present(
        str(q), os.path.expanduser("~/x/alpha")) is False


def test_keys_helper_none_for_bad_input():
    for bad in (None, 42, "", "   "):
        assert ac._queue_path_keys(bad) is None
    keys = ac._queue_path_keys("~/x/alpha")
    assert isinstance(keys, tuple) and len(keys) == 2
    assert all(isinstance(k, str) for k in keys)


def test_paths_match_helper():
    expanded = os.path.expanduser("~/x/alpha")
    assert ac._queue_paths_match("~/x/alpha", expanded) is True
    assert ac._queue_paths_match(expanded, "~/x/alpha") is True
    assert ac._queue_paths_match(42, "~/x/alpha") is False
    assert ac._queue_paths_match("~/x/alpha", 42) is False
    assert ac._queue_paths_match("~/x/alpha", "~/x/ghost") is False


# --- Section E: route + Monitor UI + i18n + docs/manifest shape -------------

def test_route_removes_via_expanded_target(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    status, body = _request("POST", base_url + "/api/queue/remove",
                            {"path": os.path.expanduser("~/x/alpha")})
    assert status == 200
    assert body == {"ok": True, "removed": True, "projects": 1}
    data = json.loads(q.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["beta"]


def test_route_frozen_shape_unchanged(monkeypatch, base_url, tmp_path):
    q = _queue_file(tmp_path)
    monkeypatch.setattr(dashboard, "QUEUE_FILE", str(q))
    status, body = _request("POST", base_url + "/api/queue/remove",
                            {"path": os.path.expanduser("~/x/ghost")})
    assert status == 200
    assert body == {"ok": True, "removed": False, "projects": 2}


def test_remove_ui_warns_on_failure():
    html = dashboard.index_html()
    assert "function removeQueueProject(i)" in html
    assert "data.removed === true" in html
    assert 'uiText("queue_remove_failed")' in html
    assert 'fetch("/api/queue/remove"' in html
    assert "queuePaths[i]" in html
    segment = html.split("function removeQueueProject")[1] \
                   .split("function startQueueRunner")[0]
    assert "err-text" in segment


def test_queue_remove_failed_key_in_all_catalogs():
    en = dashboard.I18N_CATALOG["en"]
    assert en["queue_remove_failed"] == (
        "This project could not be removed from the queue \u2014 it may "
        "already be gone.")
    for lang in ("de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        assert table["queue_remove_failed"]
        assert set(table) == set(en)


def test_frozen_ui_substrings_kept():
    html = dashboard.index_html()
    assert "let queuePaths = [];" in html
    assert 'uiText("remove_project")' in html
    assert "&#10005;" in html


def test_t89_manifest_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    found = [t for t in data["tickets"] if t["id"] == "T89"]
    assert len(found) == 1
    t89 = found[0]
    assert t89["depends_on"] == ["T88"]
    assert t89["status"] in ("pending", "done")
    for fname in ("harness.py", "architect_compiler.py", "dashboard.py",
                  "tests/test_venv_fallback_and_queue_remove.py"):
        assert fname in t89["scope_files"]
    assert t89["verify_cmd"] == (
        ".venv/bin/python -m pytest "
        "tests/test_venv_fallback_and_queue_remove.py -q")
    assert "ARCHITECTURE.md §39" in t89["spec_refs"]
    assert "HARNESS_ARCHITECTURE.md §48" in t89["spec_refs"]


def test_docs_sections_land():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 39." in arch
    hdoc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 48." in hdoc
    assert arch.count("T89 (§39)") >= 3