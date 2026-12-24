"""v3.6 T39 red suite: the 5-stage autonomous expansion lifecycle
(ARCHITECTURE.md §16.1, HARNESS_ARCHITECTURE.md §7).

Two-Step TDD: committed red before harness.py gains EXPANSION_LIFECYCLE,
plan_expansion, validate_expansion_plan, commit_expansion_red_tests,
run_expansion_ticket, review_expansion_tests and run_expansion_round.
Every git assertion runs against a real tiny repo in tmp_path; every LLM
and pytest seam is stubbed so no test ever spawns a nested pytest run.
"""
import json
import subprocess
from pathlib import Path

import pytest

import config
import harness


# --------------------------------------------------------------------------
# helpers / fixtures
# --------------------------------------------------------------------------

def _git_repo(tmp_path, extra_files=None):
    """A tiny real git repo with one commit, ready for worktree isolation."""
    repo = tmp_path / "repo"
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
                   "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "polish_only": False,
    }
    cfg.update(over)
    return cfg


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

GOOD_TEST_SRC = "from src.feature import calculate\n\n\ndef test_calculate():\n    assert calculate() == 42\n"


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


# --------------------------------------------------------------------------
# constants
# --------------------------------------------------------------------------

def test_lifecycle_constant():
    assert harness.EXPANSION_LIFECYCLE == (
        "plan", "review", "act", "test", "review_tests")


def test_substep_id_pattern_is_runtime_only():
    assert harness.SUBSTEP_ID_RE.fullmatch("T39_s1")
    assert harness.SUBSTEP_ID_RE.fullmatch("T100_s12")
    assert not harness.SUBSTEP_ID_RE.fullmatch("T39")
    assert not harness.SUBSTEP_ID_RE.fullmatch("T39a")
    # the manifest regexes stay strict: sub-steps are never manifest tickets
    assert not config.TICKET_ID_RE.fullmatch("T39_s1")
    assert not config.TICKET_ID_SUFFIX_RE.fullmatch("T39_s1")


# --------------------------------------------------------------------------
# stage 1: plan
# --------------------------------------------------------------------------

def test_plan_expansion_writes_roadmap_and_tickets(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda url, model, messages, **kw:
                        seams["chats"].append(messages) or PLAN_JSON)
    result = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 1)
    assert result["done_expanding"] is False
    assert [t["id"] for t in result["tickets"]] == ["T39"]
    roadmap = (tmp_path / harness.EXPANSION_ROADMAP_FILE).read_text(encoding="utf-8")
    assert "Roadmap" in roadmap
    prompt = seams["chats"][-1][-1]["content"]
    assert "Expansion round 1" in prompt
    assert "done_expanding" in prompt


def test_plan_expansion_saturation_verdict(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: json.dumps({"done_expanding": True}))
    out = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 1)
    assert out["done_expanding"] is True
    assert out["tickets"] == []


def test_plan_expansion_planner_down_saturates(tmp_path, seams, monkeypatch):
    def _boom(*a, **kw):
        raise RuntimeError("planner offline")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    out = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 2)
    assert out == {"done_expanding": True, "tickets": [], "roadmap": ""}


# --------------------------------------------------------------------------
# stage 2: review (deterministic gates + critique + complexity cap)
# --------------------------------------------------------------------------

def test_validate_plan_accepts_a_clean_plan(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "accept", "notes": "ok"}')
    tickets = [_plan_ticket("T39"),
               _plan_ticket("T40", depends_on=["T39"], scope_files=["src/other.py"])]
    errs, revised = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert errs == []
    assert [t["id"] for t in revised] == ["T39", "T40"]


def test_validate_plan_rejects_overlapping_scope(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "accept"}')
    tickets = [_plan_ticket("T39", scope_files=["src/a.py"]),
               _plan_ticket("T40", scope_files=["src/a.py"])]
    errs, _ = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert any("overlap" in e for e in errs)


