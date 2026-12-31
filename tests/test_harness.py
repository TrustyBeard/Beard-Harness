"""T5-T7 tests: harness.py - config-driven core, BoA loop wiring, stdlib primitives.

tasks.json T5 creates this file; T6-T9 are APPEND-ONLY (the scoped gate re-runs
the whole file, doubling as a built-in regression gate). Covers the frozen
execute_ticket(cfg, wt_dir, ticket) -> (ok, detail, attempts) contract,
AttemptRecord shape (§3.1), escalation/synthesis/requeue/rescope (§3.2-§3.3),
and the four stdlib primitives' wiring (§3.5).

All LLM / server / git seams are injected via monkeypatch; worktrees are
tmp_path dirs; no network, no GPU, no real sleeps.
"""
import subprocess
import sys
from pathlib import Path

import pytest

import config
import harness

ATTEMPT_KEYS = {"temp", "try", "passed", "passed_count", "failed_count",
                "skipped_count", "error_count", "fingerprint", "output", "files"}

GOOD_REPLY = '<file path="mod.py">\nVALUE: int = 1\n</file>\n'
BROKEN_REPLY = '<file path="mod.py">\ndef broken(:\n</file>\n'


def _cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions", "model": "local-model"},
        "roles": {
            "implementer": {"managed_by_harness": True,
                            "managed": {"port": 8081, "engine_config": "g.json"},
                            "url": "http://impl/v1/chat/completions", "model": "impl-model",
                            "temperature": 0.7, "reasoning_effort": "medium"},
            "planner_and_triage": {"managed_by_harness": True,
                                   "managed": {"port": 8080, "engine_config": "q.json"},
                                   "url": "http://plan/v1/chat/completions", "model": "plan-model",
                                   "temperature": 0.35, "reasoning_effort": "high"},
            "deep_audit": {"managed_by_harness": True,
                           "managed": {"port": 8081, "engine_config": "ga.json"},
                           "url": "http://audit/v1/chat/completions", "model": "audit-model",
                           "temperature": 0.7, "reasoning_effort": "high"},
        },
        "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 2},
        "schedule": {"cutoff": "23:59", "max_ticket_passes": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 15, "hard_cooldown_sec": 45,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800, "result_head": 1000,
                     "result_tail": 2000, "doc_head": 9000},
        "context": {"default_docs": ["ARCHITECTURE.md"], "extra_context_globs": [],
                    "repo_map": {"enabled": False, "max_chars": 12000,
                                 "include_globs": ["*.py"], "exclude_dirs": [".venv"]}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "dashboard": {"host": "127.0.0.1", "port": 8090},
        "state_file": ".harness_state.json",
    }
    for section, kv in over.items():
        cfg[section].update(kv)
    return cfg


def _ticket(tid="T9", scope=("mod.py",), verify=None, notes="Implement VALUE in mod.py", deps=()):
    verify = verify or ".venv/bin/python -m pytest tests/test_%s.py -q" % tid.lower()
    return {"id": tid, "title": "title " + tid, "status": "pending",
            "depends_on": list(deps), "scope_files": list(scope),
            "spec_refs": ["ARCHITECTURE.md §3"], "notes": notes, "verify_cmd": verify}


def _wt(tmp_path, name="wt"):
    wt = tmp_path / name
    (wt / "tests").mkdir(parents=True)
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    return wt


class FakeRunCmd:
    """Stand-in for harness.run_cmd: records calls, scripts verify/regression/git.

    - cmd equal to verify_cmd     -> verify script (list consumed, last repeats)
    - cmd equal to regression_cmd -> regression script
    - git add / diff --cached / commit -> simulated staging area
    - everything else (reset/clean/tag/worktree) -> (0, "")
    """

    def __init__(self, verify_cmd, regression_cmd=None, verify=None, regression=None):
        self.verify_cmd = verify_cmd
        self.regression_cmd = regression_cmd
        self.verify_script = verify
        self.regression_script = regression
        self.calls = []
        self.commits = []
        self.staged = False

    def _next(self, script, default):
        if script is None:
            return default
        if isinstance(script, tuple):
            return script
        if isinstance(script, list) and script:
            return script.pop(0) if len(script) > 1 else script[0]
        return default

    def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
        c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        self.calls.append(c)
        if c == self.verify_cmd:
            return self._next(self.verify_script, (0, "1 passed in 0.01s\n"))
        if self.regression_cmd is not None and c == self.regression_cmd:
            return self._next(self.regression_script, (1, "1 passed in 0.01s\n"))
        if c.startswith("git add"):
            self.staged = True
            return (0, "")
        if c.startswith("git diff --cached --quiet"):
            return (1, "") if self.staged else (0, "")
        if c.startswith("git commit"):
            self.commits.append(c)
            self.staged = False
            return (0, "")
        return (0, "")


