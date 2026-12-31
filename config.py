# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""config.py - config-driven schema loader + manifest validation (ticket T1).

Pure stdlib (json, os, re, pathlib, copy, urllib.request). IO is limited to
reading the two config files plus the §18 bounded loopback engine-probe seam
(discover_local_models; injectable probe, loopback-only URLs, short timeout);
no subprocess, no other network, no LLM calls (ARCHITECTURE.md §1/§18).
Defaults mirror the seed constants exactly (§2). Frozen API (tasks.json T1):
load_config, load_queue, get_role, resolve_endpoint, validate_manifest.
"""
import contextlib
import copy
import fcntl
import json
import os
import re
import tempfile
import threading
import urllib.request
from pathlib import Path

REQUIRED_ROLES = ("implementer", "planner_and_triage", "deep_audit")
CUTOFF_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
TICKET_ID_RE = re.compile(r"^T\d+$")
TICKET_ID_SUFFIX_RE = re.compile(r"^T\d+[a-z]?$")
VERIFY_PREFIX = ".venv/bin/python -m pytest"

DEFAULT_CONFIG = {
    "backend": {
        "host": "127.0.0.1",
        "managed_by_harness": True,
        "engine_dir": "~/ai/basalt",
        "binary": "bin/basalt",
        "serve_args": ["serve", "--config"],
        "health_timeout_sec": 180,
        "health_poll_interval_sec": 1.5,
        "stop_timeout_sec": 15,
        "max_tickets_per_session": 12,
    },
    "roles_mode": "manual",  # T68 (§18): "auto" | "manual" role assignment mode
    "single_model_mode": False,
    "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions", "model": "local-model"},
    "roles": {
        "implementer": {
            "managed_by_harness": True,
            "managed": {"port": 8081, "engine_config": "glimmer_32k.json"},
            "url": "http://127.0.0.1:8081/v1/chat/completions",
            "model": "Muse-Glimmer-1.5-30B-STQ-2.50bpw-Attn3.00",
            "temperature": 0.7,
            "reasoning_effort": "medium",
        },
        "planner_and_triage": {
            "managed_by_harness": True,
            "managed": {"port": 8080, "engine_config": "qwen4_128k.json"},
            "url": "http://127.0.0.1:8080/v1/chat/completions",
            "model": "Qwen4-35B-A3B",
            "temperature": 0.35,
            "reasoning_effort": "high",
        },
        "deep_audit": {
            "managed_by_harness": True,
            "managed": {"port": 8081, "engine_config": "glimmer_128k.json"},
            "url": "http://127.0.0.1:8081/v1/chat/completions",
            "model": "Muse-Glimmer-1.5-30B-STQ-2.50bpw-Attn3.00",
            "temperature": 0.7,
            "reasoning_effort": "high",
        },
        "visual_qa": {
            "managed_by_harness": True,
            "managed": {"port": 8082, "engine_config": "qwen3vl_128k.json"},
            "model": "Qwen3-VL-30B-A3B",
            "temperature": 0.2,
        },
    },
    "escalation": {"temperatures": [0.7, 0.95], "tries_per_temp": 3,
                   "max_implementer_tokens": 16000},
    "schedule": {"cutoff": "14:30", "max_ticket_passes": 3},
    "expansion": {"enabled": True, "rounds_max": 4},
    "thermal": {
        "enabled": True,
        "soft_limit_c": 78,
        "hard_limit_c": 86,
        "soft_cooldown_sec": 15,
        "hard_cooldown_sec": 45,
        "poll_command": ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
        # T84 (§34): mid-stream throttle - freeze the model-server process
        # group mid-request when the GPU runs hot, thaw it once cooled.
        "midstream_enabled": True,
        "midstream_pause_c": 82,
        "midstream_resume_c": 74,
        "thermal_poll_sec": 1.5,
    },
    "runtime": {"cmd_timeout_sec": 180, "chat_timeout_sec": 1800},
    # T48 (§2/§8.2): Stage-1 output-token ceiling. Top-level on purpose:
    # tests/test_config.py pins the runtime dict shape exactly (seed
    # constants) and that test is outside this ticket's scope.
    "stage1_max_tokens": 32768,
    # T61: native stdlib trace coverage gate toggle (harness._line_coverage_gate).
    "enforce_line_coverage": True,
    # T95 (§45): opt-in historical rotation - older done tickets move from
    # tasks.json into tasks_archive.json at the start of each overnight pass.
    "auto_archive_completed": False,
    # T88 (§38): per-ticket runaway budgets - a ticket that exceeds either
    # cap is marked blocked and the queue advances to the next ticket.
    # Presence-conditional validation below; 0 tokens = unlimited.
    "max_ticket_minutes": 15,
    "max_ticket_tokens": 0,
    "clipping": {"pytest_head": 1300, "pytest_tail": 1800, "result_head": 1000,
                 "result_tail": 2000, "doc_head": 9000},
    "context": {
        "default_docs": ["ARCHITECTURE.md", "docs/API_SPECS.md", "LESSONS.md"],
        "extra_context_globs": [],
        "docs_max_chars": 8000,  # T69 (§19): <docs> section cap
        "repo_map": {"enabled": True, "max_chars": 12000, "include_globs": ["*.py"],
                     "exclude_dirs": [".venv", ".git", "__pycache__", "build", "dist"]},
    },
    "verify": {
        "zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
        "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
        "regression_cmd": None,
        # T67 (§3.5.3 sibling): periodic baseline-diff full-suite
        # checkpoints inside run_overnight_pass; 0 (or a missing key in
        # a hand-built cfg dict) disables them.
        "full_suite_interval": 5,
    },
    "dashboard": {"host": "127.0.0.1", "port": 8090},
    "state_file": ".harness_state.json",
    # T93 (§43): cross-project user preferences document at the harness
    # root (gitignored); presence-conditional validation below (T88 rule).
    "user_preferences_file": "user_preferences.md",
}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_str(v):
    return isinstance(v, str)


def _deep_merge(base, over):
    """Authoritative deep merge of ``over`` onto ``base`` (Sprint 1).

    Contract (owner-approved strict input requirements):
    - ``base`` must be a dict; ``over`` must be a dict or ``None``.
      Violations raise ``TypeError`` naming the invalid argument and the
      expected type; the base is validated even when ``over`` is ``None``.
    - ``None`` and empty-dict ``over`` return an independent deep copy of
      ``base``.
    - dict-on-dict values merge recursively; every other nested value is
      replaced by a deep copy of the override value.
    - Neither input is mutated and the result shares no mutable structure
      with either input.  Success always returns a dict.

    ``queue_runner._deep_merge`` / ``queue_runner.deep_merge`` are thin
    call-time delegations to this function; it is the single merge
    implementation in the runtime graph.
    """
    if not isinstance(base, dict):
        raise TypeError(
            "base must be a dict, got %s" % type(base).__name__
        )
    if over is None:
        return copy.deepcopy(base)
    if not isinstance(over, dict):
        raise TypeError(
            "over must be a dict or None, got %s" % type(over).__name__
        )
    result = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def validate_config(cfg):
    """Authoritative configuration validation (AR-003 public interface).

    Returns a list of error strings; empty list = valid.  Accepts an
    already-resolved configuration dict: it never rereads configuration
    files and never reapplies defaults, so it validates a merged effective
    configuration as-is (unknown keys are ignored).  ``load_config`` and
    ``queue_runner._run_project`` share this single implementation;
    ``_validate_config`` remains a compatibility alias for existing
    callers.
    """
    errs = []
    b = cfg.get("backend", {})
    if not isinstance(b, dict):
        return ["backend must be an object"]
    if not _is_str(b.get("host")):
        errs.append("backend.host must be a string")
    if not isinstance(b.get("managed_by_harness"), bool):
        errs.append("backend.managed_by_harness must be a bool")
    if not _is_str(b.get("engine_dir")) or not b.get("engine_dir", "").strip():
        errs.append("backend.engine_dir must be a non-empty string")
    if not _is_str(b.get("binary")) or not b.get("binary", "").strip():
        errs.append("backend.binary must be a non-empty string")
    sa = b.get("serve_args")
    if not isinstance(sa, list) or not all(isinstance(x, str) for x in sa):
        errs.append("backend.serve_args must be a list of strings")
    for key in ("health_timeout_sec", "health_poll_interval_sec", "stop_timeout_sec"):
        if not _is_num(b.get(key)) or b.get(key) <= 0:
            errs.append(f"backend.{key} must be a number > 0")
    if not _is_int(b.get("max_tickets_per_session")) or b.get("max_tickets_per_session", 0) < 1:
        errs.append("backend.max_tickets_per_session must be an int >= 1")
    if not isinstance(cfg.get("single_model_mode"), bool):
        errs.append("single_model_mode must be a bool")
    if cfg.get("single_model_mode"):
        sm = cfg.get("single_model", {})
        if not isinstance(sm, dict) or not _is_str(sm.get("url")) or not sm.get("url", "").strip():
            errs.append("single_model.url must be a non-empty string when single_model_mode")
        if not isinstance(sm, dict) or not _is_str(sm.get("model")) or not sm.get("model", "").strip():
            errs.append("single_model.model must be a non-empty string when single_model_mode")
    # T68 (§18): presence-conditional so frozen hand-built cfg dicts that
    # predate the key stay valid (the seed and load_config always carry it).
    if "roles_mode" in cfg and cfg["roles_mode"] not in ("auto", "manual"):
        errs.append("roles_mode must be 'auto' or 'manual'")
    roles = cfg.get("roles", {})
    if not isinstance(roles, dict):
        errs.append("roles must be an object")
    else:
        for rname in REQUIRED_ROLES:
            r = roles.get(rname)
            if not isinstance(r, dict):
                errs.append(f"roles.{rname} must be an object")
                continue
            if not _is_str(r.get("model")) or not r.get("model", "").strip():
                errs.append(f"roles.{rname}.model must be a non-empty string")
            if "url" in r and (not _is_str(r["url"]) or not r["url"].strip()):
                errs.append(f"roles.{rname}.url must be a non-empty string")
            if "url" not in r and not isinstance(r.get("managed"), dict):
                errs.append(f"roles.{rname} needs an explicit url or a managed port")
            if not _is_num(r.get("temperature")):
                errs.append(f"roles.{rname}.temperature must be a number")
            if "managed_by_harness" in r and not isinstance(r["managed_by_harness"], bool):
                errs.append(f"roles.{rname}.managed_by_harness must be a bool")
            m = r.get("managed")
            if m is not None:
                if not isinstance(m, dict):
                    errs.append(f"roles.{rname}.managed must be an object")
                else:
                    if not _is_int(m.get("port")) or not (1 <= m.get("port", 0) <= 65535):
                        errs.append(f"roles.{rname}.managed.port must be an int port")
                    if not _is_str(m.get("engine_config")) or not m.get("engine_config", "").strip():
                        errs.append(f"roles.{rname}.managed.engine_config must be a non-empty string")
            if "reasoning_effort" in r and not _is_str(r["reasoning_effort"]):
                errs.append(f"roles.{rname}.reasoning_effort must be a string")
    esc = cfg.get("escalation", {})
    temps = esc.get("temperatures")
    if not isinstance(temps, list) or not temps:
        errs.append("escalation.temperatures must be a non-empty list")
    elif not all(_is_num(t) for t in temps):
        errs.append("escalation.temperatures must be numbers")
    elif any(temps[i] >= temps[i + 1] for i in range(len(temps) - 1)):
        errs.append("escalation.temperatures must be strictly ascending")
    if not _is_int(esc.get("tries_per_temp")) or esc.get("tries_per_temp", 0) < 1:
        errs.append("escalation.tries_per_temp must be an int >= 1")
    if not _is_int(esc.get("max_implementer_tokens")) or esc.get("max_implementer_tokens", 0) < 1:
        errs.append("escalation.max_implementer_tokens must be an int >= 1")
    sch = cfg.get("schedule", {})
    cutoff = sch.get("cutoff")
    if not _is_str(cutoff) or not CUTOFF_RE.fullmatch(cutoff):
        errs.append("schedule.cutoff must be 'HH:MM' in 24-hour form")
    if not _is_int(sch.get("max_ticket_passes")) or sch.get("max_ticket_passes", 0) < 1:
        errs.append("schedule.max_ticket_passes must be an int >= 1")
    exp = cfg.get("expansion", {})
    if not isinstance(exp.get("enabled"), bool):
        errs.append("expansion.enabled must be a bool")
    if not _is_int(exp.get("rounds_max")) or exp.get("rounds_max", 0) < 0:
        errs.append("expansion.rounds_max must be an int >= 0")
    th = cfg.get("thermal", {})
    if not isinstance(th.get("enabled"), bool):
        errs.append("thermal.enabled must be a bool")
    for key in ("soft_limit_c", "hard_limit_c"):
        if not _is_num(th.get(key)):
            errs.append(f"thermal.{key} must be a number")
    for key in ("soft_cooldown_sec", "hard_cooldown_sec"):
        if not _is_num(th.get(key)) or th.get(key, -1) < 0:
            errs.append(f"thermal.{key} must be a number >= 0")
    pc = th.get("poll_command")
    if not isinstance(pc, list) or not pc or not all(isinstance(x, str) for x in pc):
        errs.append("thermal.poll_command must be a non-empty list of strings")
    # T84 (§34): presence-conditional midstream keys - hand-built configs
    # that predate T84 stay valid once the defaults merge in.
    if "midstream_enabled" in th and not isinstance(th["midstream_enabled"], bool):
        errs.append("thermal.midstream_enabled must be a bool")
    for key in ("midstream_pause_c", "midstream_resume_c"):
        if key in th and not _is_num(th.get(key)):
            errs.append(f"thermal.{key} must be a number")
    if "thermal_poll_sec" in th and (
            not _is_num(th.get("thermal_poll_sec"))
            or th.get("thermal_poll_sec", -1) <= 0):
        errs.append("thermal.thermal_poll_sec must be a number > 0")
    if ("midstream_pause_c" in th and "midstream_resume_c" in th
            and _is_num(th.get("midstream_pause_c"))
            and _is_num(th.get("midstream_resume_c"))
            and th["midstream_pause_c"] <= th["midstream_resume_c"]):
        errs.append("thermal.midstream_pause_c must be strictly greater "
                    "than thermal.midstream_resume_c (hysteresis)")
    rt = cfg.get("runtime", {})
    for key in ("cmd_timeout_sec", "chat_timeout_sec"):
        if not _is_int(rt.get(key)) or rt.get(key, 0) <= 0:
            errs.append(f"runtime.{key} must be an int > 0")
    if "stage1_max_tokens" in cfg:  # optional (T48); merged defaults carry it
        if not _is_int(cfg["stage1_max_tokens"]) or cfg["stage1_max_tokens"] < 1:
            errs.append("stage1_max_tokens must be an int >= 1")
    if "enforce_line_coverage" in cfg:  # optional (T61); merged defaults carry it
        if not isinstance(cfg["enforce_line_coverage"], bool):
            errs.append("enforce_line_coverage must be a bool")
    if "max_ticket_minutes" in cfg:  # optional (T88); merged defaults carry it
        if (not _is_int(cfg["max_ticket_minutes"])
                or cfg["max_ticket_minutes"] < 1):
            errs.append("max_ticket_minutes must be an int >= 1")
    if "max_ticket_tokens" in cfg:  # optional (T88); 0 = unlimited
        if (not _is_int(cfg["max_ticket_tokens"])
                or cfg["max_ticket_tokens"] < 0):
            errs.append("max_ticket_tokens must be an int >= 0")
    if "auto_archive_completed" in cfg:  # optional (T95); False when absent
        if not isinstance(cfg["auto_archive_completed"], bool):
            errs.append("auto_archive_completed must be a bool")
    cl = cfg.get("clipping", {})
    for key in ("pytest_head", "pytest_tail", "result_head", "result_tail", "doc_head"):
        if not _is_int(cl.get(key)) or cl.get(key, 0) <= 0:
            errs.append(f"clipping.{key} must be an int > 0")
    ctx = cfg.get("context", {})
    for key in ("default_docs", "extra_context_globs"):
        val = ctx.get(key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            errs.append(f"context.{key} must be a list of strings")
    # T69 (§19): the <docs> cap is a strict positive int like repo_map.max_chars.
    if not _is_int(ctx.get("docs_max_chars")) or ctx.get("docs_max_chars", 0) <= 0:
        errs.append("context.docs_max_chars must be an int > 0")
    rm = ctx.get("repo_map", {})
    if not isinstance(rm, dict):
        errs.append("context.repo_map must be an object")
    else:
        if not isinstance(rm.get("enabled"), bool):
            errs.append("context.repo_map.enabled must be a bool")
        if not _is_int(rm.get("max_chars")) or rm.get("max_chars", 0) <= 0:
            errs.append("context.repo_map.max_chars must be an int > 0")
        for key in ("include_globs", "exclude_dirs"):
            val = rm.get(key)
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                errs.append(f"context.repo_map.{key} must be a list of strings")
    v = cfg.get("verify", {})
    zsp = v.get("zero_skip_patterns")
    if not isinstance(zsp, list) or not all(isinstance(x, str) for x in zsp):
        errs.append("verify.zero_skip_patterns must be a list of regex strings")
    else:
        for pat in zsp:
            try:
                re.compile(pat)
            except re.error as exc:
                errs.append(f"verify.zero_skip_patterns invalid regex {pat!r}: {exc}")
    if not _is_str(v.get("sanity_collect_cmd")) or not v.get("sanity_collect_cmd", "").strip():
        errs.append("verify.sanity_collect_cmd must be a non-empty string")
    if v.get("regression_cmd") is not None and not _is_str(v.get("regression_cmd")):
        errs.append("verify.regression_cmd must be null or a string")
    if not _is_int(v.get("full_suite_interval")) or v.get("full_suite_interval", 0) < 0:
        errs.append("verify.full_suite_interval must be an int >= 0")
    d = cfg.get("dashboard", {})
    if not _is_str(d.get("host")):
        errs.append("dashboard.host must be a string")
    if not _is_int(d.get("port")) or not (1 <= d.get("port", 0) <= 65535):
        errs.append("dashboard.port must be an int port")
    if "allow_non_loopback" in d and not isinstance(d.get("allow_non_loopback"), bool):
        errs.append("dashboard.allow_non_loopback must be a bool")
    if not _is_str(cfg.get("state_file")) or not cfg.get("state_file", "").strip():
        errs.append("state_file must be a non-empty string")
    if "user_preferences_file" in cfg:  # optional (T93); merged defaults carry it
        if (not _is_str(cfg["user_preferences_file"])
                or not cfg["user_preferences_file"].strip()):
            errs.append("user_preferences_file must be a non-empty string")
    return errs


# Compatibility alias for the historical private name; both names resolve
# to the one authoritative implementation (AR-003).
_validate_config = validate_config


def load_config(path="harness_config.json"):
    """Load, deep-merge defaults into, validate, and expand path-like values."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("config root must be a JSON object")
    cfg = _deep_merge(copy.deepcopy(DEFAULT_CONFIG), data)
    # T68 (§18): roles_mode inference - an explicit raw value always wins;
    # otherwise raw payloads carrying hand-built roles stay "manual" and
    # fresh minimal setups default to "auto".
    if "roles_mode" not in data:
        cfg["roles_mode"] = "manual" if data.get("roles") else "auto"
    errs = _validate_config(cfg)
    if errs:
        raise ValueError("invalid harness config: " + "; ".join(errs))
    cfg["backend"]["engine_dir"] = os.path.expanduser(cfg["backend"]["engine_dir"])
    return cfg


