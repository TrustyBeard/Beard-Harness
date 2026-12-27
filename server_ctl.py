#!/usr/bin/env python3
"""server_ctl.py - config-driven model-server lifecycle manager (ticket T2).

ARCHITECTURE.md §1-§2, invariant §6.7 (at most one resident server). No
hardcoded binaries/ports/paths; when single_model_mode or the role/backend
managed_by_harness is false, ensure_server/stop_active_server are no-ops.
Frozen API (tasks.json T2): ensure_server, stop_active_server,
note_ticket_completed, role_url. Module-level ACTIVE_PROC/ACTIVE_ROLE/
TICKETS_SINCE_RESTART globals support test injection + session recycling;
_sleep indirection keeps unit tests from ever really waiting.
"""
import functools
import json
import os
import signal
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from config import get_role

ACTIVE_PROC: subprocess.Popen | None = None
ACTIVE_ROLE: str | None = None
TICKETS_SINCE_RESTART: int = 0

SETTLE_SLEEP_SEC = 2.0
_sleep = time.sleep  # test seam: injected fake never really sleeps

_CTL_LOCK = threading.RLock()   # T75 (§25, M-3); reentrant: ensure_server
                                # calls stop_active_server on the same thread


def _serialized(fn):
    """T75 (§25, M-3): serialize the lifecycle API across ThreadingHTTPServer
    handler threads - one dashboard process, many concurrent caller threads,
    at most one resident model server (invariant §6.7)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _CTL_LOCK:
            return fn(*args, **kwargs)
    return wrapper


def _managed(cfg, role_dict):
    backend = cfg.get("backend", {})
    return bool(backend.get("managed_by_harness", True)) and bool(role_dict.get("managed_by_harness", True))


def role_url(cfg, role):
    """Chat-completions URL for a role (single_model_mode collapses all roles)."""
    if cfg.get("single_model_mode"):
        return cfg["single_model"]["url"]
    r = get_role(cfg, role)
    url = r.get("url")
    if url:
        return url
    managed = r.get("managed") or {}
    if managed.get("port"):
        return f"http://{cfg['backend']['host']}:{managed['port']}/v1/chat/completions"
    raise ValueError(f"role '{role}' has neither url nor managed.port")


def wait_for_health(cfg, role):
    """Poll http://{host}:{port}/v1/models until 200 with non-empty data."""
    role_dict = get_role(cfg, role)
    managed = role_dict.get("managed") or {}
    port = managed.get("port")
    if port is None:
        raise ValueError(f"role '{role}' has no managed.port to health-poll")
    url = f"http://{cfg['backend']['host']}:{port}/v1/models"
    backend = cfg["backend"]
    deadline = time.time() + backend["health_timeout_sec"]
    while time.time() < deadline:
        if ACTIVE_PROC is not None and ACTIVE_PROC.poll() is not None:
            raise RuntimeError(f"model server exited prematurely with code {ACTIVE_PROC.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if payload.get("data"):
                        return
        except Exception:
            pass
        _sleep(backend["health_poll_interval_sec"])
    raise TimeoutError(f"model server on port {port} failed health check within {backend['health_timeout_sec']}s")


@_serialized
def stop_active_server(cfg):
    """SIGTERM the resident server (SIGKILL after stop_timeout_sec); reset globals.

    True no-op when nothing is resident: no signals, no settle sleep.
    """
    global ACTIVE_PROC, ACTIVE_ROLE, TICKETS_SINCE_RESTART
    if ACTIVE_PROC is None and ACTIVE_ROLE is None:
        return
    backend = cfg.get("backend", {}) if isinstance(cfg, dict) else {}
    stop_timeout = backend.get("stop_timeout_sec", 15)
    if ACTIVE_PROC is not None and ACTIVE_PROC.poll() is None:
        try:
            os.killpg(os.getpgid(ACTIVE_PROC.pid), signal.SIGTERM)
        except OSError:
            pass
        try:
            ACTIVE_PROC.wait(timeout=stop_timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(ACTIVE_PROC.pid), signal.SIGKILL)
            except OSError:
                pass
    ACTIVE_PROC = None
    ACTIVE_ROLE = None
    TICKETS_SINCE_RESTART = 0
    _sleep(SETTLE_SLEEP_SEC)


@_serialized
def ensure_server(cfg, role, force_restart=False):
    """Make `role` the single resident server (reuse when healthy, recycle by session)."""
    global ACTIVE_PROC, ACTIVE_ROLE
    role_dict = get_role(cfg, role)
    if cfg.get("single_model_mode") or not _managed(cfg, role_dict):
        return  # endpoint is externally managed: no-op
    backend = cfg["backend"]
    max_tickets = backend.get("max_tickets_per_session", 12)
    if (not force_restart
            and ACTIVE_ROLE == role
            and ACTIVE_PROC is not None
            and ACTIVE_PROC.poll() is None
            and TICKETS_SINCE_RESTART < max_tickets):
        return  # reuse the resident server
    stop_active_server(cfg)
    managed = role_dict.get("managed") or {}
    engine_dir = Path(os.path.expanduser(backend["engine_dir"]))
    engine_config = managed.get("engine_config")
    if not engine_config:
        raise ValueError(f"role '{role}' is managed but has no managed.engine_config")
    cmd = [backend["binary"], *backend["serve_args"], str(engine_dir / engine_config)]
    ACTIVE_PROC = subprocess.Popen(cmd, cwd=str(engine_dir), start_new_session=True)
    ACTIVE_ROLE = role
    wait_for_health(cfg, role)


@_serialized
def note_ticket_completed():
    global TICKETS_SINCE_RESTART
    TICKETS_SINCE_RESTART += 1
