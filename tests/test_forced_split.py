"""Two-step TDD suite for T23 (ARCHITECTURE.md §11.3) - committed red up-front;
stays red until harness.py lands forced sub-ticket splitting on broad
failures, the scorecard failure counts, and the ensure_server dedupe.

Forced split: failed_count >= 8 or > 10 total tests (passed + failed +
error) after Pass 1 requires a split; hint-only/malformed/failed planner
verdicts are replaced by a synthesized fallback split. Polish-only is
never split (§10.3); a split failing revalidation reverts to a hint (§3.3).
Injected seams only; no network, no GPU, no real sleeps (§6.5).
"""
from pathlib import Path

import harness

HINT_VERDICT = '{"action": "hint", "hint": "check the boundary case"}'
SPLIT_VERDICT = ('{"action": "split", "reason": "halve the assertions", '
                 '"sub_a": "first half", "sub_b": "second half"}')


def _cfg(polish=False):
    return {"schedule": {"max_ticket_passes": 3},
            "clipping": {"result_tail": 200, "pytest_head": 1300, "pytest_tail": 1800},
            "runtime": {"chat_timeout_sec": 5},
            "polish_only": polish,
            "roles": {"planner_and_triage": {"temperature": 0.3,
                                             "url": "http://plan/v1/chat/completions",
                                             "model": "plan-model"}}}


def _att(passed=0, failed=0, error=0):
    return {"temp": 0.7, "try": 1, "passed": False, "passed_count": passed,
            "failed_count": failed, "skipped_count": 0, "error_count": error,
            "fingerprint": "f", "files": ""}


def _blocked(tid="T7", attempts=None, best=0, scope=("a.py",), notes="n"):
    return {"id": tid, "title": "t " + tid, "status": "blocked", "depends_on": [],
            "scope_files": list(scope), "spec_refs": [], "notes": notes,
            "verify_cmd": ".venv/bin/python -m pytest tests/test_x.py -q",
            "result": "FAILED tests/test_x.py::a - boom\n" * 30,
            "best_passed_count": best, "_attempts": attempts or []}


def _wire(monkeypatch, replies=None, exc=None):
    events = []
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: events.append(("ensure", role)))
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    monkeypatch.setattr(harness, "synthesize_best_boilerplate",
                        lambda cfg, wt, t, atts: events.append(("synth", t["id"]))
                        or (True, "fake"))
    calls = []

    def fake_chat(url, model, messages, temperature=1.0, timeout=1800):
        calls.append(messages)
        if exc is not None:
            raise exc
        if replies:
            return replies.pop(0) if len(replies) > 1 else replies[0]
        return ""

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    return events, calls


def _ids(man):
    return [t["id"] for t in man["tickets"]]
def test_forced_split_on_eight_failures(monkeypatch):
    t = _blocked(attempts=[_att(failed=8)])  # scope 1, short notes: not eligible pre-v3.1
    man = {"tickets": [t]}
    _wire(monkeypatch, replies=[HINT_VERDICT])
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    assert _ids(man) == ["T7a", "T7b"]
    assert man["tickets"][1]["depends_on"] == ["T7a"]
    assert all(x["status"] == "pending" for x in man["tickets"])
    assert man["tickets"][0]["scope_files"] == ["a.py"]
    assert man["tickets"][1]["scope_files"] == ["a.py"]


def test_forced_split_over_ten_total_tests(monkeypatch):
    t = _blocked(attempts=[_att(passed=5, failed=0, error=6)], best=5)  # total 11 > 10
    man = {"tickets": [t]}
    _wire(monkeypatch, replies=[HINT_VERDICT])
    harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1)
    assert _ids(man) == ["T7a", "T7b"]


def test_forced_split_malformed_verdict_gets_fallback_split(monkeypatch):
    t = _blocked(attempts=[_att(failed=9)])
    man = {"tickets": [t]}
    _wire(monkeypatch, replies=["sorry, I cannot answer in JSON"])
    harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1)
    assert _ids(man) == ["T7a", "T7b"]
    assert "part a" in man["tickets"][0]["title"]
    assert "part b" in man["tickets"][1]["title"]


