"""Two-step TDD suite for T35 (ARCHITECTURE.md §15.1) - committed red up-front;
stays red until write_guard.py + the guard wiring land.

Covers the runtime overwrite-protection safety lock: the dual runtime
verification gate (live pytest of the overwrite suites + the meta-test over
the guard coverage), the tamper-evident SHA-256 attestation cache, the hard
refusal on every guarded disk-write entry point before a byte touches disk,
the dashboard 423 + pop-up warning-modal contract, and the default runner
command shape. The nested-pytest runner seam is always injected; no test
spawns a real subprocess pytest. Loopback HTTP only; no real sleeps.
"""
import copy
import inspect
import json
import shutil
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard
import write_guard

ROOT = Path(write_guard.__file__).resolve().parent


def _install_runner(monkeypatch, calls, result=(0, "2 passed in 0.01s")):
    """Fresh attestation cache + a recording pytest-runner seam."""
    monkeypatch.setattr(write_guard, "_ATTESTATION_CACHE", {})

    def runner(root, paths):
        calls.append((str(root), tuple(paths)))
        return result

    monkeypatch.setattr(write_guard, "_run_pytest_guard_suites", runner)


@pytest.fixture()
def fake_tree(tmp_path):
    """A private tree holding real copies of every guarded file (§15.1)."""
    tree = tmp_path / "tree"
    for rel in tuple(write_guard.GUARDED_SOURCE_FILES) + tuple(
            write_guard.GUARD_TEST_FILES):
        src = ROOT / rel
        if src.is_file():
            dest = tree / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    return tree


# ---------------------------------------------------------------------------
# primitives
# ---------------------------------------------------------------------------

def test_write_guard_error_is_a_runtime_error():
    assert issubclass(write_guard.WriteGuardError, RuntimeError)


def test_parse_pytest_summary_counts():
    assert write_guard.parse_pytest_summary("3 passed in 0.42s") == {
        "passed": 3, "failed": 0, "skipped": 0}
    assert write_guard.parse_pytest_summary(
        "10 passed, 2 failed, 1 skipped in 3.10s") == {
        "passed": 10, "failed": 2, "skipped": 1}
    assert write_guard.parse_pytest_summary("") == {
        "passed": 0, "failed": 0, "skipped": 0}


def test_tree_digest_is_stable_and_change_sensitive(fake_tree):
    first = write_guard.compute_tree_digest(fake_tree)
    assert first == write_guard.compute_tree_digest(fake_tree)
    assert len(first) == 64
    (fake_tree / "dashboard.py").write_text("# tampered\n", encoding="utf-8")
    assert write_guard.compute_tree_digest(fake_tree) != first


# ---------------------------------------------------------------------------
# meta-test: the overwrite suites exist, are non-empty, and guard every
# disk-copy function (§15.1 dual runtime verification gate, check 2)
# ---------------------------------------------------------------------------

def test_meta_test_passes_on_the_real_repo():
    ok, detail = write_guard.verify_overwrite_tests()
    assert ok, detail


