"""Two-step TDD suite for T25 (ARCHITECTURE.md §11.5) - committed red up-front;
stays red until the T24 page rewrite lands the single wired <script> block.

Parses the single <script> block of dashboard.index_html() and asserts the
frontend is fully wired: (a) getElementById <-> id=, (b) onclick <-> function
definitions, (c) fetch('/api/...') <-> real routes (static route literals plus
live loopback probes with the frontend's HTTP method - no 404/405 mismatches),
and (d) no unescaped literal newline inside any single- or double-quoted JS
string literal (mini-lexer). Loopback only; no real sleeps; tmp_path fixtures.
"""
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import dashboard

SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)
FETCH_RE = re.compile(r"fetch\(\s*['\"](/api/[^'\"]*)['\"]")
# Route literal class includes '-' since v3.3 (T31): hyphenated routes such
# as /api/architect/detect-self must still map to a registered literal.
ROUTE_LITERAL_RE = re.compile(r"[\"'](/api/[a-z/-]+)[\"']")


def _script_block():
    html = dashboard.index_html()
    blocks = SCRIPT_RE.findall(html)
    assert len(blocks) == 1, (
        "index_html must contain exactly one <script> block, found %d" % len(blocks))
    return blocks[0], html


def _fetch_calls(script):
    """[(route_path, method, raw_literal)] for every fetch('/api/...') in JS."""
    calls = []
    for m in FETCH_RE.finditer(script):
        window = script[m.end():m.end() + 160]
        method = "POST" if re.search(r"method\s*:\s*['\"]POST['\"]", window) else "GET"
        calls.append((m.group(1).split("?", 1)[0], method, m.group(1)))
    return calls


def _known_routes():
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    return set(ROUTE_LITERAL_RE.findall(src))


