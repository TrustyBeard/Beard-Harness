"""Two-step TDD suite for T97 (release hardening: Apache-2.0 license
migration, public-repo hygiene gates, and the pre-push security/
concurrency audit fixes M-1..M-5 + L-1..L-6) - red until T97 lands.
Pure stdlib + pytest; no subprocess spawning beyond the frozen echo pin."""
import http.client
import inspect
import json
import re
import threading
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness
import repo_map
import write_guard

ROOT = Path(__file__).resolve().parent.parent

RUNTIME_MODULES = [
    "config.py",
    "boa.py",
    "repo_map.py",
    "server_ctl.py",
    "harness.py",
    "queue_runner.py",
    "dashboard.py",
    "architect_compiler.py",
    "write_guard.py",
    "visual_qa.py",
]

SPDX_LINE = "# SPDX-License-Identifier: Apache-2.0"


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def _gitignore_lines():
    return [line.strip() for line in _read(".gitignore").splitlines()
            if line.strip()]


@pytest.fixture()
def probe(tmp_path):
    """A loopback-only dashboard server on an ephemeral port (T75 §25)."""
    server = dashboard.create_server("127.0.0.1", 0, cfg={},
                                     root=str(tmp_path))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def _post(port, path, payload):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        body = json.dumps(payload).encode("utf-8")
        conn.request("POST", path, body=body,
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


# --- Section A: Apache-2.0 license, NOTICE, SPDX headers ---------------------


def test_license_is_apache_2():
    text = _read("LICENSE")
    assert "Apache License" in text
    assert "Version 2.0, January 2004" in text
    assert "Marcus Eley" in text
    assert "TrustyBeard" in text
    # The MIT-era markers are gone with the deliberate T97 migration.
    assert "MIT License" not in text
    assert "Permission is hereby granted" not in text


def test_notice_file_present():
    text = _read("NOTICE")
    assert "beard-harness" in text
    assert "Copyright 2026 Marcus Eley (TrustyBeard)" in text
    assert "Apache License" in text


def test_spdx_headers_on_every_runtime_module():
    for name in RUNTIME_MODULES:
        head = "\n".join(_read(name).splitlines()[:3])
        assert SPDX_LINE in head, f"missing SPDX header: {name}"


def test_release_suite_mit_pin_flipped():
    src = _read("tests/test_release.py")
    assert "def test_license_is_mit" not in src
    assert "def test_license_is_apache_2" in src


# --- Section B: README pre-alpha callout, license section, platform note ------


def test_readme_prealpha_callout():
    text = _read("README.md")
    assert "Pre-Alpha" in text
    assert "WIP" in text


def test_readme_license_section():
    text = _read("README.md")
    assert "## License" in text
    assert "Apache License, Version 2.0" in text
    assert "NOTICE" in text
    assert "Marcus Eley" in text


def test_readme_posix_platform_note():
    text = _read("README.md")
    assert "POSIX" in text
    assert "Linux/macOS" in text


def test_readme_pinned_content_survives():
    text = _read("README.md")
    for literal in ("python3 -m venv .venv", "harness_config.json",
                    "queue_runner", "projects_queue.json",
                    "http://127.0.0.1:8090", "Pop!_OS", "RTX 5070 Ti"):
        assert literal in text, literal
    for section in ("## Quickstart", "## Hardware Notes",
                    "## VRAM-Batched Swap Architecture",
                    "## Contact and Availability"):
        assert section in text, section


# --- Section C: public-repo hygiene gates ------------------------------------


def test_gitignore_covers_env_clinerules_and_config_lock():
    lines = _gitignore_lines()
    for entry in (".env", ".env.*", ".clinerules",
                  "harness_config.json.lock"):
        assert entry in lines, entry


def test_gitignore_runtime_entries_intact():
    lines = _gitignore_lines()
    for entry in ("harness_config.json", ".harness_state.json",
                  ".harness_attempts/", "projects_queue.json", "*.log",
                  ".venv/", "*.tmp"):
        assert entry in lines, entry


def test_repo_hygiene_scan_clean():
    assert write_guard.check_repo_hygiene() == []


def test_tracked_json_files_have_no_machine_facts():
    names = ["tasks.json", "tasks_archive.json",
             "harness_config.example.json", "projects_queue.example.json"]
    paths = [ROOT / n for n in names]
    paths += sorted((ROOT / "examples").glob("*.json"))
    offenders = []
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8",
                                   errors="replace").splitlines():
            lowered = line.lower()
            if any(k in lowered for k in write_guard.HYGIENE_PROMPT_KEYWORDS):
                continue
            for regex in (write_guard.HYGIENE_HOME_RE,
                          write_guard.HYGIENE_USERS_RE,
                          write_guard.HYGIENE_WINDOWS_RE):
                for match in regex.finditer(line):
                    if match.group(1).lower() not in \
                            write_guard.HYGIENE_GENERIC_NAMES:
                        offenders.append((path.name, match.group(0)))
    assert not offenders, offenders


