"""Two-step TDD suite for ticket T56 (ARCHITECTURE.md §14.10).

Committed red up front; stays red until the three live-workflow blockers
land: the worktree .venv symlink (broken-symlink-safe, best-effort, with
an idempotent .git/info/exclude append), the normalize_verify_cmd
sys.executable fallback so worktree pytest runs never fail with rc=127,
the Stage-1 six-section verbatim reminder + 1-shot missing-section
heading-repair retry, and the true one-click approve->build flow
(approveAndBuild chaining compileProject after POST
/api/architect/approve-plan succeeds). Loopback probes, fake seams and
tmp_path/real-git-in-tmp fixtures only - no network, no sleeps (§6.5).
The frozen marker suites stay untouched; the zero-arg approvePlan/
compileProject seam shapes and the two-occurrence "chatHistory = []"
pin are asserted here, not relaxed.
"""
import copy
import json
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness

ROOT = Path(__file__).resolve().parent.parent

_T56_STATUS = ("Plan approved — conversational clutter cleared; "
               "building project files in isolated worktree...")


@pytest.fixture()
def base_url(tmp_path):
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG),
                                  root=str(tmp_path))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _request(method, url, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _script():
    html = dashboard.index_html()
    match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
    assert match, "index_html must contain a <script> block"
    return match.group(1)


def _js_fn(name):
    script = _script()
    match = re.search(r"function %s\(\)\s*\{(.*?)\n\}" % name,
                      script, re.DOTALL)
    assert match, "function %s not found in the script block" % name
    return match.group(1)


def _git_repo(tmp_path, name="repo"):
    """A tiny real git repo with one commit, ready for worktree isolation."""
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("seed\n", encoding="utf-8")

    def git(*args):
        proc = subprocess.run(["git", *args], cwd=str(repo),
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    git("init", "-b", "main")
    git("config", "user.email", "test@test.local")
    git("config", "user.name", "test")
    git("add", "-A")
    git("commit", "-m", "seed")
    return repo


def _seed_source_venv(root):
    """A usable .venv/bin/python inside root (the worktree source venv)."""
    bin_dir = root / ".venv" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "python").write_text("#!/bin/sh\n", encoding="utf-8")
    return root / ".venv"


def _exclude_lines(worktree):
    """The resolved gitdir's info/exclude lines (T52 _resolve_gitdir)."""
    gitdir = ac._resolve_gitdir(worktree)
    assert gitdir is not None
    path = gitdir / "info" / "exclude"
    if not path.is_file():
        return []
    return [ln.strip() for ln in
            path.read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------------
# compile_project fixtures (Stage 1-3 pipeline, fake chat + run_cmd seams)
# --------------------------------------------------------------------------

_T56_CFG = {"runtime": {"cmd_timeout_sec": 30},
            "verify": {"sanity_collect_cmd":
                       ".venv/bin/python -m pytest --collect-only -q"}}

_T56_SECTIONS = (("## Overview", "Overview body."),
                 ("## Directory Layout", "Layout body."),
                 ("## Data & Schema Contracts", "Schema body."),
                 ("## Module Boundaries & Exact Function Signatures",
                  "def f() -> int"),
                 ("## Error Handling & Invariants", "ValueError only."),
                 ("## Testability Rules", "tmp_path only; no sleeps."))


def _arch_doc(skip=(), empty=()):
    """A six-section architecture document; names in skip are dropped,
    names in empty keep the heading but an empty body."""
    parts = []
    for head, body in _T56_SECTIONS:
        if head in skip:
            continue
        parts.append(head + "\n" + ("" if head in empty else body) + "\n")
    return "\n".join(parts)


def _wrap_md(doc):
    return "```markdown\n" + doc + "\n```"


_T56_MANIFEST = {"project_name": "demo", "tickets": [
    {"id": "T1", "title": "greet", "depends_on": [],
     "scope_files": ["src/greet.py"],
     "verify_cmd": ".venv/bin/python -m pytest tests/test_greet.py -q",
     "notes": "greet returns hello", "spec_refs": ["ARCHITECTURE.md"]}]}

_T56_TEST_SRC = "def test_greet():\n    assert 'hello' == 'hello'\n"


def _tasks_reply():
    return "```json\n" + json.dumps(_T56_MANIFEST) + "\n```"


def _tests_reply():
    return ('<file path="tests/test_greet.py">\n'
            + _T56_TEST_SRC + "\n</file>\n")


def _fenced_chat(replies):
    """A compile chat seam returning the queued replies in order."""
    calls = []

    def chat(prompt):
        calls.append(prompt)
        return replies[len(calls) - 1]

    return chat, calls


def _ok_run_cmd(captured):
    def run(cmd, cwd, timeout=180):
        captured.append(str(cmd))
        return 0, "1 test collected"
    return run


# --------------------------------------------------------------------------
# A. link_venv_into_worktree (ARCHITECTURE.md §14.10)
# --------------------------------------------------------------------------

def test_link_venv_no_source_venv_returns_false(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    dest = tmp_path / "dest"
    dest.mkdir()
    assert ac.link_venv_into_worktree(src, dest) is False
    assert not (dest / ".venv").exists()


def test_link_venv_happy_path(tmp_path):
    src = _git_repo(tmp_path, name="src")
    venv = _seed_source_venv(src)
    dest = tmp_path / "dest"
    dest.mkdir()
    assert ac.link_venv_into_worktree(src, dest) is True
    link = dest / ".venv"
    assert link.is_symlink()
    assert link.resolve() == venv.resolve()
    assert (link / "bin" / "python").exists()


def test_link_venv_idempotent(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _seed_source_venv(src)
    dest = _git_repo(tmp_path, name="dest")
    assert ac.link_venv_into_worktree(src, dest) is True
    assert ac.link_venv_into_worktree(src, dest) is True
    assert (dest / ".venv").is_symlink()
    assert _exclude_lines(dest).count(".venv") == 1


def test_link_venv_replaces_dangling(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    venv = _seed_source_venv(src)
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / ".venv").symlink_to(tmp_path / "nowhere")
    assert ac.link_venv_into_worktree(src, dest) is True
    assert (dest / ".venv").resolve() == venv.resolve()


def test_link_venv_preserves_real_dir(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _seed_source_venv(src)
    dest = tmp_path / "dest"
    dest.mkdir()
    real = dest / ".venv"
    real.mkdir()
    (real / "marker").write_text("keep\n", encoding="utf-8")
    assert ac.link_venv_into_worktree(src, dest) is True
    assert (dest / ".venv" / "marker").is_file()


def test_link_venv_oserror_non_fatal(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    _seed_source_venv(src)
    dest = tmp_path / "dest"
    dest.mkdir()

    def boom(*args, **kwargs):
        raise OSError("read-only fs")

    monkeypatch.setattr(Path, "symlink_to", boom)
    assert ac.link_venv_into_worktree(src, dest) is False
    assert not (dest / ".venv").exists()


def test_link_venv_exclude_content_and_idempotent(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _seed_source_venv(src)
    dest = _git_repo(tmp_path, name="dest")
    info = dest / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    # No trailing newline on the seed: exercises the chunk-append branch.
    (info / "exclude").write_text(".keep", encoding="utf-8")
    assert ac.link_venv_into_worktree(src, dest) is True
    lines = _exclude_lines(dest)
    assert ".keep" in lines and lines.count(".venv") == 1
    ac.link_venv_into_worktree(src, dest)
    assert _exclude_lines(dest).count(".venv") == 1


# --------------------------------------------------------------------------
# B. prepare_target integration (source venv -> worktree)
# --------------------------------------------------------------------------

def test_prepare_target_links_venv_into_worktree(tmp_path):
    repo = _git_repo(tmp_path, name="proj")
    venv = _seed_source_venv(repo)
    out = ac.prepare_target(str(repo))
    assert out["ok"] is True and out["mode"] == "worktree"
    wt = Path(out["target"])
    assert (wt / ".venv").is_symlink()
    assert (wt / ".venv").resolve() == venv.resolve()
    assert ".venv" in _exclude_lines(wt)
    # A non-repo target is initialized first, then worktree-isolated
    # and linked the same way (the init-then-worktree return path).
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _seed_source_venv(fresh)
    out2 = ac.prepare_target(str(fresh))
    assert out2["ok"] is True and out2["mode"] == "worktree"
    wt2 = Path(out2["target"])
    # The bootstrap committed the seeded .venv, so this worktree
    # checkout carries a real venv copy - the link helper correctly
    # refuses to clobber it, and the worktree still ends up with a
    # usable .venv/bin/python either way.
    assert (wt2 / ".venv" / "bin" / "python").exists()


def test_prepare_target_without_source_venv(tmp_path):
    repo = _git_repo(tmp_path, name="plain")
    out = ac.prepare_target(str(repo))
    assert out["ok"] is True and out["mode"] == "worktree"
    wt = Path(out["target"])
    assert not (wt / ".venv").exists()


def test_prepare_target_worktree_failure_propagates(tmp_path):
    repo = _git_repo(tmp_path, name="fail")
    _seed_source_venv(repo)

    def fake_run(cmd, cwd, timeout=180):
        if cmd[:3] == ["git", "worktree", "add"]:
            return 1, "worktree add failed on purpose"
        return ac.default_run_cmd(cmd, cwd, timeout)

    out = ac.prepare_target(str(repo), run_cmd=fake_run)
    assert out["ok"] is False


# --------------------------------------------------------------------------
# C. harness.setup_worktree integration
# --------------------------------------------------------------------------

def test_setup_worktree_links_venv(tmp_path):
    repo = _git_repo(tmp_path, name="orepo")
    venv = _seed_source_venv(repo)
    wt_dir, branch = harness.setup_worktree(repo)
    assert branch.startswith("agent/overnight-")
    assert (wt_dir / ".venv").is_symlink()
    assert (wt_dir / ".venv").resolve() == venv.resolve()


# --------------------------------------------------------------------------
# D. normalize_verify_cmd (rc=127 prevention, ARCHITECTURE.md §14.10)
# --------------------------------------------------------------------------

def test_normalize_verify_unchanged_when_venv_present(tmp_path):
    _seed_source_venv(tmp_path)
    cmd = ".venv/bin/python -m pytest tests/t.py -q"
    assert ac.normalize_verify_cmd(cmd, str(tmp_path)) == cmd


def test_normalize_verify_rewrites_when_absent(tmp_path):
    cmd = ".venv/bin/python -m pytest tests/t.py -q"
    out = ac.normalize_verify_cmd(cmd, str(tmp_path))
    assert out == sys.executable + " -m pytest tests/t.py -q"


def test_normalize_verify_rewrites_dangling(tmp_path):
    (tmp_path / ".venv").symlink_to(tmp_path / "nowhere")
    cmd = ".venv/bin/python -m pytest -q"
    assert ac.normalize_verify_cmd(cmd, str(tmp_path)) == sys.executable + " -m pytest -q"


def test_normalize_verify_non_matching_unchanged(tmp_path):
    assert ac.normalize_verify_cmd("custom-collect -q", str(tmp_path)) == "custom-collect -q"
    exe_cmd = sys.executable + " -m pytest -q"
    assert ac.normalize_verify_cmd(exe_cmd, str(tmp_path)) == exe_cmd
    assert ac.normalize_verify_cmd("", str(tmp_path)) == ""
    assert ac.normalize_verify_cmd(None, str(tmp_path)) is None


def test_run_scoped_verify_normalizes_missing_venv(tmp_path, monkeypatch):
    captured = []

    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        captured.append(cmd)
        return 0, "ok"

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    wt = tmp_path / "wt"
    (wt / ".git").mkdir(parents=True)  # a repo/worktree cwd
    ticket = {"verify_cmd": ".venv/bin/python -m pytest tests/t.py -q"}
    rc, out = harness.run_scoped_verify(wt, ticket)
    assert rc == 0
    assert captured[-1] == sys.executable + " -m pytest tests/t.py -q"
    # A plain (non-repo) cwd leaves the command byte-identical - the
    # frozen FakeRunCmd exact-match scaffolds rely on this passthrough.
    plain = tmp_path / "plain"
    plain.mkdir()
    harness.run_scoped_verify(plain, ticket)
    assert captured[-1] == ".venv/bin/python -m pytest tests/t.py -q"


def test_compile_collect_normalizes_missing_venv(tmp_path):
    captured = []
    chat, calls = _fenced_chat([_wrap_md(_arch_doc()), _tasks_reply(),
                                _tests_reply()])
    ok, manifest, errors, written = ac.compile_project(
        _T56_CFG, "idea", str(tmp_path / "p"), chat,
        run_cmd=_ok_run_cmd(captured))
    assert ok is True
    assert captured and captured[0].startswith(sys.executable)
    assert "--collect-only" in captured[0]


# --------------------------------------------------------------------------
# E. Stage-1 heading-repair retry (six-section rule, BASE_ARCHITECTURE §8)
# --------------------------------------------------------------------------

def test_stage1_missing_section_one_shot_retry_succeeds(tmp_path):
    missing = _arch_doc(skip=("## Testability Rules",))
    chat, calls = _fenced_chat([_wrap_md(missing), _wrap_md(_arch_doc()),
                                _tasks_reply(), _tests_reply()])
    captured = []
    ok, manifest, errors, written = ac.compile_project(
        _T56_CFG, "idea", str(tmp_path / "p"), chat,
        run_cmd=_ok_run_cmd(captured))
    assert ok is True and errors == []
    assert "ARCHITECTURE.md" in written
    assert len(calls) == 4  # stage 1 + repair retry + stage 2 + stage 3


def test_stage1_retry_is_single_shot(tmp_path):
    missing = _arch_doc(skip=("## Testability Rules",))
    chat, calls = _fenced_chat([_wrap_md(missing), _wrap_md(missing)])
    ok, manifest, errors, written = ac.compile_project(
        _T56_CFG, "idea", str(tmp_path / "p"), chat,
        run_cmd=_ok_run_cmd([]))
    assert ok is False
    assert len(calls) == 2  # exactly one automatic retry, never more
    assert errors and errors[0].startswith("stage 1:")


def test_stage1_retry_prompt_names_missing_sections(tmp_path):
    missing = _arch_doc(skip=("## Testability Rules",))
    chat, calls = _fenced_chat([_wrap_md(missing), _wrap_md(_arch_doc()),
                                _tasks_reply(), _tests_reply()])
    ac.compile_project(_T56_CFG, "idea", str(tmp_path / "p"), chat,
                       run_cmd=_ok_run_cmd([]))
    assert len(calls) == 4
    assert "Testability Rules" in calls[1]
    assert "REPAIR" in calls[1]


def test_stage1_empty_section_no_retry(tmp_path):
    doc = _arch_doc(empty=("## Overview",))
    chat, calls = _fenced_chat([_wrap_md(doc)])
    ok, manifest, errors, written = ac.compile_project(
        _T56_CFG, "idea", str(tmp_path / "p"), chat,
        run_cmd=_ok_run_cmd([]))
    assert ok is False
    assert len(calls) == 1  # empty sections are a content issue, not a retry
    assert any("empty section" in e for e in errors)


def test_stage1_mixed_errors_no_retry(tmp_path):
    doc = _arch_doc(skip=("## Testability Rules",), empty=("## Overview",))
    chat, calls = _fenced_chat([_wrap_md(doc)])
    ok, manifest, errors, written = ac.compile_project(
        _T56_CFG, "idea", str(tmp_path / "p"), chat,
        run_cmd=_ok_run_cmd([]))
    assert ok is False
    assert len(calls) == 1  # retry fires only when missing-only
    assert any("missing section" in e for e in errors)
    assert any("empty section" in e for e in errors)


def test_stage1_retry_swallows_seam_error(tmp_path):
    # The retry is best-effort: when the chat seam raises mid-repair (an
    # exhausted fake, a transport failure), the compile degrades to the
    # original stage-1 errors instead of crashing.
    chat, calls = _fenced_chat(
        [_wrap_md(_arch_doc(skip=("## Testability Rules",)))])
    ok, manifest, errors, written = ac.compile_project(
        _T56_CFG, "idea", str(tmp_path / "p"), chat,
        run_cmd=_ok_run_cmd([]))
    assert ok is False
    assert len(calls) == 2  # retry attempted; its chat call raised inside
    assert errors and errors[0].startswith("stage 1:")


# --------------------------------------------------------------------------
# F. Six-section prompt reinforcement + docs encoding
# --------------------------------------------------------------------------

def test_extending_prompt_reminds_verbatim_headings():
    prompt = ac.build_architecture_prompt(
        "idea", existing_context={"architecture_md": "## 7. Extras\nold"})
    low = prompt.lower()
    assert "verbatim" in low
    for name in ac.STAGE1_SECTIONS:
        assert name in prompt
    assert "at least these six level-2 sections" in prompt  # frozen pin
    assert "exactly these six level-2 sections" not in prompt


def test_docs_encode_six_section_rule():
    base = (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "six" in base.lower()
    for name in ("Overview", "Directory Layout", "Testability Rules"):
        assert name in base
    harness_doc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert ".venv" in harness_doc
    assert "approve-plan" in harness_doc


def test_single_script_and_approve_route_known():
    html = dashboard.index_html()
    assert html.count("<script>") == 1
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/architect/approve-plan"' in src


# --------------------------------------------------------------------------
# G. POST /api/architect/approve-plan + approveAndBuild JS contract
# --------------------------------------------------------------------------

def test_approve_plan_endpoint_200_writes_artifact(base_url, tmp_path):
    target = tmp_path / "proj"
    status, body = _request("POST", base_url + "/api/architect/approve-plan",
                            {"target_path": str(target),
                             "transcript": "user: I want a CLI tool\n"
                                           "assistant: Got it!"})
    assert status == 200 and body["ok"] is True
    assert body["plan_chars"] > 0
    artifact = target / ac.APPROVED_PLAN_FILE
    assert artifact.is_file()
    text = artifact.read_text(encoding="utf-8")
    assert "I want a CLI tool" in text


def test_approve_plan_endpoint_400_bad_shape(base_url, tmp_path):
    status, body = _request("POST", base_url + "/api/architect/approve-plan",
                            {"target_path": str(tmp_path)})
    assert status == 400 and "error" in body


def test_approve_plan_endpoint_502(monkeypatch, base_url, tmp_path):
    def boom(payload):
        raise RuntimeError("seam down")

    monkeypatch.setattr(dashboard, "architect_approve_plan", boom)
    status, body = _request("POST", base_url + "/api/architect/approve-plan",
                            {"target_path": str(tmp_path), "transcript": "x"})
    assert status == 502 and "error" in body


def test_approve_plan_get_405(base_url):
    status, body = _request("GET", base_url + "/api/architect/approve-plan")
    assert status == 405


def test_approve_and_build_js_contract():
    script = _script()
    body = _js_fn("approveAndBuild")
    assert '"/api/architect/approve-plan"' in body
    assert "compileProject()" in body
    assert _T56_STATUS in body
    assert body.index("compileProject()") > body.index("/api/architect/approve-plan")
    assert "return" in body  # early returns on failure paths
    approve = _js_fn("approvePlan")
    assert "approveAndBuild()" in approve
    assert script.count("chatHistory = []") == 2  # frozen pin


# --------------------------------------------------------------------------
# H. tasks.json manifest entry
# --------------------------------------------------------------------------

def test_t56_manifest_entry():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = {t.get("id"): t for t in data.get("tickets", [])}
    assert "T56" in tickets
    t56 = tickets["T56"]
    assert t56.get("status") in ("pending", "done")
    assert t56.get("verify_cmd") == (
        ".venv/bin/python -m pytest tests/test_worktree_venv_and_oneclick.py -q")
    assert ("tests/test_worktree_venv_and_oneclick.py"
            in t56.get("scope_files", []))