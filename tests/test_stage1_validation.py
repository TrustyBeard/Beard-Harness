"""Two-step TDD suite for T48 - Stage 1 ARCHITECTURE.md validation fixes.

Root cause under test: the non-greedy fence regex cut the Stage-1 model
reply at the first INNER code fence, so ARCHITECTURE.md documents that
contain nested fences (file trees, JSON examples - ubiquitous in real
architecture docs) lost every section after the first inner fence and
failed with raw "missing section" dumps. Covered here: nested-fence-aware
extraction (extract_markdown_document), truncation detection with
plain-English guidance, the configurable runtime.stage1_max_tokens key
with a signature-checked passthrough in dashboard._planner_chat_completion,
extend-mode prompt wording, and continuation-mode preservation of existing
sections inside the isolated agent/compile-* worktree (real git, following
tests/test_continuation.py). Hermetic per ARCHITECTURE.md §6.5/§7: fake
chat/run_cmd seams elsewhere; all fixture strings are safe fragments so
the T45/T46 hygiene gates stay green.
"""
import copy
import json
import subprocess
import sys
from pathlib import Path

import architect_compiler as ac
import config
import dashboard

_LEGACY_ALPHA = "LEGACY-ALPHA-SECTION-MARKER"
_LEGACY_BETA = "LEGACY-BETA-SECTION-MARKER"
_BASE_MARKER = "BASE-LAYER-MARKER"
_HARNESS_MARKER = "HARNESS-LAYER-MARKER"
_COLLECT_CFG = {"verify": {"sanity_collect_cmd":
                           sys.executable + " -m pytest --collect-only -q"}}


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
    """Complete six-section document with bare headings, no inner fences."""
    return ("# Demo\n\n"
            "## Overview\nA demo project.\n\n"
            "## Directory Layout\ncore.py, cli.py\n\n"
            "## Data & Schema Contracts\nNone.\n\n"
            "## Module Boundaries & Exact Function Signatures\n"
            "def func_a() -> int: ...\n\n"
            "## Error Handling & Invariants\nRaise ValueError.\n\n"
            "## Testability Rules\ntmp_path only, no sleeps.\n")


def _nested_fence_reply():
    """The exact Stage-1 failure shape: ONE ```markdown block whose
    Directory Layout section holds an inner bare fence (file tree) and
    whose Data section holds an inner ```json fence."""
    return ("```markdown\n"
            "# Demo\n\n"
            "## Overview\nA demo project.\n\n"
            "## Directory Layout\n"
            "```\n"
            "core.py\n"
            "cli.py\n"
            "```\n"
            "\n"
            "## Data & Schema Contracts\n"
            "```json\n"
            '{"a": 1}\n'
            "```\n"
            "\n"
            "## Module Boundaries & Exact Function Signatures\n"
            "def func_a() -> int: ...\n\n"
            "## Error Handling & Invariants\nRaise ValueError.\n\n"
            "## Testability Rules\ntmp_path only, no sleeps.\n"
            "```\n")


# --- Stage-1 prompt contract ------------------------------------------------


def test_stage1_prompt_mandates_six_exact_names():
    prompt = ac.build_architecture_prompt("idea")
    for name in ac.STAGE1_SECTIONS:
        assert name in prompt
    assert "```markdown" in prompt
    assert "exactly these six level-2 sections" in prompt


def test_stage1_prompt_extend_mode_wording():
    ctx = {"architecture_md": "# Old\n\n## Legacy Section\nstuff\n"}
    prompt = ac.build_architecture_prompt("idea", existing_context=ctx)
    assert "at least these six level-2 sections" in prompt
    assert "exactly these six level-2 sections" not in prompt
    assert "# Old" in prompt  # existing content still carried into the prompt


# --- validator tolerance (pins: bare + numbered variants accepted) ---------


def test_validate_accepts_bare_and_numbered_variants():
    assert ac.validate_architecture_md(_six_bare()) == []
    numbered = (_six_bare()
                .replace("## Overview", "## 1. Overview")
                .replace("## Directory Layout", "## 2) Directory Layout")
                .replace("## Data & Schema Contracts",
                         "## 3 Data & Schema Contracts")
                .replace("## Module Boundaries & Exact Function Signatures",
                         "## 4. Module Boundaries & Exact Function Signatures")
                .replace("## Error Handling & Invariants",
                         "## 5) Error Handling & Invariants")
                .replace("## Testability Rules", "## 6. Testability Rules"))
    assert ac.validate_architecture_md(numbered) == []


