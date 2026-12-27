"""T61 tests: dashboard cache memoization, GPU TTL cache, import
consolidation, stage-builder de-dup, the native stdlib trace coverage
gate, the mechanical red-first pre-ticket gate, worktree venv-link
dedup, docs sync, and tasks.json manifest status sync.

Two-Step TDD: this file is committed RED before any implementation
lands. Groups:
  A. index_html() module-level memoization (byte-identical output)
  B. get_gpu_info() 5s TTL cache on the runner=None path only
  C. consolidation of the lazy `import architect_compiler as _ac` sites
  D. _compile_context_blocks de-dup across the three stage builders
  E. config enforce_line_coverage default + bool validation
  F. harness native trace coverage gate (+ helpers + execute_ticket wiring)
  G. tasks.json manifest status sync (historical pendings -> done)
  H. harness mechanical red-first pre-ticket gate
  I. harness main() redundant venv symlink removal
  J. docs sync (ARCHITECTURE.md §1/§7, HARNESS_ARCHITECTURE.md §14)

Determinism: no sleeps, no network, no real GPU; git fixtures run in
tmp_path repos; every expensive seam is injected (coverage_runner /
run_scoped_verify / _line_coverage_gate / _red_first_precheck).
"""
import copy
import inspect
import json
import os
import subprocess
import types
from pathlib import Path

import pytest

import architect_compiler
import config
import dashboard
import harness

ROOT = Path(__file__).resolve().parent.parent
REAL_RUNNER = harness.run_cmd
GOOD_REPLY = '<file path="mod.py">\nVALUE: int = 1\nEXTRA: int = 2\n</file>\n'
HISTORICAL_PENDING = ("T8", "T9", "T10", "T11", "T12", "T14",
                      "T16", "T17", "T18", "T19", "T20")


@pytest.fixture(autouse=True)
def _reset_caches():
    """Reset the T61 dashboard caches before every test (red-safe)."""
    cache = getattr(dashboard, "_INDEX_HTML_CACHE", None)
    if isinstance(cache, dict):
        cache["html"] = None
    gpu = getattr(dashboard, "_GPU_CACHE", None)
    if isinstance(gpu, dict):
        gpu["ts"] = 0.0
        gpu["result"] = None


@pytest.fixture
def harness_seams(monkeypatch):
    """Patch the harness LLM/server seams + deterministic clock."""
    import datetime as dt
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    RealDateTime = dt.datetime  # capture BEFORE patching

    class Clock:
        hour = 0
        minute = 0

        @staticmethod
        def now():
            return RealDateTime(2000, 1, 1, Clock.hour, Clock.minute)

    monkeypatch.setattr(harness.datetime, "datetime", Clock)
    return Clock

def _cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions",
                         "model": "local-model"},
        "roles": {
            "implementer": {"managed_by_harness": True,
                            "managed": {"port": 8081, "engine_config": "g.json"},
                            "url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7,
                            "reasoning_effort": "medium"},
            "planner_and_triage": {"managed_by_harness": True,
                                   "managed": {"port": 8080,
                                               "engine_config": "p.json"},
                                   "url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35,
                                   "reasoning_effort": "high"},
            "deep_audit": {"managed_by_harness": True,
                           "managed": {"port": 8081, "engine_config": "g.json"},
                           "url": "http://impl/v1/chat/completions",
                           "model": "impl-model", "temperature": 0.7,
                           "reasoning_effort": "high"},
        },
        "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 2,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": "23:59", "max_ticket_passes": 3},
        "expansion": {"enabled": False, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 15, "hard_cooldown_sec": 45,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": ["ARCHITECTURE.md"],
                    "extra_context_globs": [],
                    "repo_map": {"enabled": False, "max_chars": 12000,
                                 "include_globs": ["*.py"],
                                 "exclude_dirs": [".venv"]}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd":
                       ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "dashboard": {"host": "127.0.0.1", "port": 8090},
        "state_file": ".harness_state.json",
    }
    for section, kv in over.items():
        cfg[section].update(kv)
    return cfg


