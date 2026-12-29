# SPDX-License-Identifier: Apache-2.0
"""visual_qa.py - native local-VLM GUI pilot + live UX advisor (ticket T36).

ARCHITECTURE.md §15.2. 100% Python stdlib - no third-party browser
libraries (no Playwright, no Selenium). run_visual_qa walks every tab and
interactive feature of the target GUI, capturing live PNG screenshots and
the (x, y) bounding box of every clicked/inspected control:

* CdpBrowserDriver talks to a local Chromium/Chrome over the Chrome
  DevTools Protocol using urllib.request plus a raw-socket WebSocket
  client (masked client frames, unmasked server frames).
* OsToolsDriver falls back to native OS screenshot/input tools
  (scrot/grim/import + xdotool/ydotool) through an injected run_cmd seam.

Each step sends the screenshot as an OpenAI-compatible vision content
block (data:image/png;base64,...) plus visible-element metadata to the
local visual_qa VLM, with an automatic text-only DOM fallback when image
blocks are rejected. Live progress persists atomically into
.harness_visual_qa.json and the findings become a copy-pasteable
CLINE_PROMPT-formatted UX/UI remediation prompt (VISUAL_QA_REPORT.md).
"""
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent

VISUAL_QA_STATE_FILE = ".harness_visual_qa.json"
VISUAL_QA_REPORT_FILE = "VISUAL_QA_REPORT.md"
CDP_HOST = "127.0.0.1"
CDP_PORT = 9222
VLM_ROLE = "visual_qa"
FALLBACK_ROLE = "planner_and_triage"
DEFAULT_MODEL = "Qwen3-VL-30B-A3B"
CHAT_TIMEOUT_SEC = 300

_SCREENSHOT_TOOLS = ("scrot", "grim", "import")
_INPUT_TOOLS = ("xdotool", "ydotool")
_BULLET_RE = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(.*)$")

# Every tab and interactive feature of the dashboard GUI, in walkthrough
# order. x/y are the fallback click coordinates when the live DOM rect is
# unavailable.
WALKTHROUGH_STEPS = (
    {"id": "monitor_kpis", "label": "Monitor KPIs",
     "selector": "#gpu", "x": 340, "y": 140},
    {"id": "finished_builds", "label": "Finished Builds",
     "selector": "#merge-card", "x": 520, "y": 220},
    {"id": "morning_report", "label": "Morning Report",
     "selector": "#report-card", "x": 480, "y": 300},
    {"id": "your_tasks", "label": "Your Tasks",
     "selector": "#tasks", "x": 460, "y": 380},
    {"id": "project_queue", "label": "Project Queue",
     "selector": "#queue-list", "x": 440, "y": 460},
    {"id": "advanced_settings", "label": "Advanced settings",
     "selector": "#advanced", "x": 300, "y": 540},
    {"id": "architect_studio_chat", "label": "Architect Studio chat",
     "selector": "#chat-input", "x": 700, "y": 260},
    {"id": "project_rules", "label": "Project Rules",
     "selector": "#custom-arch", "x": 720, "y": 420},
    {"id": "build_controls", "label": "Build controls",
     "selector": "#compile-btn", "x": 760, "y": 340},
)


class VisualQaError(RuntimeError):
    """Raised when the live GUI pilot cannot proceed."""


# ---------------------------------------------------------------------------
# live state (.harness_visual_qa.json) - streamed by the dashboard viewport
# ---------------------------------------------------------------------------

def _state_path(root=None):
    return (Path(root) if root else ROOT) / VISUAL_QA_STATE_FILE


def _report_path(root=None):
    return (Path(root) if root else ROOT) / VISUAL_QA_REPORT_FILE


def read_state(root=None):
    """The persisted live-walkthrough state; defaults when absent."""
    state = {"running": False, "step": 0,
             "total": len(WALKTHROUGH_STEPS), "caption": "",
             "screenshot": "", "cursor": None, "prompt": "",
             "findings": [], "steps": [], "stopped": False}
    try:
        data = json.loads(_state_path(root).read_text(encoding="utf-8"))
    except Exception:
        data = None
    if isinstance(data, dict):
        state.update(data)
    return state


def write_state(state, root=None):
    """Atomically persist the live state (unique tmp + os.replace, T75 §25)."""
    path = _state_path(root)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                    prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, indent=2))
    os.replace(tmp_name, path)


def _atomic_write_text(path, text):
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                    prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp_name, path)


