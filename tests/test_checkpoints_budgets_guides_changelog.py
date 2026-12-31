"""T88 red suite: pre-run git checkpoints, per-ticket runaway budgets,
the living root USER_GUIDE.md, and the auto-maintained CHANGELOG.md
(ARCHITECTURE.md §38, HARNESS_ARCHITECTURE.md §47, BASE_ARCHITECTURE.md §21).

Two-Step TDD: committed red before harness.create_prerun_checkpoint /
restore_prerun_checkpoint / append_changelog_entry / _ticket_budget_hit,
the config budget keys, the dashboard restore route + button + i18n, the
question-gated USER_GUIDE context seam, and the compiler's living-document
prompt rules land.

Real-git-in-tmp fixtures (test_incremental_checkpoints pattern) for the
checkpoint assertions; scripted pytest seams so no model server is ever
touched; zero network, zero sleeps.
"""
import copy
import json
import re
import subprocess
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
SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)

BUDGET_MINUTES_LINE = ("Ticket T9 exceeded its 15-minute budget "
                       "\u2014 marking blocked and advancing to next ticket")
BUDGET_TOKENS_LINE = ("Ticket T9 exceeded its 100-token budget "
                      "\u2014 marking blocked and advancing to next ticket")
CHECKPOINT_I18N_KEYS = ("restore_checkpoint_btn",
                        "restore_checkpoint_confirm_text",
                        "yes_restore_checkpoint")