def test_validate_rejects_missing_section():
    broken = _six_bare().replace(
        "## Testability Rules\ntmp_path only, no sleeps.\n", "")
    errs = ac.validate_architecture_md(broken)
    assert any("Testability Rules" in e for e in errs)


# --- nested-fence-aware extraction (the T48 root cause) ---------------------


def test_nested_fenced_document_extracts_fully():
    doc, truncated = ac.extract_markdown_document(_nested_fence_reply())
    assert truncated is False
    assert doc is not None
    assert "core.py" in doc and '{"a": 1}' in doc
    assert ac.validate_architecture_md(doc) == []


def test_unclosed_fence_flags_truncation():
    raw = "```markdown\n# Demo\n\n## Overview\nA demo.\n"
    doc, truncated = ac.extract_markdown_document(raw)
    assert truncated is True
    assert doc is not None and "## Overview" in doc


def test_no_fence_returns_none():
    assert ac.extract_markdown_document("just prose, no fence") == (None, False)
    assert ac.extract_markdown_document(None) == (None, False)


# --- truncation detection + plain-English guidance (compile_project) --------


def test_compile_truncation_plain_english_guidance(tmp_path):
    chat = FakeChat(["```markdown\n# Demo\n\n## Overview\nA demo.\n"])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(tmp_path / "w"), chat, fake_run())
    assert ok is False and manifest is None and written == []
    assert errors and errors[0].startswith("stage 1")
    joined = " ".join(errors)
    assert "cut off" in joined
    assert "stage1_max_tokens" in joined
    assert not (tmp_path / "w" / "ARCHITECTURE.md").exists()


def test_compile_nested_fences_full_pipeline(tmp_path):
    target = tmp_path / "w"
    chat = FakeChat([_nested_fence_reply(), _stage2_reply(), _stage3_reply()])
    ok, manifest, errors, written = ac.compile_project(
        {}, "idea", str(target), chat, fake_run())
    assert ok is True, errors
    doc = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert ac.validate_architecture_md(doc) == []
    assert "core.py" in doc  # inner-fence content survived extraction
    assert manifest["project_name"] == "demo"
    assert set(written) >= {"ARCHITECTURE.md", "tasks.json",
                            "tests/test_core.py"}


# --- runtime.stage1_max_tokens config key + signature-checked passthrough ---


def test_stage1_max_tokens_config_key():
    default = config.DEFAULT_CONFIG["stage1_max_tokens"]
    assert default >= 32768
    assert config._validate_config(copy.deepcopy(config.DEFAULT_CONFIG)) == []
    cfg = {"stage1_max_tokens": default}
    assert config.get_stage1_max_tokens(cfg) == default
    assert config.get_stage1_max_tokens({"runtime": {}}) == 32768
    assert config.get_stage1_max_tokens({}) == 32768
    bad = copy.deepcopy(config.DEFAULT_CONFIG)
    bad["stage1_max_tokens"] = "huge"
    assert "stage1_max_tokens" in " | ".join(config._validate_config(bad))
    bad2 = copy.deepcopy(config.DEFAULT_CONFIG)
    bad2["stage1_max_tokens"] = 0
    assert "stage1_max_tokens" in " | ".join(config._validate_config(bad2))


