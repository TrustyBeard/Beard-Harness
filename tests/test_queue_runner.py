import json
import os
import sys
from pathlib import Path

import pytest

import queue_runner


def _write_json(path, data):
    Path(path).write_text(json.dumps(data), encoding="utf-8")


def _make_project(tmp_path, name, priority, ticket_count=1, config_overrides=None, tasks_name="tasks.json"):
    project_dir = tmp_path / name
    project_dir.mkdir(parents=True, exist_ok=True)
    tickets = [
        {
            "id": f"T{i + 1}",
            "title": f"{name} ticket {i + 1}",
            "scope_files": ["mod.py"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_mod.py -q",
        }
        for i in range(ticket_count)
    ]
    _write_json(project_dir / tasks_name, {"project": name, "tickets": tickets})
    project = {
        "name": name,
        "path": str(project_dir),
        "tasks": tasks_name,
        "priority": priority,
        "allow_expansion": priority == 2,
    }
    if config_overrides is not None:
        project["config_overrides"] = config_overrides
    return project


def _patch_loaders(monkeypatch, projects, base_cfg=None):
    if base_cfg is None:
        base_cfg = {
            "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 3},
            "expansion": {"enabled": True, "rounds_max": 4},
        }

    def _load_queue(path="projects_queue.json"):
        return projects

    def _load_config(path="harness_config.json"):
        return base_cfg

    def _validate(manifest, **kwargs):
        return []

    monkeypatch.setattr(queue_runner.config, "load_queue", _load_queue)
    monkeypatch.setattr(queue_runner.config, "load_config", _load_config)
    monkeypatch.setattr(queue_runner.config, "validate_manifest", _validate)
    return base_cfg


def test_deep_merge_merges_nested_and_replaces_scalars():
    base = {"a": {"x": 1, "y": 2}, "b": 1, "lst": [1, 2]}
    merged = queue_runner._deep_merge(base, {"a": {"y": 3}, "c": 2, "lst": [3]})
    assert merged == {"a": {"x": 1, "y": 3}, "b": 1, "lst": [3], "c": 2}
    assert base == {"a": {"x": 1, "y": 2}, "b": 1, "lst": [1, 2]}


def test_deep_merge_none_override_returns_copy():
    base = {"a": 1}
    merged = queue_runner._deep_merge(base, None)
    assert merged == {"a": 1}
    assert merged is not base


def test_default_runner_invokes_subprocess(monkeypatch):
    calls = []

    class FakeResult:
        returncode = 0

    def fake_run(args, cwd=None, **kwargs):
        transferred = None
        if "--config" in args:
            idx = args.index("--config")
            transferred = json.loads(
                Path(args[idx + 1]).read_text(encoding="utf-8"))
        calls.append({"args": args, "cwd": cwd, "transferred": transferred})
        return FakeResult()

    monkeypatch.setattr(queue_runner.subprocess, "run", fake_run)
    rc = queue_runner._default_runner({"path": "/tmp/proj"}, cfg={"x": 1})
    assert rc == 0
    assert len(calls) == 1
    call = calls[0]
    expected = os.path.join(
        os.path.dirname(os.path.abspath(queue_runner.__file__)), "harness.py"
    )
    args = call["args"]
    assert args[:3] == [sys.executable, expected, "/tmp/proj"]
    assert args[3] == "--config"
    assert call["transferred"] == {"x": 1}
    assert not os.path.exists(args[4])  # temp config cleaned up
    assert call["cwd"] == "/tmp/proj"


def test_default_runner_none_cfg_keeps_legacy_argv(monkeypatch):
    calls = []

    class FakeResult:
        returncode = 0

    monkeypatch.setattr(
        queue_runner.subprocess,
        "run",
        lambda args, cwd=None, **kw: (calls.append(args), FakeResult())[1],
    )
    assert queue_runner._default_runner({"path": "/tmp/proj"}) == 0
    expected = os.path.join(
        os.path.dirname(os.path.abspath(queue_runner.__file__)), "harness.py"
    )
    assert calls[0] == [sys.executable, expected, "/tmp/proj"]


def test_default_runner_empty_dict_cfg_transfers_explicitly(monkeypatch):
    captured = {}

    class FakeResult:
        returncode = 0

    def fake_run(args, cwd=None, **kwargs):
        idx = args.index("--config")
        captured["path"] = args[idx + 1]
        captured["content"] = Path(args[idx + 1]).read_text(encoding="utf-8")
        return FakeResult()

    monkeypatch.setattr(queue_runner.subprocess, "run", fake_run)
    assert queue_runner._default_runner({"path": "/tmp/proj"}, cfg={}) == 0
    assert json.loads(captured["content"]) == {}
    assert not os.path.exists(captured["path"])


def test_default_runner_cleanup_failure_reports_without_masking(monkeypatch, capfd):
    import os as _os

    class FakeResult:
        returncode = 0

    captured = {}

    def fake_run(args, cwd=None, **kwargs):
        idx = args.index("--config")
        captured["tmp_path"] = args[idx + 1]
        return FakeResult()

    monkeypatch.setattr(queue_runner.subprocess, "run", fake_run)
    real_unlink = _os.unlink

    def _boom(path):
        raise OSError("busy")

    monkeypatch.setattr(queue_runner.os, "unlink", _boom)
    rc = queue_runner._default_runner({"path": "/tmp/proj"}, cfg={"x": 1})
    err = capfd.readouterr().err
    assert rc == 0  # the child outcome is never masked
    assert "temporary config cleanup failed" in err
    assert "busy" in err
    # The deliberately retained temp file is still on disk (cleanup
    # failed), and the test removes it again for hygiene.
    assert _os.path.exists(captured["tmp_path"])
    real_unlink(captured["tmp_path"])
    assert not _os.path.exists(captured["tmp_path"])


def test_default_runner_config_write_failure_propagates(monkeypatch):
    def _boom(**kwargs):
        raise OSError("no space")

    monkeypatch.setattr(queue_runner.tempfile, "mkstemp", _boom)
    with pytest.raises(OSError):
        queue_runner._default_runner({"path": "/tmp/proj"}, cfg={"x": 1})


@pytest.mark.parametrize("bad_cfg", ["not-a-dict", 5, ["x"], True, ("t",)])
def test_default_runner_unsupported_cfg_type_fails_explicitly(monkeypatch, bad_cfg):
    # Only cfg is None selects legacy resolution; any other non-dict
    # type must fail explicitly WITHOUT launching the subprocess.
    launched = []

    monkeypatch.setattr(
        queue_runner.subprocess,
        "run",
        lambda args, cwd=None, **kw: launched.append(args),
    )
    with pytest.raises(TypeError):
        queue_runner._default_runner({"path": "/tmp/proj"}, cfg=bad_cfg)
    assert launched == []  # the subprocess must never launch


def test_default_runner_returns_nonzero(monkeypatch):
    class FakeResult:
        returncode = 7

    monkeypatch.setattr(
        queue_runner.subprocess, "run", lambda args, cwd=None, **kw: FakeResult()
    )
    assert queue_runner._default_runner({"path": "/tmp/proj"}) == 7


def test_run_queue_orders_by_priority(monkeypatch, tmp_path):
    p2 = _make_project(tmp_path, "personal", 2)
    p1 = _make_project(tmp_path, "fixed", 1)
    _patch_loaders(monkeypatch, [p2, p1])
    order = []

    def fake(project, cfg, manifest=None):
        order.append(project["name"])
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    summary = queue_runner.run_queue()
    assert order == ["fixed", "personal"]
    assert summary["succeeded"] == 2
    assert summary["failed"] == 0
    assert [entry["name"] for entry in summary["projects"]] == ["fixed", "personal"]


def test_run_queue_config_overrides_deep_merge(monkeypatch, tmp_path):
    base = {
        "escalation": {"temperatures": [0.7, 0.95, 1.15], "tries_per_temp": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
    }
    proj = _make_project(
        tmp_path,
        "smoke",
        1,
        config_overrides={
            "escalation": {"tries_per_temp": 1},
            "expansion": {"enabled": False},
        },
    )
    _patch_loaders(monkeypatch, [proj], base_cfg=base)
    seen = []

    def fake(project, cfg, manifest=None):
        seen.append(cfg)
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    queue_runner.run_queue()
    assert seen[0]["escalation"] == {"temperatures": [0.7, 0.95, 1.15], "tries_per_temp": 1}
    assert seen[0]["expansion"] == {"enabled": False, "rounds_max": 4}
    assert base["escalation"]["tries_per_temp"] == 3


def test_run_queue_continues_after_runner_exception(monkeypatch, tmp_path):
    p1 = _make_project(tmp_path, "first", 1)
    p2 = _make_project(tmp_path, "second", 2)
    _patch_loaders(monkeypatch, [p1, p2])
    calls = []

    def fake(project, cfg, manifest=None):
        calls.append(project["name"])
        if project["name"] == "first":
            raise RuntimeError("boom")
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    summary = queue_runner.run_queue()
    assert calls == ["first", "second"]
    assert summary["succeeded"] == 1
    assert summary["failed"] == 1
    assert summary["projects"][0]["status"] == "failed"
    assert summary["projects"][0]["error"] == "boom"
    assert summary["projects"][1]["status"] == "ok"


def test_run_queue_continues_after_false_result(monkeypatch, tmp_path):
    p1 = _make_project(tmp_path, "first", 1)
    p2 = _make_project(tmp_path, "second", 2)
    _patch_loaders(monkeypatch, [p1, p2])
    monkeypatch.setattr(
        queue_runner,
        "RUNNER_FN",
        lambda project, cfg, manifest=None: project["name"] == "second",
    )
    summary = queue_runner.run_queue()
    assert summary["succeeded"] == 1
    assert summary["failed"] == 1


def test_run_queue_summary_tally(monkeypatch, tmp_path):
    p1 = _make_project(tmp_path, "two", 1, ticket_count=2)
    p2 = _make_project(tmp_path, "three", 2, ticket_count=3)
    _patch_loaders(monkeypatch, [p1, p2])
    monkeypatch.setattr(
        queue_runner,
        "RUNNER_FN",
        lambda project, cfg, manifest=None: project["name"] == "two",
    )
    summary = queue_runner.run_queue()
    assert summary["total"] == 2
    assert summary["succeeded"] == 1
    assert summary["failed"] == 1
    assert summary["tickets"] == 5
    assert summary["tickets_passed"] == 2
    assert summary["tickets_failed"] == 3
    assert summary["projects"][0]["passed"] == 2
    assert summary["projects"][0]["failed"] == 0
    assert summary["projects"][1]["passed"] == 0
    assert summary["projects"][1]["failed"] == 3


def test_run_queue_missing_queue_raises(monkeypatch):
    def _load_queue(path="projects_queue.json"):
        raise FileNotFoundError("no queue")

    monkeypatch.setattr(queue_runner.config, "load_queue", _load_queue)
    with pytest.raises(FileNotFoundError):
        queue_runner.run_queue("missing.json")


def test_run_queue_malformed_queue_raises(monkeypatch):
    def _load_queue(path="projects_queue.json"):
        raise ValueError("malformed queue")

    monkeypatch.setattr(queue_runner.config, "load_queue", _load_queue)
    with pytest.raises(ValueError):
        queue_runner.run_queue()


def test_run_queue_dict_format(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "only", 1)
    _patch_loaders(monkeypatch, {"projects": [proj]})
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: True
    )
    summary = queue_runner.run_queue()
    assert summary["succeeded"] == 1


def test_run_queue_missing_manifest_continues(monkeypatch, tmp_path):
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad = {"name": "bad", "path": str(bad_dir), "tasks": "missing.json", "priority": 1}
    good = _make_project(tmp_path, "good", 2)
    _patch_loaders(monkeypatch, [bad, good])
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: True
    )
    summary = queue_runner.run_queue()
    assert summary["failed"] == 1
    assert summary["succeeded"] == 1
    assert summary["projects"][0]["status"] == "failed"