def test_validate_plan_rejects_dependency_cycle(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "accept"}')
    tickets = [_plan_ticket("T39", depends_on=["T40"], scope_files=["src/a.py"]),
               _plan_ticket("T40", depends_on=["T39"], scope_files=["src/b.py"])]
    errs, _ = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert any("cycle" in e.lower() for e in errs)


def test_validate_plan_rejects_bad_verify_cmd(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "accept"}')
    tickets = [_plan_ticket("T39", verify_cmd="python -m unittest -v")]
    errs, _ = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert any("verify_cmd" in e for e in errs)


def test_validate_plan_rejects_duplicate_and_existing_ids(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "accept"}')
    existing = _manifest([{"id": "T38", "title": "old", "status": "done"}])
    tickets = [_plan_ticket("T39"), _plan_ticket("T39", scope_files=["src/b.py"])]
    errs, _ = harness.validate_expansion_plan(tickets, existing, _cfg())
    assert any("duplicate" in e.lower() for e in errs)
    tickets2 = [_plan_ticket("T38", scope_files=["src/c.py"])]
    errs2, _ = harness.validate_expansion_plan(tickets2, existing, _cfg())
    assert any("duplicate" in e.lower() for e in errs2)


def test_validate_plan_splits_bloated_ticket_into_runtime_substeps(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "accept"}')
    tickets = [_plan_ticket("T39", test_count=20)]
    errs, revised = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert errs == []
    assert revised[0]["id"] == "T39"  # manifest-visible id stays ^T\d+$
    assert config.TICKET_ID_RE.fullmatch(revised[0]["id"])
    assert [s["id"] for s in revised[0]["sub_steps"]] == ["T39_s1", "T39_s2"]
    assert all(s["files"] == ["src/feature.py"] for s in revised[0]["sub_steps"])


def test_validate_plan_split_critique_forces_substeps(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"verdict": "split", "notes": "too broad"}')
    tickets = [_plan_ticket("T39", test_count=7)]
    errs, revised = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert errs == []
    assert "sub_steps" in revised[0]


def test_validate_plan_malformed_critique_falls_back_to_accept(seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: "not json at all")
    tickets = [_plan_ticket("T39")]
    errs, revised = harness.validate_expansion_plan(tickets, _manifest(), _cfg())
    assert errs == []
    assert [t["id"] for t in revised] == ["T39"]


# --------------------------------------------------------------------------
# stage 3: act (red-first test commit gate)
# --------------------------------------------------------------------------

def _recording_run_cmd(monkeypatch, repo, verify_rc=0, verify_out="1 passed in 0.01s",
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


def test_stage3_red_commit_gate_accepts_and_commits(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path)
    _recording_run_cmd(monkeypatch, repo)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: GOOD_TEST_SRC)
    ticket = _plan_ticket("T39")
    out = harness.commit_expansion_red_tests(_cfg(), repo, 1, [ticket])
    assert out["ok"] is True
    assert (repo / "tests" / "test_feature.py").is_file()
    log = subprocess.run(["git", "log", "--oneline"], cwd=str(repo),
                         capture_output=True, text=True).stdout
    assert "test(expand-1)" in log


def test_stage3_red_commit_gate_rejects_bad_source(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path)
    _recording_run_cmd(monkeypatch, repo)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: "x = 1\n")  # no test_* functions
    ticket = _plan_ticket("T39")
    out = harness.commit_expansion_red_tests(_cfg(), repo, 1, [ticket])
    assert out["ok"] is False
    assert out["errors"]
    assert not (repo / "tests" / "test_feature.py").exists()


def test_stage3_collect_gate_failure_blocks_commit(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path)
    _recording_run_cmd(monkeypatch, repo, collect_rc=2,
                       collect_out="ERROR: file not found")
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: GOOD_TEST_SRC)
    ticket = _plan_ticket("T39")
    out = harness.commit_expansion_red_tests(_cfg(), repo, 1, [ticket])
    assert out["ok"] is False
    log = subprocess.run(["git", "log", "--oneline"], cwd=str(repo),
                         capture_output=True, text=True).stdout
    assert "test(expand-1)" not in log


