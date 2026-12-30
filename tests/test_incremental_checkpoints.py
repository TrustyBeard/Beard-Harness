"""T65 red suite: incremental per-ticket checkpoints, sub-step commits &
the seamless compile-to-queue handoff (ARCHITECTURE.md §14.18).

Two-Step TDD: committed red before harness.run_overnight_pass (the
extracted overnight loop), the commit_scope tasks.json done-flush, the
_run_substeps checkpoint commits + failure rollback,
architect_compiler.sanitize_machine_facts on the generated
ARCHITECTURE.md / approved-plan artifact, and the dashboard's
overnight-branch preference + one-click queue handoff land.

Real-git-in-tmp fixtures (test_dashboard_merge pattern) for the
checkpoint assertions; scripted pytest seams (test_context_decomposition
pattern) so no model server is ever touched; machine-fact fixtures are
built by synthetic concatenation (§6.2).
"""
import json
import re
import subprocess
from pathlib import Path

import architect_compiler as ac
import dashboard
import harness
import write_guard

SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)

# §6.2-clean machine-fact fixtures (never a contiguous literal).
_MACHINE_HOME = "/" + "home" + "/" + "trustybeard"
_MACHINE_USERS = "/" + "Users" + "/" + "trustybeard"
_MACHINE_TOKEN = "sk-" + "abcdefghij1234567890"


def _cfg(**over):
    cfg = {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://local/v1/chat/completions",
                         "model": "local-model"},
        "roles": {
            "implementer": {"url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7},
            "planner_and_triage": {"url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35},
            "deep_audit": {"url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.7},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 1,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": None, "max_ticket_passes": 1},
        "expansion": {"enabled": False, "rounds_max": 0},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 0, "hard_cooldown_sec": 0,
                    "poll_command": ["/bin/false"]},
        "runtime": {"cmd_timeout_sec": 30, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd":
                       ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "polish_only": False,
    }
    cfg.update(over)
    return cfg


def _git(cwd, *args):
    proc = subprocess.run(["git"] + list(args), cwd=str(cwd),
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _plain_run(cmd, cwd, timeout=180):
    proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                          capture_output=True, text=True, timeout=timeout)
    out = proc.stdout or ""
    if proc.returncode != 0 and proc.stderr:
        out = (out + "\n" + proc.stderr).strip()
    return proc.returncode, out


def _hybrid_run(scripted_verify):
    """harness.run_cmd seam: scripted pytest results; REAL git subprocesses
    in the real tmp repo (the checkpoint assertions need real commits)."""
    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        if shell and "pytest" in str(cmd):
            return scripted_verify(str(cmd))
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                                  capture_output=True, text=True,
                                  timeout=timeout)
            out = (proc.stdout or "") + (proc.stderr or "")
            return proc.returncode, out.strip()
        return harness._REAL_RUN_CMD(cmd, cwd=cwd, shell=shell,
                                     timeout=timeout, env=env)
    return fake_run


def _seams(monkeypatch):
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)


# --------------------------------------------------------------------------
# A. the overnight pass: per-ticket tasks.json checkpoint commits
# --------------------------------------------------------------------------