# ---------------------------------------------------------------------------
# raw-stdlib WebSocket client (masked client frames / unmasked server frames)
# ---------------------------------------------------------------------------

def encode_ws_frame(payload, mask=True):
    """RFC 6455 text frame; client frames are masked, server frames are not."""
    data = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
    header = bytearray([0x81])
    length = len(data)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack(">H", length))
    else:
        header.append(127)
        header.extend(struct.pack(">Q", length))
    if mask:
        header[1] |= 0x80
        mask_key = os.urandom(4)
        header.extend(mask_key)
        data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
    return bytes(header) + data


def _read_exactly(stream, count):
    chunks = []
    got = 0
    while got < count:
        chunk = stream.read(count - got)
        if not chunk:
            break
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def decode_ws_frame(stream):
    """Read one frame from a binary stream; close/EOF raise VisualQaError."""
    head = _read_exactly(stream, 2)
    if len(head) < 2:
        raise VisualQaError("websocket connection closed")
    opcode = head[0] & 0x0F
    if opcode == 0x8:
        raise VisualQaError("websocket closed by peer")
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", _read_exactly(stream, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _read_exactly(stream, 8))[0]
    masked = bool(head[1] & 0x80)
    mask = _read_exactly(stream, 4) if masked else b""
    data = _read_exactly(stream, length) if length else b""
    if masked:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return data


def _ws_path_from_url(url):
    text = str(url)
    if "://" in text:
        text = text.split("://", 1)[1]
    slash = text.find("/")
    return text[slash:] if slash >= 0 else "/"


def ws_connect(host, port, path="/devtools/page/1"):
    """Open a WebSocket to the DevTools endpoint; returns (sock, stream)."""
    sock = socket.create_connection((host, port), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = (
        "GET " + path + " HTTP/1.1\r\n"
        "Host: " + host + ":" + str(port) + "\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: " + key + "\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n")
    sock.sendall(request.encode("ascii"))
    stream = sock.makefile("rb")
    status = stream.readline()
    if b"101" not in status:
        sock.close()
        raise VisualQaError("websocket handshake failed: %r" % status)
    while True:
        line = stream.readline()
        if line in (b"\r\n", b"\n", b""):
            break
    return sock, stream


def cdp_http_json(host, port, path="/json"):
    """GET a JSON document from the DevTools HTTP endpoint (urllib only)."""
    url = "http://%s:%d%s" % (host, port, path)
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise VisualQaError("CDP endpoint unreachable: %s" % exc)


# ---------------------------------------------------------------------------
# browser drivers (dependency-injected via browser_driver= in run_visual_qa)
# ---------------------------------------------------------------------------

def _default_run_cmd(cmd, cwd=None, timeout=60):
    """Stdlib subprocess seam for the native OS tools; never raises."""
    try:
        proc = subprocess.run([str(part) for part in cmd], cwd=cwd,
                              capture_output=True, text=True,
                              timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except Exception as exc:
        return 1, str(exc)


def _find_tool(tools):
    for tool in tools:
        if shutil.which(tool):
            return tool
    return None


class CdpBrowserDriver:
    """Drives a local Chromium/Chrome over the DevTools Protocol.

    Pure stdlib: HTTP target discovery through urllib.request and CDP
    commands through the raw-socket WebSocket client above.
    """

    def __init__(self, host=CDP_HOST, port=CDP_PORT):
        self.host = host
        self.port = port
        self._sock = None
        self._stream = None
        self._next_id = 1

    def connect(self, url=None):
        targets = cdp_http_json(self.host, self.port) or []
        page = None
        for target in targets:
            if isinstance(target, dict) and target.get("type") == "page":
                page = target
                if url and str(target.get("url", "")).startswith(str(url)):
                    break
        if not isinstance(page, dict) or not page.get("webSocketDebuggerUrl"):
            raise VisualQaError("no Chrome DevTools page target found")
        sock, stream = ws_connect(
            self.host, self.port,
            _ws_path_from_url(page["webSocketDebuggerUrl"]))
        self._sock = sock
        self._stream = stream
        self._cdp("Page.enable")

    def _cdp(self, method, params=None):
        if self._sock is None:
            raise VisualQaError("not connected to a browser")
        command_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": command_id, "method": method,
                              "params": params or {}})
        self._sock.sendall(encode_ws_frame(payload))
        while True:
            msg = json.loads(decode_ws_frame(self._stream))
            if msg.get("id") == command_id:
                if "error" in msg:
                    raise VisualQaError(str(msg["error"]))
                return msg.get("result") or {}

    def _visible_elements(self, step):
        fallback = [{"label": step["label"], "x": step["x"], "y": step["y"]}]
        script = (
            "(function(){var el=document.querySelector("
            + json.dumps(step["selector"])
            + ");if(!el)return null;var r=el.getBoundingClientRect();"
            "return JSON.stringify({x:Math.round(r.x+r.width/2),"
            "y:Math.round(r.y+r.height/2),"
            "label:(el.textContent||'').trim().slice(0,60)});})()")
        result = self._cdp("Runtime.evaluate",
                           {"expression": script, "returnByValue": True})
        value = (result.get("result") or {}).get("value")
        if not value:
            return fallback
        try:
            info = json.loads(value)
        except ValueError:
            return fallback
        if not isinstance(info, dict):
            return fallback
        return [{"label": info.get("label") or step["label"],
                 "x": int(info.get("x", step["x"])),
                 "y": int(info.get("y", step["y"]))}]

    def capture(self, step):
        elements = self._visible_elements(step)
        shot = self._cdp("Page.captureScreenshot", {"format": "png"})
        png = base64.b64decode(shot.get("data", "") or "")
        return {"png": png, "elements": elements}

    def click(self, step):
        element = self._visible_elements(step)[0]
        for event in ("mouseMoved", "mousePressed", "mouseReleased"):
            self._cdp("Input.dispatchMouseEvent",
                      {"type": event, "x": element["x"], "y": element["y"],
                       "button": "left", "clickCount": 1})

    def close(self):
        try:
            if self._stream is not None:
                self._stream.close()
        except Exception:
            pass
        try:
            if self._sock is not None:
                self._sock.close()
        except Exception:
            pass
        self._stream = None
        self._sock = None


