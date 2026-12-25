"""Two-step TDD suite for ticket T58 (ARCHITECTURE.md §14.13).

Committed red up front; stays red until the vision baseline lands:
the committed BASE_VISION.md human guide + worked example synced to
the code-side VISION_FORMAT_GUIDE contract, the pure
normalize_vision_md drift-repair helper, parser-valid generation and
<vision_update> saves, and the full four-section onboarding plus
seeded-draft confirmation cue in studio_context_block. The frozen T53
pins are asserted, never relaxed: the verbatim MISSING_VISION_BLOCK,
the raw-save fallback for unparseable <vision_update> payloads, and
the bounded workspace-context math. Hermetic per §6.5: fake chat
seams, tmp_path, loopback probes only.
"""
import copy
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import boa
import config
import dashboard

ROOT = Path(__file__).resolve().parent.parent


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


def _record_chat(monkeypatch, reply="reply"):
    """Patch the chat seams; the fake completion always returns ``reply``."""
    recorded = {}
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["messages"] = messages
        return reply

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


def _canonical_vision(marker="MARKER-V58"):
    """A well-formed, parser-valid canonical VISION.md."""
    return ("# Project Vision\n\n"
            "## Core Purpose\n" + marker + " purpose.\n\n"
            "## Target Users & Scale Tier\nSolo barbers; small scale.\n\n"
            "## In-Scope MVP / v1.0 Ship Criteria\n"
            "- [ ] book fast\n- [ ] remind\n- [ ] mobile\n\n"
            "## Explicit Non-Goals (Scope Boundaries)\n- nothing social\n")


def _drifted_vision(marker="MARKER-V58"):
    """The same document with small-model formatting drift."""
    return ("# Project Vision\n\n"
            "## 1. Core Purpose\n" + marker + " purpose.\n\n"
            "## 2) Target Users & Scale Tier\nSolo barbers.\n\n"
            "## 3. In-Scope MVP / v1.0 Ship Criteria\n"
            "* [ ] book fast\n*[ ] remind\n-[ ] mobile\n\n"
            "## 4. Explicit Non-Goals (Scope Boundaries)\n- nothing social\n")


# --- A. BASE_VISION.md: the committed baseline guide --------------------------

def test_base_vision_file_exists_and_is_trackable():
    path = ROOT / "BASE_VISION.md"
    assert path.is_file()
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert "BASE_VISION.md" not in lines  # committed, unlike VISION.md


def test_base_vision_carries_canonical_title_and_headings():
    doc = (ROOT / "BASE_VISION.md").read_text(encoding="utf-8")
    assert "# Project Vision" in doc
    for name in ac.VISION_SECTIONS:
        assert "## " + name in doc


def test_base_vision_format_contract_mirrors_code():
    doc = (ROOT / "BASE_VISION.md").read_text(encoding="utf-8")
    for line in ac.VISION_FORMAT_GUIDE.split("\n"):
        if line.strip():
            assert line in doc, "contract line missing from BASE_VISION.md: " \
                + line


def test_base_vision_worked_example_is_parser_valid():
    doc = (ROOT / "BASE_VISION.md").read_text(encoding="utf-8")
    example, truncated = ac.extract_markdown_document(doc)
    assert example and truncated is False
    normalized = ac.normalize_vision_md(example)
    assert normalized is not None  # parser-valid, no drift left behind
    assert normalized.count("- [ ]") >= 3
    tail = normalized.split("## Explicit Non-Goals (Scope Boundaries)")[1]
    bullets = [l for l in tail.split("\n") if l.startswith("- ")]
    assert len(bullets) >= 2


def test_base_vision_walks_through_all_four_sections():
    doc = (ROOT / "BASE_VISION.md").read_text(encoding="utf-8")
    for name in ac.VISION_SECTIONS:
        assert "### " + name in doc  # a plain-language walkthrough heading
    low = doc.lower()
    assert "multilingual" in low and "voice" in low  # direction note
    assert "you" in doc  # plain "you" voice for the human guide


# --- B. normalize_vision_md: deterministic drift repair -----------------------

def test_normalize_repairs_numbered_headings():
    drifted = _drifted_vision("MARKER-V58-N") + (
        "\n## Appendix (draft notes)\nignore me\n")
    out = ac.normalize_vision_md(drifted)
    assert out is not None
    assert "## Core Purpose" in out and "## 1. Core Purpose" not in out
    assert "## Target Users & Scale Tier" in out
    assert "## In-Scope MVP / v1.0 Ship Criteria" in out
    assert "## Explicit Non-Goals (Scope Boundaries)" in out
    assert "MARKER-V58-N purpose." in out  # body prose never rewritten
    # Non-canonical headings survive the repair pass but the rendered
    # canonical document keeps only the four contract sections.
    assert "## Appendix (draft notes)" not in out


def test_normalize_repairs_checkbox_markers():
    out = ac.normalize_vision_md(_drifted_vision())
    assert out is not None
    assert out.count("- [ ]") == 3
    assert "* [ ]" not in out and "*[ ]" not in out and "-[ ]" not in out
    checked = ac.normalize_vision_md(
        _drifted_vision().replace("* [ ] book fast", "-[x] book fast"))
    assert "- [x] book fast" in checked


