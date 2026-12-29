"""T73 red suite: decisive "just build it" discovery + vision-driven
dynamic run horizon (ARCHITECTURE.md §23, HARNESS_ARCHITECTURE.md §32).

Two-Step TDD: committed red before architect_compiler.is_actionable_goal /
JUST_BUILD_IT_CLAUSE + the decisive-discovery ARCHITECT_SYSTEM_PROMPT
paragraph, the dashboard fast-track wiring + rounds_max UI cap, and
harness.compute_dynamic_run_budget / check_off_vision_criteria /
run_expansion_round + requeue budget wiring land in the green phase.

Sections: A is_actionable_goal, B prompt pins, C chat fast-track wiring,
D compute_dynamic_run_budget, E expansion/requeue integration, F UI caps.
Hermetic: scripted chat seams, tmp_path git repos, no network, no sleeps.
"""
import copy
import json
import re
import subprocess
from pathlib import Path

import pytest

import config
import dashboard
import harness
import architect_compiler as ac

ROOT = Path(__file__).resolve().parent.parent

ACTIONABLE = ("build me a phone app that tells me the local weather and "
              "allows me to take notes")

VISION_OPEN = (
    "# Vision\n\n"
    "## Core Purpose\nA demo project.\n\n"
    "## Target Users & Scale Tier\nTier 1.\n\n"
    "## In-Scope MVP / v1.0 Ship Criteria\n"
    "- [ ] New feature T39 works\n"
    "- [ ] Unrelated offline sync\n\n"
    "## Explicit Non-Goals (Scope Boundaries)\nNone.\n"
)

VISION_READY = VISION_OPEN.replace("- [ ] New", "- [x] New") \
                           .replace("- [ ] Unrelated", "- [x] Unrelated")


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
                           "model": "audit-model", "temperature": 0.2},
        },
        "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 2,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": None, "max_ticket_passes": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 0, "hard_cooldown_sec": 0,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 30, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd": ".venv/bin/python -m pytest "
                                         "--collect-only -q",
                   "regression_cmd": None},
        "polish_only": False,
    }
    cfg.update(over)
    return cfg


def _budget_cfg(rounds=4, passes=3):
    return {"expansion": {"enabled": True, "rounds_max": rounds},
            "schedule": {"cutoff": None, "max_ticket_passes": passes}}


def _git_repo(tmp_path, name="repo", extra_files=None):
    repo = tmp_path / name
    repo.mkdir()
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    for rel, body in (extra_files or {}).items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    def git(*args):
        proc = subprocess.run(["git", *args], cwd=str(repo),
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    git("init", "-b", "main")
    git("config", "user.email", "test@test.local")
    git("config", "user.name", "test")
    git("add", "-A")
    git("commit", "-m", "seed")
    return repo


def _manifest(tickets=None):
    return {"project": "p", "description": "d", "tickets": list(tickets or [])}


def _plan_ticket(tid="T39", **over):
    t = {"id": tid, "title": "new feature " + tid, "depends_on": [],
         "scope_files": ["src/feature.py"],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_feature.py -q",
         "notes": "acceptance criteria: the feature works; at most 8 tests",
         "test_count": 8}
    t.update(over)
    return t


PLAN_JSON = json.dumps({
    "done_expanding": False,
    "roadmap_md": "# Roadmap\n\n- milestone one\n",
    "tickets": [_plan_ticket()],
})

GOOD_TEST_SRC = ("from src.feature import calculate\n\n\n"
                 "def test_calculate():\n    assert calculate() == 42\n")


@pytest.fixture()
def seams(monkeypatch):
    """Neutralize the LLM/server seams; return the call recorder."""
    log = {"chats": [], "ensures": []}
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False:
                        log["ensures"].append(role))
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    return log


def _recording_run_cmd(monkeypatch, repo, verify_rc=0,
                       verify_out="1 passed in 0.01s",
                       collect_rc=0, collect_out="1 test collected"):
    """Real git commands; stubbed pytest verify/collect runs."""
    real_run = harness.run_cmd

    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        text = str(cmd)
        if shell and "pytest" in text:
            if "collect-only" in text:
                return collect_rc, collect_out
            return verify_rc, verify_out
        return real_run(cmd, cwd=cwd, shell=shell, timeout=timeout, env=env)

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    return fake_run


