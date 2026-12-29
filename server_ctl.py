# SPDX-License-Identifier: Apache-2.0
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
from contextlib import contextmanager
from pathlib import Path

import config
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


# ---------------------------------------------------------------------------
# T84 (§34): mid-stream GPU thermal throttling - SIGSTOP/SIGCONT watchdog
# around in-flight model requests. Deliberately NOT @_serialized: the
# watchdog must never block (or be blocked by) the lifecycle lock while a
# generation request is in flight.
# ---------------------------------------------------------------------------

def _default_midstream_pid():
    """The live model-server pid - which doubles as the process-group id
    because ensure_server starts it with start_new_session=True; None
    when no server is resident."""
    proc = ACTIVE_PROC
    if proc is None:
        return None
    try:
        if proc.poll() is not None:
            return None
    except Exception:
        return None
    return proc.pid


def _default_midstream_temp(cfg):
    """One GPU temperature sample via the configured poll_command;
    never raises (None = no reading)."""
    th = cfg.get("thermal") if isinstance(cfg, dict) else None
    cmd = (th or {}).get("poll_command") or ["nvidia-smi"]
    try:
        out = subprocess.check_output(cmd, text=True, timeout=5).strip()
        return int(out.splitlines()[0])
    except Exception:
        return None


def _default_midstream_signal(sig, pid=None, pgid=None):
    """Freeze/thaw a process group (the model server's pid doubles as
    its pgid under start_new_session=True)."""
    os.killpg(pgid if pgid is not None else pid, sig)


@contextmanager
def midstream_thermal_watch(cfg, root=None, *, pid_getter=None,
                            temp_getter=None, signal_fn=None,
                            sleep_fn=None):
    """T84 (§34): SIGSTOP/SIGCONT mid-stream throttle watchdog.

    Wraps one in-flight model request: a daemon poll thread samples the
    GPU every ``thermal.thermal_poll_sec`` seconds and freezes the model
    server's process group (SIGSTOP) at ``>= thermal.midstream_pause_c``,
    thawing it (SIGCONT) at ``<= thermal.midstream_resume_c`` - the
    hysteresis band keeps the watchdog from chattering. ``__exit__``
    always resumes a paused group, so a crash can never leave the server
    frozen mid-request. Every seam (pid/temp/signal/sleep) is injectable,
    so unit tests run with zero real signals and zero real sleeps;
    disabled config, a missing live process, platforms without SIGSTOP,
    bad thresholds and probe/signal/overlay failures all degrade to a
    silent no-op. The watchdog never raises and never blocks the body.
    """
    th = cfg.get("thermal") if isinstance(cfg, dict) else None
    if (not isinstance(th, dict)
            or not th.get("enabled", False)
            or not th.get("midstream_enabled", False)):
        yield
        return
    sigstop = getattr(signal, "SIGSTOP", None)
    sigcont = getattr(signal, "SIGCONT", None)
    if sigstop is None or sigcont is None:
        yield
        return
    try:
        pause_c = float(th["midstream_pause_c"])
        resume_c = float(th["midstream_resume_c"])
        poll_sec = float(th.get("thermal_poll_sec", 1.5))
    except (TypeError, ValueError, KeyError):
        yield
        return
    pid_getter = pid_getter or _default_midstream_pid
    temp_getter = temp_getter or _default_midstream_temp
    signal_fn = signal_fn or _default_midstream_signal
    sleep_fn = sleep_fn or _sleep
    pid = pid_getter()
    if pid is None:
        yield
        return

    stop = threading.Event()
    paused = [False]
    pid_box = [pid]

    def _write_overlay(temp, paused_flag):
        try:
            config.write_runtime_overlay(
                Path(root) / config.RUNTIME_FILE,
                {"thermal_paused": paused_flag, "gpu_temp_c": temp,
                 "thermal_resume_c": int(resume_c)})
        except Exception:
            pass  # best effort: the Monitor badge is advisory only

    def _act(temp):
        if not paused[0] and temp >= pause_c:
            try:
                signal_fn(sigstop, pgid=pid_box[0])
            except Exception:
                return
            paused[0] = True
            print(f"[thermal] midstream: GPU at {temp}C reached the "
                  f"{pause_c:g}C pause threshold; model server paused.")
            _write_overlay(temp, True)
        elif paused[0] and temp <= resume_c:
            try:
                signal_fn(sigcont, pgid=pid_box[0])
            except Exception:
                return
            paused[0] = False
            print(f"[thermal] midstream: GPU at {temp}C cooled to the "
                  f"{resume_c:g}C resume threshold; model server resumed.")
            _write_overlay(temp, False)

    def _poll():
        while not stop.is_set():
            try:
                temp = temp_getter(cfg)
            except Exception:
                temp = None
            if temp is not None:
                _act(temp)
            sleep_fn(poll_sec)

    thread = threading.Thread(target=_poll, daemon=True,
                              name="midstream-thermal")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        if paused[0]:
            try:
                signal_fn(sigcont, pgid=pid_box[0])
            except Exception:
                pass
        thread.join(timeout=5)