def test_run_queue_invalid_manifest_fails_without_runner(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "badmanifest", 1)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner.config, "validate_manifest", lambda manifest, **kw: ["bad dep"]
    )
    called = []

    def fake(project, cfg, manifest=None):
        called.append(project["name"])
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    summary = queue_runner.run_queue()
    assert summary["failed"] == 1
    assert called == []


def test_run_queue_prints_summary(capsys, monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "printer", 1)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: True
    )
    queue_runner.run_queue()
    out = capsys.readouterr().out
    assert "Queue summary" in out
    assert "printer" in out
    assert "1 succeeded" in out


def test_run_queue_runner_argument_overrides_global(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "argproj", 1)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: False
    )

    def arg_fake(project, cfg, manifest=None):
        return True

    summary = queue_runner.run_queue(runner=arg_fake)
    assert summary["succeeded"] == 1


def test_run_queue_dict_result_counts(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "dictproj", 1, ticket_count=2)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner,
        "RUNNER_FN",
        lambda project, cfg, manifest=None: {"ok": True, "passed": 2, "failed": 0},
    )
    summary = queue_runner.run_queue()
    assert summary["projects"][0]["passed"] == 2
    assert summary["tickets_passed"] == 2


def test_run_queue_int_result(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "intproj", 1)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: 0
    )
    assert queue_runner.run_queue()["succeeded"] == 1
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: 1
    )
    assert queue_runner.run_queue()["failed"] == 1