def test_normalize_rejects_incomplete_documents():
    full = _canonical_vision()
    missing = full.replace(
        "## Explicit Non-Goals (Scope Boundaries)\n- nothing social\n", "")
    assert ac.normalize_vision_md(missing) is None
    no_criteria = full.replace("- [ ] book fast\n- [ ] remind\n- [ ] mobile\n",
                               "not checkboxes at all\n")
    assert ac.normalize_vision_md(no_criteria) is None
    assert ac.normalize_vision_md("") is None
    assert ac.normalize_vision_md(None) is None
    assert ac.normalize_vision_md("just prose, no sections") is None


def test_normalize_adds_missing_title():
    body = ("## Core Purpose\nPurpose marker T1.\n\n"
            "## Target Users & Scale Tier\nSolo.\n\n"
            "## In-Scope MVP / v1.0 Ship Criteria\n- [ ] a\n\n"
            "## Explicit Non-Goals (Scope Boundaries)\n- none\n")
    out = ac.normalize_vision_md(body)
    assert out is not None
    assert out.startswith("# Project Vision")
    assert "Purpose marker T1." in out


def test_normalize_is_deterministic_and_idempotent():
    drifted = _drifted_vision("MARKER-V58-IDEM")
    once = ac.normalize_vision_md(drifted)
    assert once is not None
    assert ac.normalize_vision_md(once) == once
    assert ac.normalize_vision_md(drifted) == once
    assert "MARKER-V58-IDEM" in once


# --- C. generate_vision_md: contract-aware drafting ---------------------------

def test_generate_chat_path_repairs_drifted_reply():
    out = ac.generate_vision_md("desc", chat_fn=lambda prompt:
                                _drifted_vision("MARKER-V58-GEN"))
    assert "MARKER-V58-GEN purpose." in out
    assert "## Core Purpose" in out and "## 1. Core Purpose" not in out
    assert out.count("- [ ]") == 3
    assert "* [ ]" not in out


def test_generate_prompt_carries_format_contract():
    captured = {}

    def chat(prompt):
        captured["prompt"] = prompt
        return ""  # malformed -> deterministic fallback

    ac.generate_vision_md("desc", chat_fn=chat)
    prompt = captured["prompt"]
    assert "VISION.md format contract" in prompt
    assert "3-5" in prompt and "2-4" in prompt
    assert "## Core Purpose" in prompt  # the four headings stay listed


def test_generate_fallback_shape_unchanged():
    doc = ac.generate_vision_md("A tiny CLI for renaming photos.")
    for section in ac.VISION_SECTIONS:
        assert "## " + section in doc
    assert doc.count("- [ ]") == 3
    assert "A tiny CLI for renaming photos." in doc


def test_generate_malformed_reply_falls_back():
    out = ac.generate_vision_md("desc", chat_fn=lambda prompt: "sorry, nope")
    for section in ac.VISION_SECTIONS:
        assert "## " + section in out
    assert out.count("- [ ]") == 3


# --- D. studio_context_block: onboarding + seeded-draft cue -------------------