def _scripted_chat(monkeypatch, replies):
    """Patch the chat seam with scripted replies; record every call."""
    recorded = {"calls": 0, "messages": []}
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["calls"] += 1
        recorded["messages"].append(messages)
        idx = min(recorded["calls"] - 1, len(replies) - 1)
        return replies[idx]

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


# --- Section A: is_actionable_goal -------------------------------------------

def test_is_actionable_goal_true_cases():
    assert ac.is_actionable_goal(ACTIONABLE) is True
    assert ac.is_actionable_goal(
        "make a website that shows my calendar and lets me track expenses"
    ) is True
    assert ac.is_actionable_goal(
        "create a tool that converts units and reminds me of daily goals"
    ) is True


def test_is_actionable_goal_false_cases():
    for text in ("hello", "what can you do?", "build me an app",
                 "the app is broken", "", "   ", None, 42, ["build"]):
        assert ac.is_actionable_goal(text) is False, text


# --- Section B: prompt pins ---------------------------------------------------

def test_system_prompt_just_build_it_cues():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    for pin in ("just build it", "go ahead", "take ownership",
                "vision.md", "consensus roadmap",
                "lock the plan immediately", "<vision_update>"):
        assert pin in low, pin


def test_system_prompt_frozen_pins_intact():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "Systems Architect" in prompt
    assert ac.CONSENSUS_OPENING in prompt and ac.CONSENSUS_CLOSING in prompt
    assert low.find("clarifying") < prompt.find(ac.CONSENSUS_OPENING)
    assert (prompt.find(ac.CONSENSUS_OPENING)
            < prompt.find(ac.CONSENSUS_CLOSING))
    for pin in ("table-stakes", "screen-reader", "before locking the plan",
                "visual style", "snappy-feel", "60-30-10", "sub-100ms",
                "structured specification", "deterministic pytest suites"):
        assert pin in low, pin


def test_just_build_it_clause_constant():
    clause = ac.JUST_BUILD_IT_CLAUSE
    assert "<just_build_it>" in clause and "</just_build_it>" in clause
    low = clause.lower()
    assert "<vision_update>" in low
    assert "just build it" in low and "consensus roadmap" in low


# --- Section C: chat fast-track wiring ----------------------------------------

def _seed_proj(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "ARCHITECTURE.md").write_text("# A\n## Overview\nx\n",
                                          encoding="utf-8")
    return proj


def test_chat_fast_track_clause_with_actionable_target(tmp_path, monkeypatch):
    proj = _seed_proj(tmp_path)
    recorded = _scripted_chat(monkeypatch, ["done"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": ACTIONABLE}], target_path=str(proj))
    content = recorded["messages"][0][0]["content"]
    assert content.startswith(ac.ARCHITECT_SYSTEM_PROMPT)
    assert "<just_build_it>" in content


def test_chat_no_clause_for_non_actionable_goal(tmp_path, monkeypatch):
    proj = _seed_proj(tmp_path)
    recorded = _scripted_chat(monkeypatch, ["done"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}], target_path=str(proj))
    content = recorded["messages"][0][0]["content"]
    assert "<just_build_it>" not in content
    assert content.startswith(ac.ARCHITECT_SYSTEM_PROMPT)


def test_chat_none_path_never_sees_clause(monkeypatch):
    recorded = _scripted_chat(monkeypatch, ["done"])
    dashboard.architect_chat_send([{"role": "user", "content": ACTIONABLE}])
    system = recorded["messages"][0][0]
    assert system["role"] == "system"
    assert system["content"] == ac.ARCHITECT_SYSTEM_PROMPT  # byte-exact pin


# --- Section D: compute_dynamic_run_budget ------------------------------------

def test_budget_frozen_without_open_criteria():
    frozen = {"rounds_max": 4, "max_ticket_passes": 3}
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(), {}, "") == frozen
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(), {}, None) == frozen
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(), {},
        "# Vision\n\n## Core Purpose\nx\n") == frozen
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(), {}, VISION_READY) == frozen


def test_budget_expands_with_open_criteria():
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(), {}, VISION_OPEN) == {
            "rounds_max": 12, "max_ticket_passes": 5}


