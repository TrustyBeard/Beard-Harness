import json
import pytest
import config
import harness

def _cfg():
    return {"schedule": {"cutoff": "14:30", "max_ticket_passes": 3},
            "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 3},
            "expansion": {"enabled": True, "rounds_max": 4}}

def test_validate_accepts_good_overlay():
    assert config.validate_runtime_overlay({"schedule": {"cutoff": "15:00"}, "polish_only": True, "stop_requested": False, "current": {"ticket_id": "T1", "status": "running"}}) == []

def test_validate_rejects_bad_shapes():
    assert config.validate_runtime_overlay({"schedule": {"cutoff": "25:00"}})
    assert config.validate_runtime_overlay({"escalation": {"temperatures": [0.9, 0.7]}})
    assert config.validate_runtime_overlay({"escalation": {"tries_per_temp": 0}})
    assert config.validate_runtime_overlay({"expansion": {"enabled": "yes"}})
    assert config.validate_runtime_overlay({"expansion": {"rounds_max": -1}})
    assert config.validate_runtime_overlay({"polish_only": "yes"})
    assert config.validate_runtime_overlay({"current": "T1"})
    assert config.validate_runtime_overlay("nope")

def test_load_missing_and_corrupt(tmp_path):
    assert config.load_runtime_overlay(tmp_path / "nope.json") == {}
    p = tmp_path / "bad.json"; p.write_text("{bad")
    assert config.load_runtime_overlay(p) == {}
    p.write_text('"just a string"')
    assert config.load_runtime_overlay(p) == {}

def test_write_preserves_other_keys(tmp_path):
    p = tmp_path / "rt.json"
    config.write_runtime_overlay(p, {"polish_only": True})
    config.write_runtime_overlay(p, {"stop_requested": False})
    data = json.loads(p.read_text())
    assert data["polish_only"] is True and data["stop_requested"] is False
    with pytest.raises(ValueError):
        config.write_runtime_overlay(p, {"schedule": {"cutoff": "99:99"}})

def test_apply_merges_deep_copy():
    cfg = _cfg()
    out = config.apply_runtime_overlay(cfg, {"schedule": {"cutoff": "15:00"}})
    assert out["schedule"]["cutoff"] == "15:00"
    assert out["schedule"]["max_ticket_passes"] == 3
    assert cfg["schedule"]["cutoff"] == "14:30"

def test_harness_seams(tmp_path, monkeypatch):
    p = tmp_path / ".harness_runtime.json"
    config.write_runtime_overlay(p, {"stop_requested": True, "current": {}})
    assert harness.read_runtime_overlay(tmp_path) == json.loads(p.read_text())
    assert harness.runtime_stop_requested(tmp_path) is True
    assert harness.runtime_stop_requested({}) is False
    harness.write_current(tmp_path, "T1", "running")
    data = json.loads(p.read_text())
    assert data["current"] == {"ticket_id": "T1", "status": "running"}
    assert data["stop_requested"] is True
    monkeypatch.setattr(harness, "read_runtime_overlay", lambda root: {"schedule": {"cutoff": "16:00"}})
    out = harness.apply_runtime_overlay(_cfg(), tmp_path)
    assert out["schedule"]["cutoff"] == "16:00"