def _ticket(tid="T61x", scope=("mod.py",), verify=None, notes="n", deps=()):
    verify = verify or \
        ".venv/bin/python -m pytest tests/test_%s.py -q" % tid.lower()
    return {"id": tid, "title": "title " + tid, "status": "pending",
            "depends_on": list(deps), "scope_files": list(scope),
            "spec_refs": ["ARCHITECTURE.md"], "notes": notes,
            "verify_cmd": verify}


def _wt(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    return wt


def _git_repo(tmp_path, name="repo"):
    repo = tmp_path / name
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)],
                   capture_output=True, check=True)
    _git_commit(repo, ["commit", "--allow-empty", "-m", "init"])
    return repo


def _git_commit(repo, args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + args,
                   cwd=str(repo), capture_output=True, check=True)


class _FakeRunCmd:
    """Records calls; git diff --cached --quiet answers `staged`."""

    def __init__(self, staged=True):
        self.calls = []
        self.staged = staged

    def __call__(self, cmd, cwd=None, shell=False, timeout=None, env=None):
        self.calls.append(cmd)
        if (isinstance(cmd, list) and cmd[:2] == ["git", "diff"]
                and "--cached" in cmd):
            return (1 if self.staged else 0, "")
        return (0, "")


class _FakeChat:
    def __init__(self):
        self.calls = []

    def __call__(self, url, model, messages, temperature=1.0,
                 timeout=None, **kw):
        self.calls.append(messages)
        return GOOD_REPLY


def _fake_cov_runner(covered, rc=0, noise=""):
    def runner(cmd, cwd=None, timeout=None, env=None, **kw):
        return rc, noise + harness._COV_SENTINEL + json.dumps(covered)
    return runner

# ---------- A. index_html() module-level memoization ----------

def test_index_html_cache_attr_shape():
    assert isinstance(dashboard._INDEX_HTML_CACHE, dict)
    assert "html" in dashboard._INDEX_HTML_CACHE


def test_index_html_memo_serves_cached_string():
    dashboard._INDEX_HTML_CACHE["html"] = "SENTINEL"
    assert dashboard.index_html() == "SENTINEL"


def test_index_html_byte_identical_and_stored():
    out1 = dashboard.index_html()
    out2 = dashboard.index_html()
    assert out1 == out2
    assert dashboard._INDEX_HTML_CACHE["html"] == out1
    assert out1.startswith("<!DOCTYPE html>")
    assert out1.rstrip().endswith("</html>")
    assert "__I18N_CATALOG__" not in out1
    assert '"en"' in out1


# ---------- B. get_gpu_info() runner=None TTL cache ----------

def _gpu_completed(stdout="42, 100, 200\n"):
    return subprocess.CompletedProcess(args=["nvidia-smi"], returncode=0,
                                       stdout=stdout, stderr="")


def test_gpu_cache_constants():
    assert dashboard._GPU_CACHE_TTL_SEC == 5.0
    assert isinstance(dashboard._GPU_CACHE, dict)


