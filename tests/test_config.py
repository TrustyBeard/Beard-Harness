"""T1 tests: config.py - config-driven schema loader + manifest validation.

Frozen API (tasks.json T1, ARCHITECTURE.md §1-§2): load_config, load_queue,
get_role, resolve_endpoint, validate_manifest. Defaults must mirror the seed
constants exactly. tmp_path fixtures only; no network/subprocess/sleeps.
"""
import copy
import json
import os

import pytest

import config


def _write(tmp_path, name, payload):
    p = tmp_path / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return str(p)


def _load(tmp_path, payload):
    return config.load_config(_write(tmp_path, "harness_config.json", payload))


# ---------- defaults mirror the seed constants ----------

def test_defaults_mirror_seed_constants(tmp_path):
    cfg = _load(tmp_path, {})
    assert cfg["escalation"]["temperatures"] == [0.7, 0.95]  # v3.1 §11.2: 1.15 dropped (XML envelope loss)
    assert cfg["escalation"]["tries_per_temp"] == 3
    assert cfg["schedule"]["cutoff"] == "14:30"
    assert cfg["schedule"]["max_ticket_passes"] == 3
    assert cfg["expansion"] == {"enabled": True, "rounds_max": 4}
    assert cfg["runtime"] == {"cmd_timeout_sec": 180, "chat_timeout_sec": 1800}
    assert cfg["thermal"]["soft_limit_c"] == 78
    assert cfg["thermal"]["hard_limit_c"] == 86
    assert cfg["thermal"]["soft_cooldown_sec"] == 15
    assert cfg["thermal"]["hard_cooldown_sec"] == 45
    b = cfg["backend"]
    assert b["health_timeout_sec"] == 180
    assert b["health_poll_interval_sec"] == 1.5
    assert b["stop_timeout_sec"] == 15
    assert b["max_tickets_per_session"] == 12
    assert cfg["dashboard"] == {"host": "127.0.0.1", "port": 8090}
    assert cfg["state_file"] == ".harness_state.json"
    assert cfg["single_model_mode"] is False


def test_default_clipping_and_verify(tmp_path):
    cfg = _load(tmp_path, {})
    assert cfg["clipping"] == {"pytest_head": 1300, "pytest_tail": 1800,
                               "result_head": 1000, "result_tail": 2000,
                               "doc_head": 9000}
    assert cfg["verify"]["regression_cmd"] is None
    assert cfg["verify"]["sanity_collect_cmd"] == ".venv/bin/python -m pytest --collect-only -q"
    assert cfg["verify"]["zero_skip_patterns"] == [r"\b[1-9]\d*\s+skipped\b"]
    assert cfg["context"]["default_docs"] == ["ARCHITECTURE.md", "docs/API_SPECS.md", "LESSONS.md"]
    rm = cfg["context"]["repo_map"]
    assert rm == {"enabled": True, "max_chars": 12000, "include_globs": ["*.py"],
                  "exclude_dirs": [".venv", ".git", "__pycache__", "build", "dist"]}


def test_default_roles_mirror_seed(tmp_path):
    cfg = _load(tmp_path, {})
    roles = cfg["roles"]
    assert set(roles) == {"implementer", "planner_and_triage", "deep_audit",
                          "visual_qa"}
    assert roles["implementer"]["managed"]["port"] == 8081
    assert roles["implementer"]["managed"]["engine_config"] == "glimmer_32k.json"
    assert roles["implementer"]["temperature"] == 0.7
    assert roles["planner_and_triage"]["managed"]["port"] == 8080
    assert roles["planner_and_triage"]["managed"]["engine_config"] == "qwen4_128k.json"
    assert roles["planner_and_triage"]["temperature"] == 0.35
    assert roles["deep_audit"]["managed"]["engine_config"] == "glimmer_128k.json"
    assert roles["visual_qa"]["managed"]["port"] == 8082
    assert roles["visual_qa"]["managed"]["engine_config"] == "qwen3vl_128k.json"
    assert roles["visual_qa"]["temperature"] == 0.2


def test_partial_config_deep_merges_defaults(tmp_path):
    cfg = _load(tmp_path, {"escalation": {"temperatures": [0.5, 1.0]}})
    assert cfg["escalation"]["temperatures"] == [0.5, 1.0]
    assert cfg["escalation"]["tries_per_temp"] == 3  # default retained


def test_paths_expanded_at_load(tmp_path):
    cfg = _load(tmp_path, {"backend": {"engine_dir": "~/ai/basalt"}})
    assert not cfg["backend"]["engine_dir"].startswith("~")
    assert cfg["backend"]["engine_dir"] == os.path.expanduser("~/ai/basalt")
    cfg2 = _load(tmp_path, {})
    assert cfg2["backend"]["engine_dir"] == os.path.expanduser("~/ai/basalt")


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        config.load_config(str(tmp_path / "nope.json"))


def test_non_object_root_raises(tmp_path):
    with pytest.raises(ValueError):
        _load(tmp_path, [1, 2, 3])


