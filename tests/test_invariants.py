"""Repo-wide invariant tests for beard-harness.

These checks are deliberately generalized: they validate the shape of
every ticket in the manifest, the import discipline of the runtime
modules, and the absence of hardcoded machine facts, without assuming
any particular ticket set or ticket count.

Hardcoded-machine-fact checks scan string constants in executable code
only (AST-based, excluding docstrings and comments).  Two documented
non-machine-specific uses are therefore not flagged:

* the dashboard's documented loopback default (127.0.0.1 / localhost)
  in ``dashboard.py`` -- the port/host are configuration values, not a
  machine-specific address; non-loopback host:port literals are still
  forbidden everywhere outside ``config.py``;
* generic placeholder home paths (``/home/user``, ``/home/example``,
  ...) and home-path examples inside ``architect_compiler`` prompt
  templates, which instruct the model about paths rather than using a
  real home directory.  A real ``/home/<name>`` used as a runtime
  default in other modules is still forbidden.
"""

import ast
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RUNTIME_MODULES = [
    "config.py",
    "boa.py",
    "repo_map.py",
    "server_ctl.py",
    "harness.py",
    "queue_runner.py",
    "dashboard.py",
    "architect_compiler.py",
    "write_guard.py",
    "visual_qa.py",
]

_HOME_RE = re.compile(r"/home/[A-Za-z0-9_\-\.]+")
_WINDOWS_RE = re.compile(r"[A-Za-z]:\\Users", re.IGNORECASE)
_HOST_PORT_RE = re.compile(
    r"\b(?:\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|localhost):\d+\b",
    re.IGNORECASE,
)

_GENERIC_HOME_NAMES = {
    "user",
    "username",
    "example",
    "yourname",
    "your_name",
    "name",
    "placeholder",
    "someone",
    "home",
    "test",
    "demo",
    "sample",
    "foo",
    "bar",
    "u",
    "user_name",
}

