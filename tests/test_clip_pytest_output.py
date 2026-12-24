"""Two-step TDD suite for T21 (ARCHITECTURE.md §11.1) - committed red up-front;
stays red until boa.clip_pytest_output lands and harness.py wires it into the
scoped/regression clipping sites.

Pure-function clipping tests plus two execute_ticket wiring tests through
injected run_cmd/chat seams. No network, no GPU, no real sleeps (§6.5).
"""
import inspect

import boa
import harness

GOOD_REPLY = '<file path="mod.py">\nVALUE: int = 1\n</file>\n'

FAILING_IDS = ["tests/test_w.py::test_case_%02d" % i for i in range(16)]


def _long_failure_output():
    """~8 KB pytest -q style output carrying 16 FAILED blocks.

    Plain boa.clip(out, 1300, 1800) keeps only the first ~2 and last ~3
    blocks, so the FAILED lines of the middle blocks are lost - the exact
    failure mode clip_pytest_output exists to prevent.
    """
    parts = ["$ .venv/bin/python -m pytest tests/test_w.py -q", ""]
    for i, tid in enumerate(FAILING_IDS):
        parts += [
            "______ test_case_%02d ______" % i,
            "",
            "    @pytest.mark.parametrize('case', range(%d))" % i,
            "    def test_case_%02d():" % i,
            "        # deterministic setup so the middle of the run truncates",
            "        setup_payload = build_payload(index=%d, seed=%d)" % (i, i),
            "        assert helper(i) == expected[i], 'mismatch'",
            "E       AssertionError: mismatch",
            "E       assert 1 == 2",
            "",
            "FAILED %s - AssertionError: mismatch" % tid,
            "",
        ]
    parts.append("=========== 16 failed in 2.50s ===========")
    return "\n".join(parts)


def _cfg():
    return {
        "roles": {
            "implementer": {"url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7},
            "planner_and_triage": {"url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35},
            "deep_audit": {"url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.7},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 2},
        "schedule": {"cutoff": "23:59", "max_ticket_passes": 3},
        "thermal": {"enabled": False},
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000, "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "regression_cmd": None},
    }
def _wire(tmp_path, monkeypatch, verify_outputs):
    """Inject the run_cmd/chat/server seams around one failing ticket."""
    wt = tmp_path / "wt"
    (wt / "tests").mkdir(parents=True)
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    ticket = {"id": "T1", "title": "wiring", "status": "pending",
              "depends_on": [], "scope_files": ["mod.py"], "spec_refs": [],
              "notes": "Implement VALUE in mod.py",
              "verify_cmd": ".venv/bin/python -m pytest tests/test_w.py -q"}
    events = []
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: events.append(("ensure", role)))
    monkeypatch.setattr(harness, "note_ticket_completed",
                        lambda: events.append(("note",)))
    monkeypatch.setattr(harness, "stop_active_server",
                        lambda cfg: events.append(("stop",)))
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    outputs = list(verify_outputs)

    class FakeRun:
        def __init__(self):
            self.calls = []
            self.staged = False
            self.commits = []

        def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
            c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
            self.calls.append(c)
            if c == ticket["verify_cmd"]:
                return (1, outputs.pop(0) if len(outputs) > 1 else outputs[0])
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

    fake = FakeRun()
    monkeypatch.setattr(harness, "run_cmd", fake)

    chat_calls = []

    def fake_chat(url, model, messages, temperature=1.0, timeout=1800):
        chat_calls.append({"url": url, "model": model, "messages": messages})
        head = messages[0].get("content", "") if messages else ""
        if "autonomous software engineer" in head:
            return GOOD_REPLY
        return "Lesson: keep every failing test name observable."

    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    return wt, ticket, fake, chat_calls, events


def test_signature_defaults_head_1300_tail_1800():
    params = inspect.signature(boa.clip_pytest_output).parameters
    assert params["head"].default == 1300
    assert params["tail"].default == 1800


def test_short_output_passthrough_unchanged():
    out = "1 passed in 0.01s\n"
    assert boa.clip_pytest_output(out) == out
    assert boa.MIDDLE_SEPARATOR not in boa.clip_pytest_output(out)
    assert "--- All Failing Tests ---" not in boa.clip_pytest_output(out)


def test_truncated_output_keeps_every_failing_line():
    out = _long_failure_output()
    assert len(out) > 1300 + 1800  # the fixture must actually truncate
    result = boa.clip_pytest_output(out)
    clipped = boa.clip(out, 1300, 1800)
    assert result.startswith(clipped)
    assert boa.MIDDLE_SEPARATOR in result
    assert "--- All Failing Tests ---" in result
    block = result.split("--- All Failing Tests ---", 1)[1]
    for tid in FAILING_IDS:
        assert ("FAILED " + tid) in block, tid


def test_plain_clip_loses_failing_lines_that_the_block_preserves():
    out = _long_failure_output()
    plain = boa.clip(out, 1300, 1800)
    preserved = boa.clip_pytest_output(out)
    lost = [tid for tid in FAILING_IDS if ("FAILED " + tid) not in plain]
    assert lost, "fixture must defeat plain boa.clip truncation"
    for tid in lost:
        assert ("FAILED " + tid) in preserved, tid


def test_error_lines_included_in_block():
    out = _long_failure_output()
    for tid in FAILING_IDS:
        out = out.replace("FAILED " + tid, "ERROR " + tid)
    result = boa.clip_pytest_output(out)
    assert "--- All Failing Tests ---" in result
    block = result.split("--- All Failing Tests ---", 1)[1]
    for tid in FAILING_IDS:
        assert ("ERROR " + tid) in block, tid


def test_truncated_output_without_failures_gets_no_block():
    filler = "\n".join(
        "E       noise line %03d padded so the run definitely truncates" % i
        for i in range(220))
    out = "$ .venv/bin/python -m pytest tests/test_w.py -q\n" + filler
    assert len(out) > 1300 + 1800
    result = boa.clip_pytest_output(out)
    assert "--- All Failing Tests ---" not in result
    assert result == boa.clip(out, 1300, 1800)


def test_attempt_record_output_keeps_all_failing_lines(tmp_path, monkeypatch):
    out1 = _long_failure_output()
    out2 = out1.replace("mismatch", "mismatch2")  # distinct fingerprints: no stuck-loop break
    wt, ticket, fake, chat_calls, events = _wire(tmp_path, monkeypatch, [out1, out2])
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, ticket)
    assert ok is False
    assert len(attempts) == 2
    for rec in attempts:
        parts = rec["output"].split("--- All Failing Tests ---", 1)
        assert len(parts) == 2, "clipped output must carry the failing-tests block"
        for tid in FAILING_IDS:
            assert ("FAILED " + tid) in parts[1], tid


def test_next_attempt_feedback_prompt_keeps_all_failing_lines(tmp_path, monkeypatch):
    out1 = _long_failure_output()
    out2 = out1.replace("mismatch", "mismatch2")
    wt, ticket, fake, chat_calls, events = _wire(tmp_path, monkeypatch, [out1, out2])
    harness.execute_ticket(_cfg(), wt, ticket)
    impl_calls = [c for c in chat_calls
                  if "autonomous software engineer" in (c["messages"][0].get("content", ""))]
    assert len(impl_calls) == 2
    feedback = impl_calls[1]["messages"][-1]["content"]
    assert "Verification" in feedback
    for tid in FAILING_IDS:
        assert ("FAILED " + tid) in feedback, tid