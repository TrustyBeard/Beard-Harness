"""v3.6 coverage augmentation: failure-injection tests for the defensive
branches of the new expansion-lifecycle / decomposition / telemetry /
scope-expansion code (T39-T43, ARCHITECTURE.md §16-§17).

These complement the feature red suites by driving the error paths the
happy-path specs never reach: planner/critic outages, malformed verdicts,
git and verify failures, stop/cutoff halts, and the dashboard
scope-expansion seam called directly (main thread, so the stdlib coverage
tracer - which only sees the main thread - actually records them).
Every assertion is deterministic; no test spawns a nested pytest or network.
"""
import json
import subprocess
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness


# --------------------------------------------------------------------------
# helpers / fixtures (self-contained; mirror the feature suites' conventions)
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


def _decompose_chat(monkeypatch, seams, payload):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: seams["chats"].append(a) or payload)


def _git_repo(tmp_path, extra_files=None):
    repo = tmp_path / "target"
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


GOOD_ARCH = "\n".join([
    "# Expanded Architecture", "",
    "## Overview", "The project greets and now also fares users.", "",
    "## Directory Layout", "src/ and tests/.", "",
    "## Data & Schema Contracts", "None.", "",
    "## Module Boundaries & Exact Function Signatures",
    "greet(name) -> str; farewell(name) -> str", "",
    "## Error Handling & Invariants", "Raises ValueError on empty name.", "",
    "## Testability Rules", "Pure functions; tmp_path only.", ""])

GOOD_MANIFEST = {"project_name": "demo", "tickets": [
    {"id": "T1", "title": "greet", "depends_on": [],
     "scope_files": ["src/greet.py"],
     "verify_cmd": ".venv/bin/python -m pytest tests/test_greet.py -q",
     "notes": "greet returns hello", "spec_refs": ["ARCHITECTURE.md"]}]}

EXPANSION_CHAT_OUT = (
    '<file path="ARCHITECTURE.md">\n' + GOOD_ARCH + "\n</file>\n"
    '<file path="tasks.json">\n' + json.dumps(GOOD_MANIFEST) + "\n</file>\n"
)


@pytest.fixture()
def target_repo(tmp_path):
    return _git_repo(tmp_path, extra_files={
        "ARCHITECTURE.md": "# Old\n\n## Overview\nOld overview.\n",
        "tasks.json": json.dumps({"project": "demo", "description": "d",
                                  "tickets": []}),
    })


# --------------------------------------------------------------------------
# telemetry ledger: defensive branches
# --------------------------------------------------------------------------

def test_record_telemetry_existing_entry_not_a_dict(tmp_path):
    (tmp_path / harness.ANALYTICS_FILE).write_text(
        json.dumps({"T1": "not-a-dict"}), encoding="utf-8")
    entry = harness.record_ticket_telemetry(tmp_path, "T1", prompt_tokens=5,
                                            completion_tokens=5,
                                            elapsed_sec=1.0, gpu_temp=None)
    assert entry["runs"] == 1  # the corrupt entry is replaced cleanly


def test_record_telemetry_keeps_existing_peak(tmp_path):
    harness.record_ticket_telemetry(tmp_path, "T1", prompt_tokens=1,
                                    completion_tokens=1, elapsed_sec=1.0,
                                    gpu_temp=90)
    entry = harness.record_ticket_telemetry(tmp_path, "T1", prompt_tokens=1,
                                            completion_tokens=1,
                                            elapsed_sec=1.0, gpu_temp=50)
    assert entry["peak_gpu_temp_c"] == 90  # a lower sample never lowers it


def test_record_telemetry_zero_elapsed_gives_zero_rate(tmp_path):
    entry = harness.record_ticket_telemetry(tmp_path, "T2", prompt_tokens=4,
                                            completion_tokens=6,
                                            elapsed_sec=0.0, gpu_temp=None)
    assert entry["tokens_per_sec"] == 0.0  # the elapsed==0 guard branch


# --------------------------------------------------------------------------
# estimate_prompt_tokens: scope-file reading branches
# --------------------------------------------------------------------------

def test_estimate_prompt_tokens_with_scope_files(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x" * 40, encoding="utf-8")
    est = harness.estimate_prompt_tokens("short", scope_files=["src/a.py"],
                                         root=tmp_path)
    assert est > harness.estimate_prompt_tokens("short")
    # a missing scope file is skipped without raising
    est2 = harness.estimate_prompt_tokens("short",
                                          scope_files=["src/missing.py"],
                                          root=tmp_path)
    assert est2 == harness.estimate_prompt_tokens("short")


def test_estimate_prompt_tokens_message_list():
    msgs = [{"role": "user", "content": "hello world"},
            "not-a-dict",  # skipped by the isinstance(m, dict) guard
            {"role": "assistant", "content": "hi"}]
    assert harness.estimate_prompt_tokens(msgs) > 0


def test_estimate_prompt_tokens_unreadable_file(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x" * 40, encoding="utf-8")

    def _boom(*a, **kw):
        raise OSError("denied")
    monkeypatch.setattr(Path, "read_text", _boom)
    # the scope file exists (is_file True) but reading it raises OSError,
    # which is swallowed; only the prompt text is counted
    est = harness.estimate_prompt_tokens("abcd", scope_files=["src/a.py"],
                                         root=tmp_path)
    assert est > 0


# --------------------------------------------------------------------------
# decompose_ticket: malformed-verdict branches
# --------------------------------------------------------------------------

def test_decompose_ticket_no_json_verdict(tmp_path, seams, monkeypatch):
    _decompose_chat(monkeypatch, seams, "I cannot help with that.")
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_planner_exception(tmp_path, seams, monkeypatch):
    def _boom(*a, **kw):
        raise RuntimeError("planner offline")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_substeps_not_list(tmp_path, seams, monkeypatch):
    _decompose_chat(monkeypatch, seams, '{"sub_steps": "not-a-list"}')
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_step_not_dict(tmp_path, seams, monkeypatch):
    bad = json.dumps({"sub_steps": ["not-a-dict"]})
    _decompose_chat(monkeypatch, seams, bad)
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_bad_substep_id(tmp_path, seams, monkeypatch):
    # the id must be ^T\d+_s\d+$ AND match the sequential position
    bad = json.dumps({"sub_steps": [{"id": "WRONG_s9", "instruction": "x",
                                     "files": ["src/feature.py"]}]})
    _decompose_chat(monkeypatch, seams, bad)
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_rejects_out_of_scope_files(tmp_path, seams,
                                                     monkeypatch):
    out = json.dumps({"sub_steps": [{"id": "T39_s1", "instruction": "do it",
                                     "files": ["src/other.py"]}]})
    _decompose_chat(monkeypatch, seams, out)
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_empty_instruction(tmp_path, seams, monkeypatch):
    out = json.dumps({"sub_steps": [{"id": "T39_s1", "instruction": "  ",
                                     "files": ["src/feature.py"]}]})
    _decompose_chat(monkeypatch, seams, out)
    assert harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket()) is None


def test_decompose_ticket_accepts_valid_plan(tmp_path, seams, monkeypatch):
    out = json.dumps({"sub_steps": [
        {"id": "T39_s1", "instruction": "first", "files": ["src/feature.py"],
         "line_range": "1-10"},
        {"id": "T39_s2", "instruction": "second", "files": ["src/feature.py"],
         "line_range": ""}]})
    _decompose_chat(monkeypatch, seams, out)
    steps = harness.decompose_ticket(_cfg(), tmp_path, _plan_ticket())
    assert [s["id"] for s in steps] == ["T39_s1", "T39_s2"]


# --------------------------------------------------------------------------
# build_substep_prompt: prior-failure summary + line-range branches
# --------------------------------------------------------------------------

def test_build_substep_prompt_includes_prior_summary(tmp_path):
    ticket = _plan_ticket()
    step = {"id": "T39_s2", "instruction": "second",
            "files": ["src/feature.py"], "line_range": "5-9"}
    msgs = harness.build_substep_prompt(_cfg(), tmp_path, ticket, step,
                                        prior_summary="prior failure text")
    assert "prior failure text" in str(msgs[-1]["content"])
    assert "Focus on 5-9." in str(msgs[-1]["content"])


def test_build_substep_prompt_new_file_placeholder(tmp_path):
    # a sub-step file that does not exist yet is rendered as "# New file"
    step = {"id": "T39_s1", "instruction": "create it",
            "files": ["src/brand_new.py"], "line_range": ""}
    msgs = harness.build_substep_prompt(_cfg(), tmp_path, _plan_ticket(), step)
    assert "# New file" in str(msgs[-1]["content"])
    assert "Focus on" not in str(msgs[-1]["content"])  # no line_range hint


# --------------------------------------------------------------------------
# _run_substeps: the surgical execution branches
# --------------------------------------------------------------------------

def _substep_scaffold(tmp_path):
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "feature.py").write_text(
        "def calculate():\n    return 0\n", encoding="utf-8")
    return {"id": "T39_s1", "instruction": "make calculate return 42",
            "files": ["src/feature.py"], "line_range": "1-2"}


