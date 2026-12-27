"""Two-step TDD suite for ticket T50 (ARCHITECTURE.md §14.5).

Committed red up front; stays red until the Cline-style Plan/Act flow
lands: the #studio-mode-toggle DOM (default Plan Mode) + en/de/es i18n
keys, the #studio-plan-card rendering with #approve-plan-btn wiring,
distill_approved_plan() stripping conversational noise while preserving
concrete requirements, POST /api/architect/compile accepting the
distilled approved plan (approved_plan flag + .harness_approved_plan.md
handoff artifact), and .gitignore coverage. Loopback probes and static
marker checks only - no server sleeps, no network (§6.5). The frozen
marker suites (test_dashboard_ui_integrity, test_dashboard_ux,
test_i18n_and_analytics, test_studio_consensus) stay untouched and
green; the approve handoff snapshots the thread and appends a plain-English divider bubble (T78 §28) so the
frozen two-occurrence "chatHistory = []" integrity pin stays exact.
"""
import copy
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard


@pytest.fixture()
def base_url(tmp_path):
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG),
                                  root=str(tmp_path))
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


def _script():
    html = dashboard.index_html()
    match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
    assert match, "index_html must contain a <script> block"
    return match.group(1)


def _js_fn(name):
    script = _script()
    match = re.search(r"function %s\(\)\s*\{(.*?)\n\}" % name,
                      script, re.DOTALL)
    assert match, "function %s not found in the script block" % name
    return match.group(1)


_T50_KEYS = ("studio_mode_plan", "studio_mode_act", "generate_plan_summary",
             "plan_card_title", "plan_card_goal", "plan_card_files",
             "plan_card_tests", "revise_plan", "approve_plan_reset",
             "approval_banner")


def _ok_continuation(captured):
    """A fake compile_project_continuation that records the transcript."""
    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None):
        captured["transcript"] = transcript
        return {"ok": True, "mode": "in_place", "target": str(target_path),
                "source": str(target_path), "branch": None,
                "backup_dir": None, "backed_up": [],
                "written": ["ARCHITECTURE.md"], "errors": [], "merged": False}
    return fake_continuation


# --- T50: mode toggle DOM + i18n ------------------------------------------------


def test_mode_toggle_dom_defaults_to_plan_mode():
    html = dashboard.index_html()
    match = re.search(r'<button[^>]*id="studio-mode-toggle"[^>]*>', html)
    assert match, "missing #studio-mode-toggle button"
    tag = match.group(0)
    assert 'data-i18n="studio_mode_plan"' in tag
    assert "secondary" in tag  # §12.3: never a primary action here
    assert ">Plan Mode<" in html  # the default visible label
    script = _script()
    for fn in ("toggleStudioMode", "setStudioMode"):
        assert ("function %s(" % fn) in script, "missing handler: %s" % fn


