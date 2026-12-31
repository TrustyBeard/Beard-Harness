import copy
import json
import os
import sys
from pathlib import Path

import pytest

import config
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
        # AR-003 fixture upgrade: a schema-valid base derived from
        # DEFAULT_CONFIG.  Pre-dispatch effective-configuration validation
        # requires a valid base; test intent and assertions are unchanged.
        base_cfg = copy.deepcopy(config.DEFAULT_CONFIG)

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
    # AR-003 fixture upgrade: schema-valid base derived from DEFAULT_CONFIG;
    # the historical temperatures list is preserved so the merge assertions
    # are unchanged.
    base = copy.deepcopy(config.DEFAULT_CONFIG)
    base["escalation"]["temperatures"] = [0.7, 0.95, 1.15]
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
    # AR-003 fixture note: the escalation section of a schema-valid base
    # carries max_implementer_tokens (unconditionally required by
    # config._validate_config); the exact-equality assertion now includes
    # the default value the valid base retains.  Test intent unchanged.
    assert seen[0]["escalation"] == {"temperatures": [0.7, 0.95, 1.15],
                                     "tries_per_temp": 1,
                                     "max_implementer_tokens": 16000}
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


# ---------- AR-003: effective configuration validation ----------


def _capture_runner(monkeypatch, called):
    def fake(project, cfg, manifest=None):
        called.append(project["name"])
        return True
    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)


@pytest.mark.parametrize("bad", [0, "", [], False, 5, "abc", [1, 2], ("t",), 3.5])
def test_run_project_invalid_override_type_rejected_before_runner(monkeypatch, tmp_path, bad):
    """AR-003: every non-dict, non-None config_overrides value - falsey AND
    truthy - must be an explicit per-project failure naming the argument,
    and the runner must never be invoked.  Baseline: falsey values were
    silently coerced to {} by ``or {}`` and the project ran 'ok'."""
    proj = _make_project(tmp_path, "badoverrides", 1, config_overrides=bad)
    _patch_loaders(monkeypatch, [proj])
    called = []
    _capture_runner(monkeypatch, called)
    summary = queue_runner.run_queue()
    assert summary["failed"] == 1
    assert summary["succeeded"] == 0
    entry = summary["projects"][0]
    assert entry["status"] == "failed"
    assert entry["ok"] is False
    assert "config_overrides" in entry["error"]
    assert type(bad).__name__ in entry["error"]
    assert called == []


def test_run_project_invalid_effective_config_rejected_before_runner(monkeypatch, tmp_path):
    """AR-003: an override that produces an invalid effective configuration
    must fail the project explicitly BEFORE any runner invocation, with the
    invalid field named in the structured error.  Baseline: the runner was
    invoked with the invalid merged configuration."""
    proj = _make_project(tmp_path, "badcfg", 1,
                         config_overrides={"state_file": ""})
    _patch_loaders(monkeypatch, [proj])
    called = []
    _capture_runner(monkeypatch, called)
    summary = queue_runner.run_queue()
    assert summary["failed"] == 1
    entry = summary["projects"][0]
    assert entry["status"] == "failed"
    assert entry["ok"] is False
    assert "invalid harness config" in entry["error"]
    assert "state_file" in entry["error"]
    assert called == []


def test_run_project_cross_field_merge_invalid_rejected(monkeypatch, tmp_path):
    """AR-003 cross-field case: midstream_pause_c=70 is a fine number in
    isolation and the base midstream_resume_c=74 is fine, but the EFFECTIVE
    merged configuration violates the thermal hysteresis invariant.
    Validation must operate on the merged configuration, not on override
    values in isolation.  Baseline: the runner was invoked."""
    proj = _make_project(tmp_path, "crossfield", 1,
                         config_overrides={"thermal": {"midstream_pause_c": 70}})
    _patch_loaders(monkeypatch, [proj])
    called = []
    _capture_runner(monkeypatch, called)
    summary = queue_runner.run_queue()
    assert summary["failed"] == 1
    entry = summary["projects"][0]
    assert entry["status"] == "failed"
    assert "midstream_pause_c" in entry["error"]
    assert "midstream_resume_c" in entry["error"]
    assert called == []


@pytest.mark.parametrize("mode", ["absent", "none", "empty"])
def test_run_project_no_override_forms_reach_runner_with_base_config(monkeypatch, tmp_path, mode):
    """AR-003 contract characterization: absent, explicit None and {}
    overrides all mean 'no overrides' - the runner receives an independent
    deep copy of the base configuration and the project succeeds."""
    proj = _make_project(tmp_path, "noov_" + mode, 1)
    if mode == "none":
        proj["config_overrides"] = None
    elif mode == "empty":
        proj["config_overrides"] = {}
    else:  # "absent": explicitly remove the key so absent, explicit None
        # and {} are genuinely distinct test inputs regardless of how the
        # project helper builds it.
        proj.pop("config_overrides", None)
    assert ("config_overrides" in proj) == (mode != "absent")
    base = _patch_loaders(monkeypatch, [proj])
    seen = {}

    def fake(project, cfg, manifest=None):
        seen["cfg"] = cfg
        return True

    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake)
    summary = queue_runner.run_queue()
    assert summary["succeeded"] == 1
    assert summary["failed"] == 0
    assert seen["cfg"] == base
    assert seen["cfg"] is not base
    # base configuration preservation
    assert base == config.DEFAULT_CONFIG


def test_run_queue_invalid_config_project_does_not_block_valid_projects(monkeypatch, tmp_path):
    """AR-003 failure containment: a per-project configuration failure must
    not prevent an independent valid project from executing, and the
    structured result must carry the actionable diagnostic.  Baseline: both
    projects 'succeeded' (the invalid configuration reached the runner)."""
    bad = _make_project(tmp_path, "badcfg", 1,
                        config_overrides={"state_file": ""})
    good = _make_project(tmp_path, "goodcfg", 2)
    _patch_loaders(monkeypatch, [bad, good])
    called = []
    _capture_runner(monkeypatch, called)
    summary = queue_runner.run_queue()
    assert summary["succeeded"] == 1
    assert summary["failed"] == 1
    bad_entry = summary["projects"][0]
    assert bad_entry["name"] == "badcfg"
    assert bad_entry["status"] == "failed"
    assert "invalid harness config" in bad_entry["error"]
    assert "state_file" in bad_entry["error"]
    assert called == ["goodcfg"]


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