def _stub_substep_seams(monkeypatch, verify_rc=0,
                        verify_out="1 passed in 0.01s", commit=(True, "ok")):
    monkeypatch.setattr(harness, "ensure_server", lambda cfg, role, **kw: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "thermal_guard", lambda cfg: None)
    monkeypatch.setattr(harness, "runtime_stop_requested", lambda cfg=None: False)
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, ticket, timeout=180: (verify_rc, verify_out))
    monkeypatch.setattr(harness, "commit_scope",
                        lambda wt, ticket, message=None, timeout=180,
                        manifest_data=None, result_summary="": commit)


def test_run_substeps_happy_path_fills_telemetry(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<file path="src/feature.py">\n'
                        "def calculate():\n    return 42\n</file>")
    tok = {"prompt": 0, "completion": 0}
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [_substep_scaffold(tmp_path)],
        reason="test", tok=tok)
    assert ok is True
    assert "Decomposed into 1 sub-step(s)" in detail
    assert tok["prompt"] > 0 and tok["completion"] > 0
    assert attempts[-1]["passed"] is True


def test_run_substeps_no_file_block_records_failure(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch, verify_rc=1, verify_out="1 failed in 0.01s")
    step = _substep_scaffold(tmp_path)
    step["files"] = ["src/feature.py", "src/extra.py"]  # defeats the 1-file fallback
    monkeypatch.setattr(harness, "chat_completion", lambda *a, **kw: "no blocks here")
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [step])
    assert ok is False
    assert any("no valid <file> blocks" in a["output"] for a in attempts)


def test_run_substeps_syntax_error_records_failure(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch, verify_rc=1, verify_out="1 failed in 0.01s")
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<file path="src/feature.py">\n'
                        "def calculate(:\n    return 42\n</file>")
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [_substep_scaffold(tmp_path)])
    assert ok is False
    assert any("SyntaxError" in a["output"] for a in attempts)


def test_run_substeps_non_python_file_skips_syntax_gate(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch)
    step = _substep_scaffold(tmp_path)
    step["files"] = ["src/notes.txt"]
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<file path="src/notes.txt">\nhello\n</file>')
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [step])
    assert ok is True  # a .txt file is written without a syntax gate


def test_run_substeps_halts_on_stop_requested(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch)
    monkeypatch.setattr(harness, "runtime_stop_requested", lambda cfg=None: True)
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [_substep_scaffold(tmp_path)])
    assert ok is False
    assert "Halted during sub-step execution." in detail


def test_run_substeps_commit_failure_reports(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch, commit=(False, "nothing staged"))
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<file path="src/feature.py">\n'
                        "def calculate():\n    return 42\n</file>")
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [_substep_scaffold(tmp_path)])
    assert ok is False
    assert "VERIFY PASSED BUT COMMIT FAILED" in detail


def test_run_substeps_verify_failure_reports(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch, verify_rc=1, verify_out="1 failed in 0.01s")
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<file path="src/feature.py">\n'
                        "def calculate():\n    return 42\n</file>")
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, _plan_ticket(), [_substep_scaffold(tmp_path)])
    assert ok is False


# --------------------------------------------------------------------------
# plan_expansion(cfg, wt_dir, manifest_data, round_num)
# --------------------------------------------------------------------------

def _plan_chat_payload(**over):
    p = {"done_expanding": False, "roadmap_md": "# Roadmap\nnext milestone\n",
         "tickets": [_plan_ticket()]}
    p.update(over)
    return json.dumps(p)


def test_plan_expansion_reads_arch_and_report(tmp_path, seams, monkeypatch):
    (tmp_path / "ARCHITECTURE.md").write_text("# Arch head\n", encoding="utf-8")
    (tmp_path / harness.REPORT_FILENAME).write_text("report tail body",
                                                     encoding="utf-8")
    _decompose_chat(monkeypatch, seams, _plan_chat_payload())
    plan = harness.plan_expansion(_cfg(), tmp_path, _manifest([{"id": "T1"}]), 1)
    assert plan["done_expanding"] is False
    assert plan["roadmap"].startswith("# Roadmap")
    assert (tmp_path / harness.EXPANSION_ROADMAP_FILE).is_file()
    prompt = str(seams["chats"][0][2][0]["content"])  # (url, model, messages)
    assert "report tail body" in prompt  # the report tail reached the planner
    assert "Arch head" in prompt          # and the architecture head


def test_plan_expansion_no_json_saturates(tmp_path, seams, monkeypatch):
    _decompose_chat(monkeypatch, seams, "sorry, no plan today")
    plan = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 1)
    assert plan == {"done_expanding": True, "tickets": [], "roadmap": ""}


def test_plan_expansion_done_expanding_saturates(tmp_path, seams, monkeypatch):
    _decompose_chat(monkeypatch, seams, '{"done_expanding": true}')
    plan = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 1)
    assert plan["done_expanding"] is True and plan["tickets"] == []


def test_plan_expansion_tickets_not_list_coerced(tmp_path, seams, monkeypatch):
    _decompose_chat(monkeypatch, seams,
                    '{"done_expanding": false, "tickets": "nope", "roadmap_md": ""}')
    plan = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 1)
    assert plan["done_expanding"] is False
    assert plan["tickets"] == []  # a non-list tickets field is coerced to []
    assert not (tmp_path / harness.EXPANSION_ROADMAP_FILE).exists()


def test_plan_expansion_planner_outage_saturates(tmp_path, seams, monkeypatch):
    def _boom(*a, **kw):
        raise RuntimeError("planner offline")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    plan = harness.plan_expansion(_cfg(), tmp_path, _manifest(), 1)
    assert plan == {"done_expanding": True, "tickets": [], "roadmap": ""}


