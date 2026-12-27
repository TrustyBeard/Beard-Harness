"""T86 red suite: Tightened Go-Ahead Detection - Quoted & Meta-Descriptive
False-Positive Guard in has_explicit_build_approval (ARCHITECTURE.md §36,
HARNESS_ARCHITECTURE.md §45).

Two-Step TDD: committed red before the green phase lands. Sections:
A quoted-mention false positives (the trigger phrase discussed, not
commanded), B meta-descriptive framings (triggerable by / when I say /
when the user says / if I say / phrases like / button for), C the
genuine direct go-aheads that must stay True (frozen T80 semantics),
D the dashboard propagation (_chat_batch_prompts_flag + the
POST /api/architect/chat auto_build route ride the compiler seam) +
purity/docs/manifest regression pins. Hermetic per ARCHITECTURE.md
§6.5/§7: scripted chat seams, loopback probes, tmp_path targets, no
real sleeps. The frozen exact-body {"reply": ...} pins stay byte-green
by design - auto_build / batch_prompts are emitted only when True.
Machine-fact-free fixtures (T45/T46 §15.4).
"""
import copy
import json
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

GENUINE_GO_AHEADS = (
    "Just build it!",
    "Build on your own",
    "Start building now",
    "Go ahead and build it",
    "Proceed with it as-is",
    "just build it",
    "build it on your own",
    "ok, proceed with it - the plan looks great",
)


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


def _scripted_reply(monkeypatch, reply_text):
    """Patch both chat seams (T30/T47 precedent) with a fixed reply."""
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    monkeypatch.setattr(
        dashboard, "_planner_chat_completion",
        lambda cfg, messages, role=None: reply_text)


def _seed_proj(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "ARCHITECTURE.md").write_text(
        "## 1. Overview\nSeed project.\n", encoding="utf-8")
    return proj


def _seed_prompts_proj(tmp_path):
    """Project folder carrying one prompts/ file (T85 scanner input)."""
    proj = _seed_proj(tmp_path)
    prompts = proj / "prompts"
    prompts.mkdir(parents=True, exist_ok=True)
    (prompts / "feature-one.txt").write_text(
        "Build the first feature.", encoding="utf-8")
    return proj# --- A: quoted-mention false positives (architect_compiler, §36) --------

def test_double_quoted_mention_is_not_approval():
    assert ac.has_explicit_build_approval(
        "The batch queue is triggerable automatically by \"just build it\" "
        "phrases."
    ) is False


def test_single_quoted_mention_is_not_approval():
    assert ac.has_explicit_build_approval(
        "'start building' begins the run once the plan is approved."
    ) is False


def test_both_quote_styles_without_bare_approval_are_false():
    text = ("Spec note: the CTA can say \"go ahead and build\" or "
            "'proceed with it' when the queue runs.")
    assert ac.has_explicit_build_approval(text) is False


def test_quoted_mention_with_bare_final_sentence_is_true():
    text = ("## Plan\nDiscuss the \"start building\" wording below.\n\n"
            "Just build it!")
    assert ac.has_explicit_build_approval(text) is True# --- B: meta-descriptive framings are not approval (§36) -------------------

def test_when_the_user_says_framing_is_not_approval():
    assert ac.has_explicit_build_approval(
        "when the user says just build it, queue the batch") is False


def test_when_i_say_framing_is_not_approval():
    assert ac.has_explicit_build_approval(
        "when I say start building, the CTA fires") is False


def test_if_i_say_framing_is_not_approval():
    assert ac.has_explicit_build_approval(
        "if I say proceed with it, nothing else happens") is False


def test_phrases_like_framing_is_not_approval():
    assert ac.has_explicit_build_approval(
        "phrases like start building now arm the trigger") is False


def test_button_for_framing_is_not_approval():
    assert ac.has_explicit_build_approval(
        "add a button for go ahead and build in the spec pane") is False


def test_triggerable_by_framing_with_quotes_is_not_approval():
    assert ac.has_explicit_build_approval(
        "The queue is triggerable by \"just build it\" in the prompt text."
    ) is False