def test_gpu_cache_runner_none_spawns_once(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _gpu_completed()

    monkeypatch.setattr(dashboard.subprocess, "run", fake_run)
    r1 = dashboard.get_gpu_info()
    r2 = dashboard.get_gpu_info()
    assert len(calls) == 1
    assert r1["available"] is True
    assert r1["temperature_c"] == 42
    assert r1 == r2


def test_gpu_cache_injected_runner_never_cached(monkeypatch):
    calls = []

    def fake_runner(cmd, **kw):
        calls.append(cmd)
        return _gpu_completed()

    r1 = dashboard.get_gpu_info(runner=fake_runner)
    r2 = dashboard.get_gpu_info(runner=fake_runner)
    assert len(calls) == 2
    assert r1 == r2
    assert dashboard._GPU_CACHE["result"] is None


def test_gpu_cache_ttl_expiry(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _gpu_completed()

    monkeypatch.setattr(dashboard.subprocess, "run", fake_run)
    dashboard.get_gpu_info()
    assert len(calls) == 1
    dashboard._GPU_CACHE["ts"] = 0.0  # stale beyond any TTL
    dashboard.get_gpu_info()
    assert len(calls) == 2


def test_gpu_cache_returns_copies(monkeypatch):
    monkeypatch.setattr(dashboard.subprocess, "run",
                        lambda cmd, **kw: _gpu_completed())
    r1 = dashboard.get_gpu_info()
    r1["available"] = "MUTATED"
    r2 = dashboard.get_gpu_info()
    assert r2["available"] is True
    assert r1 is not r2


def test_gpu_cache_mixed_paths(monkeypatch):
    nvidia_calls = []
    inj_calls = []

    def fake_run(cmd, **kw):
        nvidia_calls.append(cmd)
        return _gpu_completed()

    monkeypatch.setattr(dashboard.subprocess, "run", fake_run)
    dashboard.get_gpu_info()  # prime the cache (runner=None)

    def fake_runner(cmd, **kw):
        inj_calls.append(cmd)
        return _gpu_completed("43, 1, 2\n")

    r = dashboard.get_gpu_info(runner=fake_runner)  # bypasses cache
    assert r["temperature_c"] == 43
    dashboard.get_gpu_info()  # runner=None: still served from cache
    assert len(nvidia_calls) == 1
    assert len(inj_calls) == 1


def test_gpu_cache_failure_path_cached(monkeypatch):
    calls = []

    def boom(cmd, **kw):
        calls.append(cmd)
        raise RuntimeError("no nvidia-smi here")

    monkeypatch.setattr(dashboard.subprocess, "run", boom)
    r1 = dashboard.get_gpu_info()
    r2 = dashboard.get_gpu_info()
    assert len(calls) == 1  # second call served from cache
    assert r1["available"] is False
    assert r1 == r2

# ---------- C. lazy `_ac` import consolidation ----------

def test_no_lazy_ac_imports_remain():
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert "import architect_compiler as _ac" not in src


def test_consolidated_module_binding_is_used(monkeypatch, tmp_path):
    stub = types.ModuleType("architect_compiler_stub")
    stub.load_vision_md = lambda target: "STUB-VISION"
    monkeypatch.setattr(dashboard, "_architect_compiler_module", stub)
    result = dashboard.architect_vision_read(str(tmp_path))
    assert result["ok"] is True
    assert result["content"] == "STUB-VISION"


def test_architect_compiler_module_reference_count():
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert src.count("_architect_compiler_module.") >= 20


# ---------- D. stage-builder de-dup (_compile_context_blocks) ----------

def test_compile_context_blocks_helper_exists():
    assert callable(architect_compiler._compile_context_blocks)


def test_compile_context_blocks_renders_both_blocks():
    transcript = [{"role": "user", "content": "Build a todo web app"}]
    needs = {cat: ["item for " + cat]
             for cat in architect_compiler.IMPLICIT_NEED_CATEGORIES}
    spec = {"palette_tokens": {"--bg": "#0d1117"},
            "layout_architecture": ["card grid"]}
    out = architect_compiler._compile_context_blocks(
        transcript, implicit_needs=needs, ui_design_spec=spec)
    assert isinstance(out, tuple) and len(out) == 2
    needs_block, ui_block = out
    assert "<implicit_product_needs>" in needs_block
    assert "</implicit_product_needs>" in needs_block
    assert "<ui_design_spec>" in ui_block
    assert "--bg" in ui_block


def test_compile_context_blocks_self_derives_and_goal_text():
    transcript = "Build a todo web app with a dashboard"
    needs_block, ui_block = architect_compiler._compile_context_blocks(
        transcript)
    assert isinstance(needs_block, str)
    assert isinstance(ui_block, str)
    if needs_block:
        assert "<implicit_product_needs>" in needs_block
    if ui_block:
        assert "<ui_design_spec>" in ui_block
    # Self-derivation must match the explicit-derivation path byte-wise.
    needs = architect_compiler.infer_implicit_product_needs(transcript)
    spec = architect_compiler.synthesize_ui_design_spec(
        transcript, implicit_needs=needs)
    direct = architect_compiler._compile_context_blocks(
        transcript, implicit_needs=needs, ui_design_spec=spec)
    assert needs_block == direct[0]
    assert ui_block == direct[1]
    # An explicit goal_text override is honored (different goal, still str).
    nb2, ub2 = architect_compiler._compile_context_blocks(
        None, goal_text="csv bulk data entry compliance audit terminal")
    assert isinstance(nb2, str) and isinstance(ub2, str)


def test_stage_builders_carry_each_block_exactly_once():
    transcript = [{"role": "user", "content": "Build a todo web app"}]
    needs = {cat: ["item for " + cat]
             for cat in architect_compiler.IMPLICIT_NEED_CATEGORIES}
    spec = {"palette_tokens": {"--bg": "#0d1117"}}
    layers = {"base": "BASE RULE TEXT", "harness": None, "custom": None}
    arch = "## Core Purpose\nPurpose text\n"
    manifest = {"tickets": []}
    outputs = (
        architect_compiler.build_architecture_prompt(
            transcript, layers=layers, implicit_needs=needs,
            ui_design_spec=spec),
        architect_compiler.build_tasks_prompt(
            arch, transcript, layers=layers, implicit_needs=needs,
            ui_design_spec=spec),
        architect_compiler.build_tests_prompt(
            arch, manifest, layers=layers, implicit_needs=needs,
            ui_design_spec=spec),
    )
    for out in outputs:
        assert out.count("</implicit_product_needs>") == 1
        assert out.count("</ui_design_spec>") == 1
        assert out.count("<base_architecture_rules>") == 1
        assert "BASE RULE TEXT" in out


def test_builder_signatures_frozen():
    sig_a = list(inspect.signature(
        architect_compiler.build_architecture_prompt).parameters)
    assert sig_a == ["transcript", "existing_context", "layers",
                     "implicit_needs", "ui_design_spec",
                     "extra_blocks"]  # T74 (§24): optional trailing context-blocks kwarg
    sig_t = list(inspect.signature(
        architect_compiler.build_tasks_prompt).parameters)
    assert sig_t == ["architecture_md", "transcript", "existing_context",
                     "layers", "implicit_needs", "ui_design_spec",
                     "test_cap"]  # T68 (§18): optional trailing cap kwarg
    sig_s = list(inspect.signature(
        architect_compiler.build_tests_prompt).parameters)
    assert sig_s == ["architecture_md", "manifest", "existing_context",
                     "layers", "implicit_needs", "ui_design_spec",
                     "test_cap"]  # T68 (§18): optional trailing cap kwarg


def test_compile_context_blocks_never_raises_on_junk():
    for junk in (None, 42, {}, object(), [{"role": "user"}]):
        out = architect_compiler._compile_context_blocks(junk)
        assert isinstance(out, tuple) and len(out) == 2
        assert all(isinstance(x, str) for x in out)


# ---------- E. config enforce_line_coverage ----------

def test_default_enforce_line_coverage_true():
    assert config.DEFAULT_CONFIG["enforce_line_coverage"] is True


def test_validate_config_rejects_non_bool():
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["enforce_line_coverage"] = "yes"
    errs = config._validate_config(cfg)
    assert any("enforce_line_coverage" in e for e in errs)
    cfg["enforce_line_coverage"] = True
    assert not any("enforce_line_coverage" in e
                   for e in config._validate_config(cfg))


def test_load_config_defaults_enforce_line_coverage(tmp_path):
    p = tmp_path / "cfg.json"
    p.write_text("{}", encoding="utf-8")
    cfg = config.load_config(str(p))
    assert cfg["enforce_line_coverage"] is True

# ---------- F. native stdlib trace coverage gate ----------

def test_coverage_gate_helpers_exist():
    assert callable(harness._line_coverage_gate)
    assert callable(harness._verify_test_paths)
    assert callable(harness._nonexec_lines)
    assert callable(harness._statement_spans)
    assert callable(harness._enclosing_span)
    assert hasattr(harness, "coverage_runner")
    assert harness.COVERAGE_TIMEOUT_SEC > 0
    assert harness._COV_SENTINEL in harness._COVERAGE_SNIPPET


def test_verify_test_paths_parsing():
    assert harness._verify_test_paths(
        ".venv/bin/python -m pytest tests/a.py tests/b.py -q"
    ) == ["tests/a.py", "tests/b.py"]
    assert harness._verify_test_paths(
        ".venv/bin/python -m pytest tests/a.py -x"
    ) == ["tests/a.py"]
    assert harness._verify_test_paths(
        ".venv/bin/python -m pytest -x tests/a.py") == []
    assert harness._verify_test_paths("echo hello") == []
    assert harness._verify_test_paths("") == []
    assert harness._verify_test_paths(None) == []


def test_nonexec_lines_skips_blank_comment_and_multiline_string():
    source = "x = 1\n\n# comment\ns = '''a\nb'''\ny = 2\n"
    skip = harness._nonexec_lines(source)
    assert {2, 3, 4, 5} <= skip
    assert 1 not in skip
    assert 6 not in skip


def test_statement_spans_and_enclosing_span():
    source = "def f():\n    x = (\n        1\n    )\n    return x\n"
    spans = harness._statement_spans(source)
    assert (1, 5) in spans
    assert (2, 4) in spans
    # Line 3 is a fragment of the innermost statement (the assignment).
    assert harness._enclosing_span(spans, 3) == (2, 4)
    assert harness._enclosing_span([], 3) is None


def test_coverage_gate_identity_guard_skips():
    calls = []

    def fake_runner(cmd, **kw):
        calls.append(cmd)
        return (0, "")

    def fake_cov(cmd, **kw):
        calls.append(cmd)
        return (0, "")

    ok, detail = harness._line_coverage_gate(
        "/nonexistent", _ticket(), _cfg(), fake_runner,
        coverage_runner=fake_cov)
    assert ok is True
    assert "skipped" in detail
    assert calls == []


def test_coverage_gate_flag_off_skips():
    cfg = _cfg()
    cfg["enforce_line_coverage"] = False
    ok, detail = harness._line_coverage_gate(
        "/nonexistent", _ticket(), cfg, REAL_RUNNER)
    assert ok is True
    assert "disabled" in detail


def test_coverage_gate_vacuous_without_targets(tmp_path):
    ok, detail = harness._line_coverage_gate(
        str(tmp_path), _ticket(scope=("tests/test_x.py", "README.md")),
        _cfg(), REAL_RUNNER)
    assert ok is True
    assert "vacuous" in detail


def test_coverage_gate_git_failure(tmp_path):
    (tmp_path / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    ok, detail = harness._line_coverage_gate(
        str(tmp_path), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER)
    assert ok is False
    assert "git state" in detail


def _repo_with_added_line(tmp_path):
    """Git repo whose mod.py carries one uncommitted added line (line 2)."""
    repo = _git_repo(tmp_path)
    mod = repo / "mod.py"
    mod.write_text("VALUE: int = 1\n", encoding="utf-8")
    _git_commit(repo, ["add", "mod.py"])
    _git_commit(repo, ["commit", "-m", "base"])
    mod.write_text("VALUE: int = 1\nEXTRA: int = 2\n", encoding="utf-8")
    return repo, mod


def test_coverage_gate_full_pass(tmp_path):
    repo, mod = _repo_with_added_line(tmp_path)
    covered = {os.path.realpath(str(mod)): [1, 2]}
    ok, detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner(covered))
    assert ok is True
    assert "100%" in detail


def test_coverage_gate_uncovered_line_fails(tmp_path):
    repo, mod = _repo_with_added_line(tmp_path)
    covered = {os.path.realpath(str(mod)): [1]}  # line 2 uncovered
    ok, detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner(covered))
    assert ok is False
    assert "mod.py:2" in detail


def test_coverage_gate_untracked_all_lines_added(tmp_path):
    repo = _git_repo(tmp_path)
    mod = repo / "mod.py"
    mod.write_text("A: int = 1\nB: int = 2\nC: int = 3\n", encoding="utf-8")
    covered = {os.path.realpath(str(mod)): [1, 2]}
    ok, detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner(covered))
    assert ok is False
    assert "mod.py:3" in detail


