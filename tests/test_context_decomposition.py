"""v3.6 T40 red suite: Glimmer context-budget gate + surgical sub-step
decomposition (ARCHITECTURE.md §16.2).

Two-Step TDD: committed red before boa.estimate_token_count,
harness.estimate_prompt_tokens, harness.decompose_ticket,
harness.build_substep_prompt, harness._run_substeps and the
escalation.max_implementer_tokens budget gate land in execute_ticket.
"""
import json
from pathlib import Path

import pytest

import boa
import config
import harness

ROOT = Path(__file__).resolve().parent.parent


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


def _ticket(**over):
    t = {"id": "T9", "title": "big ticket", "depends_on": [],
         "scope_files": ["src/a.py", "src/b.py"],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q",
         "notes": "n", "status": "pending"}
    t.update(over)
    return t


@pytest.fixture()
def seams(monkeypatch):
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)


# --------------------------------------------------------------------------
# pure estimator + budget config
# --------------------------------------------------------------------------

def test_boa_estimate_token_count_is_pure():
    assert boa.estimate_token_count("") == 0
    assert boa.estimate_token_count("abcd") == 1
    assert boa.estimate_token_count("abcde") == 2
    assert boa.estimate_token_count("x" * 400) == 100


def test_estimate_prompt_tokens_messages_and_scope_files(tmp_path):
    (tmp_path / "a.py").write_text("abcd", encoding="utf-8")  # 1 token
    msgs = [{"role": "system", "content": "abcd"},
            {"role": "user", "content": "abcde"}]
    assert harness.estimate_prompt_tokens(msgs) == 3
    assert harness.estimate_prompt_tokens("abcd") == 1
    assert harness.estimate_prompt_tokens(
        msgs, scope_files=["a.py", "missing.py"], root=tmp_path) == 4


def test_config_budget_default_example_and_validation(tmp_path):
    assert config.DEFAULT_CONFIG["escalation"]["max_implementer_tokens"] == 16000
    example = json.loads((ROOT / "harness_config.example.json").read_text(
        encoding="utf-8"))
    assert example["escalation"]["max_implementer_tokens"] == 16000
    cfg = config.load_config(str(ROOT / "harness_config.example.json"))
    assert cfg["escalation"]["max_implementer_tokens"] == 16000
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(
        {"escalation": {"max_implementer_tokens": 0}}), encoding="utf-8")
    with pytest.raises(ValueError):
        config.load_config(str(p))
    p.write_text(json.dumps(
        {"escalation": {"max_implementer_tokens": "big"}}), encoding="utf-8")
    with pytest.raises(ValueError):
        config.load_config(str(p))


# --------------------------------------------------------------------------
# decompose_ticket: planner verdict parsing
# --------------------------------------------------------------------------

SUBSTEP_JSON = json.dumps({"sub_steps": [
    {"id": "T9_s1", "instruction": "implement parse", "files": ["src/a.py"],
     "line_range": "lines 1-20"},
    {"id": "T9_s2", "instruction": "implement format", "files": ["src/b.py"],
     "line_range": "lines 21-40"},
]})


def test_decompose_ticket_parses_strict_json(seams, monkeypatch, tmp_path):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: SUBSTEP_JSON)
    steps = harness.decompose_ticket(_cfg(), tmp_path, _ticket())
    assert steps is not None
    assert [s["id"] for s in steps] == ["T9_s1", "T9_s2"]
    assert steps[0]["files"] == ["src/a.py"]
    assert steps[1]["line_range"] == "lines 21-40"


def test_decompose_ticket_planner_down_returns_none(seams, monkeypatch, tmp_path):
    def _boom(*a, **kw):
        raise RuntimeError("planner offline")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    assert harness.decompose_ticket(_cfg(), tmp_path, _ticket()) is None


@pytest.mark.parametrize("bad_reply", [
    "not json at all",
    '{"sub_steps": []}',
    json.dumps({"sub_steps": [{"id": "T9_x", "instruction": "i",
                               "files": ["src/a.py"]}]}),
    json.dumps({"sub_steps": [{"id": "T9_s1", "instruction": "i",
                               "files": ["src/zzz.py"]}]}),
    json.dumps({"sub_steps": [{"id": "T9_s1", "instruction": "",
                               "files": ["src/a.py"]}]}),
    json.dumps({"sub_steps": [{"id": "T9_s2", "instruction": "i",
                               "files": ["src/a.py"]}]}),
])
def test_decompose_ticket_malformed_returns_none(seams, monkeypatch, tmp_path,
                                                 bad_reply):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: bad_reply)
    assert harness.decompose_ticket(_cfg(), tmp_path, _ticket()) is None


# --------------------------------------------------------------------------
# build_substep_prompt: the minimal slice
# --------------------------------------------------------------------------

