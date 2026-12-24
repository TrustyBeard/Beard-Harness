"""Two-step TDD suite for T13 (architect_compiler.py) - red until T13 lands.

Hermetic per ARCHITECTURE.md §6.5/§7: fake chat/run_cmd seams, no network,
no real sleeps; one trivial echo subprocess check for default_run_cmd.
"""
import json
from pathlib import Path

import pytest

import architect_compiler as ac
import config

ARCH_MD = (
    "# Demo\n\n"
    "## Overview\nA demo project.\n\n"
    "## Directory Layout\ncore.py, cli.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\n"
    "def func_a() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)

CLEAN_TEST_SRC = (
    "import core\n\n\n"
    "def test_core_passes():\n"
    "    assert core.func_a() == 1\n"
)


def make_manifest():
    return {
        "project_name": "demo",
        "tickets": [
            {
                "id": "T1",
                "title": "core module",
                "depends_on": [],
                "scope_files": ["core.py", "tests/test_core.py"],
                "spec_refs": ["ARCHITECTURE.md §3"],
                "verify_cmd": ".venv/bin/python -m pytest tests/test_core.py -q",
                "notes": "core.func_a, core.func_b",
            },
            {
                "id": "T2",
                "title": "cli wrapper",
                "depends_on": ["T1"],
                "scope_files": ["cli.py", "tests/test_cli.py"],
                "spec_refs": ["ARCHITECTURE.md §4"],
                "verify_cmd": ".venv/bin/python -m pytest tests/test_cli.py -q",
                "notes": "cli.main",
            },
        ],
    }


class FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0)


class FakeRun:
    def __init__(self, rc=0, out="collected 2 items"):
        self.rc = rc
        self.out = out
        self.calls = []

    def __call__(self, cmd, cwd, timeout=180):
        self.calls.append((cmd, cwd, timeout))
        return self.rc, self.out


def md_fence(body, lang="markdown"):
    return f"```{lang}\n{body}```"


def file_block(path, body):
    return f'<file path="{path}">\n{body}</file>'


def test_system_prompt_constant():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert isinstance(prompt, str) and prompt.strip()
    assert "Systems Architect" in prompt


def test_stage1_sections_constant():
    assert ac.STAGE1_SECTIONS == (
        "Overview",
        "Directory Layout",
        "Data & Schema Contracts",
        "Module Boundaries & Exact Function Signatures",
        "Error Handling & Invariants",
        "Testability Rules",
    )


def test_architecture_prompt_content_and_contract():
    transcript = [{"role": "user", "content": "I want a tiny todo CLI."}]
    prompt = ac.build_architecture_prompt(transcript)
    for name in ac.STAGE1_SECTIONS:
        assert name in prompt
    assert "I want a tiny todo CLI." in prompt
    assert "```markdown" in prompt


def test_tasks_prompt_content_and_contract():
    prompt = ac.build_tasks_prompt(ARCH_MD, "a transcript")
    for field in ("project_name", "depends_on", "scope_files",
                  "spec_refs", "verify_cmd", "notes"):
        assert field in prompt
    assert "```json" in prompt
    assert ".venv/bin/python -m pytest" in prompt
    assert "tests/" in prompt
    assert "a transcript" in prompt


def test_tests_prompt_content_and_contract():
    prompt = ac.build_tests_prompt(ARCH_MD, make_manifest())
    assert "<file path=" in prompt
    assert "tests/" in prompt
    assert "tmp_path" in prompt
    assert "sleep" in prompt
    assert "core.func_a" in prompt


def test_transcript_string_form():
    assert "plain idea text" in ac.build_architecture_prompt("plain idea text")


def test_prompt_determinism():
    transcript = [{"role": "user", "content": "idea"}]
    assert ac.build_architecture_prompt(transcript) == ac.build_architecture_prompt(transcript)
    assert ac.build_tasks_prompt(ARCH_MD, transcript) == ac.build_tasks_prompt(ARCH_MD, transcript)
    manifest = make_manifest()
    assert ac.build_tests_prompt(ARCH_MD, manifest) == ac.build_tests_prompt(ARCH_MD, manifest)