class OsToolsDriver:
    """Native OS screenshot/input driver (scrot/grim/import + input tools)."""

    def __init__(self, run_cmd=None):
        self.run_cmd = run_cmd or _default_run_cmd

    def capture(self, step):
        tool = _find_tool(_SCREENSHOT_TOOLS)
        if not tool:
            raise VisualQaError(
                "no native screenshot tool found "
                "(install scrot, grim, or import)")
        handle, name = tempfile.mkstemp(suffix=".png")
        os.close(handle)
        try:
            if tool == "import":
                cmd = ["import", "-window", "root", name]
            else:
                cmd = [tool, name]
            rc, out = self.run_cmd(cmd)
            if rc != 0:
                raise VisualQaError("screenshot failed: %s" % (out or ""))
            with open(name, "rb") as fh:
                png = fh.read()
        finally:
            try:
                os.unlink(name)
            except OSError:
                pass
        return {"png": png,
                "elements": [{"label": step["label"], "x": step["x"],
                              "y": step["y"]}]}

    def click(self, step):
        tool = _find_tool(_INPUT_TOOLS)
        if not tool:
            raise VisualQaError(
                "no native input tool found (install xdotool or ydotool)")
        x, y = str(step["x"]), str(step["y"])
        if tool == "ydotool":
            cmd = ["ydotool", "mousemove", "--x", x, "--y", y]
        else:
            cmd = ["xdotool", "mousemove", x, y, "click", "1"]
        rc, out = self.run_cmd(cmd)
        if rc != 0:
            raise VisualQaError("input failed: %s" % (out or ""))

    def close(self):
        pass


def default_browser_driver(url=None):
    """The default pilot: native CDP against a local Chromium/Chrome."""
    return CdpBrowserDriver()


# ---------------------------------------------------------------------------
# local-VLM vision evaluation (OpenAI-compatible content blocks)
# ---------------------------------------------------------------------------

def build_vision_content(step, png_bytes, elements):
    """OpenAI-compatible content blocks: text brief + base64 PNG image."""
    listed = "; ".join(
        "%s at (%s, %s)" % (e.get("label"), e.get("x"), e.get("y"))
        for e in elements) or "none reported"
    text = (
        "You are a UX advisor reviewing the beard-harness dashboard. "
        "Live step: clicking '%s' (selector %s). Visible controls: %s. "
        "Evaluate the visual layout, any missing or obscured buttons, and "
        "non-technical UX friction. Reply with plain-language bullets, "
        "one per line." % (step["label"], step["selector"], listed))
    b64 = base64.b64encode(png_bytes or b"").decode("ascii")
    return [
        {"type": "text", "text": text},
        {"type": "image_url",
         "image_url": {"url": "data:image/png;base64," + b64}},
    ]


