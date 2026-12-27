"""Two-step TDD suite for ticket T52 (ARCHITECTURE.md §14.7).

Committed red up front; stays red until the fork-blueprint etiquette
lands: the .git/info/exclude isolation for external/fork targets, the
opt-in local-only blueprint publishing (git add -f, never push), the
POST /api/architect/publish-blueprints route, the dashboard seam, and
the Studio publish button + en/de/es catalog keys. Hermetic fake
run_cmd seams and loopback probes only - no real git subprocesses, no
network, no sleeps (§6.5).
"""
import copy
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import write_guard

BLUEPRINTS = ("ARCHITECTURE.md", "tasks.json", "LESSONS.md", "VISION.md")
PUBLISH_MSG = "docs: publish validated beard-harness blueprints"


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


def _fake_repo(root, upstream=False):
    """A minimal repo layout: root/.git/config (directory form)."""
    root.mkdir(parents=True, exist_ok=True)
    git = root / ".git"
    git.mkdir()
    text = "[core]\n\trepositoryformatversion = 0\n"
    if upstream:
        text += '\n[remote "upstream"]\n\turl = https://example.invalid/f.git\n'
    (git / "config").write_text(text, encoding="utf-8")
    return root
    return root


# --- T52: local-only blueprint exclusion (.git/info/exclude) ------------------


def test_exclude_creates_info_dir_and_entries(tmp_path):
    root = _fake_repo(tmp_path / "fork", upstream=True)
    (root / ".gitignore").write_text("*.log\nbuild/\n", encoding="utf-8")
    out = ac.configure_local_blueprint_exclude(str(root))
    assert out["ok"] is True and out["configured"] is True
    exclude = root / ".git" / "info" / "exclude"
    assert exclude.is_file()  # .git/info did not exist before
    lines = exclude.read_text(encoding="utf-8").splitlines()
    assert [ln for ln in lines if ln in BLUEPRINTS] == list(BLUEPRINTS)
    # .gitignore stays byte-identical - the exclude file is local-only
    assert (root / ".gitignore").read_text(encoding="utf-8") == "*.log\nbuild/\n"
    # a broken layout (.git/info exists as a FILE) degrades to an error dict
    broken = _fake_repo(tmp_path / "broken", upstream=True)
    (broken / ".git" / "info").write_text("x\n", encoding="utf-8")
    out_b = ac.configure_local_blueprint_exclude(str(broken))
    assert out_b["ok"] is False and out_b["error"]


def test_exclude_idempotent_and_preserves_existing(tmp_path):
    root = _fake_repo(tmp_path / "fork", upstream=True)
    info = root / ".git" / "info"
    info.mkdir()
    (info / "exclude").write_text("# my local notes\n*.tmp\n", encoding="utf-8")
    first = ac.configure_local_blueprint_exclude(str(root))
    assert first["ok"] is True and first["configured"] is True
    # T78 (§28): the exclude writer also hides the transcript archive,
    # while the BLUEPRINT_FILES tuple itself stays publish-safe.
    assert sorted(first["added"]) == sorted(
        BLUEPRINTS + (".harness_chat_history.json",))
    second = ac.configure_local_blueprint_exclude(str(root))
    assert second["added"] == []  # idempotent - nothing new to add
    lines = (root / ".git" / "info" / "exclude").read_text(
        encoding="utf-8").splitlines()
    assert lines[0] == "# my local notes"  # pre-existing content preserved
    assert "*.tmp" in lines
    assert all(name in lines for name in BLUEPRINTS)
    # an exclude file without a trailing newline still joins cleanly
    root2 = _fake_repo(tmp_path / "fork2", upstream=True)
    info2 = root2 / ".git" / "info"
    info2.mkdir()
    (info2 / "exclude").write_text("# no trailing newline", encoding="utf-8")
    out2 = ac.configure_local_blueprint_exclude(str(root2))
    assert out2["configured"] is True
    lines2 = (root2 / ".git" / "info" / "exclude").read_text(
        encoding="utf-8").splitlines()
    assert lines2[0] == "# no trailing newline"  # joined with a newline
    assert all(name in lines2 for name in BLUEPRINTS)


def test_exclude_disabled_is_noop(tmp_path):
    root = _fake_repo(tmp_path / "fork", upstream=True)
    out = ac.configure_local_blueprint_exclude(str(root), enabled=False)
    assert out == {"ok": True, "configured": False, "reason": "disabled"}
    assert not (root / ".git" / "info" / "exclude").exists()


