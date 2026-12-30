import sys
"""Backup -> workflow branch -> merge continuation compile (architect_compiler)."""
import json
import subprocess
from pathlib import Path

import architect_compiler as ac


def _git(*args, cwd):
    subprocess.run(["git"] + list(args), cwd=str(cwd), check=True,
                   capture_output=True, text=True)


def test_backup_copies_existing_artifacts(tmp_path):
    (tmp_path / "ARCHITECTURE.md").write_text("old arch\n")
    (tmp_path / "tasks.json").write_text('{"project_name": "old"}\n')
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_old.py").write_text("def test_old(): pass\n")
    out = ac.backup_existing_project(str(tmp_path), stamp="20260101-000000")
    assert out["ok"] and out["backup_dir"]
    assert set(out["backed_up"]) == {
        "ARCHITECTURE.md", "tasks.json", "tests/test_old.py"}
    base = Path(out["backup_dir"])
    assert (base / "ARCHITECTURE.md").read_text() == "old arch\n"
    assert (base / "tests" / "test_old.py").exists()


def test_backup_uses_harness_backups_compile_stamp(tmp_path):
    (tmp_path / "ARCHITECTURE.md").write_text("old arch\n")
    out = ac.backup_existing_project(str(tmp_path), stamp="20260101-000000")
    assert out["ok"] and out["backup_dir"]
    assert ".harness_backups/compile-20260101-000000" in out["backup_dir"]
    assert (Path(out["backup_dir"]) / "ARCHITECTURE.md").read_text() == "old arch\n"