def load_queue(path="projects_queue.json"):
    """Load + validate projects_queue.json -> list of project dicts (paths expanded)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("projects"), list):
        raise ValueError("projects queue must be an object with a 'projects' list")
    out = []
    for i, proj in enumerate(data["projects"]):
        if not isinstance(proj, dict):
            raise ValueError(f"queue entry {i} must be an object")
        for key in ("name", "path", "tasks"):
            if not _is_str(proj.get(key)) or not proj.get(key, "").strip():
                raise ValueError(f"queue entry {i}: '{key}' must be a non-empty string")
        if not _is_int(proj.get("priority")) or proj["priority"] < 1:
            raise ValueError(f"queue entry {i}: 'priority' must be an int >= 1")
        if not isinstance(proj.get("allow_expansion"), bool):
            raise ValueError(f"queue entry {i}: 'allow_expansion' must be a bool")
        overrides = proj.get("config_overrides", {})
        if overrides is None:  # AR-003: explicit None means no overrides
            overrides = {}
        if not isinstance(overrides, dict):
            raise ValueError(
                f"queue entry {i}: 'config_overrides' must be an object or null"
            )
        proj = dict(proj)
        proj["config_overrides"] = overrides
        proj["path"] = os.path.expanduser(proj["path"])
        out.append(proj)
    return out


def get_role(cfg, role):
    roles = cfg.get("roles", {})
    role_dict = roles.get(role) if isinstance(roles, dict) else None
    if not isinstance(role_dict, dict):
        raise ValueError(f"unknown or invalid role: {role}")
    return role_dict


def resolve_endpoint(cfg, role):
    """(url, model) for a role, honoring single_model_mode / single_model."""
    if cfg.get("single_model_mode"):
        sm = cfg.get("single_model", {})
        return sm["url"], sm["model"]
    r = get_role(cfg, role)
    url = r.get("url")
    if not url:
        managed = r.get("managed") or {}
        if managed.get("port"):
            url = f"http://{cfg['backend']['host']}:{managed['port']}/v1/chat/completions"
        else:
            raise ValueError(f"role '{role}' has neither url nor managed.port")
    return url, r["model"]


def get_stage1_max_tokens(cfg):
    """Output-token ceiling for Stage-1 compiles (T48, §2/§8.2).

    Falls back to 32768 for missing/invalid values so hand-built cfg dicts
    keep working; dashboard._planner_chat_completion passes it through only
    when the resolved chat seam accepts a ``max_tokens`` parameter
    (signature-checked, §11.4 tolerance).
    """
    try:
        value = int(cfg["stage1_max_tokens"])
    except (KeyError, TypeError, ValueError):
        return 32768
    return value if value >= 1 else 32768


def validate_manifest(manifest, allow_subticket_suffix=False,
                      archived_ids=None):
    """Return a list of error strings; empty list = valid manifest (§6, §7).

    With allow_subticket_suffix=True, ticket ids may carry one lowercase
    suffix (^T\\d+[a-z]?$) for runtime re-scoped sub-tickets (§3.3).
    T95 (§45): archived_ids (optional iterable of strings) whitelists ids
    that live in tasks_archive.json - depends_on refs pointing at them
    pass the dependency check (the frozen default behavior is unchanged).
    """
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    tickets = manifest.get("tickets")
    if not isinstance(tickets, list):
        return ["manifest must have a 'tickets' list"]
    id_re = TICKET_ID_SUFFIX_RE if allow_subticket_suffix else TICKET_ID_RE
    errs = []
    ids = []
    deps_map = {}
    for i, t in enumerate(tickets):
        if not isinstance(t, dict):
            errs.append(f"ticket {i}: must be an object")
            continue
        tid = t.get("id")
        if not _is_str(tid) or not id_re.fullmatch(tid):
            errs.append(f"ticket {i}: id {tid!r} invalid (pattern {id_re.pattern})")
            continue
        ids.append(tid)
        scope = t.get("scope_files")
        if not isinstance(scope, list) or not scope or not all(_is_str(s) and s for s in scope):
            errs.append(f"ticket {tid}: scope_files must be a non-empty list of strings")
        verify = t.get("verify_cmd")
        if not _is_str(verify):
            errs.append(f"ticket {tid}: verify_cmd must be a string")
        else:
            v = verify.strip()
            if not v.startswith(VERIFY_PREFIX) or not v.endswith("-q"):
                errs.append(f"ticket {tid}: verify_cmd must start with {VERIFY_PREFIX!r} and end with '-q'")
        deps = t.get("depends_on", [])
        if not isinstance(deps, list) or not all(_is_str(d) for d in deps):
            errs.append(f"ticket {tid}: depends_on must be a list of strings")
        else:
            deps_map[tid] = deps
    seen = set()
    for tid in ids:
        if tid in seen:
            errs.append(f"duplicate ticket id: {tid}")
        seen.add(tid)
    idset = set(ids)
    # T95 (§45): archived ids satisfy depends_on refs even though they are
    # no longer in the active manifest (frozen default: empty whitelist).
    archive_set = set()
    for aid in (archived_ids or ()):
        if _is_str(aid):
            archive_set.add(aid)
    for tid, deps in deps_map.items():
        for d in deps:
            if d not in idset and d not in archive_set:
                errs.append(f"ticket {tid}: depends_on unknown id {d}")
    graph = {tid: set() for tid in idset}
    indeg = {tid: 0 for tid in idset}
    for tid, deps in deps_map.items():
        for d in deps:
            if d in idset and d != tid and tid not in graph[d]:
                graph[d].add(tid)
                indeg[tid] += 1
    for tid, deps in deps_map.items():
        if tid in deps:
            errs.append(f"ticket {tid}: depends_on itself")
    queue = [tid for tid in sorted(idset) if indeg[tid] == 0]
    processed = 0
    while queue:
        node = queue.pop()
        processed += 1
        for nxt in graph[node]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if processed < len(idset):
        stuck = sorted(tid for tid in idset if indeg[tid] > 0)
        errs.append("dependency cycle among tickets: " + ", ".join(stuck))
    return errs


def normalize_manifest_ticket_ids(manifest, existing_ids=None):
    """T72 (§22): reassign invalid/duplicate ticket ids so id collisions
    never fail validate_manifest.

    Pure: a fresh manifest comes back and the input is never mutated. A
    ticket whose id is not a ^T\\d+$ string, or that repeats an earlier
    batch id, is reassigned to the next sequential T<N> starting at
    max(existing_ids ∪ batch valid numbers) + 1 in array order. depends_on
    references to a renamed id are rewritten to its first replacement
    (first-occurrence dedupe); an id kept by an earlier twin is never
    rewritten, and non-string deps entries pass through untouched.
    Non-dict manifests and bad tickets shapes pass through for the
    validators to report. Never raises.
    """
    if not isinstance(manifest, dict):
        return manifest
    tickets = manifest.get("tickets")
    if not isinstance(tickets, list):
        return manifest
    numbers = set()
    for tid in (existing_ids or ()):
        if isinstance(tid, str) and TICKET_ID_RE.fullmatch(tid):
            numbers.add(int(tid[1:]))
    out_tickets = []
    kept = set()
    renames = []  # (index in out_tickets, old id string or None)
    for t in tickets:
        if not isinstance(t, dict):
            out_tickets.append(t)
            continue
        tid = t.get("id")
        if isinstance(tid, str) and TICKET_ID_RE.fullmatch(tid):
            numbers.add(int(tid[1:]))
            if tid in kept:
                renames.append((len(out_tickets), tid))
            else:
                kept.add(tid)
            out_tickets.append(dict(t))
        else:
            renames.append((len(out_tickets),
                            tid if isinstance(tid, str) else None))
            out_tickets.append(dict(t))
    mapping = {}
    next_num = max(numbers, default=0) + 1
    for idx, old in renames:
        new = "T%d" % next_num
        next_num += 1
        if isinstance(old, str) and old not in kept:
            mapping.setdefault(old, new)
        out_tickets[idx]["id"] = new
    if mapping:
        for t in out_tickets:
            deps = t.get("depends_on") if isinstance(t, dict) else None
            if not isinstance(deps, list):
                continue
            if not any(isinstance(d, str) and d in mapping for d in deps):
                continue
            rewritten = []
            for d in deps:
                nd = mapping.get(d, d) if isinstance(d, str) else d
                if nd not in rewritten:
                    rewritten.append(nd)
            t["depends_on"] = rewritten
    out = dict(manifest)
    out["tickets"] = out_tickets
    return out


def _atomic_write_json(path, data):
    """T95 (§45): unique-tmp atomic JSON write in the file's own directory
    (os.replace), mirroring the harness/compiler seams - config.py keeps
    its own helper on purpose (config must never import harness)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                                    dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp_name, path)