def build_text_fallback(step, elements):
    """Text-only DOM metadata blocks used when image blocks are rejected."""
    listed = "\n".join(
        "- %s at (%s, %s)" % (e.get("label"), e.get("x"), e.get("y"))
        for e in elements) or "- none reported"
    text = (
        "Text-only DOM fallback (image blocks were rejected). Live step: "
        "clicking '%s' (selector %s). Visible controls:\n%s\nEvaluate the "
        "visual layout, any missing or obscured buttons, and non-technical "
        "UX friction. Reply with plain-language bullets, one per line."
        % (step["label"], step["selector"], listed))
    return [{"type": "text", "text": text}]


def build_step_messages(step, index, total, png_bytes, elements):
    return [{"role": "user",
             "content": build_vision_content(step, png_bytes, elements)}]


def build_fallback_messages(step, index, total, elements):
    return [{"role": "user", "content": build_text_fallback(step, elements)}]


def _resolve_vision_endpoint(cfg):
    """(url, model) for the local VLM: visual_qa role, planner fallback.

    Honors single_model_mode first; derives the URL from the role's
    managed port + backend host when no explicit url is configured.
    """
    if not isinstance(cfg, dict):
        cfg = {}
    if cfg.get("single_model_mode"):
        sm = cfg.get("single_model") if isinstance(cfg.get("single_model"), dict) else {}
        if sm.get("url"):
            return sm["url"], sm.get("model") or DEFAULT_MODEL
    roles = cfg.get("roles") if isinstance(cfg.get("roles"), dict) else {}
    role = roles.get(VLM_ROLE)
    if isinstance(role, dict) and role.get("model"):
        url = role.get("url")
        if not url:
            managed = role.get("managed") if isinstance(role.get("managed"), dict) else {}
            port = managed.get("port")
            backend = cfg.get("backend") if isinstance(cfg.get("backend"), dict) else {}
            host = backend.get("host") or CDP_HOST
            if port:
                url = "http://%s:%s/v1/chat/completions" % (host, port)
        if url:
            return url, role["model"]
    try:
        import config
        return config.resolve_endpoint(cfg, FALLBACK_ROLE)
    except Exception:
        return None, DEFAULT_MODEL


def default_vision_chat(cfg, messages):
    """POST the messages to the local VLM; returns the assistant content."""
    url, model = _resolve_vision_endpoint(cfg)
    if not url:
        raise VisualQaError("no visual_qa endpoint configured")
    body = json.dumps({"model": model, "messages": messages,
                       "temperature": 0.2, "stream": False}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=CHAT_TIMEOUT_SEC) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise VisualQaError("vision model call failed: %s" % exc)
    try:
        return payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise VisualQaError("unexpected vision model reply")


def parse_vlm_findings(text):
    """Bullet lines from a VLM reply, markers stripped."""
    notes = []
    for line in str(text or "").splitlines():
        match = _BULLET_RE.match(line)
        if match and match.group(1).strip():
            notes.append(match.group(1).strip())
    return notes


def build_cline_prompt(findings, steps):
    """The copy-pasteable CLINE_PROMPT-formatted UX/UI remediation prompt."""
    lines = ["CLINE_PROMPT", "",
             "You are improving the beard-harness dashboard UX/UI. A live "
             "GUI walkthrough tested every tab and interactive feature; "
             "apply the following remediation tasks:", ""]
    if findings:
        for number, finding in enumerate(findings, 1):
            lines.append("%d. %s (%s):" % (number, finding["label"],
                                           finding["step"]))
            for note in finding["notes"]:
                lines.append("   - " + note)
    else:
        lines.append("No findings were recorded for this walkthrough.")
    lines += ["", "Rules:",
              "- Keep runtime code 100% Python stdlib (no third-party "
              "browser libraries).",
              "- Keep the dashboard a single <script> block with every "
              "getElementById target wired.",
              "- Keep every pytest suite green with zero skips.",
              "- Use plain, non-technical language in all user-facing "
              "labels."]
    return "\n".join(lines)