def test_extract_fenced_block_basic():
    text = "prose\n```json\n{\"a\": 1}\n```\ntrailing"
    assert ac.extract_fenced_block(text, "json") == '{"a": 1}\n'


def test_extract_fenced_block_lang_alias_and_none():
    text = "```markdown\n# Doc\n```"
    assert ac.extract_fenced_block(text, "markdown") == "# Doc\n"
    assert ac.extract_fenced_block(text, "md") == "# Doc\n"
    assert ac.extract_fenced_block(text, "json") is None
    assert ac.extract_fenced_block("no fences here", "json") is None


def test_extract_fenced_block_first_wins():
    text = "```json\n1\n```\n```json\n2\n```"
    assert ac.extract_fenced_block(text, "json") == "1\n"


def test_extract_fenced_json():
    assert ac.extract_fenced_json("```json\n{\"k\": 2}\n```") == {"k": 2}
    assert ac.extract_fenced_json("```json\nnot json\n```") is None
    assert ac.extract_fenced_json("```json\n[1, 2]\n```") is None
    assert ac.extract_fenced_json("no fence") is None


def test_extract_file_blocks_basic():
    text = (file_block("tests/test_a.py", "def test_a():\n    assert True\n")
            + file_block("tests/test_b.py", "def test_b():\n    assert True\n"))
    blocks = ac.extract_file_blocks(text)
    assert set(blocks) == {"tests/test_a.py", "tests/test_b.py"}
    assert "assert True" in blocks["tests/test_a.py"]


def test_extract_file_blocks_rejects_bad_paths():
    text = (file_block("/etc/passwd.py", "x = 1\n")
            + file_block("../escape.py", "x = 1\n")
            + file_block("C:\\Windows\\x.py", "x = 1\n")
            + file_block("tests/ok.py", "def test_ok():\n    pass\n"))
    assert set(ac.extract_file_blocks(text)) == {"tests/ok.py"}


def test_extract_file_blocks_duplicate_first_wins():
    text = file_block("tests/test_a.py", "first\n") + file_block("tests/test_a.py", "second\n")
    assert ac.extract_file_blocks(text)["tests/test_a.py"].strip() == "first"


def test_validate_architecture_md_ok():
    assert ac.validate_architecture_md(ARCH_MD) == []


def test_validate_architecture_md_numbered_headings_ok():
    numbered = ARCH_MD.replace("## Overview", "## 1. Overview")
    assert ac.validate_architecture_md(numbered) == []


def test_validate_architecture_md_missing_section():
    broken = ARCH_MD.replace("## Overview\nA demo project.\n", "")
    errs = ac.validate_architecture_md(broken)
    assert any("Overview" in e for e in errs)


def test_validate_architecture_md_empty_section():
    broken = ARCH_MD.replace(
        "## Error Handling & Invariants\nRaise ValueError.",
        "## Error Handling & Invariants\n")
    errs = ac.validate_architecture_md(broken)
    assert any("Error Handling & Invariants" in e for e in errs)


def test_validate_architecture_md_empty_doc():
    assert ac.validate_architecture_md("") != []


def test_validate_manifest_ok():
    assert ac.validate_project_manifest(make_manifest()) == []


def test_validate_manifest_requires_project_name():
    manifest = make_manifest()
    del manifest["project_name"]
    assert any("project_name" in e for e in ac.validate_project_manifest(manifest))
    manifest["project_name"] = "  "
    assert any("project_name" in e for e in ac.validate_project_manifest(manifest))


def test_validate_manifest_tickets_must_be_list():
    errs = ac.validate_project_manifest({"project_name": "x", "tickets": "nope"})
    assert any("tickets" in e for e in errs)


