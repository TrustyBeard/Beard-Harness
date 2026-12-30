"""Two-step TDD suite for ticket T57 (ARCHITECTURE.md §14.12).

Committed red up front; stays red until Architect Studio continuation
reliability lands: targeted '## ' section amendments merged into an
existing ARCHITECTURE.md (merge_architecture_amendments), unfenced
Stage-1 tolerance (extract_architecture_md), a compact
distill_approved_plan (no 15k-char reconnaissance chatter bloating
Stage 1), and live stage-progress + recovery guidance in
compileProject(). Frozen pins are asserted, never relaxed:
extract_markdown_document's (None, False) prose contract, the T48/T56
prompt substrings, the T50 distill shapes, the _js_fn-captured
compileProject body substrings, and the two-occurrence
"chatHistory = []" count. Hermetic per §6.5: fake chat/run seams,
tmp_path, real-git continuation fixtures in tmp, loopback probes only.
"""
import copy
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard

_COLLECT_CFG = {"verify": {"sanity_collect_cmd":
                           sys.executable + " -m pytest --collect-only -q"}}

_CORE = (
    "# Demo\n\n"
    "## 1. Overview\nA demo project.\n\n"
    "## 2. Directory Layout\ncore.py, cli.py\n\n"
    "## 3. Data & Schema Contracts\nNone.\n\n"
    "## 4. Module Boundaries & Exact Function Signatures\n"
    "def func_a() -> int: ...\n\n"
    "## 5. Error Handling & Invariants\nRaise ValueError.\n\n"
    "## 6. Testability Rules\ntmp_path only, no sleeps.\n"
)
_LEGACY_MARKER = "LEGACY-T57-SECTION"


class FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0)


def fake_run(rc=0, out="ok"):
    def run(cmd, cwd, timeout=180):
        return rc, out
    return run


def _manifest():
    return {
        "project_name": "demo",
        "tickets": [{
            "id": "T1", "title": "core module", "depends_on": [],
            "scope_files": ["core.py", "tests/test_core.py"],
            "spec_refs": [], "notes": "core.func_a",
            "verify_cmd": ".venv/bin/python -m pytest tests/test_core.py -q",
        }],
    }


def _stage2_reply():
    return "```json\n" + json.dumps(_manifest()) + "```"


def _stage3_reply():
    return ('<file path="tests/test_core.py">\n'
            "def test_core_passes():\n    assert True\n</file>")


def _six_bare():
    """Complete six-section document with bare headings, no fences."""
    return ("# Demo\n\n"
            "## Overview\nA demo project.\n\n"
            "## Directory Layout\ncore.py, cli.py\n\n"
            "## Data & Schema Contracts\nNone.\n\n"
            "## Module Boundaries & Exact Function Signatures\n"
            "def func_a() -> int: ...\n\n"
            "## Error Handling & Invariants\nRaise ValueError.\n\n"
            "## Testability Rules\ntmp_path only, no sleeps.\n")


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
    match = re.search(r"function %s\(\)\s*\{(.*?)\n\}" % name,
                      _script(), re.DOTALL)
    assert match, "function %s not found in the script block" % name
    return match.group(1)


def _ok_continuation(captured):
    def fake(cfg, transcript, target_path, chat, run_cmd=None,
             custom_rules=None):
        captured["transcript"] = transcript
        return {"ok": True, "mode": "worktree", "target": "/x",
                "source": "/x", "branch": None, "backup_dir": None,
                "backed_up": [], "written": ["ARCHITECTURE.md"],
                "errors": [], "merged": False}
    return fake


# --- A. merge_architecture_amendments (T57, ARCHITECTURE.md §14.12) ----------