def test_exclude_never_touches_self_target(tmp_path):
    root = tmp_path / "harness-like"
    root.mkdir()
    # T64 (§14.17): all three sentinels mark a self-target.
    for name in ("boa.py", "architect_compiler.py", "server_ctl.py"):
        (root / name).write_text("X = 1\n", encoding="utf-8")
    (root / ".git").mkdir()
    out = ac.configure_local_blueprint_exclude(
        str(root), keep_blueprints_local=True)
    assert out == {"ok": True, "configured": False, "reason": "self-target"}
    assert not (root / ".git" / "info" / "exclude").exists()


def test_exclude_auto_detects_upstream_remote(tmp_path):
    forked = _fake_repo(tmp_path / "forked", upstream=True)
    assert ac.configure_local_blueprint_exclude(str(forked))["configured"] is True
    plain = _fake_repo(tmp_path / "plain")
    out = ac.configure_local_blueprint_exclude(str(plain))
    assert out == {"ok": True, "configured": False, "reason": "not-a-fork"}
    assert not (plain / ".git" / "info" / "exclude").exists()
    # a .git dir without a readable config is still just "not-a-fork"
    no_config = tmp_path / "no-config"
    no_config.mkdir()
    (no_config / ".git").mkdir()
    out2 = ac.configure_local_blueprint_exclude(str(no_config))
    assert out2 == {"ok": True, "configured": False, "reason": "not-a-fork"}
    assert out2 == {"ok": True, "configured": False, "reason": "not-a-fork"}


def test_exclude_resolves_gitdir_file(tmp_path):
    # absolute gitdir: line
    root = tmp_path / "wt"
    root.mkdir()
    real = tmp_path / "real-gitdir"
    real.mkdir()
    (root / ".git").write_text("gitdir: %s\n" % real, encoding="utf-8")
    out = ac.configure_local_blueprint_exclude(str(root),
                                               keep_blueprints_local=True)
    assert out["ok"] is True and out["configured"] is True
    lines = (real / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    assert all(name in lines for name in BLUEPRINTS)
    # relative gitdir: line resolves against the worktree root
    root2 = tmp_path / "wt2"
    root2.mkdir()
    (root2 / ".git").write_text("gitdir: ../real-gitdir\n", encoding="utf-8")
    out2 = ac.configure_local_blueprint_exclude(str(root2),
                                                keep_blueprints_local=True)
    assert out2["configured"] is True
    assert (real / "info" / "exclude").is_file()
    # an unreadable .git file degrades to a no-git no-op
    root3 = tmp_path / "wt3"
    root3.mkdir()
    (root3 / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    (root3 / ".git").chmod(0)
    out3 = ac.configure_local_blueprint_exclude(str(root3),
                                                keep_blueprints_local=True)
    assert out3 == {"ok": True, "configured": False, "reason": "no-git"}
    # a .git file without any gitdir: line also degrades
    root4 = tmp_path / "wt4"
    root4.mkdir()
    (root4 / ".git").write_text("not a gitdir pointer\n", encoding="utf-8")
    out4 = ac.configure_local_blueprint_exclude(str(root4),
                                                keep_blueprints_local=True)
    assert out4 == {"ok": True, "configured": False, "reason": "no-git"}


def test_exclude_non_repo_target_is_noop(tmp_path):
    plain = tmp_path / "no-git"
    plain.mkdir()
    out = ac.configure_local_blueprint_exclude(
        str(plain), keep_blueprints_local=True)
    assert out == {"ok": True, "configured": False, "reason": "no-git"}
    assert out == {"ok": True, "configured": False, "reason": "no-git"}


# --- T52: opt-in local blueprint publishing (git add -f, never push) ----------


def test_publish_force_stages_existing_and_commits(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ARCHITECTURE.md").write_text("# A\n", encoding="utf-8")
    (repo / "tasks.json").write_text('{"tickets": []}\n', encoding="utf-8")
    calls = []

    def fake_run(cmd, cwd, timeout=180):
        calls.append((list(cmd), cwd))
        if cmd[:2] == ["git", "status"]:
            return 0, "A  ARCHITECTURE.md\nA  tasks.json\n"
        return 0, ""

    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=fake_run)
    assert out["ok"] is True and out["committed"] is True
    assert out["message"] == PUBLISH_MSG
    assert all(cwd == str(repo) for _, cwd in calls)  # runs in the target
    adds = [c for c, _ in calls if c[:3] == ["git", "add", "-f"]]
    assert adds == [["git", "add", "-f", "--", "ARCHITECTURE.md", "tasks.json"]]
    commits = [c for c, _ in calls if c[:2] == ["git", "commit"]]
    assert commits == [["git", "commit", "-m", PUBLISH_MSG]]


def test_publish_only_existing_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "LESSONS.md").write_text("- lesson\n", encoding="utf-8")
    calls = []

    def fake_run(cmd, cwd, timeout=180):
        calls.append(list(cmd))
        if cmd[:2] == ["git", "status"]:
            return 0, "A  LESSONS.md\n"
        return 0, ""

    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=fake_run)
    assert out["ok"] is True and out["committed"] is True
    assert out["files"] == ["LESSONS.md"]
    adds = [c for c in calls if c[:3] == ["git", "add", "-f"]]
    assert adds == [["git", "add", "-f", "--", "LESSONS.md"]]