def archive_completed_tickets(tasks_path, archive_path, keep_recent=10):
    """T95 (§45): rotate older done tickets out of tasks.json into
    tasks_archive.json (pure stdlib, atomic, never raises).

    Done tickets are ranked by numeric id; the newest keep_recent stay in
    tasks.json (recent depends_on references stay valid) and the older
    ones move into the archive's ``archived_tickets`` list (deduped by
    id, accumulating across rotations). Pending/blocked tickets and ids
    outside ^T\\d+$ never move. Nothing is rewritten when there is
    nothing to move. Returns {"ok", "moved", "kept", "error"}.
    """
    try:
        keep = int(keep_recent)
    except (TypeError, ValueError):
        keep = 10
    keep = max(0, keep)
    try:
        manifest = json.loads(Path(tasks_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "moved": [], "kept": [],
                "error": "tasks.json unreadable: %s" % exc}
    if (not isinstance(manifest, dict)
            or not isinstance(manifest.get("tickets"), list)):
        return {"ok": False, "moved": [], "kept": [],
                "error": "tasks.json must carry a tickets list"}
    tickets = manifest["tickets"]

    def _num(ticket):
        tid = ticket.get("id") if isinstance(ticket, dict) else None
        if isinstance(tid, str) and TICKET_ID_RE.fullmatch(tid):
            return int(tid[1:])
        return None

    done = [t for t in tickets
            if isinstance(t, dict) and t.get("status") == "done"
            and _num(t) is not None]
    done.sort(key=_num, reverse=True)
    stay = done[:keep]
    moved_tickets = done[keep:]
    moved_ids = [t["id"] for t in moved_tickets]
    kept_ids = [t["id"] for t in stay]
    if not moved_tickets:
        return {"ok": True, "moved": [], "kept": kept_ids, "error": None}
    moved_set = set(moved_ids)
    remaining = [t for t in tickets
                 if not (isinstance(t, dict) and t.get("status") == "done"
                         and t.get("id") in moved_set)]
    updated = dict(manifest)
    updated["tickets"] = remaining
    _atomic_write_json(tasks_path, updated)
    archive = {"archived_tickets": []}
    try:
        existing = json.loads(Path(archive_path).read_text(encoding="utf-8"))
        if (isinstance(existing, dict)
                and isinstance(existing.get("archived_tickets"), list)):
            archive = existing
    except (OSError, ValueError):
        pass
    by_id = {t.get("id"): t for t in archive["archived_tickets"]
             if isinstance(t, dict)}
    for t in moved_tickets:
        by_id[t["id"]] = t
    archive["archived_tickets"] = sorted(by_id.values(),
                                         key=lambda t: _num(t) or 0)
    _atomic_write_json(archive_path, archive)
    return {"ok": True, "moved": moved_ids, "kept": kept_ids, "error": None}


def effective_ticket_status(ticket):
    """T81 (§31): the status a ticket should be treated as having.

    Pure + total: a dict ticket whose "status" is missing, None or empty
    reads as "pending", so compiled Stage-2 manifests that omit the
    status key never stall the overnight loop or render as ``[?]`` in
    the morning report; "done"/"blocked"/"skipped_dep"/"pending" pass
    through untouched. Non-dict input returns "" (never raises).
    """
    if not isinstance(ticket, dict):
        return ""
    return ticket.get("status") or "pending"


RUNTIME_FILE = ".harness_runtime.json"

_OVERLAY_THREAD_LOCK = threading.Lock()


@contextlib.contextmanager
def _overlay_write_lock(path):
    """T75 (§25, M-2): serialize overlay read-modify-writes across dashboard
    handler threads and the separate harness process. flock is per open file
    description, so the sibling .lock file covers both threads and processes;
    the thread lock keeps same-process callers off the syscall path. The lock
    always releases, even when the guarded block raises."""
    lock_path = Path(str(path) + ".lock")
    with _OVERLAY_THREAD_LOCK:
        lf = open(lock_path, "a+")
        try:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        finally:
            lf.close()


def write_config_json(path, data):
    """T97 (M-1): public atomic + flock-locked JSON write seam for config
    rewrites (engine-preset apply). The sibling .lock flock serializes
    cross-process read-modify-writes exactly like the runtime overlay, and
    the payload lands through the unique-tmp atomic writer (os.replace), so
    a concurrent reader never observes a torn file. The sibling lock file
    is gitignored next to the runtime overlay lock."""
    path = Path(path)
    with _overlay_write_lock(path):
        _atomic_write_json(path, data)


def validate_runtime_overlay(overlay):
    """Return a list of error strings; empty list = valid overlay (§10.1)."""
    if not isinstance(overlay, dict):
        return ["runtime overlay must be a JSON object"]
    errs = []
    sched = overlay.get("schedule")
    if sched is not None:
        if not isinstance(sched, dict):
            errs.append("schedule must be an object")
        elif "cutoff" in sched and sched["cutoff"] is not None and (
                not _is_str(sched["cutoff"]) or not CUTOFF_RE.match(sched["cutoff"])):
            errs.append("schedule.cutoff must be HH:MM or null (No Cutoff)")
    esc = overlay.get("escalation")
    if esc is not None:
        if not isinstance(esc, dict):
            errs.append("escalation must be an object")
        else:
            temps = esc.get("temperatures")
            if temps is not None and (not isinstance(temps, list) or not all(_is_num(x) for x in temps) or any(temps[i] >= temps[i + 1] for i in range(len(temps) - 1))):
                errs.append("escalation.temperatures must be a strictly ascending list of numbers")
            if "tries_per_temp" in esc and (not _is_int(esc["tries_per_temp"]) or esc["tries_per_temp"] < 1):
                errs.append("escalation.tries_per_temp must be an int >= 1")
    exp = overlay.get("expansion")
    if exp is not None:
        if not isinstance(exp, dict):
            errs.append("expansion must be an object")
        else:
            if "enabled" in exp and not isinstance(exp["enabled"], bool):
                errs.append("expansion.enabled must be a bool")
            if "rounds_max" in exp and (not _is_int(exp["rounds_max"]) or exp["rounds_max"] < 0):
                errs.append("expansion.rounds_max must be an int >= 0")
    for key in ("polish_only", "stop_requested"):
        if key in overlay and not isinstance(overlay[key], bool):
            errs.append(f"{key} must be a bool")
    # T84 (§34): the midstream watchdog's transition markers ride the
    # same overlay the Monitor reads; flat keys only (no nested thermal).
    if "thermal_paused" in overlay and not isinstance(overlay["thermal_paused"], bool):
        errs.append("thermal_paused must be a bool")
    if "gpu_temp_c" in overlay and overlay["gpu_temp_c"] is not None \
            and not _is_num(overlay["gpu_temp_c"]):
        errs.append("gpu_temp_c must be a number or null")
    if "thermal_resume_c" in overlay and not _is_int(overlay["thermal_resume_c"]):
        errs.append("thermal_resume_c must be an int")
    if "thermal" in overlay:
        errs.append("overlay thermal keys are flat: thermal_paused / "
                    "gpu_temp_c / thermal_resume_c (no nested thermal)")
    if "current" in overlay and not isinstance(overlay["current"], dict):
        errs.append("current must be an object")
    return errs


def load_runtime_overlay(path=None):
    """Load the runtime overlay; missing/corrupt/non-dict -> {}."""
    p = Path(path) if path else Path(RUNTIME_FILE)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def write_runtime_overlay(path, overlay):
    """Atomically read-modify-write the overlay, preserving other keys.

    T75 (§25, M-1/M-2): the read-modify-write runs under the advisory
    overlay lock and lands through a unique tempfile.mkstemp temporary, so
    concurrent writers never collide on a shared .tmp name or lose updates.
    """
    errs = validate_runtime_overlay(overlay)
    if errs:
        raise ValueError("; ".join(errs))
    p = Path(path)
    with _overlay_write_lock(p):
        existing = load_runtime_overlay(p)
        merged = _deep_merge(existing, copy.deepcopy(overlay))
        fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".",
                                        suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(merged, indent=2))
        os.replace(tmp_name, p)
    return merged