# --------------------------------------------------------------------------
# _expansion_critique(cfg, revised)
# --------------------------------------------------------------------------

def _stub_critique(monkeypatch, verdict):
    monkeypatch.setattr(harness, "ensure_server", lambda cfg, role, **kw: None)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: json.dumps({"verdict": verdict,
                                                     "notes": "x"}))


@pytest.mark.parametrize("verdict", ["accept", "revise", "split"])
def test_expansion_critique_returns_known_verdict(monkeypatch, verdict):
    _stub_critique(monkeypatch, verdict)
    assert harness._expansion_critique(_cfg(), [_plan_ticket()]) == verdict


def test_expansion_critique_unknown_verdict_is_none(monkeypatch):
    _stub_critique(monkeypatch, "banana")
    assert harness._expansion_critique(_cfg(), [_plan_ticket()]) is None


def test_expansion_critique_no_json_is_none(tmp_path, seams, monkeypatch):
    _decompose_chat(monkeypatch, seams, "no json")
    assert harness._expansion_critique(_cfg(), [_plan_ticket()]) is None


def test_expansion_critique_exception_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "ensure_server", lambda cfg, role, **kw: None)

    def _boom(*a, **kw):
        raise RuntimeError("x")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    assert harness._expansion_critique(_cfg(), [_plan_ticket()]) is None


# --------------------------------------------------------------------------
# validate_expansion_plan(new_tickets, manifest_data, cfg) -> (errors, revised)
# --------------------------------------------------------------------------

def _validate(new_tickets, monkeypatch, manifest=None, cfg=None,
             verdict="accept"):
    _stub_critique(monkeypatch, verdict)
    return harness.validate_expansion_plan(
        new_tickets,
        manifest if manifest is not None else _manifest([{"id": "T1"}]),
        cfg or _cfg())


def test_validate_plan_accepts_valid(monkeypatch):
    errors, revised = _validate([_plan_ticket()], monkeypatch)
    assert errors == []
    assert len(revised) == 1
    assert revised[0]["id"] == "T39"


def test_validate_plan_ticket_not_dict(monkeypatch):
    errors, revised = _validate(["nope"], monkeypatch)
    assert errors == ["plan ticket 0: must be an object"]
    assert revised == []


def test_validate_plan_missing_id(monkeypatch):
    errors, _ = _validate([{"title": "no id here"}], monkeypatch)
    assert any("invalid" in e and "None" in e for e in errors)


def test_validate_plan_bad_id_pattern(monkeypatch):
    errors, _ = _validate([_plan_ticket(id="X1")], monkeypatch)
    assert any("invalid" in e and "X1" in e for e in errors)


def test_validate_plan_duplicate_existing_id(monkeypatch):
    errors, _ = _validate([_plan_ticket(id="T1")], monkeypatch)
    assert any("duplicate id" in e for e in errors)


def test_validate_plan_duplicate_within_plan(monkeypatch):
    errors, _ = _validate([_plan_ticket(id="T39"), _plan_ticket(id="T39")],
                          monkeypatch)
    assert sum("duplicate id" in e for e in errors) == 1


def test_validate_plan_scope_files_not_list(monkeypatch):
    errors, _ = _validate([_plan_ticket(scope_files="src/a.py")], monkeypatch)
    assert any("scope_files must be a non-empty list" in e for e in errors)


def test_validate_plan_scope_files_empty(monkeypatch):
    errors, _ = _validate([_plan_ticket(scope_files=[])], monkeypatch)
    assert any("scope_files must be a non-empty list" in e for e in errors)


def test_validate_plan_scope_files_blank_entry(monkeypatch):
    errors, _ = _validate([_plan_ticket(scope_files=["   "])], monkeypatch)
    assert any("scope_files must be a non-empty list" in e for e in errors)


def test_validate_plan_scope_overlap(monkeypatch):
    errors, _ = _validate(
        [_plan_ticket(id="T39", scope_files=["src/a.py"]),
         _plan_ticket(id="T40", scope_files=["src/a.py"])], monkeypatch)
    assert any("overlap" in e for e in errors)


def test_validate_plan_bad_verify_cmd(monkeypatch):
    errors, _ = _validate([_plan_ticket(verify_cmd="make test")], monkeypatch)
    assert any("verify_cmd must start with" in e for e in errors)


def test_validate_plan_verify_cmd_missing_q(monkeypatch):
    errors, _ = _validate(
        [_plan_ticket(verify_cmd=".venv/bin/python -m pytest tests/test_x.py")],
        monkeypatch)
    assert any("verify_cmd must start with" in e for e in errors)


def test_validate_plan_verify_cmd_no_tests_dir(monkeypatch):
    errors, _ = _validate(
        [_plan_ticket(verify_cmd=".venv/bin/python -m pytest src/test_x.py -q")],
        monkeypatch)
    assert any("verify_cmd must start with" in e for e in errors)


def test_validate_plan_depends_on_not_list(monkeypatch):
    errors, _ = _validate([_plan_ticket(depends_on="T1")], monkeypatch)
    assert any("depends_on must be a list" in e for e in errors)


def test_validate_plan_depends_on_unknown(monkeypatch):
    errors, _ = _validate([_plan_ticket(id="T39", depends_on=["T99"])],
                          monkeypatch)
    assert any("depends_on unknown id" in e for e in errors)


def test_validate_plan_dependency_cycle(monkeypatch):
    errors, _ = _validate(
        [_plan_ticket(id="T39", depends_on=["T40"], scope_files=["src/a.py"]),
         _plan_ticket(id="T40", depends_on=["T39"], scope_files=["src/b.py"])],
        monkeypatch)
    assert any("dependency cycle" in e for e in errors)


def test_validate_plan_splits_oversized_test_count(monkeypatch):
    errors, revised = _validate([_plan_ticket(test_count=40)], monkeypatch)
    assert errors == []
    steps = revised[0]["sub_steps"]
    assert [s["id"] for s in steps] == ["T39_s1", "T39_s2"]
    assert revised[0]["id"] == "T39"  # the manifest-visible id is preserved


def test_validate_plan_splits_oversized_notes(monkeypatch):
    errors, revised = _validate([_plan_ticket(notes="x" * 1300)], monkeypatch)
    assert errors == []
    assert len(revised[0]["sub_steps"]) == 2


def test_validate_plan_split_verdict_lowers_the_bar(monkeypatch):
    # test_count=8 is fine under the default bar (12) but bloated under 'split'
    errors, revised = _validate([_plan_ticket(test_count=8)], monkeypatch,
                                verdict="split")
    assert errors == []
    assert len(revised[0]["sub_steps"]) == 2


def test_validate_plan_no_bloat_keeps_flat(monkeypatch):
    errors, revised = _validate([_plan_ticket(test_count=8)], monkeypatch)
    assert errors == []
    assert "sub_steps" not in revised[0]


def test_split_plan_ticket_shape():
    steps = harness._split_plan_ticket(_plan_ticket(id="T39"))
    assert [s["id"] for s in steps] == ["T39_s1", "T39_s2"]
    assert all(s["files"] == ["src/feature.py"] for s in steps)
    assert all(s["line_range"] == "" for s in steps)
    assert "T39" in steps[0]["instruction"] and "T39" in steps[1]["instruction"]