class FakeChat:
    """Stand-in for harness.chat_completion; records every call."""

    def __init__(self, replies=None, router=None):
        self.calls = []
        self.replies = list(replies or [])
        self.router = router

    def __call__(self, url, model, messages, temperature=1.0, timeout=1800):
        self.calls.append({"url": url, "model": model, "messages": messages,
                           "temperature": temperature})
        if self.router is not None:
            out = self.router(messages, len(self.calls))
            if out is not None:
                return out
        if self.replies:
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ""


def last_user(messages):
    for m in reversed(messages):
        if m.get("role") == "user":
            return m.get("content", "")
    return ""


@pytest.fixture(autouse=True)
def _seams(monkeypatch):
    """Patch harness LLM/server seams + deterministic clock (starts 00:00)."""
    import datetime as dt

    log = {"events": []}
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: log["events"].append(("ensure", role)))
    monkeypatch.setattr(harness, "note_ticket_completed",
                        lambda: log["events"].append(("note",)))
    monkeypatch.setattr(harness, "stop_active_server",
                        lambda cfg: log["events"].append(("stop",)))

    RealDateTime = dt.datetime  # capture the real class BEFORE patching

    class Clock:
        hour = 0
        minute = 0

        @staticmethod
        def now():
            return RealDateTime(2000, 1, 1, Clock.hour, Clock.minute)

    monkeypatch.setattr(harness.datetime, "datetime", Clock)
    log["clock"] = Clock
    return log


# ---------- T5: frozen execute_ticket contract ----------

def test_precheck_shortcut(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "1 passed in 0.01s\n"))
    chat = FakeChat()
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is True
    assert "0 LLM tokens" in detail
    assert attempts == []
    assert chat.calls == []
    assert ("ensure", "implementer") not in _seams["events"]  # shortcut before server start
    assert fake.commits  # path-scoped commit landed


def test_pass_path(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "1 passed in 0.02s\n"))
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is True
    assert "Passed on temp=0.7" in detail
    assert "[high-water" in detail
    assert len(attempts) == 1
    rec = attempts[0]
    assert set(rec) == ATTEMPT_KEYS
    assert rec["passed"] is True and rec["temp"] == 0.7 and rec["try"] == 1
    assert rec["passed_count"] == 1 and rec["failed_count"] == 0
    assert rec["fingerprint"] == ""
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"
    assert rec["files"].startswith(".harness_attempts/")
    assert (wt / rec["files"] / "mod.py").exists()
    assert ("note",) in _seams["events"]
    assert ("ensure", "implementer") in _seams["events"]
    assert any(c.startswith("git add -- mod.py") for c in fake.calls)
    assert fake.commits


def test_failure_path(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fail = (1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_a - boom\n")
    fake = FakeRunCmd(t["verify_cmd"], verify=fail)
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 2})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 2
    assert all(not a["passed"] for a in attempts)
    assert attempts[0]["failed_count"] == 1
    assert attempts[0]["fingerprint"] != ""
    assert "boom" in detail
    assert fake.commits == []


def test_zero_skip_violation_fails_attempt(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "2 passed, 1 skipped in 0.3s\n"))
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert attempts[0]["passed"] is False
    assert "ZERO-SKIP VIOLATION" in attempts[0]["output"]


def test_cutoff_halts_execution(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    _seams["clock"].hour = 23
    _seams["clock"].minute = 59
    fake = FakeRunCmd(t["verify_cmd"])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is False
    assert "cutoff" in detail.lower()
    assert attempts == []
    assert chat.calls == []


def test_no_valid_file_blocks(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "1 passed in 0.01s\n"))
    chat = FakeChat(replies=["Sorry, I cannot help with that."])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 1
    assert attempts[0]["passed"] is False
    assert "<file" in attempts[0]["output"]
    assert not any("pytest" in c for c in fake.calls)  # verify never ran