def apply_runtime_overlay(cfg, overlay):
    """Deep-merge overlay over a copy of cfg; returns a new dict."""
    if not isinstance(cfg, dict) or not isinstance(overlay, dict):
        return cfg
    return _deep_merge(copy.deepcopy(cfg), copy.deepcopy(overlay))


# ---------------------------------------------------------------------------
# T68 (§18): engine quick-presets, local engine discovery, dynamic test caps.
#
# The §1 charter is amended here: discovery performs bounded loopback GETs
# of the well-known local model endpoints below through the injectable probe
# seam (default: _default_probe - stdlib urllib, short timeout, loopback-only
# URLs from DISCOVERY_ENDPOINTS). No other network access, no subprocesses,
# no LLM calls.
# ---------------------------------------------------------------------------

DISCOVERY_SEARCH_DIRS = ("~/ai/basalt", "~/ai/strata", "~/.basalt", "~/.strata")
DISCOVERY_ENDPOINTS = {
    "ollama": (11434,),
    "lm_studio": (1234,),
    "llama_cpp": (8080,),
    "basalt": (8080, 8081),
    "strata": (8080, 8081),
    # T94 (§44): Colibri - the VRAM+RAM+NVMe MoE offload engine's
    # OpenAI-compatible loopback endpoint.
    "colibri": (8000,),
}
DISCOVERY_IGNORE_NAMES = ("CMakePresets.json",)
DISCOVERY_IGNORE_SUFFIXES = (".cdx.json",)

