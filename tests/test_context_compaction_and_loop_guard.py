"""Two-step TDD suite for ticket T92 (ARCHITECTURE.md §42, HARNESS_ARCHITECTURE.md §51).

Committed red up front; stays red until live Studio chat context compaction,
the hash-based repeat-edit loop guard, and the bounded domain-language event
log land: ac.compact_studio_history folds older Studio turns + bulky
<workspace_read_result> dumps into a deterministic "[Compacted earlier session
recap]" system note (system prompt, latest <spec>/<vision_update>, and the
recent keep_recent window stay verbatim) and dashboard.architect_chat_send
runs it once before the first planner dispatch ("Compacted N earlier Studio
turns to keep VRAM context fast" on stdout + the bounded log); harness
.compute_edit_signature + detect_repeat_edit_loop SHA-256 signatures over
normalized candidate file contents + the failure fingerprint break the BoA
retry loop early - across temperatures, unlike the frozen §3.5.4
consecutive-fingerprint breaker - into the existing escalation machinery
("Detected repeated identical patch on T9 - escalating early to save GPU
time"); harness.log_harness_event appends plain-English domain lines to the
rotating logs/beard-harness.log (5 MB x 3 backups, secret-shaped tokens
masked via the reused write_guard HYGIENE_SECRET_RES + mask_secret shapes,
BASE_ARCHITECTURE.md section 20) alongside stdout for compaction, loop-guard,
checkpoint, and thermal-pause events. No ARCHITECT_SYSTEM_PROMPT / builder
edits: every frozen prompt substring, ordering pin, builder signature,
AttemptRecord shape, §3.5.4 breaker, and chat body-shape pin stays
byte-identical. Hermetic: tmp_path worktrees + log dirs, zero network, zero
real sleeps, zero repo-log writes (events recorded via monkeypatch).
"""
import copy
import inspect
import json
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness
import write_guard

ROOT = Path(__file__).resolve().parent.parent

ATTEMPT_KEYS = {"temp", "try", "passed", "passed_count", "failed_count",
                "skipped_count", "error_count", "fingerprint", "output", "files"}

GOOD_REPLY = '<file path="mod.py">\nVALUE: int = 1\n</file>\n'

# Synthetic fixture built by concatenation (T46 hygiene scan stays clean).
_SYNTHETIC_SECRET = "sk-" + "Ab12Cd34Ef56Gh78Ij01Kk"

LOOP_GUARD_MSG = ("Detected repeated identical patch on T9 \u2014 "
                  "escalating early to save GPU time")
COMPACT_DOMAIN = "Compacted 5 earlier Studio turns to keep VRAM context fast"


def _msg(role, content):
    return {"role": role, "content": content}


def _events(monkeypatch):
    """Record log_harness_event calls without ever touching the repo logs."""
    got = []
    monkeypatch.setattr(harness, "log_harness_event",
                        lambda msg, log_dir=None: got.append(msg) or True)
    return got


class _ChatRecorder:
    """Stand-in for dashboard._planner_chat_completion; records each dispatch."""

    def __init__(self, reply="OK"):
        self.calls = []
        self.reply = reply

    def __call__(self, cfg, msgs, role):
        self.calls.append([dict(m) for m in msgs])
        return self.reply


def _big_transcript():
    """12 non-system turns: 6 older (spec + vision preserve-able) + 6 recent
    (one small dump keeps, one bulky dump folds). The chat seam prepends the
    system prompt itself, so the transcript carries only user/assistant turns."""
    bulky_a = "<workspace_read_result>" + "B" * 2000 + "</workspace_read_result>"
    bulky_b = "<workspace_read_result>" + "D" * 2000 + "</workspace_read_result>"
    small = "<workspace_read_result>" + "S" * 100 + "</workspace_read_result>"
    return [_msg("user", "goal A " + "a" * 2400),
            _msg("assistant", "<spec>build the plan</spec> " + "p" * 2400),
            _msg("user", bulky_a),
            _msg("assistant", "answer B " + "b" * 2400),
            _msg("assistant", "<vision_update>look here</vision_update> "
                               + "v" * 2400),
            _msg("assistant", "answer C " + "c" * 2400),
            _msg("user", "recent 7 " + "d" * 2400),
            _msg("assistant", "recent 8 " + "e" * 2400),
            _msg("user", small),
            _msg("assistant", bulky_b),
            _msg("user", "recent 11 " + "g" * 2400),
            _msg("user", "recent 12 " + "h" * 2400)]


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


