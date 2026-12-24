"""Two-step TDD suite for ticket T29 (ARCHITECTURE.md §12.4).

Committed red up front; stays red until dashboard.py lands POST
/api/merge + POST /api/merge/rollback, the merge/rollback/find seams,
the build_state merge fields, and the Monitor merge card.

Real-git behavior tests follow the tests/test_invariants.py pattern:
hermetic git identity via env, a recording spy over real subprocess git
calls, tmp_path fixtures only. HTTP probes are loopback-only
(127.0.0.1:0). No sleeps.
"""
import copy
import json
import os
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

import config
import dashboard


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


def _git(cwd, *args):
    proc = subprocess.run(["git"] + list(args), cwd=str(cwd),
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _head(cwd):
    return _git(cwd, "rev-parse", "HEAD")


def _make_repo(tmp_path, name="proj", agent_branch="agent/compile-demo",
               feature_file="feature.py"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("base readme\n", encoding="utf-8")
    (repo / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    (repo / "tasks.json").write_text("[]\n", encoding="utf-8")
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_x.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    if agent_branch:
        _git(repo, "checkout", "-b", agent_branch)
        (repo / feature_file).write_text("FEATURE = True\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "agent build")
        _git(repo, "checkout", "main")
    return repo


def _spy_run(calls):
    def spy(cmd, cwd, timeout=180):
        calls.append([str(c) for c in cmd])
        proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                              capture_output=True, text=True, timeout=timeout)
        out = proc.stdout or ""
        if proc.returncode != 0 and proc.stderr:
            out = (out + "\n" + proc.stderr).strip()
        return proc.returncode, out
    return spy


def _merge(repo, tmp_path, calls=None, **extra):
    payload = {"project_path": str(repo)}
    payload.update(extra)
    return dashboard.merge_completed_build(
        payload, run_cmd=_spy_run(calls if calls is not None else []),
        root=str(tmp_path))
# --- merge seam ------------------------------------------------------------

def test_merge_happy_path_real_git(tmp_path):
    repo = _make_repo(tmp_path)
    pre = _head(repo)
    calls = []
    result = _merge(repo, tmp_path, calls, test_cmd="true")
    assert result["ok"] is True
    assert result["merged"] is True
    assert result["branch"] == "agent/compile-demo"
    assert result["pre_merge_head"] == pre
    assert result["gate"] == "passed"
    assert (repo / "feature.py").is_file()
    backups = list((repo / ".harness_backups").glob("merge-*"))
    assert len(backups) == 1
    assert (backups[0] / "ARCHITECTURE.md").is_file()
    assert (backups[0] / "tasks.json").is_file()
    assert (backups[0] / "tests" / "test_x.py").is_file()
    state = json.loads(
        (tmp_path / dashboard.MERGE_STATE_FILE).read_text(encoding="utf-8"))
    entry = state["merges"][-1]
    assert entry["branch"] == "agent/compile-demo"
    assert entry["pre_merge_head"] == pre
    assert entry["merge_head"] == _head(repo)
    assert entry["rolled_back"] is False
    assert any(c[:3] == ["git", "merge", "--no-ff"] for c in calls)
    assert any(c[:3] == ["git", "worktree", "add"] for c in calls)
    assert any(c[:3] == ["git", "worktree", "remove"] for c in calls)


def test_merge_refuses_dirty_tree(tmp_path):
    repo = _make_repo(tmp_path)
    pre = _head(repo)
    (repo / "README.md").write_text("changed but not committed\n",
                                    encoding="utf-8")
    result = _merge(repo, tmp_path)
    assert result["ok"] is False
    assert "unsaved" in result["error"].lower()
    assert _head(repo) == pre
    assert not (repo / "feature.py").exists()


def test_merge_refuses_non_repo(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    result = dashboard.merge_completed_build(
        {"project_path": str(plain)}, run_cmd=_spy_run([]),
        root=str(tmp_path))
    assert result["ok"] is False
    assert "not a git project" in result["error"].lower()


def test_merge_refuses_missing_path(tmp_path):
    result = dashboard.merge_completed_build(
        {"project_path": str(tmp_path / "nope")}, run_cmd=_spy_run([]),
        root=str(tmp_path))
    assert result["ok"] is False
    assert "does not exist" in result["error"].lower()


def test_merge_blank_project_path(tmp_path):
    result = dashboard.merge_completed_build(
        {"project_path": "  "}, run_cmd=_spy_run([]), root=str(tmp_path))
    assert result["ok"] is False


def test_merge_no_agent_branch(tmp_path):
    repo = _make_repo(tmp_path, agent_branch=None)
    pre = _head(repo)
    result = _merge(repo, tmp_path)
    assert result["ok"] is False
    assert "finished build" in result["error"].lower()
    assert _head(repo) == pre


def test_merge_blocks_when_gate_fails(tmp_path):
    repo = _make_repo(tmp_path)
    pre = _head(repo)
    result = _merge(repo, tmp_path, test_cmd="false")
    assert result["ok"] is False
    assert "not passing" in result["error"].lower()
    assert _head(repo) == pre
    assert not (repo / "feature.py").exists()


def test_merge_explicit_branch_payload(tmp_path):
    repo = _make_repo(tmp_path)
    result = _merge(repo, tmp_path, branch="agent/compile-demo")
    assert result["ok"] is True
    assert result["branch"] == "agent/compile-demo"
    assert (repo / "feature.py").is_file()


def test_merge_conflict_aborts_and_leaves_project_untouched(tmp_path):
    repo = tmp_path / "conflict"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("version one\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "agent/compile-conflict")
    (repo / "README.md").write_text("version agent\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "agent edit")
    _git(repo, "checkout", "main")
    (repo / "README.md").write_text("version main\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "main edit")
    pre = _head(repo)
    calls = []
    result = _merge(repo, tmp_path, calls)
    assert result["ok"] is False
    assert "cleanly" in result["error"].lower()
    assert (repo / "README.md").read_text(encoding="utf-8") == "version main\n"
    assert _head(repo) == pre
    assert any(c[:3] == ["git", "merge", "--abort"] for c in calls)
# --- rollback seam -----------------------------------------------------------

def test_rollback_restores_pre_merge_state(tmp_path):
    repo = _make_repo(tmp_path)
    pre = _head(repo)
    assert _merge(repo, tmp_path)["ok"] is True
    assert (repo / "feature.py").is_file()
    result = dashboard.rollback_last_merge(root=str(tmp_path),
                                           run_cmd=_spy_run([]))
    assert result["ok"] is True
    assert result["rolled_back"] is True
    assert result["restored_to"] == pre
    assert _head(repo) == pre
    assert not (repo / "feature.py").exists()
    state = json.loads(
        (tmp_path / dashboard.MERGE_STATE_FILE).read_text(encoding="utf-8"))
    assert state["merges"][-1]["rolled_back"] is True


def test_rollback_without_merge(tmp_path):
    result = dashboard.rollback_last_merge(root=str(tmp_path),
                                           run_cmd=_spy_run([]))
    assert result["ok"] is False
    assert "no merge to undo" in result["error"].lower()


def test_rollback_twice_fails(tmp_path):
    repo = _make_repo(tmp_path)
    assert _merge(repo, tmp_path)["ok"] is True
    assert dashboard.rollback_last_merge(root=str(tmp_path),
                                         run_cmd=_spy_run([]))["ok"] is True
    second = dashboard.rollback_last_merge(root=str(tmp_path),
                                           run_cmd=_spy_run([]))
    assert second["ok"] is False
    assert "no merge to undo" in second["error"].lower()


def test_rollback_refuses_when_head_moved(tmp_path):
    repo = _make_repo(tmp_path)
    assert _merge(repo, tmp_path)["ok"] is True
    _git(repo, "commit", "--allow-empty", "-m", "later work")
    later = _head(repo)
    result = dashboard.rollback_last_merge(root=str(tmp_path),
                                           run_cmd=_spy_run([]))
    assert result["ok"] is False
    assert "after that merge" in result["error"].lower()
    assert _head(repo) == later


def test_rollback_refuses_dirty_tree(tmp_path):
    repo = _make_repo(tmp_path)
    assert _merge(repo, tmp_path)["ok"] is True
    (repo / "README.md").write_text("changed but not committed\n",
                                    encoding="utf-8")
    result = dashboard.rollback_last_merge(root=str(tmp_path),
                                           run_cmd=_spy_run([]))
    assert result["ok"] is False
    assert "unsaved" in result["error"].lower()


# --- find_merge_ready_projects + build_state fields --------------------------

def test_find_merge_ready_projects(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path, name="queued")
    plain = tmp_path / "plain-not-git"
    plain.mkdir()
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    queue = [
        {"name": "queued", "path": str(repo), "description": "demo"},
        {"name": "missing", "path": str(tmp_path / "nope"),
         "description": "gone"},
        {"name": "plain", "path": str(plain), "description": "not git"},
    ]
    (tmp_path / "projects_queue.json").write_text(
        json.dumps(queue), encoding="utf-8")
    ready = dashboard.find_merge_ready_projects(
        root=str(tmp_path), run_cmd=_spy_run([]))
    assert ready == [{"name": "queued", "path": str(repo),
                      "branch": "agent/compile-demo"}]


def test_build_state_embeds_merge_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    state_file = str(tmp_path / ".harness_state.json")
    data = dashboard.build_state(cfg={}, root=str(tmp_path),
                                 state_file=state_file, gpu_runner=None)
    assert data["merge_ready"] == []
    assert data["last_merge"] is None
    repo = _make_repo(tmp_path, name="queued2")
    queue = [{"name": "queued2", "path": str(repo), "description": "demo"}]
    (tmp_path / "projects_queue.json").write_text(
        json.dumps(queue), encoding="utf-8")
    data = dashboard.build_state(cfg={}, root=str(tmp_path),
                                 state_file=state_file, gpu_runner=None)
    assert [m["name"] for m in data["merge_ready"]] == ["queued2"]
    assert data["merge_ready"][0]["branch"] == "agent/compile-demo"
    assert _merge(repo, tmp_path)["ok"] is True
    data = dashboard.build_state(cfg={}, root=str(tmp_path),
                                 state_file=state_file, gpu_runner=None)
    assert data["last_merge"] is not None
    assert data["last_merge"]["branch"] == "agent/compile-demo"
# --- routes (loopback) -------------------------------------------------------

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
        body = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"error": body}


def test_merge_route_validates_payload(base_url):
    status, body = _request("POST", base_url + "/api/merge", {})
    assert status == 400
    assert "project_path" in str(body.get("error", ""))
    status, _body = _request("POST", base_url + "/api/merge",
                             {"project_path": 5})
    assert status == 400


def test_merge_route_runs_seam(base_url, tmp_path):
    repo = _make_repo(tmp_path, name="proj-route")
    status, body = _request("POST", base_url + "/api/merge",
                            {"project_path": str(repo)})
    assert status == 200
    assert body["ok"] is True
    assert (repo / "feature.py").is_file()


def test_merge_route_502_on_seam_error(base_url, tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(dashboard, "merge_completed_build", boom,
                        raising=False)
    status, body = _request("POST", base_url + "/api/merge",
                            {"project_path": str(tmp_path)})
    assert status == 502
    assert "boom" in str(body.get("error", ""))


def test_rollback_route(base_url):
    status, body = _request("POST", base_url + "/api/merge/rollback", {})
    assert status == 200
    assert body["ok"] is False
    assert "no merge to undo" in str(body.get("error", "")).lower()


def test_merge_routes_reject_get(base_url):
    for path in ("/api/merge", "/api/merge/rollback"):
        status, _body = _request("GET", base_url + path)
        assert status == 405


# --- static HTML markers ------------------------------------------------------

def test_merge_html_markers():
    low = dashboard.index_html().lower()
    for marker in ("merge finished build into project", "undo last merge",
                   "finished builds", "/api/merge", "/api/merge/rollback",
                   "merge the finished build into your project?"):
        assert marker in low, "missing merge marker: %r" % marker


# --- T45 (red): repo-hygiene merge gate + /api/hygiene route (ARCH §15.4) ----
# The planted violation below is built at runtime from safe fragments, so this
# file never carries a raw machine-fact literal itself.

_T45_LEAK_BODY = "a1B2c3D4e5F6g7H8i9J0"


def test_merge_blocks_on_raw_hygiene_violation(tmp_path):
    import write_guard

    repo = _make_repo(tmp_path)
    token = "sk-" + _T45_LEAK_BODY
    (repo / "leak.py").write_text("KEY = \"%s\"\n" % token, encoding="utf-8")
    with pytest.raises(write_guard.WriteGuardError) as excinfo:
        _merge(repo, tmp_path, [], test_cmd="true")
    message = str(excinfo.value)
    assert "hygiene" in message.lower()
    assert token not in message, "the raw token must never leak into the error"
    assert "sk-a1***" in message, "the masked finding must be surfaced"


def test_hygiene_route_and_merge_card_wired(base_url):
    status, body = _request("GET", base_url + "/api/hygiene")
    assert status == 200
    assert body["ok"] is True
    assert body["count"] == 0
    assert body["findings"] == []
    html = dashboard.index_html()
    assert 'id="hygiene-output"' in html
    assert "function checkRepoHygiene(" in html