# --------------------------------------------------------------------------
# stage 4: per-ticket worktree isolation
# --------------------------------------------------------------------------

_EXPAND_FILES = {
    "src/feature.py": "def calculate():\n    return 42\n",
    "tests/test_feature.py": GOOD_TEST_SRC,
}


def test_run_expansion_ticket_merges_green(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path, extra_files={**_EXPAND_FILES, ".venv/keep.txt": "x"})
    _recording_run_cmd(monkeypatch, repo)
    ticket = _plan_ticket("T39")
    out = harness.run_expansion_ticket(_cfg(), repo, ticket, 1)
    assert out["ok"] is True
    assert out["branch"] == "agent/expand-1-T39"
    branches = subprocess.run(["git", "branch", "--list", "agent/expand-1-T39"],
                              cwd=str(repo), capture_output=True,
                              text=True).stdout
    assert "agent/expand-1-T39" not in branches  # consumed by the merge
    wts = subprocess.run(["git", "worktree", "list"], cwd=str(repo),
                         capture_output=True, text=True).stdout
    assert "expand-1-T39" not in wts  # worktree removed


def test_run_expansion_ticket_discards_stalled(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path, extra_files=_EXPAND_FILES)
    # verify always fails -> execute_ticket burns all attempts, nothing commits
    _recording_run_cmd(monkeypatch, repo, verify_rc=1,
                       verify_out="1 failed in 0.01s")
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: "no file blocks here")
    ticket = _plan_ticket("T40", scope_files=["src/other.py"])
    out = harness.run_expansion_ticket(_cfg(), repo, ticket, 2)
    assert out["ok"] is False
    branches = subprocess.run(["git", "branch", "--list", "agent/expand-2-T40"],
                              cwd=str(repo), capture_output=True,
                              text=True).stdout
    assert "agent/expand-2-T40" not in branches  # branch discarded
    wts = subprocess.run(["git", "worktree", "list"], cwd=str(repo),
                         capture_output=True, text=True).stdout
    assert "expand-2-T40" not in wts


# --------------------------------------------------------------------------
# stage 5: review-tests
# --------------------------------------------------------------------------

def test_review_flags_unexercised_and_trivial(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd",
                        lambda cmd, cwd, shell=False, timeout=180, env=None:
                        (0, "1 passed in 0.01s"))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "feature.py").write_text(
        "def calculate():\n    return 42\n\n\ndef _helper():\n    return 1\n",
        encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_feature.py").write_text(
        "def test_compute():\n    assert True\n", encoding="utf-8")
    ticket = _plan_ticket("T39")
    out = harness.review_expansion_tests(_cfg(), tmp_path, [ticket])
    assert out["ok"] is False
    assert any("calculate" in i for i in out["issues"])      # unexercised
    assert any("assert True" in i for i in out["issues"])    # triviality
    assert not any("_helper" in i for i in out["issues"])    # private skipped


def test_review_hardening_retry_then_done(tmp_path, seams, monkeypatch):
    verify_calls = {"n": 0}

    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        if shell and "pytest" in str(cmd):
            verify_calls["n"] += 1
            if verify_calls["n"] == 1:
                return 0, "1 passed, 1 skipped in 0.01s"  # zero-skip violation
            return 0, "1 passed in 0.01s"
        return 0, ""

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: GOOD_TEST_SRC)  # hardened suite
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "feature.py").write_text(
        "def calculate():\n    return 42\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_feature.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    ticket = _plan_ticket("T39")
    out = harness.review_expansion_tests(_cfg(), tmp_path, [ticket])
    assert out["retried"] is True
    assert out["ok"] is True
    assert (tmp_path / "tests" / "test_feature.py").read_text(
        encoding="utf-8") == GOOD_TEST_SRC


def test_review_clean_passes_without_retry(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd",
                        lambda cmd, cwd, shell=False, timeout=180, env=None:
                        (0, "1 passed in 0.01s"))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "feature.py").write_text(
        "def calculate():\n    return 42\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_feature.py").write_text(GOOD_TEST_SRC,
                                                        encoding="utf-8")
    ticket = _plan_ticket("T39")
    out = harness.review_expansion_tests(_cfg(), tmp_path, [ticket])
    assert out["ok"] is True
    assert out["retried"] is False
    assert out["issues"] == []


