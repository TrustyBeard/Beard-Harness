# SPDX-License-Identifier: Apache-2.0
"""Priority-ordered multi-project driver for beard-harness.

Reads ``projects_queue.json`` via :mod:`config`, sorts projects by
``priority`` ascending (1 = fixed-scope first, 2 = personal,
expansion-eligible), loads each project's tasks manifest, deep-merges
``config_overrides`` onto the base ``harness_config.json``, validates
the merged effective configuration with ``config.validate_config``
before dispatch, and invokes the harness core for that project through
the module-level ``RUNNER_FN`` seam.  Execution is strictly sequential; a failing
project is logged and the queue continues (fail-collect, not
fail-fast).  An aggregate summary is printed at the end.

The default ``RUNNER_FN`` is a subprocess call of the harness
entrypoint (``harness.py``) with the project directory.  Tests inject
a fake ``RUNNER_FN``; no network, no parallel model servers, and no
project-specific logic live in this module.
"""

import argparse
import inspect
import json
import os
import subprocess
import sys
import tempfile

import config

__all__ = [
    "RUNNER_FN",
    "run_queue",
    "main",
    "_default_runner",
    "_deep_merge",
    "deep_merge",
    "_run_project",
    "_load_manifest",
    "_invoke_runner",
    "_interpret_result",
]


def _deep_merge(base, over):
    """Compatibility seam: delegate to the authoritative ``config._deep_merge``.

    Resolved at call time through the config module, so monkeypatched
    seams stay visible (tests/test_security_hardening.py,
    tests/test_deep_merge.py).  The strict input contract (dict base,
    dict-or-None override, independent deep copy) lives in config; this
    wrapper adds no validation of its own - queue_runner recognizes
    arguments invalid for its operation independently (see
    ``_default_runner`` and ``_run_project``), so no duplicate
    configuration validation is introduced here.
    """
    return config._deep_merge(base, over)


deep_merge = _deep_merge


def _priority(project):
    """Priority of a project dict; defaults to 2, invalid values fall back to 2."""
    if not isinstance(project, dict):
        return 999
    try:
        return int(project.get("priority", 2))
    except (TypeError, ValueError):
        return 2