def _ticket(tid="T9", scope=("mod.py",), verify=None, notes="Implement VALUE in mod.py"):
    verify = verify or ".venv/bin/python -m pytest tests/test_%s.py -q" % tid.lower()
    return {"id": tid, "title": "title " + tid, "status": "pending",
            "depends_on": [], "scope_files": list(scope),
            "spec_refs": ["ARCHITECTURE.md §3"], "notes": notes, "verify_cmd": verify}


def _wt(tmp_path, name="wt"):
    wt = tmp_path / name
    (wt / "tests").mkdir(parents=True)
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    return wt


class FakeRunCmd:
    """Stand-in for harness.run_cmd: scripts verify + simulated git staging."""

    def __init__(self, verify_cmd, verify=None):
        self.verify_cmd = verify_cmd
        self.verify_script = verify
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

    def __init__(self, replies=None):
        self.calls = []
        self.replies = list(replies or [])

    def __call__(self, url, model, messages, temperature=1.0, timeout=1800):
        self.calls.append({"url": url, "model": model, "messages": messages,
                           "temperature": temperature})
        if self.replies:
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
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


# ---------- A: compact_studio_history (pure, deterministic) ----------------

def test_compact_signature_and_constants():
    params = list(inspect.signature(ac.compact_studio_history).parameters)
    assert params == ["messages", "max_chars", "keep_recent"]
    assert ac.COMPACT_MAX_CHARS == 14000
    assert ac.COMPACT_KEEP_RECENT == 6
    assert ac.COMPACT_BULKY_DUMP_CHARS == 1500
    assert ac.COMPACT_RECAP_MARKER == "[Compacted earlier session recap]"


def test_compact_passthrough_below_budget():
    msgs = [_msg("system", "S"), _msg("user", "hello")]
    out = ac.compact_studio_history(msgs)
    assert out == msgs
    assert all(ac.COMPACT_RECAP_MARKER not in m.get("content", "") for m in out)


def test_compact_budget_boundary():
    msgs = [_msg("system", "S" * 10),
            _msg("user", "old " + "x" * 9386)]
    msgs += [_msg("user", "r" * 100) for _ in range(6)]
    # total == 10000 exactly: passthrough at max_chars=10000, folds at 9999
    assert ac.compact_studio_history(msgs, max_chars=10000) == msgs
    out = ac.compact_studio_history(msgs, max_chars=9999)
    assert any(ac.COMPACT_RECAP_MARKER in m.get("content", "") for m in out)
    assert not any(m.get("content", "").startswith("old ") for m in out)


def test_compact_preserves_all_system_messages():
    msgs = [_msg("system", "SYS1"),
            _msg("user", "old turn " + "x" * 50),
            _msg("system", "SYS2"),
            _msg("user", "old turn 2 " + "y" * 50)]
    msgs += [_msg("user", "recent %d" % i) for i in range(6)]
    out = ac.compact_studio_history(msgs, max_chars=10)
    assert out[0]["content"] == "SYS1"
    assert out[1]["content"] == "SYS2"
    assert ac.COMPACT_RECAP_MARKER in out[2]["content"]
    assert out[3]["content"] == "recent 0"


def test_compact_keep_recent_window_verbatim():
    msgs = [_msg("system", "SYS")]
    msgs += [_msg("user", "older %d" % i) for i in range(6)]
    msgs += [_msg("assistant", "recent %d" % i) for i in range(6)]
    out = ac.compact_studio_history(msgs, max_chars=10)
    assert [m["content"] for m in out[-6:]] == ["recent %d" % i for i in range(6)]
    assert not any(m.get("content", "").startswith("older") for m in out)


