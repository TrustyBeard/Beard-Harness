"""T80 red suite: Inline "Start Building Now" Chat CTA, Explicit-Approval
Auto-Build Trigger & Multi-Feature Batch Spec Framing
(ARCHITECTURE.md §30, HARNESS_ARCHITECTURE.md §39).

Two-Step TDD: committed red before the green phase lands. Sections:
A has_explicit_build_approval, B the ARCHITECT_SYSTEM_PROMPT end-append
(<spec> wrapper + honest handoff + multi-feature batch framing), C the
renderChat inline CTA bubble + localized catalog keys, D the server-side
auto_build flag on POST /api/architect/chat, E the sendChat auto-trigger
+ transient status note, F frozen regression pins + docs + manifest.
Hermetic per ARCHITECTURE.md §6.5/§7: scripted chat seams, loopback
probes, tmp_path targets, no real sleeps. The 8 frozen exact-body
chat-response pins and the frozen chatHistory/approvePlan/approveAndBuild
pins stay byte-green by design - auto_build is emitted only when True,
so their absence in red is a passing regression pin, not a gap.
Machine-fact-free fixtures (T45/T46 §15.4).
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

ROOT = Path(__file__).resolve().parent.parent

SPEC_REPLY = "<spec>\n## Overview\nBuild a habit tracker.\n</spec>"

APPROVE_PHRASES = (
    "just build it",
    "Just Build It",
    "build on your own",
    "build it on your own",
    "start building",
    "go ahead and build",
    "go ahead and build it now",
    "proceed with it",
    "ok, proceed with it - the plan looks great",
)

REJECT_TEXTS = (
    "",
    "   ",
    "should we go ahead?",
    "what would it take to build this?",
    "how does the builder work?",
    "I just built it yesterday",
    "tell me more about the app",
    "proceed",
)

PROMPT = ac.ARCHITECT_SYSTEM_PROMPT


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


def _html():
    return dashboard.index_html()


def _script():
    blocks = re.findall(r"<script>(.*?)</script>", _html(), re.DOTALL)
    assert len(blocks) == 1, "index_html must contain exactly one <script>"
    return blocks[0]


def _js_region(script, start_marker, end_marker):
    """The source slice between two function-definition markers."""
    i = script.index(start_marker)
    j = script.index(end_marker, i)
    return script[i:j]


def _scripted_reply(monkeypatch, reply_text):
    """Patch both chat seams (T30/T47 precedent) with a fixed reply."""
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    monkeypatch.setattr(
        dashboard, "_planner_chat_completion",
        lambda cfg, messages, role=None: reply_text)


def _seed_proj(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "ARCHITECTURE.md").write_text(
        "## 1. Overview\nSeed project.\n", encoding="utf-8")
    return proj# --- A: has_explicit_build_approval (architect_compiler, §30) -------------

def test_approval_module_exposes_detector():
    assert callable(getattr(ac, "has_explicit_build_approval", None))


def test_explicit_approval_phrases_true():
    for text in APPROVE_PHRASES:
        assert ac.has_explicit_build_approval(text) is True, text


def test_exploratory_or_vague_text_is_not_approval():
    for text in REJECT_TEXTS:
        assert ac.has_explicit_build_approval(text) is False, text


def test_approval_non_string_inputs_are_false():
    for bad in (None, 42, 3.5, [], {}, object(), b"just build it"):
        assert ac.has_explicit_build_approval(bad) is False


def test_approval_word_boundaries_and_case():
    assert ac.has_explicit_build_approval("I JUST BUILT IT YESTERDAY") is False
    assert ac.has_explicit_build_approval("just  build    it") is True
    assert ac.has_explicit_build_approval("rebuild it") is False


def test_approval_phrase_anywhere_in_longer_message():
    text = ("Great plan! I love the directory layout.\n"
            "just build it and let's go.\n")
    assert ac.has_explicit_build_approval(text) is True


def test_approval_detection_is_pure():
    first = ac.has_explicit_build_approval("go ahead and build")
    second = ac.has_explicit_build_approval("go ahead and build")
    assert first is second is True


# --- B: ARCHITECT_SYSTEM_PROMPT end-append (§30) --------------------------

def test_prompt_establishes_spec_wrapper_convention():
    assert "<spec>" in PROMPT and "</spec>" in PROMPT


def test_prompt_honest_handoff_rule():
    low = PROMPT.lower()
    assert "never claim" in low
    assert "start building now" in low
    assert "automatic handoff" in low
    assert "explicit go-ahead" in low


def test_prompt_multi_feature_batch_framing():
    low = PROMPT.lower()
    assert "depends_on" in low
    assert "queue runner" in low
    assert "batch" in low
    assert "unattended" in low
    assert "multiple independent feature" in low


def test_prompt_append_sits_after_the_ethics_paragraph():
    assert PROMPT.index("constructive next step.") < PROMPT.index("<spec>")
    low = PROMPT.lower()
    assert "one calm, non-preachy sentence" in low
    assert "local-only" in low


def test_prompt_frozen_ordering_pins_intact():
    assert PROMPT.index("clarifying") < PROMPT.index(ac.CONSENSUS_OPENING)
    assert (PROMPT.index(ac.CONSENSUS_OPENING)
            < PROMPT.index(ac.CONSENSUS_CLOSING))
    assert (PROMPT.index(ac.CONSENSUS_CLOSING)
            < PROMPT.index("BASE_ARCHITECTURE.md section 19"))


def test_prompt_frozen_discovery_and_fast_track_pins_intact():
    assert "Systems Architect" in PROMPT
    low = PROMPT.lower()
    assert "clarifying questions" in low
    assert "2-3" in PROMPT
    assert "never jump to a finished specification" in low
    assert "just build it" in low
    assert "go ahead" in low# --- C: renderChat inline CTA bubble (§30) --------------------------------

def test_render_chat_renders_cta_inside_spec_bubbles():
    region = _js_region(_script(), "function renderChat", "function clearChat")
    assert "inline-build-cta" in region
    assert 'onclick=\\"approvePlan()\\"' in region
    assert 'indexOf("<spec>")' in region
    assert 'uiText("inline_build_cta")' in region
    # user bubbles never carry the CTA
    assert 'm.role !== "user"' in region


def test_cta_label_is_localized_in_all_languages():
    for lang in ("en", "de", "es"):
        label = dashboard.I18N_CATALOG[lang].get("inline_build_cta", "")
        assert label.strip(), lang


def test_auto_build_notice_is_localized_in_all_languages():
    for lang in ("en", "de", "es"):
        note = dashboard.I18N_CATALOG[lang].get("auto_build_notice", "")
        assert note.strip(), lang


def test_cta_css_rule_present():
    html = _html()
    assert ".inline-build-cta" in html
    assert ".auto-build-note" in html


def test_render_chat_frozen_shape_intact():
    assert _script().count("chatHistory = []") == 2
    region = _js_region(_script(), "function renderChat", "function clearChat")
    assert "esc(m.content)" in region
    assert "msg-role" in region


def test_approve_plan_and_build_bodies_untouched():
    script = _script()
    approve = _js_region(script, "function approvePlan",
                         "async function approveAndBuild")
    assert "approvedPlanMessages = chatHistory.slice()" in approve
    assert 'setStudioMode("act")' in approve
    assert "approveAndBuild()" in approve
    build = _js_region(script, "async function approveAndBuild",
                       "function revisePlan")
    assert 'fetch("/api/architect/approve-plan"' in build
    assert 'getElementById("compile-target")' in build


def test_single_script_block_intact():
    html = _html()
    assert html.count("<script>") == 1
    assert html.count("</script>") == 1# --- D: server-side auto_build flag on POST /api/architect/chat (§30) -----

def test_auto_build_true_on_explicit_approval_with_spec(monkeypatch, base_url,
                                                        tmp_path):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}],
                             "target_path": str(_seed_proj(tmp_path))})
    assert status == 200
    assert body["reply"] == SPEC_REPLY
    assert body["auto_build"] is True


def test_auto_build_phrase_variants_trigger(monkeypatch, base_url, tmp_path):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    for phrase in ("Just Build It", "go ahead and build", "proceed with it",
                   "start building"):
        status, body = _request(
            "POST", base_url + "/api/architect/chat",
            {"messages": [{"role": "user", "content": phrase}],
             "target_path": str(_seed_proj(tmp_path))})
        assert status == 200 and body.get("auto_build") is True, phrase


def test_auto_build_absent_without_approval_phrase(monkeypatch, base_url,
                                                   tmp_path):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "should we go ahead?"}],
                             "target_path": str(_seed_proj(tmp_path))})
    assert status == 200
    # exact frozen body shape: the key is emitted only when True
    assert body == {"reply": SPEC_REPLY}


def test_auto_build_absent_without_target(monkeypatch, base_url):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}]})
    assert status == 200
    assert body == {"reply": SPEC_REPLY}


def test_auto_build_absent_with_empty_target(monkeypatch, base_url):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}],
                             "target_path": ""})
    assert status == 200
    assert body == {"reply": SPEC_REPLY}


def test_auto_build_absent_without_spec_marker(monkeypatch, base_url,
                                               tmp_path):
    _scripted_reply(monkeypatch, "A plain conversational reply, no spec.")
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}],
                             "target_path": str(_seed_proj(tmp_path))})
    assert status == 200
    assert body == {"reply": "A plain conversational reply, no spec."}


def test_auto_build_attaches_to_dict_reply_branch(monkeypatch, base_url,
                                                  tmp_path):
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    monkeypatch.setattr(
        dashboard, "_chat_send_with_role",
        lambda messages, role, target_path, cfg=None:
            {"reply": SPEC_REPLY, "role": "architect"})
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}],
                             "target_path": str(_seed_proj(tmp_path))})
    assert status == 200
    assert body["reply"] == SPEC_REPLY
    assert body["role"] == "architect"
    assert body["auto_build"] is True


def test_chat_route_validation_unchanged(base_url):
    status, _body = _request("POST", base_url + "/api/architect/chat", {})
    assert status == 400
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user"}]})
    assert status == 400


def test_auto_build_with_helper_role(monkeypatch, base_url, tmp_path):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    role = sorted(config.REQUIRED_ROLES)[0]
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "just build it"}],
                             "target_path": str(_seed_proj(tmp_path)),
                             "role": role})
    assert status == 200
    assert body.get("auto_build") is True# --- E: sendChat auto-trigger + transient status note (§30) ---------------

def test_send_chat_triggers_auto_build_on_server_flag():
    region = _js_region(_script(), "async function sendChat",
                        "function showAutoBuildNote")
    assert "data.auto_build === true" in region
    assert "approvePlan()" in region
    assert "showAutoBuildNote()" in region


def test_show_auto_build_note_defined_and_localized():
    script = _script()
    assert "function showAutoBuildNote" in script
    region = _js_region(script, "function showAutoBuildNote",
                        "async function publishBlueprints")
    assert 'getElementById("chat-messages")' in region
    assert "auto_build_notice" in region
    assert "uiText" in region


def test_frozen_sendchat_pins_intact():
    region = _js_region(_script(), "async function sendChat",
                        "async function publishBlueprints")
    assert region.count("chatHistory.push") >= 2
    assert "{messages: chatHistory}" in region
    assert "input.focus()" in region
    assert "input.disabled" not in region


def test_thinking_indicator_pins_intact():
    region = _js_region(_script(), "async function sendChat",
                        "async function publishBlueprints")
    assert 'getElementById("chat-thinking")' in region
    assert 'thinking.style.display = "block"' in region
    assert 'thinking.style.display = "none"' in region


def test_no_new_fetch_routes_added():
    script = _script()
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    found = 0
    for m in re.finditer(r"fetch\(\s*['\"](/api/[^'\"]*)['\"]", script):
        route = m.group(1).split("?", 1)[0]
        assert ('"%s"' % route) in src or ("'%s'" % route) in src, route
        found += 1
    assert found, "expected the page to fetch /api/... routes"


# --- F: frozen regression pins + docs + manifest (§30) --------------------

FROZEN_DOM_IDS = (
    "chat-messages", "chat-input", "chat-send", "chat-thinking", "chat-role",
    "compile-target", "compile-output", "studio-approval-banner",
    "studio-plan-card", "chat-confirm", "build-narration-banner",
    "lang-select",
)


def test_frozen_dom_ids_preserved():
    html = _html()
    for dom_id in FROZEN_DOM_IDS:
        assert ('id="%s"' % dom_id) in html, dom_id


def test_getelementbyid_targets_exist():
    script = _script()
    ids_used = set(re.findall(r"getElementById\(\s*['\"]([\w-]+)['\"]\s*\)",
                              script))
    assert ids_used
    ids_defined = set(re.findall(r"\bid=\"([\w-]+)\"", _html()))
    assert not (ids_used - ids_defined)


def test_onclick_handlers_defined():
    script = _script()
    handlers = set()
    for attr in re.findall(r"onclick=\"([^\"]*)\"", _html()):
        handlers.update(re.findall(r"(\w+)\s*\(", attr))
    assert handlers
    defined = set(re.findall(r"function\s+(\w+)\s*\(", script))
    assert not (handlers - defined)


def test_i18n_catalog_key_parity():
    en = dashboard.I18N_CATALOG["en"]
    for lang in ("de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        assert set(table) == set(en), lang


def test_architecture_doc_section_30():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 30. " in text
    assert "auto_build" in text
    assert "Start Building Now" in text
    assert "<spec>" in text


def test_architecture_section_one_rows_mention_t80():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    for prefix in ("| `architect_compiler.py`", "| `dashboard.py`"):
        row = [ln for ln in text.splitlines() if ln.startswith(prefix)]
        assert row and "T80" in row[0] and "§30" in row[0], prefix


def test_harness_doc_section_39():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 39. " in text
    assert "T80" in text


def test_manifest_t80_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"]
    matches = [t for t in tickets if t.get("id") == "T80"]
    assert len(matches) == 1
    t80 = matches[0]
    assert t80["depends_on"] == ["T79"]
    assert t80["status"] in ("pending", "done")
    assert t80["verify_cmd"].startswith(".venv/bin/python -m pytest ")
    assert t80["verify_cmd"].endswith(" -q")
    assert "tests/test_inline_autobuild_and_batch.py" in t80["verify_cmd"]
    for f in ("architect_compiler.py", "dashboard.py", "ARCHITECTURE.md",
              "HARNESS_ARCHITECTURE.md", "tasks.json",
              "tests/test_inline_autobuild_and_batch.py"):
        assert f in t80["scope_files"], f
    assert "ARCHITECTURE.md §30" in t80["spec_refs"]
    assert "HARNESS_ARCHITECTURE.md §39" in t80["spec_refs"]
    assert t80["notes"].strip()
    assert isinstance(t80["result"], str)