def test_plan_has_cycle():
    assert harness._plan_has_cycle({"A": ["B"], "B": ["A"]}) is True
    assert harness._plan_has_cycle({"A": ["B"], "B": []}) is False
    assert harness._plan_has_cycle({}) is False
    assert harness._plan_has_cycle({"A": ["B"], "B": ["C"], "C": []}) is False


# --------------------------------------------------------------------------
# commit_expansion_red_tests(cfg, wt_dir, round_num, tickets)
# --------------------------------------------------------------------------

_VALID_TEST_SRC = "def test_feature():\n    assert calculate() == 42\n"


def _make_run_cmd(collect=(0, "1 collected in 0.01s"), add=(0, "ok"),
                  commit=(0, "ok")):
    def _run(cmd, cwd=None, shell=False, timeout=180, env=None):
        joined = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        if "--collect-only" in joined:
            return collect
        if isinstance(cmd, (list, tuple)) and "add" in cmd:
            return add
        if isinstance(cmd, (list, tuple)) and "commit" in cmd:
            return commit
        return (0, "")
    return _run


def test_commit_expansion_red_tests_success(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_run_cmd())
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _VALID_TEST_SRC)
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is True
    assert res["written"] == ["tests/test_feature.py"]
    assert (tmp_path / "tests" / "test_feature.py").is_file()


def test_commit_expansion_red_tests_strips_fences(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_run_cmd())
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: "```python\n" + _VALID_TEST_SRC + "```")
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is True
    content = (tmp_path / "tests" / "test_feature.py").read_text(encoding="utf-8")
    assert "```" not in content  # the markdown fence was stripped
    assert content.startswith("def test_feature")


def test_commit_expansion_red_tests_planner_outage(tmp_path, seams, monkeypatch):
    def _boom(*a, **kw):
        raise RuntimeError("offline")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is False
    assert any("planner unavailable" in e for e in res["errors"])


def test_commit_expansion_red_tests_invalid_source(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_run_cmd())
    monkeypatch.setattr(harness, "chat_completion", lambda *a, **kw: "print('hi')")
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is False
    assert any("no test_* functions" in e for e in res["errors"])


def test_commit_expansion_red_tests_collect_gate_fails(tmp_path, seams,
                                                        monkeypatch):
    monkeypatch.setattr(harness, "run_cmd",
                        _make_run_cmd(collect=(1, "collection error")))
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _VALID_TEST_SRC)
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is False
    assert any("collect-only gate failed" in e for e in res["errors"])


def test_commit_expansion_red_tests_git_add_fails(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_run_cmd(add=(1, "add err")))
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _VALID_TEST_SRC)
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is False
    assert any("git add failed" in e for e in res["errors"])


def test_commit_expansion_red_tests_git_commit_fails(tmp_path, seams,
                                                      monkeypatch):
    monkeypatch.setattr(harness, "run_cmd",
                        _make_run_cmd(commit=(1, "commit err")))
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _VALID_TEST_SRC)
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1,
                                             [_plan_ticket()])
    assert res["ok"] is False
    assert any("git commit failed" in e for e in res["errors"])


def test_commit_expansion_red_tests_no_tickets(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_run_cmd())
    res = harness.commit_expansion_red_tests(_cfg(), tmp_path, 1, [])
    assert res["ok"] is False
    assert "no test files were authored" in res["errors"]


# --------------------------------------------------------------------------
# _scan_expansion_tests(cfg, wt_dir, tickets)
# --------------------------------------------------------------------------

def _scan_scaffold(tmp_path, test_src=_VALID_TEST_SRC,
                   scope_src="def calculate():\n    return 42\n"):
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_feature.py").write_text(test_src,
                                                         encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "feature.py").write_text(scope_src, encoding="utf-8")


def _scan_ticket():
    return _plan_ticket(scope_files=["src/feature.py"])


def test_scan_expansion_tests_clean(tmp_path, monkeypatch):
    _scan_scaffold(tmp_path)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "1 passed in 0.01s"))
    res = harness._scan_expansion_tests(_cfg(), tmp_path, [_scan_ticket()])
    assert res["ok"] is True and res["issues"] == [] and res["retried"] is False


def test_scan_flags_trivial_assertion(tmp_path, monkeypatch):
    _scan_scaffold(tmp_path,
                   test_src="def test_feature():\n    assert True\n"
                            "    assert calculate() == 42\n")
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "1 passed in 0.01s"))
    res = harness._scan_expansion_tests(_cfg(), tmp_path, [_scan_ticket()])
    assert res["ok"] is False
    assert any("trivial assertion" in i for i in res["issues"])


def test_scan_flags_syntax_error_in_scope_file(tmp_path, monkeypatch):
    _scan_scaffold(tmp_path, scope_src="def broken(:\n    pass\n")
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "1 passed in 0.01s"))
    res = harness._scan_expansion_tests(_cfg(), tmp_path, [_scan_ticket()])
    assert res["ok"] is False
    assert any("syntax error" in i for i in res["issues"])


def test_scan_flags_unexercised_public_function(tmp_path, monkeypatch):
    _scan_scaffold(tmp_path, scope_src="def calculate():\n    return 42\n\n"
                                        "def unused_helper():\n    pass\n")
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "1 passed in 0.01s"))
    res = harness._scan_expansion_tests(_cfg(), tmp_path, [_scan_ticket()])
    assert res["ok"] is False
    assert any("unused_helper" in i and "not exercised" in i
               for i in res["issues"])


def test_scan_flags_skipped_tests(tmp_path, monkeypatch):
    _scan_scaffold(tmp_path)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "3 skipped in 0.01s"))
    res = harness._scan_expansion_tests(_cfg(), tmp_path, [_scan_ticket()])
    assert res["ok"] is False
    assert any("skipped" in i for i in res["issues"])


# --------------------------------------------------------------------------
# _harden_expansion_tests(cfg, wt_dir, tickets, issues)
# --------------------------------------------------------------------------

