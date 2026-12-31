"""Integration tests: queue -> subprocess -> harness.py configuration handoff.

Exercises the actual boundary end to end: real queue_runner.run_queue, the
real _default_runner subprocess invocation, the real harness.py CLI entry
point, real config.load_config in the child process, and observable
downstream execution behavior - the verify.full_suite_interval-driven
checkpoint baseline print (harness.run_overnight_pass).

Deterministic and offline by construction:
- the synthetic project manifest carries terminal ticket statuses, so no
  ticket execution (and therefore no model inference) is reachable;
- expansion is disabled, so maybe_expand_scope returns [] without any chat;
- backend.managed_by_harness is False, so ensure_server is a no-op and no
  engine binary is ever spawned;
- the planner URL points at an OS-assigned free loopback port (nothing is
  listening), so the only chat_completion attempt fails instantly with a
  connection error and degrades to the deterministic fallback items;
- git fixtures use the established local-identity pattern (tmp repos only).
"""
import copy
import json
import socket
import subprocess
import sys
from pathlib import Path

import config
import queue_runner

CHECKPOINT_MARKER = "[checkpoint] pristine full-suite baseline captured"
HARNESS_PATH = Path(__file__).resolve().parents[1] / "harness.py"


def _write_json(path, data):
    Path(path).write_text(json.dumps(data), encoding="utf-8")