def test_forced_split_chat_failure_gets_fallback_split(monkeypatch):
    t = _blocked(attempts=[_att(failed=8, passed=1)], best=1)
    man = {"tickets": [t]}
    _wire(monkeypatch, exc=RuntimeError("model down"))
    harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1)
    assert _ids(man) == ["T7a", "T7b"]
    assert all(x["status"] == "pending" for x in man["tickets"])
def test_below_threshold_not_eligible_stays_hint(monkeypatch):
    t = _blocked(attempts=[_att(passed=2, failed=3)])  # best 0, failed 3 < 8, total 5 <= 10
    man = {"tickets": [t]}
    _wire(monkeypatch, replies=["- b1\n- b2\n- b3\n- b4"])
    assert harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1) is True
    assert _ids(man) == ["T7"]
    assert t["status"] == "pending"
    assert "[hint]" in t["notes"] and "Root-Cause Hint" in t["notes"]


def test_below_threshold_eligible_hint_verdict_honored(monkeypatch):
    t = _blocked(attempts=[_att(passed=2, failed=3)], best=2)  # eligible via best>0, below force
    man = {"tickets": [t]}
    _wire(monkeypatch, replies=[HINT_VERDICT])
    harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1)
    assert _ids(man) == ["T7"]
    assert t["status"] == "pending"
    assert "check the boundary case" in t["notes"]


def test_polish_only_never_splits_even_forced(monkeypatch):
    t = _blocked(attempts=[_att(failed=8)], best=0)
    man = {"tickets": [t]}
    _wire(monkeypatch, replies=[SPLIT_VERDICT])
    harness.requeue_blocked_with_hints(_cfg(polish=True), Path("/tmp/wt"), man, 1)
    assert _ids(man) == ["T7"]
    assert t["status"] == "pending"


def test_split_validation_failure_reverts_to_hint(monkeypatch):
    t = _blocked(attempts=[_att(failed=8)])
    blocker = {"id": "T7a", "title": "existing subticket", "status": "pending",
               "depends_on": [], "scope_files": ["z.py"], "spec_refs": [],
               "notes": "n", "verify_cmd": ".venv/bin/python -m pytest tests/test_z.py -q"}
    man = {"tickets": [t, blocker]}
    _wire(monkeypatch, replies=[SPLIT_VERDICT])
    harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1)
    assert _ids(man) == ["T7", "T7a"]
    assert t["status"] == "pending"
    assert "[hint]" in t["notes"]


def test_attach_scorecard_persists_failure_counts():
    t = {"id": "T1"}
    attempts = [
        {"temp": 0.7, "try": 1, "passed": False, "passed_count": 2,
         "failed_count": 9, "skipped_count": 0, "error_count": 1,
         "fingerprint": "f1", "files": "", "output": "x" * 5000},
        {"temp": 0.95, "try": 1, "passed": True, "passed_count": 5,
         "failed_count": 0, "skipped_count": 0, "error_count": 0,
         "fingerprint": "", "files": "", "output": "y"},
    ]
    harness.attach_scorecard(t, attempts)
    assert t["best_passed_count"] == 5
    assert t["high_water"] == {"temp": 0.95, "try": 1}
    first = t["_attempts"][0]
    assert first["failed_count"] == 9
    assert first["error_count"] == 1
    assert "output" not in first


def test_ensure_server_deduped(monkeypatch):
    t = _blocked(attempts=[_att(passed=1, failed=2)])
    man = {"tickets": [t]}
    events, _ = _wire(monkeypatch, replies=["- hint"])
    harness.requeue_blocked_with_hints(_cfg(), Path("/tmp/wt"), man, 1)
    assert events.count(("ensure", "planner_and_triage")) == 1