def test_harden_rewrites_flagged_file(tmp_path, seams, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_feature.py").write_text(
        "def test_feature():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _VALID_TEST_SRC)
    assert harness._harden_expansion_tests(
        _cfg(), tmp_path, [_plan_ticket()], ["trivial assertion"]) is True
    content = (tmp_path / "tests" / "test_feature.py").read_text(encoding="utf-8")
    assert "assert calculate() == 42" in content


def test_harden_malformed_rewrite_keeps_file(tmp_path, seams, monkeypatch):
    (tmp_path / "tests").mkdir()
    orig = "def test_feature():\n    assert True\n"
    (tmp_path / "tests" / "test_feature.py").write_text(orig, encoding="utf-8")
    monkeypatch.setattr(harness, "chat_completion", lambda *a, **kw: "print('hi')")
    assert harness._harden_expansion_tests(
        _cfg(), tmp_path, [_plan_ticket()], ["x"]) is False
    assert (tmp_path / "tests" / "test_feature.py").read_text(
        encoding="utf-8") == orig  # a malformed rewrite never replaces a real file


def test_harden_empty_reply_keeps_file(tmp_path, seams, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_feature.py").write_text(
        "def test_feature():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(harness, "chat_completion", lambda *a, **kw: "")
    assert harness._harden_expansion_tests(
        _cfg(), tmp_path, [_plan_ticket()], ["x"]) is False


def test_harden_exception_returns_false(tmp_path, monkeypatch):
    def _boom(cfg, role, **kw):
        raise RuntimeError("server down")
    monkeypatch.setattr(harness, "ensure_server", _boom)
    assert harness._harden_expansion_tests(
        _cfg(), tmp_path, [_plan_ticket()], ["x"]) is False


def test_harden_dedupes_same_test_file(tmp_path, seams, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_feature.py").write_text(
        "def test_feature():\n    assert True\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: calls.append(1) or _VALID_TEST_SRC)
    harness._harden_expansion_tests(
        _cfg(), tmp_path, [_plan_ticket(id="T39"), _plan_ticket(id="T40")],
        ["x"])
    assert len(calls) == 1  # the second ticket's identical rel is skipped


# --------------------------------------------------------------------------
# review_expansion_tests(cfg, wt_dir, tickets)
# --------------------------------------------------------------------------

def test_review_expansion_tests_ok_skips_harden(monkeypatch):
    monkeypatch.setattr(harness, "_scan_expansion_tests",
                        lambda cfg, wt, tickets: {"ok": True, "issues": [],
                                                  "retried": False})

    def _no_harden(*a, **kw):
        raise AssertionError("harden must not run on a clean scan")
    monkeypatch.setattr(harness, "_harden_expansion_tests", _no_harden)
    res = harness.review_expansion_tests(_cfg(), "/tmp", [_plan_ticket()])
    assert res["ok"] is True and res["retried"] is False


def test_review_expansion_tests_hardens_and_rescans(monkeypatch):
    calls = {"scan": 0}

    def fake_scan(cfg, wt, tickets):
        calls["scan"] += 1
        if calls["scan"] == 1:
            return {"ok": False, "issues": ["trivial assertion"],
                    "retried": False}
        return {"ok": True, "issues": [], "retried": False}
    monkeypatch.setattr(harness, "_scan_expansion_tests", fake_scan)
    monkeypatch.setattr(harness, "_harden_expansion_tests",
                        lambda cfg, wt, tickets, issues: True)
    res = harness.review_expansion_tests(_cfg(), "/tmp", [_plan_ticket()])
    assert res["ok"] is True and res["retried"] is True
    assert calls["scan"] == 2


def test_review_expansion_tests_harden_fails(monkeypatch):
    monkeypatch.setattr(harness, "_scan_expansion_tests",
                        lambda cfg, wt, tickets: {"ok": False, "issues": ["x"],
                                                  "retried": False})
    monkeypatch.setattr(harness, "_harden_expansion_tests",
                        lambda cfg, wt, tickets, issues: False)
    res = harness.review_expansion_tests(_cfg(), "/tmp", [_plan_ticket()])
    assert res["ok"] is False and res["retried"] is False


# --------------------------------------------------------------------------
# run_expansion_ticket(cfg, wt_dir, ticket, round_num)
# --------------------------------------------------------------------------

def _make_wt_run_cmd(worktree_add=(0, "ok"), merge=(0, "ok"), remove=(0, "ok"),
                     branch_del=(0, "ok")):
    def _run(cmd, cwd=None, timeout=180, **kw):
        joined = " ".join(str(c) for c in cmd) if isinstance(cmd, (list, tuple)) \
            else str(cmd)
        if "worktree add" in joined:
            return worktree_add
        if "merge" in joined:
            return merge
        if "worktree remove" in joined:
            return remove
        if "branch -D" in joined:
            return branch_del
        return (0, "")
    return _run


def test_run_expansion_ticket_worktree_isolation_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd",
                        _make_wt_run_cmd(worktree_add=(1, "no worktree")))
    res = harness.run_expansion_ticket(_cfg(), tmp_path, _plan_ticket(), 1)
    assert res["ok"] is False
    assert "worktree isolation failed" in res["detail"]


def test_run_expansion_ticket_success(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_wt_run_cmd())
    monkeypatch.setattr(harness, "execute_ticket",
                        lambda cfg, wt, ticket: (True, "done", []))
    res = harness.run_expansion_ticket(_cfg(), tmp_path, _plan_ticket(), 1)
    assert res["ok"] is True
    assert res["detail"] == "done"


def test_run_expansion_ticket_merge_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_wt_run_cmd(merge=(1, "conflict")))
    monkeypatch.setattr(harness, "execute_ticket",
                        lambda cfg, wt, ticket: (True, "done", []))
    res = harness.run_expansion_ticket(_cfg(), tmp_path, _plan_ticket(), 1)
    assert res["ok"] is False
    assert "merge failed" in res["detail"]


def test_run_expansion_ticket_stalled_discards_branch(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_wt_run_cmd())
    monkeypatch.setattr(harness, "execute_ticket",
                        lambda cfg, wt, ticket: (False, "stalled", []))
    res = harness.run_expansion_ticket(_cfg(), tmp_path, _plan_ticket(), 1)
    assert res["ok"] is False
    assert res["detail"] == "stalled"


def test_run_expansion_ticket_crash_is_contained(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_wt_run_cmd())

    def _boom(cfg, wt, ticket):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(harness, "execute_ticket", _boom)
    res = harness.run_expansion_ticket(_cfg(), tmp_path, _plan_ticket(), 1)
    assert res["ok"] is False
    assert "expansion ticket crashed" in res["detail"]


def test_run_expansion_ticket_uses_substeps(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_cmd", _make_wt_run_cmd())
    seen = {}

    def _fake_substeps(cfg, wt, ticket, sub_steps, reason=""):
        seen["sub_steps"] = sub_steps
        return (True, "sub ok", [])
    monkeypatch.setattr(harness, "_run_substeps", _fake_substeps)
    ticket = _plan_ticket(sub_steps=[{"id": "T39_s1"}])
    res = harness.run_expansion_ticket(_cfg(), tmp_path, ticket, 1)
    assert res["ok"] is True
    assert seen["sub_steps"] == [{"id": "T39_s1"}]


# --------------------------------------------------------------------------
# run_expansion_round(cfg, wt_dir, manifest_data, round_num)
# --------------------------------------------------------------------------

def _stub_round_pipeline(monkeypatch, plan=None, validate=None, commit=None,
                         ticket_res=None, review=None, cutoff=False):
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: cutoff)
    monkeypatch.setattr(harness, "run_cmd",
                        lambda cmd, cwd=None, timeout=180, **kw: (0, "abc1234"))
    monkeypatch.setattr(harness, "plan_expansion",
                        lambda cfg, wt, md, rn: plan if plan is not None else {
                            "done_expanding": False,
                            "tickets": [_plan_ticket()], "roadmap": ""})
    monkeypatch.setattr(harness, "validate_expansion_plan",
                        lambda nt, md, cfg: validate if validate is not None
                        else ([], [_plan_ticket()]))
    monkeypatch.setattr(harness, "commit_expansion_red_tests",
                        lambda cfg, wt, rn, t: commit if commit is not None else {
                            "ok": True, "written": ["tests/test_feature.py"],
                            "errors": []})
    monkeypatch.setattr(harness, "run_expansion_ticket",
                        lambda cfg, wt, t, rn: ticket_res if ticket_res is not None
                        else {"ok": True, "detail": "done", "branch": "b",
                              "attempts": []})
    monkeypatch.setattr(harness, "review_expansion_tests",
                        lambda cfg, wt, t: review if review is not None else {
                            "ok": True, "issues": [], "retried": False})


def test_run_expansion_round_disabled(tmp_path):
    cfg = _cfg(expansion={"enabled": False, "rounds_max": 4})
    assert harness.run_expansion_round(cfg, tmp_path, _manifest(), 1) == []


def test_run_expansion_round_polish_only(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    cfg = _cfg(polish_only=True, expansion={"enabled": True, "rounds_max": 4})
    assert harness.run_expansion_round(cfg, tmp_path, _manifest(), 1) == []


def test_run_expansion_round_past_cutoff(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: True)
    cfg = _cfg(expansion={"enabled": True, "rounds_max": 4})
    assert harness.run_expansion_round(cfg, tmp_path, _manifest(), 1) == []


def test_run_expansion_round_exceeds_max(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    cfg = _cfg(expansion={"enabled": True, "rounds_max": 4})
    assert harness.run_expansion_round(cfg, tmp_path, _manifest(), 99) == []


def test_run_expansion_round_saturation(tmp_path, monkeypatch):
    _stub_round_pipeline(monkeypatch,
                         plan={"done_expanding": True, "tickets": [],
                               "roadmap": ""})
    assert harness.run_expansion_round(_cfg(), tmp_path, _manifest(), 1) == []


def test_run_expansion_round_no_tickets_proposed(tmp_path, monkeypatch):
    _stub_round_pipeline(monkeypatch,
                         plan={"done_expanding": False, "tickets": [],
                               "roadmap": ""})
    assert harness.run_expansion_round(_cfg(), tmp_path, _manifest(), 1) == []


def test_run_expansion_round_review_rejects(tmp_path, monkeypatch):
    _stub_round_pipeline(monkeypatch, validate=(["bad ticket"], []))
    assert harness.run_expansion_round(_cfg(), tmp_path, _manifest(), 1) == []


def test_run_expansion_round_red_gate_fails(tmp_path, monkeypatch):
    _stub_round_pipeline(monkeypatch,
                         commit={"ok": False, "written": [],
                                 "errors": ["collect failed"]})
    assert harness.run_expansion_round(_cfg(), tmp_path, _manifest(), 1) == []


def test_run_expansion_round_full_happy_path(tmp_path, monkeypatch):
    _stub_round_pipeline(monkeypatch)
    manifest = _manifest([{"id": "T1", "status": "done"}])
    res = harness.run_expansion_round(_cfg(), tmp_path, manifest, 1)
    assert len(res) == 1 and res[0]["id"] == "T39"
    added = [t for t in manifest["tickets"] if t["id"] == "T39"]
    assert added and added[0]["status"] == "done"  # merged + marked done


def test_run_expansion_round_review_issues_recorded(tmp_path, monkeypatch):
    _stub_round_pipeline(monkeypatch,
                         review={"ok": False, "issues": ["trivial assertion"],
                                 "retried": False})
    res = harness.run_expansion_round(_cfg(), tmp_path, _manifest(), 1)
    assert len(res) == 1
    assert "review-issues" in res[0]["result"]


# --------------------------------------------------------------------------
# morning-report helpers (§17.2, T41): parsing, rendering, fallback, state
# --------------------------------------------------------------------------

def test_parse_categorized_items():
    raw = ("## Code Improvements & Refactoring\n"
           "\n"
           "- refactor the parser\n"
           "- split the compiler\n"
           "\n"
           "## Intuitively Missed Features\n"
           "- add caching\n"
           "## Visual & General UX Polish\n"
           "\n"
           "- dark mode\n"
           "- keyboard nav\n")
    items = harness._parse_categorized_items(raw)
    assert ("Code Improvements & Refactoring", "refactor the parser") in items
    assert len(items) == 5  # the blank lines are skipped, not counted


def test_parse_categorized_items_unknown_category_skipped():
    raw = ("## Random Stuff\n- item one\n"
           "## Code Improvements & Refactoring\n- item two\n")
    assert harness._parse_categorized_items(raw) == [
        ("Code Improvements & Refactoring", "item two")]


def test_parse_categorized_items_caps_at_five():
    raw = ("## Code Improvements & Refactoring\n"
           + "".join(f"- item {i}\n" for i in range(10)))
    assert len(harness._parse_categorized_items(raw)) == 5


def test_parse_categorized_items_empty():
    assert harness._parse_categorized_items("") == []
    assert harness._parse_categorized_items(None) == []


def test_render_next_step_items_groups_by_category():
    items = [("Code Improvements & Refactoring", "a"),
             ("Code Improvements & Refactoring", "b"),
             ("Visual & General UX Polish", "c")]
    out = harness._render_next_step_items(items)
    assert out == ("### Code Improvements & Refactoring\n- a\n- b\n\n"
                   "### Visual & General UX Polish\n- c")


def test_fallback_next_step_items_from_candidates():
    candidates = [{"id": "T1", "status": "blocked", "result": "local error"},
                  {"id": "T2", "status": "open", "result": ""}]
    items = harness._fallback_next_step_items(candidates)
    assert len(items) == 2
    assert items[0][0] == harness.NEXT_STEP_CATEGORIES[0]
    assert "T1" in items[0][1]
    assert "(no result)" in items[1][1]  # an empty result is placeholdered


def test_fallback_next_step_items_generic_when_empty():
    items = harness._fallback_next_step_items([])
    assert len(items) == 1
    assert "Polish pass" in items[0][1]


def test_expansion_state_roundtrip_and_corruption(tmp_path):
    assert harness._load_expansion_state(tmp_path) == {"rounds": []}
    harness._save_expansion_state(tmp_path, {"rounds": [{"round": 1}]})
    assert harness._load_expansion_state(tmp_path) == {"rounds": [{"round": 1}]}
    # a corrupt or non-conforming file falls back to the empty state
    (tmp_path / harness.EXPANSION_STATE_FILE).write_text("{bad",
                                                         encoding="utf-8")
    assert harness._load_expansion_state(tmp_path) == {"rounds": []}
    (tmp_path / harness.EXPANSION_STATE_FILE).write_text('{"rounds": "no"}',
                                                         encoding="utf-8")
    assert harness._load_expansion_state(tmp_path) == {"rounds": []}


def test_append_report_lines_creates_then_appends(tmp_path):
    harness._append_report_lines(tmp_path, ["line one", "line two"])
    p = tmp_path / harness.REPORT_FILENAME
    assert p.read_text(encoding="utf-8") == "line one\nline two\n"
    harness._append_report_lines(tmp_path, ["line three"])
    assert p.read_text(encoding="utf-8") == "line one\nline two\n\nline three\n"


def test_append_round_trace(tmp_path):
    entry = {"base_sha": "abc123",
             "stages": {"plan": "ok", "review": "ok", "act": "ok",
                        "test": "ok", "review_tests": "ok"}}
    harness._append_round_trace(tmp_path, entry, 2)
    text = (tmp_path / harness.REPORT_FILENAME).read_text(encoding="utf-8")
    assert "### expansion_round_2_base abc123" in text
    assert "- plan: ok" in text
    assert "- review_tests: ok" in text


# --------------------------------------------------------------------------
# _build_next_step_prompt + write_morning_report
# --------------------------------------------------------------------------

def test_build_next_step_prompt_uses_planner(tmp_path, seams, monkeypatch):
    (tmp_path / "LESSONS.md").write_text("- keep tests hermetic\n",
                                         encoding="utf-8")
    manifest = _manifest([{"id": "T1", "status": "blocked",
                           "result": "local err"}])
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw:
                        "## Code Improvements & Refactoring\n- refactor X\n")
    prompt = harness._build_next_step_prompt(_cfg(), tmp_path, manifest)
    assert prompt.startswith("CLINE_PROMPT")
    assert "refactor X" in prompt


def test_build_next_step_prompt_fallback_on_outage(tmp_path, seams, monkeypatch):
    manifest = _manifest([{"id": "T1", "status": "blocked",
                           "result": "local err"}])

    def _boom(*a, **kw):
        raise RuntimeError("offline")
    monkeypatch.setattr(harness, "chat_completion", _boom)
    prompt = harness._build_next_step_prompt(_cfg(), tmp_path, manifest)
    assert prompt.startswith("CLINE_PROMPT")
    assert "T1" in prompt  # the deterministic fallback references the ticket


def test_build_next_step_prompt_no_open_tickets(tmp_path, seams, monkeypatch):
    manifest = _manifest([{"id": "T1", "status": "done", "result": "x"}])
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw:
                        "## Code Improvements & Refactoring\n- polish Y\n")
    prompt = harness._build_next_step_prompt(_cfg(), tmp_path, manifest)
    assert "polish Y" in prompt  # the "- (no open tickets)" blob still works


def test_build_next_step_prompt_unreadable_lessons(tmp_path, seams, monkeypatch):
    # a LESSONS.md that cannot be read degrades to no lessons, never raises
    (tmp_path / "LESSONS.md").write_text("- keep tests hermetic\n",
                                         encoding="utf-8")

    def _boom(self, *a, **kw):
        raise OSError("denied")
    monkeypatch.setattr(Path, "read_text", _boom)
    manifest = _manifest([{"id": "T1", "status": "open", "result": ""}])
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw:
                        "## Visual & General UX Polish\n- polish Z\n")
    prompt = harness._build_next_step_prompt(_cfg(), tmp_path, manifest)
    assert "polish Z" in prompt


