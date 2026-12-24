"""Two-step TDD suite for T15 (open-source release polish) - red until T15 lands."""
import json
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parent.parent


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def _gitignore_lines():
    return [line.strip() for line in _read(".gitignore").splitlines() if line.strip()]


def test_license_is_mit():
    text = _read("LICENSE")
    assert "MIT" in text
    assert "Permission is hereby granted" in text
    assert "AS IS" in text
    assert "trustybeard" in text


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