def test_merge_appends_new_section_and_preserves_core():
    existing = _CORE + "\n## " + _LEGACY_MARKER + "\nOld rules.\n"
    merged = ac.merge_architecture_amendments(
        existing, "## 7. Scale Tiers\n\nTier 1 local only.\n")
    for name in ("Overview", "Directory Layout", "Data & Schema Contracts",
                 "Module Boundaries & Exact Function Signatures",
                 "Error Handling & Invariants", "Testability Rules"):
        assert name in merged
    assert _LEGACY_MARKER in merged
    assert "Scale Tiers" in merged and "Tier 1 local only." in merged
    assert ac.validate_architecture_md(merged) == []


def test_merge_updates_existing_section_in_place():
    merged = ac.merge_architecture_amendments(
        _CORE, "## Overview\n\nUpdated overview text.\n")
    assert "Updated overview text." in merged
    assert "A demo project." not in merged
    assert merged.count("Overview") == 1  # replaced in place, not appended
    assert ac.validate_architecture_md(merged) == []


def test_merge_normalization_keeps_decimal_numbers():
    existing = _CORE + "\n## 14.12 Continuation Reliability\nold notes.\n"
    merged = ac.merge_architecture_amendments(
        existing, "## 14.12 Continuation Reliability\nnew notes.\n")
    assert "new notes." in merged and "old notes." not in merged
    assert ac.validate_architecture_md(merged) == []
    # '## 12. X' normalizes to a DIFFERENT key than '## 14.12 X': the
    # numeric-prefix strip requires whitespace after the delimiter.
    merged2 = ac.merge_architecture_amendments(
        existing, "## 12. Continuation Reliability\nalt notes.\n")
    assert "alt notes." in merged2 and "old notes." in merged2
    assert ac.validate_architecture_md(merged2) == []


def test_merge_preserves_preamble_and_order():
    existing = _CORE + "\n## " + _LEGACY_MARKER + "\nOld rules.\n"
    merged = ac.merge_architecture_amendments(
        existing, "## 7. Scale Tiers\n\nTier 1 local only.\n")
    assert merged.startswith("# Demo")
    assert merged.index("## 1. Overview") < merged.index("## 6. Testability Rules")
    assert merged.index("## 6. Testability Rules") < merged.index("Scale Tiers")


def test_merge_empty_inputs_fall_back_to_full_replacement():
    amendment = "## 7. Scale Tiers\n\nTier 1 local only.\n"
    assert ac.merge_architecture_amendments("", amendment) == amendment
    assert ac.merge_architecture_amendments("   \n ", amendment) == amendment
    assert ac.merge_architecture_amendments(_CORE, "") == _CORE
    legacy = "old arch\n"
    assert ac.merge_architecture_amendments(legacy, amendment) == amendment
    dropped = _CORE.replace(
        "## 6. Testability Rules\ntmp_path only, no sleeps.\n", "")
    assert ac.merge_architecture_amendments(dropped, amendment) == amendment


def test_merge_is_idempotent():
    amendment = "## 7. Scale Tiers\n\nTier 1 local only.\n"
    once = ac.merge_architecture_amendments(_CORE, amendment)
    twice = ac.merge_architecture_amendments(once, amendment)
    assert twice.count("Scale Tiers") == 1
    assert "Tier 1 local only." in twice
    assert ac.validate_architecture_md(twice) == []


# --- B. extract_architecture_md: unfenced tolerance (T57) ---------------------

def test_extract_fenced_reply_matches_frozen_extractor():
    raw = "```markdown\n" + _six_bare() + "```"
    doc, truncated = ac.extract_architecture_md(raw)
    frozen_doc, frozen_truncated = ac.extract_markdown_document(raw)
    assert (doc, truncated) == (frozen_doc, frozen_truncated)
    assert truncated is False
    assert ac.validate_architecture_md(doc) == []


def test_extract_unfenced_full_document_never_fails():
    doc, truncated = ac.extract_architecture_md(_six_bare())
    assert truncated is False
    assert doc is not None
    assert ac.validate_architecture_md(doc) == []


def test_extract_unfenced_amendment_sections_pass_through():
    raw = "## 7. Scale Tiers\n\nTier 1 local only.\n"
    doc, truncated = ac.extract_architecture_md(raw)
    assert doc == raw and truncated is False