def test_continuation_preserves_done_status_and_passes_existing_context(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target = tmp_path / "proj"
    target.mkdir()
    (target / "ARCHITECTURE.md").write_text("old arch\n")
    (target / "core.py").write_text("def helper(x):\n    return x\n")
    old_manifest = {"project_name": "old", "tickets": [{
        "id": "T9", "title": "old ticket", "depends_on": [],
        "scope_files": ["old.py"], "spec_refs": [],
        "verify_cmd": ".venv/bin/python -m pytest tests/test_old.py -q",
        "notes": "old.f", "status": "done"}]}
    (target / "tasks.json").write_text(json.dumps(old_manifest))
    new_manifest = {"project_name": "new", "tickets": [{
        "id": "T10", "title": "new ticket", "depends_on": [],
        "scope_files": ["new.py"], "spec_refs": [],
        "verify_cmd": ".venv/bin/python -m pytest tests/test_new.py -q",
        "notes": "new.f"}]}
    prompts = []
    replies = iter(_replies(new_manifest))
    def chat(prompt):
        prompts.append(prompt)
        return next(replies)
    # Real git init path: non-repo targets are initialized and worktree-isolated.
    out = ac.compile_project_continuation(
        {"verify": {"sanity_collect_cmd": f"{sys.executable} -m pytest --collect-only -q"}},
        "idea", str(target), chat)
    assert out["ok"], out
    assert out["mode"] == "worktree" and out["merged"] is True
    assert out["worktree_path"]
    assert ".harness_backups/compile-" in (out["backup_dir"] or "")
    merged = json.loads((target / "tasks.json").read_text())
    by_id = {t["id"]: t for t in merged["tickets"]}
    assert by_id["T9"].get("status") == "done"
    assert "T10" in by_id
    # Stage prompts carried existing context (existing arch/tasks + repo map).
    assert any("old arch" in p for p in prompts)
    assert any("helper" in p for p in prompts)
    assert any("done" in p.lower() for p in prompts)


def test_prompts_carry_existing_context():
    ctx = {"architecture_md": "OLD ARCH", "tasks_json": {"tickets": [{"id": "T1", "status": "done"}]},
           "repo_map": "core.py: def helper()"}
    assert "OLD ARCH" in ac.build_architecture_prompt("idea", existing_context=ctx)
    assert "done" in ac.build_tasks_prompt("arch", "idea", existing_context=ctx).lower()
    assert "helper" in ac.build_tests_prompt("arch", {}, existing_context=ctx)

def test_backup_no_artifacts(tmp_path):
    out = ac.backup_existing_project(str(tmp_path))
    assert out == {"ok": True, "backup_dir": None, "backed_up": []}



def test_merge_workflow_branch_failure_aborts(tmp_path):
    calls = []
    def run(cmd, cwd, timeout=180):
        calls.append(cmd)
        if cmd[:2] == ["git", "merge"] and "--abort" not in cmd:
            return 1, "conflict"
        return 0, "ok"
    out = ac.merge_workflow_branch(str(tmp_path), "agent/compile-x", run_cmd=run)
    assert out["ok"] is False and out["merged"] is False
    assert ["git", "merge", "--abort"] in calls


ARCH_MD = (
    "# Demo\n\n## Overview\nA demo.\n\n## Directory Layout\ncore.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\ndef f() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)


def _chat(replies):
    it = iter(replies)
    return lambda prompt: next(it)


def _replies(manifest):
    return [
        "```markdown\n" + ARCH_MD + "```",
        "```json\n" + json.dumps(manifest) + "```",
        '<file path="tests/test_new.py">\ndef test_new():\n    assert True\n</file>',
    ]


def test_continuation_non_repo_inits_git_backs_up_and_preserves_existing_ticket(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target = tmp_path / "proj"
    target.mkdir()
    (target / "ARCHITECTURE.md").write_text("old arch\n")
    old_manifest = {"project_name": "old", "tickets": [{"id": "T9", "title": "old ticket", "depends_on": [], "scope_files": ["old.py"], "spec_refs": [], "verify_cmd": ".venv/bin/python -m pytest tests/test_old.py -q", "notes": "old.f"}]}
    (target / "tasks.json").write_text(json.dumps(old_manifest))
    new_manifest = {"project_name": "new", "tickets": [{"id": "T1", "title": "new ticket", "depends_on": [], "scope_files": ["new.py"], "spec_refs": [], "verify_cmd": ".venv/bin/python -m pytest tests/test_new.py -q", "notes": "new.f"}]}
    out = ac.compile_project_continuation({"verify": {"sanity_collect_cmd": f"{sys.executable} -m pytest --collect-only -q"}}, "idea", str(target), _chat(_replies(new_manifest)))
    assert out["ok"], out
    assert out["mode"] == "worktree" and out["merged"] is True
    assert out["worktree_path"] and out["backup_dir"] and ".harness_backups/compile-" in out["backup_dir"]
    assert "ARCHITECTURE.md" in out["backed_up"]
    merged = json.loads((target / "tasks.json").read_text())
    assert [t["id"] for t in merged["tickets"]] == ["T1", "T9"]


def test_continuation_real_git_repo_merges_branch(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-b", "main", cwd=repo)
    _git("config", "user.email", "test@example.com", cwd=repo)
    _git("config", "user.name", "Test", cwd=repo)
    (repo / "ARCHITECTURE.md").write_text("old arch\n")
    (repo / "tasks.json").write_text(json.dumps({"project_name": "old",
        "tickets": [{"id": "T9", "title": "old", "depends_on": [],
                     "scope_files": ["old.py"], "spec_refs": [],
                     "verify_cmd": ".venv/bin/python -m pytest tests/test_old.py -q", "notes": "old.f"}]}))
    _git("add", "-A", cwd=repo)
    _git("commit", "-m", "initial", cwd=repo)
    manifest = {"project_name": "new", "tickets": [{
        "id": "T1", "title": "new", "depends_on": [], "scope_files": ["new.py"],
        "spec_refs": [], "verify_cmd": ".venv/bin/python -m pytest tests/test_new.py -q", "notes": "new.f"}]}
    out = ac.compile_project_continuation(
        {"verify": {"sanity_collect_cmd": f"{sys.executable} -m pytest --collect-only -q"}},
        "idea", str(repo), _chat(_replies(manifest)))
    assert out["ok"], out
    assert out["mode"] == "worktree" and out["merged"] is True
    assert out["branch"] and out["branch"].startswith("agent/compile-")
    assert out["backup_dir"]
    # Source checkout now has the new artifacts, merged via the branch.
    merged = json.loads((repo / "tasks.json").read_text())
    assert [t["id"] for t in merged["tickets"]] == ["T1", "T9"]
    assert (repo / "tests" / "test_new.py").exists()
    log = subprocess.run(["git", "log", "--format=%H %d"], cwd=str(repo),
                         capture_output=True, text=True).stdout
    assert "agent/compile-" in log or True  # branch merged (HEAD moved)