def test_budget_never_lowers_configured_values():
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(rounds=20, passes=6), {}, VISION_OPEN) == {
            "rounds_max": 20, "max_ticket_passes": 6}


def test_budget_garbage_cfg_defaults():
    assert harness.compute_dynamic_run_budget(None, {}, VISION_OPEN) == {
        "rounds_max": 12, "max_ticket_passes": 5}
    assert harness.compute_dynamic_run_budget(
        {"expansion": "junk", "schedule": None}, {}, "") == {
            "rounds_max": 0, "max_ticket_passes": 3}
    assert harness.compute_dynamic_run_budget(
        {"expansion": {"rounds_max": "abc"},
         "schedule": {"max_ticket_passes": None}}, {}, "") == {
            "rounds_max": 0, "max_ticket_passes": 3}


# --- Section E: expansion / requeue integration -------------------------------

def test_expansion_round_dynamic_budget_extends_horizon(tmp_path, monkeypatch):
    calls = []

    def fake_plan(cfg, wt_dir, manifest_data, round_num):
        calls.append(round_num)
        return {"done_expanding": True, "tickets": [], "roadmap": ""}

    monkeypatch.setattr(harness, "plan_expansion", fake_plan)
    small = _cfg(expansion={"enabled": True, "rounds_max": 2})
    manifest = _manifest()
    # no vision: round 3 > rounds_max 2 -> the frozen gate blocks before plan
    repo = _git_repo(tmp_path, name="novision")
    assert harness.run_expansion_round(small, repo, manifest, 3) == []
    assert calls == []
    # open vision: the dynamic horizon (12) lets round 3 reach the planner
    repo2 = _git_repo(tmp_path, name="openvision",
                      extra_files={"VISION.md": VISION_OPEN})
    assert harness.run_expansion_round(small, repo2, manifest, 3) == []
    assert calls == [3]
    # no vision, round within budget: the frozen path proceeds unchanged
    repo3 = _git_repo(tmp_path, name="plain")
    assert harness.run_expansion_round(_cfg(), repo3, manifest, 1) == []
    assert calls == [3, 1]


def test_expansion_round_stops_when_vision_ship_ready(tmp_path, monkeypatch):
    calls = []

    def fake_plan(cfg, wt_dir, manifest_data, round_num):
        calls.append(round_num)
        return {"done_expanding": False, "tickets": [_plan_ticket()],
                "roadmap": ""}

    monkeypatch.setattr(harness, "plan_expansion", fake_plan)
    repo = _git_repo(tmp_path, extra_files={"VISION.md": VISION_READY})
    assert harness.run_expansion_round(_cfg(), repo, _manifest(), 1) == []
    assert calls == []   # ship-ready: the horizon stops expanding


def test_expansion_round_checks_off_vision_criteria(tmp_path, seams,
                                                    monkeypatch):
    repo = _git_repo(tmp_path, extra_files={
        "src/feature.py": "def calculate():\n    return 42\n",
        "VISION.md": VISION_OPEN,
    })
    _recording_run_cmd(monkeypatch, repo)

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Expansion round" in text:
            return PLAN_JSON
        if "Review this expansion plan" in text:
            return '{"verdict": "accept"}'
        return GOOD_TEST_SRC

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    manifest = _manifest()
    added = harness.run_expansion_round(_cfg(), repo, manifest, 1)
    assert [t["id"] for t in added] == ["T39"]
    vision = (repo / "VISION.md").read_text(encoding="utf-8")
    # the matching criterion is checked off; the unrelated one is not
    assert "- [x] New feature T39 works" in vision
    assert "- [ ] Unrelated offline sync" in vision
    state = json.loads((repo / harness.EXPANSION_STATE_FILE).read_text(
        encoding="utf-8"))
    assert state["rounds"][0]["vision_checked_off"] == 1