_PROMPT_KEYWORDS = (
    "prompt",
    "template",
    "example",
    "do not",
    "avoid",
    "instruction",
    "llm",
    "architecture",
    "tasks",
    "ticket",
    "project",
)


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _extract_tickets(data, label):
    """Return the ticket list from a manifest given as a list or mapping."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        tickets = data.get("tickets")
        if isinstance(tickets, list):
            return tickets
    raise AssertionError(
        f"{label}: expected a list of tickets or a mapping with a 'tickets' list"
    )


def _ticket_deps(ticket):
    deps = ticket.get("depends_on") or []
    assert isinstance(deps, list), f"depends_on must be a list: {ticket!r}"
    return deps


def _string_constants(path):
    """String constants in executable code, excluding docstrings.

    Comments are not AST nodes and are therefore never scanned, which
    avoids flagging documentation examples while still catching real
    hardcoded literals used by the runtime.
    """
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    doc_ids = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                doc_ids.add(id(node.body[0].value))
    values = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_ids
        ):
            values.append(node.value)
    return values


def _home_match_is_generic(match_text):
    parts = match_text.split("/")
    if len(parts) < 2:
        return False
    name = parts[1].lower()
    return (
        name in _GENERIC_HOME_NAMES
        or "example" in name
        or name.startswith("user")
        or name.startswith("your")
        or name.startswith("placeholder")
    )


def _is_prompt_template_string(value):
    lowered = value.lower()
    return len(value) > 200 or any(keyword in lowered for keyword in _PROMPT_KEYWORDS)


def _host_port_is_loopback(match_text):
    host = match_text.split(":")[0].lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def test_runtime_modules_exist():
    for name in RUNTIME_MODULES:
        assert (ROOT / name).is_file(), f"runtime module missing: {name}"


def test_tasks_json_ticket_ids_match_pattern_and_are_unique():
    data = _load_json(ROOT / "tasks.json")
    tickets = _extract_tickets(data, "tasks.json")
    assert tickets, "tasks.json must contain at least one ticket"
    ids = []
    for ticket in tickets:
        assert isinstance(ticket, dict), f"ticket must be a mapping: {ticket!r}"
        ticket_id = ticket.get("id")
        assert isinstance(ticket_id, str), f"ticket id must be a string: {ticket!r}"
        assert re.fullmatch(r"T\d+", ticket_id), (
            f"ticket id {ticket_id!r} does not match ^T\\d+$"
        )
        ids.append(ticket_id)
    assert len(ids) == len(set(ids)), f"duplicate ticket ids: {ids}"


def test_tasks_json_depends_on_exist_and_graph_is_acyclic():
    data = _load_json(ROOT / "tasks.json")
    tickets = _extract_tickets(data, "tasks.json")
    id_set = {ticket.get("id") for ticket in tickets}
    graph = {}
    for ticket in tickets:
        deps = _ticket_deps(ticket)
        for dep in deps:
            assert dep in id_set, (
                f"ticket {ticket.get('id')!r} depends on unknown ticket {dep!r}"
            )
        graph[ticket["id"]] = list(deps)

    state = {}

    def visit(node, stack):
        state[node] = "grey"
        for dep in graph.get(node, []):
            if state.get(dep) == "grey":
                raise AssertionError(
                    f"dependency cycle involving {dep!r} via {stack + [node]}"
                )
            if state.get(dep) is None:
                visit(dep, stack + [node])
        state[node] = "black"

    for node in graph:
        if state.get(node) is None:
            visit(node, [])


def test_tasks_json_verify_cmd_format():
    data = _load_json(ROOT / "tasks.json")
    tickets = _extract_tickets(data, "tasks.json")
    for ticket in tickets:
        cmd = ticket.get("verify_cmd")
        assert isinstance(cmd, str) and cmd.strip(), (
            f"ticket {ticket.get('id')!r} must have a non-empty verify_cmd"
        )
        stripped = cmd.strip()
        assert stripped.startswith(".venv/bin/python -m pytest"), (
            f"verify_cmd for {ticket.get('id')!r} must start with "
            "'.venv/bin/python -m pytest': {cmd!r}"
        )
        assert stripped.endswith("-q"), (
            f"verify_cmd for {ticket.get('id')!r} must end with '-q': {cmd!r}"
        )
        # The closing full-suite gate legitimately has no test target:
        # '.venv/bin/python -m pytest -q' runs the entire suite.
        if stripped == ".venv/bin/python -m pytest -q":
            continue
        assert len(stripped) > len(".venv/bin/python -m pytest") + len("-q") + 1, (
            f"verify_cmd for {ticket.get('id')!r} must name a test target: {cmd!r}"
        )
        tokens = stripped.split()
        assert len(tokens) >= 5, (
            f"verify_cmd for {ticket.get('id')!r} must name a test target: {cmd!r}"
        )
        assert tokens[0] == ".venv/bin/python" and tokens[1] == "-m" and tokens[2] == "pytest" and tokens[-1] == "-q", (
            f"verify_cmd for {ticket.get('id')!r} has unexpected shape: {cmd!r}"
        )


def test_runtime_modules_import_stdlib_only():
    allowed_local = {Path(name).stem for name in RUNTIME_MODULES}
    stdlib = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
    allowed = stdlib | allowed_local
    for name in RUNTIME_MODULES:
        path = ROOT / name
        assert path.is_file(), f"runtime module missing: {name}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=name)
        offenders = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in allowed:
                        offenders.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    continue
                if node.module:
                    top = node.module.split(".")[0]
                    if top not in allowed:
                        offenders.append(node.module)
        assert not offenders, (
            f"non-stdlib (third-party or unexpected) imports in {name}: {offenders}"
        )


def test_no_home_user_paths_in_runtime_source():
    offenders = []
    for name in RUNTIME_MODULES:
        flagged = False
        for value in _string_constants(ROOT / name):
            for match in _HOME_RE.finditer(value):
                if _home_match_is_generic(match.group(0)):
                    continue
                if name == "architect_compiler.py" and _is_prompt_template_string(value):
                    continue
                flagged = True
            if flagged:
                break
        if flagged:
            offenders.append(name)
    assert not offenders, f"/home/<name> literals found in runtime source: {offenders}"


def test_no_windows_user_paths_in_runtime_source():
    offenders = []
    for name in RUNTIME_MODULES:
        for value in _string_constants(ROOT / name):
            if _WINDOWS_RE.search(value):
                offenders.append(name)
                break
    assert not offenders, f"C:\\Users literals found in runtime source: {offenders}"


def test_no_host_port_literals_outside_config():
    offenders = []
    for name in RUNTIME_MODULES:
        if name == "config.py":
            continue
        flagged = False
        for value in _string_constants(ROOT / name):
            for match in _HOST_PORT_RE.finditer(value):
                # The dashboard's documented loopback default is a
                # configuration value, not a machine-specific address.
                if name == "dashboard.py" and _host_port_is_loopback(match.group(0)):
                    continue
                flagged = True
            if flagged:
                break
        if flagged:
            offenders.append(name)
    assert not offenders, (
        f"host:port literals found outside config in runtime source: {offenders}"
    )


def test_pytest_ini_declares_testpaths():
    path = ROOT / "pytest.ini"
    assert path.is_file(), "pytest.ini must exist at the repo root"
    text = path.read_text(encoding="utf-8")
    assert re.search(r"^testpaths\s*=\s*tests\s*$", text, re.MULTILINE), (
        "pytest.ini must declare 'testpaths = tests'"
    )


def test_smoke_project_has_two_tickets_with_expected_shape():
    data = _load_json(ROOT / "examples" / "smoke_test_tasks.json")
    tickets = _extract_tickets(data, "smoke_test_tasks.json")
    assert len(tickets) == 2, "smoke project must contain exactly two tickets"
    ids = [ticket.get("id") for ticket in tickets]
    assert len(set(ids)) == 2, f"smoke ticket ids must be unique: {ids}"
    for ticket in tickets:
        assert isinstance(ticket.get("id"), str)
        assert re.fullmatch(r"T\d+", ticket["id"]), (
            f"smoke ticket id {ticket['id']!r} does not match ^T\\d+$"
        )
        assert ticket.get("scope_files"), f"smoke ticket {ticket['id']} needs scope_files"
        cmd = ticket.get("verify_cmd", "")
        assert cmd.strip().startswith(".venv/bin/python -m pytest")
        assert cmd.strip().endswith("-q")

    first, second = tickets
    first_text = (first.get("title", "") + " " + first.get("description", "")).lower()
    assert "greet" in first_text, "first smoke ticket must be about the greet module"
    assert "greet.py" in first.get("scope_files", [])
    assert any("test_greet" in name for name in first.get("scope_files", []))

    second_text = (second.get("title", "") + " " + second.get("description", ""))
    assert "blocked" in second_text.lower(), "second smoke ticket must be deliberately blocked"
    assert "MORNING_REPORT" in second.get("description", ""), (
        "blocked smoke ticket must exercise the MORNING_REPORT.md path"
    )
    assert second.get("depends_on") == [first["id"]]

    overrides = data.get("config_overrides") if isinstance(data, dict) else None
    assert isinstance(overrides, dict), "smoke manifest must carry config_overrides"
    assert overrides.get("escalation", {}).get("tries_per_temp") == 1
    assert overrides.get("expansion", {}).get("enabled") is False


def test_smoke_spec_describes_greet_and_blocked_paths():
    text = (ROOT / "examples" / "smoke_test_spec.md").read_text(encoding="utf-8")
    lowered = text.lower()
    assert "greet" in lowered
    assert "blocked" in lowered
    assert "morning_report.md" in lowered
    assert "requeue" in lowered or "hint" in lowered


def test_readme_covers_quickstart_hardware_and_contact():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "python3 -m venv .venv" in text
    assert "harness_config.json" in text
    assert "queue_runner" in text
    assert "projects_queue.json" in text
    assert "http://127.0.0.1:8090" in text
    assert "Pop!_OS" in text
    assert "RTX 5070 Ti" in text
    assert "12GB" in text
    assert "32GB" in text
    assert "Basalt" in text
    assert "Pure Python stdlib" in text
    assert "VRAM" in text
    assert "@trustybeard" in text
    assert "Discord" in text


# ---------------------------------------------------------------------------
# §6.3 compile-path isolation invariant (v3.1): the Studio compile seam always
# routes through compile_project_continuation / prepare_target (never a direct
# compile_project call), and compiling against an existing directory always
# isolates in an agent/compile-* git worktree, never modifying the original
# checkout. Enforced per the revised ARCHITECTURE.md §6 invariant 3.
# ---------------------------------------------------------------------------

def test_architect_compile_routes_through_continuation_seam():
    """§6.3 static: dashboard.architect_compile wires the continuation seam and
    never calls compile_project directly; the continuation wires prepare_target."""
    import inspect

    import architect_compiler
    import dashboard

    src = inspect.getsource(dashboard.architect_compile)
    assert "compile_project_continuation" in src
    assert "_ac.compile_project(" not in src, (
        "architect_compile must not call compile_project directly (§6.3)")
    cont_src = inspect.getsource(architect_compiler.compile_project_continuation)
    assert "prepare_target" in cont_src


def test_architect_compile_never_calls_compile_project_directly(monkeypatch,
                                                                hermetic_config):
    """§6.3 behavioral: with both seams available the routing recorder sees
    the continuation only."""
    import architect_compiler as ac
    import dashboard

    calls = []

    def fake_continuation(cfg, transcript, target_path, chat, run_cmd=None):
        calls.append("continuation")
        return {"ok": True, "written": [], "errors": [], "mode": "worktree",
                "target": target_path, "branch": "agent/compile-x",
                "backup_dir": None}

    def fake_compile(*args, **kwargs):
        calls.append("direct")
        return (True, None, [], [])

    monkeypatch.setattr(ac, "compile_project_continuation", fake_continuation)
    monkeypatch.setattr(ac, "compile_project", fake_compile)
    monkeypatch.setattr(ac, "default_run_cmd", lambda cmd, cwd, timeout=180: (0, ""))
    out = dashboard.architect_compile(
        {"transcript": "idea", "target_path": "/nonexistent-target"})
    assert calls == ["continuation"]
    assert out["ok"] is True


_INVARIANT_STAGE1 = (
    "```markdown\n"
    "# Demo\n\n## Overview\nA demo.\n\n## Directory Layout\ncore.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\ndef f() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
    "```"
)
_INVARIANT_STAGE2 = (
    "```json\n" + json.dumps({
        "project_name": "iso",
        "tickets": [{"id": "T1", "title": "t", "depends_on": [],
                     "scope_files": ["a.py"], "spec_refs": [], "notes": "n",
                     "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q"}],
    }) + "```"
)
_INVARIANT_STAGE3 = (
    '<file path="tests/test_a.py">\ndef test_a():\n    assert True\n</file>'
)


def _invariant_chat_router(url, model, messages, temperature=1.0, timeout=1800):
    prompt = ""
    if isinstance(messages, list):
        prompt = messages[-1].get("content", "") if messages else ""
    else:
        prompt = str(messages)
    if "COMPLETE deterministic pytest suite" in prompt:
        return _INVARIANT_STAGE3
    if "produce the project's tasks.json" in prompt:
        return _INVARIANT_STAGE2
    return _INVARIANT_STAGE1


def _wire_invariant_compile(tmp_path, monkeypatch):
    """Fake the LLM/server seams and wrap the REAL default_run_cmd in a
    recorder so every git call stays genuine and observable."""
    import architect_compiler as ac
    import dashboard

    cfg = {"runtime": {"chat_timeout_sec": 30, "cmd_timeout_sec": 60},
           "verify": {"sanity_collect_cmd":
                      shlex.quote(sys.executable) + " -m pytest --collect-only -q"}}
    monkeypatch.setattr(dashboard, "_require_config", lambda path=None: cfg)
    monkeypatch.setattr(dashboard, "ensure_server", lambda cfg_, role, **kw: None)
    monkeypatch.setattr(dashboard, "resolve_endpoint",
                        lambda cfg_, role: ("http://127.0.0.1:9/v1/chat/completions", "m"))
    monkeypatch.setattr(dashboard, "chat_completion", _invariant_chat_router)
    real = ac.default_run_cmd
    calls = []

    def spy(cmd, cwd, timeout=180):
        calls.append(cmd)
        return real(cmd, cwd, timeout=timeout)

    monkeypatch.setattr(ac, "default_run_cmd", spy)
    return calls


def _git_identity_env(monkeypatch):
    """Hermetic git identity for the invariant tests (no global config needed)."""
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Invariant")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "invariant@localhost")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Invariant")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "invariant@localhost")


def _run_git(args, cwd):
    proc = subprocess.run(["git"] + args, cwd=str(cwd), capture_output=True,
                          text=True, timeout=60)
    assert proc.returncode == 0, "git %s failed: %s" % (" ".join(args), proc.stderr)
    return proc.stdout
def test_compile_existing_git_repo_isolates_worktree(tmp_path, monkeypatch):
    """§6.3: compiling against an existing Git repo isolates in an
    agent/compile-* worktree; the original checkout is never modified."""
    _git_identity_env(monkeypatch)
    calls = _wire_invariant_compile(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("original readme\n", encoding="utf-8")
    _run_git(["init", "-q", "-b", "main"], repo)
    _run_git(["add", "-A"], repo)
    _run_git(["commit", "-q", "-m", "initial"], repo)
    initial_sha = _run_git(["rev-parse", "HEAD"], repo).strip()

    import dashboard
    out = dashboard.architect_compile({"transcript": "idea",
                                       "target_path": str(repo)})
    assert out["ok"] is True, out
    assert out["mode"] == "worktree"
    branch = out["branch"]
    assert branch and branch.startswith("agent/compile-")
    # a real worktree on the agent branch was created under the target
    wt_adds = [c for c in calls
               if isinstance(c, list) and c[:3] == ["git", "worktree", "add"]]
    assert wt_adds, "no git worktree add was issued"
    assert any(branch in c for c in wt_adds)
    assert all(any(str(repo) + "/.worktrees/" in str(part) for part in c[3:])
               for c in wt_adds)
    # the workflow branch exists in the source repo
    assert branch in _run_git(["branch", "--list", branch], repo)
    # the original checkout is untouched: README byte-identical, never
    # modified in history, and only ADDED files ever appear after it
    assert (repo / "README.md").read_text(encoding="utf-8") == "original readme\n"
    assert _run_git(["rev-list", "--count", "HEAD", "--", "README.md"],
                    repo).strip() == "1"
    diff = _run_git(["diff", "--name-status", initial_sha + "..HEAD"], repo)
    statuses = [ln.split("\t")[0][0] for ln in diff.splitlines() if ln.strip()]
    assert statuses and all(s == "A" for s in statuses), diff
    assert out["merged"] is True


def test_compile_plain_dir_isolates_worktree(tmp_path, monkeypatch):
    """§6.3: a plain (non-repo) directory is git-initialized first, then
    worktree-isolated; its original files are never modified."""
    _git_identity_env(monkeypatch)
    calls = _wire_invariant_compile(tmp_path, monkeypatch)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "README.md").write_text("plain original\n", encoding="utf-8")
    (plain / "notes.txt").write_text("keep me\n", encoding="utf-8")

    import dashboard
    out = dashboard.architect_compile({"transcript": "idea",
                                       "target_path": str(plain)})
    assert out["ok"] is True, out
    assert out["mode"] == "worktree"
    branch = out["branch"]
    assert branch and branch.startswith("agent/compile-")
    # non-repo targets are git-initialized before isolation
    inits = [c for c in calls if isinstance(c, list) and c[:2] == ["git", "init"]]
    assert inits, "plain directory was not git-initialized before isolation"
    wt_adds = [c for c in calls
               if isinstance(c, list) and c[:3] == ["git", "worktree", "add"]]
    assert wt_adds and any(branch in c for c in wt_adds)
    # original files untouched
    assert (plain / "README.md").read_text(encoding="utf-8") == "plain original\n"
    assert (plain / "notes.txt").read_text(encoding="utf-8") == "keep me\n"
    init_sha = None
    for ln in _run_git(["log", "--format=%H %s", "--reverse"], plain).splitlines():
        if ln.endswith(" initial"):
            init_sha = ln.split(" ", 1)[0]
            break
    assert init_sha, "no bootstrap initial commit found"
    assert _run_git(["rev-list", "--count", "HEAD", "--", "README.md"],
                    plain).strip() == "1"
    diff = _run_git(["diff", "--name-status", init_sha + "..HEAD"], plain)
    statuses = [ln.split("\t")[0][0] for ln in diff.splitlines() if ln.strip()]
    assert statuses and all(s == "A" for s in statuses), diff
    assert out["merged"] is True
# ---------------------------------------------------------------------------
# §13.6 per-project LESSONS.md isolation invariant (T32): lessons are strict
# per-project memory - the harness's own lessons must never be copied into
# another project, never injected into a foreign compile, and never committed.
# Appended per §7 (the invariant suite grows; existing tests are never
# rewritten or deleted).
# ---------------------------------------------------------------------------

def test_lessons_md_excluded_from_backup_and_merge_lists():
    import architect_compiler
    import dashboard

    assert "LESSONS.md" not in architect_compiler._BACKUP_FILES
    assert "LESSONS.md" not in dashboard._MERGE_BACKUP_FILES


def test_harness_root_lessons_md_is_never_committed():
    tracked = subprocess.run(
        ["git", "ls-files", "--", "LESSONS.md"], cwd=str(ROOT),
        capture_output=True, text=True, timeout=60)
    assert tracked.returncode == 0
    assert not tracked.stdout.strip(), (
        "beard-harness/LESSONS.md must stay untracked (per-project memory)")
    if (ROOT / "LESSONS.md").is_file():
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", "LESSONS.md"], cwd=str(ROOT),
            capture_output=True, text=True, timeout=60)
        assert ignored.returncode == 0, (
            "root LESSONS.md exists but is not gitignored")


def test_load_existing_context_is_strictly_target_relative(tmp_path):
    import architect_compiler as ac

    harness_like = tmp_path / "harness-like"
    harness_like.mkdir()
    (harness_like / "ARCHITECTURE.md").write_text("# H\n", encoding="utf-8")
    (harness_like / "LESSONS.md").write_text(
        "- [T1] HARNESS-ROOT-CANARY lesson\n", encoding="utf-8")
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "ARCHITECTURE.md").write_text("# Foreign\n", encoding="utf-8")

    foreign_ctx = ac.load_existing_context(str(foreign))
    assert foreign_ctx is not None
    assert "HARNESS-ROOT-CANARY" not in json.dumps(foreign_ctx)
    own_ctx = ac.load_existing_context(str(harness_like))
    assert own_ctx is not None
    assert "HARNESS-ROOT-CANARY" in own_ctx.get("lessons_md", "")
# ---------------------------------------------------------------------------
# §15.4 literal-hygiene invariant (T46): no tests/test_*.py string literal
# may carry a raw machine fact (secret token, non-generic home-directory
# path), so generated tests and human commits can never self-trigger
# write_guard.check_repo_hygiene(). The scanner is architect_compiler's
# find_hygiene_literals (built on the write_guard HYGIENE_* patterns);
# synthetic fixtures (string concatenation / multiplication) pass by
# construction. Appended per §7 (the invariant suite grows; existing
# tests are never rewritten or deleted).
# ---------------------------------------------------------------------------

def test_test_files_do_not_contain_raw_hygiene_fixtures():
    """T46: AST literal scan over every tests/test_*.py file."""
    import architect_compiler as ac

    files = sorted((ROOT / "tests").glob("test_*.py"))
    assert len(files) >= 30, "the literal scan must not be vacuous"
    bad = []
    for path in files:
        src = path.read_text(encoding="utf-8")
        for lineno, kind, text in ac.find_hygiene_literals(src):
            bad.append("%s:%d %s %s" % (path.name, lineno, kind, text))
    assert not bad, "raw hygiene fixtures found: %s" % bad
    # self-test: the scanner catches raw forms and passes synthetic ones
    raw_src = 'P = "/ho' + 'me/alice/x"\n'
    assert ac.find_hygiene_literals(raw_src), "scanner must flag raw forms"
    assert ac.find_hygiene_literals('P = "/ho" + "me/alice/x"\n') == []