def test_meta_test_rejects_missing_or_empty_suites(tmp_path, monkeypatch):
    monkeypatch.setattr(write_guard, "ROOT", tmp_path)
    ok, detail = write_guard.verify_overwrite_tests()
    assert not ok and "tests/test_write_guard.py" in detail
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_write_guard.py").write_text(
        "", encoding="utf-8")
    (tmp_path / "tests" / "test_invariants.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    for rel in write_guard.GUARDED_SOURCE_FILES:
        if (ROOT / rel).is_file():
            shutil.copy2(ROOT / rel, tmp_path / rel)
    ok, detail = write_guard.verify_overwrite_tests()
    assert not ok and "empty" in detail


def test_meta_test_rejects_unguarded_disk_copy_functions(tmp_path, monkeypatch):
    monkeypatch.setattr(write_guard, "ROOT", tmp_path)
    for rel in write_guard.GUARD_TEST_FILES:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    (tmp_path / "architect_compiler.py").write_text(
        "def backup_existing_project(target_dir, stamp=None):\n"
        "    return {}\n", encoding="utf-8")
    (tmp_path / "dashboard.py").write_text(
        "def merge_completed_build(payload):\n    return {}\n\n"
        "def rollback_last_merge(payload=None):\n    return {}\n\n"
        "def architect_custom_architecture(payload):\n    return {}\n",
        encoding="utf-8")
    (tmp_path / "write_guard.py").write_text(
        "def guarded_disk_copy(src, dest):\n    pass\n", encoding="utf-8")
    (tmp_path / "visual_qa.py").write_text("# present\n", encoding="utf-8")
    ok, detail = write_guard.verify_overwrite_tests()
    assert not ok
    assert "backup_existing_project" in detail
    assert "merge_completed_build" in detail
    assert "rollback_last_merge" in detail
    assert "architect_custom_architecture" in detail
    assert "guarded_disk_copy" in detail


# ---------------------------------------------------------------------------
# dual runtime verification gate + tamper-evident attestation cache
# ---------------------------------------------------------------------------

def test_gate_runs_both_checks_then_caches(monkeypatch, fake_tree):
    calls = []
    _install_runner(monkeypatch, calls)
    assert write_guard.assert_write_guard_verified(fake_tree) is True
    assert len(calls) == 1
    assert calls[0][1] == tuple(write_guard.GUARD_TEST_FILES)
    # a second write inside the same tree state hits the attestation cache
    assert write_guard.assert_write_guard_verified(fake_tree) is True
    assert len(calls) == 1


def test_gate_raises_when_the_overwrite_suite_fails(monkeypatch, fake_tree):
    calls = []
    _install_runner(monkeypatch, calls,
                    result=(1, "1 failed, 1 passed in 0.30s"))
    with pytest.raises(write_guard.WriteGuardError):
        write_guard.assert_write_guard_verified(fake_tree)
    assert calls, "the live pytest verification must actually run"
    digest = write_guard.compute_tree_digest(fake_tree)
    assert digest not in write_guard._ATTESTATION_CACHE


def test_gate_raises_on_any_skip(monkeypatch, fake_tree):
    calls = []
    _install_runner(monkeypatch, calls,
                    result=(0, "4 passed, 1 skipped in 0.20s"))
    with pytest.raises(write_guard.WriteGuardError):
        write_guard.assert_write_guard_verified(fake_tree)


def test_gate_cache_invalidates_when_a_guarded_file_changes(
        monkeypatch, fake_tree):
    calls = []
    _install_runner(monkeypatch, calls)
    assert write_guard.assert_write_guard_verified(fake_tree) is True
    (fake_tree / "tests" / "test_write_guard.py").write_text(
        "def test_extra():\n    assert True\n", encoding="utf-8")
    assert write_guard.assert_write_guard_verified(fake_tree) is True
    assert len(calls) == 2, (
        "a modified guarded file must force a fresh live verification")


def test_default_runner_spawns_pytest_on_both_guard_suites(monkeypatch):
    recorded = {}

    def fake_run(cmd, cwd, timeout):
        recorded["cmd"] = list(cmd)
        recorded["cwd"] = cwd
        return 0, "2 passed in 0.01s"

    monkeypatch.setattr(write_guard, "_run_subprocess", fake_run)
    rc, out = write_guard._run_pytest_guard_suites(
        ROOT, write_guard.GUARD_TEST_FILES)
    assert rc == 0 and "passed" in out
    assert recorded["cmd"][1:3] == ["-m", "pytest"]
    assert recorded["cmd"][-3:] == [
        write_guard.GUARD_TEST_FILES[0],
        write_guard.GUARD_TEST_FILES[1], "-q"]
    assert recorded["cwd"] == str(ROOT)
    assert recorded["cmd"][0] == sys.executable


# ---------------------------------------------------------------------------
# hard refusal on every guarded disk-write entry point
# ---------------------------------------------------------------------------

def test_guarded_disk_copy_blocks_before_touching_disk(monkeypatch, tmp_path):
    calls = []
    _install_runner(monkeypatch, calls, result=(1, "2 failed in 0.30s"))
    src = tmp_path / "src.txt"
    src.write_text("payload\n", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    with pytest.raises(write_guard.WriteGuardError):
        write_guard.guarded_disk_copy(src, dest)
    assert not dest.exists(), "no disk write may happen before the gate passes"
    _install_runner(monkeypatch, calls)
    assert write_guard.guarded_disk_copy(src, dest) == str(dest)
    assert dest.read_text(encoding="utf-8") == "payload\n"


def test_backup_existing_project_is_guarded(monkeypatch, tmp_path):
    import architect_compiler as ac
    project = tmp_path / "project"
    (project / "tests").mkdir(parents=True)
    (project / "ARCHITECTURE.md").write_text("# A\n", encoding="utf-8")
    calls = []
    _install_runner(monkeypatch, calls, result=(1, "1 failed in 0.10s"))
    with pytest.raises(write_guard.WriteGuardError):
        ac.backup_existing_project(str(project))
    assert not (project / ".harness_backups").exists()
    _install_runner(monkeypatch, calls)
    out = ac.backup_existing_project(str(project), stamp="s1")
    assert out["ok"] is True
    assert (project / ".harness_backups" / "compile-s1" / "ARCHITECTURE.md").is_file()


def test_merge_completed_build_is_guarded(monkeypatch, tmp_path):
    calls = []
    _install_runner(monkeypatch, calls, result=(1, "1 failed in 0.10s"))
    project = tmp_path / "proj"
    project.mkdir()
    with pytest.raises(write_guard.WriteGuardError):
        dashboard.merge_completed_build({"project_path": str(project)})


def test_rollback_last_merge_is_guarded(monkeypatch, tmp_path):
    calls = []
    _install_runner(monkeypatch, calls, result=(1, "1 failed in 0.10s"))
    with pytest.raises(write_guard.WriteGuardError):
        dashboard.rollback_last_merge(root=str(tmp_path))


def test_custom_architecture_write_is_guarded(monkeypatch, tmp_path):
    calls = []
    _install_runner(monkeypatch, calls, result=(1, "1 failed in 0.10s"))
    project = tmp_path / "proj"
    project.mkdir()
    with pytest.raises(write_guard.WriteGuardError):
        dashboard.architect_custom_architecture(
            {"target_path": str(project), "action": "write", "content": "x"})
    assert not (project / "CUSTOM_ARCHITECTURE.md").exists()
    # reads never overwrite disk, so they stay unguarded
    out = dashboard.architect_custom_architecture(
        {"target_path": str(project), "action": "read"})
    assert out["ok"] is True


# ---------------------------------------------------------------------------
# dashboard 423 hard-refusal routes + pop-up warning modal
# ---------------------------------------------------------------------------

def _post(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture()
def blocked_server(tmp_path, monkeypatch):
    (tmp_path / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")

    def boom(*args, **kwargs):
        raise write_guard.WriteGuardError(
            "the overwrite safety tests are not green right now")

    monkeypatch.setattr(dashboard, "merge_completed_build", boom)
    monkeypatch.setattr(dashboard, "rollback_last_merge", boom)
    monkeypatch.setattr(dashboard, "architect_compile", boom)
    monkeypatch.setattr(dashboard, "architect_custom_architecture", boom)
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


def test_write_guard_blocked_routes_return_423(blocked_server, tmp_path):
    routes = (
        ("/api/merge", {"project_path": str(tmp_path)}),
        ("/api/merge/rollback", {}),
        ("/api/architect/compile",
         {"transcript": "idea", "target_path": str(tmp_path)}),
        ("/api/architect/custom-architecture",
         {"target_path": str(tmp_path), "action": "write", "content": "x"}),
    )
    for route, payload in routes:
        status, body = _post(blocked_server + route, payload)
        assert status == 423, route
        assert body["ok"] is False
        assert body["write_guard_blocked"] is True
        assert "overwrite safety" in body["error"]


# ---------------------------------------------------------------------------
# pop-up warning modal + guard wiring in every disk-copy function
# ---------------------------------------------------------------------------

def test_html_has_dismissible_write_guard_modal():
    html = dashboard.index_html()
    assert 'id="write-guard-modal"' in html
    assert 'id="write-guard-modal-text"' in html
    assert "dismissWriteGuard()" in html
    assert "showWriteGuardModal(" in html


def test_every_disk_copy_function_references_the_guard():
    import architect_compiler as ac
    targets = (
        (ac.backup_existing_project, "write_guard"),
        (dashboard.merge_completed_build, "write_guard"),
        (dashboard.rollback_last_merge, "write_guard"),
        (dashboard.architect_custom_architecture, "write_guard"),
        (write_guard.guarded_disk_copy, "assert_write_guard_verified"),
    )
    for fn, needle in targets:
        assert needle in inspect.getsource(fn), fn.__name__


# ---------------------------------------------------------------------------
# coverage: remaining gate branches (missing files, unreadable suites,
# missing functions, the real subprocess seam, and the public alias)
# ---------------------------------------------------------------------------

def test_tree_digest_handles_missing_files(tmp_path):
    # an empty root: every guarded file is missing, the digest still works
    assert len(write_guard.compute_tree_digest(tmp_path)) == 64


def test_function_source_returns_none_when_missing():
    assert write_guard._function_source(
        "def other():\n    pass\n", "missing") is None


def test_meta_test_rejects_unreadable_guard_suite(tmp_path, monkeypatch):
    for rel in write_guard.GUARDED_SOURCE_FILES:
        src = ROOT / rel
        if src.is_file():
            dest = tmp_path / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    for rel in write_guard.GUARD_TEST_FILES:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    real_read = Path.read_text

    def boom(self, *args, **kwargs):
        if str(self).endswith("tests/test_write_guard.py"):
            raise OSError("permission denied")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", boom)
    ok, detail = write_guard.verify_overwrite_tests(tmp_path)
    assert not ok and "unreadable" in detail


def test_meta_test_rejects_unreadable_source_file(tmp_path, monkeypatch):
    for rel in write_guard.GUARD_TEST_FILES:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    for rel in write_guard.GUARDED_SOURCE_FILES:
        src = ROOT / rel
        if src.is_file():
            dest = tmp_path / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    real_read = Path.read_text

    def boom(self, *args, **kwargs):
        if str(self).endswith("dashboard.py"):
            raise OSError("permission denied")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", boom)
    ok, detail = write_guard.verify_overwrite_tests(tmp_path)
    assert not ok and "unreadable" in detail


def test_meta_test_rejects_suite_without_real_tests(tmp_path):
    for rel in write_guard.GUARD_TEST_FILES:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("# not a test file at all\n", encoding="utf-8")
    for rel in write_guard.GUARDED_SOURCE_FILES:
        src = ROOT / rel
        if src.is_file():
            dest = tmp_path / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    ok, detail = write_guard.verify_overwrite_tests(tmp_path)
    assert not ok and "defines no test_*" in detail


def test_meta_test_rejects_missing_guarded_function(tmp_path):
    for rel in write_guard.GUARD_TEST_FILES:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    (tmp_path / "architect_compiler.py").write_text(
        "def something_else():\n    pass\n", encoding="utf-8")
    for rel in ("dashboard.py", "write_guard.py", "visual_qa.py"):
        src = ROOT / rel
        if src.is_file():
            shutil.copy2(src, tmp_path / rel)
    ok, detail = write_guard.verify_overwrite_tests(tmp_path)
    assert not ok and "backup_existing_project() not found" in detail


def test_real_subprocess_runner_returns_rc_and_output():
    rc, out = write_guard._ORIGINAL_RUN_SUBPROCESS(
        [sys.executable, "-c", "print('guard-runner-ok')"], cwd=".")
    assert rc == 0 and "guard-runner-ok" in out


def test_gate_raises_when_the_meta_check_fails(monkeypatch, tmp_path):
    calls = []
    _install_runner(monkeypatch, calls)
    with pytest.raises(write_guard.WriteGuardError) as excinfo:
        write_guard.assert_write_guard_verified(tmp_path)
    assert "before any file was touched" in str(excinfo.value)
    assert not calls, "the meta-test failure must short-circuit the gate"


def test_guard_disk_write_alias(monkeypatch, fake_tree):
    calls = []
    _install_runner(monkeypatch, calls)
    assert write_guard.guard_disk_write(fake_tree) is True
# ---------------------------------------------------------------------------
# T45: repository hygiene scan (ARCHITECTURE.md §15.4) - write_guard is the
# single source of truth for the raw machine-fact patterns. Every planted
# violation below is CONSTRUCTED at runtime from safe fragments (string
# concatenation / chr(92)), so this file itself never trips the scanner -
# nor the T46 literal invariant that lands on top of it.
# ---------------------------------------------------------------------------

_T45_SK_BODY = "a1B2c3D4e5F6g7H8i9J0"
_T45_GHP_BODY = "0123456789abcdef0123456789abcdef012"


def test_hygiene_constants_are_compiled_patterns():
    assert hasattr(write_guard.HYGIENE_HOME_RE, "search")
    assert hasattr(write_guard.HYGIENE_USERS_RE, "search")
    assert hasattr(write_guard.HYGIENE_WINDOWS_RE, "search")
    assert write_guard.HYGIENE_HOME_RE.search("/ho" + "me/alice/x")
    assert write_guard.HYGIENE_USERS_RE.search("/Users" + "/bob2/repo")
    assert write_guard.HYGIENE_WINDOWS_RE.search(
        "C:" + chr(92) + "Users" + chr(92) + "bob2" + chr(92) + "repo")
    assert isinstance(write_guard.HYGIENE_SECRET_RES, tuple)
    assert write_guard.HYGIENE_SECRET_RES
    for regex in write_guard.HYGIENE_SECRET_RES:
        assert hasattr(regex, "search")
    assert "user" in write_guard.HYGIENE_GENERIC_NAMES
    assert "never hardcode" in write_guard.HYGIENE_PROMPT_KEYWORDS


def test_mask_secret_masks_the_token_body():
    token = "sk-" + _T45_SK_BODY
    masked = write_guard.mask_secret(token)
    assert _T45_SK_BODY not in masked
    assert masked.startswith("sk-") and masked.endswith("***")
    masked_gh = write_guard.mask_secret("ghp_" + _T45_GHP_BODY)
    assert _T45_GHP_BODY not in masked_gh
    assert masked_gh.startswith("ghp_")
    assert write_guard.mask_secret("plain") == "pla***"


def test_check_repo_hygiene_flags_planted_secret_and_home_path(tmp_path):
    repo = tmp_path / "dirty"
    repo.mkdir()
    token = "sk-" + _T45_SK_BODY
    (repo / "leak.py").write_text("KEY = \"%s\"\n" % token, encoding="utf-8")
    (repo / "paths.py").write_text(
        "P = \"/ho" + "me/alice/private\"\n", encoding="utf-8")
    findings = write_guard.check_repo_hygiene(repo)
    kinds = sorted(kind for _f, _ln, kind, _t in findings)
    assert "secret" in kinds and "home" in kinds
    secrets = [text for _f, _ln, kind, text in findings if kind == "secret"]
    assert secrets and all(token not in text for text in secrets)
    files = {file for file, _ln, _kind, _text in findings}
    assert {"leak.py", "paths.py"} <= files


def test_check_repo_hygiene_flags_planted_windows_path(tmp_path):
    repo = tmp_path / "win"
    repo.mkdir()
    (repo / "win.py").write_text(
        "W = \"C:" + chr(92) + "Users" + chr(92) + "bob2" + chr(92)
        + "repo\"\n", encoding="utf-8")
    findings = write_guard.check_repo_hygiene(repo)
    assert [kind for _f, _ln, kind, _t in findings] == ["windows"]


def test_check_repo_hygiene_allows_generic_names(tmp_path):
    repo = tmp_path / "generic"
    repo.mkdir()
    lines = [
        "P = \"/ho" + "me/user/projects/x\"\n",
        "W = \"C:" + chr(92) + "Users" + chr(92) + "x" + chr(92) + "y\"\n",
        "H = \"~" + "/projects/demo\"\n",
        "T = \"sk-" + "short\"\n",
    ]
    (repo / "ok.py").write_text("".join(lines), encoding="utf-8")
    assert write_guard.check_repo_hygiene(repo) == []


def test_check_repo_hygiene_skips_prompt_keyword_lines(tmp_path):
    repo = tmp_path / "kw"
    repo.mkdir()
    (repo / "doc.py").write_text(
        "# never hardcode " + "/ho" + "me/alice/paths here\n",
        encoding="utf-8")
    assert write_guard.check_repo_hygiene(repo) == []


def test_check_repo_hygiene_clean_real_repo_passes():
    assert write_guard.check_repo_hygiene() == []