# ---------- validation failures ----------

def _bad(tmp_path, payload):
    with pytest.raises(ValueError):
        _load(tmp_path, payload)


def test_temperature_validation(tmp_path):
    _bad(tmp_path, {"escalation": {"temperatures": [0.95, 0.7]}})
    _bad(tmp_path, {"escalation": {"temperatures": [0.7, 0.7]}})
    _bad(tmp_path, {"escalation": {"temperatures": []}})
    _bad(tmp_path, {"escalation": {"temperatures": ["hot"]}})
    _bad(tmp_path, {"escalation": {"tries_per_temp": 0}})


def test_cutoff_validation(tmp_path):
    _bad(tmp_path, {"schedule": {"cutoff": "25:00"}})
    _bad(tmp_path, {"schedule": {"cutoff": "1430"}})
    _bad(tmp_path, {"schedule": {"cutoff": "aa:bb"}})
    _bad(tmp_path, {"schedule": {"max_ticket_passes": 0}})


def test_verify_section_validation(tmp_path):
    _bad(tmp_path, {"verify": {"zero_skip_patterns": ["("]}})
    _bad(tmp_path, {"verify": {"zero_skip_patterns": "not-a-list"}})
    _bad(tmp_path, {"verify": {"regression_cmd": 5}})
    _bad(tmp_path, {"verify": {"sanity_collect_cmd": 5}})


def test_backend_validation(tmp_path):
    _bad(tmp_path, {"backend": {"host": 5}})
    _bad(tmp_path, {"backend": {"serve_args": "serve"}})
    _bad(tmp_path, {"backend": {"health_poll_interval_sec": 0}})
    _bad(tmp_path, {"backend": {"max_tickets_per_session": 0}})


def test_thermal_runtime_validation(tmp_path):
    _bad(tmp_path, {"thermal": {"poll_command": []}})
    _bad(tmp_path, {"thermal": {"soft_limit_c": "hot"}})
    _bad(tmp_path, {"runtime": {"cmd_timeout_sec": 0}})


def test_clipping_context_dashboard_validation(tmp_path):
    _bad(tmp_path, {"clipping": {"pytest_head": -1}})
    _bad(tmp_path, {"context": {"repo_map": {"max_chars": 0}}})
    _bad(tmp_path, {"context": {"repo_map": {"enabled": "yes"}}})
    _bad(tmp_path, {"dashboard": {"port": 0}})
    _bad(tmp_path, {"dashboard": {"port": 70000}})
    _bad(tmp_path, {"dashboard": {"host": 5}})


def test_role_validation(tmp_path):
    _bad(tmp_path, {"roles": {"implementer": None}})
    _bad(tmp_path, {"roles": {"implementer": {"temperature": "hot"}}})
    _bad(tmp_path, {"roles": {"implementer": {"url": 5}}})
    _bad(tmp_path, {"roles": {"implementer": {"managed": {"port": "8081"}}}})


def test_single_model_mode_validation(tmp_path):
    _bad(tmp_path, {"single_model_mode": True, "single_model": {"url": ""}})
    _bad(tmp_path, {"single_model_mode": True, "single_model": {"model": ""}})


# ---------- get_role / resolve_endpoint ----------

def test_get_role(tmp_path):
    cfg = _load(tmp_path, {})
    assert config.get_role(cfg, "implementer")["url"]
    with pytest.raises(ValueError):
        config.get_role(cfg, "auditor")


def test_resolve_endpoint_role_mode(tmp_path):
    cfg = _load(tmp_path, {})
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    assert url == cfg["roles"]["planner_and_triage"]["url"]
    assert model == cfg["roles"]["planner_and_triage"]["model"]


def test_resolve_endpoint_single_model_mode(tmp_path):
    cfg = _load(tmp_path, {"single_model_mode": True})
    url, model = config.resolve_endpoint(cfg, "implementer")
    assert url == cfg["single_model"]["url"]
    assert model == cfg["single_model"]["model"]


# ---------- validate_manifest ----------

def _ticket(tid="T1", deps=None, scope=None,
            verify=".venv/bin/python -m pytest tests/test_x.py -q", **kw):
    t = {"id": tid, "title": "t", "status": "pending",
         "depends_on": deps if deps is not None else [],
         "scope_files": scope if scope is not None else ["a.py"],
         "spec_refs": [], "notes": "n", "verify_cmd": verify}
    t.update(kw)
    return t


def test_validate_manifest_valid():
    manifest = {"tickets": [_ticket("T1"), _ticket("T2", deps=["T1"])]}
    assert config.validate_manifest(manifest) == []


def test_validate_manifest_bad_ids():
    assert config.validate_manifest({"tickets": [_ticket("t1")]})
    assert config.validate_manifest({"tickets": [_ticket("T")]})
    assert config.validate_manifest({"tickets": [_ticket(7)]})


