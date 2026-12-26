"""T66 red suite: repo cleanup - the superseded seed upgrade spec is gone
and the cleanup invariants are pinned (ARCHITECTURE.md §0, §17.2).

Two-Step TDD: committed red before HARNESS_UPGRADE_SPEC.md is removed and
the ARCHITECTURE.md intro loses its dangling spec reference. Audit proof
for safe deletion: harness.extract_doc_paths exists-guards missing
spec-ref docs (build_ticket_prompt reads a spec-ref doc only when the
path exists) and config.validate_manifest performs no file-existence
checks, so the 9 historical T1-T7-era spec_refs in tasks.json remain
valid provenance metadata - this suite pins that the manifest stays
clean after the removal.

Self-exclusion: this file documents the removed filename, so the
live-reference scan skips itself; tasks.json is excluded by design
(historical spec_refs provenance, see above).
"""
import json
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parent.parent
_SPEC_FILE = "HARNESS_UPGRADE_SPEC.md"
_NEEDLE = "HARNESS_UPGRADE_SPEC"


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_upgrade_spec_removed():
    assert not (ROOT / _SPEC_FILE).exists(), (
        "%s is superseded by ARCHITECTURE.md §1-§17 and must be removed"
        % _SPEC_FILE)


def test_architecture_md_has_no_dangling_spec_ref():
    assert _NEEDLE not in _read("ARCHITECTURE.md"), (
        "ARCHITECTURE.md intro still cites the removed seed spec")


def test_no_live_references_to_upgrade_spec():
    targets = sorted(ROOT.glob("*.py")) + sorted((ROOT / "tests").glob("*.py"))
    for name in ("README.md", "CONTRIBUTING.md", "HARNESS_ARCHITECTURE.md",
                 "BASE_ARCHITECTURE.md", "BASE_VISION.md",
                 "CUSTOM_ARCHITECTURE.md", "examples/sample_morning_report.md",
                 "examples/smoke_test_spec.md", "examples/smoke_test_tasks.json"):
        targets.append(ROOT / name)
    self_path = Path(__file__).resolve()
    bad = []
    for path in targets:
        if path.resolve() == self_path:
            continue  # this file documents the removed name by design
        if _NEEDLE in path.read_text(encoding="utf-8"):
            bad.append(path.name)
    # tasks.json is excluded on purpose: its T1-T7-era spec_refs are
    # historical provenance and extract_doc_paths tolerates missing docs.
    assert not bad, "live references remain: %s" % bad


def test_manifest_valid_after_cleanup():
    data = json.loads(_read("tasks.json"))
    assert config.validate_manifest(data) == []


def test_examples_trio_intact():
    for name in ("sample_morning_report.md", "smoke_test_spec.md",
                 "smoke_test_tasks.json"):
        assert (ROOT / "examples" / name).is_file(), name


def test_bootstrap_files_untouched():
    for name in (".gitignore", "conftest.py", "pytest.ini"):
        assert (ROOT / name).is_file(), name


def test_cline_prompt_md_kept():
    # D1 keep: the CLINE_PROMPT format name is live in runtime strings
    # (harness handoff, visual_qa remediation report, dashboard i18n) and
    # examples/sample_morning_report.md references the file itself.
    assert (ROOT / "CLINE_PROMPT.md").is_file()


def test_setup_sh_registered_root_file():
    # T68 (§18): the root bootstrap script is a recognized, documented root
    # file - it exists and ARCHITECTURE.md names it.
    assert (ROOT / "setup.sh").is_file(), "root setup.sh missing (T68)"
    assert "setup.sh" in _read("ARCHITECTURE.md"), (
        "ARCHITECTURE.md must document the root setup.sh bootstrap script")