def test_meta_mention_then_genuine_approval_is_true():
    text = ("Design note: the panel shows a button for start building.\n\n"
            "Go ahead and build it - the plan looks great.")
    assert ac.has_explicit_build_approval(text) is True# --- C: genuine direct go-aheads stay True (frozen T80 semantics) ----------

def test_genuine_go_aheads_stay_true():
    for text in GENUINE_GO_AHEADS:
        assert ac.has_explicit_build_approval(text) is True, text


def test_multiline_spec_ending_in_standalone_approval_is_true():
    text = ("## Spec\nThe builder queues batches. The UI mentions \"start "
            "building\" and 'go ahead and build' as trigger phrases.\n\n"
            "Just build it!")
    assert ac.has_explicit_build_approval(text) is True


def test_apostrophes_do_not_eat_the_approval():
    text = "let's go, don't stall around - just build it"
    assert ac.has_explicit_build_approval(text) is True


def test_frozen_whitespace_tolerance_stays_true():
    assert ac.has_explicit_build_approval("just  build    it") is True


def test_non_string_and_blank_inputs_stay_false():
    for bad in (None, 42, 3.5, [], {}, object(), b"just build it", "",
                "   "):
        assert ac.has_explicit_build_approval(bad) is False# --- D: dashboard propagation + purity/docs/manifest pins (§36) ------------

def test_approval_detection_stays_pure():
    first = ac.has_explicit_build_approval("go ahead and build")
    second = ac.has_explicit_build_approval("go ahead and build")
    assert first is second is True


def test_batch_prompts_flag_rejects_quoted_mention(tmp_path):
    target = _seed_prompts_proj(tmp_path)
    messages = [{"role": "user",
                 "content": "The queue is triggerable by \"just build it\"."}]
    assert dashboard._chat_batch_prompts_flag(messages, str(target)) is False


def test_batch_prompts_flag_accepts_genuine_go_ahead(tmp_path):
    target = _seed_prompts_proj(tmp_path)
    messages = [{"role": "user", "content": "just build it"}]
    assert dashboard._chat_batch_prompts_flag(messages, str(target)) is True


def test_auto_build_route_ignores_quoted_mention(monkeypatch, base_url,
                                                 tmp_path):
    _scripted_reply(monkeypatch, SPEC_REPLY)
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user",
                                           "content": "The spec is "
                                           "triggerable by \"just build "
                                           "it\"."}],
                             "target_path": str(_seed_proj(tmp_path))})
    assert status == 200
    # frozen exact-body shape: auto_build is emitted only when True
    assert body == {"reply": SPEC_REPLY}


def test_architecture_doc_section_36():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 36. " in text
    assert "has_explicit_build_approval" in text
    assert "triggerable by" in text
    assert "button for" in text


def test_harness_doc_section_45():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 45. " in text
    assert "T86" in text


def test_architecture_section_one_row_mentions_t86():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    row = [ln for ln in text.splitlines()
           if ln.startswith("| `architect_compiler.py`")][0]
    assert "T86" in row and "§36" in row


def test_manifest_t86_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"]
    matches = [t for t in tickets if t.get("id") == "T86"]
    assert len(matches) == 1
    t86 = matches[0]
    assert t86["depends_on"] == ["T85"]
    assert t86["status"] in ("pending", "done")
    assert t86["verify_cmd"] == (".venv/bin/python -m pytest "
                                 "tests/test_tighten_autobuild_trigger.py -q")
    for f in ("architect_compiler.py", "ARCHITECTURE.md",
              "HARNESS_ARCHITECTURE.md", "tasks.json",
              "tests/test_tighten_autobuild_trigger.py"):
        assert f in t86["scope_files"], f
    assert "ARCHITECTURE.md §36" in t86["spec_refs"]
    assert "HARNESS_ARCHITECTURE.md §45" in t86["spec_refs"]
    assert t86["notes"].strip()
    assert isinstance(t86["result"], str)