def test_validate_manifest_duplicate_ids():
    errs = config.validate_manifest({"tickets": [_ticket("T1"), _ticket("T1", scope=["b.py"])]})
    assert any("duplicate" in e.lower() for e in errs)


def test_validate_manifest_unknown_dep():
    assert config.validate_manifest({"tickets": [_ticket("T1", deps=["T9"])]})


def test_validate_manifest_cycle():
    m = {"tickets": [_ticket("T1", deps=["T2"]), _ticket("T2", deps=["T1"])]}
    errs = config.validate_manifest(m)
    assert any("cycle" in e.lower() for e in errs)


def test_validate_manifest_scope_and_verify():
    assert config.validate_manifest({"tickets": [_ticket("T1", scope=[])]})
    assert config.validate_manifest({"tickets": [_ticket("T1", verify="python -m pytest x -q")]})
    assert config.validate_manifest({"tickets": [_ticket("T1", verify=".venv/bin/python -m pytest x -v")]})
    assert config.validate_manifest({"tickets": [_ticket("T1", verify="")]})
    # trailing whitespace tolerated
    ok = _ticket("T1", verify=".venv/bin/python -m pytest x -q\n")
    assert config.validate_manifest({"tickets": [ok]}) == []


def test_validate_manifest_structure():
    assert config.validate_manifest({})
    assert config.validate_manifest([])
    assert config.validate_manifest({"tickets": {}})
    assert config.validate_manifest({"tickets": [{"id": "T1"}]})


def test_validate_manifest_subticket_suffix():
    m = {"tickets": [_ticket("T7a")]}
    assert config.validate_manifest(m)  # default: suffix rejected
    assert config.validate_manifest(m, allow_subticket_suffix=True) == []
    m2 = {"tickets": [_ticket("T7ab")]}
    assert config.validate_manifest(m2, allow_subticket_suffix=True)


# ---------- load_queue ----------

def _queue_entry(name="p", path="~/x", priority=1, **kw):
    e = {"name": name, "path": path, "tasks": "tasks.json", "priority": priority,
         "allow_expansion": False, "config_overrides": {}}
    e.update(kw)
    return e


def test_load_queue_ok(tmp_path):
    payload = {"projects": [_queue_entry(),
                            _queue_entry(name="q", priority=2, allow_expansion=True)]}
    projs = config.load_queue(_write(tmp_path, "q.json", payload))
    assert len(projs) == 2
    assert projs[0]["path"] == os.path.expanduser("~/x")
    assert projs[0]["priority"] == 1
    assert projs[1]["allow_expansion"] is True


def test_load_queue_failures(tmp_path):
    with pytest.raises(ValueError):
        config.load_queue(_write(tmp_path, "q1.json", {"projects": [{"name": "x"}]}))
    with pytest.raises(ValueError):
        config.load_queue(_write(tmp_path, "q2.json", {"projects": [_queue_entry(priority=0)]}))
    with pytest.raises(ValueError):
        config.load_queue(_write(tmp_path, "q3.json", {"projects": {}}))
    with pytest.raises(ValueError):
        config.load_queue(_write(tmp_path, "q4.json", [1]))
    with pytest.raises(ValueError):
        config.load_queue(_write(tmp_path, "q5.json", {"projects": [_queue_entry(config_overrides=5)]}))


# ---------- AR-003: override contract + public validation interface ----------


def test_load_queue_accepts_null_overrides(tmp_path):
    """AR-003: explicit None means no overrides and normalizes to {}."""
    projs = config.load_queue(
        _write(tmp_path, "qn.json",
               {"projects": [_queue_entry(config_overrides=None)]}))
    assert projs[0]["config_overrides"] == {}


def test_load_queue_absent_overrides_normalized_to_empty(tmp_path):
    """AR-003: absent config_overrides means no overrides; normalized to {}."""
    entry = _queue_entry()
    del entry["config_overrides"]
    projs = config.load_queue(_write(tmp_path, "qa.json", {"projects": [entry]}))
    assert projs[0]["config_overrides"] == {}


@pytest.mark.parametrize("bad", [0, "", [], False, 5, "abc", [1, 2], (1,), 3.5])
def test_load_queue_rejects_invalid_override_types_regardless_of_truthiness(bad, tmp_path):
    """AR-003: every other type is rejected explicitly, falsey AND truthy."""
    with pytest.raises(ValueError):
        config.load_queue(
            _write(tmp_path, "qb.json",
                   {"projects": [_queue_entry(config_overrides=bad)]}))


def test_validate_config_public_interface():
    """AR-003: config.validate_config is the public interface to the single
    authoritative validation implementation; it validates an already-resolved
    dict (no file reread, no default reapplication) and _validate_config
    remains as a compatibility alias for existing callers."""
    assert config.validate_config is config._validate_config
    assert config.validate_config(copy.deepcopy(config.DEFAULT_CONFIG)) == []
    bad = copy.deepcopy(config.DEFAULT_CONFIG)
    bad["state_file"] = ""
    errs = config.validate_config(bad)
    assert any("state_file" in e for e in errs)
