"""Two-step TDD suite for T22 (ARCHITECTURE.md §11.2) - committed red up-front;
stays red until config.py/harness.py land the two-step escalation default, the
null-cutoff overlay, and per-ticket role routing.

Covers: the two-step escalation default + configurability, the null-cutoff
runtime overlay (validate/merge/past_cutoff), per-ticket "role" routing
through execute_ticket (chat url/model + ensure_server events), the
default/empty/unknown fallbacks, single_model_mode collapse, and
stop_requested honored between attempts. Injected seams only; no network,
no GPU, no real sleeps (§6.5).
"""
import datetime as dt
import json

import config
import harness

GOOD_REPLY = '<file path="mod.py">\nVALUE: int = 1\n</file>\n'


def _cfg(**over):
    cfg = {
        "roles": {
            "implementer": {"url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7},
            "planner_and_triage": {"url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35},
            "deep_audit": {"url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.7},
        },
        "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 2},
        "schedule": {"cutoff": "23:59", "max_ticket_passes": 3},
        "single_model_mode": False,
        "single_model": {"url": "http://single/v1/chat/completions",
                         "model": "local-model"},
        "thermal": {"enabled": False},
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800, "result_head": 1000,
                     "result_tail": 2000, "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "regression_cmd": None},
    }
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(cfg.get(key), dict):
            cfg[key].update(val)
        else:
            cfg[key] = val
    return cfg


def _run_ticket(monkeypatch, tmp_path, ticket_extra=None, cfg=None):
    """Drive one passing execute_ticket run with every seam injected."""
    cfg = cfg if cfg is not None else _cfg()
    wt = tmp_path / "wt"
    (wt / "tests").mkdir(parents=True)
    ticket = {"id": "T5", "title": "routing", "status": "pending", "depends_on": [],
              "scope_files": ["mod.py"], "spec_refs": [], "notes": "n",
              "verify_cmd": ".venv/bin/python -m pytest tests/test_t5.py -q"}
    if ticket_extra:
        ticket.update(ticket_extra)
    events = []
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: events.append(("ensure", role)))
    monkeypatch.setattr(harness, "note_ticket_completed",
                        lambda: events.append(("note",)))
    monkeypatch.setattr(harness, "stop_active_server",
                        lambda cfg: events.append(("stop",)))
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)

    class FakeRun:
        def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
            c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
            if c == ticket["verify_cmd"]:
                return (0, "1 passed in 0.01s\n")
            return (0, "")

    monkeypatch.setattr(harness, "run_cmd", FakeRun())
    chat_calls = []

    def fake_chat(url, model, messages, temperature=1.0, timeout=1800):
        chat_calls.append({"url": url, "model": model, "temperature": temperature})
        return GOOD_REPLY

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    ok, detail, attempts = harness.execute_ticket(cfg, wt, ticket)
    return ok, detail, attempts, events, chat_calls
def test_default_escalation_is_two_step():
    assert config.DEFAULT_CONFIG["escalation"]["temperatures"] == [0.7, 0.95]


def test_escalation_stays_configurable(tmp_path):
    p = tmp_path / "harness_config.json"
    p.write_text(json.dumps({"escalation": {"temperatures": [0.5, 0.8, 1.0]}}),
                 encoding="utf-8")
    cfg = config.load_config(str(p))
    assert cfg["escalation"]["temperatures"] == [0.5, 0.8, 1.0]
    p.write_text(json.dumps({"escalation": {"temperatures": [0.9, 0.7]}}),
                 encoding="utf-8")
    raised = False
    try:
        config.load_config(str(p))
    except ValueError:
        raised = True
    assert raised


def test_null_cutoff_overlay_validation():
    assert config.validate_runtime_overlay({"schedule": {"cutoff": None}}) == []
    assert config.validate_runtime_overlay({"schedule": {"cutoff": "25:00"}})
    assert config.validate_runtime_overlay({"schedule": {"cutoff": "1430"}})
    assert config.validate_runtime_overlay({"schedule": {"cutoff": 5}})


def test_null_cutoff_write_merge_roundtrip(tmp_path):
    p = tmp_path / ".harness_runtime.json"
    config.write_runtime_overlay(p, {"schedule": {"cutoff": "09:00"}})
    merged = config.write_runtime_overlay(p, {"schedule": {"cutoff": None}})
    assert merged["schedule"]["cutoff"] is None
    assert json.loads(p.read_text(encoding="utf-8"))["schedule"]["cutoff"] is None
    assert config.load_runtime_overlay(p)["schedule"]["cutoff"] is None
    base = {"schedule": {"cutoff": "14:30", "max_ticket_passes": 3}}
    out = config.apply_runtime_overlay(base, {"schedule": {"cutoff": None}})
    assert out["schedule"]["cutoff"] is None
    assert out["schedule"]["max_ticket_passes"] == 3
    assert base["schedule"]["cutoff"] == "14:30"


def test_past_cutoff_falsy_cutoff_is_never_past(monkeypatch):
    Real = dt.datetime

    class Clock:
        @staticmethod
        def now():
            return Real(2000, 1, 1, 12, 0)

    monkeypatch.setattr(harness.datetime, "datetime", Clock)
    assert harness.past_cutoff({"schedule": {"cutoff": None}}) is False
    assert harness.past_cutoff({"schedule": {"cutoff": ""}}) is False
    assert harness.past_cutoff({"schedule": {"cutoff": "11:59"}}) is False
    assert harness.past_cutoff({"schedule": {"cutoff": "12:00"}}) is True
def test_ticket_role_routes_to_planner(monkeypatch, tmp_path):
    ok, detail, attempts, events, chat_calls = _run_ticket(
        monkeypatch, tmp_path, ticket_extra={"role": "planner_and_triage"})
    assert ok is True
    assert ("ensure", "planner_and_triage") in events
    assert ("ensure", "implementer") not in events
    assert chat_calls[0]["url"] == "http://plan/v1/chat/completions"
    assert chat_calls[0]["model"] == "plan-model"


def test_ticket_role_default_is_implementer(monkeypatch, tmp_path):
    ok, detail, attempts, events, chat_calls = _run_ticket(monkeypatch, tmp_path)
    assert ok is True
    assert ("ensure", "implementer") in events
    assert chat_calls[0]["url"] == "http://impl/v1/chat/completions"
    assert chat_calls[0]["model"] == "impl-model"


def test_ticket_role_empty_falls_back(monkeypatch, tmp_path):
    ok, detail, attempts, events, chat_calls = _run_ticket(
        monkeypatch, tmp_path, ticket_extra={"role": ""})
    assert ok is True
    assert ("ensure", "implementer") in events
    assert chat_calls[0]["url"] == "http://impl/v1/chat/completions"


def test_ticket_role_unknown_falls_back_with_warning(monkeypatch, tmp_path, capsys):
    ok, detail, attempts, events, chat_calls = _run_ticket(
        monkeypatch, tmp_path, ticket_extra={"role": "auditor"})
    assert ok is True
    assert ("ensure", "implementer") in events
    assert chat_calls[0]["url"] == "http://impl/v1/chat/completions"
    assert "auditor" in capsys.readouterr().out


def test_ticket_role_deep_audit(monkeypatch, tmp_path):
    ok, detail, attempts, events, chat_calls = _run_ticket(
        monkeypatch, tmp_path, ticket_extra={"role": "deep_audit"})
    assert ok is True
    assert ("ensure", "deep_audit") in events
    assert chat_calls[0]["url"] == "http://audit/v1/chat/completions"
    assert chat_calls[0]["model"] == "audit-model"


def test_single_model_mode_collapses_every_role(monkeypatch, tmp_path):
    cfg = _cfg(single_model_mode=True)
    ok, detail, attempts, events, chat_calls = _run_ticket(
        monkeypatch, tmp_path, ticket_extra={"role": "planner_and_triage"}, cfg=cfg)
    assert ok is True
    assert chat_calls[0]["url"] == "http://single/v1/chat/completions"
    assert chat_calls[0]["model"] == "local-model"
def test_stop_requested_halts_between_attempts(monkeypatch, tmp_path):
    wt = tmp_path / "wt"
    (wt / "tests").mkdir(parents=True)
    ticket = {"id": "T6", "title": "stop", "status": "pending", "depends_on": [],
              "scope_files": ["mod.py"], "spec_refs": [], "notes": "n",
              "verify_cmd": ".venv/bin/python -m pytest tests/test_t6.py -q"}
    events = []
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: events.append(("ensure", role)))
    monkeypatch.setattr(harness, "note_ticket_completed",
                        lambda: events.append(("note",)))
    monkeypatch.setattr(harness, "stop_active_server",
                        lambda cfg: events.append(("stop",)))
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)

    class FakeRun:
        def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
            c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
            if c == ticket["verify_cmd"]:
                return (1, "1 failed in 0.3s\nFAILED tests/test_t6.py::a - boom\n")
            return (0, "")

    monkeypatch.setattr(harness, "run_cmd", FakeRun())

    def fake_chat(url, model, messages, temperature=1.0, timeout=1800):
        return GOOD_REPLY

    monkeypatch.setattr(harness, "chat_completion", fake_chat)

    seq = [False, False, True]  # entry check, try-1 check, try-2 check
    state = {"i": 0}

    def fake_stop(arg):
        i = state["i"]
        state["i"] += 1
        return seq[i] if i < len(seq) else False

    monkeypatch.setattr(harness, "runtime_stop_requested", fake_stop)
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, ticket)
    assert ok is False
    assert "stop_requested" in detail
    assert len(attempts) == 1