def _free_loopback_port():
    """An OS-assigned loopback port with nothing listening on it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _fixture_config(interval, port):
    """Valid DEFAULT_CONFIG-derived config tuned for offline determinism."""
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["verify"]["full_suite_interval"] = interval
    cfg["expansion"]["enabled"] = False
    cfg["backend"]["managed_by_harness"] = False
    planner = cfg["roles"]["planner_and_triage"]
    planner["managed_by_harness"] = False
    planner["url"] = "http://127.0.0.1:%d/v1/chat/completions" % port
    return cfg


def _make_synthetic_project(root, disk_interval, port):
    """Disposable git project with a conflicting on-disk harness_config.json."""
    proj = Path(root) / "proj"
    (proj / "tests").mkdir(parents=True)
    _write_json(proj / "tasks.json", {
        "project": "synthetic",
        "tickets": [{
            "id": "T1",
            "title": "synthetic ticket",
            "status": "done",
            "result": "ok",
            "scope_files": ["mod.py"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_mod.py -q",
        }],
    })
    (proj / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    (proj / "tests" / "test_mod.py").write_text(
        "import mod\n\n\ndef test_mod():\n    assert mod.VALUE == 1\n",
        encoding="utf-8")
    # Conflicting project-local disk configuration.
    _write_json(proj / "harness_config.json",
                _fixture_config(disk_interval, port))
    for args in (["git", "init", "-q"],
                 ["git", "config", "user.email", "test@test.local"],
                 ["git", "config", "user.name", "test"],
                 ["git", "add", "-A"],
                 ["git", "commit", "-qm", "init"]):
        subprocess.run(args, cwd=str(proj), check=True,
                       capture_output=True, text=True)
    return proj


def _queue_entry(proj, overrides):
    return {
        "name": "synthetic",
        "path": str(proj),
        "tasks": "tasks.json",
        "priority": 1,
        "allow_expansion": False,
        "config_overrides": overrides,
    }


def _run_queue_once(tmp_path, base_interval, disk_interval, overrides):
    port = _free_loopback_port()
    proj = _make_synthetic_project(tmp_path, disk_interval, port)
    base_path = tmp_path / "base_config.json"
    _write_json(base_path, _fixture_config(base_interval, port))
    queue_path = tmp_path / "queue.json"
    _write_json(queue_path, {"projects": [_queue_entry(proj, overrides)]})
    summary = queue_runner.run_queue(str(queue_path), str(base_path))
    return summary


def test_fixture_validity_direct_invocation_uses_disk_config(tmp_path):
    """Fixture sanity (also preserves direct harness invocation): a direct
    ``python harness.py`` run in the synthetic project must succeed and
    honor the on-disk config. If this test fails, fixture failures - not
    the configuration handoff - explain any red in the differential tests.
    """
    port = _free_loopback_port()
    proj = _make_synthetic_project(tmp_path, disk_interval=2, port=port)
    result = subprocess.run([sys.executable, str(HARNESS_PATH)],
                            cwd=str(proj), capture_output=True, text=True,
                            timeout=300)
    assert result.returncode == 0, result.stderr
    assert CHECKPOINT_MARKER in result.stdout
    assert "[triage] done=1" in result.stdout


def test_queue_no_override_child_uses_transferred_base_config(tmp_path, capfd):
    """A1: base interval 2 (enabled) vs conflicting disk config 0.

    Success + checkpoint marker proves the child used the transferred
    configuration, not the on-disk one.
    """
    summary = _run_queue_once(tmp_path, base_interval=2, disk_interval=0,
                              overrides={})
    out = capfd.readouterr().out
    assert summary["succeeded"] == 1
    assert summary["failed"] == 0
    assert CHECKPOINT_MARKER in out
    assert "[triage] done=1" in out


def test_queue_override_changes_child_checkpoint_behavior(tmp_path, capfd):
    """A2: identical fixtures, override interval 0 (differs from base 2).

    Success + absent marker proves the override - not a fixed value -
    drives downstream behavior. A1-present/A2-absent together rule out
    disk-only (absent+absent), default-5 (present+present) and
    base-only-ignoring-overrides (present+present) explanations.
    """
    summary = _run_queue_once(tmp_path, base_interval=2, disk_interval=0,
                              overrides={"verify": {"full_suite_interval": 0}})
    captured = capfd.readouterr()
    assert summary["succeeded"] == 1
    assert summary["failed"] == 0
    assert CHECKPOINT_MARKER not in captured.out
    assert "[triage] done=1" in captured.out


def test_queue_invalid_override_fails_explicitly(tmp_path, capfd):
    """A3: an override producing an invalid merged config must fail the
    project explicitly BEFORE any subprocess dispatch - never silently fall
    back to the valid disk configuration, and never invoke the runner.

    Post-AR-003 the rejection happens in queue_runner itself, so the
    structured result names the invalid field and the failure line rides
    queue_runner's stdout.  The observable integration evidence here:
    explicit project failure, the actionable diagnostic in the structured
    result, the parent-side rejection message, and no fallback
    configuration in use (neither the checkpoint marker nor triage ran).
    Empty stderr and absent markers are consistent with pre-dispatch
    rejection but do not independently prove subprocess nonexecution;
    explicit runner non-invocation is established by the queue-level
    regression tests with an invocation-recording injected runner
    (tests/test_queue_runner.py:
    test_run_project_invalid_effective_config_rejected_before_runner and
    test_run_project_invalid_override_type_rejected_before_runner).  At
    baseline this test was red: the invalid configuration was transferred
    to a real child process that rejected it on stderr, and the
    per-project error field stayed None.
    """
    summary = _run_queue_once(tmp_path, base_interval=2, disk_interval=0,
                              overrides={"state_file": ""})
    captured = capfd.readouterr()
    assert summary["failed"] == 1
    assert summary["succeeded"] == 0
    entry = summary["projects"][0]
    assert entry["status"] == "failed"
    assert entry["ok"] is False
    # Structured, actionable: the invalid field is named in the result.
    # (Baseline red reason made explicit: error was None - the rejection
    # happened in the child, never in the structured queue result.)
    assert entry["error"] is not None
    assert "invalid harness config" in entry["error"]
    assert "state_file" in entry["error"]
    # Parent-side rejection evidence: the failure line is on queue_runner's
    # stdout and nothing arrived on stderr.  Corroborating, not conclusive:
    # empty stderr alone does not prove the subprocess never ran.
    assert "invalid harness config" in captured.out
    assert captured.err == ""
    # No fallback configuration was used: neither the checkpoint marker
    # (interval 2) nor triage ran.  Corroborating, not conclusive: absent
    # markers alone do not prove the subprocess never ran.
    assert CHECKPOINT_MARKER not in captured.out
    assert "[triage] done=1" not in captured.out
    # Explicit runner non-invocation is not asserted here - the observable
    # integration boundary cannot witness it directly.  It is established
    # by the queue-level regression tests in tests/test_queue_runner.py
    # with an invocation-recording injected runner (see docstring above).


def test_transferred_config_reloads_identically(tmp_path):
    """Reloading the transferred effective configuration through the real
    config.load_config preserves its meaning exactly: default insertion,
    roles_mode inference, validation and engine_dir expansion are all
    meaning-preserving for an already-merged payload."""
    port = _free_loopback_port()
    base_path = tmp_path / "base_config.json"
    _write_json(base_path, _fixture_config(2, port))
    base = config.load_config(str(base_path))
    merged = queue_runner._deep_merge(
        base, {"verify": {"full_suite_interval": 0},
               "schedule": {"cutoff": "09:15"}})
    transferred = tmp_path / "transferred.json"
    _write_json(transferred, merged)
    reloaded = config.load_config(str(transferred))
    assert reloaded == merged