def _default_runner(project, cfg=None, manifest=None):
    """Default RUNNER_FN: subprocess call of the harness entrypoint.

    Runs ``[sys.executable, <repo>/harness.py, <project dir>]`` with
    ``cwd`` set to the project directory and returns the exit code.

    Configuration handoff contract: ``cfg is None`` means no configuration
    was supplied - the legacy argv (no ``--config``) is preserved for
    direct callers.  Any dict (including ``{}``) is an explicitly
    supplied effective configuration: it is written to a private
    (mkstemp, mode 0600) temporary JSON file and handed to the child
    through ``--config <path>`` so the harness cannot silently replace
    it with an on-disk configuration source.  Any other non-None type
    is unsupported and raises ``TypeError`` without launching the
    subprocess.  Contents are never logged.  A write failure propagates
    (the caller records the project failed); cleanup failures are
    reported on stderr (temp path + error text only) and never mask the
    child's outcome.
    """
    if isinstance(project, dict):
        project_path = os.path.expanduser(str(project.get("path", ".")))
    else:
        project_path = os.path.expanduser(str(project))
    harness_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "harness.py"
    )
    argv = [sys.executable, harness_path, project_path]
    if cfg is None:
        result = subprocess.run(argv, cwd=project_path)
        return result.returncode
    if not isinstance(cfg, dict):
        raise TypeError(
            "cfg must be a dict or None, got %s" % type(cfg).__name__
        )
    fd, tmp_path = tempfile.mkstemp(prefix="harness_cfg_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(cfg, handle)
        result = subprocess.run(
            argv + ["--config", tmp_path], cwd=project_path
        )
        return result.returncode
    finally:
        try:
            os.unlink(tmp_path)
        except OSError as exc:
            print(
                f"[queue_runner] WARNING: temporary config cleanup failed "
                f"for {tmp_path}: {exc}",
                file=sys.stderr,
            )


RUNNER_FN = _default_runner


def _load_manifest(project, project_path):
    """Load and validate a project's tasks manifest.

    The ``tasks`` entry is resolved relative to ``project_path`` unless
    absolute.  Raises ``FileNotFoundError`` for a missing file and
    ``ValueError`` for malformed JSON or manifest validation errors.
    """
    tasks_value = (
        project.get("tasks") or project.get("tasks_file") or project.get("manifest")
    )
    if not tasks_value:
        raise ValueError("project missing 'tasks' entry")
    tasks_path = os.path.expanduser(str(tasks_value))
    if not os.path.isabs(tasks_path):
        tasks_path = os.path.join(project_path, tasks_path)
    if not os.path.isfile(tasks_path):
        raise FileNotFoundError(f"tasks manifest not found: {tasks_path}")
    try:
        with open(tasks_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed tasks manifest {tasks_path}: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"cannot read tasks manifest {tasks_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"tasks manifest {tasks_path} is not a JSON object")
    validate = getattr(config, "validate_manifest", None)
    if callable(validate):
        try:
            errors = validate(manifest)
        except Exception as exc:
            raise ValueError(
                f"invalid tasks manifest {tasks_path}: {exc}"
            ) from exc
        if errors:
            raise ValueError("; ".join(str(e) for e in errors))
    return manifest


def _interpret_result(result):
    """Interpret a runner return value as ``(ok, passed, failed, detail)``.

    ``passed``/``failed`` are ticket counts when the runner supplies
    them, otherwise ``None`` (the caller falls back to the manifest
    ticket count).  Supported shapes: ``None`` (ok), ``bool``,
    ``int`` exit code, ``(ok, detail, ...)`` tuple, and ``dict`` with
    ``ok``/``success``/``status`` and/or ``passed``/``failed`` counts.
    """
    if result is None:
        return True, None, None, None
    if isinstance(result, bool):
        return result, None, None, None
    if isinstance(result, int):
        return result == 0, None, None, None
    if isinstance(result, tuple):
        if not result:
            return True, None, None, None
        first = result[0]
        if isinstance(first, bool):
            ok = first
        elif isinstance(first, int):
            ok = first == 0
        else:
            ok = bool(first)
        detail = result[1] if len(result) > 1 and isinstance(result[1], str) else None
        return ok, None, None, detail
    if isinstance(result, dict):
        if "ok" in result:
            ok = bool(result["ok"])
        elif "success" in result:
            ok = bool(result["success"])
        elif "status" in result:
            ok = str(result["status"]).lower() in (
                "ok",
                "success",
                "passed",
                "complete",
                "completed",
            )
        elif isinstance(result.get("passed"), bool):
            ok = bool(result["passed"])
        elif isinstance(result.get("failed"), int) and not isinstance(
            result.get("failed"), bool
        ):
            ok = result["failed"] == 0
        else:
            ok = True
        passed = None
        for key in ("passed_count", "tickets_passed", "passed_tickets", "passed"):
            value = result.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                passed = value
                break
        failed = None
        for key in ("failed_count", "tickets_failed", "failed_tickets", "failed"):
            value = result.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                failed = value
                break
        detail = result.get("detail") if isinstance(result.get("detail"), str) else None
        return ok, passed, failed, detail
    if isinstance(result, str):
        return True, None, None, result
    return bool(result), None, None, None


def _invoke_runner(runner, project, cfg, manifest):
    """Invoke ``runner`` adapting to its arity (1, 2, or 3 positional args)."""
    if runner is None:
        raise RuntimeError("no runner configured")
    try:
        signature = inspect.signature(runner)
    except (TypeError, ValueError):
        try:
            return runner(project, cfg, manifest)
        except TypeError:
            return runner(project, cfg)
    params = list(signature.parameters.values())
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    if has_var_pos:
        return runner(project, cfg, manifest)
    if has_var_kw and not positional:
        project_path = (
            os.path.expanduser(str(project.get("path", ".")))
            if isinstance(project, dict)
            else str(project)
        )
        return runner(
            project=project,
            cfg=cfg,
            config=cfg,
            manifest=manifest,
            project_path=project_path,
        )
    if len(positional) >= 3:
        return runner(project, cfg, manifest)
    if len(positional) == 2:
        return runner(project, cfg)
    if len(positional) == 1:
        return runner(project)
    if len(positional) == 0:
        return runner()
    return runner(project, cfg, manifest)


def _run_project(project, base_cfg, runner):
    """Run one project; never raises (per-project failures are recorded).

    AR-003 boundary contract: ``config_overrides`` must be absent, ``None``
    or a dict - any other type is an explicit per-project failure naming
    the invalid argument, regardless of truthiness (no ``or {}`` coercion).
    The merged effective configuration is validated with
    ``config.validate_config`` BEFORE any runner is invoked; an invalid
    effective configuration is an explicit per-project failure carrying
    the actionable diagnostics, and never reaches the runner or a
    fallback configuration.
    """
    if not isinstance(project, dict):
        return {
            "name": "unknown",
            "path": "",
            "priority": 999,
            "status": "failed",
            "ok": False,
            "tickets": 0,
            "passed": 0,
            "failed": 0,
            "detail": None,
            "error": "project entry is not an object",
        }
    name = project.get("name") or "unknown"
    project_path = os.path.expanduser(str(project.get("path") or "."))
    manifest = None
    try:
        manifest = _load_manifest(project, project_path)
        overrides = project.get("config_overrides")
        if overrides is None:  # absent or explicit None: no overrides
            overrides = {}
        if not isinstance(overrides, dict):
            raise ValueError(
                "config_overrides must be an object or null, got %s"
                % type(overrides).__name__
            )
        merged_cfg = _deep_merge(base_cfg, overrides)
        config_errs = config.validate_config(merged_cfg)
        if config_errs:
            raise ValueError(
                "invalid harness config: " + "; ".join(config_errs)
            )
        result = _invoke_runner(runner, project, merged_cfg, manifest)
        ok, passed, failed, detail = _interpret_result(result)
        total = (
            len(manifest.get("tickets"))
            if isinstance(manifest.get("tickets"), list)
            else 0
        )
        if passed is None:
            passed = total if ok else 0
        if failed is None:
            failed = 0 if ok else total
        status = "ok" if ok else "failed"
        print(
            f"[queue_runner] {name} ({project_path}): {status} - "
            f"{passed} passed, {failed} failed"
        )
        return {
            "name": name,
            "path": project_path,
            "priority": _priority(project),
            "status": status,
            "ok": ok,
            "tickets": total,
            "passed": passed,
            "failed": failed,
            "detail": detail,
            "error": None,
        }
    except Exception as exc:
        total = (
            len(manifest.get("tickets"))
            if isinstance(manifest, dict) and isinstance(manifest.get("tickets"), list)
            else 0
        )
        print(f"[queue_runner] {name} ({project_path}): failed - {exc}")
        return {
            "name": name,
            "path": project_path,
            "priority": _priority(project),
            "status": "failed",
            "ok": False,
            "tickets": total,
            "passed": 0,
            "failed": total,
            "detail": None,
            "error": str(exc),
        }


def run_queue(queue_path="projects_queue.json", config_path="harness_config.json", runner=None):
    """Run every project in the queue, sequentially, in priority order.

    Missing or malformed queue/config files propagate (``FileNotFoundError``
    / ``ValueError`` from :mod:`config`).  Per-project failures are
    collected, not raised.  Returns a summary dict with ``projects``
    (per-project entries), ``succeeded``/``failed`` project counts,
    ``total``, and ticket tallies (``tickets``, ``tickets_passed``,
    ``tickets_failed``, plus ``passed``/``total_passed``/``total_failed``
    aliases).
    """
    raw = config.load_queue(queue_path)
    if isinstance(raw, dict):
        if "projects" not in raw:
            raise ValueError("malformed queue: dict without 'projects' key")
        projects = raw["projects"]
    elif isinstance(raw, list):
        projects = raw
    else:
        raise ValueError("malformed queue: expected list or dict with 'projects'")
    if not isinstance(projects, list):
        raise ValueError("malformed queue: 'projects' is not a list")
    base_cfg = config.load_config(config_path)
    if base_cfg is None:
        base_cfg = {}
    if not isinstance(base_cfg, dict):
        raise ValueError("malformed config: expected object")
    effective_runner = runner if runner is not None else RUNNER_FN
    if effective_runner is None:
        raise RuntimeError("no runner configured")
    sorted_projects = sorted(
        projects, key=lambda p: _priority(p) if isinstance(p, dict) else 999
    )
    entries = [_run_project(project, base_cfg, effective_runner) for project in sorted_projects]
    succeeded = sum(1 for entry in entries if entry.get("ok"))
    failed_projects = len(entries) - succeeded
    total_tickets = sum(entry.get("tickets", 0) for entry in entries)
    total_passed = sum(entry.get("passed", 0) for entry in entries)
    total_failed = sum(entry.get("failed", 0) for entry in entries)
    print(
        f"Queue summary: {succeeded} succeeded, {failed_projects} failed, "
        f"{total_passed} passed, {total_failed} failed "
        f"({total_tickets} tickets total)"
    )
    return {
        "projects": entries,
        "succeeded": succeeded,
        "failed": failed_projects,
        "total": len(entries),
        "tickets": total_tickets,
        "tickets_total": total_tickets,
        "passed": total_passed,
        "tickets_passed": total_passed,
        "total_passed": total_passed,
        "tickets_failed": total_failed,
        "total_failed": total_failed,
    }


def main(argv=None):
    """CLI entrypoint; returns 0 if all projects succeeded, 1 otherwise, 2 on fatal error."""
    parser = argparse.ArgumentParser(
        description="Priority-ordered multi-project driver for beard-harness."
    )
    parser.add_argument("queue_path", nargs="?", default=None, help="Path to projects_queue.json")
    parser.add_argument("config_path", nargs="?", default=None, help="Path to harness_config.json")
    parser.add_argument("--queue", dest="queue_flag", default=None)
    parser.add_argument("--config", dest="config_flag", default=None)
    args = parser.parse_args(argv)
    queue_path = args.queue_flag or args.queue_path or "projects_queue.json"
    config_path = args.config_flag or args.config_path or "harness_config.json"
    try:
        summary = run_queue(queue_path, config_path)
    except Exception as exc:
        print(f"queue_runner: {exc}")
        return 2
    return 0 if summary.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