def test_extract_prose_and_bad_inputs_degrade_to_none():
    assert ac.extract_architecture_md("just prose, no fence") == (None, False)
    assert ac.extract_architecture_md(None) == (None, False)
    assert ac.extract_architecture_md("") == (None, False)
    # Frozen T48 contract: the underlying extractor is untouched.
    assert ac.extract_markdown_document("just prose, no fence") == (None, False)


# --- C. compile_project Stage-1 amendment flow (T57) --------------------------

def test_compile_merges_unfenced_amendment_with_existing_context(tmp_path):
    target = tmp_path / "w"
    existing = _CORE + "\n## " + _LEGACY_MARKER + "\nOld rules.\n"
    chat = FakeChat(["## 7. Scale Tiers\n\nTier 1 local only.\n",
                     _stage2_reply(), _stage3_reply()])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), chat, fake_run(),
        existing_context={"architecture_md": existing})
    assert ok, errors
    doc = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert ac.validate_architecture_md(doc) == []
    assert _LEGACY_MARKER in doc and "Scale Tiers" in doc
    assert "Tier 1 local only." in doc
    assert manifest["project_name"] == "demo"
    assert set(written) >= {"ARCHITECTURE.md", "tasks.json",
                            "tests/test_core.py"}


def test_compile_accepts_unfenced_complete_document(tmp_path):
    target = tmp_path / "w"
    chat = FakeChat([_six_bare(), _stage2_reply(), _stage3_reply()])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), chat, fake_run(),
        existing_context={"architecture_md": "old arch\n"})
    assert ok, errors
    doc = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert ac.validate_architecture_md(doc) == []


def test_compile_content_errors_never_trigger_merge(tmp_path):
    target = tmp_path / "w"
    empty_sec = ("```markdown\n"
                 "# Demo\n\n"
                 "## Overview\n\n"
                 "## Directory Layout\nx\n\n"
                 "## Data & Schema Contracts\nNone.\n\n"
                 "## Module Boundaries & Exact Function Signatures\n"
                 "def f(): ...\n\n"
                 "## Error Handling & Invariants\nRaise.\n\n"
                 "## Testability Rules\ntmp_path.\n"
                 "```")
    chat = FakeChat([empty_sec])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), chat, fake_run(),
        existing_context={"architecture_md": _CORE})
    assert ok is False and manifest is None and written == []
    joined = " ".join(errors)
    assert errors[0].startswith("stage 1")
    assert "empty section" in joined  # content issue: the merge never fires
    assert not (target / "ARCHITECTURE.md").exists()


def test_compile_prose_reply_fails_with_guidance(tmp_path):
    target = tmp_path / "w"
    chat = FakeChat(["just prose, no fence", _stage2_reply(),
                     _stage3_reply()])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), chat, fake_run(),
        existing_context={"architecture_md": _CORE})
    assert ok is False and manifest is None and written == []
    assert errors[0].startswith("stage 1")
    assert "section headings" in " ".join(errors)
    assert not (target / "ARCHITECTURE.md").exists()


def test_compile_t56_heading_retry_regression(tmp_path):
    target = tmp_path / "w"
    partial = ("```markdown\n" + _six_bare().replace(
        "## Testability Rules\ntmp_path only, no sleeps.\n", "") + "```")
    chat = FakeChat([partial, "```markdown\n" + _six_bare() + "```",
                     _stage2_reply(), _stage3_reply()])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), chat, fake_run())
    assert ok, errors
    doc = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert ac.validate_architecture_md(doc) == []
    assert "REPAIR NOTE" in chat.prompts[1]


def test_extending_prompt_offers_targeted_amendments():
    prompt = ac.build_architecture_prompt(
        "idea", existing_context={"architecture_md": "# Old\n\n## Old\nx\n"})
    low = prompt.lower()
    assert "amendment" in low
    # Frozen T48/T56/T57 pins untouched.
    assert "at least these six level-2 sections" in prompt
    assert "exactly these six level-2 sections" not in prompt
    assert "# Old" in prompt
    assert "VERBATIM" in prompt


