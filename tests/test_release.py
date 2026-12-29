"""Two-step TDD suite for T15 (open-source release polish) - red until T15 lands."""
import json
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parent.parent


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def _gitignore_lines():
    return [line.strip() for line in _read(".gitignore").splitlines() if line.strip()]


def test_license_is_apache_2():
    """T97: the deliberate MIT -> Apache-2.0 license-migration pin."""
    text = _read("LICENSE")
    assert "Apache License" in text
    assert "Version 2.0, January 2004" in text
    assert "Marcus Eley" in text
    assert "TrustyBeard" in text
    assert "MIT License" not in text
    assert "Permission is hereby granted" not in text


def test_gitignore_has_runtime_artifacts():
    lines = _gitignore_lines()
    for entry in ("harness_config.json", ".harness_state.json",
                  ".harness_attempts/", "MORNING_REPORT.md",
                  # T44: runtime artifacts written into a project root
                  "projects_queue.json", ".harness_runtime.json",
                  ".harness_merge_state.json", ".harness_backups/",
                  ".worktrees/", "*.log"):
        assert entry in lines, entry


def test_gitignore_keeps_bootstrap_entries():
    lines = _gitignore_lines()
    for entry in (".venv/", ".pytest_cache/", "__pycache__/", "*.tmp"):
        assert entry in lines, entry


def test_example_config_parses():
    data = json.loads(_read("harness_config.example.json"))
    assert isinstance(data, dict) and data


def test_example_config_loads_via_loader():
    cfg = config.load_config(str(ROOT / "harness_config.example.json"))
    for role in ("implementer", "planner_and_triage", "deep_audit"):
        assert role in cfg["roles"]
    assert cfg["dashboard"]["port"] == 8090
    assert cfg["escalation"]["temperatures"] == [0.7, 0.95]  # v3.1 §11.2 safer default


def test_contributing_keywords():
    text = _read("CONTRIBUTING.md").lower()
    for keyword in ("pytest", "stdlib", "tdd", "two-step", "harness_config.example.json"):
        assert keyword in text, keyword


def test_sample_report_structure():
    text = _read("examples/sample_morning_report.md")
    assert text.startswith("# Morning Report")
    for marker in ("Completed", "Blocked", "Skipped", "SYSTEMIC", "git merge --squash"):
        assert marker in text, marker


def test_sample_report_has_no_user_paths():
    text = _read("examples/sample_morning_report.md")
    assert "/home/" not in text
    assert "~/" not in text


# --- T45 (red): repo-hygiene scan rule coverage ------------------------------


def test_runtime_artifact_constants_are_gitignored():
    """T45: every top-level *_FILE/*_DIR/*_ROOT runtime constant names a
    path that .gitignore keeps out of commits (pure AST + text scan - the
    no-subprocess rule of this file holds)."""
    import ast
    import re

    modules = ("config.py", "boa.py", "repo_map.py", "server_ctl.py",
               "harness.py", "queue_runner.py", "dashboard.py",
               "architect_compiler.py", "write_guard.py", "visual_qa.py")
    name_re = re.compile(r"^[A-Z][A-Z0-9_]*_(FILE|DIR|ROOT)$")
    found = {}
    for name in modules:
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not (isinstance(target, ast.Name)
                    and name_re.match(target.id)):
                continue
            if (isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                found[target.id] = node.value.value
    assert len(found) >= 10, "the runtime-constants scan must not be vacuous"
    ignored = {line.rstrip("/") for line in _gitignore_lines() if line}
    for const, value in sorted(found.items()):
        assert value.rstrip("/") in ignored, (
            "%s = %r is not gitignored" % (const, value))


def test_docs_cover_repo_hygiene():
    """T45: all three rule layers document the repo-hygiene scan."""
    base = _read("BASE_ARCHITECTURE.md")
    harness = _read("HARNESS_ARCHITECTURE.md")
    arch = _read("ARCHITECTURE.md")
    assert "## 5." in base and "hygiene" in base.lower()
    assert "## 8." in harness and "hygiene" in harness.lower()
    assert "### 15.4" in arch and "check_repo_hygiene" in arch