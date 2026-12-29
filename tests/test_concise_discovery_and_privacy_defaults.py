"""T90 red suite: one-round concise discovery + automatic privacy /
anti-spam defaults (ARCHITECTURE.md §40, HARNESS_ARCHITECTURE.md §49,
BASE_ARCHITECTURE.md §22/§23).

Two-Step TDD: committed red (tests + pending ticket) up front; green lands
BASE §22 (automatic privacy & anti-spam defaults) + §23 (proportional stack
& rigor scoping), the appended ARCHITECT_SYSTEM_PROMPT one-round pacing /
privacy / proportional-stack segments, the build_architecture_prompt +
build_tasks_prompt rule bullets, docs §40/§49 + the compiler section-1 row,
and the T89 + T90 CHANGELOG.md bullets via harness.append_changelog_entry.
Hermetic: pure text/shape pins over repo files and prompt builders, no
network, no sleeps, no subprocesses.
"""
import json
from pathlib import Path

import pytest

import architect_compiler as ac
import config

ROOT = Path(__file__).resolve().parent.parent

T90_TITLE = ("one-round concise discovery + automatic privacy / "
             "anti-spam defaults")
T89_TITLE = ("target-repo .venv interpreter fallback + persistent queue "
             "removal (\u2715)")
T90_SCOPE = ["CHANGELOG.md", "BASE_ARCHITECTURE.md", "ARCHITECTURE.md",
             "HARNESS_ARCHITECTURE.md", "architect_compiler.py",
             "tasks.json",
             "tests/test_concise_discovery_and_privacy_defaults.py"]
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
# A: BASE_ARCHITECTURE.md section 22 - automatic privacy & anti-spam defaults
# ---------------------------------------------------------------------------

def test_base_has_section_22_heading():
    assert "## 22." in _base_text()


def test_base_section_22_protects_contact_details():
    text = _base_text()
    for needle in ("click-to-reveal", "mailto", "contact form",
                   "phone numbers"):
        assert needle in text, needle


def test_base_section_22_bans_unrequested_third_party_leakage():
    text = _base_text()
    for needle in ("tracking", "analytics", "external font", "CDN"):
        assert needle in text, needle


def test_base_section_22_is_automatic_and_local():
    text = _base_text()
    assert "Automatic, not opt-in" in text
    assert "without asking" in text
    assert "Local by default" in text


def test_base_sections_17_and_18_stay_reserved():
    text = _base_text()
    assert "## 17." not in text
    assert "## 18." not in text


def test_base_frozen_sections_19_to_21_stay_intact():
    text = _base_text()
    for needle in ("## 19.", "## 20.", "## 21.", "non-preachy"):
        assert needle in text, needle


def test_base_section_22_precedes_section_23():
    text = _base_text()
    assert text.index("## 22.") < text.index("## 23.")


# ---------------------------------------------------------------------------
# B: BASE_ARCHITECTURE.md section 23 - proportional stack & rigor scoping
# ---------------------------------------------------------------------------

def test_base_has_section_23_heading():
    assert "## 23." in _base_text()


def test_base_section_23_static_site_stack():
    text = _base_text()
    for needle in ("index.html", "styles.css", "script.js", "GitHub Pages",
                   "standalone"):
        assert needle in text, needle


def test_base_section_23_lightweight_verification():
    text = _base_text()
    for needle in ("lightweight", "html.parser", "DOM structure",
                   "click-to-reveal", "console", "syntax errors"):
        assert needle in text, needle


def test_base_section_23_no_invented_generators():
    text = _base_text()
    assert "static-site generator" in text
    assert "unless the user explicitly asks" in text


def test_base_section_23_reserves_full_tdd_rigor():
    text = _base_text()
    for needle in ("reserved", "Python applications", "CLIs",
                   "data pipelines", "backend logic"):
        assert needle in text, needle


def test_base_section_23_verification_stays_pytest_shaped():
    text = _base_text()
    assert "plain pytest checks" in text
    assert text.index("## 22.") < text.index("## 23.")


# ---------------------------------------------------------------------------
# C: ARCHITECT_SYSTEM_PROMPT - one-round pacing + privacy + stack clauses
# ---------------------------------------------------------------------------

def test_system_prompt_carries_one_round_rule():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("one-round rule", "at most one brief round",
                   "2-3 high-impact", "clarifying questions"):
        assert needle in prompt, needle


def test_system_prompt_one_round_fills_defaults_and_presents_spec():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("sensible technical/layout defaults",
                   "without multi-turn interrogation", "very next turn",
                   "<spec>"):
        assert needle in prompt, needle


def test_system_prompt_carries_privacy_defaults_clause():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("BASE_ARCHITECTURE.md section 22",
                   "privacy and anti-spam defaults", "click-to-reveal",
                   "tracking", "analytics", "CDN", "without asking"):
        assert needle in prompt, needle


def test_system_prompt_carries_proportional_stack_clause():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for needle in ("BASE_ARCHITECTURE.md section 23", "GitHub Pages",
                   "index.html", "styles.css", "script.js",
                   "static-site generator"):
        assert needle in prompt, needle


def test_system_prompt_append_only_growth_preserved():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert prompt.startswith(
        "You are the Systems Architect of beard-harness")
    assert prompt.index("zero skipped tests") > prompt.index(
        "BASE_ARCHITECTURE.md section 20 logging baseline")
    assert "BASE_ARCHITECTURE.md section 19" in prompt