def test_continuation_amendment_end_to_end_in_worktree(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target = tmp_path / "proj"
    target.mkdir()
    legacy = _CORE + "\n## " + _LEGACY_MARKER + "\nOld rules.\n"
    (target / "ARCHITECTURE.md").write_text(legacy, encoding="utf-8")
    (target / "BASE_ARCHITECTURE.md").write_text("BASE-M\n", encoding="utf-8")
    (target / "HARNESS_ARCHITECTURE.md").write_text("HARNESS-M\n",
                                                    encoding="utf-8")
    (target / ".gitignore").write_text(
        ".harness_backups/\n.worktrees/\n.pytest_cache/\n__pycache__/\n",
        encoding="utf-8")
    chat = FakeChat(["## 7. Scale Tiers\n\nTier 1 local only.\n",
                     _stage2_reply(), _stage3_reply()])
    out = ac.compile_project_continuation(_COLLECT_CFG, "idea",
                                          str(target), chat)
    assert out["ok"], out
    assert out["mode"] == "worktree" and out["merged"] is True
    merged_doc = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert ac.validate_architecture_md(merged_doc) == []
    assert _LEGACY_MARKER in merged_doc and "Scale Tiers" in merged_doc
    assert "## 6. Testability Rules" in merged_doc


# --- D. distill_approved_plan compaction (T57) --------------------------------

def _chatter_conversation():
    conv = [{"role": "user", "content": "I want a CLI greeting tool"},
            {"role": "user", "content": "Thanks!"}]
    for i in range(60):
        conv.append({"role": "assistant",
                     "content": ("- chatter requirement line %d about "
                                 "core.py with integration value %d and a "
                                 "descriptive tail of moderate length %d"
                                 % (i, i, i))})
    conv.append({"role": "assistant", "content": "core.py " * 60})
    conv.append({"role": "assistant",
                 "content": ("Sure! " + ac.CONSENSUS_OPENING + "\n"
                             "def greet(name: str) -> str\n"
                             + ac.CONSENSUS_CLOSING)})
    return conv


def test_distill_caps_chatter_and_keeps_the_crisp_spec():
    conv = _chatter_conversation()
    out = ac.distill_approved_plan(conv)
    assert out and isinstance(out, str)
    assert "## Goal" in out and "## Requirements" in out
    assert "## Agreed Specification" in out
    assert "def greet(name: str) -> str" in out  # consensus verbatim
    assert ac.CONSENSUS_OPENING not in out
    assert "- chatter requirement line 0 " in out
    assert "- chatter requirement line 39 " in out
    assert "- chatter requirement line 40 " not in out  # 40-line cap
    assert all(len(line) <= 400 for line in out.split("\n"))  # 400-char cap
    assert len(out) < 5000  # compact, not a transcript dump
    assert len("".join(c["content"] for c in conv)) > 6500


def test_distill_small_conversation_shape_is_unchanged():
    conv = [
        {"role": "user", "content": "I want a tiny CLI greeting tool"},
        {"role": "assistant",
         "content": "Great idea! - The CLI must accept a --name argument"},
        {"role": "user", "content": "Thanks!"},
        {"role": "user", "content": "tests/test_greet.py holds the red suite"},
        {"role": "assistant", "content": "def greet(name: str) -> str"},
        {"role": "assistant",
         "content": ("Sure! " + ac.CONSENSUS_OPENING + "\n"
                     + ac.CONSENSUS_CLOSING)},
        {"role": "assistant", "content": "Never write outside the folder"},
    ]
    out = ac.distill_approved_plan(conv)
    assert "## Goal" in out and "## Requirements" in out
    assert "Thanks!" not in out
    assert "tests/test_greet.py holds the red suite" in out
    assert "def greet(name: str) -> str" in out
    assert "Never write outside the folder" in out


def test_distill_strips_inspection_protocol_artifacts():
    conv = [
        {"role": "user", "content": "I want a CLI"},
        {"role": "assistant",
         "content": "<read_request>core.py</read_request>"},
        {"role": "assistant",
         "content": "read_workspace_slice scanned core.py (120 lines)"},
        {"role": "assistant",
         "content": "<file_inspection_tools> checked core.py 3 rounds"},
        {"role": "assistant", "content": "def build() -> str"},
    ]
    out = ac.distill_approved_plan(conv)
    assert "<read_request>" not in out
    assert "read_workspace_slice" not in out
    assert "file_inspection_tools" not in out
    assert "def build() -> str" in out


def test_distill_input_shape_guards_unchanged():
    assert ac.distill_approved_plan(None) == ""
    assert ac.distill_approved_plan("") == ""
    assert ac.distill_approved_plan([{"role": "user", "content": 42}]) == ""


# --- E. Studio stage progress + compact handoff (T57) -------------------------

def test_compileproject_js_renders_stage_progress_and_recovery():
    body = _js_fn("compileProject")
    for marker in ("Stage 1 - Architecture", "Stage 2 - Task Plan",
                   "Stage 3 - Red Tests", "isolated worktree",
                   "[ OK ]", "[ ... ]", "Recovery:"):
        assert marker in body, marker
    assert '"stage 1"' in body and '"stage 2"' in body and '"stage 3"' in body
    assert "stage [123]" in body
    # Frozen T50 pins inside the same body.
    assert "chatHistory.map" in body
    assert 'm.role + ": " + m.content' in body
    assert "approvedPlanMessages.map" in body
    assert 'studioMode === "plan"' in body


def test_compileproject_frozen_transcript_shape_survives():
    script = _script()
    assert script.count("chatHistory = []") == 2
    body = _js_fn("compileProject")
    assert '.join("\\n")' in body
    assert "approvedPlanMessages.length" in body


def test_compile_endpoint_distills_chatter_compactly(monkeypatch, base_url,
                                                     tmp_path):
    captured = {}
    monkeypatch.setattr(ac, "compile_project_continuation",
                        _ok_continuation(captured))
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    noisy = ("user: I want a CLI greeting tool\n"
             "user: Thanks!\n"
             "assistant: " + ac.CONSENSUS_OPENING + "\n"
             "def greet(name: str) -> str\n" + ac.CONSENSUS_CLOSING)
    for i in range(60):
        noisy += ("\nassistant: - chatter requirement line %d about core.py"
                  " with integration value %d and a descriptive tail of"
                  " moderate length %d" % (i, i, i))
    target = tmp_path / "proj"
    status, body = _request("POST", base_url + "/api/architect/compile",
                            {"transcript": noisy, "target_path": str(target),
                             "approved_plan": True})
    assert status == 200 and body["ok"] is True
    distilled = captured["transcript"]
    assert len(noisy) > 6500
    assert len(distilled) < 6000  # compact, not a transcript dump
    assert "Thanks!" not in distilled
    assert ac.CONSENSUS_OPENING not in distilled
    assert "def greet(name: str) -> str" in distilled
    assert "- chatter requirement line 39 " in distilled
    assert "- chatter requirement line 40 " not in distilled
    artifact = target / ac.APPROVED_PLAN_FILE
    assert artifact.is_file()
    assert artifact.read_text(encoding="utf-8") == distilled


# --- F. manifest guard (T57) ---------------------------------------------------

def test_t57_manifest_entry_present_and_well_formed():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
    tickets = manifest["tickets"]
    matches = [t for t in tickets if t.get("id") == "T57"]
    assert len(matches) == 1
    entry = matches[0]
    assert entry["status"] in ("pending", "done")
    assert {"T50", "T56"} <= set(entry["depends_on"])
    scope = entry["scope_files"]
    assert isinstance(scope, list) and scope
    assert all(isinstance(p, str) and p for p in scope)
    verify = entry["verify_cmd"]
    assert verify.startswith(".venv/bin/python")
    assert verify.endswith("-q")
    assert "tests/test_studio_continuation_reliability.py" in verify