def test_apply_file_blocks_rules(tmp_path):
    wt = _wt(tmp_path)
    allowed = {"mod.py"}
    resp = ("<think>hmm let me think</think>\n"
            '<file path="mod.py">\nVALUE: int = 1\n</file>\n'
            '<file path="evil.py">\nx = 1\n</file>')
    written = harness.apply_file_blocks(wt, resp, allowed)
    assert written == ["mod.py"]
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"
    assert not (wt / "evil.py").exists()
    # traversal guard: paths escaping the worktree are rejected
    written = harness.apply_file_blocks(wt, '<file path="../evil.py">\nx = 1\n</file>', {"../evil.py"})
    assert written == []
    assert not (tmp_path / "evil.py").exists()
    # single-file fenced fallback
    written = harness.apply_file_blocks(wt, "```python\nVALUE2: int = 2\n```", {"mod.py"})
    assert written == ["mod.py"]
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE2: int = 2\n"


def test_build_ticket_prompt_contents(tmp_path, _seams):
    wt = _wt(tmp_path)
    (wt / "tests" / "test_t9.py").write_text("def test_t9():\n    assert True\n", encoding="utf-8")
    t = _ticket(notes="Implement VALUE")
    msgs = harness.build_ticket_prompt(_cfg(), wt, t)
    assert msgs[0]["role"] == "system"
    assert "autonomous software engineer" in msgs[0]["content"]
    user = msgs[-1]["content"]
    assert '<file path="mod.py">' in user
    assert "## Ticket T9" in user
    assert "Implement VALUE" in user
    assert '<doc path="ARCHITECTURE.md">' in user
    assert '<doc path="tests/test_t9.py">' in user
    assert "voxsnip" not in user
    msgs2 = harness.build_ticket_prompt(_cfg(), wt, t, prior_summary="PRIOR FAILURES",
                                        repo_map_blob="## mod.py\nVALUE: int = 0")
    user2 = msgs2[-1]["content"]
    assert "PRIOR FAILURES" in user2
    assert '<doc path="repo-map">' in user2
    assert "## mod.py" in user2


def test_build_ticket_prompt_extra_globs(tmp_path, _seams):
    wt = _wt(tmp_path)
    (wt / "docs").mkdir()
    (wt / "docs" / "API.md").write_text("API BLOB CONTENT", encoding="utf-8")
    cfg = _cfg(context={"extra_context_globs": ["docs/*.md"]})
    msgs = harness.build_ticket_prompt(cfg, wt, _ticket())
    assert "API BLOB CONTENT" in msgs[-1]["content"]


def test_past_cutoff_with_clock(_seams):
    assert harness.parse_cutoff("14:30") == (14, 30)
    assert harness.parse_cutoff("00:05") == (0, 5)
    _seams["clock"].hour, _seams["clock"].minute = 14, 30
    assert harness.past_cutoff(_cfg(schedule={"cutoff": "14:30"})) is True
    assert harness.past_cutoff(_cfg(schedule={"cutoff": "14:31"})) is False
    _seams["clock"].hour, _seams["clock"].minute = 9, 0
    assert harness.past_cutoff(_cfg(schedule={"cutoff": "14:30"})) is False


def test_setup_worktree_naming(tmp_path, _seams, monkeypatch):
    fake = FakeRunCmd("unused")
    monkeypatch.setattr(harness, "run_cmd", fake)
    repo = tmp_path / "repo"
    repo.mkdir()
    wt_dir, branch = harness.setup_worktree(repo)
    assert branch.startswith("agent/overnight-20000101-0000")
    assert wt_dir == repo.parent / "repo-overnight-20000101-0000"
    assert any(c.startswith("git tag") for c in fake.calls)
    assert any("git worktree add" in c for c in fake.calls)


def test_run_cmd_timeout_kills_process_group(tmp_path):
    rc, out = harness.run_cmd([sys.executable, "-c", "import time; time.sleep(30)"],
                              cwd=tmp_path, timeout=1)
    assert rc == 124
    assert "timed out" in out


def test_atomic_write(tmp_path):
    p = tmp_path / "f.txt"
    harness.atomic_write(p, "hello")
    assert p.read_text(encoding="utf-8") == "hello"
    assert not (tmp_path / "f.txt.tmp").exists()


def test_thermal_guard(monkeypatch):
    sleeps = []
    monkeypatch.setattr(harness, "_sleep", lambda s: sleeps.append(s))
    cfg = _cfg()
    temps = iter([90, 80, None, 50])
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: next(temps))
    cfg["thermal"]["enabled"] = True
    harness.thermal_guard(cfg)
    assert sleeps == [45]  # hard limit cooldown
    harness.thermal_guard(cfg)
    assert sleeps == [45, 15]  # soft limit cooldown
    harness.thermal_guard(cfg)
    assert sleeps == [45, 15]  # no GPU reading -> no sleep
    harness.thermal_guard(cfg)
    assert sleeps == [45, 15]  # cool -> no sleep
    cfg["thermal"]["enabled"] = False
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: 99)
    harness.thermal_guard(cfg)
    assert sleeps == [45, 15]


