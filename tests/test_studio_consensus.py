"""Two-step TDD suite for ticket T30 (ARCHITECTURE.md section 13.1).

Committed red up front; stays red until the Architect Studio consensus
prompt handoff lands: the verbatim framing lines inside
ARCHITECT_SYSTEM_PROMPT, the plain-language-first brainstorming contract,
and the chat cue that points at Build Project Files once the architect
has written up the plan. Static marker checks over the rendered HTML plus
loopback probes only - no server sleeps, no network (section 6.5). The
frozen marker suites are untouched; the system prompt keeps its frozen
"Systems Architect" role phrase (tests/test_architect_compiler.py).
"""
import copy
import json
import re
import threading
import urllib.error
import urllib.request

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


# --- T30: consensus framing constants + system prompt ---------------------

def test_consensus_framing_constants_verbatim():
    assert ac.CONSENSUS_OPENING == (
        "Here's the prompt that we're going to use at this time. "
        "Don't worry if it looks a bit technical, I can break it down "
        "for you if you like.")
    assert ac.CONSENSUS_CLOSING == (
        "Would you like a step by step breakdown and explanation of what "
        "this is going to do or would you like to use it as-is?")


def test_system_prompt_embeds_framing_and_consensus_flow():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert isinstance(prompt, str) and prompt.strip()
    assert "Systems Architect" in prompt  # frozen role phrase
    assert ac.CONSENSUS_OPENING in prompt
    assert ac.CONSENSUS_CLOSING in prompt
    low = prompt.lower()
    assert "plain" in low and "non-technical" in low
    assert "breakdown" in low or "break it down" in low
    assert "as-is" in low
    assert "ARCHITECTURE" in prompt


def test_chat_seam_prepends_consensus_system_prompt(monkeypatch):
    recorded = {}
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["messages"] = messages
        return "reply"

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    out = dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert out == "reply"
    first = recorded["messages"][0]
    assert first["role"] == "system"
    assert first["content"] == ac.ARCHITECT_SYSTEM_PROMPT
    assert ac.CONSENSUS_OPENING in first["content"]


# --- T30: the agreed transcript flows verbatim into Stage 1 ---------------

def test_compile_passes_consensus_transcript_verbatim(monkeypatch, base_url,
                                                      tmp_path):
    captured = {}

    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None):
        captured["transcript"] = transcript
        captured["target"] = str(target_path)
        return {"ok": True, "mode": "in_place", "target": "/x", "source": "/x",
                "branch": None, "backup_dir": None, "backed_up": [],
                "written": ["ARCHITECTURE.md"], "errors": [], "merged": False}

    monkeypatch.setattr(ac, "compile_project_continuation", fake_continuation)
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    transcript = ("user: I want a tiny CLI tool.\n"
                  "assistant: " + ac.CONSENSUS_OPENING + "\n"
                  "<structured prompt>\n" + ac.CONSENSUS_CLOSING)
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": transcript,
                             "target_path": str(tmp_path / "proj")})
    assert status == 200 and body["ok"] is True
    assert ac.CONSENSUS_OPENING in captured["transcript"]
    assert ac.CONSENSUS_CLOSING in captured["transcript"]

# --- T30: Studio consensus cue --------------------------------------------

def test_consensus_notice_present_and_hidden_by_default():
    html = dashboard.index_html()
    assert 'id="consensus-notice"' in html
    match = re.search(r'<div id="consensus-notice"[^>]*>', html)
    assert match and "display:none" in match.group(0)
    assert "Build Project Files to build it" in html
    assert "plain-language breakdown" in html


def test_js_consensus_detection_wired():
    script = _script()
    assert 'var CONSENSUS_OPENING = "' in script
    assert ac.CONSENSUS_OPENING in script  # drift guard: JS == Python
    assert "function updateConsensusNotice(" in script
    assert re.search(
        r"function renderChat\(\)\s*\{\s*updateConsensusNotice\(\);", script)


def test_new_consensus_ui_keeps_jargon_out():
    low = dashboard.index_html().lower()
    for banned in ("workspace path", "compile project", "target workspace"):
        assert banned not in low


# --- T34: multi-turn discovery contract (ARCHITECTURE.md section 14.2) -------

def test_system_prompt_requires_multiturn_discovery():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "clarifying questions" in low
    assert "2-3" in prompt
    assert "each turn" in low
    assert "who uses it" in low
    assert "inputs and outputs" in low
    assert "constraints" in low
    assert "never jump to a finished specification" in low


def test_system_prompt_gates_handoff_on_ready_signal():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    # Discovery instructions must precede the handoff framing.
    assert prompt.index("clarifying") < prompt.index(ac.CONSENSUS_OPENING)
    # The handoff unlocks only on clear requirements or a ready signal.
    assert "ready" in low
    assert prompt.index(ac.CONSENSUS_OPENING) < prompt.index(ac.CONSENSUS_CLOSING)