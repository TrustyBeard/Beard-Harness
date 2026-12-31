"""Contract tests for the authoritative configuration deep merge.

Sprint 1 consolidation: ``config._deep_merge`` is the single authoritative
implementation and ``queue_runner._deep_merge`` / ``queue_runner.deep_merge``
are thin call-time delegations to it.

Classification per the owner verification amendments (each section is
labelled with its ACTUAL pre-implementation behavior against baseline
5ed9e00):

- Section A - mutable-reference sharing defects of the baseline
  ``config._deep_merge``.  RED against baseline: regression tests for the
  authorized correction, NOT characterization tests.
- Section B - the newly authorized strict input contract (explicit
  ``TypeError`` naming the invalid argument and expected type; invalid
  falsey AND truthy inputs; base validated even when the override is
  ``None``).  RED against baseline (baseline raises ``AttributeError`` /
  bare ``TypeError`` with non-identifying messages, or silently accepts
  ``[]``/``()``/key-pair-list bases).  Kept separate from characterization
  per amendment 2.
- Section C - merge-value semantics shared by both baseline
  implementations for dict/dict inputs.  GREEN against baseline AND after
  consolidation: true characterization tests.
- Section D - queue_runner delegation and isolation.
  * delegation-seam proofs (amendment 4: output equivalence alone is
    insufficient) - RED against baseline (baseline queue_runner never
    touches ``config._deep_merge``).
  * alias identity and successive-project isolation through
    ``run_queue`` (amendment 5) - GREEN against baseline (baseline
    queue_runner deep-copies) and after consolidation.
"""
import copy
import json

import pytest

import config
import queue_runner


# ---------------------------------------------------------------------------
# Section A - mutable-reference sharing defects (RED against baseline).
# ---------------------------------------------------------------------------

def test_merged_result_does_not_share_structure_with_base_untouched_subtrees():
    """Baseline shares untouched base subtrees into the result at ANY depth,
    so mutating the merged result corrupts the source configuration."""
    base = {"a": {"x": 1, "nested": {"deep": [1]}},
            "untouched": {"keep": [1, 2]}}
    over = {"a": {"x": 2}}
    merged = config._deep_merge(base, over)
    merged["untouched"]["keep"].append(99)
    merged["a"]["nested"]["deep"].append(3)
    assert base["untouched"]["keep"] == [1, 2]
    assert base["a"]["nested"]["deep"] == [1]


def test_merged_result_does_not_share_structure_with_base_at_merged_depth():
    """Even on the dict-on-dict merge path the baseline leaks base's
    untouched deeper subtrees (``base['a']['b']``) into the result."""
    base = {"a": {"b": {"c": [1]}, "z": 0}}
    over = {"a": {"z": 9}}
    merged = config._deep_merge(base, over)
    assert merged == {"a": {"b": {"c": [1]}, "z": 9}}
    merged["a"]["b"]["c"].append(2)
    assert base["a"]["b"]["c"] == [1]


def test_merged_result_does_not_share_structure_with_override():
    """Baseline places override dict values by reference when the base key
    is missing, and shares every non-dict override value (lists)."""
    over = {"fresh": {"deep": {"v": [1]}}, "lst": [1, 2]}
    base = {"other": 1}
    merged = config._deep_merge(base, over)
    assert merged["fresh"] is not over["fresh"]
    assert merged["fresh"]["deep"] is not over["fresh"]["deep"]
    assert merged["lst"] is not over["lst"]
    merged["fresh"]["deep"]["v"].append(99)
    merged["lst"].append(3)
    assert over["fresh"]["deep"]["v"] == [1]
    assert over["lst"] == [1, 2]


def test_result_does_not_observe_later_input_mutation():
    """Mutating an input AFTER the merge must not be visible in the result
    (baseline shares base's nested lists through untouched keys)."""
    base = {"a": {"x": [1]}, "b": 2}
    over = {"a": {"y": [2]}, "c": {"d": 3}}
    merged = config._deep_merge(base, over)
    base["a"]["x"].append(99)
    over["c"]["d"] = 999
    assert merged["a"]["x"] == [1]
    assert merged["c"]["d"] == 3

# ---------------------------------------------------------------------------
# Section B - authorized strict input restrictions (RED against baseline).
# ---------------------------------------------------------------------------