# ---------- T6: reflection & BoA selection ----------

def test_summarize_uses_planner_role_and_prints_reflect(_seams, monkeypatch, capsys):
    chat = FakeChat(replies=["- cause 1\n- cause 2\n- cause 3\nStrategy A\nStrategy B\nStrategy C"])
    monkeypatch.setattr(harness, "chat_completion", chat)
    out = harness.summarize_temp_failures(_cfg(), 0.7, ["fail one", "fail two"])
    assert out.startswith("- cause 1")
    call = chat.calls[0]
    assert call["url"] == "http://plan/v1/chat/completions"
    assert call["model"] == "plan-model"
    assert call["temperature"] == 0.35  # planner role temperature from cfg
    prompt = last_user(call["messages"])
    assert "alternate strategies" in prompt
    assert "[reflect]" in capsys.readouterr().out


def test_summarize_fallback_on_chat_failure(_seams, monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("server down")
    monkeypatch.setattr(harness, "chat_completion", boom)
    out = harness.summarize_temp_failures(_cfg(), 0.95, ["log line\n" * 800])
    assert out  # clipped raw-tail fallback
    assert "[reflect]" in capsys.readouterr().out


def test_select_top_and_complement():
    a = {"temp": 0.7, "try": 1, "passed_count": 2, "fingerprint": "fp1", "files": "/snap/1"}
    b = {"temp": 0.7, "try": 2, "passed_count": 1, "fingerprint": "fp2", "files": "/snap/2"}
    c = {"temp": 0.95, "try": 1, "passed_count": 2, "fingerprint": "fp3", "files": "/snap/3"}
    assert harness.select_top([a, b, c]) is c  # tie on passed -> latest wins
    assert harness.select_complement([a, b, c], c) is a  # distinct fingerprint, highest passing
    assert harness.select_complement([a], a) is None
    zero = {"temp": 0.95, "try": 2, "passed_count": 0, "fingerprint": "", "files": ""}
    assert harness.select_complement([a, zero], a) is None


# ---------- T6: best-of-attempts synthesis ----------

def _snapshots(wt, tid="T9"):
    s1 = wt / ".harness_attempts" / tid / "0.7-1"
    s2 = wt / ".harness_attempts" / tid / "0.95-1"
    s1.mkdir(parents=True)
    s2.mkdir(parents=True)
    (s1 / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (s2 / "mod.py").write_text("VALUE2: int = 2\n", encoding="utf-8")
    return [
        {"temp": 0.7, "try": 1, "passed_count": 2, "fingerprint": "fpA", "files": str(s1)},
        {"temp": 0.95, "try": 1, "passed_count": 1, "fingerprint": "fpB", "files": str(s2)},
    ]


def test_synthesize_merges_complementary_drafts(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    attempts = _snapshots(wt)
    merged = '<file path="mod.py">\nVALUE: int = 1\nVALUE2: int = 2\n</file>\n'
    chat = FakeChat(router=lambda messages, n: merged if "merge" in last_user(messages).lower() else None)
    fake = FakeRunCmd(t["verify_cmd"])
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "run_cmd", fake)
    ok, detail = harness.synthesize_best_boilerplate(_cfg(), wt, t, attempts)
    assert ok is True
    assert "merged" in detail.lower()
    assert any("boa(synthesis)" in c for c in fake.commits)
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\nVALUE2: int = 2\n"


def test_synthesize_falls_back_when_merge_unparseable(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    attempts = _snapshots(wt)
    chat = FakeChat(replies=['<file path="mod.py">\ndef broken(:\n</file>\n'])
    fake = FakeRunCmd(t["verify_cmd"])
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "run_cmd", fake)
    ok, detail = harness.synthesize_best_boilerplate(_cfg(), wt, t, attempts)
    assert ok is True
    assert "restored" in detail.lower()
    assert any("boa(synthesis)" in c for c in fake.commits)
    # top snapshot = most passed (2) -> VALUE: int = 1 restored
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"


def test_synthesize_single_draft_restores_top(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    attempts = _snapshots(wt)[:1]
    monkeypatch.setattr(harness, "chat_completion", FakeChat())
    fake = FakeRunCmd(t["verify_cmd"])
    monkeypatch.setattr(harness, "run_cmd", fake)
    ok, detail = harness.synthesize_best_boilerplate(_cfg(), wt, t, attempts)
    assert ok is True
    assert "restored" in detail.lower()
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"


def test_synthesize_without_partial_progress_is_noop(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    monkeypatch.setattr(harness, "run_cmd", FakeRunCmd(t["verify_cmd"]))
    ok, detail = harness.synthesize_best_boilerplate(
        _cfg(), wt, t, [{"temp": 0.7, "try": 1, "passed_count": 0, "fingerprint": "", "files": ""}])
    assert ok is False


def test_escalation_reflect_synthesis_flow(tmp_path, _seams, monkeypatch, capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    vcmd = t["verify_cmd"]
    fails_a = (1, "1 passed, 1 failed in 0.4s\nFAILED tests/test_t9.py::test_a - boom\n")
    fails_b = (1, "2 passed, 1 failed in 0.4s\nFAILED tests/test_t9.py::test_b - other\n")
    fake = FakeRunCmd(vcmd, verify=[fails_a, fails_b])
    merged = '<file path="mod.py">\nVALUE: int = 1\nVALUE2: int = 2\n</file>\n'

    def router(messages, n):
        last = last_user(messages)
        if "alternate strategies" in last:
            return "- cause\n- cause\n- cause\nStrategy 1\nStrategy 2\nStrategy 3"
        if "merge" in last.lower():
            return merged
        return GOOD_REPLY

    chat = FakeChat(router=router)
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "run_cmd", fake)
    cfg = _cfg(escalation={"temperatures": [0.7, 0.95], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 2
    assert attempts[0]["passed_count"] == 1
    assert attempts[1]["passed_count"] == 2
    out = capsys.readouterr().out
    assert "[escalate]" in out
    assert out.count("[reflect]") >= 2  # boundary + final failure
    assert any("boa(synthesis)" in c for c in fake.commits)
    assert "high-water" in detail
    impl_calls = [c for c in chat.calls if "autonomous software engineer" in c["messages"][0]["content"]]
    assert len(impl_calls) == 2
    assert "Summary of Prior Temperature Round Failures" in impl_calls[1]["messages"][-1]["content"]


def test_attach_scorecard_and_high_water():
    t = {"id": "T1"}
    attempts = [
        {"temp": 0.7, "try": 1, "passed": False, "passed_count": 3, "fingerprint": "f1",
         "files": "", "output": "x" * 5000},
        {"temp": 0.95, "try": 2, "passed": True, "passed_count": 5, "fingerprint": "",
         "files": "", "output": "y"},
    ]
    harness.attach_scorecard(t, attempts)
    assert t["best_passed_count"] == 5
    assert t["high_water"] == {"temp": 0.95, "try": 2}
    assert len(t["_attempts"]) == 2
    assert t["_attempts"][0]["fingerprint"] == "f1"
    assert "output" not in t["_attempts"][0]


# ---------- T6: requeue, hints & stuck-ticket re-scoping ----------

def _blocked_ticket(tid="T7", scope=("a.py",), notes="n", best=0, deps=()):
    return {"id": tid, "title": "t " + tid, "status": "blocked", "depends_on": list(deps),
            "scope_files": list(scope), "spec_refs": [], "notes": notes,
            "verify_cmd": ".venv/bin/python -m pytest tests/test_x.py -q",
            "result": "FAILED tests/test_x.py::a - boom\n" * 30, "best_passed_count": best}


def test_requeue_hint_path(_seams, monkeypatch):
    t = _blocked_ticket(best=0)
    dep = {"id": "T8", "title": "s", "status": "skipped_dep", "depends_on": ["T7"],
           "scope_files": ["b.py"], "spec_refs": [], "notes": "",
           "verify_cmd": ".venv/bin/python -m pytest tests/test_y.py -q"}
    man = {"tickets": [t, dep]}
    chat = FakeChat(replies=["- b1\n- b2\n- b3\n- b4"])
    monkeypatch.setattr(harness, "chat_completion", chat)
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    assert t["status"] == "pending"
    assert "[hint]" in t["notes"] and "Root-Cause Hint" in t["notes"]
    assert "- b1" in t["notes"]
    assert dep["status"] == "pending"
    assert chat.calls[0]["url"] == "http://plan/v1/chat/completions"
    assert ("ensure", "planner_and_triage") in _seams["events"]


def test_requeue_split_path(_seams, monkeypatch):
    t = _blocked_ticket(scope=("a.py", "b.py", "c.py"), notes="x" * 900, best=2)
    man = {"tickets": [t]}
    verdict = ('Sure: {"action": "split", "reason": "too large", '
               '"sub_a": "solve a.py and b.py assertions", "sub_b": "solve c.py assertions"} done')
    chat = FakeChat(replies=[verdict])
    monkeypatch.setattr(harness, "chat_completion", chat)
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    ids = [x["id"] for x in man["tickets"]]
    assert ids == ["T7a", "T7b"]
    sa, sb = man["tickets"]
    assert sa["depends_on"] == [] and sb["depends_on"] == ["T7a"]
    assert sa["scope_files"] == sb["scope_files"] == ["a.py", "b.py", "c.py"]
    assert "solve a.py and b.py assertions" in sa["notes"]
    assert "solve c.py assertions" in sb["notes"]
    assert sa["status"] == "pending" and sb["status"] == "pending"
    assert config.validate_manifest(man, allow_subticket_suffix=True) == []


def test_requeue_split_malformed_falls_back_to_hint(_seams, monkeypatch):
    t = _blocked_ticket(scope=("a.py", "b.py", "c.py"), best=1)
    man = {"tickets": [t]}
    chat = FakeChat(replies=["not json at all"])
    monkeypatch.setattr(harness, "chat_completion", chat)
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    assert [x["id"] for x in man["tickets"]] == ["T7"]
    assert t["status"] == "pending"
    assert "[hint]" in t["notes"] and "not json at all" in t["notes"]


def test_requeue_split_not_eligible_forces_hint(_seams, monkeypatch):
    t = _blocked_ticket(best=0)  # scope 1, notes "n" -> not split-eligible
    man = {"tickets": [t]}
    verdict = '{"action": "split", "reason": "r", "sub_a": "x", "sub_b": "y"}'
    chat = FakeChat(replies=[verdict])
    monkeypatch.setattr(harness, "chat_completion", chat)
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    assert [x["id"] for x in man["tickets"]] == ["T7"]
    assert "[hint]" in t["notes"]
    prompt = last_user(chat.calls[0]["messages"])
    assert "4-bullet" in prompt and '"action"' not in prompt


def test_requeue_duplicate_subticket_ids_revert_to_hint(_seams, monkeypatch):
    t = _blocked_ticket(scope=("a.py", "b.py", "c.py"), best=1)
    existing_a = {"id": "T7a", "title": "old", "status": "done", "depends_on": [],
                  "scope_files": ["z.py"], "spec_refs": [], "notes": "",
                  "verify_cmd": ".venv/bin/python -m pytest tests/test_z.py -q"}
    man = {"tickets": [t, existing_a]}
    verdict = '{"action": "split", "reason": "r", "sub_a": "x half", "sub_b": "y half"}'
    chat = FakeChat(replies=[verdict])
    monkeypatch.setattr(harness, "chat_completion", chat)
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    ids = [x["id"] for x in man["tickets"]]
    assert ids == ["T7", "T7a"]  # split reverted (duplicate T7a), hint applied instead
    assert t["status"] == "pending" and "[hint]" in t["notes"]


def test_requeue_pass_cap_and_cutoff(_seams, monkeypatch):
    t = _blocked_ticket(best=0)
    man = {"tickets": [t]}
    chat = FakeChat()
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(schedule={"max_ticket_passes": 3})
    assert harness.requeue_blocked_with_hints(cfg, Path("/tmp/wt"), man, 3) is False
    assert chat.calls == []
    _seams["clock"].hour, _seams["clock"].minute = 23, 59
    assert harness.requeue_blocked_with_hints(cfg, Path("/tmp/wt"), man, 1) is False
    assert chat.calls == []


def test_requeue_no_blocked_is_false(_seams, monkeypatch):
    man = {"tickets": [{"id": "T1", "title": "x", "status": "done"}]}
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is False


# ---------- T7: stdlib reliability primitives wiring ----------

def test_syntax_gate_skips_pytest(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "1 passed in 0.01s\n"))
    chat = FakeChat(replies=[BROKEN_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 2})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert not any("pytest" in c for c in fake.calls)  # pytest never invoked
    assert len(attempts) == 2
    assert attempts[0]["passed"] is False
    assert attempts[0]["output"].startswith("SyntaxError")
    assert "SyntaxError" in detail
    assert "SyntaxError" in last_user(chat.calls[1]["messages"])


def test_repo_map_injection(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 0\n", encoding="utf-8")
    t = _ticket()
    vcmd = t["verify_cmd"]
    fake = FakeRunCmd(vcmd, verify=[(1, "1 failed in 0.2s\nFAILED tests/test_t9.py::x - boom\n"),
                                    (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(context={"repo_map": {"enabled": True, "max_chars": 12000,
                                     "include_globs": ["*.py"],
                                     "exclude_dirs": [".venv", "__pycache__"]}},
               escalation={"temperatures": [0.7], "tries_per_temp": 2})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is True
    first_prompt = last_user(chat.calls[0]["messages"])
    assert '<doc path="repo-map">' in first_prompt
    assert "## mod.py" in first_prompt
    # disabled -> absent
    (wt / "mod.py").unlink()
    fake2 = FakeRunCmd(vcmd, verify=(0, "1 passed in 0.01s\n"))
    chat2 = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake2)
    monkeypatch.setattr(harness, "chat_completion", chat2)
    ok2, _, _ = harness.execute_ticket(_cfg(), wt, t)
    assert ok2 is True
    assert '<doc path="repo-map">' not in last_user(chat2.calls[0]["messages"])


REG_CMD = ".venv/bin/python -m pytest -q"


def test_regression_gate_blocks_new_failures(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    vcmd = t["verify_cmd"]
    legacy_fail = "FAILED tests/test_old.py::test_legacy - boom\n"
    fake = FakeRunCmd(vcmd, regression_cmd=REG_CMD,
                      verify=(0, "1 passed in 0.1s\n"),
                      regression=[(1, "1 failed in 0.3s\n" + legacy_fail),
                                  (1, "1 failed, 1 passed in 0.3s\n" + legacy_fail
                                  + "FAILED tests/test_new.py::test_broke - new\n")])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(verify={"regression_cmd": REG_CMD},
               escalation={"temperatures": [0.7], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    rec = attempts[0]
    assert rec["passed"] is False
    assert "REGRESSION" in rec["output"]
    assert "tests/test_new.py::test_broke" in rec["output"]
    # the agent ticket-commit was blocked (a boa(synthesis) restore commit may land)
    assert not any("agent(T9)" in c for c in fake.commits)
    assert sum(1 for c in fake.calls if c == REG_CMD) == 2  # baseline + recompute


def test_regression_gate_allows_baseline_failures(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    legacy_fail = "FAILED tests/test_old.py::test_legacy - boom\n"
    same = (1, "1 failed in 0.3s\n" + legacy_fail)
    fake = FakeRunCmd(t["verify_cmd"], regression_cmd=REG_CMD,
                      verify=(0, "1 passed in 0.1s\n"), regression=same)
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(verify={"regression_cmd": REG_CMD},
               escalation={"temperatures": [0.7], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is True
    assert attempts[0]["passed"] is True
    assert fake.commits


def test_regression_gate_null_is_noop(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "1 passed in 0.1s\n"))
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, _, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is True
    assert all(c == t["verify_cmd"] for c in fake.calls if "pytest" in c)


def test_fingerprint_breaker_escalates_early(tmp_path, _seams, monkeypatch, capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    same_fail = (1, "1 failed in 0.5s\nFAILED tests/test_t9.py::test_a - boom\n")
    fake = FakeRunCmd(t["verify_cmd"], verify=same_fail)
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7, 0.95], "tries_per_temp": 3})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    coords = [(a["temp"], a["try"]) for a in attempts]
    # T92 (§42): §3.5.4 still breaks each temp on consecutive identical
    # fingerprints, but the cross-temperature repeat-edit guard now stops
    # the pass at (0.95, 1) - the identical patch+failure signature
    # recurred from temp 0.7, so no further GPU tokens are spent.
    assert coords == [(0.7, 1), (0.7, 2), (0.95, 1)]
    assert attempts[0]["fingerprint"] == attempts[1]["fingerprint"]
    assert "[fingerprint]" in capsys.readouterr().out


def test_fingerprint_breaker_different_failures_continue(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=[
        (1, "1 failed in 0.5s\nFAILED tests/test_t9.py::test_a - boom\n"),
        (1, "1 failed in 0.5s\nFAILED tests/test_t9.py::test_b - other\n"),
        (0, "1 passed in 0.1s\n"),
    ])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 3})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is True
    assert len(attempts) == 3


# --- T49: chat_completion max_tokens wiring (real seam, faked urlopen) ------


class _FakeUrlopen:
    """Captures the outgoing Request; replies with a canned completion."""

    def __init__(self):
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)

        class _Resp:
            def read(_self):
                return b'{"choices": [{"message": {"content": "reply"}}]}'

            def __enter__(_self):
                return _self

            def __exit__(_self, *exc):
                return False

        return _Resp()


def test_chat_completion_sends_max_tokens_when_set(monkeypatch):
    import json as _json
    fake = _FakeUrlopen()
    monkeypatch.setattr(harness.urllib.request, "urlopen", fake)
    msgs = [{"role": "user", "content": "hi"}]
    reply = harness.chat_completion("http://x/v1/chat/completions", "m", msgs,
                                    max_tokens=32768)
    assert reply == "reply"
    assert len(fake.requests) == 1
    payload = _json.loads(fake.requests[0].data)
    assert payload["max_tokens"] == 32768
    assert payload["model"] == "m"
    assert payload["messages"] == msgs
    assert payload["temperature"] == 1.0
    assert payload["top_p"] == 0.95


def test_chat_completion_payload_unchanged_without_max_tokens(monkeypatch):
    import json as _json
    fake = _FakeUrlopen()
    monkeypatch.setattr(harness.urllib.request, "urlopen", fake)
    msgs = [{"role": "user", "content": "hi"}]
    harness.chat_completion("http://x/v1/chat/completions", "m", msgs)
    harness.chat_completion("http://x/v1/chat/completions", "m", msgs,
                            max_tokens=None)
    assert len(fake.requests) == 2
    for req in fake.requests:
        payload = _json.loads(req.data)
        assert "max_tokens" not in payload
        assert set(payload) == {"model", "messages", "temperature", "top_p"}


# ---------------------------------------------------------------------------
# Configuration handoff CLI: --config explicit-path parsing + error contracts.
# ---------------------------------------------------------------------------

HARNESS_CLI = str(Path(harness.__file__).resolve())


def test_cli_config_path_parses_explicit_value():
    assert harness._cli_config_path([]) is None
    assert harness._cli_config_path(["--doctor"]) is None
    assert harness._cli_config_path(["--config", "/tmp/cfg.json"]) == "/tmp/cfg.json"
    assert harness._cli_config_path(
        ["--doctor", "--config", "/tmp/cfg.json"]) == "/tmp/cfg.json"


def test_cli_config_path_rejects_missing_value():
    with pytest.raises(ValueError):
        harness._cli_config_path(["--config"])
    with pytest.raises(ValueError):
        harness._cli_config_path(["--config", "--doctor"])


def test_cli_config_path_rejects_empty_and_whitespace_values():
    # An explicitly supplied empty/whitespace-only path must never be
    # treated as "absent" (which would trigger legacy disk resolution).
    with pytest.raises(ValueError):
        harness._cli_config_path(["--config", ""])
    with pytest.raises(ValueError):
        harness._cli_config_path(["--config", "   "])


def test_cli_empty_config_path_never_falls_back_to_disk(tmp_path):
    # A valid on-disk config is present; an explicitly supplied empty
    # --config value must fail explicitly instead of silently using it.
    import copy
    import json as _json
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    (tmp_path / "harness_config.json").write_text(
        _json.dumps(cfg), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, HARNESS_CLI, "--config", ""],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "--config requires" in result.stderr


def test_cli_whitespace_config_path_fails_explicitly(tmp_path):
    result = subprocess.run(
        [sys.executable, HARNESS_CLI, "--config", "   "],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "--config requires" in result.stderr


def test_cli_missing_config_file_fails_explicitly(tmp_path):
    result = subprocess.run(
        [sys.executable, HARNESS_CLI, "--config", str(tmp_path / "nope.json")],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert result.returncode != 0
    assert "FileNotFoundError" in result.stderr or "No such file" in result.stderr


def test_cli_config_without_value_fails_explicitly(tmp_path):
    result = subprocess.run(
        [sys.executable, HARNESS_CLI, "--config"],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "--config requires a path" in result.stderr


def test_cli_invalid_config_file_fails_explicitly(tmp_path):
    import json as _json
    bad = tmp_path / "bad_config.json"
    bad.write_text(_json.dumps({"state_file": ""}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, HARNESS_CLI, "--config", str(bad)],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert result.returncode != 0
    assert "invalid harness config" in result.stderr


def test_cli_doctor_precedence_with_malformed_config_arg(tmp_path):
    # --doctor keeps its pre-config-load precedence even when a malformed
    # --config argument is present (existing supported CLI behavior).
    result = subprocess.run(
        [sys.executable, HARNESS_CLI, "--doctor", "--config"],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert result.returncode in (0, 1)
    assert "--config requires a path" not in result.stderr