# --------------------------------------------------------------------------
# the full round + gates
# --------------------------------------------------------------------------

def test_run_expansion_round_full_trace_and_checkpoint(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path, extra_files={
        "src/feature.py": "def calculate():\n    return 42\n",
        ".venv/keep.txt": "x",
    })
    _recording_run_cmd(monkeypatch, repo)

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        seams["chats"].append(messages)
        if "Expansion round" in text:
            return PLAN_JSON
        if "Review this expansion plan" in text:
            return '{"verdict": "accept"}'
        return GOOD_TEST_SRC

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    manifest = _manifest()
    added = harness.run_expansion_round(_cfg(), repo, manifest, 1)
    assert [t["id"] for t in added] == ["T39"]
    # the ticket is marked done in the runtime manifest
    assert manifest["tickets"][0]["status"] == "done"
    # checkpoint + 5-stage trace persisted
    state = json.loads((repo / harness.EXPANSION_STATE_FILE).read_text(
        encoding="utf-8"))
    rnd = state["rounds"][0]
    assert rnd["round"] == 1
    assert rnd["base_sha"]
    assert sorted(rnd["stages"]) == sorted(harness.EXPANSION_LIFECYCLE)
    report = (repo / "MORNING_REPORT.md").read_text(encoding="utf-8")
    for stage in harness.EXPANSION_LIFECYCLE:
        assert stage in report
    assert "expansion_round_1_base" in report
    assert rnd["base_sha"] in report


def test_run_expansion_round_saturation_records_and_stops(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path)
    _recording_run_cmd(monkeypatch, repo)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '{"done_expanding": true}')
    manifest = _manifest()
    added = harness.run_expansion_round(_cfg(), repo, manifest, 1)
    assert added == []
    state = json.loads((repo / harness.EXPANSION_STATE_FILE).read_text(
        encoding="utf-8"))
    assert state["rounds"][0]["done_expanding"] is True
    report = (repo / "MORNING_REPORT.md").read_text(encoding="utf-8")
    assert "done_expanding" in report


def test_run_expansion_round_gates(tmp_path, seams):
    repo = _git_repo(tmp_path)
    manifest = _manifest()
    assert harness.run_expansion_round(
        _cfg(expansion={"enabled": False, "rounds_max": 4}),
        repo, manifest, 1) == []
    assert harness.run_expansion_round(
        _cfg(expansion={"enabled": True, "rounds_max": 0}),
        repo, manifest, 1) == []
    assert harness.run_expansion_round(_cfg(polish_only=True),
                                       repo, manifest, 1) == []
    assert harness.run_expansion_round(
        _cfg(expansion={"enabled": True, "rounds_max": 2}),
        repo, manifest, 3) == []  # beyond rounds_max


def test_maybe_expand_scope_delegates_with_round_number(tmp_path, seams, monkeypatch):
    repo = _git_repo(tmp_path)
    seen = {}

    def fake_round(cfg, wt_dir, manifest_data, round_num):
        seen["args"] = (str(wt_dir), round_num)
        return []

    monkeypatch.setattr(harness, "run_expansion_round", fake_round)
    out = harness.maybe_expand_scope(_cfg(), repo, _manifest(), 3)
    assert out == []
    assert seen["args"] == (str(repo), 3)