def test_build_substep_prompt_carries_only_the_minimal_slice(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A_CONTENT = 1\n", encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text("B_CONTENT = 2\n", encoding="utf-8")
    ticket = _ticket()
    substep = {"id": "T9_s1", "instruction": "parse the input lines",
               "files": ["src/a.py"], "line_range": "lines 5-9"}
    msgs = harness.build_substep_prompt(_cfg(), tmp_path, ticket, substep)
    user = msgs[1]["content"]
    assert "A_CONTENT" in user
    assert "B_CONTENT" not in user          # the other scope file is withheld
    assert "parse the input lines" in user
    assert "lines 5-9" in user
    assert "T9_s1" in user


def test_build_substep_prompt_folds_in_prior_summary(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    substep = {"id": "T9_s1", "instruction": "do X", "files": ["src/a.py"],
               "line_range": ""}
    msgs = harness.build_substep_prompt(
        _cfg(), tmp_path, _ticket(), substep, prior_summary="PRIOR FAILURE NOTES")
    assert "PRIOR FAILURE NOTES" in msgs[1]["content"]


# --------------------------------------------------------------------------
# execute_ticket: the budget + stall triggers
# --------------------------------------------------------------------------

def _fake_run_verify_pass(monkeypatch, fail=False, fail_first=False):
    """Fake runner: pytest verify results are scripted; git commands short
    circuit to success so tmp_path never needs to be a repo."""
    real_run = harness.run_cmd
    calls = {"n": 0}

    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        if shell and "pytest" in str(cmd):
            calls["n"] += 1
            if fail or (fail_first and calls["n"] == 1):
                return 1, "1 failed in 0.01s"
            return 0, "2 passed in 0.01s"
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            return 0, ""
        return real_run(cmd, cwd=cwd, shell=shell, timeout=timeout, env=env)

    monkeypatch.setattr(harness, "run_cmd", fake_run)


def test_execute_ticket_budget_gate_decomposes(tmp_path, seams, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A_CONTENT = 1\n", encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text("B_CONTENT = 2\n", encoding="utf-8")
    # the pre-check verify fails so the budget gate is what decides
    _fake_run_verify_pass(monkeypatch, fail_first=True)
    cfg = _cfg()
    cfg["escalation"]["max_implementer_tokens"] = 50  # tiny budget -> trigger
    prompts = []

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        prompts.append(messages)
        if "Decompose it into" in text:
            return SUBSTEP_JSON
        return '<file path="src/a.py">\nA = 1\n</file>\n\n<file path="src/b.py">\nB = 2\n</file>'

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    ok, detail, attempts = harness.execute_ticket(cfg, tmp_path, _ticket())
    assert ok is True
    assert "Decomposed" in detail or "sub-step" in detail
    slice_prompts = [m for m in prompts
                     if len(m) > 1
                     and "Sub-step T9_s" in str(m[1].get("content", ""))]
    assert len(slice_prompts) == 2  # both sub-steps ran, sequentially
    first_user = slice_prompts[0][1]["content"]
    assert "lines 1-20" in first_user
    # the minimal slice withholds the OTHER file of the first sub-step
    assert "B_CONTENT" not in first_user


def test_execute_ticket_stall_trigger_decomposes(tmp_path, seams, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A = 0\n", encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text("B = 0\n", encoding="utf-8")
    # pre-check fails; only the post-decomposition full verify may pass
    _fake_run_verify_pass(monkeypatch, fail_first=True)
    cfg = _cfg()  # budget stays 16000: only the stall trigger can fire
    state = {"impl_calls": 0}

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Decompose it into" in text:
            return json.dumps({"sub_steps": [
                {"id": "T9_s1", "instruction": "fix a", "files": ["src/a.py"],
                 "line_range": ""}]})
        if "Sub-step" in text:
            return '<file path="src/a.py">\nA = 1\n</file>'
        state["impl_calls"] += 1
        return "I will not output file blocks."

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    ok, detail, attempts = harness.execute_ticket(cfg, tmp_path, _ticket())
    assert ok is True
    assert "Decomposed" in detail or "sub-step" in detail
    assert state["impl_calls"] == 1  # the stalled first-temp attempt only
    assert any(a.get("passed") for a in attempts)


def test_execute_ticket_decomposition_failure_keeps_contract(tmp_path, seams,
                                                             monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A = 0\n", encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text("B = 0\n", encoding="utf-8")
    _fake_run_verify_pass(monkeypatch, fail=True)  # final verify never passes
    cfg = _cfg()
    cfg["escalation"]["max_implementer_tokens"] = 50

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Decompose it into" in text:
            return SUBSTEP_JSON
        return '<file path="src/a.py">\nA = 1\n</file>\n\n<file path="src/b.py">\nB = 2\n</file>'

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    ok, detail, attempts = harness.execute_ticket(cfg, tmp_path, _ticket())
    assert ok is False
    assert isinstance(detail, str)
    assert isinstance(attempts, list) and attempts