ENGINE_PRESETS = {
    "single_model_quickstart": {
        "roles_mode": "auto",
        "single_model_mode": True,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions",
                         "model": "local-model"},
        "backend": {"managed_by_harness": False},
    },
    "ollama": {
        "roles_mode": "auto",
        "single_model_mode": True,
        "single_model": {"url": "http://127.0.0.1:11434/v1/chat/completions",
                         "model": "local-model"},
        "backend": {"managed_by_harness": False},
    },
    "lm_studio": {
        "roles_mode": "auto",
        "single_model_mode": True,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions",
                         "model": "lmstudio-model"},
        "backend": {"managed_by_harness": False},
    },
    "llama_cpp": {
        "roles_mode": "auto",
        "single_model_mode": True,
        "single_model": {"url": "http://127.0.0.1:8080/v1/chat/completions",
                         "model": "llama-cpp-local"},
        "backend": {"managed_by_harness": False},
    },
    "basalt_dual": {
        "roles_mode": "manual",
        "single_model_mode": False,
        "backend": {"managed_by_harness": True},
    },
    "strata_rocm": {
        "roles_mode": "manual",
        "single_model_mode": False,
        "backend": {"managed_by_harness": False},
        "roles": {
            "implementer": {"managed_by_harness": False,
                            "url": "http://127.0.0.1:8081/v1/chat/completions",
                            "model": "strata-local"},
            "planner_and_triage": {"managed_by_harness": False,
                                   "url": "http://127.0.0.1:8080/v1/chat/completions",
                                   "model": "strata-local"},
            "deep_audit": {"managed_by_harness": False,
                           "url": "http://127.0.0.1:8081/v1/chat/completions",
                           "model": "strata-local"},
        },
    },
    # T94 (§44): Colibri - every role plus the studio_guide sidekick
    # rides the single loopback MoE endpoint; COLI_PARK=1 parks idle
    # weights to NVMe between calls (operator-side env, documented in
    # ARCHITECTURE.md §44 / HARNESS_ARCHITECTURE.md §53).
    "colibri": {
        "roles_mode": "manual",
        "single_model_mode": False,
        "backend": {"managed_by_harness": False},
        "roles": {
            "implementer": {"managed_by_harness": False,
                            "url": "http://127.0.0.1:8000/v1/chat/completions",
                            "model": "colibri-local"},
            "planner_and_triage": {"managed_by_harness": False,
                                   "url": "http://127.0.0.1:8000/v1/chat/completions",
                                   "model": "colibri-local"},
            "deep_audit": {"managed_by_harness": False,
                           "url": "http://127.0.0.1:8000/v1/chat/completions",
                           "model": "colibri-local"},
            "visual_qa": {"managed_by_harness": False,
                          "url": "http://127.0.0.1:8000/v1/chat/completions",
                          "model": "colibri-local"},
            "studio_guide": {"managed_by_harness": False,
                             "url": "http://127.0.0.1:8000/v1/chat/completions",
                             "model": "colibri-local",
                             "context_window": 32768,
                             "temperature": 0.2},
        },
        "runtime": {"chat_timeout_sec": 1800},
    },
}


