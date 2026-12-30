"""T67 red suite: universal security/observability/migration/portability
baseline (BASE_ARCHITECTURE.md §13-§16) + periodic full-suite regression
checkpoints (verify.full_suite_interval, ARCHITECTURE.md §3.5.3 sibling).

Two-Step TDD: committed red before the BASE rule sections, the
write_guard.audit_security_baseline static audit, the config default +
validation, and the run_overnight_pass periodic checkpoint hooks land.

Fixture pattern: test_incremental_checkpoints (real git in tmp, scripted
seams, no sleeps/network/model servers). Pre-seeded UNTRACKED passing
scope files drive the execute_ticket pre-check shortcut, so zero chat
calls are made and every ticket lands through a real checkpoint commit.
A missing full_suite_interval key must keep the frozen T65 hand-built cfg
shape byte-identical (checkpoints disabled).
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import config
import harness
import write_guard

ROOT = Path(__file__).resolve().parent.parent


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# A. BASE_ARCHITECTURE.md: §13 extension + new §14-§16
# ---------------------------------------------------------------------------

def test_base_13_versioned_state_and_migrations():
    text = _read("BASE_ARCHITECTURE.md").lower()
    for anchor in ("schema_version", "migrates fields forward", ".bak",
                   "safe defaults", "never resetting user progress"):
        assert anchor in text, "BASE §13 missing anchor: %s" % anchor


def test_base_14_to_16_security_observability_packaging():
    text = _read("BASE_ARCHITECTURE.md")
    low = text.lower()
    for heading in ("## 14. Security-by-Default",
                    "## 15. Graceful Observability",
                    "## 16. Reproducible & Portable"):
        assert heading in text, "missing BASE heading: %s" % heading
    for anchor in ("textcontent", "innerhtml", "parameterized",
                   "shell=true", "traversal", "zip-slip",
                   "pickle.loads", "127.0.0.1",
                   "audit_security_baseline",
                   "--doctor", "/health", "5 mb", "redacted",
                   "pathlib", "pyproject.toml", "install hint"):
        assert anchor in low, "BASE §14-§16 missing anchor: %s" % anchor


# ---------------------------------------------------------------------------
# B. write_guard.audit_security_baseline (+ router wiring)
# ---------------------------------------------------------------------------

def test_audit_security_baseline_flags_dangerous_patterns():
    src = (
        "import subprocess, pickle\n"
        "subprocess.run('ls ' + name, shell=True)\n"
        "eval(user_code)\n"
        "exec(payload)\n"
        "pickle.loads(blob)\n"
        "HTTPServer(('0.0.0.0', 8080), Handler)\n"
    )
    findings = write_guard.audit_security_baseline(src)
    joined = " | ".join(findings).lower()
    assert "shell=true" in joined
    assert "eval(" in joined
    assert "exec(" in joined
    assert "pickle.loads(" in joined
    assert "0.0.0.0" in joined
    assert len(findings) >= 5


def test_audit_security_baseline_passes_clean_stdlib_code():
    src = (
        "import json, re, subprocess\n"
        "data = json.loads(raw)\n"
        "subprocess.run(['git', 'status'], capture_output=True)\n"
        "match = re.match(r'x', s)\n"
        "HTTPServer(('127.0.0.1', 8090), Handler)\n"
    )
    assert write_guard.audit_security_baseline(src) == []


def test_audit_security_baseline_never_raises():
    for weird in (None, 3.5, {"a": 1}, [1, 2], "", "###\x00###"):
        assert isinstance(write_guard.audit_security_baseline(weird), list)


def test_router_runs_security_baseline_for_py_files_only():
    found = write_guard.audit_generated_ui_and_perf(
        "void Update() { OS.delay_msec(5); }\n"
        "subprocess.run(cmd, shell=True)\n", "app.py")
    kinds = " | ".join(found).lower()
    assert "delay_msec" in kinds            # perf audit still rides .py
    assert "shell=true" in kinds            # security audit joined it
    js = write_guard.audit_generated_ui_and_perf(
        "eval(payload); setInterval(t, 250);", "app.js")
    assert any("setinterval" in f.lower() for f in js)
    assert not any("eval" in f.lower() for f in js)   # .py-only wiring
    assert write_guard.audit_generated_ui_and_perf(
        "subprocess.run(cmd, shell=True)", "notes.txt") == []


# ---------------------------------------------------------------------------
# C. config: verify.full_suite_interval default + validation
# ---------------------------------------------------------------------------

def _load(tmp_path, payload):
    p = tmp_path / "harness_config.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return config.load_config(str(p))


def test_full_suite_interval_default_is_five(tmp_path):
    assert _load(tmp_path, {})["verify"]["full_suite_interval"] == 5


def test_full_suite_interval_accepts_explicit_values(tmp_path):
    cfg0 = _load(tmp_path, {"verify": {"full_suite_interval": 0}})
    assert cfg0["verify"]["full_suite_interval"] == 0
    cfg7 = _load(tmp_path, {"verify": {"full_suite_interval": 7}})
    assert cfg7["verify"]["full_suite_interval"] == 7


def test_full_suite_interval_rejects_bad_values(tmp_path):
    for bad in (-1, "5", 2.5, True):
        with pytest.raises(ValueError):
            _load(tmp_path, {"verify": {"full_suite_interval": bad}})


# ---------------------------------------------------------------------------
# D. run_overnight_pass periodic full-suite checkpoints
# ---------------------------------------------------------------------------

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


def _make_suite_repo(tmp_path, n_tickets):
    """Real git repo; scope files pre-seeded UNTRACKED so each ticket
    lands through the execute_ticket pre-check shortcut + a real commit."""
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    tickets = []
    for i in range(1, n_tickets + 1):
        (repo / ("t%d.py" % i)).write_text("READY_T%d = True\n" % i,
                                           encoding="utf-8")
        tickets.append({
            "id": "T%d" % i, "title": "ticket %d" % i, "status": "pending",
            "depends_on": [],
            "scope_files": ["t%d.py" % i], "spec_refs": [],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_t%d.py -q" % i,
            "notes": "ready_t%d helper" % i,
        })
    manifest = {"project": "demo", "description": "d", "tickets": tickets}
    (repo / "tasks.json").write_text(json.dumps(manifest, indent=2),
                                     encoding="utf-8")
    _git(repo, "add", "README.md", "tasks.json")
    _git(repo, "commit", "-m", "initial")
    return repo, manifest


def _suite_seams(monkeypatch, events, full_suite_results=None):
    """Scripted seams: full-suite vs scoped pytest detection + real git."""
    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        cmd_s = str(cmd)
        if shell and "pytest" in cmd_s:
            if "-m pytest -q" in cmd_s:
                n_full = len([e for e in events if e[0] == "full"]) + 1
                events.append(("full", n_full))
                if full_suite_results:
                    return full_suite_results.pop(0)
                return 0, "10 passed in 1.00s\n"
            m = re.search(r"tests/(test_t\d+\.py)", cmd_s)
            events.append(("scoped", m.group(1) if m else "?"))
            return 0, "1 passed in 0.01s\n"
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                                  capture_output=True, text=True,
                                  timeout=timeout)
            return proc.returncode, (
                (proc.stdout or "") + (proc.stderr or "")).strip()
        return harness._REAL_RUN_CMD(cmd, cwd=cwd, shell=shell,
                                     timeout=timeout, env=env)

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    monkeypatch.setattr(harness, "requeue_blocked_with_hints",
                        lambda *a, **k: False)
    monkeypatch.setattr(harness, "maybe_expand_scope", lambda *a, **k: [])


def test_checkpoint_disabled_without_interval_key(tmp_path, monkeypatch,
                                                  capsys):
    repo, manifest = _make_suite_repo(tmp_path, 2)
    events = []
    _suite_seams(monkeypatch, events)
    harness.run_overnight_pass(_cfg(), repo, manifest, repo)
    assert events == [("scoped", "test_t1.py"), ("scoped", "test_t2.py")]
    assert "[checkpoint]" not in capsys.readouterr().out


def test_interval_checkpoint_fires_every_nth_done_ticket(tmp_path,
                                                         monkeypatch,
                                                         capsys):
    repo, manifest = _make_suite_repo(tmp_path, 4)
    events = []
    _suite_seams(monkeypatch, events)
    cfg = _cfg()
    cfg["verify"]["full_suite_interval"] = 2
    harness.run_overnight_pass(cfg, repo, manifest, repo)
    assert events == [
        ("full", 1),                        # pristine baseline
        ("scoped", "test_t1.py"),           # done, since=1
        ("scoped", "test_t2.py"),           # done, since=2 -> checkpoint
        ("full", 2),
        ("scoped", "test_t3.py"),           # done, since=1
        ("scoped", "test_t4.py"),           # done, since=2 -> checkpoint
        ("full", 3),
    ]                                       # since=0 -> no end checkpoint
    out = capsys.readouterr().out
    assert out.count("[checkpoint]") == 3    # baseline + 2 checkpoints
    assert "end of pass" not in out


def test_end_of_pass_checkpoint_when_uncheckpointed_remain(tmp_path,
                                                           monkeypatch,
                                                           capsys):
    repo, manifest = _make_suite_repo(tmp_path, 3)
    events = []
    _suite_seams(monkeypatch, events)
    cfg = _cfg()
    cfg["verify"]["full_suite_interval"] = 2
    harness.run_overnight_pass(cfg, repo, manifest, repo)
    assert events == [
        ("full", 1),
        ("scoped", "test_t1.py"),
        ("scoped", "test_t2.py"),
        ("full", 2),                        # interval checkpoint after T2
        ("scoped", "test_t3.py"),
        ("full", 3),                        # end of pass (since=1)
    ]
    out = capsys.readouterr().out
    assert ("[checkpoint] end of pass: full suite clean "
            "(1 ticket(s) since last checkpoint)") in out


def test_checkpoint_regression_ignores_baseline_reds_and_keeps_commits(
        tmp_path, monkeypatch, capsys):
    repo, manifest = _make_suite_repo(tmp_path, 2)
    events = []
    _suite_seams(
        monkeypatch, events,
        full_suite_results=[
            # pristine baseline: a pending ticket's red-first suite fails.
            (1, "FAILED tests/test_red.py::test_pending_red\n"
                "1 failed, 9 passed in 1.00s\n"),
            # checkpoint: the pre-existing red + one NEW regression.
            (1, "FAILED tests/test_a.py::test_broke\n"
                "FAILED tests/test_red.py::test_pending_red\n"
                "2 failed, 8 passed in 1.00s\n"),
        ])
    cfg = _cfg()
    cfg["verify"]["full_suite_interval"] = 2
    harness.run_overnight_pass(cfg, repo, manifest, repo)
    assert events == [("full", 1), ("scoped", "test_t1.py"),
                      ("scoped", "test_t2.py"), ("full", 2)]
    out = capsys.readouterr().out
    assert "REGRESSION" in out
    assert "tests/test_a.py::test_broke" in out
    assert "tests/test_red.py::test_pending_red" not in out
    assert "1 pre-existing failure key(s)" in out   # baseline print
    # committed tickets survive the regression checkpoint.
    log = _git(repo, "log", "--format=%s")
    assert "agent(T1)" in log and "agent(T2)" in log
    final = json.loads((repo / "tasks.json").read_text(encoding="utf-8"))
    assert {t["id"]: t["status"] for t in final["tickets"]} == {
        "T1": "done", "T2": "done"}


def test_clean_checkpoint_message(tmp_path, monkeypatch, capsys):
    repo, manifest = _make_suite_repo(tmp_path, 2)
    events = []
    _suite_seams(monkeypatch, events)
    cfg = _cfg()
    cfg["verify"]["full_suite_interval"] = 2
    harness.run_overnight_pass(cfg, repo, manifest, repo)
    out = capsys.readouterr().out
    assert ("[checkpoint] full suite clean "
            "(2 ticket(s) since last checkpoint)") in out
    assert "end of pass" not in out


def test_full_suite_checkpoint_cmd_normalize_gate(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    plain = tmp_path / "plain"
    plain.mkdir()
    # Non-repo cwd: byte-identical passthrough (frozen scaffold shape).
    assert harness._full_suite_checkpoint_cmd(plain) == harness.FULL_SUITE_CMD
    # Repo checkout without a usable venv: rewritten to sys.executable.
    assert harness._full_suite_checkpoint_cmd(repo) == \
        sys.executable + " -m pytest -q"
