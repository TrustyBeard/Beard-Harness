"""T91 red suite: user-intent end-to-end outcome tests in compiled
blueprints (ARCHITECTURE.md §41, HARNESS_ARCHITECTURE.md §50,
BASE_ARCHITECTURE.md §24).

Two-Step TDD: committed red (tests + pending ticket) up front; green lands
BASE §24 (user-intent end-to-end outcome testing), the appended
ARCHITECT_SYSTEM_PROMPT user-intent outcome segment, the
build_architecture_prompt + build_tasks_prompt + build_tests_prompt rule
bullets, docs §41/§50 + the compiler section-1 row, and the T91
CHANGELOG.md bullet via harness.append_changelog_entry. Hermetic: pure
text/shape pins over repo files and prompt builders, no network, no
sleeps, no subprocesses.
"""
import inspect
import json
from pathlib import Path

import architect_compiler as ac
import config

ROOT = Path(__file__).resolve().parent.parent

T91_TITLE = "user-intent end-to-end outcome tests in compiled blueprints"
T91_SCOPE = ["CHANGELOG.md", "BASE_ARCHITECTURE.md", "ARCHITECTURE.md",
             "HARNESS_ARCHITECTURE.md", "architect_compiler.py",
             "tasks.json",
             "tests/test_concise_discovery_and_privacy_defaults.py",
             "tests/test_user_intent_outcome_tests.py"]
EMDASH = "\u2014"