def _default_probe(url, timeout=2):
    """Bounded loopback GET for engine discovery; any failure -> None."""
    try:
        request = urllib.request.Request(url,
                                         headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
        return json.loads(raw)
    except Exception:
        return None


def _endpoint_model_ids(payload):
    """OpenAI ``data`` + Ollama ``models`` response shapes -> model id list."""
    ids = []
    for key, item_key in (("data", "id"), ("models", "name")):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if (isinstance(item, dict) and isinstance(item.get(item_key), str)
                    and item.get(item_key)):
                ids.append(item[item_key])
            elif isinstance(item, str) and item:
                ids.append(item)
    return ids


def _scan_model_dir(directory):
    """One discovery dir -> extracted model dicts (malformed files skipped)."""
    found = []
    for path in sorted(directory.glob("*.json")):
        if (path.name in DISCOVERY_IGNORE_NAMES
                or path.name.endswith(DISCOVERY_IGNORE_SUFFIXES)):
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict):
            model_id = next((str(raw[key]) for key in ("model_id", "id", "name")
                             if isinstance(raw.get(key), str) and raw.get(key)),
                            None)
            if model_id:
                found.append({
                    "model_id": model_id,
                    "engine": (raw.get("engine")
                               if isinstance(raw.get("engine"), str)
                               and raw.get("engine") else None),
                    "context_window": next(
                        (raw[key] for key in ("context_window", "context_length",
                                              "n_ctx")
                         if isinstance(raw.get(key), int)
                         and not isinstance(raw.get(key), bool)
                         and raw.get(key, 0) > 0), None),
                    "supports_vision": next(
                        (raw[key] for key in ("supports_vision", "vision")
                         if isinstance(raw.get(key), bool)), None),
                    "source": "dir:%s" % path,
                })
    return found