def test_coverage_gate_traced_run_failure(tmp_path):
    repo, _mod = _repo_with_added_line(tmp_path)
    ok, detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner({}, rc=1))
    assert ok is False
    assert "traced test run failed" in detail


def test_coverage_gate_unparseable_output(tmp_path):
    repo, _mod = _repo_with_added_line(tmp_path)
    ok1, d1 = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=lambda cmd, **kw: (0, "pytest noise only\n"))
    ok2, d2 = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=lambda cmd, **kw: (
            0, harness._COV_SENTINEL + "{not json"))
    assert ok1 is False and "could not parse" in d1
    assert ok2 is False and "could not parse" in d2

def test_execute_ticket_coverage_gate_fail_branch(
        tmp_path, harness_seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = _FakeRunCmd()
    monkeypatch.setattr(harness, "run_cmd", fake)
    chat = _FakeChat()
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(
        harness, "run_scoped_verify",
        lambda wt_dir, ticket, timeout=180: (0, "1 passed in 0.01s\n"))
    monkeypatch.setattr(
        harness, "_line_coverage_gate",
        lambda *a, **kw: (False, "COV BLOCKED: uncovered lines"))
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is False
    assert "COV BLOCKED" in detail
    assert chat.calls  # the implementer did run
    assert len(attempts) == 4  # 2 temps x 2 tries, every commit gate-blocked


def test_execute_ticket_coverage_gate_pass_branch(
        tmp_path, harness_seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = _FakeRunCmd(staged=True)
    monkeypatch.setattr(harness, "run_cmd", fake)
    chat = _FakeChat()
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(
        harness, "run_scoped_verify",
        lambda wt_dir, ticket, timeout=180: (0, "1 passed in 0.01s\n"))
    monkeypatch.setattr(
        harness, "_line_coverage_gate",
        lambda *a, **kw: (True, "cov ok"))
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is True
    assert "committed" in detail


def test_execute_ticket_red_first_block(tmp_path, harness_seams, monkeypatch):
    wt = _wt(tmp_path)
    t = _ticket()
    fake = _FakeRunCmd()
    monkeypatch.setattr(harness, "run_cmd", fake)
    chat = _FakeChat()
    monkeypatch.setattr(harness, "chat_completion", chat)
    monkeypatch.setattr(
        harness, "_red_first_precheck",
        lambda *a, **kw: (False, "RED-FIRST BLOCKED: write tests first"))
    ok, detail, attempts = harness.execute_ticket(_cfg(), wt, t)
    assert ok is False
    assert "RED-FIRST BLOCKED" in detail
    assert attempts == []
    assert chat.calls == []  # the implementer never ran


# ---------- G. tasks.json manifest status sync ----------

def _manifest():
    return json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))