def test_write_morning_report(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw:
                        "## Code Improvements & Refactoring\n- polish Z\n")
    harness._save_expansion_state(tmp_path, {"rounds": [
        {"round": 1, "base_sha": "abc", "stages": {"plan": "2 ticket(s)"},
         "done_expanding": False}]})
    manifest = _manifest([{"id": "T1", "status": "done", "result": "ok"}])
    text = harness.write_morning_report(_cfg(), tmp_path, manifest, "main")
    assert (tmp_path / harness.REPORT_FILENAME).is_file()
    assert "# Morning Report" in text
    assert "Branch: main" in text
    assert "expansion_round_1_base abc" in text
    assert harness.NEXT_STEP_HEADER in text
    assert "polish Z" in text


def test_write_morning_report_no_rounds(tmp_path, seams, monkeypatch):
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw:
                        "## Visual & General UX Polish\n- polish W\n")
    text = harness.write_morning_report(_cfg(), tmp_path, _manifest(), "dev")
    assert "no expansion rounds ran" in text


# --------------------------------------------------------------------------
# dashboard seams (called directly so the main-thread tracer records them)
# --------------------------------------------------------------------------

def test_read_analytics_shapes(tmp_path):
    p = tmp_path / dashboard.ANALYTICS_FILENAME
    p.write_text(json.dumps({"T1": {"runs": 2}}), encoding="utf-8")
    assert dashboard.read_analytics(tmp_path) == {"T1": {"runs": 2}}
    # a corrupt file, a non-dict document, and a missing file all read as {}
    p.write_text("{bad", encoding="utf-8")
    assert dashboard.read_analytics(tmp_path) == {}
    p.write_text(json.dumps([1, 2]), encoding="utf-8")
    assert dashboard.read_analytics(tmp_path) == {}
    p.unlink()
    assert dashboard.read_analytics(tmp_path) == {}