def build_report(findings, steps, prompt, stopped):
    lines = ["# Visual QA Report", "",
             "Live GUI walkthrough %s (%d step(s) planned)."
             % ("stopped early" if stopped else "complete", len(steps)), ""]
    for finding in findings:
        lines.append("## %s (%s)" % (finding["label"], finding["step"]))
        for note in finding["notes"]:
            lines.append("- " + note)
        lines.append("")
    lines += ["## UX/UI remediation prompt", "", "```", prompt, "```", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# the live walkthrough loop
# ---------------------------------------------------------------------------

def _evaluate_step(chat, step, index, total, png, elements, state):
    """One VLM evaluation with the automatic text-only image fallback."""
    messages = build_step_messages(step, index, total, png, elements)
    try:
        return parse_vlm_findings(chat(messages))
    except Exception as exc:
        if "image" not in str(exc).lower():
            return None
        state["caption"] = (str(state.get("caption", ""))
                            + " (image rejected - using text-only fallback)")
        try:
            return parse_vlm_findings(
                chat(build_fallback_messages(step, index, total, elements)))
        except Exception:
            return None


def run_visual_qa(cfg=None, root=None, url=None, browser_driver=None,
                  vision_chat=None, stop_event=None, max_steps=None):
    """Walk every GUI step, persisting live state and writing the report.

    browser_driver / vision_chat are the dependency-injection seams; the
    stop_event lets the dashboard's Stop Test control cancel mid-walk;
    max_steps bounds the walkthrough. Returns the result dict (§15.2).
    """
    root_path = Path(root) if root else ROOT
    steps = list(WALKTHROUGH_STEPS)
    if max_steps:
        steps = steps[:max(0, int(max_steps))]
    state = read_state(root_path)
    state.update({"running": True, "step": 0,
                  "caption": "Starting the live walkthrough...",
                  "screenshot": "", "cursor": None, "prompt": "",
                  "findings": [], "steps": [], "stopped": False})
    write_state(state, root_path)
    findings = []
    done = 0
    owned = browser_driver is None
    driver = browser_driver
    if owned:
        driver = default_browser_driver(url)
        try:
            if hasattr(driver, "connect"):
                driver.connect(url or "")
        except Exception as exc:
            state.update({"running": False,
                          "caption": "Could not start the live test: %s" % exc})
            write_state(state, root_path)
            return {"ok": False, "error": str(exc)}
    chat = vision_chat or (
        lambda messages: default_vision_chat(cfg, messages))
    try:
        for index, step in enumerate(steps, 1):
            if stop_event is not None and stop_event.is_set():
                state["stopped"] = True
                state["caption"] = "Stopped - the walkthrough was cancelled."
                break
            state.update({
                "step": index,
                "cursor": {"x": step["x"], "y": step["y"]},
                "caption": "Step %d/%d: Clicking '%s'..."
                           % (index, len(steps), step["label"]),
            })
            write_state(state, root_path)
            try:
                captured = driver.capture(step)
                png = captured.get("png", b"")
                elements = captured.get("elements") or []
            except Exception as exc:
                state.update({"running": False,
                              "caption": "Live test failed: %s" % exc})
                write_state(state, root_path)
                return {"ok": False, "error": str(exc)}
            state["screenshot"] = ("data:image/png;base64,"
                                   + base64.b64encode(png or b"").decode("ascii"))
            write_state(state, root_path)
            try:
                driver.click(step)
            except Exception:
                pass  # the screenshot + metadata still evaluate this step
            notes = _evaluate_step(chat, step, index, len(steps), png,
                                   elements, state)
            findings.append({"step": step["id"], "label": step["label"],
                             "notes": notes or
                             ["vision model unavailable for this step"]})
            done = index
            state["findings"] = list(findings)
            write_state(state, root_path)
    finally:
        if owned and hasattr(driver, "close"):
            try:
                driver.close()
            except Exception:
                pass
    stopped = bool(state.get("stopped"))
    prompt = build_cline_prompt(findings, steps)
    _atomic_write_text(_report_path(root_path),
                       build_report(findings, steps, prompt, stopped))
    if not stopped and done:
        state["caption"] = ("Walkthrough complete - %d step(s) reviewed."
                            % done)
    state.update({"running": False, "step": done, "prompt": prompt,
                  "findings": list(findings)})
    write_state(state, root_path)
    return {"ok": True, "steps": done, "stopped": stopped,
            "findings": findings, "prompt": prompt,
            "report": str(_report_path(root_path)),
            "state_file": str(_state_path(root_path))}