def discover_local_models(search_dirs=None, probe=None):
    """T68 (§18): data-only local engine discovery - directory scan plus
    endpoint probes through the injectable seam. Never raises."""
    dirs = DISCOVERY_SEARCH_DIRS if search_dirs is None else tuple(search_dirs)
    probe_fn = probe if callable(probe) else _default_probe
    models = []
    for entry in dirs:
        directory = Path(os.path.expanduser(str(entry)))
        if not directory.is_dir():
            continue
        models.extend(_scan_model_dir(directory))
    for engine, ports in DISCOVERY_ENDPOINTS.items():
        for port in ports:
            url = "http://127.0.0.1:%d/v1/models" % port
            try:
                payload = probe_fn(url)
            except Exception:
                payload = None
            if not isinstance(payload, dict):
                continue
            for model_id in _endpoint_model_ids(payload):
                models.append({"model_id": model_id, "engine": engine,
                               "context_window": None, "supports_vision": None,
                               "source": "endpoint:%s:%d" % (engine, port)})
    return models


def apply_engine_preset(preset, cfg=None):
    """Deep-merge a named 1-click engine preset over cfg (default: the seed).

    Unknown preset -> ValueError. The input cfg is never mutated (§18).
    """
    if preset not in ENGINE_PRESETS:
        raise ValueError("unknown engine preset: %r" % (preset,))
    base = copy.deepcopy(cfg) if cfg is not None else copy.deepcopy(DEFAULT_CONFIG)
    return _deep_merge(base, copy.deepcopy(ENGINE_PRESETS[preset]))