def test_non_dict_base_raises_typing_error_naming_argument_and_expected_type():
    """Invalid bases - falsey AND truthy - must raise TypeError identifying
    the argument ('base') and the expected type ('dict').  Baseline raises
    non-identifying TypeErrors, a ValueError (set input) or silently
    succeeds for []/()/key-pair-list bases."""
    invalid = [
        None, 0, "", [], (), False,           # falsey invalid bases
        3.5, "text", [1, 2], ["a", "b"], [["a", 1]], {"s"},  # truthy
    ]
    for bad in invalid:
        with pytest.raises(TypeError) as excinfo:
            config._deep_merge(bad, {"a": 1})
        msg = str(excinfo.value)
        assert "base" in msg, msg
        assert "dict" in msg, msg
        assert type(bad).__name__ in msg, msg


def test_non_dict_override_raises_typing_error_naming_argument_and_expected_type():
    """Invalid overrides - falsey AND truthy - must raise TypeError
    identifying the argument ('over') and the expected type
    ('dict or None').  Baseline raises AttributeError for every case."""
    invalid = [
        0, "", [], (), False,                 # falsey invalid overrides
        5, "abc", [1, 2], (1,), 3.5, [["a", 1]], {"s"},  # truthy
    ]
    for bad in invalid:
        with pytest.raises(TypeError) as excinfo:
            config._deep_merge({"a": {"x": 1}}, bad)
        msg = str(excinfo.value)
        assert "over" in msg, msg
        assert "dict" in msg, msg
        assert type(bad).__name__ in msg, msg


def test_invalid_base_rejected_even_when_override_is_none():
    """Base validation is not skipped on the ``over is None`` fast path."""
    for bad in (None, 0, "", [], (), False):
        with pytest.raises(TypeError) as excinfo:
            config._deep_merge(bad, None)
        msg = str(excinfo.value)
        assert "base" in msg, msg
        assert "dict" in msg, msg


def test_none_and_empty_dict_override_return_independent_deep_copy_of_base():
    """``None`` and ``{}`` overrides both yield an independent deep copy of
    the base.  Baseline: None raises AttributeError; {} returns a top-level
    copy that still shares base's nested structure."""
    base = {"a": {"x": [1]}, "b": 2}
    for override in (None, {}):
        merged = config._deep_merge(base, override)
        assert isinstance(merged, dict)
        assert merged == base
        assert merged is not base
        assert merged["a"] is not base["a"]
        merged["a"]["x"].append(99)
        assert base["a"]["x"] == [1]

# ---------------------------------------------------------------------------
# Section C - merge-value characterization (GREEN against baseline).
# ---------------------------------------------------------------------------

def test_nested_merge_precedence_and_replacement():
    base = {"a": {"x": 1, "y": 2}, "b": 1, "lst": [1, 2]}
    over = {"a": {"y": 3}, "c": 2, "lst": [3]}
    merged = config._deep_merge(base, over)
    assert merged == {"a": {"x": 1, "y": 3}, "b": 1, "lst": [3], "c": 2}


def test_deep_recursive_merge_and_empty_dict_override_values():
    base = {"a": {"b": {"c": 1}}, "e": {"x": 1}}
    over = {"a": {"b": {"d": 2}}, "e": {}}
    merged = config._deep_merge(base, over)
    assert merged == {"a": {"b": {"c": 1, "d": 2}}, "e": {"x": 1}}


def test_deeply_nested_values_replace_and_merge():
    base = {"l1": {"l2": {"l3": {"v": 1, "keep": True}}}}
    over = {"l1": {"l2": {"l3": {"v": 2, "extra": [0]},
                          "only_over": None}}}
    merged = config._deep_merge(base, over)
    assert merged == {"l1": {"l2": {"l3": {"v": 2, "keep": True,
                                           "extra": [0]},
                                 "only_over": None}}}


def test_inputs_are_not_mutated_during_merge():
    base = {"a": {"x": [1]}, "b": 2}
    over = {"a": {"y": [2]}, "c": {"d": 3}}
    base_snapshot = copy.deepcopy(base)
    over_snapshot = copy.deepcopy(over)
    merged = config._deep_merge(base, over)
    assert base == base_snapshot
    assert over == over_snapshot
    assert isinstance(merged, dict)

# ---------------------------------------------------------------------------
# Section D - queue_runner delegation seam + isolation.
# ---------------------------------------------------------------------------

def test_queue_runner_deep_merge_delegates_to_config_at_call_time(monkeypatch):
    """Amendment 4: equivalence is not evidence - a controlled monkeypatch
    seam on config._deep_merge must be visible through the queue_runner
    compatibility name (call-time resolution).  RED against baseline."""
    calls = []

    def sentinel(base, over):
        calls.append((base, over))
        return {"delegated": True}

    monkeypatch.setattr(config, "_deep_merge", sentinel)
    out = queue_runner._deep_merge({"a": 1}, {"b": 2})
    assert out == {"delegated": True}
    assert calls == [({"a": 1}, {"b": 2})]