def test_publish_never_pushes(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ARCHITECTURE.md").write_text("# A\n", encoding="utf-8")
    calls = []

    def fake_run(cmd, cwd, timeout=180):
        calls.append(list(cmd))
        if cmd[:2] == ["git", "status"]:
            return 0, "A  ARCHITECTURE.md\n"
        return 0, ""

    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=fake_run)
    assert out["ok"] is True
    joined = " ".join(" ".join(c) for c in calls)
    assert "push" not in joined and "remote" not in joined
    assert all(c[1] in ("add", "status", "commit") for c in calls)


def test_publish_hygiene_failure_raises_before_git(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ARCHITECTURE.md").write_text("# A\n", encoding="utf-8")
    monkeypatch.setattr(write_guard, "check_repo_hygiene",
                        lambda root=None: [("bad.py", 1, "secret", "sk-x***")])
    calls = []

    def fake_run(cmd, cwd, timeout=180):
        calls.append(list(cmd))
        return 0, ""

    with pytest.raises(write_guard.WriteGuardError):
        ac.publish_blueprints_to_branch(str(repo), run_cmd=fake_run)
    assert calls == []  # the hygiene gate runs BEFORE any git call


def test_publish_invalid_target_returns_error(tmp_path):
    calls = []

    def fake_run(cmd, cwd, timeout=180):
        calls.append(list(cmd))
        return 0, ""

    out = ac.publish_blueprints_to_branch(str(tmp_path / "missing"),
                                          run_cmd=fake_run)
    assert out["ok"] is False and out["error"]
    out2 = ac.publish_blueprints_to_branch("   ", run_cmd=fake_run)
    assert out2["ok"] is False
    assert calls == []


def test_publish_no_blueprint_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    calls = []

    def fake_run(cmd, cwd, timeout=180):
        calls.append(list(cmd))
        return 0, ""

    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=fake_run)
    assert out == {"ok": True, "committed": False,
                   "reason": "no blueprint files present"}
    assert calls == []


def test_publish_nothing_new_reports_not_committed(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ARCHITECTURE.md").write_text("# A\n", encoding="utf-8")

    def fake_run(cmd, cwd, timeout=180):
        if cmd[:2] == ["git", "status"]:
            return 0, ""  # nothing staged - blueprints already committed
        return 0, ""

    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=fake_run)
    assert out["ok"] is True and out["committed"] is False
    assert "already committed" in out["reason"]


def test_publish_git_failures_return_error_dicts(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ARCHITECTURE.md").write_text("# A\n", encoding="utf-8")

    def make_fake(fail_at):
        def fake_run(cmd, cwd, timeout=180):
            head = cmd[:2]
            if head == ["git", "add"] and fail_at == "add":
                return 1, ""
            if head == ["git", "status"] and fail_at == "status":
                return 1, ""
            if head == ["git", "commit"] and fail_at == "commit":
                return 1, ""
            if head == ["git", "status"]:
                return 0, "A  ARCHITECTURE.md\n"
            return 0, ""
        return fake_run

    for fail_at, frag in (("add", "git add -f failed"),
                          ("status", "git status failed"),
                          ("commit", "git commit failed")):
        out = ac.publish_blueprints_to_branch(str(repo),
                                              run_cmd=make_fake(fail_at))
        assert out["ok"] is False and frag in out["error"]

    def boom(cmd, cwd, timeout=180):
        raise RuntimeError("seam boom")

    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=boom)
    assert out["ok"] is False and "seam boom" in out["error"]
    out = ac.publish_blueprints_to_branch(str(repo), run_cmd=boom)
    assert out["ok"] is False and "seam boom" in out["error"]


