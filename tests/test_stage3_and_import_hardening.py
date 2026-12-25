"""Two-Step TDD suite for T64 - committed red up-front; stays red until the
Stage-3 import/compile hardening + global thermal guard land in
architect_compiler.py / dashboard.py.

Covers (ARCHITECTURE.md §8.2 item 3 / §13.3 / §14.17,
HARNESS_ARCHITECTURE.md §24):
  A. Stage 3 one-shot format-repair retry: a first reply that wraps the
     tests in markdown fences (no <file path=...> blocks) triggers exactly
     one corrective re-ask carrying the verbatim output-contract note;
     the retry's valid <file path="tests/..."> XML recovers the compile
  B. Existing-tests continuation fallback: with existing_context set and
     Stage 3 still emitting no <file> blocks (the retry seam raises), the
     compile succeeds when the manifest's verify_cmd tests/test_*.py files
     already exist on disk and pass --collect-only - the suite is preserved
     untouched; B2 pins that the fallback never fires when no referenced
     test exists on disk or collection fails
  C. Stage 3 one-shot validate_test_source repair retry: hygiene/safety
     findings go back to the model verbatim and a clean tmp_path rewrite
     recovers the compile; C2 a raising retry degrades to the original
     validation errors
  D. build_repo_map skips .venv/venv/env/__pycache__/node_modules/
     .pytest_cache/.mypy_cache/.git/.harness_backups while indexing the
     project's own .py files
  E. detect_harness_self_target requires ALL three sentinels - an external
     project sharing a helper module name (boa.py alone) is never a
     self-target
  F. Thermal guard: every compile LLM call runs _guard_thermal (injected
     seam recorder; the Stage-1 heading-repair retry included), the lazy
     harness.thermal_guard arm resolves through harness, and
     dashboard._planner_chat_completion - the single chokepoint every
     dashboard LLM call funnels through - guards every call

Hermetic per ARCHITECTURE.md §6.5/§7: fake chat/run_cmd seams; zero real
sleeps (the thermal seam recorders never cool anything). Fixture strings
are safe fragments so the T45/T46 hygiene gates stay green.
"""
import json

import architect_compiler as ac
import dashboard
import harness