def test_missing_vision_branch_appends_onboarding_and_format(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    block = ac.studio_context_block(str(proj))
    assert ac.MISSING_VISION_BLOCK in block  # frozen verbatim cue intact
    assert ac.VISION_ONBOARDING_GUIDE in block
    assert ac.VISION_FORMAT_GUIDE in block
    assert "<project_vision>" not in block  # frozen pin
    for name in ac.VISION_SECTIONS:
        assert name in block  # all four sections covered by onboarding


def test_existing_vision_branch_appends_format_guide(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "VISION.md").write_text(_canonical_vision("MARKER-V58-CTX"),
                                    encoding="utf-8")
    block = ac.studio_context_block(str(proj))
    assert "<project_vision>" in block
    assert "MARKER-V58-CTX" in block
    assert ac.VISION_UPDATE_PROTOCOL in block
    assert ac.VISION_FORMAT_GUIDE in block
    assert "<missing_vision>" not in block  # frozen pin


def test_seeded_draft_confirmation_cue_fires_only_on_placeholders(tmp_path):
    seeded = tmp_path / "seeded"
    seeded.mkdir()
    (seeded / "VISION.md").write_text(
        ac.generate_vision_md("A photo renaming CLI."), encoding="utf-8")
    block = ac.studio_context_block(str(seeded))
    assert "<seeded_vision>" in block
    assert "confirm or refine" in block
    wellformed = tmp_path / "wellformed"
    wellformed.mkdir()
    (wellformed / "VISION.md").write_text(_canonical_vision("MARKER-V58-CUE"),
                                          encoding="utf-8")
    block2 = ac.studio_context_block(str(wellformed))
    assert "<seeded_vision>" not in block2


def test_bootstrap_seeded_draft_triggers_cue(tmp_path):
    (tmp_path / "README.md").write_text(
        "MARKER-README-V58: a demo.\n", encoding="utf-8")
    out = ac.bootstrap_vision_md(str(tmp_path))
    assert out["ok"] is True and out["created"] is True
    block = ac.studio_context_block(str(tmp_path))
    assert "MARKER-README-V58" in block
    assert "<seeded_vision>" in block  # placeholders <-> cue stay in sync


def test_missing_vision_block_remains_verbatim():
    assert ac.MISSING_VISION_BLOCK == (
        "<missing_vision>No VISION.md exists in this workspace yet. Ask the "
        "user right off the bat what the core purpose and MVP goal of the "
        "project are, then synthesize VISION.md from their response and the "
        "existing workspace context via <vision_update>.</missing_vision>")


def test_block_bounded_with_guides(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "VISION.md").write_text(
        "# V\n\n## Core Purpose\n" + "X" * 50000, encoding="utf-8")
    block = ac.studio_context_block(str(proj))
    assert block
    assert len(block) <= ac.STUDIO_CONTEXT_CLIP + len(boa.MIDDLE_SEPARATOR)


def test_guidance_degrades_when_frozen_bound_is_tight(tmp_path):
    # A huge ARCHITECTURE.md + LESSONS.md fill the block past the frozen
    # bounded-test headroom (the T51 tools block reserves 728 chars):
    # the verbatim T53/T47 shapes stay and the guidance tails drop out.
    tight = tmp_path / "tight"
    tight.mkdir()
    (tight / "ARCHITECTURE.md").write_text("## 1. Overview\n" + "X" * 50000,
                                           encoding="utf-8")
    (tight / "LESSONS.md").write_text("L" * 50000, encoding="utf-8")
    block = ac.studio_context_block(str(tight))
    assert ac.MISSING_VISION_BLOCK in block  # frozen cue still leads
    assert ac.VISION_FORMAT_GUIDE not in block  # guidance degrades away
    assert ac.VISION_ONBOARDING_GUIDE not in block
    assert len(block) <= ac.STUDIO_CONTEXT_CLIP + len(boa.MIDDLE_SEPARATOR)
    # The existing-vision branch degrades the same way: the protocol
    # clause survives, the format contract / cue tails drop out.
    tight2 = tmp_path / "tight2"
    tight2.mkdir()
    (tight2 / "ARCHITECTURE.md").write_text("## 1. Overview\n" + "X" * 50000,
                                            encoding="utf-8")
    (tight2 / "VISION.md").write_text(
        _canonical_vision("MARKER-V58-TIGHT") + "X" * 50000,
        encoding="utf-8")
    block2 = ac.studio_context_block(str(tight2))
    assert "MARKER-V58-TIGHT" in block2  # the vision still leads
    assert ac.VISION_UPDATE_PROTOCOL in block2
    assert ac.VISION_FORMAT_GUIDE not in block2
    assert len(block2) <= ac.STUDIO_CONTEXT_CLIP + len(boa.MIDDLE_SEPARATOR)


# --- E. dashboard <vision_update> save seam (T58) ------------------------------

def test_chat_vision_update_drift_saved_normalized(monkeypatch, base_url,
                                                   tmp_path):
    tagged = ("Here is the vision:<vision_update>\n" + _drifted_vision()
              + "</vision_update>\nDone!")
    _record_chat(monkeypatch, reply=tagged)
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200
    assert "<vision_update>" not in body["reply"]
    assert "Done!" in body["reply"]
    saved = (proj / "VISION.md").read_text(encoding="utf-8")
    assert "MARKER-V58 purpose." in saved
    assert "## Core Purpose" in saved and "## 1. Core Purpose" not in saved
    assert saved.count("- [ ]") == 3
    assert "* [ ]" not in saved


def test_chat_vision_update_unparseable_saved_raw(monkeypatch, base_url,
                                                 tmp_path):
    tagged = ("<vision_update>\n# Project Vision\nRAW-V58-MARKER\n"
              "</vision_update>")
    _record_chat(monkeypatch, reply=tagged)
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200
    assert "<vision_update>" not in body["reply"]
    # Frozen T53 behavior: an unrepairable payload is saved raw, never
    # refused and never crashed on (normalize falls back to the text).
    saved = (proj / "VISION.md").read_text(encoding="utf-8")
    assert "RAW-V58-MARKER" in saved


# --- F. manifest guard (T58) ---------------------------------------------------

def test_t58_manifest_entry_present_and_well_formed():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = [t for t in data.get("tickets", []) if t.get("id") == "T58"]
    assert len(tickets) == 1
    t58 = tickets[0]
    assert t58["status"] in ("pending", "done")
    assert {"T53", "T55"} <= set(t58["depends_on"])
    assert t58["verify_cmd"] == (
        ".venv/bin/python -m pytest tests/test_vision_baseline.py -q")
    scope = t58["scope_files"]
    for name in ("BASE_VISION.md", "architect_compiler.py", "dashboard.py",
                 "tests/test_vision_baseline.py", "tasks.json"):
        assert name in scope