# --- T52: the dashboard seam + publish route ----------------------------------


def test_publish_seam_contract(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        dashboard.architect_publish_blueprints("not-a-dict")
    with pytest.raises(ValueError):
        dashboard.architect_publish_blueprints({})
    with pytest.raises(ValueError):
        dashboard.architect_publish_blueprints({"target_path": "  "})
    monkeypatch.setattr(ac, "publish_blueprints_to_branch", None)
    with pytest.raises(RuntimeError):
        dashboard.architect_publish_blueprints({"target_path": str(tmp_path)})


def test_publish_seam_delegates_to_compiler(tmp_path, monkeypatch):
    seen = {}

    def fake_publish(target):
        seen["target"] = target
        return {"ok": True, "committed": False, "reason": "x"}

    monkeypatch.setattr(ac, "publish_blueprints_to_branch", fake_publish)
    out = dashboard.architect_publish_blueprints({"target_path": str(tmp_path)})
    assert out == {"ok": True, "committed": False, "reason": "x"}
    assert seen["target"] == str(tmp_path)


def test_publish_route_400_missing_target(base_url):
    status, body = _request(
        "POST", base_url + "/api/architect/publish-blueprints", {})
    assert status == 400 and body["status"] == 400


def test_publish_route_423_hygiene_blocked(base_url, tmp_path, monkeypatch):
    def blocked(payload):
        raise write_guard.WriteGuardError("hygiene findings: bad.py:1")
    monkeypatch.setattr(dashboard, "architect_publish_blueprints", blocked)
    status, body = _request(
        "POST", base_url + "/api/architect/publish-blueprints",
        {"target_path": str(tmp_path)})
    assert status == 423
    assert body["ok"] is False and body["write_guard_blocked"] is True


def test_publish_route_200_passthrough(base_url, tmp_path, monkeypatch):
    def ok_seam(payload):
        return {"ok": True, "committed": True, "files": ["ARCHITECTURE.md"]}
    monkeypatch.setattr(dashboard, "architect_publish_blueprints", ok_seam)
    status, body = _request(
        "POST", base_url + "/api/architect/publish-blueprints",
        {"target_path": str(tmp_path)})
    assert status == 200
    assert body == {"ok": True, "committed": True, "files": ["ARCHITECTURE.md"]}


def test_publish_route_400_invalid_dir(base_url, tmp_path):
    status, body = _request(
        "POST", base_url + "/api/architect/publish-blueprints",
        {"target_path": str(tmp_path / "missing")})
    assert status == 400 and "target_path" in body["error"]


def test_publish_route_502_general_and_invalid_result(base_url, tmp_path,
                                                       monkeypatch):
    def boom(payload):
        raise RuntimeError("transport blew up")
    monkeypatch.setattr(dashboard, "architect_publish_blueprints", boom)
    status, body = _request(
        "POST", base_url + "/api/architect/publish-blueprints",
        {"target_path": str(tmp_path)})
    assert status == 502 and body["status"] == 502
    monkeypatch.setattr(dashboard, "architect_publish_blueprints",
                        lambda payload: "not-a-dict")
    status, body = _request(
        "POST", base_url + "/api/architect/publish-blueprints",
        {"target_path": str(tmp_path)})
    assert status == 502 and "invalid publish result" in body["error"]


# --- T52: Studio button + i18n wiring -----------------------------------------


def test_publish_button_i18n_and_route_wiring():
    html = dashboard.index_html()
    assert 'id="publish-blueprints-btn"' in html
    assert 'data-i18n="publish_blueprints"' in html
    assert 'onclick="publishBlueprints()"' in html
    assert "function publishBlueprints(" in html
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/architect/publish-blueprints"' in src
    for lang in ("en", "de", "es"):
        assert "publish_blueprints" in dashboard.I18N_CATALOG[lang]


# --- Green control pin: the frozen suites' markers survive --------------------


def test_existing_frozen_pins_survive():
    assert set(dashboard.I18N_CATALOG) == {"en", "de", "es"}
    en = dashboard.I18N_CATALOG["en"]
    for lang in ("de", "es"):
        assert set(dashboard.I18N_CATALOG[lang]) == set(en)
    html = dashboard.index_html()
    assert 'id="compile-btn"' in html
    assert 'id="compile-output"' in html
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/architect/compile"' in src
    assert len(write_guard.GUARDED_DISK_FUNCTIONS) == 5
    assert ("write_guard.py", "guarded_disk_copy") in \
        write_guard.GUARDED_DISK_FUNCTIONS