def test_run_queue_empty_queue(monkeypatch):
    _patch_loaders(monkeypatch, [])
    summary = queue_runner.run_queue()
    assert summary["total"] == 0
    assert summary["succeeded"] == 0
    assert summary["failed"] == 0


def test_run_queue_one_arg_runner(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "onearg", 1)
    _patch_loaders(monkeypatch, [proj])

    def fake(project):
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    assert queue_runner.run_queue()["succeeded"] == 1


def test_run_queue_two_arg_runner(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "twoarg", 1)
    _patch_loaders(monkeypatch, [proj])

    def fake(project, cfg):
        assert cfg["escalation"]["tries_per_temp"] == 3
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    assert queue_runner.run_queue()["succeeded"] == 1


def test_example_queue_file_is_valid_template():
    repo_root = Path(__file__).resolve().parents[1]
    data = json.loads(
        (repo_root / "projects_queue.example.json").read_text(encoding="utf-8")
    )
    assert isinstance(data, dict)
    assert isinstance(data.get("projects"), list)
    assert len(data["projects"]) == 2
    smoke = data["projects"][0]
    assert smoke["name"] == "smoke"
    assert smoke["priority"] == 1
    assert smoke["allow_expansion"] is False
    assert smoke["config_overrides"]["escalation"]["tries_per_temp"] == 1
    assert smoke["config_overrides"]["expansion"]["enabled"] is False
    assert data["projects"][1]["priority"] == 2
    assert data["projects"][1]["allow_expansion"] is True


def test_main_returns_zero_on_success(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "mainok", 1)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: True
    )
    assert queue_runner.main([]) == 0


def test_main_returns_one_on_failure(monkeypatch, tmp_path):
    proj = _make_project(tmp_path, "mainbad", 1)
    _patch_loaders(monkeypatch, [proj])
    monkeypatch.setattr(
        queue_runner, "RUNNER_FN", lambda project, cfg, manifest=None: False
    )
    assert queue_runner.main([]) == 1


def test_load_manifest_valid(monkeypatch, tmp_path):
    monkeypatch.setattr(
        queue_runner.config, "validate_manifest", lambda manifest, **kw: []
    )
    proj = _make_project(tmp_path, "valid", 1, ticket_count=2)
    manifest = queue_runner._load_manifest(proj, proj["path"])
    assert manifest["project"] == "valid"
    assert len(manifest["tickets"]) == 2


def test_load_manifest_rejects_bad_json(tmp_path):
    proj_dir = tmp_path / "x"
    proj_dir.mkdir()
    (proj_dir / "tasks.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError):
        queue_runner._load_manifest({"tasks": "tasks.json"}, str(proj_dir))