# --- Section D (M-1): atomic + locked harness_config.json rewrite -------------


def test_apply_preset_route_drops_bare_write_text():
    src = _read("dashboard.py")
    assert "cfg_path.write_text" not in src


def test_config_exposes_locked_atomic_json_seam(tmp_path):
    assert hasattr(config, "write_config_json")
    target = tmp_path / "harness_config.json"
    config.write_config_json(target, {"roles_mode": "auto"})
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data == {"roles_mode": "auto"}
    source = inspect.getsource(config.write_config_json)
    assert "_overlay_write_lock" in source


def test_apply_preset_route_writes_valid_config(probe):
    status, raw = _post(probe, "/api/models/apply-preset",
                        {"preset": "colibri"})
    assert status == 200
    body = json.loads(raw.decode("utf-8"))
    assert body.get("ok") is True


# --- Section E (M-5): tokenized gate on the compiler run seam ----------------


def test_validate_run_cmd_exists():
    assert hasattr(ac, "validate_run_cmd")
    assert ac.validate_run_cmd(["git", "status"]) is None
    assert ac.validate_run_cmd("echo hello") is None
    assert ac.validate_run_cmd("") is not None
    assert ac.validate_run_cmd("ls; rm -rf /tmp/x") is not None
    assert ac.validate_run_cmd("cat a | grep b") is not None


def test_default_run_cmd_rejects_metacharacter_string(tmp_path, monkeypatch):
    seen = []

    class FakeProc:
        returncode = 0
        stdout = "should never run"
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return FakeProc()

    monkeypatch.setattr(ac.subprocess, "run", fake_run)
    rc, out = ac.default_run_cmd("echo hi; rm -rf /tmp/x", str(tmp_path))
    assert rc == 125
    assert "rejected" in out
    assert seen == []


def test_default_run_cmd_accepts_quoted_argv_list(tmp_path, monkeypatch):
    seen = {}

    class FakeProc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(ac.subprocess, "run", fake_run)
    rc, out = ac.default_run_cmd(["git", "commit", "-m", "msg; with; semis"],
                                 str(tmp_path))
    assert rc == 0
    assert "msg; with; semis" in seen["cmd"]


def test_default_run_cmd_plain_string_still_runs(tmp_path):
    rc, out = ac.default_run_cmd("echo hello", str(tmp_path))
    assert rc == 0
    assert "hello" in out


# --- Section F (L-1..L-6): bounded audit fixes -------------------------------


def test_safe_error_text_masks_machine_paths():
    assert dashboard._safe_error_text(
        "io error under /ho" + "me/mario/x") == "io error under [redacted]/x"


def test_safe_error_text_masks_secret_tokens():
    token = "sk-" + "a1b2c3d4e5f6g7h8i9j0"   # synthetic fixture token
    out = dashboard._safe_error_text("auth failed for " + token)
    assert token not in out
    assert "sk-a1***" in out


def test_safe_error_text_plain_passthrough():
    assert dashboard._safe_error_text("boom") == "boom"
    assert dashboard._safe_error_text(None) == ""