def test_compact_recap_note_shape_and_count():
    msgs = [_msg("system", "SYS")]
    msgs += [_msg("user", "older %d" % i) for i in range(2)]
    msgs += [_msg("assistant", "recent %d" % i) for i in range(6)]
    out = ac.compact_studio_history(msgs, max_chars=10)
    recaps = [m for m in out if ac.COMPACT_RECAP_MARKER in m.get("content", "")]
    assert len(recaps) == 1
    assert recaps[0]["role"] == "system"
    assert "2 earlier Studio turns folded" in recaps[0]["content"]


def test_compact_preserves_latest_spec_block():
    msgs = [_msg("system", "SYS"),
            _msg("assistant", "<spec>the plan</spec> " + "p" * 50)]
    msgs += [_msg("user", "older %d" % i) for i in range(7)]
    msgs += [_msg("assistant", "recent %d" % i) for i in range(6)]
    out = ac.compact_studio_history(msgs, max_chars=10)
    assert any(m["content"].startswith("<spec>") for m in out)


def test_compact_preserves_only_latest_vision_update():
    msgs = [_msg("system", "SYS"),
            _msg("assistant", "<vision_update>first</vision_update>"),
            _msg("user", "middle"),
            _msg("assistant", "<vision_update>second</vision_update>")]
    msgs += [_msg("user", "older %d" % i) for i in range(6)]
    out = ac.compact_studio_history(msgs, max_chars=10)
    contents = [m.get("content", "") for m in out]
    assert any(c == "<vision_update>second</vision_update>" for c in contents)
    assert not any("<vision_update>first</vision_update>" in c for c in contents)


def test_compact_folds_bulky_read_dumps_even_inside_window():
    big = "<workspace_read_result>" + "B" * 2000 + "</workspace_read_result>"
    small = "<workspace_read_result>" + "S" * 100 + "</workspace_read_result>"
    msgs = [_msg("system", "SYS"),
            _msg("user", "q1"), _msg("user", big),
            _msg("user", "q2"), _msg("user", small),
            _msg("user", "q3"), _msg("user", "q4")]
    out = ac.compact_studio_history(msgs, max_chars=10)
    contents = [m.get("content", "") for m in out]
    assert not any("B" * 2000 in c for c in contents)   # bulky folds in-window
    assert any(c == small for c in contents)             # small dump verbatim
    assert any(c == "q1" for c in contents)              # recent turn verbatim


def test_compact_deterministic_and_input_untouched():
    msgs = _big_transcript()
    before = copy.deepcopy(msgs)
    out1 = ac.compact_studio_history(msgs)
    out2 = ac.compact_studio_history(msgs)
    assert out1 == out2
    assert msgs == before  # the input list is never mutated


def test_compact_garbage_never_raises():
    assert ac.compact_studio_history(None) == []
    assert ac.compact_studio_history(42) == []
    assert ac.compact_studio_history("") == []
    out = ac.compact_studio_history([None, "x", {"role": "user"},
                                     {"role": "user", "content": 123}],
                                    max_chars=1)
    assert isinstance(out, list)
    assert ac.compact_studio_history([], max_chars=0) == []


def test_compact_keep_recent_edge_values():
    msgs = [_msg("system", "SYS"),
            _msg("assistant", "<spec>plan</spec>"),
            _msg("user", "older turn")]
    msgs += [_msg("user", "recent %d" % i) for i in range(4)]
    out0 = ac.compact_studio_history(msgs, max_chars=10, keep_recent=0)
    assert any(m["content"] == "<spec>plan</spec>" for m in out0)
    assert not any(m.get("content", "").startswith("older") for m in out0)
    assert not any(m.get("content", "").startswith("recent") for m in out0)
    out_neg = ac.compact_studio_history(msgs, max_chars=10, keep_recent=-3)
    assert out_neg == out0
    broken = ac.compact_studio_history(msgs, max_chars=10, keep_recent="x")
    assert broken == msgs  # never raises: passthrough on a bad keep_recent