def test_historical_pending_tickets_are_done():
    tickets = {t["id"]: t for t in _manifest()["tickets"]}
    for tid in HISTORICAL_PENDING:
        assert tickets[tid]["status"] == "done", tid


def test_every_done_ticket_has_result_note():
    for t in _manifest()["tickets"]:
        if t["status"] == "done":
            assert str(t.get("result", "")).strip(), t["id"]


def test_manifest_validates():
    assert config.validate_manifest(_manifest()) == []


# ---------- H. mechanical red-first pre-ticket gate ----------

def test_red_first_missing_test_file_blocks(tmp_path, monkeypatch):
    wt = _wt(tmp_path)
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda *a, **kw: pytest.fail("verify must not run"))
    ok, detail = harness._red_first_precheck(
        str(wt), _ticket(), _cfg(), REAL_RUNNER)
    assert ok is False
    assert "do not exist yet" in detail
    assert "tests/test_t61x.py" in detail


def test_red_first_green_verify_blocks(tmp_path, monkeypatch):
    wt = _wt(tmp_path)
    (wt / "tests").mkdir()
    (wt / "tests" / "test_t61x.py").write_text("def test_x(): assert True\n")
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda *a, **kw: (0, "1 passed in 0.01s\n"))
    ok, detail = harness._red_first_precheck(
        str(wt), _ticket(), _cfg(), REAL_RUNNER)
    assert ok is False
    assert "already" in detail and "pass" in detail