def test_planner_passthrough_max_tokens(monkeypatch):
    seen = {}

    class KwChat:
        def __call__(self, url, model, messages, temperature=1.0,
                     timeout=1800, max_tokens=None):
            seen["max_tokens"] = max_tokens
            return "ok"

    class PlainChat:
        def __call__(self, url, model, messages, temperature=1.0,
                     timeout=1800):
            seen["plain"] = True
            return "ok"

    cfg = {"roles": {"planner_and_triage": {"temperature": 0.35}},
           "runtime": {"chat_timeout_sec": 60}}
    monkeypatch.setattr(dashboard, "ensure_server", lambda c, r: None)
    monkeypatch.setattr(dashboard, "resolve_endpoint",
                        lambda c, r: ("http://x/v1/chat/completions", "m"))
    msgs = [{"role": "user", "content": "hi"}]

    monkeypatch.setattr(dashboard, "chat_completion", KwChat())
    assert dashboard._planner_chat_completion(cfg, msgs) == "ok"
    assert seen["max_tokens"] == config.DEFAULT_CONFIG["stage1_max_tokens"]

    seen.clear()
    cfg40 = {"roles": cfg["roles"], "runtime": {"chat_timeout_sec": 60},
             "stage1_max_tokens": 40000}
    dashboard._planner_chat_completion(cfg40, msgs)
    assert seen["max_tokens"] == 40000

    seen.clear()
    monkeypatch.setattr(dashboard, "chat_completion", PlainChat())
    assert dashboard._planner_chat_completion(cfg, msgs) == "ok"
    assert seen.get("plain") is True and "max_tokens" not in seen


# --- continuation preservation inside the isolated worktree (real git) ------


def _legacy_target(tmp_path):
    target = tmp_path / "proj"
    target.mkdir()
    legacy = ("# Legacy\n\n## " + _LEGACY_ALPHA + "\nOld alpha rules.\n\n"
              "## " + _LEGACY_BETA + "\nOld beta rules.\n")
    (target / "ARCHITECTURE.md").write_text(legacy, encoding="utf-8")
    (target / "BASE_ARCHITECTURE.md").write_text(_BASE_MARKER + "\n",
                                                 encoding="utf-8")
    (target / "HARNESS_ARCHITECTURE.md").write_text(_HARNESS_MARKER + "\n",
                                                    encoding="utf-8")
    # Mirror the real target's ignore list so the post-merge
    # `git worktree remove` is not blocked by untracked backup/cache dirs.
    (target / ".gitignore").write_text(
        ".harness_backups/\n.worktrees/\n.pytest_cache/\n__pycache__/\n",
        encoding="utf-8")
    return target, legacy


def _preserving_reply():
    """Model reply that preserves the legacy sections AND the six required
    ones, with an inner fence inside Directory Layout (nested-fence shape)."""
    return ("```markdown\n"
            "# Demo\n\n"
            "## Overview\nA demo project.\n\n"
            "## Directory Layout\n"
            "```\ncore.py\ncli.py\n```\n"
            "\n"
            "## Data & Schema Contracts\nNone.\n\n"
            "## Module Boundaries & Exact Function Signatures\n"
            "def func_a() -> int: ...\n\n"
            "## Error Handling & Invariants\nRaise ValueError.\n\n"
            "## Testability Rules\ntmp_path only, no sleeps.\n\n"
            "## " + _LEGACY_ALPHA + "\nOld alpha rules.\n\n"
            "## " + _LEGACY_BETA + "\nOld beta rules.\n"
            "```\n")