def _base_text():
    return (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")


def _arch_text():
    return (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")


def _harness_text():
    return (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")


def _changelog_text():
    return (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def _tickets():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    return data["tickets"]


# ---------------------------------------------------------------------------
# A: BASE_ARCHITECTURE.md section 24 - user-intent end-to-end outcome tests
# ---------------------------------------------------------------------------

def test_base_has_section_24_heading():
    assert "## 24." in _base_text()


def test_base_section_24_requires_observable_end_user_behavior():
    text = _base_text()
    for needle in ("observable end-user behavior", "rendered output",
                   "persisted file", "interactive UI state change"):
        assert needle in text, needle


def test_base_section_24_bans_wiring_only_verification():
    text = _base_text()
    for needle in ("endpoint wiring", "HTTP 200", "state change"):
        assert needle in text, needle


def test_base_section_24_bans_tautological_stubs():
    text = _base_text()
    assert "tautological" in text
    assert "assert True" in text


def test_base_section_24_journeys_from_the_stated_goal():
    text = _base_text()
    assert "Journeys from the stated goal" in text
    assert "stated goal" in text


def test_base_section_24_website_journey():
    text = _base_text()
    for needle in ("rendered content", "interactive controls",
                   "privacy/anti-spam"):
        assert needle in text, needle


def test_base_section_24_cli_tool_journey():
    text = _base_text()
    assert "sample input" in text
    assert "valid output" in text


def test_base_section_24_stateful_ui_reload_persistence():
    text = _base_text()
    assert "persistence across reload" in text


def test_base_section_24_pairs_with_structural_unit_tests():
    text = _base_text()
    for needle in ("pair with", "never replace", "structural unit tests"):
        assert needle in text, needle


def test_base_section_24_rigor_matches_section_23():
    text = _base_text()
    for needle in ("section 23", "plain-pytest", "Python applications"):
        assert needle in text, needle


def test_base_sections_17_and_18_stay_reserved():
    text = _base_text()
    assert "## 17." not in text
    assert "## 18." not in text


def test_base_frozen_sections_22_and_23_stay_intact():
    text = _base_text()
    for needle in ("## 22.", "## 23.", "Automatic, not opt-in",
                   "static-site generator",
                   "unless the user explicitly asks"):
        assert needle in text, needle


def test_base_section_24_follows_section_23():
    text = _base_text()
    assert text.index("## 23.") < text.index("## 24.")


# ---------------------------------------------------------------------------
# B: ARCHITECT_SYSTEM_PROMPT - user-intent outcome segment, frozen pins intact
# ---------------------------------------------------------------------------

def test_system_prompt_carries_outcome_testing_clause():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("BASE_ARCHITECTURE.md section 24", "user-intent",
                   "end-to-end", "outcome tests",
                   "observable end-user behavior"):
        assert needle in prompt, needle


def test_system_prompt_outcome_clause_bans_wiring_and_tautologies():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("HTTP 200", "state change", "tautological",
                   "assert True"):
        assert needle in prompt, needle


def test_system_prompt_outcome_clause_journeys():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("stated goal", "rendered content", "interactive controls",
                   "sample input", "persistence across reload"):
        assert needle in prompt, needle


def test_system_prompt_t90_segments_survive():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("one-round rule", "BASE_ARCHITECTURE.md section 22",
                   "BASE_ARCHITECTURE.md section 23", "click-to-reveal",
                   "static-site generator", "CHANGELOG.md"):
        assert needle in prompt, needle


def test_system_prompt_append_only_growth_preserved():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert prompt.startswith(
        "You are the Systems Architect of beard-harness")
    assert prompt.index("zero skipped tests") > prompt.index(
        "BASE_ARCHITECTURE.md section 20 logging baseline")
    assert "BASE_ARCHITECTURE.md section 19" in prompt
    opening = prompt.index(ac.CONSENSUS_OPENING)
    assert prompt.index("clarifying") < opening
    assert prompt.index("scale") < opening
    assert prompt.index("concurrency") < opening
    assert "never jump to a finished specification" in prompt


# ---------------------------------------------------------------------------
# C: build_architecture_prompt - outcome bullet, frozen rules intact
# ---------------------------------------------------------------------------

def test_architecture_prompt_carries_outcome_bullet():
    out = ac.build_architecture_prompt("idea")
    for needle in ("BASE_ARCHITECTURE.md section 24", "end-to-end",
                   "outcome tests", "observable end-user behavior",
                   "assert True", "stated goal"):
        assert needle in out, needle


def test_architecture_prompt_t90_bullets_survive():
    out = ac.build_architecture_prompt("idea")
    for needle in ("BASE_ARCHITECTURE.md section 22", "section 23",
                   "click-to-reveal", "index.html",
                   "static-site generator"):
        assert needle in out, needle


def test_architecture_prompt_frozen_rules_survive():
    out = ac.build_architecture_prompt("idea")
    for needle in ("BASE_ARCHITECTURE.md section 20",
                   "'Directory Layout' lists every file",
                   "Output contract", "Testability Rules"):
        assert needle in out, needle


def test_architecture_prompt_stays_deterministic():
    out = ac.build_architecture_prompt("idea")
    assert out == ac.build_architecture_prompt("idea")


# ---------------------------------------------------------------------------
# D: build_tasks_prompt - outcome-acceptance bullet, frozen rules intact
# ---------------------------------------------------------------------------

def test_tasks_prompt_carries_outcome_acceptance_bullet():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("BASE_ARCHITECTURE.md section 24", "end-user",
                   "rendered output", "persisted files",
                   "interactive UI state changes", "stated goal",
                   "endpoint wiring", "HTTP 200", "state change",
                   "tautological", "assert True"):
        assert needle in out, needle


def test_tasks_prompt_t90_bullets_survive():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("BASE_ARCHITECTURE.md section 22", "section 23",
                   "html.parser", "lightweight", "reserved",
                   "click-to-reveal"):
        assert needle in out, needle


def test_tasks_prompt_frozen_rules_survive():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("100% stdlib trace line coverage", "zero skipped tests",
                   config.VERIFY_PREFIX, "Acceptance requires",
                   "Two-Step TDD", "CHANGELOG.md"):
        assert needle in out, needle


def test_tasks_prompt_stays_deterministic():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    assert out == ac.build_tasks_prompt("## ARCH\n", "a transcript")


# ---------------------------------------------------------------------------
# E: build_tests_prompt - outcome rule (first touch since T68), frozen rules
# ---------------------------------------------------------------------------

def test_tests_prompt_carries_outcome_rule():
    out = ac.build_tests_prompt("## ARCH\n", {"tickets": []})
    for needle in ("BASE_ARCHITECTURE.md section 24", "end-to-end",
                   "outcome tests", "observable", "HTTP 200",
                   "state change", "tautological", "assert True"):
        assert needle in out, needle


def test_tests_prompt_outcome_rule_journeys():
    out = ac.build_tests_prompt("## ARCH\n", {"tickets": []})
    for needle in ("stated goal", "rendered output", "persisted file",
                   "sample input", "reload", "persistence"):
        assert needle in out, needle


def test_tests_prompt_frozen_rules_survive():
    out = ac.build_tests_prompt("## ARCH\n", {"tickets": []})
    for needle in ("no placeholders, no skipped tests",
                   "Never call sleep()", "tmp_path",
                   "import it inside the test_*() function",
                   "Output contract", "<tickets>", "<architecture>"):
        assert needle in out, needle
    manifest = {"tickets": [{"id": "T1", "title": "first ticket",
                             "scope_files": ["app.py"],
                             "verify_cmd": ".venv/bin/python -m pytest "
                                           "tests/test_app.py -q",
                             "notes": "the contract"}]}
    out = ac.build_tests_prompt("## ARCH\n", manifest)
    assert ("- T1: first ticket | scope: app.py | "
            "verify: .venv/bin/python -m pytest tests/test_app.py -q | "
            "notes: the contract") in out


def test_tests_prompt_stays_deterministic():
    out = ac.build_tests_prompt("## ARCH\n", {"tickets": []})
    assert out == ac.build_tests_prompt("## ARCH\n", {"tickets": []})


def test_tests_prompt_signature_frozen():
    params = list(inspect.signature(ac.build_tests_prompt).parameters)
    assert params == ["architecture_md", "manifest", "existing_context",
                      "layers", "implicit_needs", "ui_design_spec",
                      "test_cap"]


def test_tests_prompt_layer_tags_only_with_layers():
    out = ac.build_tests_prompt("## ARCH\n", {"tickets": []})
    assert "<base_architecture_rules>" not in out
    layered = ac.build_tests_prompt(
        "## ARCH\n", {"tickets": []},
        layers={"base": "BASE-CANARY", "harness": None, "custom": None})
    assert "<base_architecture_rules>" in layered
    assert "BASE-CANARY" in layered


# ---------------------------------------------------------------------------
# F: docs - ARCHITECTURE.md §41 + section-1 row, HARNESS_ARCHITECTURE.md §50
# ---------------------------------------------------------------------------

def test_architecture_doc_has_section_41():
    text = _arch_text()
    assert "## 41." in text
    assert "T91" in text


def test_architecture_doc_section_41_covers_the_features():
    text = _arch_text()
    for needle in ("observable end-user behavior", "stated goal",
                   "HTTP 200", "assert True", "append-only"):
        assert needle in text, needle


def test_architecture_doc_section_1_row_mentions_t91():
    assert "T91 (\u00a741)" in _arch_text()


def test_harness_doc_has_section_50():
    text = _harness_text()
    assert "## 50." in text
    assert "T91" in text


def test_harness_doc_section_50_covers_the_features():
    text = _harness_text()
    for needle in ("observable end-user behavior", "stated goal",
                   "append-only", "test_user_intent_outcome_tests"):
        assert needle in text, needle


# ---------------------------------------------------------------------------
# G: manifest shape + CHANGELOG.md currency (T91 bullet)
# ---------------------------------------------------------------------------

def test_t91_ticket_shape():
    matches = [t for t in _tickets() if t["id"] == "T91"]
    assert len(matches) == 1
    t91 = matches[0]
    assert t91["title"] == T91_TITLE
    assert t91["status"] in ("pending", "done")
    assert t91["depends_on"] == ["T90"]
    assert t91["scope_files"] == T91_SCOPE
    assert t91["spec_refs"] == ["ARCHITECTURE.md \u00a741",
                                "HARNESS_ARCHITECTURE.md \u00a750",
                                "BASE_ARCHITECTURE.md \u00a724"]
    assert t91["verify_cmd"] == (
        ".venv/bin/python -m pytest "
        "tests/test_user_intent_outcome_tests.py -q")
    assert isinstance(t91["notes"], str)
    assert isinstance(t91["result"], str)


def test_manifest_validates_with_t91():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    # T91: count-independent per the T86 pattern - appending a later
    # ticket must never break this pin.
    tickets = data["tickets"]
    assert len([t for t in tickets if t.get("id") == "T91"]) == 1
    assert config.validate_manifest({"tickets": tickets}) == []


def test_changelog_carries_the_t91_bullet():
    assert ("- T91 %s %s" % (EMDASH, T91_TITLE)) in _changelog_text()


def test_changelog_t91_sits_newest_first():
    text = _changelog_text()
    t91_at = text.find("- T91 ")
    t90_at = text.find("- T90 ")
    t89_at = text.find("- T89 ")
    assert t91_at != -1 and t90_at != -1 and t89_at != -1
    assert t91_at < t90_at < t89_at


def test_changelog_t91_sits_under_unreleased():
    text = _changelog_text()
    head = text.index("## [Unreleased]")
    assert head < text.index("- T91 ")


def test_t89_and_t90_tickets_stay_done():
    tickets = _tickets()
    for tid in ("T89", "T90"):
        matches = [t for t in tickets if t["id"] == tid]
        assert len(matches) == 1
        assert matches[0]["status"] == "done"


# ---------------------------------------------------------------------------
# H: cross-builder coherence - every builder cites section 24
# ---------------------------------------------------------------------------

def test_all_three_builders_carry_section_24():
    outs = (
        ac.build_architecture_prompt("idea"),
        ac.build_tasks_prompt("## ARCH\n", "a transcript"),
        ac.build_tests_prompt("## ARCH\n", {"tickets": []}),
    )
    for out in outs:
        assert "BASE_ARCHITECTURE.md section 24" in out