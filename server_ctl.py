#!/usr/bin/env python3
import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

BASALT_DIR = Path.home() / "ai" / "basalt"
BASALT_BIN = BASALT_DIR / "bin" / "basalt"
HOST = "127.0.0.1"

CONFIG_MAP = {
    "glimmer_32k": (8081, BASALT_DIR / "glimmer_32k.json"),
    "glimmer_128k": (8081, BASALT_DIR / "glimmer_128k.json"),
    "qwen4": (8080, BASALT_DIR / "qwen4_128k.json"),
}

ACTIVE_PROC: subprocess.Popen | None = None
ACTIVE_ROLE: str | None = None
TICKETS_SINCE_RESTART: int = 0
MAX_TICKETS_PER_SESSION: int = 12

def stop_active_server() -> None:
    global ACTIVE_PROC, ACTIVE_ROLE, TICKETS_SINCE_RESTART
    if ACTIVE_PROC and ACTIVE_PROC.poll() is None:
        os.killpg(os.getpgid(ACTIVE_PROC.pid), signal.SIGTERM)
        try:
            ACTIVE_PROC.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(ACTIVE_PROC.pid), signal.SIGKILL)
    ACTIVE_PROC = None
    ACTIVE_ROLE = None
    TICKETS_SINCE_RESTART = 0
    time.sleep(2)

def wait_for_health(port: int, timeout_sec: int = 180) -> None:
    url = f"http://{HOST}:{port}/v1/models"
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if ACTIVE_PROC is not None and ACTIVE_PROC.poll() is not None:
            raise RuntimeError(f"Basalt server exited prematurely with code {ACTIVE_PROC.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    if payload.get("data"):
                        return
        except Exception:
            pass
        time.sleep(1.5)
    raise TimeoutError(f"Basalt server on port {port} failed health check within {timeout_sec}s")

def ensure_server(role: str, force_restart: bool = False) -> None:
    global ACTIVE_PROC, ACTIVE_ROLE, TICKETS_SINCE_RESTART
    if role not in CONFIG_MAP:
        raise ValueError(f"Unknown server role: {role}")

    if (
        not force_restart
        and ACTIVE_ROLE == role
        and ACTIVE_PROC is not None
        and ACTIVE_PROC.poll() is None
        and TICKETS_SINCE_RESTART < MAX_TICKETS_PER_SESSION
    ):
        return

    stop_active_server()
    port, cfg_path = CONFIG_MAP[role]
    cmd = [str(BASALT_BIN), "serve", "--config", str(cfg_path)]
    ACTIVE_PROC = subprocess.Popen(cmd, cwd=BASALT_DIR, start_new_session=True)
    ACTIVE_ROLE = role
    wait_for_health(port)

def note_ticket_completed() -> None:
    global TICKETS_SINCE_RESTART
    TICKETS_SINCE_RESTART += 1