def test_t50_i18n_keys_present_in_all_languages():
    for lang in ("en", "de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        for key in _T50_KEYS:
            value = table.get(key)
            assert isinstance(value, str) and value.strip(), (
                "%s: key %r missing or empty" % (lang, key))


# --- T50: approved plan card DOM + wiring ---------------------------------------


def test_plan_card_and_banner_hidden_by_default_and_wired():
    html = dashboard.index_html()
    card = re.search(r'<div id="studio-plan-card"[^>]*>', html)
    assert card, "missing #studio-plan-card"
    assert "display:none" in card.group(0)
    banner = re.search(r'<div id="studio-approval-banner"[^>]*>', html)
    assert banner, "missing #studio-approval-banner"
    assert "display:none" in banner.group(0)
    assert 'role="status"' in banner.group(0)  # §12.5 a11y floor
    approve = re.search(r'<button[^>]*id="approve-plan-btn"[^>]*>', html)
    assert approve and 'onclick="approvePlan()"' in approve.group(0)
    revise = re.search(r'<button[^>]*id="revise-plan-btn"[^>]*>', html)
    assert revise and 'onclick="revisePlan()"' in revise.group(0)
    generate = re.search(r'<button[^>]*id="generate-plan-btn"[^>]*>', html)
    assert generate and 'onclick="generatePlanSummary()"' in generate.group(0)
    for dom_id in ("plan-goal", "plan-files", "plan-tests",
                   "plan-badge-folder", "plan-badge-mode",
                   "plan-badge-tasks"):
        assert ('id="%s"' % dom_id) in html, "missing #%s" % dom_id
    script = _script()
    for fn in ("renderPlanCard", "approvePlan", "revisePlan",
               "generatePlanSummary", "estimatePlanTaskCount"):
        assert ("function %s(" % fn) in script, "missing handler: %s" % fn


def test_consensus_renders_plan_card_and_preamble_stays_frozen():
    assert "renderPlanCard()" in _js_fn("updateConsensusNotice")
    script = _script()
    # T30 drift guard: the renderChat preamble stays byte-stable.
    assert re.search(
        r"function renderChat\(\)\s*\{\s*updateConsensusNotice\(\);", script)


# --- T50/T78: approve handoff preserves the thread (divider bubble) -----------


def test_approve_plan_snapshots_then_appends_divider():
    script = _script()
    body = _js_fn("approvePlan")
    assert "chatHistory.slice()" in body
    # T78 (§28): the visible thread is preserved - a plain-English divider
    # bubble joins chatHistory instead of wiping it, so builders can scroll
    # back and keep asking questions mid-build.
    assert "Scroll up anytime to review our discussion" in body
    assert "chatHistory.length = 0" not in body
    assert 'setStudioMode("act")' in body
    # The integrity gate pins exactly two "chatHistory = []" occurrences
    # (declaration + clearChat); the handoff must not add a third.
    assert script.count("chatHistory = []") == 2


def test_compile_project_gates_plan_mode_and_sends_approved_plan():
    body = _js_fn("compileProject")
    # Plan-mode gate: no compile without an approved plan (or Act Mode).
    assert 'studioMode === "plan"' in body
    assert "approvedPlanMessages.length" in body
    # Approved branch maps the snapshot; the frozen unapproved shape survives.
    assert "approvedPlanMessages.map" in body
    assert "chatHistory.map" in body
    assert 'm.role + ": " + m.content' in body
    assert '.join("\\n")' in body
    assert "approved_plan" in body


def test_clear_chat_resets_approval_state():
    assert "approvedPlanMessages = []" in _js_fn("clearChat")


# --- T50: distill_approved_plan --------------------------------------------------

_T50_NOISE = ("Thanks!", "Got it", "sounds good",
              "Let me know if you need anything")
_T50_REQ_BULLET = "- The CLI must accept a --name argument"
_T50_REQ_FILE = "tests/test_greet.py holds the red suite"
_T50_REQ_SIG = "def greet(name: str) -> str"
_T50_REQ_CONSTRAINT = "Never write outside the project folder"


def _t50_conversation():
    return [
        {"role": "user", "content": "I want a tiny CLI greeting tool"},
        {"role": "assistant", "content": "Great idea! " + _T50_REQ_BULLET},
        {"role": "user", "content": _T50_NOISE[0]},
        {"role": "assistant", "content": _T50_NOISE[2]},
        {"role": "user", "content": _T50_REQ_FILE},
        {"role": "assistant", "content": _T50_NOISE[3]},
        {"role": "assistant",
         "content": ("Sure! " + ac.CONSENSUS_OPENING + "\n"
                     "## Module Boundaries\n" + _T50_REQ_SIG + "\n"
                     + ac.CONSENSUS_CLOSING)},
        {"role": "user", "content": _T50_NOISE[1]},
        {"role": "assistant", "content": _T50_REQ_CONSTRAINT},
    ]


def test_distill_strips_noise_and_preserves_requirements():
    out = ac.distill_approved_plan(_t50_conversation())
    assert isinstance(out, str) and out
    for noise in _T50_NOISE:
        assert noise not in out, "noise survived: %r" % noise
    assert ac.CONSENSUS_OPENING not in out
    assert ac.CONSENSUS_CLOSING not in out
    for req in (_T50_REQ_BULLET, _T50_REQ_FILE, _T50_REQ_SIG,
                _T50_REQ_CONSTRAINT):
        assert req in out, "requirement lost: %r" % req
    assert "## Goal" in out
    assert "## Requirements" in out
    assert "## Agreed Specification" in out
    assert "I want a tiny CLI greeting tool" in out


def test_distill_accepts_all_input_shapes_and_degrades_cleanly():
    msgs = _t50_conversation()
    text = "\n".join("%s: %s" % (m["role"], m["content"]) for m in msgs)
    a = ac.distill_approved_plan(msgs)
    b = ac.distill_approved_plan(text)
    assert isinstance(a, str) and a and isinstance(b, str) and b
    assert _T50_REQ_SIG in a and _T50_REQ_FILE in b
    noise_only = [{"role": "user", "content": "Thanks!"},
                  {"role": "assistant", "content": "Got it"}]
    assert ac.distill_approved_plan(noise_only) == ""
    assert ac.distill_approved_plan(None) == ""
    assert ac.distill_approved_plan("") == ""
    assert ac.distill_approved_plan([{"role": "user", "content": 42}]) == ""


# --- T50: the compile handoff (loopback) ------------------------------------------


def test_compile_endpoint_distills_approved_plan_and_writes_artifact(
        monkeypatch, base_url, tmp_path):
    captured = {}
    monkeypatch.setattr(ac, "compile_project_continuation",
                        _ok_continuation(captured))
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    target = tmp_path / "proj"
    noisy = ("user: Thanks!\nassistant: " + ac.CONSENSUS_OPENING + "\n"
             + _T50_REQ_SIG + "\n" + ac.CONSENSUS_CLOSING
             + "\nuser: " + _T50_REQ_FILE)
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": noisy, "target_path": str(target),
                             "approved_plan": True})
    assert status == 200 and body["ok"] is True
    distilled = captured["transcript"]
    assert "Thanks!" not in distilled
    assert ac.CONSENSUS_OPENING not in distilled
    assert _T50_REQ_SIG in distilled and _T50_REQ_FILE in distilled
    artifact = target / ac.APPROVED_PLAN_FILE
    assert artifact.is_file()
    assert artifact.read_text(encoding="utf-8") == distilled


def test_compile_without_approved_flag_passes_transcript_verbatim(
        monkeypatch, base_url, tmp_path):
    captured = {}
    monkeypatch.setattr(ac, "compile_project_continuation",
                        _ok_continuation(captured))
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    transcript = "user: hello\nassistant: world"
    target = tmp_path / "plain"
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": transcript,
                             "target_path": str(target)})
    assert status == 200 and body["ok"] is True
    assert captured["transcript"] == transcript
    assert not (target / ".harness_approved_plan.md").exists()


# --- T50: .gitignore coverage -------------------------------------------------------


def test_approved_plan_artifact_is_gitignored():
    gitignore = (Path(__file__).resolve().parents[1] / ".gitignore")
    text = gitignore.read_text(encoding="utf-8")
    assert ".harness_approved_plan.md" in text
    assert ac.APPROVED_PLAN_FILE == ".harness_approved_plan.md"