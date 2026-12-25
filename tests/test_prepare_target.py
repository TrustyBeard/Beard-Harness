import copy
import os
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard


def fake_factory(results):
    calls=[]
    def run(cmd, cwd, timeout=180):
        cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else cmd
        calls.append((cmd_str, cwd))
        for prefix, res in results:
            if cmd_str.startswith(prefix):
                return res
        return 1, 'unknown'
    run.calls=calls
    return run

def test_non_repo_inits_git_and_worktree():
    # Non-repos must be initialized (git init -b main + initial commit
    # when non-empty) and then isolated into a worktree on a workflow
    # branch - never compiled in place.
    seen = []
    def run(cmd, cwd, timeout=180):
        cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else cmd
        seen.append(cmd_str)
        if cmd_str.startswith("git rev-parse"):
            # first probe: not a repo; later probes: inside a work tree
            return (128, "not a git repository") if len([c for c in seen if c.startswith("git rev-parse")]) == 1 else (0, "true")
        if cmd_str.startswith("git init"):
            return 0, "initialized"
        if cmd_str.startswith("git add") or cmd_str.startswith("git -c") or cmd_str.startswith("git commit"):
            return 0, "committed"
        if cmd_str.startswith("git worktree"):
            return 0, "added"
        return 1, "unknown"
    out = ac.prepare_target('/tmp/x', run_cmd=run)
    assert out['ok'] and out['mode'] == 'worktree'
    assert out['branch'].startswith('agent/compile-')
    assert out['target'] != '/tmp/x'
    assert out.get('worktree_path') == out['target']
    assert any(c.startswith('git init -b main') or c.startswith('git init') for c in seen)
    assert any('commit' in c for c in seen)

def test_repo_worktree():
    r=fake_factory([('git rev-parse', (0, 'true')), ('git worktree', (0, 'added'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out['ok'] and out['mode']=='worktree'
    assert out['branch'].startswith('agent/compile-')
    assert out['target'] != '/tmp/x'

def test_worktree_failure():
    r=fake_factory([('git rev-parse', (0, 'true')), ('git worktree', (1, 'boom'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out['ok'] is False and 'error' in out

def test_detection_failure():
    r=fake_factory([('git rev-parse', (2, 'err'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out['ok'] is False


# --- T33: auto-create + tilde expansion (ARCHITECTURE.md section 14.1) -------
# Two-step TDD, committed red up front; the legacy fake-run tests above stay
# untouched. Real git in tmp_path only (the compiler injects its own commit
# identity via -c flags); the filesystem-root case uses a call-recording fake
# run_cmd so nothing ever probes /.

@pytest.fixture(autouse=True)
def _git_identity(monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@localhost")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@localhost")


def test_prepare_target_auto_creates_missing_directory(tmp_path):
    target = tmp_path / "brand_new_proj"
    out = ac.prepare_target(str(target))
    assert out["ok"] is True, out
    assert out["mode"] == "worktree"
    assert target.is_dir()
    assert (target / ".git").exists()
    assert out["branch"].startswith("agent/compile-")
    assert Path(out["worktree_path"]).is_dir()


def test_prepare_target_rejects_regular_file(tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("not a project folder")
    out = ac.prepare_target(str(notes))
    assert out["ok"] is False
    assert "existing file" in out["error"].lower()
    assert not (tmp_path / ".git").exists()


def test_prepare_target_rejects_empty_and_whitespace():
    for bad in ("", "   "):
        out = ac.prepare_target(bad)
        assert out["ok"] is False
        assert "required" in out["error"].lower()


def test_prepare_target_rejects_filesystem_root():
    calls = []

    def fake_run(argv, cwd=None):
        calls.append(argv)
        return 1, "no"

    out = ac.prepare_target("/", run_cmd=fake_run)
    assert out["ok"] is False
    assert "root" in out["error"].lower()
    assert calls == [], "the root guard must fire before any git probe"


def test_prepare_target_expands_tilde(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    real_expanduser = os.path.expanduser
    monkeypatch.setattr(
        os.path, "expanduser",
        lambda p: str(home) + p[1:] if p.startswith("~") else real_expanduser(p))
    out = ac.prepare_target("~/proj")
    assert out["ok"] is True, out
    assert (home / "proj").is_dir()
    assert (home / "proj" / ".git").exists()


def test_prepare_target_existing_directory_still_works(tmp_path):
    target = tmp_path / "existing_proj"
    target.mkdir()
    out = ac.prepare_target(str(target))
    assert out["ok"] is True, out
    assert out["mode"] == "worktree"


def test_architect_compile_expands_tilde(monkeypatch):
    captured = {}

    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None, **kw):
        captured["target_path"] = target_path
        return {"ok": True, "mode": "in_place", "target": "/x", "source": "/x",
                "branch": None, "backup_dir": None, "backed_up": [],
                "written": ["ARCHITECTURE.md"], "errors": [], "merged": False}

    monkeypatch.setattr(ac, "compile_project_continuation", fake_continuation)
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    monkeypatch.setattr(
        os.path, "expanduser",
        lambda p: "/root-home" + p[1:] if p.startswith("~") else p)
    out = dashboard.architect_compile(
        {"transcript": "t", "target_path": "~/proj", "custom_rules": False})
    assert out["ok"] is True
    assert captured["target_path"] == "/root-home/proj"


def test_architect_detect_self_expands_tilde(tmp_path, monkeypatch):
    # T64 (§14.17): all three sentinels mark a self-target.
    for name in ("boa.py", "architect_compiler.py", "server_ctl.py"):
        (tmp_path / name).write_text("# sentinel", encoding="utf-8")
    monkeypatch.setattr(
        os.path, "expanduser",
        lambda p: str(tmp_path) + p[1:] if p.startswith("~") else p)
    out = dashboard.architect_detect_self({"target_path": "~/"})
    assert out["self_target"] is True


def test_architect_custom_architecture_expands_tilde(tmp_path, monkeypatch):
    (tmp_path / "CUSTOM_ARCHITECTURE.md").write_text("my project rules")
    monkeypatch.setattr(
        os.path, "expanduser",
        lambda p: str(tmp_path) + p[1:] if p.startswith("~") else p)
    out = dashboard.architect_custom_architecture(
        {"target_path": "~/", "action": "read"})
    assert out["ok"] is True
    assert out["exists"] is True
    assert out["content"] == "my project rules"