def test_validate_manifest_dep_must_precede():
    manifest = make_manifest()
    manifest["tickets"][0]["depends_on"] = ["T2"]
    errs = ac.validate_project_manifest(manifest)
    assert any("earlier" in e for e in errs)


def test_validate_manifest_unknown_dep():
    manifest = make_manifest()
    manifest["tickets"][1]["depends_on"] = ["T9"]
    assert any("T9" in e for e in ac.validate_project_manifest(manifest))


def test_validate_manifest_scope_overlap():
    manifest = make_manifest()
    manifest["tickets"][1]["scope_files"] = ["core.py", "tests/test_cli.py"]
    assert any("core.py" in e for e in ac.validate_project_manifest(manifest))


def test_validate_manifest_verify_cmd_rules():
    manifest = make_manifest()
    manifest["tickets"][0]["verify_cmd"] = "pytest tests/test_core.py -q"
    assert any("verify_cmd" in e for e in ac.validate_project_manifest(manifest))
    manifest["tickets"][0]["verify_cmd"] = ".venv/bin/python -m pytest tests/test_core.py -k test_a -q"
    errs = ac.validate_project_manifest(manifest)
    assert any("-k" in e for e in errs)
    manifest["tickets"][0]["verify_cmd"] = ".venv/bin/python -m pytest -q"
    assert any("tests/" in e for e in ac.validate_project_manifest(manifest))


def test_validate_manifest_field_types():
    manifest = make_manifest()
    ticket = manifest["tickets"][0]
    del ticket["title"]
    ticket["notes"] = ""
    ticket["spec_refs"] = "ARCHITECTURE.md"
    joined = " | ".join(ac.validate_project_manifest(manifest))
    assert "title" in joined and "notes" in joined and "spec_refs" in joined


def test_validate_manifest_cycle():
    manifest = make_manifest()
    manifest["tickets"][0]["depends_on"] = ["T2"]
    assert any("cycle" in e for e in ac.validate_project_manifest(manifest))


def test_validate_test_source_ok():
    assert ac.validate_test_source(CLEAN_TEST_SRC) == []


def test_validate_test_source_syntax_error():
    errs = ac.validate_test_source("def test Broken(:\n    pass\n")
    assert errs and "syntax" in errs[0].lower()


def test_validate_test_source_rejects_sleep():
    src = "import time\n\n\ndef test_a():\n    time.sleep(1)\n"
    assert any("sleep" in e for e in ac.validate_test_source(src))
    src = "from time import sleep\n\n\ndef test_a():\n    sleep(1)\n"
    assert any("sleep" in e for e in ac.validate_test_source(src))


def test_validate_test_source_rejects_root_paths():
    literals = ('"/home/user/x"', '"~/projects/x"', '"C:\\\\Users\\\\x"',
                '"/Users/x"', '"/root/x"')
    for literal in literals:
        src = f"PATH = {literal}\n\n\ndef test_a():\n    assert PATH\n"
        errs = ac.validate_test_source(src)
        assert any("root path" in e for e in errs), literal


def test_validate_test_source_requires_test_functions():
    errs = ac.validate_test_source("def helper():\n    return 1\n")
    assert any("test_" in e for e in errs)


def test_validate_test_source_empty():
    assert ac.validate_test_source("") != []


def test_default_run_cmd_echo():
    rc, out = ac.default_run_cmd("echo hello", str(Path.cwd()))
    assert rc == 0
    assert "hello" in out


def test_append_queue_entry_new_file(tmp_path):
    q = tmp_path / "projects_queue.json"
    result = ac.append_queue_entry(str(q), "demo", "~/projects/demo", priority=2)
    assert result["duplicate"] is False
    assert len(result["projects"]) == 1
    entry = result["projects"][0]
    assert entry["name"] == "demo" and entry["path"] == "~/projects/demo"
    assert entry["tasks"] == "tasks.json"
    assert entry["priority"] == 2 and entry["allow_expansion"] is False
    data = json.loads(q.read_text(encoding="utf-8"))
    assert len(data["projects"]) == 1
    assert not (tmp_path / "projects_queue.json.tmp").exists()


