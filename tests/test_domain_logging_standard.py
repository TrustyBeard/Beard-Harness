"""Two-step TDD suite for ticket T83 (ARCHITECTURE.md §33).

Committed red up front; stays red until the domain-language structured
logging standard lands: the BASE_ARCHITECTURE.md section 20 charter
(bounded rotated app.log / logs/<app>.log under the section 15 cap,
secret + PII redaction, plain-English domain-vocabulary log lines for
user-facing actions and state transitions), the append-only
ARCHITECT_SYSTEM_PROMPT logging baseline, the Stage 1/2 builder Rules
enforcement, and write_guard.audit_logging_hygiene static policing
(standalone by design - the frozen audit_generated_ui_and_perf routing
pins stay byte-green). Sections 17/18 stay reserved and the builder
signatures stay frozen (§33). Pure static checks - no server, no
network, no real subprocesses (§6.5).
"""
import inspect
import json
from pathlib import Path

import architect_compiler as ac
import config
import write_guard

ROOT = Path(__file__).resolve().parent.parent


# --- A: BASE_ARCHITECTURE.md section 20 charter ------------------------------

def _base_text():
    return (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")


def _section20_text():
    text = _base_text()
    assert "## 20." in text, "BASE_ARCHITECTURE.md must define section 20"
    return text[text.index("## 20."):]


def test_section20_header_present_and_17_18_stay_reserved():
    text = _base_text()
    assert "## 20." in text
    assert "## 17." not in text, "section 17 stays reserved (audio prompt)"
    assert "## 18." not in text, "section 18 stays reserved (game-art prompt)"


def test_section20_documents_bounded_rotated_log_file():
    section = _section20_text()
    assert "app.log" in section
    assert "logs/" in section
    low = section.lower()
    assert "rotat" in low
    assert "5 mb" in low, "section 20 cap must stay consistent with §15"


def test_section20_documents_secret_and_pii_redaction():
    low = _section20_text().lower()
    assert "redact" in low
    for cue in ("api keys", "passwords", "tokens", "home-directory"):
        assert cue in low, "section 20 must forbid: %s" % cue


def test_section20_documents_domain_language_with_examples():
    section = _section20_text()
    low = section.lower()
    assert "plain-english domain language" in low
    assert "stack trace" in low
    for example in ("Shuffled 144 Mahjong tiles for Turtle board",
                    "Exported 18 categorized receipt rows to QuickBooks CSV"):
        assert example in section


def test_section20_names_the_static_policing_helper():
    assert "audit_logging_hygiene" in _section20_text()


# --- B: compiler + prompt enforcement ----------------------------------------

def test_system_prompt_carries_the_section20_baseline():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert "BASE_ARCHITECTURE.md section 20" in prompt
    low = prompt.lower()
    for cue in ("domain-language", "app.log", "logs/<app>.log",
                "redact", "rotat"):
        assert cue in low, "system prompt missing logging cue: %s" % cue


def test_system_prompt_domain_language_examples():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    for example in ("Shuffled 144 Mahjong tiles for Turtle board",
                    "Exported 18 categorized receipt rows to QuickBooks CSV"):
        assert example in prompt


def test_logging_baseline_rides_after_the_frozen_framing_blocks():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert prompt.index("clarifying") < prompt.index(ac.CONSENSUS_OPENING)
    assert (prompt.index(ac.CONSENSUS_OPENING)
            < prompt.index(ac.CONSENSUS_CLOSING))
    assert (prompt.index("BASE_ARCHITECTURE.md section 19")
            < prompt.index("BASE_ARCHITECTURE.md section 20"))


def test_architecture_prompt_states_the_logging_baseline():
    prompt = ac.build_architecture_prompt("I want a tiny todo CLI.")
    assert "BASE_ARCHITECTURE.md section 20" in prompt
    low = prompt.lower()
    assert "domain-language" in low
    assert "Error Handling & Invariants" in prompt


def test_tasks_prompt_requires_logging_acceptance_criteria():
    prompt = ac.build_tasks_prompt("## ARCH\n", "a transcript")
    assert "BASE_ARCHITECTURE.md section 20" in prompt
    low = prompt.lower()
    assert "acceptance criteria" in low
    assert "domain-language" in low


def test_logging_rules_keep_prompt_determinism():
    transcript = [{"role": "user", "content": "idea"}]
    assert (ac.build_architecture_prompt(transcript)
            == ac.build_architecture_prompt(transcript))
    assert (ac.build_tasks_prompt("arch", transcript)
            == ac.build_tasks_prompt("arch", transcript))


def test_builder_signatures_stay_frozen():
    assert list(inspect.signature(ac.build_architecture_prompt).parameters) == [
        "transcript", "existing_context", "layers", "implicit_needs",
        "ui_design_spec", "extra_blocks"]
    assert list(inspect.signature(ac.build_tasks_prompt).parameters) == [
        "architecture_md", "transcript", "existing_context", "layers",
        "implicit_needs", "ui_design_spec", "test_cap"]


# --- C: write_guard.audit_logging_hygiene ------------------------------------

_RAW_TOKEN_LOG = 'logger.info(f"session token={token}")\n'
_RAW_KEY_PRINT = 'print("api_key:", api_key)\n'
_MASKED_CLEAN = 'logger.info("token set: %s", mask_secret(token))\n'
_DOMAIN_CLEAN = 'logger.info("Shuffled 144 Mahjong tiles for Turtle board")\n'
_ROTATED_SETUP = (
    'import logging\n'
    'from logging.handlers import RotatingFileHandler\n'
    'handler = RotatingFileHandler("logs/app.log", maxBytes=5000000,\n'
    '                              backupCount=3)\n'
    'logger.info("Exported 18 categorized receipt rows to QuickBooks CSV")\n')
_UNROTATED_SETUP = (
    'import logging\n'
    'logging.basicConfig(filename="logs/app.log")\n'
    'logger.info("saved 12 tiles")\n')
# Synthetic fixture built by concatenation (T46 hygiene scan stays clean).
_SYNTHETIC_SECRET = "sk-" + "Ab12Cd34Ef56Gh78Ij01Kk"
_SECRET_SHAPED_LOG = 'logger.info("key=%s", "%s")\n' % (
    _SYNTHETIC_SECRET, _SYNTHETIC_SECRET)


def test_audit_flags_raw_secret_variable_logging():
    findings = write_guard.audit_logging_hygiene(_RAW_TOKEN_LOG)
    assert findings
    assert any("token" in finding for finding in findings)
    findings = write_guard.audit_logging_hygiene(_RAW_KEY_PRINT)
    assert findings
    assert any("api_key" in finding for finding in findings)


def test_audit_allows_masked_and_domain_language_logging():
    assert write_guard.audit_logging_hygiene(_MASKED_CLEAN) == []
    assert write_guard.audit_logging_hygiene(_DOMAIN_CLEAN) == []


def test_audit_allows_clean_rotated_setup():
    assert write_guard.audit_logging_hygiene(_ROTATED_SETUP) == []


def test_audit_flags_unrotated_log_file_setup():
    findings = write_guard.audit_logging_hygiene(_UNROTATED_SETUP)
    assert findings
    assert any("rotat" in finding.lower() for finding in findings)


def test_audit_flags_secret_shaped_literal_and_masks_it():
    findings = write_guard.audit_logging_hygiene(_SECRET_SHAPED_LOG)
    assert findings
    assert any("sk-Ab***" in finding for finding in findings)


def test_audit_rel_path_prefixes_every_finding():
    findings = write_guard.audit_logging_hygiene(_RAW_TOKEN_LOG,
                                                 "core/engine.py")
    assert findings
    assert all(finding.startswith("core/engine.py: ") for finding in findings)


def test_audit_degrades_to_empty_on_non_string_input():
    for bad in (None, 42, [], {}, object()):
        assert write_guard.audit_logging_hygiene(bad) == []


def test_audit_never_raises_on_pathological_input():
    huge = "logger.info(f'user %s')\n" * 20000
    assert isinstance(write_guard.audit_logging_hygiene(huge, "huge.py"),
                      list)


# --- D: docs + manifest + repo hygiene ---------------------------------------

def test_architecture_md_documents_t83():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 33." in text
    low = text.lower()
    assert "domain-language" in low
    assert "audit_logging_hygiene" in low


def test_harness_architecture_documents_t83():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 42." in text
    assert "section 20" in text.lower()


def test_t83_ticket_exists_and_validates():
    manifest = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = manifest["tickets"]
    t83 = [ticket for ticket in tickets if ticket.get("id") == "T83"]
    assert t83, "T83 ticket missing from tasks.json"
    assert t83[0]["depends_on"] == ["T82"]
    assert t83[0]["verify_cmd"] == (
        ".venv/bin/python -m pytest tests/test_domain_logging_standard.py -q")
    assert config.validate_manifest(manifest) == []


def test_t83_ticket_is_done():
    manifest = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    t83 = [ticket for ticket in manifest["tickets"]
           if ticket.get("id") == "T83"]
    assert t83 and t83[0]["status"] == "done"


def test_repo_hygiene_stays_clean():
    assert write_guard.check_repo_hygiene(str(ROOT)) == []
