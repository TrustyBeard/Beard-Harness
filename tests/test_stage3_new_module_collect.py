"""Two-Step TDD suite for T63 - committed red up-front; stays red until the
Stage-3 brand-new-module stub guard + lazy-import prompt rule land in
architect_compiler.py.

Covers (ARCHITECTURE.md §8.2 item 3 / §14.16, HARNESS_ARCHITECTURE.md §23):
  A. build_tests_prompt carries the brand-new-module lazy-import rule
     (brand-new / <repo_map> / inside the test_*() / --collect-only pins)
  B. prompt determinism guard - the rule is additive, frozen pins intact
  C. compile_project succeeds at Stage 3 when a ticket scopes a brand-new
     module (studio_flow.py) and the generated test imports it at top
     level: the collect check runs against a temporary empty stub and no
     stub file remains on disk afterwards
  D. real-collect integration: sys.executable -m pytest --collect-only
     passes with the stub in place (test_stage1_validation precedent)
  E. an import of a module NOT in scope_files still fails Stage 3
     (rc != 0): revert + no stub debris + the scoped stub existed only
     during the collect call
  F. existing scope files are never stubbed or clobbered
  G. skip branches: tests/ paths, non-.py paths and target-escaping paths
     are never stubbed
  H. a syntax-error test file fails Stage 3 before any stub is created

Hermetic per ARCHITECTURE.md §6.5/§7: fake chat/run_cmd seams; the two
real-collect probes follow the tests/test_stage1_validation.py
_COLLECT_CFG precedent (sys.executable, tmp_path targets only). All
fixture strings are safe fragments so the T45/T46 hygiene gates stay
green.
"""
import json
import sys
from pathlib import Path

import architect_compiler as ac

ARCH_MD = (
    "# Demo\n\n"
    "## Overview\nA demo project.\n\n"
    "## Directory Layout\nstudio_flow.py, tests/\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\n"
    "def run() -> str: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)

_COLLECT_CFG = {"verify": {"sanity_collect_cmd":
                           sys.executable + " -m pytest --collect-only -q"}}


class FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0)


def md_fence(body, lang="markdown"):
    return f"```{lang}\n{body}```"


def file_block(path, body):
    return f'<file path="{path}">\n{body}</file>'


def make_manifest():
    return {
        "project_name": "demo",
        "tickets": [{
            "id": "T1",
            "title": "studio flow module",
            "depends_on": [],
            "scope_files": ["studio_flow.py", "tests/test_studio_flow.py"],
            "spec_refs": [],
            "notes": "studio_flow.run returns a greeting",
            "verify_cmd": ".venv/bin/python -m pytest "
                          "tests/test_studio_flow.py -q",
        }],
    }


def top_level_import_src():
    """Red-phase test module with a TOP-LEVEL import of the new module."""
    return ("import studio_flow\n"
            "\n"
            "\n"
            "def test_stub_collects():\n"
            "    assert studio_flow is not None\n")


def stage_replies(src=None):
    return [
        md_fence(ARCH_MD),
        md_fence(json.dumps(make_manifest()), lang="json"),
        file_block("tests/test_studio_flow.py",
                   src if src is not None else top_level_import_src()),
    ]


def fake_run(rc=0, out="collected 1 item"):
    def run(cmd, cwd, timeout=180):
        return rc, out
    return run


# --- A: the lazy-import prompt rule ----------------------------------------


def test_tests_prompt_has_brand_new_module_import_rule():
    prompt = ac.build_tests_prompt(ARCH_MD, make_manifest())
    assert "brand-new" in prompt
    assert "<repo_map>" in prompt
    assert "inside the test_*()" in prompt
    assert "--collect-only" in prompt


# --- B: determinism guard (rule is additive) --------------------------------


def test_tests_prompt_determinism_with_rule():
    first = ac.build_tests_prompt(ARCH_MD, make_manifest())
    second = ac.build_tests_prompt(ARCH_MD, make_manifest())
    assert first == second


# --- C: fake-run stub lifecycle ---------------------------------------------


def test_compile_stubs_brand_new_module_during_collect(tmp_path):
    target = tmp_path / "w"
    seen = {}

    def run(cmd, cwd, timeout=180):
        stub = Path(cwd) / "studio_flow.py"
        seen["stub_during"] = stub.is_file()
        seen["stub_empty"] = stub.read_text() if stub.is_file() else None
        return 0, "collected 1 item"

    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), FakeChat(stage_replies()), run)
    assert ok is True, errors
    assert manifest["project_name"] == "demo"
    assert seen["stub_during"] is True
    assert seen["stub_empty"] == ""
    assert not (target / "studio_flow.py").exists()
    assert "studio_flow.py" not in written
    assert (target / "tests" / "test_studio_flow.py").exists()
    assert "tests/test_studio_flow.py" in written