def test_red_first_red_verify_passes(tmp_path, monkeypatch):
    wt = _wt(tmp_path)
    (wt / "tests").mkdir()
    (wt / "tests" / "test_t61x.py").write_text("def test_x(): assert False\n")
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda *a, **kw: (1, "1 failed in 0.01s\n"))
    ok, detail = harness._red_first_precheck(
        str(wt), _ticket(), _cfg(), REAL_RUNNER)
    assert ok is True
    assert "fail red" in detail


def test_red_first_injected_runner_skips(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda *a, **kw: pytest.fail("must not run"))

    def fake_runner(cmd, **kw):
        return (0, "")

    ok, detail = harness._red_first_precheck(
        "/nonexistent", _ticket(), _cfg(), fake_runner)
    assert ok is True
    assert "skipped" in detail


def test_red_first_polish_only_skips(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg["polish_only"] = True
    monkeypatch.setattr(harness, "run_scoped_verify",
                        lambda *a, **kw: pytest.fail("must not run"))
    ok, detail = harness._red_first_precheck(
        "/nonexistent", _ticket(), cfg, REAL_RUNNER)
    assert ok is True
    assert "polish_only" in detail


def test_red_first_no_paths_skips(tmp_path, monkeypatch):
    ok, detail = harness._red_first_precheck(
        "/nonexistent", _ticket(verify="echo nothing"), _cfg(), REAL_RUNNER)
    assert ok is True
    assert "no test paths" in detail

# ---------- I. main() redundant venv symlink removal ----------

def test_main_drops_redundant_venv_symlink():
    src = inspect.getsource(harness.main)
    assert "symlink_to" not in src
    assert "dst_venv" not in src


def test_setup_worktree_links_shared_venv():
    src = inspect.getsource(harness.setup_worktree)
    assert "link_venv_into_worktree" in src


# ---------- J. docs sync ----------

def test_architecture_doc_seven_sync():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "after all fifteen tickets" not in text


def test_architecture_doc_seam_note():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "Intentional seam duplication" in text


def test_harness_doc_closes_t54_carryover():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "300000" in text


# ---------- coverage-completion tests (T61 green phase) ----------

def test_gpu_cache_garbage_ts_misses(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _gpu_completed()

    monkeypatch.setattr(dashboard.subprocess, "run", fake_run)
    dashboard._GPU_CACHE["result"] = {"available": True, "status": "ok"}
    dashboard._GPU_CACHE["ts"] = "garbage"
    r = dashboard.get_gpu_info()
    assert len(calls) == 1  # garbage ts -> cache miss, recompute
    assert r["available"] is True
    assert isinstance(dashboard._GPU_CACHE["ts"], float)


def test_nonexec_lines_survives_tokenize_failure():
    assert harness._nonexec_lines("x = '''unterminated\n") == set()


def test_nonexec_lines_skips_docstrings():
    source = "def f():\n    \"\"\"doc\"\"\"\n    return 1\n"
    assert 2 in harness._nonexec_lines(source)


def test_coverage_gate_test_name_exclusion(tmp_path):
    (tmp_path / "test_thing.py").write_text("X = 1\n", encoding="utf-8")
    ok, detail = harness._line_coverage_gate(
        str(tmp_path), _ticket(scope=("test_thing.py",)), _cfg(), REAL_RUNNER)
    assert ok is True
    assert "vacuous" in detail


def test_coverage_gate_no_paths_vacuous(tmp_path):
    (tmp_path / "mod.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    ok, detail = harness._line_coverage_gate(
        str(tmp_path), _ticket(verify="echo nothing"), _cfg(), REAL_RUNNER)
    assert ok is True
    assert "no test paths" in detail


def test_coverage_gate_unchanged_target_skipped(tmp_path):
    repo = _git_repo(tmp_path)
    mod = repo / "mod.py"
    mod.write_text("VALUE: int = 1\n", encoding="utf-8")
    _git_commit(repo, ["add", "mod.py"])
    _git_commit(repo, ["commit", "-m", "base"])
    ok, detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner({os.path.realpath(str(mod)): [1]}))
    assert ok is True
    assert "100%" in detail


def test_coverage_gate_syntax_error_target_skipped(tmp_path):
    repo = _git_repo(tmp_path)
    mod = repo / "mod.py"
    mod.write_text("VALUE: int = 1\n", encoding="utf-8")
    _git_commit(repo, ["add", "mod.py"])
    _git_commit(repo, ["commit", "-m", "base"])
    mod.write_text("VALUE: int = 1\ndef broken(:\n", encoding="utf-8")
    ok, _detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner({}))
    assert ok is True  # unparseable target: the syntax gate owns that failure