def _make_overnight_repo(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    (repo / "t4.py").write_text("READY_T4 = True\n", encoding="utf-8")
    tickets = [
        {"id": "T1", "title": "first ticket", "status": "pending",
         "depends_on": [],
         "scope_files": ["t1.py"], "spec_refs": ["ARCHITECTURE.md §3"],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_t1.py -q",
         "notes": "run_t1 helper"},
        {"id": "T2", "title": "second ticket", "status": "pending",
         "depends_on": ["T1"],
         "scope_files": ["t2.py"], "spec_refs": [],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_t2.py -q",
         "notes": "run_t2 helper"},
        {"id": "T3", "title": "dep ticket", "status": "pending",
         "depends_on": ["T99"],
         "scope_files": ["t3.py"], "spec_refs": [],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_t3.py -q",
         "notes": "needs T99"},
        {"id": "T4", "title": "ready ticket", "status": "pending",
         "depends_on": [],
         "scope_files": ["t4.py"], "spec_refs": [],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_t4.py -q",
         "notes": "already on disk"},
    ]
    manifest = {"project": "demo", "description": "d", "tickets": tickets}
    (repo / "tasks.json").write_text(json.dumps(manifest, indent=2),
                                     encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo, manifest


def _overnight_seams(tmp_path, monkeypatch, repo):
    """Wire the scripted verify/chat/server seams for an overnight repo."""
    seen = {}

    def scripted_verify(cmd):
        if "test_t1.py" in cmd:
            body = ((repo / "t1.py").read_text(encoding="utf-8")
                    if (repo / "t1.py").exists() else "")
            if "def run_t1(" in body:
                return 0, "1 passed in 0.01s\n"
            return 1, "1 failed in 0.01s\n"
        if "test_t4.py" in cmd:
            return 0, "1 passed in 0.01s\n"
        if "test_t5.py" in cmd:
            body = ((repo / "t5.py").read_text(encoding="utf-8")
                    if (repo / "t5.py").exists() else "")
            if "def run_t5(" in body:
                return 0, "1 passed in 0.01s\n"
            return 1, "1 failed in 0.01s\n"
        return 1, "1 failed in 0.01s\n"  # T2/T3 never pass

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Decompose it into" in text:
            return "no decomposition available"
        if "LESSONS.md lesson" in text:
            return "keep the scope minimal"
        if "t1.py" in text:
            return ('<file path="t1.py">\n'
                    "def run_t1():\n"
                    "    return 42\n"
                    "</file>")
        if "t5.py" in text:
            return ('<file path="t5.py">\n'
                    "def run_t5():\n"
                    "    return 5\n"
                    "</file>")
        seen["log_at_t2"] = _git(repo, "log", "--format=%s")
        return "I cannot implement t2.py."

    _seams(monkeypatch)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    monkeypatch.setattr(harness, "run_cmd", _hybrid_run(scripted_verify))
    return seen


def _run_overnight(tmp_path, monkeypatch):
    repo, manifest = _make_overnight_repo(tmp_path)
    seen = _overnight_seams(tmp_path, monkeypatch, repo)
    expand_calls = []
    t5 = {"id": "T5", "title": "expansion ticket", "status": "pending",
          "depends_on": [], "scope_files": ["t5.py"], "spec_refs": [],
          "verify_cmd": ".venv/bin/python -m pytest tests/test_t5.py -q",
          "notes": "run_t5 helper"}

    def fake_expand(cfg, wt, md, rnd):
        expand_calls.append(rnd)
        return [t5] if len(expand_calls) == 1 else []

    monkeypatch.setattr(harness, "maybe_expand_scope", fake_expand)
    harness.run_overnight_pass(
        _cfg(schedule={"cutoff": None, "max_ticket_passes": 2}),
        repo, manifest, repo)
    return repo, manifest, seen


def _t1_commit_sha(repo):
    return next(ln.split()[0] for ln in
                _git(repo, "log", "--format=%H %s").splitlines()
                if "agent(T1)" in ln)


def test_overnight_pass_commits_t1_with_done_status_before_t2_runs(
        tmp_path, monkeypatch):
    repo, manifest, seen = _run_overnight(tmp_path, monkeypatch)
    # T1's checkpoint commit landed BEFORE T2's implementer ran.
    assert "agent(T1)" in seen["log_at_t2"]
    sha = _t1_commit_sha(repo)
    committed = json.loads(_git(repo, "show", sha + ":tasks.json"))
    status = {t["id"]: t.get("status") for t in committed["tickets"]}
    assert status["T1"] == "done"


def test_overnight_pass_t2_failure_preserves_t1_checkpoint(
        tmp_path, monkeypatch):
    repo, manifest, seen = _run_overnight(tmp_path, monkeypatch)
    sha = _t1_commit_sha(repo)
    # T1's commit + code survive T2's failing resets on disk.
    assert "def run_t1(" in (repo / "t1.py").read_text(encoding="utf-8")
    assert "def run_t1(" in _git(repo, "show", sha + ":t1.py")
    assert _git(repo, "branch", "--contains", sha)
    final = json.loads((repo / "tasks.json").read_text(encoding="utf-8"))
    status = {t["id"]: t.get("status") for t in final["tickets"]}
    assert status == {"T1": "done", "T2": "blocked", "T3": "skipped_dep",
                      "T4": "done", "T5": "done"}


# --------------------------------------------------------------------------
# commit_scope: the atomic tasks.json done-flush (frozen shape preserved)
# --------------------------------------------------------------------------

def _make_flush_repo(tmp_path, ticket):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    manifest = {"project": "demo", "description": "d", "tickets": [ticket]}
    (repo / "tasks.json").write_text(json.dumps(manifest, indent=2),
                                     encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo, manifest


def _flush_ticket():
    return {"id": "T5", "title": "flush", "depends_on": [],
            "scope_files": ["x.py"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_x.py -q",
            "notes": "", "status": "pending"}


def test_commit_scope_flushes_done_status_into_same_commit(tmp_path):
    ticket = _flush_ticket()
    repo, manifest = _make_flush_repo(tmp_path, ticket)
    (repo / "x.py").write_text("X = 1\n", encoding="utf-8")
    ok, detail = harness.commit_scope(repo, ticket, manifest_data=manifest,
                                      result_summary="passed everything")
    assert ok is True
    assert ticket["status"] == "done"
    sha = _git(repo, "rev-parse", "HEAD")
    committed = json.loads(_git(repo, "show", sha + ":tasks.json"))
    assert committed["tickets"][0]["status"] == "done"
    assert committed["tickets"][0]["result"] == "passed everything"
    assert _git(repo, "show", sha + ":x.py") == "X = 1"


def test_commit_scope_without_manifest_keeps_frozen_shape(tmp_path):
    ticket = _flush_ticket()
    repo, _manifest = _make_flush_repo(tmp_path, ticket)
    (repo / "x.py").write_text("X = 1\n", encoding="utf-8")
    ok, detail = harness.commit_scope(repo, ticket)
    assert ok is True
    assert "committed x.py" in detail
    assert ticket["status"] == "pending"
    sha = _git(repo, "rev-parse", "HEAD")
    committed = json.loads(_git(repo, "show", sha + ":tasks.json"))
    assert committed["tickets"][0]["status"] == "pending"


# --------------------------------------------------------------------------
# B. decomposed sub-steps: checkpoint commits + failure rollback
# --------------------------------------------------------------------------

def _make_substep_repo(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("A = 0\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("B = 0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo


def _substeps():
    return [
        {"id": "T9_s1", "instruction": "implement a", "files": ["src/a.py"],
         "line_range": ""},
        {"id": "T9_s2", "instruction": "implement b", "files": ["src/b.py"],
         "line_range": ""},
    ]


def _substep_ticket():
    return {"id": "T9", "title": "big ticket", "depends_on": [],
            "scope_files": ["src/a.py", "src/b.py"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q",
            "notes": "n", "status": "pending"}


def test_substep_checkpoint_survives_next_substep_failure(tmp_path,
                                                          monkeypatch):
    repo = _make_substep_repo(tmp_path)
    ticket = _substep_ticket()

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "T9_s1" in text:
            return '<file path="src/a.py">\nA = 1\n</file>'
        return '<file path="src/b.py">\ndef (: \n</file>'  # SyntaxError

    _seams(monkeypatch)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    monkeypatch.setattr(harness, "run_cmd",
                        _hybrid_run(lambda cmd: (1, "1 failed in 0.01s\n")))
    ok, detail, attempts = harness._run_substeps(_cfg(), repo, ticket,
                                                 _substeps())
    assert ok is False
    log = _git(repo, "log", "--format=%s")
    assert "checkpoint: T9_s1" in log
    assert "A = 1" in (repo / "src" / "a.py").read_text(encoding="utf-8")
    # the failed sub-step's broken edit was rolled back to the checkpoint
    assert "def (:" not in (repo / "src" / "b.py").read_text(encoding="utf-8")


def test_substeps_checkpoint_every_passing_step(tmp_path, monkeypatch):
    repo = _make_substep_repo(tmp_path)
    ticket = _substep_ticket()

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "T9_s1" in text:
            return '<file path="src/a.py">\nA = 1\n</file>'
        return '<file path="src/b.py">\nB = 2\n</file>'

    _seams(monkeypatch)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    monkeypatch.setattr(harness, "run_cmd",
                        _hybrid_run(lambda cmd: (0, "2 passed in 0.01s\n")))
    ok, detail, attempts = harness._run_substeps(_cfg(), repo, ticket,
                                                 _substeps())
    assert ok is True
    assert "Decomposed" in detail
    log = _git(repo, "log", "--format=%s")
    assert "checkpoint: T9_s1" in log
    assert "checkpoint: T9_s2" in log


# --------------------------------------------------------------------------
# C. sanitized compile-to-queue handoff artifacts
# --------------------------------------------------------------------------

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
    return "```%s\n%s```" % (lang, body)


def file_block(path, body):
    return '<file path="%s">\n%s</file>' % (path, body)


def test_sanitize_machine_facts_replaces_paths_and_masks_secrets():
    raw = "\n".join([
        "config lives in " + _MACHINE_HOME + "/dev/app",
        "mac users " + _MACHINE_USERS + "/alice",
        "win C:" + chr(92) * 2 + "Users" + chr(92) * 2 + "bob",
        "token " + _MACHINE_TOKEN,
    ])
    out = ac.sanitize_machine_facts(raw)
    assert "trustybeard" not in out
    # "bob" is the captured Windows username -> gone; "alice" is only a
    # trailing path component (not a captured username) and stays.
    assert "bob" not in out
    assert _MACHINE_TOKEN not in out
    assert write_guard.mask_secret(_MACHINE_TOKEN) in out
    for ln in out.splitlines():
        assert write_guard._hygiene_scan_line(ln) == []
    assert ac.sanitize_machine_facts("") == ""
    assert ac.sanitize_machine_facts(None) == ""


def test_write_approved_plan_artifact_is_sanitized(tmp_path):
    dashboard._write_approved_plan_artifact(
        str(tmp_path), "goal: build a CLI in " + _MACHINE_HOME + "/me/tool")
    text = (tmp_path / ac.APPROVED_PLAN_FILE).read_text(encoding="utf-8")
    assert "trustybeard" not in text
    assert "build a CLI" in text
    for ln in text.splitlines():
        assert write_guard._hygiene_scan_line(ln) == []


def test_compile_project_sanitizes_generated_architecture(tmp_path):
    arch = ARCH_MD.replace(
        "A demo project.",
        "A demo project deployed under " + _MACHINE_HOME + "/alice/.")
    manifest = {
        "project_name": "demo",
        "tickets": [{
            "id": "T1", "title": "core", "depends_on": [],
            "scope_files": ["core.py", "tests/test_core.py"],
            "spec_refs": ["ARCHITECTURE.md §3"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_core.py -q",
            "notes": "core.func_a",
        }],
    }
    chat = FakeChat([md_fence(arch),
                     md_fence(json.dumps(manifest), lang="json"),
                     file_block("tests/test_core.py", CLEAN_TEST_SRC)])
    target = tmp_path / "workspace"
    ok, manifest_out, errors, written = ac.compile_project(
        {}, [{"role": "user", "content": "demo idea"}], str(target), chat,
        FakeRun())
    assert ok is True and errors == []
    text = (target / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "trustybeard" not in text
    assert "A demo project" in text
    for ln in text.splitlines():
        assert write_guard._hygiene_scan_line(ln) == []


# --------------------------------------------------------------------------
# D. branch preference + one-click queue handoff (dashboard)
# --------------------------------------------------------------------------

def _js_fn(script, name):
    m = re.search(r"(?:async\s+)?function\s+" + re.escape(name)
                  + r"\(\)\s*\{(.*?)\n\}", script, re.DOTALL)
    assert m, "function %s not found in the script block" % name
    return m.group(1)


def _two_branch_repo(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    (repo / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "checkout", "-b", "agent/compile-old")
    (repo / "blueprint.py").write_text("BLUE = True\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "blueprint commit")
    _git(repo, "checkout", "main")
    _git(repo, "checkout", "-b", "agent/overnight-new")
    (repo / "feature.py").write_text("FEATURE = True\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "overnight build commit")
    _git(repo, "checkout", "main")
    return repo


def _branch_listing_run(listing):
    """run_cmd seam: canned for-each-ref branch listing; real git otherwise."""
    def fake(cmd, cwd, timeout=180):
        if isinstance(cmd, list) and cmd[:2] == ["git", "for-each-ref"]:
            return 0, listing
        return _plain_run(cmd, cwd, timeout)
    return fake


def _queue_one(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(dashboard, "QUEUE_FILE",
                        str(tmp_path / "projects_queue.json"))
    (tmp_path / "projects_queue.json").write_text(
        json.dumps([{"name": "proj", "path": str(repo)}]), encoding="utf-8")


def test_find_merge_ready_prefers_overnight_over_blueprint(tmp_path,
                                                           monkeypatch):
    repo = _two_branch_repo(tmp_path)
    _queue_one(tmp_path, repo, monkeypatch)
    ready = dashboard.find_merge_ready_projects(
        root=str(tmp_path),
        run_cmd=_branch_listing_run("agent/compile-old\nagent/overnight-new"))
    assert ready == [{"name": "proj", "path": str(repo),
                      "branch": "agent/overnight-new"}]


def test_find_merge_ready_falls_back_to_blueprint_branch(tmp_path,
                                                         monkeypatch):
    repo = _two_branch_repo(tmp_path)
    _queue_one(tmp_path, repo, monkeypatch)
    ready = dashboard.find_merge_ready_projects(
        root=str(tmp_path), run_cmd=_branch_listing_run("agent/compile-old"))
    assert ready == [{"name": "proj", "path": str(repo),
                      "branch": "agent/compile-old"}]


def test_merge_completed_build_auto_resolves_overnight_branch(tmp_path):
    repo = _two_branch_repo(tmp_path)
    result = dashboard.merge_completed_build(
        {"project_path": str(repo)},
        run_cmd=_branch_listing_run("agent/compile-old\nagent/overnight-new"),
        root=str(tmp_path))
    assert result["ok"] is True
    assert result["branch"] == "agent/overnight-new"
    assert (repo / "feature.py").is_file()


def test_merge_sanitizes_legacy_approved_plan_artifact(tmp_path):
    repo = _two_branch_repo(tmp_path)
    artifact = repo / ac.APPROVED_PLAN_FILE
    artifact.write_text("plan for " + _MACHINE_HOME + "/alice app\n",
                        encoding="utf-8")
    result = dashboard.merge_completed_build(
        {"project_path": str(repo)}, run_cmd=_plain_run, root=str(tmp_path))
    assert result["ok"] is True
    assert "trustybeard" not in artifact.read_text(encoding="utf-8")


def test_compile_project_js_auto_enqueues_for_queue_runner():
    html = dashboard.index_html()
    blocks = SCRIPT_RE.findall(html)
    assert len(blocks) == 1
    body = _js_fn(blocks[0], "compileProject")
    assert "enqueueProject()" in body
    approve = _js_fn(blocks[0], "approveAndBuild")
    assert approve.index("compileProject()") > \
        approve.index("/api/architect/approve-plan")


# --------------------------------------------------------------------------
# Overnight-pass halt paths (stop_requested / cutoff) - T65 coverage
# --------------------------------------------------------------------------

def test_overnight_pass_halts_on_stop_requested(tmp_path, monkeypatch,
                                                capsys):
    repo, manifest = _make_overnight_repo(tmp_path)
    _overnight_seams(tmp_path, monkeypatch, repo)
    calls = []

    def fake_stop(root):
        calls.append(root)
        return len(calls) == 1  # halt once, then resume

    monkeypatch.setattr(harness, "runtime_stop_requested", fake_stop)
    harness.run_overnight_pass(_cfg(), repo, manifest, repo)
    out = capsys.readouterr().out
    assert "stop_requested in runtime overlay; halting." in out
    status = {t["id"]: t.get("status") for t in manifest["tickets"]}
    assert status == {"T1": "done", "T2": "blocked", "T3": "skipped_dep",
                      "T4": "done"}


def test_overnight_pass_halts_on_cutoff(tmp_path, monkeypatch):
    repo, manifest = _make_overnight_repo(tmp_path)
    _overnight_seams(tmp_path, monkeypatch, repo)
    # the runtime overlay merges a past cutoff into cfg on the first
    # overlay re-read, halting the pass before any ticket runs
    (repo / ".harness_runtime.json").write_text(
        json.dumps({"schedule": {"cutoff": "00:00"}}), encoding="utf-8")
    harness.run_overnight_pass(_cfg(), repo, manifest, repo)
    assert _git(repo, "log", "--format=%s") == "initial"
    status = {t["id"]: t.get("status") for t in manifest["tickets"]}
    assert all(s == "pending" for s in status.values())


# --------------------------------------------------------------------------
# execute_ticket decomposition paths: manifest_data passthrough - T65
# --------------------------------------------------------------------------

def _make_feat_repo(tmp_path, ticket):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "src").mkdir()
    (repo / "src" / "feat.py").write_text("FEAT = 0\n", encoding="utf-8")
    manifest = {"project": "demo", "description": "d", "tickets": [ticket]}
    (repo / "tasks.json").write_text(json.dumps(manifest, indent=2),
                                     encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo, manifest


def _feat_ticket(tid):
    return {"id": tid, "title": "feat " + tid, "status": "pending",
            "depends_on": [], "scope_files": ["src/feat.py"],
            "spec_refs": [],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_feat.py -q",
            "notes": "impl"}


def _feat_seams(tmp_path, monkeypatch, repo, tid):
    marker = "MARKER_" + tid

    def scripted_verify(cmd):
        body = ((repo / "src" / "feat.py").read_text(encoding="utf-8")
                if (repo / "src" / "feat.py").exists() else "")
        if marker in body:
            return 0, "1 passed in 0.01s\n"
        return 1, "1 failed in 0.01s\n"

    def fake_chat(url, model, messages, **kw):
        text = str(messages[-1].get("content", ""))
        if "Decompose it into" in text:
            return json.dumps({"sub_steps": [{
                "id": tid + "_s1", "instruction": "impl the marker",
                "files": ["src/feat.py"], "line_range": ""}]})
        if tid + "_s1" in text:
            return ('<file path="src/feat.py">\n'
                    "def feat_%s():\n"
                    "    return '%s'\n"
                    "</file>" % (tid, marker))
        return "cannot implement"

    _seams(monkeypatch)
    monkeypatch.setattr(harness, "chat_completion", fake_chat)
    monkeypatch.setattr(harness, "run_cmd", _hybrid_run(scripted_verify))


def test_execute_ticket_budget_decompose_flushes_manifest(tmp_path,
                                                          monkeypatch):
    ticket = _feat_ticket("T7")
    repo, manifest = _make_feat_repo(tmp_path, ticket)
    _feat_seams(tmp_path, monkeypatch, repo, "T7")
    cfg = _cfg(escalation={"temperatures": [0.7], "tries_per_temp": 1,
                           "max_implementer_tokens": 10})
    ok, detail, attempts = harness.execute_ticket(
        cfg, repo, ticket, telemetry={}, manifest_data=manifest)
    assert ok is True
    assert ticket["status"] == "done"
    sha = _git(repo, "rev-parse", "HEAD")
    committed = json.loads(_git(repo, "show", sha + ":tasks.json"))
    assert committed["tickets"][0]["status"] == "done"


def test_execute_ticket_stall_decompose_flushes_manifest(tmp_path,
                                                         monkeypatch):
    ticket = _feat_ticket("T8")
    repo, manifest = _make_feat_repo(tmp_path, ticket)
    _feat_seams(tmp_path, monkeypatch, repo, "T8")
    ok, detail, attempts = harness.execute_ticket(
        _cfg(), repo, ticket, telemetry={}, manifest_data=manifest)
    assert ok is True
    assert ticket["status"] == "done"
    sha = _git(repo, "rev-parse", "HEAD")
    committed = json.loads(_git(repo, "show", sha + ":tasks.json"))
    assert committed["tickets"][0]["status"] == "done"


# --------------------------------------------------------------------------
# main() delegation + dashboard sanitizer branches - T65 coverage
# --------------------------------------------------------------------------

def test_main_delegates_to_run_overnight_pass(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tasks.json").write_text(
        json.dumps({"project": "demo", "description": "d", "tickets": []}),
        encoding="utf-8")
    (repo / "harness_config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(harness.config, "load_config", lambda p: _cfg())
    monkeypatch.setattr(harness, "setup_worktree",
                        lambda root: (repo, "agent/overnight-t65"))
    seen = {}

    def fake_pass(cfg, repo_root, manifest_data, wt_dir):
        seen["args"] = (repo_root, wt_dir, manifest_data)

    monkeypatch.setattr(harness, "run_overnight_pass", fake_pass)
    monkeypatch.setattr(harness, "run_morning_triage", lambda *a: None)
    monkeypatch.setattr(harness, "write_morning_report", lambda *a: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    harness.main(repo_root=str(repo))
    root, wt, md = seen["args"]
    assert Path(root) == repo and Path(wt) == repo
    assert md["project"] == "demo"


def test_write_approved_plan_artifact_swallows_sanitizer_failure(
        tmp_path, monkeypatch):
    def boom(text):
        raise RuntimeError("sanitize down")
    monkeypatch.setattr(ac, "sanitize_machine_facts", boom)
    dashboard._write_approved_plan_artifact(str(tmp_path), "raw plan text")
    text = (tmp_path / ac.APPROVED_PLAN_FILE).read_text(encoding="utf-8")
    assert text == "raw plan text"  # raw fallback; never raises


def test_sanitize_approved_plan_artifact_branches(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    artifact = project / ac.APPROVED_PLAN_FILE
    artifact.write_text("clean plan text\n", encoding="utf-8")
    original = ac.sanitize_machine_facts
    # sanitizer missing from the module -> False, file untouched
    monkeypatch.setattr(ac, "sanitize_machine_facts", None)
    assert dashboard._sanitize_approved_plan_artifact(project) is False
    # sanitizer raises -> best-effort False
    def boom(text):
        raise RuntimeError("sanitize down")
    monkeypatch.setattr(ac, "sanitize_machine_facts", boom)
    assert dashboard._sanitize_approved_plan_artifact(project) is False
    # already-clean artifact -> False (no rewrite)
    monkeypatch.setattr(ac, "sanitize_machine_facts", original)
    assert dashboard._sanitize_approved_plan_artifact(project) is False
    assert artifact.read_text(encoding="utf-8") == "clean plan text\n"
    # missing artifact -> False
    assert dashboard._sanitize_approved_plan_artifact(
        tmp_path / "elsewhere") is False