ARCH_MD = (
    "# Demo\n\n"
    "## Overview\nA demo project.\n\n"
    "## Directory Layout\napp.py, tests/\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\n"
    "def run() -> str: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)

# A valid Stage-3 test module: tmp_path fixture + synthetic concatenation
# (the T46-safe shape validate_test_source demands).
GOOD_TEST_SRC = (
    "def test_ok(tmp_path):\n"
    "    P = \"/ho\" + \"me/user/x\"\n"
    "    assert P.endswith(\"x\")\n"
)

# A Stage-3 test module carrying both hygiene violations: a bare
# time.sleep() call and a root-path string literal (the generic "user"
# name keeps this fixture file itself hygiene-clean).
BAD_TEST_SRC = (
    "import time\n"
    "\n"
    "\n"
    "def test_bad():\n"
    "    P = \"/home/user/x\"\n"
    "    time.sleep(0.01)\n"
    "    assert P\n"
)

_SENTINELS = ("boa.py", "architect_compiler.py", "server_ctl.py")


class FakeChat:
    """Pops one reply per call; an Exception reply is raised (seam failure)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def md_fence(body, lang="markdown"):
    return f"```{lang}\n{body}```"


def file_block(path, body):
    return f'<file path="{path}">\n{body}</file>'


def make_manifest():
    return {
        "project_name": "demo",
        "tickets": [{
            "id": "T1",
            "title": "demo module",
            "depends_on": [],
            "scope_files": ["app.py", "tests/test_app.py"],
            "spec_refs": [],
            "notes": "app.run returns a greeting",
            "verify_cmd": ".venv/bin/python -m pytest "
                          "tests/test_app.py -q",
        }],
    }


def stage_replies(*stage3_replies):
    return [
        md_fence(ARCH_MD),
        md_fence(json.dumps(make_manifest()), lang="json"),
        *stage3_replies,
    ]


def fake_run(rc=0, out="collected 1 item"):
    def run(cmd, cwd, timeout=180):
        return rc, out
    return run


# --- A: Stage-3 one-shot format-repair retry --------------------------------


def test_stage3_format_repair_retry_recovers(tmp_path):
    target = tmp_path / "proj"
    fenced = "```python\ndef test_app(tmp_path):\n    assert True\n```\n"
    chat = FakeChat(stage_replies(
        fenced,
        file_block("tests/test_app.py", GOOD_TEST_SRC),
    ))
    ok, _manifest, errors, written = ac.compile_project(
        {}, "build a demo", str(target), chat, run_cmd=fake_run())
    assert ok is True
    assert errors == []
    assert (target / "tests" / "test_app.py").is_file()
    assert "tests/test_app.py" in written
    # exactly one corrective re-ask, carrying the verbatim output contract
    repairs = [p for p in chat.prompts
               if "REPAIR NOTE" in p and "markdown fences" in p]
    assert len(repairs) == 1
    assert ('Output ONLY <file path="tests/test_xxx.py">...</file> '
            "XML blocks (no markdown fences).") in repairs[0]


# --- B: existing-tests continuation fallback --------------------------------


def test_stage3_continuation_fallback_preserves_existing_tests(tmp_path):
    target = tmp_path / "proj"
    tests_dir = target / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_app.py").write_text(
        "def test_app():\n    assert True\n", encoding="utf-8")
    chat = FakeChat(stage_replies(
        "the suite already exists, nothing new here",
        RuntimeError("seam failure"),
    ))
    ok, _manifest, errors, written = ac.compile_project(
        {}, "continue the demo", str(target), chat, run_cmd=fake_run(),
        existing_context={"architecture_md": "# old\n"})
    assert ok is True
    assert errors == []
    # the preserved suite was never rewritten by this compile
    assert (tests_dir / "test_app.py").read_text(encoding="utf-8") == \
        "def test_app():\n    assert True\n"
    assert written == ["ARCHITECTURE.md", "tasks.json"]


def test_stage3_continuation_fallback_never_fires_without_a_suite(tmp_path):
    # (1) no referenced test file on disk -> the original Stage-3 failure
    target = tmp_path / "proj"
    target.mkdir(parents=True)
    chat = FakeChat(stage_replies("nothing new", "still nothing"))
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "continue", str(target), chat, run_cmd=fake_run(),
        existing_context={"architecture_md": "# old\n"})
    assert ok is False
    assert errors == [
        "stage 3: model reply contains no <file path=...> blocks"]

    # (2) referenced test exists but --collect-only fails -> original failure
    target2 = tmp_path / "proj2"
    (target2 / "tests").mkdir(parents=True)
    (target2 / "tests" / "test_app.py").write_text(
        "def test_app():\n    assert True\n", encoding="utf-8")
    chat2 = FakeChat(stage_replies("nothing new", "still nothing"))
    ok2, _m2, errors2, _w2 = ac.compile_project(
        {}, "continue", str(target2), chat2,
        run_cmd=fake_run(rc=1, out="collection error"),
        existing_context={"architecture_md": "# old\n"})
    assert ok2 is False
    assert errors2 == [
        "stage 3: model reply contains no <file path=...> blocks"]


# --- C: Stage-3 validate_test_source repair retry ---------------------------


def test_stage3_validate_repair_retry_rewrites_offending_file(tmp_path):
    target = tmp_path / "proj"
    chat = FakeChat(stage_replies(
        file_block("tests/test_app.py", BAD_TEST_SRC),
        file_block("tests/test_app.py", GOOD_TEST_SRC),
    ))
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "build a demo", str(target), chat, run_cmd=fake_run())
    assert ok is True
    assert errors == []
    on_disk = (target / "tests" / "test_app.py").read_text(encoding="utf-8")
    assert on_disk == GOOD_TEST_SRC
    repairs = [p for p in chat.prompts
               if "REPAIR NOTE" in p and "failed test validation" in p]
    assert len(repairs) == 1
    # the exact validate_test_source findings ride back to the model
    assert "tests/test_app.py" in repairs[0]
    assert "sleep() calls are forbidden" in repairs[0]
    assert "hardcoded root path literal" in repairs[0]


def test_stage3_validate_repair_retry_seam_failure_keeps_errors(tmp_path):
    target = tmp_path / "proj"
    chat = FakeChat(stage_replies(
        file_block("tests/test_app.py", BAD_TEST_SRC),
        RuntimeError("seam failure"),
    ))
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "build a demo", str(target), chat, run_cmd=fake_run())
    assert ok is False
    assert len(errors) == 1
    assert errors[0].startswith("stage 3: tests/test_app.py: ")
    assert "sleep() calls are forbidden" in errors[0]
    assert "hardcoded root path literal" in errors[0]
    assert not (target / "tests" / "test_app.py").exists()


# --- D: clean AST repo map ---------------------------------------------------


def test_build_repo_map_skips_venv_and_cache_directories(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "mod.py").write_text(
        "def helper(a, b):\n    return a + b\n", encoding="utf-8")
    for junk in (".venv", "venv", "env", "__pycache__", "node_modules",
                 ".pytest_cache", ".mypy_cache", ".git", ".harness_backups"):
        d = root / junk
        d.mkdir(parents=True)
        (d / "junk.py").write_text("def junk_fn():\n    pass\n",
                                   encoding="utf-8")
    m = ac.build_repo_map(str(root))
    assert "pkg/mod.py: def helper(a, b)" in m
    assert "junk_fn" not in m
    assert ".venv" not in m
    assert "__pycache__" not in m
    assert "node_modules" not in m


# --- E: all-sentinel self-target detection ----------------------------------


def test_detect_harness_self_target_requires_all_sentinels(tmp_path):
    assert ac.detect_harness_self_target(str(tmp_path)) is False
    for name in _SENTINELS[:1]:
        (tmp_path / name).write_text("# helper\n", encoding="utf-8")
    assert ac.detect_harness_self_target(str(tmp_path)) is False
    for name in _SENTINELS[1:2]:
        (tmp_path / name).write_text("# x\n", encoding="utf-8")
    assert ac.detect_harness_self_target(str(tmp_path)) is False
    for name in _SENTINELS[2:]:
        (tmp_path / name).write_text("# x\n", encoding="utf-8")
    assert ac.detect_harness_self_target(str(tmp_path)) is True
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ac.detect_harness_self_target(str(empty)) is False
    assert ac.detect_harness_self_target(str(empty),
                                         project_name="beard-harness") is True


# --- F: thermal guard on every LLM call --------------------------------------


def test_compile_runs_thermal_guard_before_every_llm_call(tmp_path,
                                                          monkeypatch):
    target = tmp_path / "proj"
    calls = []
    monkeypatch.setattr(ac, "thermal_guard", lambda cfg: calls.append(cfg),
                        raising=False)
    # the first Stage-1 reply misses one required heading, so the T56
    # heading-repair retry fires too: all four compile call sites run
    partial = ARCH_MD.replace("## Testability Rules", "## Old Heading")
    chat = FakeChat([
        md_fence(partial),
        md_fence(ARCH_MD),
        md_fence(json.dumps(make_manifest()), lang="json"),
        file_block("tests/test_app.py", GOOD_TEST_SRC),
    ])
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "build a demo", str(target), chat, run_cmd=fake_run())
    assert ok is True
    assert errors == []
    assert len(calls) == 4  # stage 1 + stage 1 repair + stage 2 + stage 3
    assert all(c == {} for c in calls)


def test_guard_thermal_resolves_harness_seam_when_none_injected(monkeypatch):
    seen = []
    monkeypatch.setattr(harness, "thermal_guard", lambda cfg: seen.append(cfg))
    monkeypatch.setattr(ac, "thermal_guard", None, raising=False)
    cfg = {"thermal": {"enabled": False}}
    ac._guard_thermal(cfg)
    assert seen == [cfg]


def test_dashboard_planner_chat_runs_thermal_guard(monkeypatch):
    seen = []
    monkeypatch.setattr(dashboard, "thermal_guard",
                        lambda cfg: seen.append(cfg), raising=False)
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role, **kw: None)
    monkeypatch.setattr(
        dashboard, "resolve_endpoint",
        lambda cfg, role: ("http://127.0.0.1:9/v1/chat/completions", "m"))

    def fake_chat(url, model, messages, temperature=None, timeout=None,
                  **kw):
        return "reply"

    monkeypatch.setattr(dashboard, "chat_completion", fake_chat)
    cfg = {"thermal": {"enabled": True}}
    out = dashboard._planner_chat_completion(
        cfg, [{"role": "user", "content": "hi"}])
    assert out == "reply"
    assert seen == [cfg]