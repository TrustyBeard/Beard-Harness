import http.client
import json
import threading
from types import SimpleNamespace

import pytest

import dashboard


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

def _request(port, method="GET", path="/", body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    data = resp.read().decode("utf-8")
    out_headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, out_headers, data


def _fake_gpu_ok(cmd, timeout=None):
    return SimpleNamespace(returncode=0, stdout="42, 1024, 12288\n", stderr="")


def _fake_gpu_fail(cmd, timeout=None):
    return SimpleNamespace(returncode=1, stdout="", stderr="nvidia-smi missing")


@pytest.fixture
def running_server(tmp_path):
    # AR-004: an injected configuration meets the same authority as a
    # file - dashboard.port must be a real port - so the ephemeral bind
    # comes from the explicit port=0 argument below, not from the cfg.
    cfg = {
        "dashboard": {"host": "127.0.0.1"},
        "state_file": ".harness_state.json",
    }
    (tmp_path / "tasks.json").write_text(json.dumps({
        "project": "demo",
        "tickets": [{
            "id": "T1",
            "title": "First ticket",
            "scope_files": ["demo.py"],
            "verify_cmd": ".venv/bin/python -m pytest tests/test_demo.py -q",
            "high_water_mark": 3,
            "best_passed": 3,
            "notes": "hint: check the boundary case",
            "result": "FAILED tests/test_demo.py::test_x - assert 1 == 2",
        }],
    }))
    (tmp_path / ".harness_state.json").write_text(json.dumps({
        "status": "running",
        "tickets": {"T1": {"status": "blocked", "high_water_mark": 3}},
    }))
    (tmp_path / "MORNING_REPORT.md").write_text(
        "# Morning Report\n\n"
        "- **blocked** ticket needs a hint\n"
        "- second bullet\n\n"
        "```python\nx = 1\n```\n\n"
        "Use `render_markdown` to view.\n"
    )
    server = dashboard.create_server(
        cfg, host="127.0.0.1", port=0, root=tmp_path, gpu_runner=_fake_gpu_ok
    )
    ready = threading.Event()

    def _run():
        ready.set()
        server.serve_forever()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert ready.wait(timeout=5)
    yield server, server.server_address[1], tmp_path
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture
def empty_server(tmp_path):
    # AR-004: dashboard.port inside an injected configuration must be a
    # real port - the ephemeral bind stays in the explicit port=0 below.
    cfg = {"dashboard": {"host": "127.0.0.1"},
           "state_file": ".harness_state.json"}
    server = dashboard.create_server(
        cfg, host="127.0.0.1", port=0, root=tmp_path, gpu_runner=_fake_gpu_fail
    )
    ready = threading.Event()

    def _run():
        ready.set()
        server.serve_forever()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert ready.wait(timeout=5)
    yield server, server.server_address[1], tmp_path
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def test_index_serves_html_and_refresh(running_server):
    _, port, _ = running_server
    status, headers, body = _request(port, "GET", "/")
    assert status == 200
    assert "text/html" in headers["content-type"]
    assert "fetch" in body
    assert "3000" in body
    assert "/api/state" in body
    assert "/api/commits" in body
    assert "/api/report" in body
    assert "<script src" not in body
    assert "<link" not in body
    assert "http://" not in body
    assert "https://" not in body


def test_api_state_returns_config_state_tasks_gpu(running_server):
    _, port, _ = running_server
    status, headers, body = _request(port, "GET", "/api/state")
    assert status == 200
    assert "application/json" in headers["content-type"]
    data = json.loads(body)
    assert data["config"]["dashboard"]["host"] == "127.0.0.1"
    assert data["state"]["status"] == "running"
    assert data["gpu"]["available"] is True
    assert data["gpu"]["temperature_c"] == 42
    assert data["gpu"]["memory_used_mb"] == 1024
    assert data["gpu"]["memory_total_mb"] == 12288
    assert len(data["tasks"]) == 1
    ticket = data["tasks"][0]
    assert ticket["id"] == "T1"
    assert ticket["title"] == "First ticket"
    assert ticket["status"] == "blocked"
    assert ticket["high_water_mark"] == 3
    assert ticket["best_passed"] == 3
    assert ticket["expandable"] is True
    assert "hint" in ticket["notes"]
    assert "FAILED" in ticket["result"]


def test_api_state_missing_files_graceful(empty_server):
    _, port, _ = empty_server
    status, _, body = _request(port, "GET", "/api/state")
    assert status == 200
    data = json.loads(body)
    assert data["state"] == {}
    assert data["tasks"] == []
    assert data["gpu"]["available"] is False
    assert data["gpu"]["status"] == "unavailable"
    assert data["gpu"]["temperature_c"] is None


def test_api_commits_n_and_default(monkeypatch, running_server):
    def fake_run(cmd, capture_output=True, text=True, timeout=None, cwd=None, **kw):
        n = 20
        for arg in cmd:
            if arg.startswith("-n="):
                n = int(arg.split("=", 1)[1])
        lines = [
            "hash%d\x1fshort%d\x1fSubject %d\x1f2026-01-01 00:00:00 +0000\x1fAuthor"
            % (i, i, i)
            for i in range(min(n, 2))
        ]
        return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")

    monkeypatch.setattr(dashboard.subprocess, "run", fake_run)
    _, port, _ = running_server
    status, _, body = _request(port, "GET", "/api/commits?n=2")
    assert status == 200
    data = json.loads(body)
    assert data["n"] == 2
    assert data["count"] == 2
    assert data["commits"][0]["hash"] == "hash0"
    assert data["commits"][0]["short_hash"] == "short0"
    assert data["commits"][0]["subject"] == "Subject 0"
    status, _, body = _request(port, "GET", "/api/commits")
    assert status == 200
    assert json.loads(body)["n"] == 20


def test_api_commits_bounds(running_server):
    _, port, _ = running_server
    for bad in ("n=0", "n=101", "n=abc", "n=-1"):
        status, _, body = _request(port, "GET", "/api/commits?" + bad)
        assert status == 400, bad
        assert "error" in json.loads(body)


def test_api_report_renders_markdown(running_server):
    _, port, _ = running_server
    status, headers, body = _request(port, "GET", "/api/report")
    assert status == 200
    assert "text/html" in headers["content-type"]
    assert "<h1>Morning Report</h1>" in body
    assert "<li>" in body
    assert "<strong>blocked</strong>" in body
    assert "<pre><code>" in body
    assert "<code>render_markdown</code>" in body


def test_api_report_missing_404_json(empty_server):
    _, port, _ = empty_server
    status, headers, body = _request(port, "GET", "/api/report")
    assert status == 404
    assert "application/json" in headers["content-type"]
    assert "error" in json.loads(body)


def test_unknown_path_404_json(running_server):
    _, port, _ = running_server
    for path in ("/nope", "/api/unknown", "/api/state/extra"):
        status, _, body = _request(port, "GET", path)
        assert status == 404, path
        assert "error" in json.loads(body)


def test_non_get_api_405_json(running_server):
    _, port, _ = running_server
    for method, path in (("POST", "/api/state"), ("PUT", "/api/commits"),
                         ("DELETE", "/api/report"), ("POST", "/")):
        status, _, body = _request(port, method, path, body="{}")
        assert status == 405, (method, path)
        data = json.loads(body)
        assert data["error"] == "method not allowed"
        assert data["method"] == method


# ---------------------------------------------------------------------------
# Markdown renderer unit tests
# ---------------------------------------------------------------------------

def test_render_markdown_headings_and_bullets():
    out = dashboard.render_markdown("# Title\n\n## Sub\n\n- one\n- two\n\n1. first\n2. second\n")
    assert "<h1>Title</h1>" in out
    assert "<h2>Sub</h2>" in out
    assert "<li>one</li>" in out
    assert "<li>first</li>" in out
    assert "<ul>" in out and "<ol>" in out


def test_render_markdown_bold_inline_code_and_fence():
    out = dashboard.render_markdown("**bold** and `code`\n\n```python\nx = 1\n```\n")
    assert "<strong>bold</strong>" in out
    assert "<code>code</code>" in out
    assert "<pre><code>x = 1</code></pre>" in out


def test_render_markdown_escapes_html():
    out = dashboard.render_markdown("# <script>alert(1)</script>\n")
    assert "&lt;script&gt;" in out
    assert "<script>" not in out


def test_render_markdown_empty():
    assert dashboard.render_markdown("") == ""
    assert dashboard.render_markdown(None) == ""


# ---------------------------------------------------------------------------
# GPU / commits / state helpers
# ---------------------------------------------------------------------------

def test_get_gpu_info_success():
    info = dashboard.get_gpu_info(runner=_fake_gpu_ok)
    assert info["available"] is True
    assert info["status"] == "ok"
    assert info["temperature_c"] == 42
    assert info["memory_used_mb"] == 1024


def test_get_gpu_info_failure_is_unavailable():
    info = dashboard.get_gpu_info(runner=_fake_gpu_fail)
    assert info["available"] is False
    assert info["status"] == "unavailable"
    assert info["temperature_c"] is None


def test_get_gpu_info_exception_is_unavailable():
    def boom(cmd, timeout=None):
        raise FileNotFoundError("no nvidia-smi")

    info = dashboard.get_gpu_info(runner=boom)
    assert info["available"] is False
    assert info["status"] == "unavailable"


def test_get_commits_parses_git_log():
    def fake_git(cmd, timeout=None, **kw):
        return SimpleNamespace(
            returncode=0,
            stdout="abc123\x1fabc1234\x1fSubject\x1f2026-01-01 00:00:00 +0000\x1fAuthor\n",
            stderr="",
        )

    commits = dashboard.get_commits(2, runner=fake_git)
    assert len(commits) == 1
    assert commits[0]["hash"] == "abc123"
    assert commits[0]["short_hash"] == "abc1234"
    assert commits[0]["subject"] == "Subject"
    assert commits[0]["author"] == "Author"


def test_get_commits_invalid_n_raises():
    with pytest.raises(ValueError):
        dashboard.get_commits(0)
    with pytest.raises(ValueError):
        dashboard.get_commits(101)


def test_build_state_enriches_tickets(tmp_path):
    (tmp_path / "tasks.json").write_text(json.dumps({
        "tickets": [{"id": "T9", "title": "Nine", "high_water_mark": 5,
                     "notes": "hint here", "result": "FAILED x"}],
    }))
    (tmp_path / ".harness_state.json").write_text(json.dumps({"status": "ok"}))
    cfg = {"dashboard": {"host": "127.0.0.1", "port": 0},
           "state_file": ".harness_state.json"}
    data = dashboard.build_state(cfg, root=tmp_path, gpu_runner=_fake_gpu_ok)
    assert data["tasks"][0]["id"] == "T9"
    assert data["tasks"][0]["high_water_mark"] == 5
    assert data["tasks"][0]["expandable"] is True
    assert data["gpu"]["temperature_c"] == 42


def test_create_server_binds_port_zero(tmp_path):
    # AR-004: the ephemeral bind stays in the explicit port=0 argument;
    # dashboard.port inside an injected configuration must be a real port.
    server = dashboard.create_server(
        {"dashboard": {"host": "127.0.0.1"}},
        host="127.0.0.1", port=0, root=tmp_path,
    )
    try:
        assert server.server_address[0] == "127.0.0.1"
        assert server.server_address[1] != 0
    finally:
        server.server_close()