def test_continuation_preserves_existing_sections_in_worktree(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target, _legacy = _legacy_target(tmp_path)
    chat = FakeChat([_preserving_reply(), _stage2_reply(), _stage3_reply()])
    out = ac.compile_project_continuation(_COLLECT_CFG, "idea",
                                          str(target), chat)
    assert out["ok"], out
    assert out["mode"] == "worktree" and out["merged"] is True
    merged_doc = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert _LEGACY_ALPHA in merged_doc and _LEGACY_BETA in merged_doc
    assert ac.validate_architecture_md(merged_doc) == []
    # Layer files are never modified by a compile (they live in the harness
    # repo; the target's own copies stay byte-identical).
    assert ((target / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")
            == _BASE_MARKER + "\n")
    assert ((target / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
            == _HARNESS_MARKER + "\n")
    assert ".harness_backups/compile-" in (out["backup_dir"] or "")
    assert out["worktree_path"]
    assert not Path(out["worktree_path"]).exists()  # cleaned after merge


def test_continuation_stage1_truncation_leaves_source_untouched(tmp_path):
    target, legacy = _legacy_target(tmp_path)
    chat = FakeChat(["```markdown\n# Demo\n\n## Overview\nA demo.\n"])
    out = ac.compile_project_continuation(_COLLECT_CFG, "idea",
                                          str(target), chat)
    assert out["ok"] is False and out["merged"] is False
    assert out["errors"] and out["errors"][0].startswith("stage 1")
    joined = " ".join(out["errors"])
    assert "cut off" in joined and "stage1_max_tokens" in joined
    # Source checkout untouched: the failure happened in the worktree.
    assert (target / "ARCHITECTURE.md").read_text(encoding="utf-8") == legacy
    assert ((target / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")
            == _BASE_MARKER + "\n")
    assert not (target / "tests" / "test_core.py").exists()


# --- T49: failed compiles leave no worktree/branch debris (real git) ---------


def _branch_exists(target, branch):
    probe = subprocess.run(["git", "rev-parse", "--verify", "--quiet",
                            f"refs/heads/{branch}"], cwd=str(target),
                           capture_output=True)
    return probe.returncode == 0


def _six_fenced():
    """_six_bare wrapped in one clean ```markdown fence (no inner fences) so
    Stage-1 extraction succeeds and a later stage is what fails."""
    return "```markdown\n" + _six_bare() + "```"


def test_stage1_failure_removes_worktree_and_empty_branch(tmp_path):
    target, legacy = _legacy_target(tmp_path)
    chat = FakeChat(["```markdown\n# Demo\n\n## Overview\nA demo.\n"])
    out = ac.compile_project_continuation(_COLLECT_CFG, "idea",
                                          str(target), chat)
    assert out["ok"] is False and out["errors"][0].startswith("stage 1")
    assert out["worktree_path"]
    assert not Path(out["worktree_path"]).exists()
    assert not _branch_exists(target, out["branch"])
    # The failed compile never touched the source checkout.
    assert (target / "ARCHITECTURE.md").read_text(encoding="utf-8") == legacy


def test_stage2_failure_removes_worktree_and_empty_branch(tmp_path):
    target, _legacy = _legacy_target(tmp_path)
    chat = FakeChat([_six_fenced(), "```json\n{\"tickets\": [broken```"])
    out = ac.compile_project_continuation(_COLLECT_CFG, "idea",
                                          str(target), chat)
    assert out["ok"] is False and out["errors"][0].startswith("stage 2")
    assert out["worktree_path"]
    assert not Path(out["worktree_path"]).exists()
    assert not _branch_exists(target, out["branch"])


def test_stage3_failure_removes_worktree_and_empty_branch(tmp_path):
    target, _legacy = _legacy_target(tmp_path)
    chat = FakeChat([_six_fenced(), _stage2_reply(), "no file blocks here"])
    out = ac.compile_project_continuation(_COLLECT_CFG, "idea",
                                          str(target), chat)
    assert out["ok"] is False and out["errors"][0].startswith("stage 3")
    assert out["worktree_path"]
    assert not Path(out["worktree_path"]).exists()
    assert not _branch_exists(target, out["branch"])


def test_cleanup_failed_worktree_helper_branch_semantics():
    calls = []

    def make_run(count_out):
        def run(cmd, cwd=None, timeout=180):
            calls.append(list(cmd))
            if cmd[:3] == ["git", "rev-list", "--count"]:
                return 0, count_out
            return 0, "ok"
        return run

    wt = "/src/.worktrees/agent-compile-x"
    br = "agent/compile-x"
    ac._cleanup_failed_worktree("/src", wt, br, make_run("0"))
    assert ["git", "worktree", "remove", "--force", wt] in calls
    assert ["git", "branch", "-D", br] in calls

    calls.clear()
    ac._cleanup_failed_worktree("/src", wt, br, make_run("3"))
    assert ["git", "worktree", "remove", "--force", wt] in calls
    assert not any(c[:2] == ["git", "branch"] for c in calls)

    calls.clear()
    ac._cleanup_failed_worktree("/src", None, None, make_run("0"))
    assert calls == []  # in-place mode: nothing to clean

    def boom(cmd, cwd=None, timeout=180):
        raise RuntimeError("git exploded")

    ac._cleanup_failed_worktree("/src", wt, br, boom)  # must not raise


def test_example_config_includes_stage1_max_tokens():
    example = (Path(__file__).resolve().parents[1]
               / "harness_config.example.json")
    data = json.loads(example.read_text(encoding="utf-8"))
    assert data["stage1_max_tokens"] == 32768