def test_compact_nothing_foldable_stays_unchanged():
    msgs = [_msg("system", "S" * 100), _msg("user", "hi"),
            _msg("assistant", "hello")]
    out = ac.compact_studio_history(msgs, max_chars=10)
    assert out == msgs  # over budget but nothing older / bulky -> verbatim


def test_compact_empty_and_system_only():
    assert ac.compact_studio_history([]) == []
    only_sys = [_msg("system", "S" * 100)]
    assert ac.compact_studio_history(only_sys, max_chars=10) == only_sys


# ---------- B: dashboard.architect_chat_send wiring -------------------------

def test_chat_send_compacts_big_transcript_before_dispatch(monkeypatch,
                                                           capsys,
                                                           hermetic_config):
    rec = _ChatRecorder()
    monkeypatch.setattr(dashboard, "_planner_chat_completion", rec)
    monkeypatch.setattr(dashboard, "studio_guide_endpoint", lambda cfg: None)
    events = _events(monkeypatch)
    reply = dashboard.architect_chat_send(_big_transcript())
    assert reply == "OK"
    assert len(rec.calls) == 1  # one-shot compaction, single dispatch
    seen = rec.calls[0]
    assert len(seen) == 9  # system + recap + 2 preserved + 5 recent kept
    assert seen[0]["role"] == "system"
    assert seen[0]["content"].startswith(ac.ARCHITECT_SYSTEM_PROMPT)
    assert seen[1]["role"] == "system"
    assert ac.COMPACT_RECAP_MARKER in seen[1]["content"]
    assert seen[2]["content"].startswith("<spec>")
    assert seen[3]["content"].startswith("<vision_update>")
    assert seen[4]["content"].startswith("recent 7")
    assert seen[5]["content"].startswith("recent 8")
    assert "S" * 100 in seen[6]["content"]     # small dump kept verbatim
    assert seen[7]["content"].startswith("recent 11")
    assert seen[8]["content"].startswith("recent 12")
    contents = [m.get("content", "") for m in seen]
    assert not any("B" * 2000 in c or "D" * 2000 in c for c in contents)
    assert not any("goal A" in c or "answer B" in c for c in contents)
    out = capsys.readouterr().out
    assert COMPACT_DOMAIN in out
    assert events == [COMPACT_DOMAIN]


def test_chat_send_small_transcript_stays_byte_identical(monkeypatch,
                                                         capsys,
                                                         hermetic_config):
    rec = _ChatRecorder()
    monkeypatch.setattr(dashboard, "_planner_chat_completion", rec)
    monkeypatch.setattr(dashboard, "studio_guide_endpoint", lambda cfg: None)
    events = _events(monkeypatch)
    msgs = [_msg("user", "hello there"), _msg("assistant", "hi! how can I help?")]
    reply = dashboard.architect_chat_send(msgs)
    assert reply == "OK"
    seen = rec.calls[0]
    assert len(seen) == 3
    assert seen[0]["role"] == "system"
    assert seen[0]["content"] == ac.ARCHITECT_SYSTEM_PROMPT
    assert seen[1:] == msgs
    assert all(ac.COMPACT_RECAP_MARKER not in m.get("content", "") for m in seen)
    out = capsys.readouterr().out
    assert "Compacted" not in out
    assert events == []


# ---------- C: compute_edit_signature + detect_repeat_edit_loop (pure) -----

def test_signature_deterministic_hex():
    sig1 = harness.compute_edit_signature({"mod.py": "VALUE: int = 1\n"}, "fp1")
    sig2 = harness.compute_edit_signature({"mod.py": "VALUE: int = 1\n"}, "fp1")
    assert sig1 == sig2
    assert len(sig1) == 64
    int(sig1, 16)  # valid lowercase hex