def _git(cwd, *args):
    proc = subprocess.run(["git"] + list(args), cwd=str(cwd),
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _repo(tmp_path, name="proj"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo

# --------------------------------------------------------------------------
# A. create_prerun_checkpoint: tagging the pre-run state
# --------------------------------------------------------------------------

def test_create_checkpoint_tags_head_with_timestamp(tmp_path):
    repo = _repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    tag = harness.create_prerun_checkpoint(repo)
    assert re.match(r"^backup/pre-run-\d{8}-\d{6}$", tag), tag
    assert tag in _git(repo, "tag", "--list").splitlines()
    assert _git(repo, "rev-parse", tag) == sha


def test_create_checkpoint_injectable_timestamp_and_prefix(tmp_path):
    repo = _repo(tmp_path)
    tag = harness.create_prerun_checkpoint(
        repo, tag_prefix="backup/x", timestamp="20261227-010203")
    assert tag == "backup/x-20261227-010203"
    assert tag in _git(repo, "tag", "--list")


def test_create_checkpoint_dirty_refusal_and_confirm(tmp_path):
    repo = _repo(tmp_path)
    (repo / "wip.txt").write_text("half-done\n", encoding="utf-8")
    assert harness.create_prerun_checkpoint(repo) == ""
    assert harness.create_prerun_checkpoint(repo, confirm_dirty=True) != ""
    assert _git(repo, "tag", "--list")


def test_create_checkpoint_missing_dir_and_not_a_repo(tmp_path):
    assert harness.create_prerun_checkpoint(tmp_path / "nope") == ""
    plain = tmp_path / "plain"
    plain.mkdir()
    assert harness.create_prerun_checkpoint(plain) == ""


def test_create_checkpoint_empty_repo_never_raises(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    assert harness.create_prerun_checkpoint(repo) == ""


def test_create_checkpoint_git_failure_never_raises(tmp_path, monkeypatch):
    repo = _repo(tmp_path)

    def boom(*a, **kw):
        raise RuntimeError("git down")

    monkeypatch.setattr(harness.subprocess, "run", boom)
    assert harness.create_prerun_checkpoint(repo) == ""


# --------------------------------------------------------------------------
# B. restore_prerun_checkpoint: the one-click rollback
# --------------------------------------------------------------------------

def test_restore_resets_to_tag_behind_a_safety_tag(tmp_path):
    repo = _repo(tmp_path)
    (repo / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "value one")
    tag = harness.create_prerun_checkpoint(repo, timestamp="20260101-000000")
    assert tag
    (repo / "core.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "value two")
    result = harness.restore_prerun_checkpoint(repo, tag)
    assert result["ok"] is True
    assert result["restored_to"] == tag
    assert (repo / "core.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    tags = _git(repo, "tag", "--list").splitlines()
    assert any(t.startswith("backup/pre-restore-") for t in tags)


def test_restore_missing_and_empty_tag_never_raise(tmp_path):
    repo = _repo(tmp_path)
    assert harness.restore_prerun_checkpoint(repo, "")["ok"] is False
    missing = harness.restore_prerun_checkpoint(repo, "backup/pre-run-nope")
    assert missing["ok"] is False
    assert "does not exist" in missing["error"]
    assert _git(repo, "log", "--format=%s") == "initial"


def test_restore_dirty_refusal_and_confirm(tmp_path):
    repo = _repo(tmp_path)
    tag = harness.create_prerun_checkpoint(repo, timestamp="20260101-000001")
    (repo / "wip.txt").write_text("wip\n", encoding="utf-8")
    refused = harness.restore_prerun_checkpoint(repo, tag)
    assert refused["ok"] is False
    assert "uncommitted" in refused["error"]
    done = harness.restore_prerun_checkpoint(repo, tag, confirm_dirty=True)
    assert done["ok"] is True


def test_restore_not_a_repo_and_missing_dir_never_raise(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    bad = harness.restore_prerun_checkpoint(plain, "backup/pre-run-x")
    assert bad["ok"] is False
    bad2 = harness.restore_prerun_checkpoint(tmp_path / "nope", "t")
    assert bad2["ok"] is False


def test_restore_reset_failure_and_never_pushes(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    tag = harness.create_prerun_checkpoint(repo, timestamp="20260101-000002")
    real_run = subprocess.run
    calls = []

    class Proc:
        returncode = 1
        stdout = ""
        stderr = ""

    def flaky(cmd, *a, **kw):
        calls.append(cmd)
        if isinstance(cmd, list) and "reset" in cmd:
            return Proc()
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(harness.subprocess, "run", flaky)
    result = harness.restore_prerun_checkpoint(repo, tag)
    assert result["ok"] is False
    assert "reset failed" in result["error"]
    assert not any("push" in str(c) for c in calls)


def test_restore_exception_path_never_raises(tmp_path, monkeypatch):
    repo = _repo(tmp_path)

    def boom(*a, **kw):
        raise RuntimeError("git down")

    monkeypatch.setattr(harness.subprocess, "run", boom)
    result = harness.restore_prerun_checkpoint(repo, "backup/pre-run-x")
    assert result["ok"] is False
    assert result["error"]

# --------------------------------------------------------------------------
# C. run_overnight_pass: the pre-run checkpoint hook + changelog landing
# --------------------------------------------------------------------------

def _cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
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


def _hybrid_run(scripted_verify):
    """harness.run_cmd seam: scripted pytest; REAL git in the real tmp repo."""
    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        if shell and "pytest" in str(cmd):
            return scripted_verify(str(cmd))
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                                  capture_output=True, text=True,
                                  timeout=timeout)
            out = (proc.stdout or "") + (proc.stderr or "")
            return proc.returncode, out.strip()
        return harness._REAL_RUN_CMD(cmd, cwd=cwd, shell=shell,
                                     timeout=timeout, env=env)
    return fake_run


def _make_pass_repo(tmp_path, dirty=False):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    (repo / "t1.py").write_text("READY = 0\n", encoding="utf-8")
    tickets = [{"id": "T1", "title": "first ticket", "status": "pending",
                "depends_on": [], "scope_files": ["t1.py"],
                "spec_refs": ["ARCHITECTURE.md §3"],
                "verify_cmd": ".venv/bin/python -m pytest tests/test_t1.py -q",
                "notes": "run_t1 helper"}]
    manifest = {"project": "demo", "description": "d", "tickets": tickets}
    (repo / "tasks.json").write_text(json.dumps(manifest, indent=2),
                                     encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    if dirty:
        (repo / "wip.txt").write_text("wip\n", encoding="utf-8")
    return repo, manifest


def _pass_seams(monkeypatch, repo, always_fail=False):
    """Wire the scripted verify/chat/server seams for a driven pass."""
    def scripted_verify(cmd):
        if always_fail:
            return 1, "1 failed in 0.01s\n"
        if "test_t1.py" in cmd:
            body = ((repo / "t1.py").read_text(encoding="utf-8")
                    if (repo / "t1.py").exists() else "")
            if "def run_t1(" in body:
                return 0, "1 passed in 0.01s\n"
            return 1, "1 failed in 0.01s\n"
        return 1, "1 failed in 0.01s\n"

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Decompose it into" in text:
            return "no decomposition available"
        if "LESSONS.md lesson" in text:
            return "keep the scope minimal"
        if "t1.py" in text:
            return ('<file path="t1.py">\n'
                    "def run_t1():\n"
                    "    return 42\n"
                    "</file>")
        return "I cannot implement t1.py."

    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    monkeypatch.setattr(harness, "run_cmd", _hybrid_run(scripted_verify))

def test_overnight_pass_records_latest_checkpoint(tmp_path, monkeypatch):
    repo, manifest = _make_pass_repo(tmp_path)
    _pass_seams(monkeypatch, repo)
    harness.run_overnight_pass(_cfg(), repo, manifest, repo)
    tags = [t for t in _git(repo, "tag", "--list").splitlines()
            if t.startswith("backup/pre-run-")]
    assert len(tags) == 1
    overlay = config.load_runtime_overlay(repo / config.RUNTIME_FILE)
    assert overlay.get("latest_checkpoint") == tags[0]
    status = {t["id"]: t.get("status") for t in manifest["tickets"]}
    assert status["T1"] == "done"


def test_overnight_pass_dirty_repo_skips_checkpoint_gracefully(
        tmp_path, monkeypatch):
    repo, manifest = _make_pass_repo(tmp_path, dirty=True)
    _pass_seams(monkeypatch, repo)
    harness.run_overnight_pass(_cfg(), repo, manifest, repo)
    tags = [t for t in _git(repo, "tag", "--list").splitlines()
            if t.startswith("backup/pre-run-")]
    assert tags == []
    overlay = config.load_runtime_overlay(repo / config.RUNTIME_FILE)
    assert "latest_checkpoint" not in overlay
    status = {t["id"]: t.get("status") for t in manifest["tickets"]}
    assert status["T1"] == "done"


def test_overnight_pass_appends_and_commits_changelog(tmp_path, monkeypatch):
    repo, manifest = _make_pass_repo(tmp_path)
    _pass_seams(monkeypatch, repo)
    harness.run_overnight_pass(_cfg(), repo, manifest, repo)
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "- T1 \u2014 first ticket" in text
    assert "## [Unreleased]" in text
    log = _git(repo, "log", "--format=%s")
    assert "docs: changelog entries for completed tickets" in log
    committed = _git(repo, "show", "HEAD:CHANGELOG.md")
    assert "- T1 \u2014 first ticket" in committed


# --------------------------------------------------------------------------
# D. per-ticket runaway budgets (max_ticket_minutes / max_ticket_tokens)
# --------------------------------------------------------------------------

def _fake_clock(points):
    """A _monotonic seam: the given points, then the last value forever."""
    state = {"n": 0}

    def fake():
        state["n"] += 1
        idx = state["n"] - 1
        return points[idx] if idx < len(points) else points[-1]
    return fake


def _budget_repo(tmp_path, name="proj"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    (repo / "t1.py").write_text("READY = 0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    ticket = {"id": "T9", "title": "budget ticket", "status": "pending",
              "depends_on": [], "scope_files": ["t1.py"], "spec_refs": [],
              "verify_cmd": ".venv/bin/python -m pytest tests/test_t1.py -q",
              "notes": "run_t1 helper"}
    return repo, ticket


def test_default_config_carries_budget_keys():
    assert config.DEFAULT_CONFIG["max_ticket_minutes"] == 15
    assert config.DEFAULT_CONFIG["max_ticket_tokens"] == 0


def test_load_config_merges_budget_defaults(tmp_path):
    p = tmp_path / "harness_config.json"
    p.write_text(json.dumps({"roles_mode": "manual"}), encoding="utf-8")
    cfg = config.load_config(str(p))
    assert cfg["max_ticket_minutes"] == 15
    assert cfg["max_ticket_tokens"] == 0
    assert config._validate_config(cfg) == []


def test_budget_validation_is_presence_conditional():
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    assert config._validate_config(base) == []
    del base["max_ticket_minutes"]
    del base["max_ticket_tokens"]
    assert config._validate_config(base) == []
    bad = copy.deepcopy(config.DEFAULT_CONFIG)
    bad["max_ticket_minutes"] = 0
    assert any("max_ticket_minutes" in e
               for e in config._validate_config(bad))
    bad2 = copy.deepcopy(config.DEFAULT_CONFIG)
    bad2["max_ticket_minutes"] = "lots"
    assert any("max_ticket_minutes" in e
               for e in config._validate_config(bad2))
    bad3 = copy.deepcopy(config.DEFAULT_CONFIG)
    bad3["max_ticket_tokens"] = -1
    assert any("max_ticket_tokens" in e
               for e in config._validate_config(bad3))
    ok = copy.deepcopy(config.DEFAULT_CONFIG)
    ok["max_ticket_tokens"] = 500
    assert config._validate_config(ok) == []

def test_budget_blocks_runaway_ticket_on_minutes(tmp_path, monkeypatch):
    repo, ticket = _budget_repo(tmp_path)
    _pass_seams(monkeypatch, repo, always_fail=True)
    monkeypatch.setattr(harness, "_monotonic",
                        _fake_clock([0.0, 0.0, 500000.0]))
    cfg = _cfg(max_ticket_minutes=15)
    ok, detail, attempts = harness.execute_ticket(cfg, repo, ticket,
                                                  telemetry={})
    assert ok is False
    assert detail == BUDGET_MINUTES_LINE


def test_budget_top_of_loop_guard_catches_second_attempt(tmp_path,
                                                         monkeypatch):
    repo, ticket = _budget_repo(tmp_path)
    _pass_seams(monkeypatch, repo, always_fail=True)
    monkeypatch.setattr(harness, "_monotonic",
                        _fake_clock([0.0, 0.0, 500000.0]))
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 2,
                           "max_implementer_tokens": 16000})
    ok, detail, attempts = harness.execute_ticket(cfg, repo, ticket,
                                                  telemetry={})
    assert ok is False
    assert detail == BUDGET_MINUTES_LINE


def test_budget_token_cap_blocks_runaway_completion(tmp_path, monkeypatch):
    repo, ticket = _budget_repo(tmp_path)
    _pass_seams(monkeypatch, repo, always_fail=True)

    def big_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Decompose it into" in text:
            return "no decomposition available"
        if "LESSONS.md lesson" in text:
            return "keep the scope minimal"
        if "t1.py" in text:
            return '<file path="t1.py">\n' + "X = 1\n" * 400 + "</file>"
        return "I cannot implement t1.py."

    monkeypatch.setattr(harness, "chat_completion", big_chat)
    monkeypatch.setattr(harness, "_monotonic", _fake_clock([0.0]))
    cfg = _cfg(max_ticket_tokens=100)
    ok, detail, attempts = harness.execute_ticket(cfg, repo, ticket,
                                                  telemetry={})
    assert ok is False
    assert detail == BUDGET_TOKENS_LINE


def test_budget_zero_tokens_means_unlimited(tmp_path, monkeypatch):
    repo, ticket = _budget_repo(tmp_path)
    _pass_seams(monkeypatch, repo, always_fail=True)
    monkeypatch.setattr(harness, "_monotonic", _fake_clock([0.0]))
    cfg = _cfg(max_ticket_minutes=15, max_ticket_tokens=0)
    ok, detail, attempts = harness.execute_ticket(cfg, repo, ticket,
                                                  telemetry={})
    assert ok is False
    assert "budget" not in detail.lower()


def test_budget_garbage_values_fall_back_to_defaults(tmp_path, monkeypatch):
    repo, ticket = _budget_repo(tmp_path)
    _pass_seams(monkeypatch, repo, always_fail=True)
    # garbage minutes + a blown clock -> the 15-minute default blocks
    monkeypatch.setattr(harness, "_monotonic",
                        _fake_clock([0.0, 0.0, 500000.0]))
    cfg = _cfg(max_ticket_minutes="lots", max_ticket_tokens="many")
    ok, detail, attempts = harness.execute_ticket(cfg, repo, ticket,
                                                  telemetry={})
    assert ok is False
    assert detail == BUDGET_MINUTES_LINE
    # garbage tokens + a calm clock -> the unlimited default never blocks
    repo2, ticket2 = _budget_repo(tmp_path, name="proj2")
    monkeypatch.setattr(harness, "_monotonic", _fake_clock([0.0]))
    cfg2 = _cfg(max_ticket_minutes=15, max_ticket_tokens="many")
    ok2, detail2, _att2 = harness.execute_ticket(cfg2, repo2, ticket2,
                                                 telemetry={})
    assert ok2 is False
    assert "budget" not in detail2.lower()

# --------------------------------------------------------------------------
# E. the living USER_GUIDE.md + compiler living-document rules
# --------------------------------------------------------------------------

def test_root_user_guide_exists_and_is_plain_english():
    guide = ROOT / "USER_GUIDE.md"
    assert guide.is_file()
    text = guide.read_text(encoding="utf-8")
    low = text.lower()
    for kw in ("studio", "monitor", "prompts", "thermal", "queue",
               "morning report", "checkpoint"):
        assert kw in low, kw
    assert len(text) > 1200


def test_compiler_living_document_rules():
    assert "USER_GUIDE.md" in ac.ARCHITECT_SYSTEM_PROMPT
    assert "CHANGELOG.md" in ac.ARCHITECT_SYSTEM_PROMPT
    transcript = [{"role": "user", "content": "a todo app"}]
    arch = ac.build_architecture_prompt(transcript)
    assert "USER_GUIDE.md" in arch
    assert "CHANGELOG.md" in arch
    tasks = ac.build_tasks_prompt("# arch", transcript)
    assert "USER_GUIDE.md" in tasks
    assert "CHANGELOG.md" in tasks


def test_user_guide_block_target_mode_reads_project_guide(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "USER_GUIDE.md").write_text(
        "# Guide\n\nWarm plain-English help text.\n", encoding="utf-8")
    block = dashboard._user_guide_block(str(proj), "how does it work?")
    assert block.startswith("<user_guide>")
    assert "Warm plain-English help text." in block
    missing = dashboard._user_guide_block(str(tmp_path), "how does it work?")
    assert missing == ""


def test_user_guide_block_self_mode_is_question_gated(tmp_path):
    assert dashboard._user_guide_block(None, "build me a todo app") == ""
    assert dashboard._user_guide_block(
        None, "how do I use the queue?",
        guide_root=str(tmp_path)) == ""
    (tmp_path / "USER_GUIDE.md").write_text("# Root guide\n", encoding="utf-8")
    block = dashboard._user_guide_block(
        None, "how do I use the queue?", guide_root=str(tmp_path))
    assert block.startswith("<user_guide>")
    (tmp_path / "USER_GUIDE.md").write_text("A" * 7000, encoding="utf-8")
    bounded = dashboard._user_guide_block(None, "q?",
                                          guide_root=str(tmp_path))
    assert len(bounded) < 6500
    real = dashboard._user_guide_block(None, "how do I use the queue?")
    assert real.startswith("<user_guide>")


def test_user_guide_block_never_raises(monkeypatch):
    def boom(_path):
        raise RuntimeError("io down")

    monkeypatch.setattr(dashboard.os.path, "isfile", boom)
    assert dashboard._user_guide_block(None, "q?", guide_root="/tmp") == ""


# --------------------------------------------------------------------------
# F. the auto-maintained CHANGELOG.md
# --------------------------------------------------------------------------

def test_root_changelog_bootstrapped_from_ticket_titles():
    path = ROOT / "CHANGELOG.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Changelog")
    assert "## [Unreleased]" in text
    for tid in ("T1", "T42", "T87", "T88"):
        assert ("- %s \u2014 " % tid) in text
    assert text.index("- T88 \u2014") < text.index("- T1 \u2014")


def test_append_changelog_prepends_under_unreleased(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    path.write_text("# Changelog\n\n## [Unreleased]\n\n"
                    "- T7 \u2014 old entry\n", encoding="utf-8")
    assert harness.append_changelog_entry(path, "T8", "new feature") is True
    text = path.read_text(encoding="utf-8")
    assert text.index("- T8 \u2014 new feature") < \
        text.index("- T7 \u2014 old entry")
    assert "## [Unreleased]" in text


def test_append_changelog_dedupes_by_ticket_id(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    path.write_text("# Changelog\n\n## [Unreleased]\n\n"
                    "- T8 \u2014 twice?\n", encoding="utf-8")
    assert harness.append_changelog_entry(path, "T8", "dup") is False
    text = path.read_text(encoding="utf-8")
    assert text.count("- T8 \u2014") == 1


def test_append_changelog_blank_inputs_never_raise(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    assert harness.append_changelog_entry(path, "", "x") is False
    assert harness.append_changelog_entry(path, "T1", "   ") is False
    assert harness.append_changelog_entry(path, None, None) is False
    assert not path.exists()


def test_append_changelog_creates_skeleton_when_missing(tmp_path):
    path = tmp_path / "CHANGELOG.md"
    assert harness.append_changelog_entry(path, "T9", "first entry") is True
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Changelog")
    assert "## [Unreleased]" in text
    assert "- T9 \u2014 first entry" in text


def test_append_changelog_unwritable_path_returns_false(tmp_path):
    path = tmp_path / "no_such_dir" / "CHANGELOG.md"
    assert harness.append_changelog_entry(path, "T9", "x") is False

# --------------------------------------------------------------------------
# G. dashboard: restore route + button + i18n + guide seam wiring
# --------------------------------------------------------------------------

@pytest.fixture()
def base_url():
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG))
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


def test_restore_button_and_js_present():
    html = dashboard.index_html()
    assert 'id="restore-checkpoint-btn"' in html
    assert 'data-i18n="restore_checkpoint_btn"' in html
    assert "askRestoreCheckpointConfirm" in html
    body = SCRIPT_RE.findall(html)[0]
    assert "checkpoint-confirm" in body
    m = re.search(r"function\s+doRestoreCheckpoint\s*\(\)\s*\{(.*?)\n\}",
                  body, re.DOTALL)
    assert m, "doRestoreCheckpoint not found"
    assert "/api/checkpoint/restore" in m.group(1)
    assert "err-text" in m.group(1)


def test_checkpoint_i18n_en_de_es_parity():
    for lang in ("en", "de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        for key in CHECKPOINT_I18N_KEYS:
            assert key in table, (lang, key)
            assert table[key].strip()
    assert "undo_merge" in dashboard.I18N_CATALOG["en"]


def test_restore_route_success_and_conflict(base_url, tmp_path):
    repo = _repo(tmp_path)
    (repo / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "value one")
    tag = harness.create_prerun_checkpoint(repo, timestamp="20260101-000004")
    (repo / "core.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "value two")
    status, body = _request("POST", base_url + "/api/checkpoint/restore",
                            {"project": str(repo), "tag": tag})
    assert status == 200
    assert body["ok"] is True
    assert (repo / "core.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    status2, body2 = _request("POST", base_url + "/api/checkpoint/restore",
                              {"project": str(repo),
                               "tag": "backup/pre-run-nope"})
    assert status2 == 409
    assert body2["ok"] is False
    assert body2["error"]


def test_restore_route_get_is_405(base_url):
    status, body = _request("GET", base_url + "/api/checkpoint/restore")
    assert status == 405
    assert body["status"] == 405


def test_restore_checkpoint_seam_paths(tmp_path):
    repo = _repo(tmp_path)
    tag = harness.create_prerun_checkpoint(repo, timestamp="20260101-000005")
    result = dashboard.restore_checkpoint({"project": str(repo), "tag": tag})
    assert result["ok"] is True
    assert result["restored_to"] == tag
    bad = dashboard.restore_checkpoint({"tag": tag})
    assert bad["ok"] is False
    assert "project folder" in bad["error"]
    assert dashboard.restore_checkpoint("garbage")["ok"] is False
    empty = _repo(tmp_path, name="proj2")
    no_tag = dashboard.restore_checkpoint({"project": str(empty)})
    assert no_tag["ok"] is False
    assert "no pre-run checkpoint" in no_tag["error"]


def test_restore_checkpoint_overlay_fallback(tmp_path):
    repo = _repo(tmp_path)
    tag = harness.create_prerun_checkpoint(repo, timestamp="20260101-000006")
    (repo / config.RUNTIME_FILE).write_text(
        json.dumps({"latest_checkpoint": tag}), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "overlay")
    result = dashboard.restore_checkpoint({"project": str(repo)})
    assert result["ok"] is True
    assert result["restored_to"] == tag


def test_restore_checkpoint_seam_never_raises(tmp_path, monkeypatch):
    repo = _repo(tmp_path)

    def boom(*a, **kw):
        raise RuntimeError("harness down")

    monkeypatch.setattr(harness, "restore_prerun_checkpoint", boom)
    result = dashboard.restore_checkpoint({"project": str(repo), "tag": "t"})
    assert result["ok"] is False
    assert "harness down" in result["error"]
    monkeypatch.setattr(harness, "restore_prerun_checkpoint",
                        lambda *a, **kw: "not a dict")
    weird = dashboard.restore_checkpoint({"project": str(repo), "tag": "t"})
    assert weird["ok"] is False


@pytest.fixture()
def isolated_chat_config(monkeypatch):
    """T100A: pin dashboard's config seam to a deterministic, role-
    complete dict so the guide-injection tests never depend on a
    machine-local harness_config.json (absent on a clean checkout)."""
    cfg = _cfg()
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda *a, **k: copy.deepcopy(cfg))
    return cfg


def test_chat_send_injects_guide_for_target(tmp_path, monkeypatch,
                                            isolated_chat_config):
    monkeypatch.setattr(dashboard, "ensure_server", lambda *a, **k: None)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "USER_GUIDE.md").write_text(
        "# Guide\n\nUnique guide marker text.\n", encoding="utf-8")
    seen = {}

    def fake_chat(url, model, messages, **kw):
        seen["messages"] = messages
        return {"reply": "ok"}

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    dashboard.architect_chat_send(
        [{"role": "user", "content": "how does it work?"}],
        role="planner_and_triage", target_path=str(proj))
    system = seen["messages"][0]["content"]
    assert "Unique guide marker text." in system
    assert "<user_guide>" in system


def test_chat_send_self_mode_prompt_stays_frozen_without_question(
        monkeypatch, isolated_chat_config):
    monkeypatch.setattr(dashboard, "ensure_server", lambda *a, **k: None)
    seen = {}

    def fake_chat(url, model, messages, **kw):
        seen["messages"] = messages
        return {"reply": "ok"}

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    system = seen["messages"][0]["content"]
    assert "<user_guide>" not in system
    assert system == ac.ARCHITECT_SYSTEM_PROMPT


def test_chat_send_self_mode_question_sees_guide(monkeypatch,
                                                 isolated_chat_config):
    monkeypatch.setattr(dashboard, "ensure_server", lambda *a, **k: None)
    seen = {}

    def fake_chat(url, model, messages, **kw):
        seen["messages"] = messages
        return {"reply": "ok"}

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    dashboard.architect_chat_send(
        [{"role": "user", "content": "how do I use the queue?"}])
    system = seen["messages"][0]["content"]
    assert "<user_guide>" in system


# --------------------------------------------------------------------------
# H. manifest + docs shape
# --------------------------------------------------------------------------

def test_t88_manifest_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"]
    found = [t for t in tickets if t["id"] == "T88"]
    assert len(found) == 1
    t88 = found[0]
    assert t88["depends_on"] == ["T87"]
    assert t88["status"] in ("pending", "done")
    assert "harness.py" in t88["scope_files"]
    assert "tests/test_checkpoints_budgets_guides_changelog.py" in \
        t88["scope_files"]
    assert t88["verify_cmd"].startswith(".venv/bin/python -m pytest ")
    assert t88["verify_cmd"].endswith(" -q")
    assert "ARCHITECTURE.md §38" in t88["spec_refs"]


def test_docs_sections_land():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 38." in arch
    harness_doc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 47." in harness_doc
    base = (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 21." in base
    assert "USER_GUIDE.md" in base
    assert "CHANGELOG.md" in base
    assert arch.count("T88 (§38)") >= 4