def compute_ticket_test_cap(implementer_ctx):
    """T68 (§18): dynamic per-ticket test cap from the implementer context
    window (tokens): <=32768 -> (3, 5); <=65536 -> (5, 8); above -> (8, 12);
    missing/garbage -> the conservative (3, 5). Pure, never raises."""
    try:
        ctx = int(implementer_ctx)
    except (TypeError, ValueError):
        return (3, 5)
    if ctx <= 32768:
        return (3, 5)
    if ctx <= 65536:
        return (5, 8)
    return (8, 12)


# ---------------------------------------------------------------------------
# T70 (ARCHITECTURE §20): studio_guide sidekick - the optional lightweight
# chat endpoint for Studio chat. An optional key ONLY: DEFAULT_CONFIG["roles"]
# stays the frozen four-role set (REQUIRED_ROLES).
# ---------------------------------------------------------------------------

STUDIO_GUIDE_ROLE = "studio_guide"
STUDIO_GUIDE_MAX_CONTEXT = 32768
STUDIO_GUIDE = {"managed_by_harness": False, "temperature": 0.2,
                "reasoning_effort": "low"}


def _guide_from_role(role_name, role):
    """T70: one configured role as a guide candidate when it declares a
    small context window (the 2-4 GB class); None otherwise (never raises).
    """
    if not isinstance(role, dict):
        return None
    window = role.get("context_window")
    if not (_is_int(window) and 0 < window <= STUDIO_GUIDE_MAX_CONTEXT):
        return None
    model = role.get("model")
    if not (isinstance(model, str) and model):
        return None
    url = role.get("url")
    if not (isinstance(url, str) and url):
        managed = role.get("managed")
        port = managed.get("port") if isinstance(managed, dict) else None
        if not (_is_int(port) and port > 0):
            return None
        url = "http://127.0.0.1:%d/v1/chat/completions" % port
    return {"url": url, "model": model, "source": "role:%s" % role_name}


def resolve_studio_guide(cfg, models=None):
    """T70 (§20): the studio_guide sidekick endpoint for lightweight
    Studio chat.

    Only in roles_mode "auto": a small model - a configured role with a
    positive-int context_window <= STUDIO_GUIDE_MAX_CONTEXT (the 2-4 GB
    class, role url or managed.port -> loopback URL), else a discovered
    endpoint-sourced model of the same class (port parsed from
    "endpoint:<engine>:<port>") - resolves to a guide role dict (url/model
    plus the frozen STUDIO_GUIDE template). Idle/missing discovery, the
    manual mode or garbage input return None so the caller falls back to
    planner_and_triage. The guide is an optional key only - the seed keeps
    the frozen four-role set. Never raises.
    """
    if not isinstance(cfg, dict) or cfg.get("roles_mode") != "auto":
        return None
    roles = cfg.get("roles")
    if isinstance(roles, dict):
        for role_name in sorted(roles):
            guide = _guide_from_role(role_name, roles.get(role_name))
            if guide is not None:
                return dict(STUDIO_GUIDE, **guide)
    discovered = models
    if not isinstance(discovered, list):
        try:
            discovered = discover_local_models()
        except Exception:
            discovered = []
    for model in discovered:
        if not isinstance(model, dict):
            continue
        source = model.get("source")
        if not (isinstance(source, str) and source.startswith("endpoint:")):
            continue
        window = model.get("context_window")
        if not (_is_int(window) and 0 < window <= STUDIO_GUIDE_MAX_CONTEXT):
            continue
        model_id = model.get("model_id")
        if not (isinstance(model_id, str) and model_id):
            continue
        parts = source.split(":")
        port = parts[-1] if len(parts) >= 3 else None
        if not (isinstance(port, str) and port.isdigit()):
            continue
        engine = (model.get("engine")
                  if isinstance(model.get("engine"), str)
                  and model.get("engine") else parts[1])
        return dict(STUDIO_GUIDE,
                    url="http://127.0.0.1:%s/v1/chat/completions" % port,
                    model=model_id, engine=engine, source=source)
    return None