def test_signature_normalizes_whitespace_and_line_endings():
    a = harness.compute_edit_signature({"m.py": "x\r\ny  \n"}, "")
    b = harness.compute_edit_signature({"m.py": "x\ny"}, "")
    assert a == b


def test_signature_path_order_independent():
    a = harness.compute_edit_signature({"a.py": "1", "b.py": "2"}, "f")
    b = harness.compute_edit_signature({"b.py": "2", "a.py": "1"}, "f")
    assert a == b


def test_signature_sensitive_to_content_and_failure():
    base = harness.compute_edit_signature({"m.py": "x"}, "f")
    assert base != harness.compute_edit_signature({"m.py": "y"}, "f")
    assert base != harness.compute_edit_signature({"m.py": "x"}, "g")


def test_signature_empty_conventions():
    assert harness.compute_edit_signature({}, "") == ""
    assert harness.compute_edit_signature({"m.py": "x"}, "") != ""
    assert harness.compute_edit_signature({}, "f") != ""


def test_signature_coerces_non_string_inputs():
    assert (harness.compute_edit_signature({"m.py": 123}, "f")
            == harness.compute_edit_signature({"m.py": "123"}, "f"))
    assert (harness.compute_edit_signature({"m.py": "x"}, None)
            == harness.compute_edit_signature({"m.py": "x"}, ""))
    # non-dict contents degrade to the empty-files convention
    assert harness.compute_edit_signature(None, "") == ""


def test_detect_repeat_membership():
    sig = harness.compute_edit_signature({"m.py": "x"}, "f")
    assert harness.detect_repeat_edit_loop([sig, "other"], sig) is True
    assert harness.detect_repeat_edit_loop([sig], "brand-new") is False
    assert harness.detect_repeat_edit_loop([], sig) is False


def test_detect_repeat_guards():
    assert harness.detect_repeat_edit_loop([], "") is False
    assert harness.detect_repeat_edit_loop([], None) is False
    assert harness.detect_repeat_edit_loop([], 42) is False
    assert harness.detect_repeat_edit_loop("not-a-list", "x") is False
    assert harness.detect_repeat_edit_loop(None, "x") is False


