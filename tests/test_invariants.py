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