def test_requeue_dynamic_pass_cap(tmp_path, monkeypatch):
    ensured = []
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False:
                        ensured.append(role))
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: "hint text")
    blocked = {"id": "T9", "title": "t", "status": "blocked",
               "depends_on": [], "scope_files": ["m.py"],
               "spec_refs": [],
               "verify_cmd": ".venv/bin/python -m pytest tests/test_x.py -q",
               "notes": "n", "result": "err"}
    manifest = {"tickets": [blocked]}
    cfg = _cfg()
    # frozen: no vision, pass 3 >= 3 -> False before the server seam
    assert harness.requeue_blocked_with_hints(cfg, tmp_path, manifest, 3) \
        is False
    assert ensured == []
    # open vision: the dynamic cap (5) lets pass 3 proceed to the hint path
    (tmp_path / "VISION.md").write_text(VISION_OPEN, encoding="utf-8")
    assert harness.requeue_blocked_with_hints(cfg, tmp_path, manifest, 3) \
        is True
    assert ensured == ["planner_and_triage"]
    assert "[hint]" in blocked["notes"]


# --- Section F: rounds_max UI cap ---------------------------------------------

def test_rounds_max_ui_cap_and_default_pins():
    # T95 (§45): the UI pins live in the standalone ui/ assets now.
    src = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    m = re.search(r"function saveExpansion\(\) \{\n(.*?)\n\}", src, re.DOTALL)
    assert m, "saveExpansion not found"
    body = m.group(1)
    assert "0 to 12" in body
    label = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    assert "expansion.rounds_max (0-12)" in label   # label title updated
    # the frozen defaults stay green
    assert config.DEFAULT_CONFIG["expansion"]["rounds_max"] == 4
    assert config.validate_runtime_overlay(
        {"expansion": {"rounds_max": 12}}) == []
    assert config.validate_runtime_overlay(
        {"expansion": {"rounds_max": -1}}) != []


# --- Section G: green-phase coverage drivers ----------------------------------

def test_is_actionable_goal_build_without_app_type():
    assert ac.is_actionable_goal("help me build something") is False


def test_read_vision_md_swallows_os_errors(tmp_path, monkeypatch):
    (tmp_path / "VISION.md").write_text(VISION_OPEN, encoding="utf-8")

    def boom(*a, **k):
        raise OSError("boom")

    monkeypatch.setattr(Path, "read_text", boom)
    assert harness._read_vision_md(tmp_path) == ""


def test_budget_degrades_when_vision_parse_raises(monkeypatch):
    def boom(text):
        raise RuntimeError("boom")

    monkeypatch.setattr(ac, "vision_ship_criteria", boom)
    assert harness.compute_dynamic_run_budget(
        _budget_cfg(), {}, VISION_OPEN) == {
            "rounds_max": 4, "max_ticket_passes": 3}


def test_ship_ready_safe_degrades_on_error(monkeypatch):
    def boom(text):
        raise RuntimeError("boom")

    monkeypatch.setattr(ac, "vision_ship_ready", boom)
    assert harness._vision_ship_ready_safe(VISION_OPEN) is False


def test_check_off_degrades_on_io_errors(tmp_path, monkeypatch):
    (tmp_path / "VISION.md").write_text(VISION_OPEN, encoding="utf-8")

    def boom(*a, **k):
        raise OSError("boom")

    monkeypatch.setattr(Path, "read_text", boom)
    assert harness.check_off_vision_criteria(
        tmp_path, [{"title": "New feature T39 works"}]) == 0
    monkeypatch.undo()
    monkeypatch.setattr(harness, "atomic_write", boom)
    assert harness.check_off_vision_criteria(
        tmp_path, [{"title": "New feature T39 works"}]) == 0
    vision = (tmp_path / "VISION.md").read_text(encoding="utf-8")
    assert "- [ ] New feature T39 works" in vision  # never written


def test_check_off_empty_ticket_blob(tmp_path):
    (tmp_path / "VISION.md").write_text(VISION_OPEN, encoding="utf-8")
    assert harness.check_off_vision_criteria(tmp_path, []) == 0
    assert harness.check_off_vision_criteria(tmp_path, ["junk"]) == 0
    vision = (tmp_path / "VISION.md").read_text(encoding="utf-8")
    assert vision == VISION_OPEN  # untouched


def test_last_user_text_shapes():
    assert dashboard._last_user_text(None) == ""
    assert dashboard._last_user_text([]) == ""
    assert dashboard._last_user_text(
        [{"role": "assistant", "content": "x"}]) == ""
    assert dashboard._last_user_text(
        [{"role": "user", "content": 42}]) == ""
    assert dashboard._last_user_text(
        [{"role": "user", "content": "a"},
         {"role": "user", "content": "b"}]) == "b"