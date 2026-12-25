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
import os
import re
import threading
import urllib.error
import urllib.request

import pytest

import architect_compiler as ac
import boa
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


# --- T47: context-aware chat (ARCHITECTURE.md §8.1/§14.4) ------------------

_T47_ARCH_MARKER = "T47 marker doc ALPHA-7Q"
_T47_TASK_MARKER = "Seed ticket BETA-2R"
_T47_FN_MARKER = "unique_helper_t47"
_T47_CUSTOM_MARKER = "CUSTOM-RULE-GAMMA-9X"


def _seed_t47_project(root):
    """A tiny existing project for the chat-context tests (T47)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "ARCHITECTURE.md").write_text(
        "## 1. Overview\n" + _T47_ARCH_MARKER + ".\n", encoding="utf-8")
    (root / "tasks.json").write_text(json.dumps({
        "project_name": "t47-demo",
        "tickets": [
            {"id": "T1", "title": _T47_TASK_MARKER, "status": "done"},
        ],
    }), encoding="utf-8")
    (root / "core.py").write_text(
        "def %s():\n    return 7\n" % _T47_FN_MARKER, encoding="utf-8")
    (root / "CUSTOM_ARCHITECTURE.md").write_text(
        "Rule: " + _T47_CUSTOM_MARKER + ".\n", encoding="utf-8")
    return root


def _record_chat(monkeypatch):
    """Patch the chat seams and return the dict recording messages."""
    recorded = {}
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["messages"] = messages
        return "reply"

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


def test_chat_injects_target_workspace_context(monkeypatch, base_url, tmp_path):
    recorded = _record_chat(monkeypatch)
    proj = _seed_t47_project(tmp_path / "proj")
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200 and body == {"reply": "reply"}
    first = recorded["messages"][0]
    assert first["role"] == "system"
    content = first["content"]
    assert content.startswith(ac.ARCHITECT_SYSTEM_PROMPT)
    assert "workspace_context" in content
    assert _T47_ARCH_MARKER in content
    assert _T47_TASK_MARKER in content
    assert _T47_FN_MARKER in content
    assert _T47_CUSTOM_MARKER in content
    assert "Layered architecture rules" in content
    assert "<base_architecture_rules>" in content


def test_chat_tilde_target_path_expanded(monkeypatch, base_url, tmp_path):
    recorded = _record_chat(monkeypatch)
    proj = _seed_t47_project(tmp_path / "expanded")
    real_expanduser = os.path.expanduser

    def fake_expanduser(path):
        if isinstance(path, str) and path.startswith("~/t47-"):
            return str(proj)
        return real_expanduser(path)

    monkeypatch.setattr(os.path, "expanduser", fake_expanduser)
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": "~/t47-anywhere"})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert _T47_ARCH_MARKER in content


def test_chat_self_target_includes_harness_rules(monkeypatch, base_url,
                                                 tmp_path):
    recorded = _record_chat(monkeypatch)
    proj = _seed_t47_project(tmp_path / "selftarget")
    # T64 (§14.17): all three sentinels mark a self-target.
    for name in ("boa.py", "architect_compiler.py", "server_ctl.py"):
        (proj / name).write_text("", encoding="utf-8")
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": str(proj)})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert "<harness_architecture_rules>" in content


def test_chat_context_block_is_bounded(monkeypatch, base_url, tmp_path):
    recorded = _record_chat(monkeypatch)
    proj = _seed_t47_project(tmp_path / "huge")
    (proj / "ARCHITECTURE.md").write_text(
        "## 1. Overview\n" + ("X" * 50000), encoding="utf-8")
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": str(proj)})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert "workspace_context" in content
    limit = (len(ac.ARCHITECT_SYSTEM_PROMPT) + 2 + ac.STUDIO_CONTEXT_CLIP
             + len(boa.MIDDLE_SEPARATOR))
    assert len(content) <= limit


def test_chat_empty_target_path_keeps_prompt_untouched(monkeypatch, base_url):
    recorded = _record_chat(monkeypatch)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": ""})
    assert status == 200 and body == {"reply": "reply"}
    assert recorded["messages"][0]["content"] == ac.ARCHITECT_SYSTEM_PROMPT


def test_chat_missing_target_path_succeeds(monkeypatch, base_url, tmp_path):
    recorded = _record_chat(monkeypatch)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(tmp_path / "does-not-exist")})
    assert status == 200 and body == {"reply": "reply"}
    assert recorded["messages"][0]["content"] == ac.ARCHITECT_SYSTEM_PROMPT


# --- T55: adaptive scale tier & backend/database decision clause (BASE §9) ---

_T55_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _t55_read(name):
    with open(os.path.join(_T55_ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _t55_flat(text):
    return " ".join(text.lower().split())


def test_base_scale_tier_section_defines_three_tiers():
    base = _t55_read("BASE_ARCHITECTURE.md")
    assert "## 9. Scale tiers & backend selection" in base
    flat = _t55_flat(base)
    # Tier boundaries straight from the ticket spec.
    assert "<= 100 users" in flat
    assert "100 - 50,000 users" in flat
    assert "50,000+ users" in flat
    # Tier 1: embedded storage, single process, minimal dependencies.
    assert "sqlite or atomic json" in flat
    assert "single-process" in flat
    # Tier 2: relational storage, stateless workers, queues, auth.
    assert "postgresql" in flat and "migrations" in flat
    assert "stateless http workers" in flat
    assert "job queues" in flat
    assert "rate-limiting" in flat
    # Tier 3: horizontal scaling, pooling, caching, idempotency.
    assert "redis" in flat and "connection pooling" in flat
    assert "horizontal" in flat and "idempotent" in flat
    assert "partitioning" in flat
    # The human-facing scale statement defers to VISION.md.
    assert "vision.md" in flat


def test_base_scale_tier_keeps_scaffold_rule_and_rejects_overbuild():
    base = _t55_read("BASE_ARCHITECTURE.md")
    # Drift guard: T56's six-section scaffold rule stays intact (§8).
    assert "## 8. Six-Section Scaffold Rule" in base
    flat = _t55_flat(base)
    # Tier 1 explicitly rejects unnecessary distributed infrastructure.
    assert "reject unnecessary distributed infrastructure" in flat
    # Tier 3 readiness keywords for high write throughput.
    assert "high write throughput" in flat
    assert "read/write separation" in flat


def test_scale_tier_rubric_constant_defines_three_tiers():
    rubric = ac.SCALE_TIER_RUBRIC
    assert isinstance(rubric, str) and rubric.strip()
    for needle in ("Tier 1", "Tier 2", "Tier 3", "100", "50,000",
                   "SQLite", "PostgreSQL", "Redis", "idempotent",
                   "horizontal", "single-process", "job queues"):
        assert needle in rubric, needle
    low = _t55_flat(rubric)
    # Echo rule: an explicitly stated tier is never overridden.
    assert "explicitly" in low
    assert "never override" in low


def test_fresh_prompt_injects_scale_tier_rubric():
    prompt = ac.build_architecture_prompt(
        [{"role": "user", "content": "a tiny todo CLI"}])
    assert "<scale_tier_rubric>" in prompt
    assert "</scale_tier_rubric>" in prompt
    assert ac.SCALE_TIER_RUBRIC in prompt
    # Frozen T48/T56 pins survive the injection.
    assert "exactly these six level-2 sections" in prompt
    for name in ac.STAGE1_SECTIONS:
        assert name in prompt


def test_extending_prompt_injects_scale_tier_rubric():
    ctx = {"architecture_md": "## Old\n\nold body\n"}
    prompt = ac.build_architecture_prompt("idea", existing_context=ctx)
    assert "<scale_tier_rubric>" in prompt
    assert ac.SCALE_TIER_RUBRIC in prompt
    # Frozen T48/T56 pins survive on the extending branch too.
    assert "at least these six level-2 sections" in prompt
    assert "exactly these six level-2 sections" not in prompt
    assert "VERBATIM" in prompt  # T56 heading reminder intact


def test_scale_rubric_injection_is_deterministic_and_layer_safe():
    layers = {"base": "BASE-CANARY-T55", "harness": None, "custom": None}
    prompt = ac.build_architecture_prompt("idea", layers=layers)
    assert prompt == ac.build_architecture_prompt("idea", layers=layers)
    assert "<base_architecture_rules>" in prompt
    assert "BASE-CANARY-T55" in prompt
    assert "<scale_tier_rubric>" in prompt


def test_system_prompt_asks_scale_question_early_in_discovery():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "scale" in low
    assert "concurrency" in low
    assert "how many" in low
    # Early in discovery: the scale clause precedes the consensus
    # framing lines and the T34 "clarifying" ordering pin holds.
    assert prompt.index("scale") < prompt.index(ac.CONSENSUS_OPENING)
    assert prompt.index("concurrency") < prompt.index(ac.CONSENSUS_OPENING)
    assert prompt.index("clarifying") < prompt.index(ac.CONSENSUS_OPENING)
    assert "2-3" in prompt  # T34 discovery shape untouched


def test_system_prompt_records_tier_and_backend_rationale():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "vision.md" in low
    assert "target users & scale tier" in low
    assert "overview" in low
    assert "directory layout" in low
    assert "backend" in low and "database" in low


def test_system_prompt_confirms_scale_before_locking_the_plan():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "scale" in low and "concurrency" in low
    # The scale clause sits inside discovery - before the handoff gate.
    assert low.index("scale") < low.index("ready to lock the plan")
    # T30 framing verbatim + T34 discovery pins untouched.
    assert ac.CONSENSUS_OPENING in prompt and ac.CONSENSUS_CLOSING in prompt
    assert "clarifying questions" in low
    assert "never jump to a finished specification" in low


def test_t55_manifest_entry_present_and_well_formed():
    manifest = json.loads(_t55_read("tasks.json"))
    tickets = manifest["tickets"]
    matches = [t for t in tickets if t.get("id") == "T55"]
    assert len(matches) == 1
    entry = matches[0]
    assert entry["status"] in ("pending", "done")
    assert "T53" in entry["depends_on"]
    assert isinstance(entry["scope_files"], list) and entry["scope_files"]
    assert all(isinstance(p, str) and p for p in entry["scope_files"])
    verify = entry["verify_cmd"]
    assert verify.startswith(".venv/bin/python")
    assert verify.endswith("-q")
    assert "tests/" in verify