def test_append_queue_entry_dedupe_and_preserve(tmp_path):
    q = tmp_path / "projects_queue.json"
    ac.append_queue_entry(str(q), "a", "/abs/a")
    result = ac.append_queue_entry(str(q), "b", "/abs/b")
    assert result["duplicate"] is False and len(result["projects"]) == 2
    result = ac.append_queue_entry(str(q), "a2", "/abs/a")
    assert result["duplicate"] is True
    assert len(result["projects"]) == 2


def _stage_replies():
    return [
        md_fence(ARCH_MD),
        md_fence(json.dumps(make_manifest()), lang="json"),
        file_block("tests/test_core.py", CLEAN_TEST_SRC),
    ]


def test_compile_project_success(tmp_path):
    target = tmp_path / "workspace"
    chat = FakeChat(_stage_replies())
    run = FakeRun()
    ok, manifest, errors, written = ac.compile_project(
        {}, [{"role": "user", "content": "demo idea"}], str(target), chat, run)
    assert ok is True and errors == []
    assert manifest["project_name"] == "demo"
    assert (target / "ARCHITECTURE.md").exists()
    tasks = json.loads((target / "tasks.json").read_text(encoding="utf-8"))
    assert tasks["project_name"] == "demo"
    assert (target / "tests" / "test_core.py").exists()
    assert set(written) == {"ARCHITECTURE.md", "tasks.json", "tests/test_core.py"}
    assert len(chat.prompts) == 3
    cmd, cwd, timeout = run.calls[0]
    assert str(target) == cwd
    assert "tests/test_core.py" in cmd


def test_compile_project_stage1_no_fence(tmp_path):
    chat = FakeChat(["just prose, no fence"])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(tmp_path / "w"), chat, FakeRun())
    assert ok is False and manifest is None
    assert errors and errors[0].startswith("stage 1")
    assert written == []
    assert not (tmp_path / "w" / "ARCHITECTURE.md").exists()


def test_compile_project_stage1_invalid_sections(tmp_path):
    chat = FakeChat([md_fence("# Only\n\n## Overview\nthin\n")])
    ok, _, errors, _ = ac.compile_project(
        {}, "idea", str(tmp_path / "w"), chat, FakeRun())
    assert ok is False
    assert any("stage 1" in e for e in errors)


def test_compile_project_stage2_bad_json(tmp_path):
    chat = FakeChat([md_fence(ARCH_MD), md_fence("{not json", lang="json")])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(tmp_path / "w"), chat, FakeRun())
    assert ok is False and manifest is None
    assert errors[0].startswith("stage 2")
    assert written == ["ARCHITECTURE.md"]
    assert (tmp_path / "w" / "ARCHITECTURE.md").exists()


def test_compile_project_stage2_invalid_manifest(tmp_path):
    bad = make_manifest()
    bad["tickets"][1]["scope_files"] = ["core.py", "tests/test_cli.py"]
    chat = FakeChat([md_fence(ARCH_MD), md_fence(json.dumps(bad), lang="json")])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(tmp_path / "w"), chat, FakeRun())
    assert ok is False
    assert any("stage 2" in e for e in errors)
    assert not (tmp_path / "w" / "tasks.json").exists()


def test_compile_project_stage3_invalid_source_not_written(tmp_path):
    replies = _stage_replies()
    replies[2] = file_block("tests/test_bad.py",
                            "import time\n\n\ndef test_a():\n    time.sleep(1)\n")
    target = tmp_path / "w"
    ok, _, errors, written = ac.compile_project(
        {}, "idea", str(target), FakeChat(replies), FakeRun())
    assert ok is False
    assert any("stage 3" in e for e in errors)
    assert not (target / "tests" / "test_bad.py").exists()
    assert (target / "ARCHITECTURE.md").exists()
    assert (target / "tasks.json").exists()