def test_extract_next_step_prompt():
    md = ("# Morning Report\n\n## Run Summary\n- done: 1\n\n"
          "## Next-Step Upgrade & Polish Prompt\n\n"
          "### Code Improvements & Refactoring\n- refactor X\n\n"
          "## Other Section\nignored\n")
    out = dashboard.extract_next_step_prompt(md)
    assert "### Code Improvements & Refactoring" in out
    assert "refactor X" in out
    assert "Other Section" not in out  # stops at the next level-2 heading


def test_extract_next_step_prompt_missing():
    assert dashboard.extract_next_step_prompt("# Report\nno section") == ""
    assert dashboard.extract_next_step_prompt(None) == ""
    assert dashboard.extract_next_step_prompt(123) == ""


def test_architect_expand_scope_rejects_bad_payloads():
    with pytest.raises(ValueError):
        dashboard.architect_expand_scope("not-a-dict")
    with pytest.raises(ValueError):  # missing target_path
        dashboard.architect_expand_scope({"ideas": "x"})
    with pytest.raises(ValueError):  # missing ideas
        dashboard.architect_expand_scope({"target_path": "/tmp/x"})


def test_architect_expand_scope_success(tmp_path,
                                        monkeypatch, hermetic_config):
    captured = {}

    def _fake_expand(target, ideas, chat, run_cmd=None):
        captured["target"] = target
        captured["ideas"] = ideas
        captured["chat_reply"] = chat("ping")  # exercises the _chat closure
        return {"ok": True, "written": ["ARCHITECTURE.md"], "merged": True}
    monkeypatch.setattr(ac, "expand_architecture_scope", _fake_expand)
    monkeypatch.setattr(dashboard, "_planner_chat_completion",
                        lambda cfg, messages: "chat-reply")
    res = dashboard.architect_expand_scope(
        {"target_path": str(tmp_path), "ideas": ["add a", "list of ideas"]})
    assert res["ok"] is True
    assert captured["target"] == str(tmp_path)
    assert captured["ideas"] == "add a\nlist of ideas"  # the list is joined
    assert captured["chat_reply"] == "chat-reply"


def test_architect_expand_scope_feature_ideas_alias(tmp_path,
                                                    monkeypatch,
                                                    hermetic_config):
    captured = {}
    monkeypatch.setattr(ac, "expand_architecture_scope",
                        lambda target, ideas, chat, run_cmd=None:
                        captured.update(ideas=ideas) or {"ok": True})
    monkeypatch.setattr(dashboard, "_planner_chat_completion",
                        lambda cfg, messages: "x")
    dashboard.architect_expand_scope(
        {"target_path": str(tmp_path), "feature_ideas": "alias ideas"})
    assert captured["ideas"] == "alias ideas"


def test_architect_expand_scope_config_failure_blocks(tmp_path, monkeypatch):
    def _boom(path=None):
        raise dashboard.ConfigError(dashboard.CONFIG_ERROR,
                                    "config unreadable")
    monkeypatch.setattr(dashboard, "_require_config", _boom)
    monkeypatch.setattr(ac, "expand_architecture_scope",
                        lambda target, ideas, chat, run_cmd=None: {"ok": True})
    # AR-004 (O-3): the retired concealment expectation (the loader
    # raising -> _default_config() -> ok True) is replaced by an
    # actionable block before any compiler side effect.
    with pytest.raises(dashboard.ConfigError):
        dashboard.architect_expand_scope(
            {"target_path": str(tmp_path), "ideas": "x"})


# --------------------------------------------------------------------------
# architect_compiler.expand_architecture_scope branches (§17.1)
# --------------------------------------------------------------------------