# --- D: real-collect integration --------------------------------------------


def test_real_collect_only_passes_with_stub(tmp_path):
    target = tmp_path / "w"
    ok, _manifest, errors, written = ac.compile_project(
        _COLLECT_CFG, "idea", str(target), FakeChat(stage_replies()))
    assert ok is True, errors
    assert not (target / "studio_flow.py").exists()
    assert (target / "tests" / "test_studio_flow.py").exists()
    assert "tests/test_studio_flow.py" in written


# --- E: unknown module still fails Stage 3 -----------------------------------


def test_unknown_module_import_still_fails_collect(tmp_path):
    target = tmp_path / "w"
    src = ("import studio_flow\n"
           "import ghost_module\n"
           "\n"
           "\n"
           "def test_stub_collects():\n"
           "    assert studio_flow is not None\n")
    seen = {}

    def run(cmd, cwd, timeout=180):
        seen["stub_during"] = (Path(cwd) / "studio_flow.py").is_file()
        seen["ghost_during"] = (Path(cwd) / "ghost_module.py").exists()
        return ac.default_run_cmd(cmd, cwd, timeout)

    ok, _manifest, errors, _written = ac.compile_project(
        _COLLECT_CFG, "idea", str(target), FakeChat(stage_replies(src)), run)
    assert ok is False
    assert any("stage 3" in e and "collect" in e for e in errors)
    assert seen["stub_during"] is True
    assert seen["ghost_during"] is False
    assert not (target / "studio_flow.py").exists()
    assert not (target / "ghost_module.py").exists()
    assert not (target / "tests" / "test_studio_flow.py").exists()


# --- F: existing files are never stubbed or clobbered ------------------------


def test_existing_scope_module_is_never_stubbed(tmp_path):
    target = tmp_path / "w"
    target.mkdir(parents=True)
    (target / "studio_flow.py").write_text("KEEP = 1\n", encoding="utf-8")
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "idea", str(target), FakeChat(stage_replies()), fake_run())
    assert ok is True, errors
    assert (target / "studio_flow.py").read_text(
        encoding="utf-8") == "KEEP = 1\n"


# --- G: skip branches (tests/, non-.py, escaping paths) ----------------------


def test_stub_guard_skips_tests_nonpy_and_escaping_paths(tmp_path):
    target = tmp_path / "w"
    target.mkdir(parents=True)
    (target / "existing.py").write_text("KEEP = 2\n", encoding="utf-8")
    manifest = make_manifest()
    manifest["tickets"][0]["scope_files"] = [
        "tests/helper.py", "data.json", "../escape.py", "existing.py",
        "studio_flow.py", "tests/test_studio_flow.py",
    ]
    seen = {}

    def run(cmd, cwd, timeout=180):
        root = Path(cwd)
        seen["helper"] = (root / "tests" / "helper.py").exists()
        seen["data"] = (root / "data.json").exists()
        seen["escape"] = (root.parent / "escape.py").exists()
        seen["existing_during"] = (root / "existing.py").read_text(
            encoding="utf-8")
        return 0, "collected 1 item"

    ok, _manifest, errors, _written = ac.compile_project(
        {}, "idea", str(target),
        FakeChat([md_fence(ARCH_MD),
                  md_fence(json.dumps(manifest), lang="json"),
                  file_block("tests/test_studio_flow.py",
                             top_level_import_src())]),
        run)
    assert ok is True, errors
    assert seen["helper"] is False
    assert seen["data"] is False
    assert seen["escape"] is False
    assert seen["existing_during"] == "KEEP = 2\n"
    assert not (target / "tests" / "helper.py").exists()
    assert not (target / "data.json").exists()
    assert not (target.parent / "escape.py").exists()
    assert (target / "existing.py").read_text(
        encoding="utf-8") == "KEEP = 2\n"


# --- H: syntax-error path never leaves stub debris ---------------------------


def test_syntax_error_test_file_fails_stage3_without_stub_debris(tmp_path):
    target = tmp_path / "w"
    replies = [
        md_fence(ARCH_MD),
        md_fence(json.dumps(make_manifest()), lang="json"),
        file_block("tests/test_broken.py", "def test_broken(:\n    pass\n"),
    ]
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "idea", str(target), FakeChat(replies), fake_run())
    assert ok is False
    assert any("stage 3" in e and "syntax error" in e for e in errors)
    assert not (target / "tests" / "test_broken.py").exists()
    assert not (target / "studio_flow.py").exists()