def test_compile_project_stage3_collect_failure_reverts(tmp_path):
    target = tmp_path / "w"
    run = FakeRun(rc=1, out="ERROR: collection failed")
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), FakeChat(_stage_replies()), run)
    assert ok is False
    assert any("stage 3" in e and "collect" in e.lower() for e in errors)
    assert not (target / "tests" / "test_core.py").exists()
    assert (target / "ARCHITECTURE.md").exists()
    assert (target / "tasks.json").exists()


def test_compile_project_chat_exception_propagates(tmp_path):
    def boom(prompt):
        raise RuntimeError("model down")

    with pytest.raises(RuntimeError):
        ac.compile_project({}, "idea", str(tmp_path / "w"), boom, FakeRun())


def test_compile_project_uses_cfg_sanity_cmd(tmp_path):
    run = FakeRun()
    cfg = {"verify": {"sanity_collect_cmd": "custom-collect -q"},
           "runtime": {"cmd_timeout_sec": 42}}
    ac.compile_project(cfg, "idea", str(tmp_path / "w"),
                       FakeChat(_stage_replies()), run)
    cmd, cwd, timeout = run.calls[0]
    assert cmd.startswith("custom-collect -q")
    assert str(tmp_path / "w") == cwd
    assert timeout == 42


# --- T46 (red): synthetic-fixture enforcement in validate_test_source -------
# All violation strings below are CONSTRUCTED from safe fragments so this
# file itself never trips the repo hygiene scanners (T45 §15.4 / T46 §15.4).

_T46_SK_BODY = "a1B2c3D4e5F6g7H8i9J0"
_T46_GHP_BODY = "0123456789abcdef0123456789abcdef012"


def test_validate_test_source_rejects_secret_literals():
    src = 'T = "sk-' + _T46_SK_BODY + '"\n\n\ndef test_a():\n    assert T\n'
    errs = ac.validate_test_source(src)
    assert any("secret" in e for e in errs), errs
    assert any("concatenation" in e for e in errs), errs
    assert not any(_T46_SK_BODY in e for e in errs), "secrets are masked"
    src = 'G = "ghp_' + _T46_GHP_BODY + '"\n\n\ndef test_a():\n    assert G\n'
    errs = ac.validate_test_source(src)
    assert any("secret" in e for e in errs), errs
    assert not any(_T46_GHP_BODY in e for e in errs), "secrets are masked"


def test_validate_test_source_rejects_non_generic_paths_with_guidance():
    src = 'P = "/ho' + 'me/alice/private"\n\n\ndef test_a():\n    assert P\n'
    errs = ac.validate_test_source(src)
    assert any("root path" in e for e in errs), errs
    assert any("concatenation" in e for e in errs), errs


def test_validate_test_source_accepts_synthetic_fixtures():
    # Regression pin: synthetic construction must never be over-rejected.
    src = ('P = "/ho" + "me/alice/x"\n'
           'T = "sk-" + "a" * 20\n'
           'W = "C:" + chr(92) + "Users" + chr(92) + "x"\n'
           '\n\n'
           'def test_a():\n'
           '    assert P and T and W\n')
    assert ac.validate_test_source(src) == []


def test_find_hygiene_literals_flags_raw_and_passes_synthetic():
    raw = 'P = "/ho' + 'me/alice/x"\nT = "sk-' + _T46_SK_BODY + '"\n'
    findings = ac.find_hygiene_literals(raw)
    kinds = sorted(kind for _ln, kind, _txt in findings)
    assert kinds == ["home", "secret"], findings
    secret_txt = [txt for _ln, kind, txt in findings if kind == "secret"]
    assert secret_txt and _T46_SK_BODY not in secret_txt[0]
    syn = 'P = "/ho" + "me/alice/x"\nT = "sk-" + "a" * 20\n'
    assert ac.find_hygiene_literals(syn) == []
    kw = 'MSG = "never hardcode root/' + 'home/alice paths"\n'
    assert ac.find_hygiene_literals(kw) == []