def test_coverage_gate_fragment_attribution(tmp_path):
    repo = _git_repo(tmp_path)
    mod = repo / "mod.py"
    mod.write_text("VALUE: int = 1\n", encoding="utf-8")
    _git_commit(repo, ["add", "mod.py"])
    _git_commit(repo, ["commit", "-m", "base"])
    mod.write_text("VALUE: int = 1\nCALL = (\n    1\n)\n", encoding="utf-8")
    covered = {os.path.realpath(str(mod)): [2]}  # tracer fired line 2 only
    ok, detail = harness._line_coverage_gate(
        str(repo), _ticket(scope=("mod.py",)), _cfg(), REAL_RUNNER,
        coverage_runner=_fake_cov_runner(covered))
    assert ok is True
    assert "100%" in detail


def test_approve_plan_seam_uses_consolidated_binding(monkeypatch, tmp_path):
    stub = types.ModuleType("architect_compiler_stub")
    stub.distill_approved_plan = lambda transcript: "DISTILLED PLAN"
    stub.APPROVED_PLAN_FILE = ".harness_approved_plan.md"
    monkeypatch.setattr(dashboard, "_architect_compiler_module", stub)
    result = dashboard.architect_approve_plan(
        {"target_path": str(tmp_path), "transcript": "build a thing"})
    assert result["ok"] is True
    assert result["artifact_written"] is True
    assert result["plan_chars"] == len("DISTILLED PLAN")


def test_enqueue_typeerror_fallback_uses_positional(monkeypatch):
    seen = []

    def fake_append(*args, **kw):
        if kw:
            raise TypeError("kwargs not supported")
        seen.append(args)
        return {"projects": [{"path": args[2]}], "duplicate": False}

    stub = types.ModuleType("architect_compiler_stub")
    stub.append_queue_entry = fake_append
    monkeypatch.setattr(dashboard, "_architect_compiler_module", stub)
    result = dashboard.architect_enqueue(
        {"name": "t61-probe", "path": "/tmp/t61_probe_unique_path_xyz",
         "priority": 2, "allow_expansion": False})
    assert result["queued"] is True
    assert result["duplicate"] is False
    assert len(seen) == 1  # the positional fallback fired