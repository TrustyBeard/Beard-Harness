"""T71 red suite: Cline-style chunked file reading + surgical search/replace
patch editing (ARCHITECTURE.md §21, HARNESS_ARCHITECTURE.md §30).

Two-Step TDD: committed red before harness.EDIT_BLOCK_RE / CHUNK_LINE_THRESHOLD /
CHUNK_CONTEXT_MARGIN / _chunk_threshold / _symbol_index chunked prompt windows,
the apply_file_blocks problems_out edit support, architect_compiler.
chunked_section_slice + the studio_context_block / compile_project_continuation
wiring land in the green phase.

Sections: A <edit> patching, B chunked prompt windows, C studio/continuation
section slicing, D backward compatibility + execute_ticket integration.
All LLM/server/git seams are injected via monkeypatch; worktrees are tmp_path
dirs; no network, no GPU, no real sleeps.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

import config
import harness


def _cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions", "model": "local-model"},
        "roles": {
            "implementer": {"managed_by_harness": True,
                            "managed": {"port": 8081, "engine_config": "g.json"},
                            "url": "http://impl/v1/chat/completions", "model": "impl-model",
                            "temperature": 0.7, "reasoning_effort": "medium"},
            "planner_and_triage": {"managed_by_harness": True,
                                   "managed": {"port": 8080, "engine_config": "q.json"},
                                   "url": "http://plan/v1/chat/completions", "model": "plan-model",
                                   "temperature": 0.35, "reasoning_effort": "high"},
            "deep_audit": {"managed_by_harness": True,
                           "managed": {"port": 8081, "engine_config": "ga.json"},
                           "url": "http://audit/v1/chat/completions", "model": "audit-model",
                           "temperature": 0.7, "reasoning_effort": "high"},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 2},
        "schedule": {"cutoff": "23:59", "max_ticket_passes": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 15, "hard_cooldown_sec": 45,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800, "result_head": 1000,
                     "result_tail": 2000, "doc_head": 9000},
        "context": {"default_docs": ["ARCHITECTURE.md"], "extra_context_globs": [],
                    "repo_map": {"enabled": False, "max_chars": 12000,
                                 "include_globs": ["*.py"], "exclude_dirs": [".venv"]}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "dashboard": {"host": "127.0.0.1", "port": 8090},
        "state_file": ".harness_state.json",
    }
    for section, kv in over.items():
        cfg[section].update(kv)
    return cfg
def _ticket(tid="T9", scope=("mod.py",), verify=None, notes="Implement VALUE in mod.py", deps=()):
    verify = verify or ".venv/bin/python -m pytest tests/test_%s.py -q" % tid.lower()
    return {"id": tid, "title": "title " + tid, "status": "pending",
            "depends_on": list(deps), "scope_files": list(scope),
            "spec_refs": ["ARCHITECTURE.md §3"], "notes": notes, "verify_cmd": verify}


def _wt(tmp_path, name="wt"):
    wt = tmp_path / name
    (wt / "tests").mkdir(parents=True)
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    return wt


class FakeRunCmd:
    """Stand-in for harness.run_cmd: records calls, scripts verify/git."""

    def __init__(self, verify_cmd, regression_cmd=None, verify=None, regression=None):
        self.verify_cmd = verify_cmd
        self.regression_cmd = regression_cmd
        self.verify_script = verify
        self.regression_script = regression
        self.calls = []
        self.commits = []
        self.staged = False

    def _next(self, script, default):
        if script is None:
            return default
        if isinstance(script, tuple):
            return script
        if isinstance(script, list) and script:
            return script.pop(0) if len(script) > 1 else script[0]
        return default

    def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
        c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        self.calls.append(c)
        if c == self.verify_cmd:
            return self._next(self.verify_script, (0, "1 passed in 0.01s\n"))
        if self.regression_cmd is not None and c == self.regression_cmd:
            return self._next(self.regression_script, (1, "1 passed in 0.01s\n"))
        if c.startswith("git add"):
            self.staged = True
            return (0, "")
        if c.startswith("git diff --cached --quiet"):
            return (1, "") if self.staged else (0, "")
        if c.startswith("git commit"):
            self.commits.append(c)
            self.staged = False
            return (0, "")
        return (0, "")


class FakeChat:
    """Stand-in for harness.chat_completion; records every call."""

    def __init__(self, replies=None, router=None):
        self.calls = []
        self.replies = list(replies or [])
        self.router = router

    def __call__(self, url, model, messages, temperature=1.0, timeout=1800):
        self.calls.append({"url": url, "model": model, "messages": messages,
                           "temperature": temperature})
        if self.router is not None:
            out = self.router(messages, len(self.calls))
            if out is not None:
                return out
        if self.replies:
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ""


@pytest.fixture
def _seams(monkeypatch):
    """Patch harness LLM/server seams + deterministic clock (starts 00:00).

    Opt-in (NOT autouse): the clock patch replaces datetime.datetime
    globally, which would break architect_compiler._utc_stamp (it passes
    timezone.utc positionally) in the continuation tests.
    """
    import datetime as dt

    log = {"events": []}
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: log["events"].append(("ensure", role)))
    monkeypatch.setattr(harness, "note_ticket_completed",
                        lambda: log["events"].append(("note",)))
    monkeypatch.setattr(harness, "stop_active_server",
                        lambda cfg: log["events"].append(("stop",)))

    RealDateTime = dt.datetime  # capture the real class BEFORE patching

    class Clock:
        hour = 0
        minute = 0

        @staticmethod
        def now():
            return RealDateTime(2000, 1, 1, Clock.hour, Clock.minute)

    monkeypatch.setattr(harness.datetime, "datetime", Clock)
    log["clock"] = Clock
    return log
# ---------------------------------------------------------------------------
# fixtures: oversized sources
# ---------------------------------------------------------------------------

def _big_py(n=450):
    """450-line source: ALPHA line 1, def alpha_func line 50,
    class BetaClass line 200, TAIL_202..TAIL_450 at the end."""
    lines = ["ALPHA = 1"]
    for i in range(2, 50):
        lines.append("FILL_%03d = %d" % (i, i))
    lines.append("def alpha_func(x):")
    lines.append("    return x")
    for i in range(52, 200):
        lines.append("FILL_%03d = %d" % (i, i))
    lines.append("class BetaClass:")
    lines.append("    pass")
    for i in range(202, n + 1):
        lines.append("TAIL_%03d = %d" % (i, i))
    return "\n".join(lines) + "\n"


def _big_arch_md():
    """449-line architecture doc: '## Overview' line 3 (A_LINE_004..199),
    '## Second' line 200 (B_LINE_201..449)."""
    lines = ["# Big Arch", "", "## Overview"]
    for i in range(4, 200):
        lines.append("A_LINE_%03d = %d" % (i, i))
    lines.append("## Second")
    for i in range(201, 450):
        lines.append("B_LINE_%03d = %d" % (i, i))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Section A: <edit> search/replace patching in apply_file_blocks
# ---------------------------------------------------------------------------

def test_edit_unique_match_applies(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\nOTHER = 2\n", encoding="utf-8")
    problems = []
    resp = ('<edit path="mod.py">\n<search>\nVALUE: int = 1\n</search>\n'
            "<replace>\nVALUE: int = 2\n</replace>\n</edit>")
    written = harness.apply_file_blocks(wt, resp, {"mod.py"}, problems_out=problems)
    assert written == ["mod.py"]
    assert problems == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 2\nOTHER = 2\n"


def test_edit_zero_match_safe_rejection(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\nOTHER = 2\n", encoding="utf-8")
    problems = []
    resp = '<edit path="mod.py"><search>NOPE = 9</search><replace>X = 1</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"mod.py"}, problems_out=problems)
    assert written == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\nOTHER = 2\n"
    assert len(problems) == 1
    assert "not found" in problems[0]
    assert "mod.py" in problems[0]


def test_edit_ambiguous_match_safe_rejection(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("DUP = 1\nMID = 2\nDUP = 1\n", encoding="utf-8")
    problems = []
    resp = '<edit path="mod.py"><search>DUP = 1</search><replace>DUP = 2</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"mod.py"}, problems_out=problems)
    assert written == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == "DUP = 1\nMID = 2\nDUP = 1\n"
    assert len(problems) == 1
    assert "ambiguous" in problems[0]
    assert "2" in problems[0]


def test_edit_empty_search_rejected(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    problems = []
    resp = '<edit path="mod.py"><search></search><replace>X = 1</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"mod.py"}, problems_out=problems)
    assert written == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"
    assert len(problems) == 1
    assert "empty" in problems[0]
def test_edit_path_traversal_rejected(tmp_path):
    wt = _wt(tmp_path)
    resp = '<edit path="../evil.py"><search>x</search><replace>y</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"../evil.py"})
    assert written == []
    assert not (tmp_path / "evil.py").exists()


def test_edit_path_not_allowed_rejected(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (wt / "other.py").write_text("X = 1\n", encoding="utf-8")
    resp = '<edit path="other.py"><search>X = 1</search><replace>X = 2</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"mod.py"})
    assert written == []
    assert (wt / "other.py").read_text(encoding="utf-8") == "X = 1\n"


def test_edit_syntax_gate_reverts(tmp_path):
    wt = _wt(tmp_path)
    original = "VALUE: int = 1\nOTHER = 2\n"
    (wt / "mod.py").write_text(original, encoding="utf-8")
    problems = []
    resp = ('<edit path="mod.py"><search>VALUE: int = 1</search>'
            "<replace>def broken(:</replace></edit>")
    written = harness.apply_file_blocks(wt, resp, {"mod.py"}, problems_out=problems)
    assert written == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == original  # never corrupted
    assert len(problems) == 1
    assert "not valid Python" in problems[0]


def test_edit_json_gate(tmp_path):
    wt = _wt(tmp_path)
    (wt / "cfg.json").write_text('{"a": 1}\n', encoding="utf-8")
    problems = []
    bad = '<edit path="cfg.json"><search>{"a": 1}</search><replace>{"a": </replace></edit>'
    written = harness.apply_file_blocks(wt, bad, {"cfg.json"}, problems_out=problems)
    assert written == []
    assert (wt / "cfg.json").read_text(encoding="utf-8") == '{"a": 1}\n'
    assert len(problems) == 1
    assert "JSON" in problems[0]
    good = '<edit path="cfg.json"><search>{"a": 1}</search><replace>{"a": 2}</replace></edit>'
    written = harness.apply_file_blocks(wt, good, {"cfg.json"})
    assert written == ["cfg.json"]
    assert (wt / "cfg.json").read_text(encoding="utf-8") == '{"a": 2}\n'


def test_edit_non_python_ungated(tmp_path):
    wt = _wt(tmp_path)
    (wt / "notes.md").write_text("# Title\nbody\n", encoding="utf-8")
    resp = '<edit path="notes.md"><search># Title</search><replace># Title v2</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"notes.md"})
    assert written == ["notes.md"]
    assert (wt / "notes.md").read_text(encoding="utf-8") == "# Title v2\nbody\n"
def test_edit_sequential_multi_edit_same_file(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
    resp = ('<edit path="mod.py"><search>A = 1</search><replace>A = 2</replace></edit>'
            '<edit path="mod.py"><search>A = 2</search><replace>A = 3</replace></edit>')
    written = harness.apply_file_blocks(wt, resp, {"mod.py"})
    assert written == ["mod.py"]
    # the second search matches the FIRST edit's replace output (sequential buffer)
    assert (wt / "mod.py").read_text(encoding="utf-8") == "A = 3\nB = 2\n"


def test_edit_atomic_per_file(tmp_path):
    wt = _wt(tmp_path)
    original = "DUP = 1\nMID = 2\nDUP = 1\n"
    (wt / "mod.py").write_text(original, encoding="utf-8")
    (wt / "other.py").write_text("X = 1\n", encoding="utf-8")
    problems = []
    resp = ('<edit path="mod.py"><search>DUP = 1</search><replace>DUP = 2</replace></edit>'
            '<edit path="mod.py"><search>MID = 2</search><replace>MID = 3</replace></edit>'
            '<file path="other.py">\nX = 9\n</file>')
    written = harness.apply_file_blocks(wt, resp, {"mod.py", "other.py"},
                                        problems_out=problems)
    # the ambiguous first edit discards mod.py's whole buffer; other.py still writes
    assert written == ["other.py"]
    assert (wt / "mod.py").read_text(encoding="utf-8") == original
    assert (wt / "other.py").read_text(encoding="utf-8") == "X = 9\n"
    assert any("ambiguous" in p for p in problems)


def test_edit_mixed_file_and_edit_blocks(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (wt / "other.py").write_text("X = 1\n", encoding="utf-8")
    resp = ('<file path="mod.py">\nVALUE: int = 9\n</file>\n'
            '<edit path="other.py"><search>X = 1</search><replace>X = 2</replace></edit>')
    written = harness.apply_file_blocks(wt, resp, {"mod.py", "other.py"})
    assert set(written) == {"mod.py", "other.py"}
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 9\n"
    assert (wt / "other.py").read_text(encoding="utf-8") == "X = 2\n"


def test_edit_problems_default_none(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("DUP = 1\nDUP = 1\n", encoding="utf-8")
    # frozen 3-arg call shape: no problems_out, no crash on a rejected edit
    resp = '<edit path="mod.py"><search>DUP = 1</search><replace>DUP = 2</replace></edit>'
    written = harness.apply_file_blocks(wt, resp, {"mod.py"})
    assert written == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == "DUP = 1\nDUP = 1\n"


def test_edit_whitespace_normalization(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\nOTHER = 2\n", encoding="utf-8")
    # one leading/trailing newline inside the tags is normalized away
    resp = ('<edit path="mod.py">\n<search>\nVALUE: int = 1\n</search>\n'
            "<replace>\nVALUE: int = 2\n</replace>\n</edit>")
    written = harness.apply_file_blocks(wt, resp, {"mod.py"})
    assert written == ["mod.py"]
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 2\nOTHER = 2\n"


# ---------------------------------------------------------------------------
# Section B: chunked line-window prompts for > threshold-line files
# ---------------------------------------------------------------------------

def test_ticket_prompt_chunks_large_file(tmp_path):
    wt = _wt(tmp_path)
    (wt / "big.py").write_text(_big_py(), encoding="utf-8")
    t = _ticket(scope=("big.py",))
    msgs = harness.build_ticket_prompt(_cfg(), wt, t)
    user = msgs[-1]["content"]
    system = msgs[0]["content"]
    assert 'lines="1-400"' in user
    assert "1| ALPHA = 1" in user
    assert "400| TAIL_400 = 400" in user
    assert "401| " not in user          # window stops at the threshold
    assert '<file path="big.py">\n' not in user   # no full-blob tag
    assert '<symbols path="big.py">' in user
    assert "L50: def alpha_func" in user
    assert "L200: class BetaClass" in user
    assert "<edit path=" in system      # chunked-mode edit instruction


def test_ticket_prompt_small_file_frozen(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    t = _ticket()
    msgs = harness.build_ticket_prompt(_cfg(), wt, t)
    user = msgs[-1]["content"]
    assert '<file path="mod.py">' in user
    assert "VALUE: int = 1" in user
    assert "<symbols" not in user
    assert "<edit path=" not in msgs[0]["content"]  # default mode stays frozen
def test_ticket_prompt_new_file_frozen(tmp_path):
    wt = _wt(tmp_path)
    t = _ticket(scope=("fresh.py",))
    msgs = harness.build_ticket_prompt(_cfg(), wt, t)
    assert "# New file" in msgs[-1]["content"]
    assert "<symbols" not in msgs[-1]["content"]


def test_ticket_prompt_threshold_override(tmp_path):
    wt = _wt(tmp_path)
    body = "\n".join("L%02d = %d" % (i, i) for i in range(1, 21)) + "\n"
    (wt / "mid.py").write_text(body, encoding="utf-8")
    t = _ticket(scope=("mid.py",))
    msgs = harness.build_ticket_prompt(_cfg(context={"chunk_lines": 10}), wt, t)
    assert 'lines="1-10"' in msgs[-1]["content"]
    # the same file is full-blob under the frozen default threshold
    msgs2 = harness.build_ticket_prompt(_cfg(), wt, t)
    assert '<file path="mid.py">' in msgs2[-1]["content"]


def test_substep_prompt_range_window(tmp_path):
    wt = _wt(tmp_path)
    (wt / "big.py").write_text(_big_py(), encoding="utf-8")
    substep = {"id": "T9_s1", "instruction": "tune the middle",
               "files": ["big.py"], "line_range": "lines 100-140"}
    msgs = harness.build_substep_prompt(_cfg(), wt, _ticket(), substep)
    user = msgs[-1]["content"]
    assert 'lines="40-200"' in user      # 100-60 .. 140+60
    assert "40| FILL_040 = 40" in user
    assert "100| FILL_100 = 100" in user
    assert "200| class BetaClass:" in user
    assert "300| " not in user
    assert "<edit path=" in msgs[0]["content"]


def test_substep_prompt_big_file_no_range(tmp_path):
    wt = _wt(tmp_path)
    (wt / "big.py").write_text(_big_py(), encoding="utf-8")
    substep = {"id": "T9_s1", "instruction": "do X", "files": ["big.py"],
               "line_range": ""}
    msgs = harness.build_substep_prompt(_cfg(), wt, _ticket(), substep)
    assert 'lines="1-400"' in msgs[-1]["content"]


def test_substep_prompt_small_file_frozen(tmp_path):
    # mirrors the frozen test_context_decomposition minimal-slice pin
    wt = _wt(tmp_path)
    (wt / "src").mkdir()
    (wt / "src" / "a.py").write_text("A_CONTENT = 1\n", encoding="utf-8")
    substep = {"id": "T9_s1", "instruction": "parse the input lines",
               "files": ["src/a.py"], "line_range": "lines 5-9"}
    msgs = harness.build_substep_prompt(_cfg(), wt, _ticket(), substep)
    user = msgs[1]["content"]
    assert "A_CONTENT" in user
    assert "lines 5-9" in user
    assert '<file path="src/a.py">' in user
    assert "<symbols" not in user


def test_substep_prompt_bare_numeric_range(tmp_path):
    wt = _wt(tmp_path)
    (wt / "big.py").write_text(_big_py(), encoding="utf-8")
    substep = {"id": "T9_s1", "instruction": "tune", "files": ["big.py"],
               "line_range": "1-10"}
    msgs = harness.build_substep_prompt(_cfg(), wt, _ticket(), substep)
    assert 'lines="1-70"' in msgs[-1]["content"]  # max(1, 1-60) .. min(450, 10+60)
# ---------------------------------------------------------------------------
# Section C: studio + continuation section slicing for oversized architecture
# ---------------------------------------------------------------------------

def test_chunked_section_slice_verbatim_small():
    import architect_compiler as ac
    text = "# Doc\n\n## Overview\nshort body\n"
    assert ac.chunked_section_slice(text) == text
    assert ac.chunked_section_slice(None) is None


def test_chunked_section_slice_large():
    import architect_compiler as ac
    out = ac.chunked_section_slice(_big_arch_md())
    assert "<architecture_index>" in out
    assert "L3: ## Overview" in out
    assert "L200: ## Second" in out
    assert "omitted" in out                       # per-section truncation marker
    assert "## Overview" in out                   # heading lines survive
    assert "A_LINE_004" in out                    # first body lines survive
    assert "A_LINE_100" not in out                # deep section body is sliced
    assert "B_LINE_449" not in out                # tail of the last section is sliced
    assert "B_LINE_201" in out                    # first body line of '## Second'


def test_studio_context_block_large_arch(tmp_path):
    import architect_compiler as ac
    target = tmp_path / "proj"
    target.mkdir()
    (target / "ARCHITECTURE.md").write_text(_big_arch_md(), encoding="utf-8")
    out = ac.studio_context_block(str(target))
    assert out
    assert "<architecture_index>" in out
    assert "A_LINE_100" not in out
    assert "B_LINE_449" not in out
    assert len(out) <= ac.STUDIO_CONTEXT_CLIP     # budget still respected


def test_studio_context_block_small_arch_frozen(tmp_path):
    import architect_compiler as ac
    target = tmp_path / "proj"
    target.mkdir()
    (target / "ARCHITECTURE.md").write_text("# arch\nsmall body\n", encoding="utf-8")
    out = ac.studio_context_block(str(target))
    assert "small body" in out                    # verbatim slice, no index
    assert "<architecture_index>" not in out


def _arch_replies(manifest):
    arch_md = (
        "## Overview\nA demo.\n\n## Directory Layout\ncore.py\n\n"
        "## Data & Schema Contracts\nNone.\n\n"
        "## Module Boundaries & Exact Function Signatures\ndef f() -> int: ...\n\n"
        "## Error Handling & Invariants\nRaise ValueError.\n\n"
        "## Testability Rules\ntmp_path only, no sleeps.\n"
    )
    return ["```markdown\n" + arch_md + "```",
            "```json\n" + json.dumps(manifest) + "```",
            '<file path="tests/test_new.py">\ndef test_new():\n    assert True\n</file>']


def test_continuation_chunks_large_arch(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    import architect_compiler as ac
    target = tmp_path / "proj"
    target.mkdir()
    (target / "ARCHITECTURE.md").write_text(_big_arch_md(), encoding="utf-8")
    new_manifest = {"project_name": "new", "tickets": [{
        "id": "T10", "title": "new ticket", "depends_on": [],
        "scope_files": ["new.py"], "spec_refs": [],
        "verify_cmd": ".venv/bin/python -m pytest tests/test_new.py -q",
        "notes": "new.f"}]}
    prompts = []
    replies = iter(_arch_replies(new_manifest))

    def chat(prompt):
        prompts.append(prompt)
        return next(replies)

    out = ac.compile_project_continuation(
        {"verify": {"sanity_collect_cmd": f"{sys.executable} -m pytest --collect-only -q"}},
        "idea", str(target), chat)
    assert out["ok"], out
    assert any("<architecture_index>" in p for p in prompts)
    assert not any("A_LINE_100" in p for p in prompts)
    assert not any("B_LINE_449" in p for p in prompts)
# ---------------------------------------------------------------------------
# Section D: backward compatibility + execute_ticket integration
# ---------------------------------------------------------------------------

def test_file_blocks_backward_compat_mirror(tmp_path):
    wt = _wt(tmp_path)
    allowed = {"mod.py"}
    resp = ('<think>hmm let me think</think>\n'
            '<file path="mod.py">\nVALUE: int = 1\n</file>\n'
            '<file path="evil.py">\nx = 1\n</file>')
    written = harness.apply_file_blocks(wt, resp, allowed)
    assert written == ["mod.py"]
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"
    assert not (wt / "evil.py").exists()
    written = harness.apply_file_blocks(wt, '<file path="../evil.py">\nx = 1\n</file>',
                                        {"../evil.py"})
    assert written == []
    assert not (tmp_path / "evil.py").exists()
    written = harness.apply_file_blocks(wt, "```python\nVALUE2: int = 2\n```", {"mod.py"})
    assert written == ["mod.py"]
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE2: int = 2\n"


def test_execute_ticket_edit_hunk_integration(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    (wt / "big.py").write_text(_big_py(), encoding="utf-8")
    t = _ticket(scope=("big.py",))
    fake = FakeRunCmd(t["verify_cmd"],
                      verify=[(1, "1 failed in 0.01s\n"), (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=['<edit path="big.py"><search>ALPHA = 1</search>'
                             "<replace>ALPHA = 2</replace></edit>"])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is True, detail
    assert "ALPHA = 2" in (wt / "big.py").read_text(encoding="utf-8")
    assert attempts[0]["passed"] is True
    assert t["verify_cmd"] in fake.calls          # verify actually ran


def test_execute_ticket_ambiguous_edit_retry(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    body = "ALPHA = 1\n" + "".join("F_%03d = %d\n" % (i, i) for i in range(2, 300)) \
        + "ALPHA = 1\n"
    (wt / "mod.py").write_text(body, encoding="utf-8")
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"],
                      verify=[(1, "1 failed in 0.01s\n"), (0, "1 passed in 0.01s\n")])
    chat = FakeChat(replies=[
        '<edit path="mod.py"><search>ALPHA = 1</search><replace>ALPHA = 2</replace></edit>',
        '<edit path="mod.py"><search>F_002 = 2</search><replace>F_002 = 3</replace></edit>'])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is True, detail
    assert len(attempts) == 2
    assert attempts[0]["passed"] is False
    assert "ambiguous" in attempts[0]["output"]   # plain-English problem folded in
    assert attempts[1]["passed"] is True
    assert "F_002 = 3" in (wt / "mod.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Section E: green-phase coverage drivers (frozen-behavior branches)
# ---------------------------------------------------------------------------

def test_edit_noop_rejected(tmp_path):
    wt = _wt(tmp_path)
    (wt / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    problems = []
    resp = ('<edit path="mod.py"><search>VALUE: int = 1</search>'
            "<replace>VALUE: int = 1</replace></edit>")
    written = harness.apply_file_blocks(wt, resp, {"mod.py"}, problems_out=problems)
    assert written == []
    assert (wt / "mod.py").read_text(encoding="utf-8") == "VALUE: int = 1\n"
    assert len(problems) == 1
    assert "no change" in problems[0]


def test_ticket_prompt_chunked_broken_symbols(tmp_path):
    wt = _wt(tmp_path)
    lines = _big_py().splitlines()
    lines[4] = "def broken(:"   # syntax error -> symbol index degrades to []
    (wt / "big.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    t = _ticket(scope=("big.py",))
    msgs = harness.build_ticket_prompt(_cfg(), wt, t)
    user = msgs[-1]["content"]
    assert 'lines="1-400"' in user      # the window still renders
    assert "<symbols" not in user       # broken source -> no symbol index


def _stub_substep_seams(monkeypatch, verify_rc=1):
    monkeypatch.setattr(harness, "ensure_server", lambda cfg, role, **kw: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "thermal_guard", lambda cfg: None)
    monkeypatch.setattr(harness, "runtime_stop_requested", lambda cfg=None: False)
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda wt, ticket, timeout=180: (verify_rc, "1 failed in 0.01s"))
    monkeypatch.setattr(harness, "commit_scope",
                        lambda wt, ticket, message=None, timeout=180,
                        manifest_data=None, result_summary="": (True, "ok"))
    monkeypatch.setattr(harness, "run_cmd", lambda *a, **kw: (0, ""))


def test_run_substeps_edit_rejection_folds_problems(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch)
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "feature.py").write_text("DUP = 1\nDUP = 1\n", encoding="utf-8")
    step = {"id": "T9_s1", "instruction": "patch", "files": ["src/feature.py"],
            "line_range": ""}
    ticket = _ticket()
    ticket["scope_files"] = ["src/feature.py"]
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: '<edit path="src/feature.py">'
                        "<search>DUP = 1</search><replace>DUP = 2</replace></edit>")
    ok, detail, attempts = harness._run_substeps(_cfg(), tmp_path, ticket, [step])
    assert ok is False
    assert any("ambiguous" in a["output"] for a in attempts)
    assert (tmp_path / "src" / "feature.py").read_text(
        encoding="utf-8") == "DUP = 1\nDUP = 1\n"


def test_run_substeps_no_blocks_folds_generic(tmp_path, monkeypatch):
    _stub_substep_seams(monkeypatch)
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "feature.py").write_text("A = 1\n", encoding="utf-8")
    step = {"id": "T9_s1", "instruction": "do",
            "files": ["src/feature.py", "src/extra.py"], "line_range": ""}
    ticket = _ticket()
    ticket["scope_files"] = ["src/feature.py", "src/extra.py"]
    monkeypatch.setattr(harness, "chat_completion", lambda *a, **kw: "no blocks here")
    ok, detail, attempts = harness._run_substeps(_cfg(), tmp_path, ticket, [step])
    assert ok is False
    assert any("no valid <file> blocks" in a["output"] for a in attempts)


def test_execute_ticket_no_blocks_message(tmp_path, _seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = FakeRunCmd(t["verify_cmd"], verify=(0, "1 passed in 0.01s\n"))
    chat = FakeChat(replies=["Sorry, I cannot help with that."])
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1})
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False
    assert len(attempts) == 1
    assert "<file" in attempts[0]["output"]


def test_chunked_section_slice_no_headings():
    import architect_compiler as ac
    text = "\n".join("plain line %03d" % i for i in range(1, 402)) + "\n"
    out = ac.chunked_section_slice(text)
    assert "<architecture_index>\n</architecture_index>" in out  # empty index
    assert "plain line 001" in out
    assert "plain line 041" not in out
    assert "omitted" in out