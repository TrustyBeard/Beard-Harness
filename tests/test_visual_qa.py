"""Two-step TDD suite for T36/T37 (ARCHITECTURE.md §15.2-§15.3) - committed
red up-front; stays red until visual_qa.py + the dashboard GUI Tester tab land.

Covers the native stdlib browser pilot (CDP WebSocket framing exercised over
a real threaded loopback server, OS screenshot/input tools via an injected
runner), the local-VLM vision evaluation with the automatic text-only
fallback, live state persistence, the CLINE_PROMPT remediation output, the
visual_qa role plumbing, and the dashboard routes + GUI Tester panel.
Loopback only; no real sleeps; no third-party browser libraries anywhere.
"""
import base64
import copy
import io
import json
import os
import re
import sys
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard
import visual_qa

ROOT = Path(visual_qa.__file__).resolve().parent


def _loopback_server(handler):
    """Bind a 127.0.0.1:0 socket; a daemon thread runs handler(client)."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def run():
        try:
            client, _addr = server.accept()
        except OSError:
            return
        try:
            handler(client)
        finally:
            try:
                client.close()
            except OSError:
                pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return server, server.getsockname()[1], thread


# ---------------------------------------------------------------------------
# module contract
# ---------------------------------------------------------------------------

def test_state_and_report_filenames():
    assert visual_qa.VISUAL_QA_STATE_FILE == ".harness_visual_qa.json"
    assert visual_qa.VISUAL_QA_REPORT_FILE == "VISUAL_QA_REPORT.md"


def test_walkthrough_covers_every_tab_and_feature():
    labels = " ".join(step["label"].lower()
                      for step in visual_qa.WALKTHROUGH_STEPS)
    for needle in ("monitor", "finished builds", "morning report",
                   "your tasks", "project queue", "advanced",
                   "architect studio", "project rules", "build"):
        assert needle in labels, needle
    for step in visual_qa.WALKTHROUGH_STEPS:
        assert step["selector"]
        assert isinstance(step["x"], int) and isinstance(step["y"], int)


def test_read_state_defaults_and_roundtrip(tmp_path):
    state = visual_qa.read_state(tmp_path)
    assert state["running"] is False
    assert state["total"] == len(visual_qa.WALKTHROUGH_STEPS)
    state["caption"] = "Step 1/9: Clicking 'Monitor KPIs'..."
    visual_qa.write_state(state, tmp_path)
    back = visual_qa.read_state(tmp_path)
    assert back["caption"] == state["caption"]
    leftovers = list(tmp_path.glob(visual_qa.VISUAL_QA_STATE_FILE + ".tmp*"))
    assert not leftovers


# ---------------------------------------------------------------------------
# stdlib WebSocket framing + CDP transport
# ---------------------------------------------------------------------------

def test_encode_ws_frame_is_a_masked_client_text_frame():
    frame = visual_qa.encode_ws_frame("ping")
    assert frame[0] == 0x81
    assert frame[1] & 0x80, "client frames must be masked"
    assert frame[1] & 0x7F == 4
    mask = frame[2:6]
    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(frame[6:]))
    assert payload == b"ping"
    unmasked = visual_qa.encode_ws_frame("ping", mask=False)
    assert not unmasked[1] & 0x80
    assert unmasked[2:] == b"ping"


def test_decode_ws_frame_reads_server_frames():
    payload = b"hello"
    stream = io.BytesIO(bytes([0x81, len(payload)]) + payload)
    assert visual_qa.decode_ws_frame(stream) == payload
    with pytest.raises(visual_qa.VisualQaError):
        visual_qa.decode_ws_frame(io.BytesIO(bytes([0x88, 0])))
    with pytest.raises(visual_qa.VisualQaError):
        visual_qa.decode_ws_frame(io.BytesIO(b""))


def test_ws_connect_and_cdp_roundtrip_over_loopback():
    def handler(client):
        stream = client.makefile("rb")
        while True:
            line = stream.readline()
            if line in (b"\r\n", b"\n", b""):
                break
        client.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                       b"Upgrade: websocket\r\n\r\n")
        data = visual_qa.decode_ws_frame(stream)
        request = json.loads(data)
        reply = json.dumps({"id": request["id"],
                            "result": {"data": "c2NyZWVuc2hvdA=="}})
        client.sendall(visual_qa.encode_ws_frame(reply, mask=False))

    server, port, thread = _loopback_server(handler)
    sock, stream = visual_qa.ws_connect("127.0.0.1", port,
                                        "/devtools/page/AAA")
    try:
        sock.sendall(visual_qa.encode_ws_frame(json.dumps(
            {"id": 7, "method": "Page.captureScreenshot", "params": {}})))
        msg = json.loads(visual_qa.decode_ws_frame(stream))
        assert msg["result"]["data"] == "c2NyZWVuc2hvdA=="
    finally:
        sock.close()
        thread.join(timeout=5)
        server.close()


def test_cdp_http_json_lists_targets_over_loopback():
    body = json.dumps([{"type": "page", "url": "http://app/x",
                        "webSocketDebuggerUrl":
                        "ws://127.0.0.1:9/devtools/page/1"}]).encode("utf-8")

    def handler(client):
        request = client.makefile("rb")
        while True:
            line = request.readline()
            if line in (b"\r\n", b"\n", b""):
                break
        client.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: "
                       b"application/json\r\nContent-Length: "
                       + str(len(body)).encode("utf-8")
                       + b"\r\n\r\n" + body)

    server, port, thread = _loopback_server(handler)
    try:
        targets = visual_qa.cdp_http_json("127.0.0.1", port, "/json")
        assert targets[0]["type"] == "page"
    finally:
        thread.join(timeout=5)
        server.close()


def test_ws_path_from_url_extracts_the_debugger_path():
    assert visual_qa._ws_path_from_url(
        "ws://127.0.0.1:9/devtools/page/AAA") == "/devtools/page/AAA"


def test_cdp_driver_connect_picks_the_page_target(monkeypatch):
    driver = visual_qa.CdpBrowserDriver()
    monkeypatch.setattr(visual_qa, "cdp_http_json", lambda host, port, path=None: [
        {"type": "other", "webSocketDebuggerUrl": "ws://h/other"},
        {"type": "page", "url": "http://app/x",
         "webSocketDebuggerUrl": "ws://127.0.0.1:9/devtools/page/AAA"}])
    monkeypatch.setattr(visual_qa, "ws_connect",
                        lambda host, port, path: ("sock", "stream-" + path))
    monkeypatch.setattr(driver, "_cdp", lambda method, params=None: {})
    driver.connect("http://app")
    assert driver._stream == "stream-/devtools/page/AAA"
    driver.close()


def test_cdp_driver_capture_and_click_use_cdp_messages(monkeypatch):
    driver = visual_qa.CdpBrowserDriver()
    sent = []

    def fake_cdp(method, params=None):
        sent.append((method, params))
        if method == "Page.captureScreenshot":
            return {"data": base64.b64encode(b"png-bytes").decode("ascii")}
        if method == "Runtime.evaluate":
            return {"result": {"value": json.dumps(
                {"x": 12, "y": 34, "label": "Compile"})}}
        return {}

    monkeypatch.setattr(driver, "_cdp", fake_cdp)
    step = visual_qa.WALKTHROUGH_STEPS[0]
    captured = driver.capture(step)
    assert captured["png"] == b"png-bytes"
    assert captured["elements"] == [{"label": "Compile", "x": 12, "y": 34}]
    driver.click(step)
    clicks = [p for m, p in sent if m == "Input.dispatchMouseEvent"]
    assert len(clicks) == 3
    assert clicks[0]["x"] == 12 and clicks[0]["y"] == 34


def test_cdp_driver_falls_back_to_step_coordinates(monkeypatch):
    driver = visual_qa.CdpBrowserDriver()
    monkeypatch.setattr(driver, "_cdp",
                        lambda method, params=None: {"result": {"value": None}})
    step = visual_qa.WALKTHROUGH_STEPS[0]
    captured = driver.capture(step)
    assert captured["elements"] == [
        {"label": step["label"], "x": step["x"], "y": step["y"]}]


# ---------------------------------------------------------------------------
# native OS screenshot/input tools driver
# ---------------------------------------------------------------------------

def test_os_tools_driver_capture_and_click(tmp_path, monkeypatch):
    import shutil

    monkeypatch.setattr(
        shutil, "which",
        lambda tool: "/usr/bin/" + tool if tool in ("scrot", "xdotool")
        else None)
    recorded = []

    def fake_run(cmd, cwd=None, timeout=60):
        recorded.append([str(part) for part in cmd])
        if str(cmd[0]) == "scrot":
            Path(str(cmd[-1])).write_bytes(b"png")
        return 0, ""

    driver = visual_qa.OsToolsDriver(run_cmd=fake_run)
    step = visual_qa.WALKTHROUGH_STEPS[0]
    captured = driver.capture(step)
    assert captured["png"] == b"png"
    assert captured["elements"] == [
        {"label": step["label"], "x": step["x"], "y": step["y"]}]
    driver.click(step)
    assert recorded[-1][:2] == ["xdotool", "mousemove"]
    assert str(step["x"]) in recorded[-1] and str(step["y"]) in recorded[-1]


def test_os_tools_driver_reports_missing_tool(monkeypatch):
    import shutil

    monkeypatch.setattr(shutil, "which", lambda tool: None)
    driver = visual_qa.OsToolsDriver(
        run_cmd=lambda cmd, cwd=None, timeout=60: (0, ""))
    with pytest.raises(visual_qa.VisualQaError):
        driver.capture(visual_qa.WALKTHROUGH_STEPS[0])


# ---------------------------------------------------------------------------
# local-VLM vision content + endpoint resolution
# ---------------------------------------------------------------------------

def test_build_vision_content_has_openai_image_block():
    step = visual_qa.WALKTHROUGH_STEPS[0]
    blocks = visual_qa.build_vision_content(
        step, b"png-bytes", [{"label": "Go", "x": 5, "y": 6}])
    assert blocks[0]["type"] == "text"
    assert "Monitor KPIs" in blocks[0]["text"]
    assert blocks[1]["type"] == "image_url"
    url = blocks[1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == b"png-bytes"


def test_build_text_fallback_drops_image_blocks():
    step = visual_qa.WALKTHROUGH_STEPS[1]
    messages = visual_qa.build_fallback_messages(
        step, 2, 9, [{"label": "Merge", "x": 1, "y": 2}])
    content = messages[0]["content"]
    assert all(block["type"] == "text" for block in content)
    assert "Merge at (1, 2)" in content[0]["text"]


def test_resolve_vision_endpoint_prefers_the_visual_qa_role():
    cfg = {"roles": {"visual_qa": {"url": "http://vlm/x",
                                   "model": "Qwen3-VL-8B"},
                     "planner_and_triage": {"url": "http://plan/x",
                                            "model": "Qwen4"}},
           "backend": {"host": "127.0.0.1"}}
    assert visual_qa._resolve_vision_endpoint(cfg) == (
        "http://vlm/x", "Qwen3-VL-8B")


def test_resolve_vision_endpoint_derives_managed_port():
    cfg = {"roles": {"visual_qa": {"managed": {"port": 8082},
                                   "model": "Qwen3-VL-30B-A3B"}},
           "backend": {"host": "127.0.0.1"}}
    url, model = visual_qa._resolve_vision_endpoint(cfg)
    assert url == "http://127.0.0.1:8082/v1/chat/completions"
    assert model == "Qwen3-VL-30B-A3B"


def test_resolve_vision_endpoint_falls_back_to_planner():
    cfg = {"roles": {"planner_and_triage": {"url": "http://plan/x",
                                            "model": "Qwen4"}},
           "backend": {"host": "127.0.0.1"}, "single_model_mode": False}
    assert visual_qa._resolve_vision_endpoint(cfg) == (
        "http://plan/x", "Qwen4")


def test_resolve_vision_endpoint_honors_single_model_mode():
    cfg = {"single_model_mode": True,
           "single_model": {"url": "http://one/x", "model": "solo"}}
    assert visual_qa._resolve_vision_endpoint(cfg) == (
        "http://one/x", "solo")


def test_default_vision_chat_posts_openai_payload(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": "- looks good"}}]}
            ).encode("utf-8")

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data)
        return FakeResponse()

    monkeypatch.setattr(visual_qa.urllib.request, "urlopen", fake_urlopen)
    cfg = {"roles": {"visual_qa": {"url": "http://vlm/x",
                                   "model": "m"}},
           "backend": {"host": "127.0.0.1"}}
    reply = visual_qa.default_vision_chat(
        cfg, [{"role": "user", "content": []}])
    assert reply == "- looks good"
    assert captured["url"] == "http://vlm/x"
    assert captured["body"]["model"] == "m"


def test_default_vision_chat_wraps_transport_failures(monkeypatch):
    def boom(req, timeout=None):
        raise OSError("refused")

    monkeypatch.setattr(visual_qa.urllib.request, "urlopen", boom)
    cfg = {"roles": {"visual_qa": {"url": "http://vlm/x",
                                   "model": "m"}},
           "backend": {"host": "127.0.0.1"}}
    with pytest.raises(visual_qa.VisualQaError):
        visual_qa.default_vision_chat(cfg, [])


def test_parse_vlm_findings_extracts_bullets():
    text = ("Layout review:\n- The Merge button is cut off\n"
            "* Save Rules is easy to miss\nAll good otherwise.")
    assert visual_qa.parse_vlm_findings(text) == [
        "The Merge button is cut off", "Save Rules is easy to miss"]


def test_build_cline_prompt_is_copy_paste_ready():
    findings = [{"step": "your_tasks", "label": "Your Tasks",
                 "notes": ["Task cards are cramped"]}]
    prompt = visual_qa.build_cline_prompt(
        findings, visual_qa.WALKTHROUGH_STEPS)
    assert "CLINE_PROMPT" in prompt
    assert "Your Tasks" in prompt
    assert "Task cards are cramped" in prompt


# ---------------------------------------------------------------------------
# run_visual_qa: the live walkthrough loop
# ---------------------------------------------------------------------------

class FakeDriver:
    def __init__(self, fail_on=None):
        self.fail_on = fail_on
        self.clicked = []
        self.calls = 0

    def capture(self, step):
        self.calls += 1
        if self.fail_on == step["id"]:
            raise RuntimeError("capture exploded")
        return {"png": b"png-bytes",
                "elements": [{"label": step["label"], "x": step["x"],
                              "y": step["y"]}]}

    def click(self, step):
        self.clicked.append(step["id"])

    def close(self):
        pass


def test_run_visual_qa_walks_every_step_and_persists_state(tmp_path):
    captions = []

    def chat(messages):
        captions.append(messages[0]["content"][0]["text"])
        return "- Buttons are reachable\n- Layout is clear"

    driver = FakeDriver()
    out = visual_qa.run_visual_qa(root=tmp_path, browser_driver=driver,
                                  vision_chat=chat)
    total = len(visual_qa.WALKTHROUGH_STEPS)
    assert out["ok"] is True
    assert out["steps"] == total
    assert driver.clicked == [s["id"] for s in visual_qa.WALKTHROUGH_STEPS]
    assert len(captions) == total
    assert any("Architect Studio" in c for c in captions)
    state = visual_qa.read_state(tmp_path)
    assert state["running"] is False
    assert state["stopped"] is False
    assert state["prompt"] == out["prompt"]
    assert state["screenshot"].startswith("data:image/png;base64,")
    last = visual_qa.WALKTHROUGH_STEPS[-1]
    assert state["cursor"] == {"x": last["x"], "y": last["y"]}
    report = (tmp_path / visual_qa.VISUAL_QA_REPORT_FILE).read_text(
        encoding="utf-8")
    assert "CLINE_PROMPT" in report
    assert "Your Tasks" in report


def test_run_visual_qa_honors_max_steps(tmp_path):
    driver = FakeDriver()
    out = visual_qa.run_visual_qa(root=tmp_path, browser_driver=driver,
                                  vision_chat=lambda m: "- ok",
                                  max_steps=3)
    assert out["steps"] == 3
    assert driver.calls == 3


def test_run_visual_qa_stops_on_request(tmp_path):
    driver = FakeDriver()
    stop = threading.Event()

    def chat(messages):
        stop.set()  # the user hits Stop Test mid-walkthrough
        return "- partial"

    out = visual_qa.run_visual_qa(root=tmp_path, browser_driver=driver,
                                  vision_chat=chat, stop_event=stop)
    assert out["ok"] is True
    assert out["stopped"] is True
    assert out["steps"] < len(visual_qa.WALKTHROUGH_STEPS)
    state = visual_qa.read_state(tmp_path)
    assert state["running"] is False


def test_run_visual_qa_falls_back_to_text_only_on_image_rejection(
        tmp_path):
    driver = FakeDriver()
    calls = {"image": 0, "text": 0}

    def chat(messages):
        has_image = any(block.get("type") == "image_url"
                        for block in messages[0]["content"])
        if has_image:
            calls["image"] += 1
            raise RuntimeError("this model cannot accept image blocks")
        calls["text"] += 1
        return "- text-only review complete"

    out = visual_qa.run_visual_qa(root=tmp_path, browser_driver=driver,
                                  vision_chat=chat, max_steps=2)
    assert out["ok"] is True
    assert calls["image"] == 2 and calls["text"] == 2
    assert all(f["notes"] == ["text-only review complete"]
               for f in out["findings"])


def test_run_visual_qa_reports_driver_failure(tmp_path):
    driver = FakeDriver(fail_on=visual_qa.WALKTHROUGH_STEPS[1]["id"])
    out = visual_qa.run_visual_qa(root=tmp_path, browser_driver=driver,
                                  vision_chat=lambda m: "- ok")
    assert out["ok"] is False
    assert "capture exploded" in out["error"]
    state = visual_qa.read_state(tmp_path)
    assert state["running"] is False


def test_run_visual_qa_tolerates_a_dead_vision_model(tmp_path):
    driver = FakeDriver()

    def chat(messages):
        raise RuntimeError("connection refused")

    out = visual_qa.run_visual_qa(root=tmp_path, browser_driver=driver,
                                  vision_chat=chat, max_steps=1)
    assert out["ok"] is True
    assert out["findings"][0]["notes"] == [
        "vision model unavailable for this step"]


# ---------------------------------------------------------------------------
# visual_qa role plumbing (config.py + example config + server_ctl)
# ---------------------------------------------------------------------------

def test_default_config_carries_the_visual_qa_role():
    role = config.DEFAULT_CONFIG["roles"]["visual_qa"]
    assert "VL" in role["model"]
    assert isinstance(role["temperature"], (int, float))


def test_example_config_includes_the_visual_qa_role():
    sample = json.loads((ROOT / "harness_config.example.json").read_text(
        encoding="utf-8"))
    assert "visual_qa" in sample["roles"]


def test_visual_qa_role_resolves_and_swaps_cleanly():
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["roles"]["visual_qa"]["managed_by_harness"] = False
    assert config.get_role(cfg, "visual_qa")["model"]
    url, model = config.resolve_endpoint(cfg, "visual_qa")
    assert url.endswith("/v1/chat/completions")
    import server_ctl
    assert server_ctl.ensure_server(cfg, "visual_qa") is None


# ---------------------------------------------------------------------------
# dashboard: GUI Tester tab + visual-qa endpoints (T37)
# ---------------------------------------------------------------------------

def _post(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture()
def vqa_server(tmp_path):
    (tmp_path / "tasks.json").write_text(
        json.dumps({"tickets": []}), encoding="utf-8")
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG),
                                  root=str(tmp_path))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv, "http://127.0.0.1:%d" % srv.server_address[1], tmp_path
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_gui_tester_tab_and_panel_markers():
    html = dashboard.index_html()
    for marker in ('id="btn-visual-qa"', "switchTab('visualqa')",
                   'id="tab-visualqa"', 'id="visual-qa-viewport"',
                   'id="visual-qa-screenshot"', 'id="visual-qa-cursor"',
                   'id="visual-qa-caption"', 'id="visual-qa-prompt-box"',
                   'id="visual-qa-run"', "Test GUI Live",
                   'id="visual-qa-stop"', "Stop Test",
                   "copyVisualQaPrompt()", "sendVisualQaToStudio()",
                   "Send to Architect Studio", "Copy Prompt"):
        assert marker in html, marker
    assert re.search(r'<textarea[^>]*id="visual-qa-prompt-box"[^>]*readonly',
                     html), "the prompt box must be a readonly textarea"
    script = re.search(r"<script>(.*?)</script>", html,
                       re.DOTALL).group(1)
    for fn in ("runVisualQa", "stopVisualQa", "pollVisualQaState",
               "renderVisualQaState", "copyVisualQaPrompt",
               "sendVisualQaToStudio", "showWriteGuardModal",
               "dismissWriteGuard"):
        assert ("function %s(" % fn) in script, fn


def test_visual_qa_routes_round_trip(vqa_server, monkeypatch):
    _srv, base, tmp_path = vqa_server
    started = threading.Event()
    seen_cfg = []

    def fake_start(payload=None, root=None, cfg=None):
        started.set()
        # AR-004: the route propagates the server-owned configuration.
        seen_cfg.append(cfg)
        return {"ok": True, "started": True}

    monkeypatch.setattr(dashboard, "visual_qa_start", fake_start)
    status, body = _post(base + "/api/visual-qa/run", {})
    assert status == 200 and body["started"] is True
    assert started.wait(timeout=5)
    assert isinstance(seen_cfg[0], dict) and seen_cfg[0]
    visual_qa.write_state({
        "running": True,
        "caption": "Step 4/9: Clicking 'Your Tasks'...",
        "cursor": {"x": 10, "y": 20},
        "prompt": "CLINE_PROMPT placeholder"}, tmp_path)
    with urllib.request.urlopen(base + "/api/visual-qa/state",
                                timeout=5) as resp:
        state = json.loads(resp.read().decode("utf-8"))
    assert state["running"] is True
    assert state["cursor"] == {"x": 10, "y": 20}
    status, body = _post(base + "/api/visual-qa/stop", {})
    assert status == 200 and body["stopping"] is True


def test_visual_qa_state_route_defaults_without_a_file(vqa_server):
    _srv, base, _tmp = vqa_server
    with urllib.request.urlopen(base + "/api/visual-qa/state",
                                timeout=5) as resp:
        state = json.loads(resp.read().decode("utf-8"))
    assert state["running"] is False
    assert state["total"] == len(visual_qa.WALKTHROUGH_STEPS)


def test_visual_qa_post_routes_reject_get(vqa_server):
    _srv, base, _tmp = vqa_server
    for route in ("/api/visual-qa/run", "/api/visual-qa/stop"):
        req = urllib.request.Request(base + route)
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(req, timeout=5)
        assert excinfo.value.code == 405


def test_visual_qa_start_runs_the_walkthrough_in_a_thread(
        tmp_path, monkeypatch):
    started = threading.Event()
    recorded = {}

    def fake_run(cfg=None, root=None, url=None, browser_driver=None,
                 vision_chat=None, stop_event=None, max_steps=None):
        recorded["root"] = root
        recorded["stop"] = stop_event
        started.set()
        return {"ok": True, "steps": 1}

    monkeypatch.setattr(visual_qa, "run_visual_qa", fake_run)
    monkeypatch.setattr(dashboard, "_require_config", lambda path=None: {})
    out = dashboard.visual_qa_start({}, root=str(tmp_path))
    assert out == {"ok": True, "started": True}
    assert started.wait(timeout=5)
    assert recorded["root"] == str(tmp_path)
    dashboard._VQA_THREAD.join(timeout=5)
    assert dashboard._VQA_RUNNING is False


def test_visual_qa_start_refuses_concurrent_runs(tmp_path, monkeypatch):
    gate = threading.Event()

    def fake_run(**kwargs):
        gate.wait(timeout=5)
        return {"ok": True}

    monkeypatch.setattr(visual_qa, "run_visual_qa", fake_run)
    monkeypatch.setattr(dashboard, "_require_config", lambda path=None: {})
    first = dashboard.visual_qa_start({}, root=str(tmp_path))
    assert first["started"] is True
    second = dashboard.visual_qa_start({}, root=str(tmp_path))
    assert second == {"ok": True, "started": False,
                      "already_running": True}
    dashboard.visual_qa_stop()
    assert dashboard.visual_qa_stop_requested() is True
    gate.set()
    dashboard._VQA_THREAD.join(timeout=5)
    assert dashboard._VQA_RUNNING is False


def test_visual_qa_start_ensures_the_visual_qa_server_when_configured(
        tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(dashboard, "ensure_server",
                        lambda cfg, role: calls.append(role))
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: {"roles": {
                            "visual_qa": {"managed_by_harness": True}}})
    monkeypatch.setattr(visual_qa, "run_visual_qa",
                        lambda **kwargs: {"ok": True})
    dashboard.visual_qa_start({}, root=str(tmp_path))
    dashboard._VQA_THREAD.join(timeout=5)
    assert "visual_qa" in calls


def test_write_guard_modal_wired_into_blocked_fetch_responses():
    html = dashboard.index_html()
    script = re.search(r"<script>(.*?)</script>", html,
                       re.DOTALL).group(1)
    assert "write_guard_blocked" in script
    assert script.count("showWriteGuardModal(") >= 3


# ---------------------------------------------------------------------------
# coverage: frame length branches, handshake failure, transport seams
# ---------------------------------------------------------------------------

def test_encode_ws_frame_extended_lengths():
    import struct
    frame = visual_qa.encode_ws_frame("x" * 300, mask=False)
    assert frame[1] == 126
    assert len(frame) == 4 + 300  # 1 opcode + 1 len + 2 extended
    frame = visual_qa.encode_ws_frame("x" * 70000, mask=False)
    assert frame[1] == 127
    assert len(frame) == 10 + 70000


def test_decode_ws_frame_extended_lengths_and_masking():
    import struct
    payload = b"y" * 300
    stream = io.BytesIO(bytes([0x81, 126])
                        + struct.pack(">H", len(payload)) + payload)
    assert visual_qa.decode_ws_frame(stream) == payload
    payload = b"z" * 70000
    stream = io.BytesIO(bytes([0x81, 127])
                        + struct.pack(">Q", len(payload)) + payload)
    assert visual_qa.decode_ws_frame(stream) == payload
    # a masked client frame round-trips through the decoder
    assert visual_qa.decode_ws_frame(
        io.BytesIO(visual_qa.encode_ws_frame("hi"))) == b"hi"


def test_ws_connect_rejects_non_101_handshake():
    def handler(client):
        client.makefile("rb").readline()
        client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")

    server, port, thread = _loopback_server(handler)
    try:
        with pytest.raises(visual_qa.VisualQaError):
            visual_qa.ws_connect("127.0.0.1", port)
    finally:
        thread.join(timeout=5)
        server.close()


def test_cdp_http_json_wraps_unreachable_endpoint():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.close()  # nothing is listening on this port anymore
    with pytest.raises(visual_qa.VisualQaError):
        visual_qa.cdp_http_json("127.0.0.1", port)


def test_default_run_cmd_success_and_failure():
    rc, out = visual_qa._default_run_cmd(
        [sys.executable, "-c", "print('tool-ok')"])
    assert rc == 0 and "tool-ok" in out
    rc, out = visual_qa._default_run_cmd(["definitely-not-a-real-tool-xyz"])
    assert rc == 1 and out


def test_cdp_driver_connect_requires_a_page_target(monkeypatch):
    driver = visual_qa.CdpBrowserDriver()
    monkeypatch.setattr(visual_qa, "cdp_http_json",
                        lambda host, port, path=None: [{"type": "other"}])
    with pytest.raises(visual_qa.VisualQaError):
        driver.connect("http://app")


def test_cdp_driver_requires_connection_for_commands():
    driver = visual_qa.CdpBrowserDriver()
    with pytest.raises(visual_qa.VisualQaError):
        driver._cdp("Page.enable")


def test_cdp_driver_sends_masked_frames_and_reads_replies():
    driver = visual_qa.CdpBrowserDriver()
    sent = []

    class FakeSock:
        def sendall(self, data):
            sent.append(data)

    class FakeStream:
        def __init__(self, frames):
            self.buf = io.BytesIO(frames)

        def read(self, count=-1):
            return self.buf.read(count)

    reply = json.dumps({"id": 1, "result": {"ok": True}}).encode("utf-8")
    driver._sock = FakeSock()
    driver._stream = FakeStream(visual_qa.encode_ws_frame(reply, mask=False))
    assert driver._cdp("Page.enable") == {"ok": True}
    assert sent[0][0] == 0x81 and sent[0][1] & 0x80  # masked client frame
    driver._next_id = 5
    err = json.dumps({"id": 5, "error": {"message": "boom"}}).encode("utf-8")
    driver._stream = FakeStream(visual_qa.encode_ws_frame(err, mask=False))
    with pytest.raises(visual_qa.VisualQaError):
        driver._cdp("Page.printToPDF")
    driver.close()


def test_cdp_driver_visible_elements_tolerates_bad_values(monkeypatch):
    driver = visual_qa.CdpBrowserDriver()
    step = visual_qa.WALKTHROUGH_STEPS[0]
    monkeypatch.setattr(driver, "_cdp", lambda method, params=None: {
        "result": {"value": "not-json"}})
    assert driver._visible_elements(step)[0]["label"] == step["label"]
    monkeypatch.setattr(driver, "_cdp", lambda method, params=None: {
        "result": {"value": '"a string"'}})
    elements = driver._visible_elements(step)
    assert elements[0]["x"] == step["x"] and elements[0]["y"] == step["y"]


def test_os_tools_driver_import_variant_and_cleanup_failure(monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which",
                        lambda tool: "/usr/bin/" + tool
                        if tool == "import" else None)

    def fake_run(cmd, cwd=None, timeout=60):
        os.unlink(str(cmd[-1]))  # the tool removes the file itself
        return 1, "import exploded"

    driver = visual_qa.OsToolsDriver(run_cmd=fake_run)
    with pytest.raises(visual_qa.VisualQaError) as excinfo:
        driver.capture(visual_qa.WALKTHROUGH_STEPS[0])
    assert "screenshot failed" in str(excinfo.value)


def test_os_tools_driver_click_variants(monkeypatch):
    import shutil
    recorded = []

    def fake_run(cmd, cwd=None, timeout=60):
        recorded.append(list(cmd))
        return 1, "click failed"

    monkeypatch.setattr(shutil, "which",
                        lambda tool: "/usr/bin/" + tool
                        if tool == "ydotool" else None)
    driver = visual_qa.OsToolsDriver(run_cmd=fake_run)
    step = visual_qa.WALKTHROUGH_STEPS[0]
    with pytest.raises(visual_qa.VisualQaError):
        driver.click(step)
    assert recorded[-1][:3] == ["ydotool", "mousemove", "--x"]
    monkeypatch.setattr(shutil, "which", lambda tool: None)
    with pytest.raises(visual_qa.VisualQaError):
        driver.click(step)
    driver.close()


def test_default_browser_driver_is_cdp():
    assert isinstance(visual_qa.default_browser_driver(),
                      visual_qa.CdpBrowserDriver)


def test_resolve_vision_endpoint_with_garbage_config():
    assert visual_qa._resolve_vision_endpoint(None) == (
        None, visual_qa.DEFAULT_MODEL)


def test_default_vision_chat_requires_an_endpoint():
    with pytest.raises(visual_qa.VisualQaError):
        visual_qa.default_vision_chat({}, [])


def test_default_vision_chat_rejects_malformed_reply(monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"{}"

    monkeypatch.setattr(visual_qa.urllib.request, "urlopen",
                        lambda req, timeout=None: FakeResponse())
    cfg = {"roles": {"visual_qa": {"url": "http://vlm/x", "model": "m"}},
           "backend": {"host": "127.0.0.1"}}
    with pytest.raises(visual_qa.VisualQaError):
        visual_qa.default_vision_chat(cfg, [])


def test_build_cline_prompt_with_no_findings():
    prompt = visual_qa.build_cline_prompt(
        [], visual_qa.WALKTHROUGH_STEPS)
    assert "No findings" in prompt


def test_evaluate_step_returns_none_when_fallback_also_fails():
    def chat(messages):
        raise RuntimeError("image blocks rejected")

    state = {"caption": ""}
    step = visual_qa.WALKTHROUGH_STEPS[0]
    out = visual_qa._evaluate_step(chat, step, 1, 1, b"", [], state)
    assert out is None
    assert "fallback" in state["caption"]


def test_run_visual_qa_owned_driver_connect_failure(tmp_path, monkeypatch):
    def boom(host, port, path=None):
        raise visual_qa.VisualQaError("CDP endpoint unreachable")

    monkeypatch.setattr(visual_qa, "cdp_http_json", boom)
    out = visual_qa.run_visual_qa(root=tmp_path)
    assert out["ok"] is False
    state = visual_qa.read_state(tmp_path)
    assert state["running"] is False
    assert "Could not start" in state["caption"]


def test_run_visual_qa_owned_driver_default_chat_and_close_error(
        tmp_path, monkeypatch):
    class OwnedDriver:
        def connect(self, url):
            pass

        def capture(self, step):
            return {"png": b"png", "elements": []}

        def click(self, step):
            raise RuntimeError("click unavailable")

        def close(self):
            raise RuntimeError("close exploded")

    monkeypatch.setattr(visual_qa, "default_browser_driver",
                        lambda url=None: OwnedDriver())
    out = visual_qa.run_visual_qa(root=tmp_path, max_steps=1)
    assert out["ok"] is True
    assert out["findings"][0]["notes"] == [
        "vision model unavailable for this step"]