def _js_string_newline_violations(script):
    """Mini-lexer: positions of literal newlines inside quoted JS strings.

    Skips // and /* */ comments; treats backslash escapes (including the
    line-continuation backslash-newline) as escaped; flags a violation when
    a raw newline is hit while inside a single- or double-quoted literal.
    """
    violations = []
    i = 0
    n = len(script)
    line = 1
    while i < n:
        ch = script[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch == "/" and i + 1 < n and script[i + 1] == "/":
            while i < n and script[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and script[i + 1] == "*":
            i += 2
            while i + 1 < n and not (script[i] == "*" and script[i + 1] == "/"):
                if script[i] == "\n":
                    line += 1
                i += 1
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            start_line = line
            i += 1
            while i < n:
                c = script[i]
                if c == "\\":
                    if i + 1 < n and script[i + 1] == "\n":
                        line += 1  # legal line continuation
                    i += 2
                    continue
                if c == "\n":
                    violations.append((quote, start_line))
                    break
                if c == quote:
                    i += 1
                    break
                i += 1
            continue
        i += 1
    return violations
def test_single_script_block():
    html = dashboard.index_html()
    assert html.count("<script>") == 1
    assert html.count("</script>") == 1
    _script_block()  # extraction succeeds


def test_getelementbyid_targets_exist():
    script, html = _script_block()
    ids_used = set(re.findall(r"getElementById\(\s*['\"]([\w-]+)['\"]\s*\)", script))
    assert ids_used, "expected the page to use getElementById"
    ids_defined = set(re.findall(r"\bid=\"([\w-]+)\"", html))
    missing = ids_used - ids_defined
    assert not missing, "getElementById targets without matching id=: %s" % sorted(missing)


def test_onclick_handlers_defined():
    script, html = _script_block()
    handlers = set()
    for attr in re.findall(r"onclick=\"([^\"]*)\"", html):
        handlers.update(re.findall(r"(\w+)\s*\(", attr))
    assert handlers, "expected the page to wire onclick handlers"
    defined = set(re.findall(r"function\s+(\w+)\s*\(", script))
    missing = handlers - defined
    assert not missing, "onclick handlers without function definitions: %s" % sorted(missing)


def test_fetch_urls_map_to_real_routes():
    script, _html = _script_block()
    known = _known_routes()
    calls = _fetch_calls(script)
    assert calls, "expected the page to fetch /api/... routes"
    for route, _method, raw in calls:
        assert route in known, "fetch(%r) target %s is not a registered route" % (raw, route)


def test_fetch_routes_probe_live(tmp_path, monkeypatch):
    (tmp_path / "tasks.json").write_text(json.dumps({"tickets": []}), encoding="utf-8")
    (tmp_path / "MORNING_REPORT.md").write_text("# Morning Report\n", encoding="utf-8")
    (tmp_path / "app.log").write_text("line\n", encoding="utf-8")
    monkeypatch.setattr(dashboard, "architect_chat_send", lambda *a, **k: "ok")
    monkeypatch.setattr(dashboard, "architect_compile", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(dashboard, "spawn_queue_runner", lambda: None)
    srv = dashboard.create_server("127.0.0.1", 0, root=str(tmp_path))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        port = srv.server_address[1]
        script, _html = _script_block()
        for route, method, raw in _fetch_calls(script):
            full = "http://127.0.0.1:%d%s" % (port, raw)
            data = json.dumps({}).encode("utf-8") if method == "POST" else None
            req = urllib.request.Request(full, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    status = resp.status
            except urllib.error.HTTPError as exc:
                status = exc.code
            assert status not in (404, 405), (
                "%s %s -> %s (route/method mismatch)" % (method, raw, status))
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_no_unescaped_newlines_in_js_strings():
    script, _html = _script_block()
    violations = _js_string_newline_violations(script)
    assert not violations, (
        "unescaped newline inside JS string literal at (quote, line): %s" % violations)


# --- T34: multi-turn chat UI contract (ARCHITECTURE.md section 14.3) ---------
# Append-only guards; the existing checks above stay untouched.

def _js_fn(script, name):
    """Body of a top-level (optionally async) function closing at column 0."""
    m = re.search(r"(?:async\s+)?function\s+" + re.escape(name)
                  + r"\(\)\s*\{(.*?)\n\}", script, re.DOTALL)
    assert m, "function %s not found in the script block" % name
    return m.group(1)


def test_chat_controls_live_outside_wiped_container():
    html = dashboard.index_html()
    start = html.rindex("<div", 0, html.index('id="chat-messages"'))
    depth = 0
    close_pos = None
    for m in re.finditer(r"<div\b|</div>", html[start:]):
        depth += -1 if m.group(0) == "</div>" else 1
        if depth == 0:
            close_pos = start + m.end()
            break
    assert close_pos is not None, "#chat-messages never closes"
    for control in ("consensus-notice", "chat-thinking", "chat-role", "chat-input"):
        assert 'id="%s"' % control in html, "missing control #%s" % control
        pos = html.index('id="%s"' % control)
        assert pos > close_pos, (
            "#%s lives inside #chat-messages; renderChat() wipes the "
            "container on every reply (section 14.3 guard)" % control)


def test_chat_input_is_textarea_with_shift_enter_guard():
    html = dashboard.index_html()
    assert 'id="chat-input" type="text"' not in html
    m = re.search(r"<textarea[^>]*id=\"chat-input\"[^>]*>", html)
    assert m, "chat input must be a <textarea> so Shift+Enter can insert newlines"
    tag = m.group(0)
    assert "event.shiftKey" in tag
    assert "event.preventDefault()" in tag
    assert "sendChat()" in tag


def test_thinking_indicator_present_and_wired():
    html = dashboard.index_html()
    assert 'id="chat-thinking"' in html
    assert "Thinking..." in html
    script, _html = _script_block()
    body = _js_fn(script, "sendChat")
    assert 'getElementById("chat-thinking")' in body
    assert "display" in body


def test_send_chat_appends_multiturn_history_without_reset():
    script, _html = _script_block()
    # Declaration + clearChat are the only resets; sendChat never resets.
    assert script.count("chatHistory = []") == 2
    body = _js_fn(script, "sendChat")
    assert "chatHistory = []" not in body
    assert body.count("chatHistory.push") >= 2
    assert "input.disabled" not in body
    assert "input.focus()" in body


def test_compile_sends_full_multiturn_transcript():
    script, _html = _script_block()
    body = _js_fn(script, "compileProject")
    assert "chatHistory.map" in body
    assert 'm.role + ": " + m.content' in body
    assert '.join("\\n")' in body
    send = _js_fn(script, "sendChat")
    assert "{messages: chatHistory}" in send