def test_read_snapshot_contents(tmp_path):
    snap = tmp_path / ".harness_attempts" / "T9" / "0.7-1"
    (snap / "pkg").mkdir(parents=True)
    (snap / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (snap / "pkg" / "x.txt").write_text("hi\n", encoding="utf-8")
    got = harness._read_snapshot_contents(
        tmp_path, ".harness_attempts/T9/0.7-1")
    assert got == {"mod.py": "VALUE: int = 1\n", "pkg/x.txt": "hi\n"}
    assert harness._read_snapshot_contents(tmp_path, "") == {}
    assert harness._read_snapshot_contents(tmp_path, str(snap / "mod.py")) == {}
    assert harness._read_snapshot_contents(None, "x") == {}


# ---------- D: BoA loop integration (execute_ticket) ------------------------

def test_repeat_patch_escalates_early_cross_temperature(tmp_path, _seams,
                                                        monkeypatch, capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    fail_x = (1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_a - boom\n")
    fail_y = (1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_b - bang\n")
    fake = FakeRunCmd(t["verify_cmd"], verify=[fail_x, fail_y, fail_x])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    events = _events(monkeypatch)
    cfg = _cfg(escalation={"temperatures": [0.7, 0.95], "tries_per_temp": 2})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 3  # early break beats the full 2x2 budget
    assert all(set(rec) == ATTEMPT_KEYS for rec in attempts)
    out = capsys.readouterr().out
    assert LOOP_GUARD_MSG in out
    assert events == [LOOP_GUARD_MSG]
    assert "boom" in detail


def test_distinct_patches_run_the_full_budget(tmp_path, _seams, monkeypatch,
                                              capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    fails = [(1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_%s - e\n" % c)
             for c in ("a", "b", "c", "d")]
    fake = FakeRunCmd(t["verify_cmd"], verify=fails)
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    events = _events(monkeypatch)
    cfg = _cfg(escalation={"temperatures": [0.7, 0.95], "tries_per_temp": 2})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 4  # four distinct signatures -> no early break
    out = capsys.readouterr().out
    assert LOOP_GUARD_MSG not in out
    assert events == []


def test_consecutive_fingerprint_breaker_stays_frozen(tmp_path, _seams,
                                                      monkeypatch, capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    fail_x = (1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_a - boom\n")
    fake = FakeRunCmd(t["verify_cmd"], verify=fail_x)
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    events = _events(monkeypatch)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 2})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 2
    out = capsys.readouterr().out
    assert "[fingerprint]" in out
    assert "breaking early to escalate" in out
    assert LOOP_GUARD_MSG not in out  # §3.5.4 fires first; guard stays additive
    assert events == []


def test_loop_guard_feeds_the_existing_escalation_path(tmp_path, _seams,
                                                       monkeypatch, capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    fail_x = (1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_a - boom\n")
    fail_y = (1, "1 failed in 0.3s\nFAILED tests/test_t9.py::test_b - bang\n")
    fake = FakeRunCmd(t["verify_cmd"], verify=[fail_x, fail_y, fail_x])
    chat = FakeChat(replies=[GOOD_REPLY])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    events = _events(monkeypatch)
    cfg = _cfg(escalation={"temperatures": [0.7, 0.95], "tries_per_temp": 3})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    out = capsys.readouterr().out
    assert ok is False
    assert attempts[0]["temp"] == 0.7 and attempts[-1]["temp"] == 0.95
    # temp 0.7: X, Y, X -> guard breaks at try 3 (X recurs), then the
    # existing escalation boundary runs; temp 0.95: X recurs -> break too.
    assert out.count(LOOP_GUARD_MSG) == 2
    assert "[escalate]" in out  # the break feeds the existing machinery
    assert events == [LOOP_GUARD_MSG, LOOP_GUARD_MSG]


def test_guard_ignores_pre_verify_failures(tmp_path, _seams, monkeypatch,
                                           capsys):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(1, "1 failed\n"))
    chat = FakeChat(replies=["I cannot help with that."])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    events = _events(monkeypatch)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 1
    assert attempts[0]["files"] == ""  # no-blocks attempt: no snapshot
    assert LOOP_GUARD_MSG not in capsys.readouterr().out
    assert events == []


# ---------- E: log_harness_event (bounded rotating domain log) -------------

def test_log_event_constants():
    assert harness._LOG_FILENAME == "beard-harness.log"
    assert harness._LOG_MAX_BYTES == 5000000
    assert harness._LOG_BACKUP_COUNT == 3
    assert harness._REPO_LOG_DIR == str(
        Path(harness.__file__).resolve().parent / "logs")


def test_log_event_writes_domain_line(tmp_path):
    msg = "Compacted 5 earlier Studio turns to keep VRAM context fast"
    assert harness.log_harness_event(msg, log_dir=str(tmp_path)) is True
    log_file = tmp_path / "beard-harness.log"
    assert log_file.exists()
    assert msg in log_file.read_text(encoding="utf-8")


def test_log_event_appends_across_calls(tmp_path):
    harness.log_harness_event("first domain line", log_dir=str(tmp_path))
    harness.log_harness_event("second domain line", log_dir=str(tmp_path))
    text = (tmp_path / "beard-harness.log").read_text(encoding="utf-8")
    assert "first domain line" in text
    assert "second domain line" in text
    assert len(text.splitlines()) == 2


def test_log_event_masks_secret_shaped_tokens(tmp_path):
    msg = "handoff queued with token %s" % _SYNTHETIC_SECRET
    harness.log_harness_event(msg, log_dir=str(tmp_path))
    text = (tmp_path / "beard-harness.log").read_text(encoding="utf-8")
    assert "sk-Ab***" in text
    assert _SYNTHETIC_SECRET not in text


def test_log_event_rejects_empty_messages(tmp_path):
    for bad in ("", "   ", None):
        assert harness.log_harness_event(bad, log_dir=str(tmp_path)) is False
    assert not (tmp_path / "beard-harness.log").exists()


def test_log_event_never_raises(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert harness.log_harness_event("hello",
                                     log_dir=str(blocker / "logs")) is False
    assert harness.log_harness_event("hello", log_dir=123) is False


def test_harness_source_passes_logging_audit():
    src = (ROOT / "harness.py").read_text(encoding="utf-8")
    assert write_guard.audit_logging_hygiene(src) == []


def test_gitignore_covers_rotated_log_backups():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines()]
    assert "*.log" in lines
    assert "logs/" in lines


# ---------- F: domain-event routing (thermal pauses + checkpoints) ---------

def test_thermal_hard_pause_rides_stdout_and_event(monkeypatch, capsys):
    sleeps = []
    monkeypatch.setattr(harness, "_sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: 90)
    events = _events(monkeypatch)
    cfg = _cfg()
    cfg["thermal"]["enabled"] = True
    harness.thermal_guard(cfg)
    out = capsys.readouterr().out
    assert sleeps == [45]
    assert "[thermal]" in out
    assert len(events) == 1
    assert events[0] == out.strip()


def test_thermal_soft_pause_rides_stdout_and_event(monkeypatch, capsys):
    sleeps = []
    monkeypatch.setattr(harness, "_sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: 80)
    events = _events(monkeypatch)
    cfg = _cfg()
    cfg["thermal"]["enabled"] = True
    harness.thermal_guard(cfg)
    out = capsys.readouterr().out
    assert sleeps == [15]
    assert "brief 15s cooldown" in out
    assert events == [out.strip()]


def test_thermal_disabled_writes_no_event(monkeypatch):
    monkeypatch.setattr(harness, "_sleep", lambda s: None)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: 99)
    events = _events(monkeypatch)
    harness.thermal_guard(_cfg())  # enabled False by default
    assert events == []


def test_checkpoint_regression_rides_stdout_and_event(monkeypatch, capsys):
    events = _events(monkeypatch)
    harness._report_full_suite_checkpoint(["tests/test_x.py::t"], 2)
    out = capsys.readouterr().out
    assert "[checkpoint]" in out and "REGRESSION" in out
    assert len(events) == 1 and "REGRESSION" in events[0]


def test_checkpoint_clean_rides_stdout_and_event(monkeypatch, capsys):
    events = _events(monkeypatch)
    harness._report_full_suite_checkpoint([], 3)
    out = capsys.readouterr().out
    assert "full suite clean" in out
    assert events == [out.strip()]


def test_checkpoint_end_of_pass_prefix_rides_event(monkeypatch, capsys):
    events = _events(monkeypatch)
    harness._report_full_suite_checkpoint([], 5, end_of_pass=True)
    out = capsys.readouterr().out
    assert "end of pass:" in out
    assert len(events) == 1 and "end of pass:" in events[0]


# ---------- G: docs + manifest + CHANGELOG ----------------------------------

def _tasks_text():
    return (ROOT / "tasks.json").read_text(encoding="utf-8")


def _arch_text():
    return (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")


def _section42_text():
    text = _arch_text()
    assert "## 42." in text, "ARCHITECTURE.md must define section 42"
    return text[text.index("## 42."):]


def _section51_text():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 51." in text, "HARNESS_ARCHITECTURE.md must define section 51"
    return text[text.index("## 51."):]


def test_architecture_section42_cues():
    section = _section42_text()
    for needle in ("T92", "compact_studio_history",
                   "[Compacted earlier session recap]", "VRAM context fast",
                   "detect_repeat_edit_loop", "repeated identical patch",
                   "GPU time", "log_harness_event", "beard-harness.log",
                   "RotatingFileHandler", "mask_secret"):
        assert needle in section, needle
    assert "rotat" in section.lower()


def test_harness_architecture_section51_cues():
    section = _section51_text()
    for needle in ("T92", "compact_studio_history", "VRAM context fast",
                   "detect_repeat_edit_loop", "log_harness_event",
                   "beard-harness.log"):
        assert needle in section, needle
    assert "rotat" in section.lower()


def test_section1_rows_carry_t92():
    text = _arch_text()
    for module in ("harness.py", "dashboard.py", "architect_compiler.py"):
        row = next(ln for ln in text.splitlines()
                   if ln.startswith("| `%s`" % module))
        assert "T92 (§42)" in row, module


def test_manifest_t92_entry_shape():
    tickets = json.loads(_tasks_text())["tickets"]
    matches = [t for t in tickets if t.get("id") == "T92"]
    assert len(matches) == 1
    t = matches[0]
    assert t["title"]
    assert t["depends_on"] == ["T91"]
    for rel in ("CHANGELOG.md", "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
                ".gitignore", "architect_compiler.py", "dashboard.py",
                "harness.py", "tasks.json",
                "tests/test_context_compaction_and_loop_guard.py"):
        assert rel in t["scope_files"], rel
    assert t["spec_refs"] == ["ARCHITECTURE.md §42",
                              "HARNESS_ARCHITECTURE.md §51"]
    assert t["verify_cmd"].startswith(".venv/bin/python -m pytest ")
    assert t["verify_cmd"].endswith(" -q")
    assert t["status"] in ("pending", "done")
    if t["status"] == "done":
        assert t.get("result")


def test_scope_files_exist_on_disk():
    tickets = json.loads(_tasks_text())["tickets"]
    t = next(t for t in tickets if t.get("id") == "T92")
    for rel in t["scope_files"]:
        assert (ROOT / rel).exists(), rel


def test_manifest_validates_count_independent():
    data = json.loads(_tasks_text())
    assert config.validate_manifest(data) == []
    tickets = data["tickets"]
    assert len([t for t in tickets if t.get("id") == "T92"]) == 1
    assert len(tickets) >= 92


def test_changelog_t92_bullet_newest_first():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]" in text
    assert "- T92 " in text
    i92 = text.index("- T92 ")
    i91 = text.index("- T91 ")
    assert i92 < i91  # newest-first: T92 sits directly above T91


# ---------- H: cross-cutting coherence (frozen contracts) -------------------

def test_system_prompt_keeps_frozen_baselines():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert "BASE_ARCHITECTURE.md section 24" in prompt  # T91 outcome segment
    assert "BASE_ARCHITECTURE.md section 20" in prompt  # T83 logging baseline


def test_builder_signatures_stay_frozen():
    assert list(inspect.signature(ac.build_architecture_prompt).parameters) == [
        "transcript", "existing_context", "layers", "implicit_needs",
        "ui_design_spec", "extra_blocks"]
    assert list(inspect.signature(ac.build_tasks_prompt).parameters) == [
        "architecture_md", "transcript", "existing_context", "layers",
        "implicit_needs", "ui_design_spec", "test_cap"]


def test_execute_ticket_signature_frozen():
    assert list(inspect.signature(harness.execute_ticket).parameters) == [
        "cfg", "wt_dir", "ticket", "telemetry", "manifest_data"]


def test_chat_send_validation_frozen():
    # T94 (§44): the trailing model_override picker kwarg extends the
    # frozen parameter list; AR-004 adds the trailing cfg parameter
    # (server-owned configuration propagation) additively. The
    # validation behavior below is unchanged - direct calls keep the
    # frozen one-arg form (cfg defaults to None).
    assert list(inspect.signature(dashboard.architect_chat_send).parameters) == [
        "messages", "role", "target_path", "model_override", "cfg"]
    with pytest.raises(ValueError):
        dashboard.architect_chat_send([])
    with pytest.raises(ValueError):
        dashboard.architect_chat_send([_msg("user", "hi")], role="not_a_role")