def test_queue_runner_deep_merge_alias_delegates_to_config_at_call_time(monkeypatch):
    """The public ``deep_merge`` alias delegates through the same seam.
    RED against baseline (the alias binds the baseline-local function)."""
    marker = {"delegated_via_alias": True}
    monkeypatch.setattr(config, "_deep_merge",
                        lambda base, over: marker)
    assert queue_runner.deep_merge({"x": 1}, None) is marker


def test_queue_runner_deep_merge_alias_is_same_function():
    """Compatibility export shape (GREEN against baseline and after)."""
    assert queue_runner.deep_merge is queue_runner._deep_merge
    assert "_deep_merge" in queue_runner.__all__
    assert "deep_merge" in queue_runner.__all__


def test_successive_project_configurations_stay_independent(tmp_path,
                                                            monkeypatch):
    """Amendment 5: isolation between successive project configurations
    through queue_runner.run_queue.  Project alpha's runner destructively
    mutates its merged configuration; beta's merged configuration and the
    shared base must remain pristine.  GREEN against baseline (baseline
    queue_runner deep-copies) and after consolidation (the delegation must
    not regress this)."""
    projects = []
    seen = {}
    alpha_before = {}
    # AR-003 fixture upgrade: a schema-valid base derived from DEFAULT_CONFIG
    # (the escalation/expansion values the assertions expect match the
    # defaults); pre-dispatch effective-configuration validation requires it.
    base_cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    base_cfg["shared"] = {"counter": [0]}
    base_snapshot = copy.deepcopy(base_cfg)

    def make_project(name, overrides):
        pdir = tmp_path / name
        pdir.mkdir()
        (pdir / "tasks.json").write_text(json.dumps({
            "project": name,
            "tickets": [{"id": "T1", "title": "t", "status": "done",
                         "result": "ok", "scope_files": ["mod.py"],
                         "verify_cmd":
                             ".venv/bin/python -m pytest tests/test_mod.py -q"}],
        }), encoding="utf-8")
        proj = {"name": name, "path": str(pdir), "tasks": "tasks.json",
                "priority": 1, "allow_expansion": False}
        if overrides is not None:
            proj["config_overrides"] = overrides
        projects.append(proj)

    make_project("alpha", {"escalation": {"tries_per_temp": 1}})
    make_project("beta", {"expansion": {"enabled": False}})

    def fake_runner(project, cfg, manifest=None):
        seen[project["name"]] = cfg
        if project["name"] == "alpha":
            alpha_before[project["name"]] = copy.deepcopy(cfg)
            cfg["escalation"]["temperatures"].append(1.5)
            cfg["escalation"]["tries_per_temp"] = 99
            cfg["shared"]["counter"].append(1)
        return True

    monkeypatch.setattr(queue_runner.config, "load_queue",
                        lambda path="projects_queue.json": projects)
    monkeypatch.setattr(queue_runner.config, "load_config",
                        lambda path="harness_config.json": base_cfg)
    monkeypatch.setattr(queue_runner.config, "validate_manifest",
                        lambda manifest, **kwargs: [])
    monkeypatch.setattr(queue_runner, "RUNNER_FN", fake_runner)

    summary = queue_runner.run_queue()
    assert summary["succeeded"] == 2
    assert summary["failed"] == 0
    # alpha's merge applied the override over the pristine base values...
    assert alpha_before["alpha"]["escalation"] == {
        "temperatures": [0.7, 0.95], "tries_per_temp": 1,
        "max_implementer_tokens": 16000}
    # ...and the runner's destructive mutation landed only on alpha's copy.
    # AR-003 fixture note: a schema-valid base's escalation section carries
    # max_implementer_tokens (unconditionally required by
    # config._validate_config); the exact-equality assertions now include
    # the default value the valid base retains.  Test intent unchanged.
    assert seen["alpha"]["escalation"] == {
        "temperatures": [0.7, 0.95, 1.5], "tries_per_temp": 99,
        "max_implementer_tokens": 16000}
    assert seen["alpha"]["shared"] == {"counter": [0, 1]}
    # beta sees pristine base values - alpha's mutations cannot leak.
    assert seen["beta"]["escalation"] == {
        "temperatures": [0.7, 0.95], "tries_per_temp": 3,
        "max_implementer_tokens": 16000}
    assert seen["beta"]["expansion"] == {"enabled": False, "rounds_max": 4}
    assert seen["beta"]["shared"] == {"counter": [0]}
    # The shared base itself was never touched by any merge or runner.
    assert base_cfg == base_snapshot