def test_state_500_body_masks_machine_paths(probe, monkeypatch):
    def raiser(*args, **kwargs):
        raise RuntimeError("/ho" + "me/mario leaked")

    monkeypatch.setattr(dashboard, "build_state", raiser)
    status, raw = _get(probe, "/api/state")
    assert status == 500
    error = json.loads(raw.decode("utf-8")).get("error", "")
    assert "/ho" + "me/mario" not in error
    assert "[redacted]" in error


def test_route_exception_returns_json_500(probe, monkeypatch):
    seen_cfg = []

    def raiser(payload=None, cfg=None):
        # AR-004: the route propagates the server-owned configuration.
        seen_cfg.append(cfg)
        raise RuntimeError("kaboom")

    monkeypatch.setattr(dashboard, "visual_qa_start", raiser)
    status, raw = _post(probe, "/api/visual-qa/run", {})
    assert status == 500
    assert "kaboom" in json.loads(raw.decode("utf-8")).get("error", "")
    assert isinstance(seen_cfg[0], dict) and seen_cfg[0]


def test_handler_suppresses_python_version(probe):
    conn = http.client.HTTPConnection("127.0.0.1", probe, timeout=10)
    try:
        conn.request("GET", "/api/state")
        resp = conn.getresponse()
        server = resp.headers.get("Server", "")
        resp.read()
    finally:
        conn.close()
    assert "Python" not in server
    assert "beard-harness" in server
    assert dashboard.DashboardHandler.sys_version == ""


def test_atexit_registration_is_bounded(monkeypatch):
    calls = []

    class FakeAtexit:
        @staticmethod
        def register(fn, *args):
            calls.append((fn, args))

    monkeypatch.setattr(dashboard, "atexit", FakeAtexit)
    monkeypatch.setattr(dashboard, "_ATEXIT_ARMED", False)
    monkeypatch.setattr(dashboard, "_ATEXIT_MODULE", None)
    assert dashboard._register_atexit_cleanup({"a": 1}) is True
    assert dashboard._register_atexit_cleanup({"b": 2}) is False
    assert len(calls) == 1
    assert calls[0][0] is dashboard._atexit_cleanup
    assert calls[0][1] == ({"a": 1},)


def test_run_cmd_timeout_survives_pid_race(monkeypatch, tmp_path):
    class FakeProc:
        pid = 4242

        def communicate(self, timeout=None):
            if timeout is not None:
                raise harness.subprocess.TimeoutExpired("cmd", timeout)
            return ("", "")

    monkeypatch.setattr(harness.subprocess, "Popen",
                        lambda *a, **k: FakeProc())

    def _no_such_pid(_pid):
        raise ProcessLookupError("pid gone")

    monkeypatch.setattr(harness.os, "getpgid", _no_such_pid)
    rc, out = harness.run_cmd(["true"], cwd=str(tmp_path), timeout=1)
    assert rc == 124
    assert "timed out" in out.lower()


def test_repo_map_cache_writer_uses_unique_tmp():
    src = _read("repo_map.py")
    assert 'cache_path + ".tmp"' not in src
    assert "mkstemp" in src


def test_repo_map_cache_write_roundtrip(tmp_path):
    cache = tmp_path / "graph.json"
    assert repo_map._save_graph_cache(cache, {"version": 1}) is True
    data = json.loads(cache.read_text(encoding="utf-8"))
    assert data == {"version": 1}
    assert not list(tmp_path.glob("*.tmp"))


# --- Section G: docs, manifest & CHANGELOG gates ------------------------------


def test_docs_cover_release_readiness():
    arch = _read("ARCHITECTURE.md")
    harness_arch = _read("HARNESS_ARCHITECTURE.md")
    assert re.search(r"^## 47\. T97", arch, re.MULTILINE), "section 47"
    assert re.search(r"^## 56\. T97", harness_arch, re.MULTILINE), "section 56"


def test_changelog_has_t97_entry():
    text = _read("CHANGELOG.md")
    assert re.search(r"^- T97 — ", text, re.MULTILINE)


def test_manifest_t97_entry_present():
    data = json.loads(_read("tasks.json"))
    ids = [t["id"] for t in data["tickets"]]
    assert "T97" in ids
    t97 = data["tickets"][ids.index("T97")]
    assert t97["title"].strip()
    assert config.validate_manifest(data) == []