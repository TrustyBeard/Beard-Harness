"""T72 red suite: automatic ticket-id normalization (ARCHITECTURE.md §22,
HARNESS_ARCHITECTURE.md §31).

Two-Step TDD: committed red before config.normalize_manifest_ticket_ids and
the three compiler wiring sites (compile_project stage 2, the
compile_project_continuation/adopt_existing_project pipeline and
expand_architecture_scope) land in the green phase.

Sections: A pure helper semantics, B compile_project stage-2 wiring,
C adopt/expand wiring + frozen-shape stability.
Hermetic: scripted chat seams, tmp_path targets, no network, no sleeps.
"""
import copy
import json
import subprocess
import sys

import pytest

import config
import architect_compiler as ac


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

VERIFY_CFG = {
    "verify": {"sanity_collect_cmd":
               "%s -m pytest --collect-only -q" % sys.executable},
}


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
            "implementer": {"url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7},
            "planner_and_triage": {"url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35},
            "deep_audit": {"url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.2},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 2,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": None, "max_ticket_passes": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 0, "hard_cooldown_sec": 0,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 30, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd":
                       "%s -m pytest --collect-only -q" % sys.executable,
                   "regression_cmd": None},
        "dashboard": {"host": "127.0.0.1", "port": 8090},
        "state_file": ".harness_state.json",
    }
    cfg.update(over)
    return cfg


def _ticket(tid, deps=(), scope="mod.py", title=None):
    return {"id": tid, "title": title or ("ticket %s" % (tid,)),
            "depends_on": list(deps), "scope_files": [scope],
            "spec_refs": ["ARCHITECTURE.md §1"],
            "notes": "Implements func_a in %s" % scope,
            "verify_cmd": ".venv/bin/python -m pytest tests/test_mod.py -q"}


def _manifest(tickets, project="demo"):
    return {"project_name": project, "tickets": list(tickets)}


@pytest.fixture(autouse=True)
def _no_thermal(monkeypatch):
    monkeypatch.setattr(ac, "thermal_guard", lambda cfg: None)


def _git_repo(tmp_path, extra_files=None):
    repo = tmp_path / "target"
    repo.mkdir()
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    for rel, body in (extra_files or {}).items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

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


EXPANSION_ARCH = "\n".join([
    "# Expanded Architecture", "",
    "## Overview", "The project grows a widget.", "",
    "## Directory Layout", "mod.py and tests/.", "",
    "## Data & Schema Contracts", "None.", "",
    "## Module Boundaries & Exact Function Signatures",
    "widget() -> str", "",
    "## Error Handling & Invariants", "Raises ValueError on empty name.", "",
    "## Testability Rules", "Pure functions; tmp_path only.", ""])


def _compile_replies(manifest):
    return [
        "```markdown\n" + ARCH_MD + "```",
        "```json\n" + json.dumps(manifest) + "```",
        '<file path="tests/test_mod.py">\ndef test_mod():\n'
        "    assert True\n</file>",
    ]


def _run_compile(tmp_path, manifest, existing_context=None):
    replies = _compile_replies(manifest)
    state = {"n": 0}

    def chat(prompt):
        state["n"] += 1
        return replies[min(state["n"] - 1, len(replies) - 1)]

    target = tmp_path / "compile-target"
    target.mkdir(exist_ok=True)
    ok, out_manifest, errors, written = ac.compile_project(
        _cfg(), [], str(target), chat, existing_context=existing_context)
    return ok, errors, written, target


# --- Section A: pure helper ---------------------------------------------------

def test_normalize_keeps_valid_manifest_untouched():
    m = _manifest([_ticket("T1"), _ticket("T2", deps=("T1",)), _ticket("T7")])
    snap = copy.deepcopy(m)
    out = config.normalize_manifest_ticket_ids(m)
    assert out == snap            # a valid manifest is byte-stable
    assert m == snap              # the input is never mutated
    assert out is not m           # purity: a fresh object comes back


def test_normalize_invalid_ids_reassigned_from_max_plus_one():
    m = _manifest([_ticket("T1"), _ticket("T1a"), _ticket("ticket-3"),
                   _ticket(""), _ticket(42), _ticket(None), _ticket("T7")])
    out = config.normalize_manifest_ticket_ids(m)
    ids = [t["id"] for t in out["tickets"]]
    # valid batch numbers {1, 7} -> replacements start at T8, array order
    assert ids == ["T1", "T8", "T9", "T10", "T11", "T12", "T7"]


def test_normalize_duplicate_ids_reassigned():
    m = _manifest([_ticket("T2"), _ticket("T2", deps=("T1",)), _ticket("T5")])
    out = config.normalize_manifest_ticket_ids(m)
    ids = [t["id"] for t in out["tickets"]]
    assert ids == ["T2", "T6", "T5"]   # second T2 -> max{2,5}+1 = T6


def test_normalize_existing_ids_set_replacement_baseline():
    m = _manifest([_ticket("T5x"), _ticket("T3")])
    out = config.normalize_manifest_ticket_ids(
        m, existing_ids=["T1", "T2", "T3", "T4", "T5", "junk"])
    ids = [t["id"] for t in out["tickets"]]
    assert ids == ["T6", "T3"]   # baseline max 5 -> replacement starts T6


def test_normalize_depends_on_rewritten_and_deduped():
    m = _manifest([_ticket("T1"),
                   _ticket("T9a", deps=("T1", "T9a", "T1"), scope="mod2.py"),
                   _ticket("T3", scope="mod3.py")])
    out = config.normalize_manifest_ticket_ids(m)
    assert out["tickets"][1]["id"] == "T4"       # max{1,3}+1
    assert out["tickets"][1]["depends_on"] == ["T1", "T4"]


def test_normalize_keeps_ids_that_were_not_renamed():
    m = _manifest([_ticket("T2"), _ticket("T2", scope="mod2.py"),
                   _ticket("T8", deps=("T2",), scope="mod3.py")])
    out = config.normalize_manifest_ticket_ids(m)
    assert [t["id"] for t in out["tickets"]] == ["T2", "T9", "T8"]
    assert out["tickets"][2]["depends_on"] == ["T2"]   # kept id, untouched


def test_normalize_passthrough_shapes():
    for bad in ("nope", None, [], 42):
        assert config.normalize_manifest_ticket_ids(bad) is bad
    m = {"project_name": "x"}                 # no tickets key
    assert config.normalize_manifest_ticket_ids(m) == m
    m2 = {"tickets": "not-a-list"}
    assert config.normalize_manifest_ticket_ids(m2) == m2
    m3 = {"tickets": [_ticket("T1"), "junk-entry"]}
    out = config.normalize_manifest_ticket_ids(m3)
    assert out["tickets"][1] == "junk-entry"  # the validators report it


def test_normalize_messy_manifest_validates_clean():
    m = _manifest([_ticket("T1", scope="a.py"),
                   _ticket("T1a", deps=("T1",), scope="b.py"),
                   _ticket("ticket-3", deps=("T1a",), scope="c.py")])
    out = config.normalize_manifest_ticket_ids(m)
    assert [t["id"] for t in out["tickets"]] == ["T1", "T2", "T3"]
    assert out["tickets"][2]["depends_on"] == ["T2"]   # rewritten to first twin
    assert ac.validate_project_manifest(out) == []


def test_normalize_empty_tickets_is_noop():
    m = _manifest([])
    out = config.normalize_manifest_ticket_ids(m)
    assert out == m


# --- Section B: compile_project stage-2 wiring --------------------------------

def test_stage2_normalizes_invalid_ids_instead_of_reverting(tmp_path):
    m = _manifest([_ticket("T1", scope="mod.py"),
                   _ticket("T1x", deps=("T1",), scope="mod2.py")])
    ok, errors, written, target = _run_compile(tmp_path, m)
    assert ok, errors
    data = json.loads((target / "tasks.json").read_text(encoding="utf-8"))
    assert [t["id"] for t in data["tickets"]] == ["T1", "T2"]


def test_stage2_duplicate_ids_never_fail_validation(tmp_path):
    m = _manifest([_ticket("T1", scope="mod.py"),
                   _ticket("T2", scope="mod2.py"),
                   _ticket("T2", deps=("T1",), scope="mod3.py")])
    ok, errors, written, target = _run_compile(tmp_path, m)
    assert ok, errors
    data = json.loads((target / "tasks.json").read_text(encoding="utf-8"))
    ids = [t["id"] for t in data["tickets"]]
    assert len(ids) == len(set(ids))
    assert ac.validate_project_manifest(data) == []


def test_stage2_existing_context_ids_set_baseline(tmp_path):
    prior = {"tickets": [_ticket("T1", scope="old1.py"),
                         _ticket("T2", scope="old2.py")]}
    m = _manifest([_ticket("T9a", scope="mod.py"),
                   _ticket("T9b", scope="mod2.py")])
    ok, errors, written, target = _run_compile(
        tmp_path, m, existing_context={"tasks_json": prior})
    assert ok, errors
    data = json.loads((target / "tasks.json").read_text(encoding="utf-8"))
    # baseline max{1,2} -> replacements start at T3
    assert [t["id"] for t in data["tickets"]] == ["T3", "T4"]


def test_stage2_valid_manifest_stays_byte_stable(tmp_path):
    m = _manifest([_ticket("T1", scope="mod.py"),
                   _ticket("T2", deps=("T1",), scope="mod2.py")])
    ok, errors, written, target = _run_compile(tmp_path, m)
    assert ok, errors
    data = json.loads((target / "tasks.json").read_text(encoding="utf-8"))
    assert data == m   # frozen shape: a valid manifest rides through untouched


# --- Section C: adopt / expand wiring -----------------------------------------

def test_expand_normalizes_invalid_ids_before_merge(tmp_path):
    repo = _git_repo(tmp_path, extra_files={
        "ARCHITECTURE.md": "# Old\n\n## Overview\nOld overview.\n",
        "tasks.json": json.dumps({"project": "demo", "description": "d",
                                  "tickets": [_ticket("T1", scope="old1.py"),
                                              _ticket("T2", scope="old2.py")]})})
    m = _manifest([_ticket("T2", scope="mod.py"),
                   _ticket("T2x", deps=("T2",), scope="mod2.py")])
    chat_out = ('<file path="ARCHITECTURE.md">\n' + EXPANSION_ARCH + "\n</file>\n"
                '<file path="tasks.json">\n' + json.dumps(m) + "\n</file>")
    result = ac.expand_architecture_scope(
        str(repo), "add a widget", lambda p, **kw: chat_out)
    assert result["ok"] is True, result["errors"]
    merged = json.loads((repo / "tasks.json").read_text(encoding="utf-8"))
    ids = [t["id"] for t in merged["tickets"]]
    assert sorted(ids) == ["T1", "T2", "T3"]
    assert len(ids) == len(set(ids))


def test_adopt_normalizes_beyond_existing_sequence(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target = tmp_path / "proj"
    target.mkdir()
    (target / "ARCHITECTURE.md").write_text("old arch\n", encoding="utf-8")
    (target / "tasks.json").write_text(json.dumps({
        "project": "demo", "description": "d",
        "tickets": [_ticket("T1", scope="old1.py"),
                    _ticket("T2", scope="old2.py")]}), encoding="utf-8")
    monkeypatch.setattr(config, "load_config",
                        lambda path="harness_config.json": dict(VERIFY_CFG))
    m = _manifest([_ticket("T2x", scope="mod.py"),
                   _ticket("T4", scope="mod2.py")])
    replies = _compile_replies(m)
    state = {"n": 0}

    def chat(prompt):
        state["n"] += 1
        return replies[min(state["n"] - 1, len(replies) - 1)]

    out = ac.adopt_existing_project(str(target), chat)
    assert out["ok"], out
    data = json.loads((target / "tasks.json").read_text(encoding="utf-8"))
    ids = [t["id"] for t in data["tickets"]]
    assert len(ids) == len(set(ids))
    assert "T2x" not in ids
    # baseline max{1,2 (existing), 4 (batch)} -> the replacement starts at T5
    assert "T4" in ids and "T5" in ids
    assert ac.validate_project_manifest(data) == []


# --- Section D: green-phase coverage drivers ----------------------------------

def test_normalize_mixed_batch_and_odd_deps_shapes():
    odd = _ticket("T5", scope="mod4.py")
    odd["depends_on"] = "not-a-list"
    m = _manifest([_ticket("T9a", deps=("T1", "T9a", 7), scope="mod2.py"),
                   "junk-entry", _ticket("T1", scope="mod3.py"), odd])
    out = config.normalize_manifest_ticket_ids(m)
    # batch valid numbers {1, 5} -> T9a renumbers to T6; the depends_on
    # reference follows it, the non-string entry passes through untouched
    assert out["tickets"][0]["id"] == "T6"
    assert out["tickets"][0]["depends_on"] == ["T1", "T6", 7]
    assert out["tickets"][1] == "junk-entry"   # non-dict entry untouched
    assert out["tickets"][3]["depends_on"] == "not-a-list"  # non-list kept


def test_manifest_prior_ids_shapes():
    assert ac._manifest_prior_ids(None) is None
    assert ac._manifest_prior_ids({}) is None
    assert ac._manifest_prior_ids({"tasks_json": "junk"}) is None
    assert ac._manifest_prior_ids({"tasks_json": {"tickets": []}}) is None
    assert ac._manifest_prior_ids(
        {"tasks_json": {"tickets": [{"id": "T3"}, "junk"]}}) == ["T3"]