def _expand_out(arch=GOOD_ARCH, manifest=GOOD_MANIFEST, tasks_raw=None,
                test_src=None):
    parts = []
    if arch is not None:
        parts.append('<file path="ARCHITECTURE.md">\n' + arch + "\n</file>")
    tasks = tasks_raw if tasks_raw is not None else (
        json.dumps(manifest) if manifest is not None else None)
    if tasks is not None:
        parts.append('<file path="tasks.json">\n' + tasks + "\n</file>")
    if test_src is not None:
        parts.append('<file path="tests/test_feature.py">\n' + test_src
                     + "\n</file>")
    return "\n".join(parts) + "\n"


def test_expand_scope_requires_ideas(target_repo):
    res = ac.expand_architecture_scope(str(target_repo), "   ",
                                       lambda p, **kw: _expand_out())
    assert res["ok"] is False
    assert res["errors"] == ["feature_ideas is required"]


def test_expand_scope_non_string_chat_reply(target_repo):
    # chat returns None -> coerced to "" -> no file blocks at all
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: None)
    assert res["ok"] is False
    assert any("ARCHITECTURE.md" in e and "no <file" in e for e in res["errors"])
    assert any("tasks.json" in e for e in res["errors"])


def test_expand_scope_bad_tasks_json(target_repo):
    out = _expand_out(tasks_raw="{not valid json}")
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: out)
    assert res["ok"] is False
    assert any("JSON error" in e for e in res["errors"])


def test_expand_scope_invalid_test_block(target_repo):
    out = _expand_out(test_src="def helper():\n    pass\n")
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: out)
    assert res["ok"] is False
    assert any("tests/test_feature.py" in e and "no test_*" in e
               for e in res["errors"])


def test_expand_scope_prepare_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "prepare_target",
                        lambda td, run_cmd=None: {"ok": False,
                                                  "error": "prep failed"})
    res = ac.expand_architecture_scope(str(tmp_path), "ideas",
                                       lambda p, **kw: _expand_out())
    assert res["ok"] is False
    assert any("prep failed" in e for e in res["errors"])


def test_expand_scope_backup_failure(target_repo, monkeypatch):
    monkeypatch.setattr(ac, "prepare_target",
                        lambda td, run_cmd=None: {"ok": True,
                                                  "mode": "in_place",
                                                  "target": str(td)})
    monkeypatch.setattr(ac, "backup_existing_project",
                        lambda dest: {"ok": False, "error": "backup failed"})
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: _expand_out())
    assert res["ok"] is False
    assert any("backup failed" in e for e in res["errors"])


def test_expand_scope_in_place_writes_tests(target_repo, monkeypatch):
    monkeypatch.setattr(ac, "prepare_target",
                        lambda td, run_cmd=None: {"ok": True,
                                                  "mode": "in_place",
                                                  "target": str(td)})
    out = _expand_out(test_src="def test_feature():\n    assert 1 == 1\n")
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: out)
    assert res["ok"] is True
    assert "ARCHITECTURE.md" in res["written"]
    assert "tasks.json" in res["written"]
    assert "tests/test_feature.py" in res["written"]  # the test block was written
    assert res["merged"] is False  # in_place never merges
    assert (target_repo / "tests" / "test_feature.py").is_file()


def test_expand_scope_commit_failure(target_repo, monkeypatch):
    monkeypatch.setattr(ac, "prepare_target",
                        lambda td, run_cmd=None: {"ok": True,
                                                  "mode": "worktree",
                                                  "target": str(td),
                                                  "branch": "agent/x",
                                                  "worktree_path": str(td)})
    monkeypatch.setattr(ac, "commit_workflow_branch",
                        lambda dest, written, branch, run_cmd=None,
                        message=None: {"ok": False, "error": "commit failed"})
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: _expand_out())
    assert res["ok"] is False
    assert any("commit failed" in e for e in res["errors"])


def test_expand_scope_merge_failure(target_repo, monkeypatch):
    monkeypatch.setattr(ac, "prepare_target",
                        lambda td, run_cmd=None: {"ok": True,
                                                  "mode": "worktree",
                                                  "target": str(td),
                                                  "branch": "agent/x",
                                                  "worktree_path": str(td)})
    monkeypatch.setattr(ac, "commit_workflow_branch",
                        lambda dest, written, branch, run_cmd=None,
                        message=None: {"ok": True, "committed": True})
    monkeypatch.setattr(ac, "merge_workflow_branch",
                        lambda source, branch, run_cmd=None:
                        {"ok": False, "error": "merge failed"})
    res = ac.expand_architecture_scope(str(target_repo), "ideas",
                                       lambda p, **kw: _expand_out())
    assert res["ok"] is False
    assert any("merge failed" in e for e in res["errors"])


def test_expand_cleanup_worktree_force_removes_and_prunes():
    calls = []

    def fake_run(cmd, cwd=None, timeout=180):
        calls.append(" ".join(str(c) for c in cmd))
        return (0, "")
    ac._expand_cleanup_worktree("/src", "/wt", fake_run)
    assert any("worktree remove --force /wt" in c for c in calls)
    assert any("worktree prune" in c for c in calls)


def test_prune_worktree_swallows_exception():
    def boom(cmd, cwd=None, timeout=180):
        raise RuntimeError("prune failed")
    ac._prune_worktree("/src", boom)  # must not raise


# --------------------------------------------------------------------------
# residual single-line branches
# --------------------------------------------------------------------------

def test_run_substeps_bogus_role_falls_back_to_implementer(tmp_path,
                                                           monkeypatch):
    _stub_substep_seams(monkeypatch)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<file path="src/feature.py">\n'
                        "def calculate():\n    return 42\n</file>")
    ticket = _plan_ticket(role="not-a-real-role")
    ok, detail, attempts = harness._run_substeps(
        _cfg(), tmp_path, ticket, [_substep_scaffold(tmp_path)])
    assert ok is True  # the unknown role is coerced to "implementer"


def test_scan_skips_non_python_scope_file(tmp_path, monkeypatch):
    _scan_scaffold(tmp_path)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "1 passed in 0.01s"))
    # a non-.py scope file is skipped by the AST gate without error
    ticket = _plan_ticket(scope_files=["src/notes.txt"])
    res = harness._scan_expansion_tests(_cfg(), tmp_path, [ticket])
    assert res["ok"] is True


def test_scan_swallows_unreadable_test_file(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(
        "def test_x():\n    assert 1\n", encoding="utf-8")

    def _boom(*a, **kw):
        raise OSError("denied")
    monkeypatch.setattr(Path, "read_text", _boom)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, t, timeout=180: (0, "1 passed in 0.01s"))
    # an unreadable test file is skipped (except OSError: continue), never fatal
    res = harness._scan_expansion_tests(_cfg(), tmp_path,
                                        [_plan_ticket(scope_files=[])])
    assert res["ok"] is True


def test_run_expansion_ticket_symlinks_shared_venv(tmp_path, monkeypatch):
    wt = tmp_path / "repo"
    wt.mkdir()
    (wt / ".venv").mkdir()  # a shared venv exists in the source checkout
    isolated = tmp_path / f"{wt.name}-expand-1-T39"  # the worktree git would make
    isolated.mkdir()
    monkeypatch.setattr(harness, "run_cmd", _make_wt_run_cmd())
    monkeypatch.setattr(harness, "execute_ticket",
                        lambda cfg, w, ticket: (True, "done", []))
    res = harness.run_expansion_ticket(_cfg(), str(wt), _plan_ticket(), 1)
    assert res["ok"] is True
    assert (isolated / ".venv").is_symlink()  # the shared venv was linked in