def test_system_prompt_frozen_ordering_pins_hold():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    opening = prompt.index(ac.CONSENSUS_OPENING)
    assert prompt.index("clarifying") < opening
    assert prompt.index("scale") < opening
    assert prompt.index("concurrency") < opening
    assert "2-3" in prompt
    assert "never jump to a finished specification" in prompt


# ---------------------------------------------------------------------------
# D: builder prompts - privacy + proportional-rigor bullets, frozen rules intact
# ---------------------------------------------------------------------------

def test_architecture_prompt_carries_privacy_bullet():
    out = ac.build_architecture_prompt("idea")
    for needle in ("BASE_ARCHITECTURE.md section 22", "click-to-reveal",
                   "tracking", "CDN"):
        assert needle in out, needle


def test_architecture_prompt_carries_stack_bullet():
    out = ac.build_architecture_prompt("idea")
    for needle in ("BASE_ARCHITECTURE.md section 23", "index.html",
                   "styles.css", "script.js", "GitHub Pages",
                   "static-site generator"):
        assert needle in out, needle


def test_architecture_prompt_frozen_rules_survive():
    out = ac.build_architecture_prompt("idea")
    for needle in ("BASE_ARCHITECTURE.md section 20",
                   "'Directory Layout' lists every file",
                   "Output contract"):
        assert needle in out, needle


def test_architecture_prompt_stays_deterministic():
    out = ac.build_architecture_prompt("idea")
    assert out == ac.build_architecture_prompt("idea")


def test_tasks_prompt_carries_privacy_acceptance_bullet():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("BASE_ARCHITECTURE.md section 22", "click-to-reveal",
                   "tracking", "CDN", "without asking"):
        assert needle in out, needle


def test_tasks_prompt_carries_proportional_rigor_bullet():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("BASE_ARCHITECTURE.md section 23", "index.html",
                   "html.parser", "lightweight", "Python applications",
                   "reserved"):
        assert needle in out, needle


def test_tasks_prompt_frozen_rules_survive():
    out = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    for needle in ("100% stdlib trace line coverage", "zero skipped tests",
                   config.VERIFY_PREFIX, "Acceptance requires"):
        assert needle in out, needle


def test_architecture_prompt_base_layer_carries_new_sections():
    base = _base_text()
    out = ac.build_architecture_prompt(
        "idea", layers={"base": base, "harness": None, "custom": None})
    assert "Automatic, not opt-in" in out
    assert "## 23." in out


# ---------------------------------------------------------------------------
# E: docs - ARCHITECTURE.md §40 + section-1 row, HARNESS_ARCHITECTURE.md §49
# ---------------------------------------------------------------------------

def test_architecture_doc_has_section_40():
    text = _arch_text()
    assert "## 40." in text
    assert "T90" in text


def test_architecture_doc_section_40_covers_the_features():
    text = _arch_text()
    for needle in ("one-round", "privacy", "anti-spam", "proportional",
                   "CHANGELOG"):
        assert needle in text, needle


def test_architecture_doc_section_1_row_mentions_t90():
    assert "T90 (§40)" in _arch_text()


def test_harness_doc_has_section_49():
    text = _harness_text()
    assert "## 49." in text
    assert "T90" in text


def test_harness_doc_section_49_covers_the_features():
    text = _harness_text()
    for needle in ("one-round", "privacy", "proportional",
                   "test_concise_discovery_and_privacy_defaults"):
        assert needle in text, needle


# ---------------------------------------------------------------------------
# F: manifest shape + CHANGELOG.md currency (T89 + T90 bullets)
# ---------------------------------------------------------------------------

def test_t90_manifest_shape():
    matches = [t for t in _tickets() if t["id"] == "T90"]
    assert len(matches) == 1
    t90 = matches[0]
    assert t90["title"] == T90_TITLE
    assert t90["status"] in ("pending", "done")
    assert t90["depends_on"] == ["T89"]
    assert t90["scope_files"] == T90_SCOPE
    assert t90["spec_refs"] == ["ARCHITECTURE.md §40",
                                "HARNESS_ARCHITECTURE.md §49"]
    assert t90["verify_cmd"] == (
        ".venv/bin/python -m pytest "
        "tests/test_concise_discovery_and_privacy_defaults.py -q")
    assert isinstance(t90["notes"], str)
    assert isinstance(t90["result"], str)


def test_manifest_validates_with_t90():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    # T91: count-independent per the T86 pattern - appending a later
    # ticket must never break this pin.
    tickets = data["tickets"]
    assert len([t for t in tickets if t.get("id") == "T90"]) == 1
    assert config.validate_manifest({"tickets": tickets}) == []


def test_changelog_carries_the_t89_bullet():
    assert ("- T89 %s %s" % (EMDASH, T89_TITLE)) in _changelog_text()


def test_changelog_carries_the_t90_bullet():
    assert ("- T90 %s %s" % (EMDASH, T90_TITLE)) in _changelog_text()


def test_changelog_entries_are_newest_first():
    text = _changelog_text()
    t90_at = text.find("- T90 ")
    t89_at = text.find("- T89 ")
    assert t90_at != -1 and t89_at != -1
    assert t90_at < t89_at


def test_changelog_bullets_sit_under_unreleased():
    text = _changelog_text()
    head = text.index("## [Unreleased]")
    assert head < text.index("- T89 ")
    assert head < text.index("- T90 ")