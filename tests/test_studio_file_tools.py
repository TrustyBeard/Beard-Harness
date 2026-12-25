"""Two-step TDD suite for ticket T51 (ARCHITECTURE.md §14.6).

Committed red up front; stays red until the sandboxed Studio file-inspection
loop lands: write_guard's read-sandbox validator, the bounded
read_workspace_slice / search_workspace_text readers, the <read_request>
protocol parser + result formatter, the multi-round inspection loop inside
architect_chat_send (MAX_CHAT_READ_ROUNDS = 3, protocol blocks always
stripped from the returned reply), and the direct-structured-prompt clause
in ARCHITECT_SYSTEM_PROMPT. Loopback probes and hermetic fake seams only -
no server sleeps, no network, no real subprocesses (§6.5). The frozen
marker suites stay untouched; the target_path=None system message keeps
its byte-identical ARCHITECT_SYSTEM_PROMPT shape (§11.4).
"""
import copy
import json
import threading
import urllib.error
import urllib.request

import pytest

import architect_compiler as ac
import boa
import config
import dashboard
import write_guard


_T51_MARKER = "MARKER_T51_ALPHA"


@pytest.fixture()
def base_url(tmp_path):
    srv = dashboard.create_server("127.0.0.1", 0,
                                  cfg=copy.deepcopy(config.DEFAULT_CONFIG),
                                  root=str(tmp_path))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _request(method, url, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _seed_numbered(root, count=10):
    """A file with one marker line per 1-based line number."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "numbered.py").write_text(
        "\n".join("line-%02d" % i for i in range(1, count + 1)) + "\n",
        encoding="utf-8")
    return root


def _seed_t51_project(root):
    """A tiny project for the loop tests (mirrors the T47 fixture style)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "core.py").write_text(
        "def alpha():\n    return 1\n\n\ndef %s():\n    return 2\n"
        % _T51_MARKER, encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "notes.md").write_text(
        "# Notes\nfirst line\nsecond line\n", encoding="utf-8")
    return root


def _scripted_chat(monkeypatch, replies):
    """Patch the chat seam with scripted replies; record every call."""
    recorded = {"calls": 0, "messages": []}
    monkeypatch.setattr(dashboard, "_load_config_file",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["calls"] += 1
        recorded["messages"].append(messages)
        idx = min(recorded["calls"] - 1, len(replies) - 1)
        return replies[idx]

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


# --- T51: sandboxed read_workspace_slice --------------------------------------


def test_read_slice_exact_line_range(tmp_path):
    root = _seed_numbered(tmp_path / "proj")
    out = ac.read_workspace_slice(str(root), "numbered.py", 3, 5)
    assert out == "line-03\nline-04\nline-05"


def test_read_slice_default_range_and_clip(tmp_path):
    root = _seed_numbered(tmp_path / "proj")
    small = ac.read_workspace_slice(str(root), "numbered.py")  # default 1-200
    assert small == "\n".join("line-%02d" % i for i in range(1, 11))
    big_root = tmp_path / "big"
    big_root.mkdir()
    (big_root / "huge.py").write_text(
        "\n".join(("x" * 76 + " %04d") % i for i in range(5000)),
        encoding="utf-8")
    clipped = ac.read_workspace_slice(str(big_root), "huge.py")
    budget = (ac.READ_SLICE_CLIP[0] + len(boa.MIDDLE_SEPARATOR)
              + ac.READ_SLICE_CLIP[1])
    assert len(clipped) <= budget + 1
    assert boa.MIDDLE_SEPARATOR in clipped


def test_read_slice_blocks_traversal(tmp_path):
    root = _seed_numbered(tmp_path / "proj")
    for rel in ("../outside.py", "docs/../../outside.py", ".."):
        with pytest.raises(write_guard.WriteGuardError):
            ac.read_workspace_slice(str(root), rel)


def test_read_slice_blocks_symlink_escape(tmp_path):
    root = _seed_numbered(tmp_path / "proj")
    outside = tmp_path / "outside_secret.py"
    outside.write_text("PLACEHOLDER = 1\n", encoding="utf-8")
    (root / "link.py").symlink_to(outside)
    with pytest.raises(write_guard.WriteGuardError):
        ac.read_workspace_slice(str(root), "link.py")


def test_read_slice_blocks_secrets_git_venv(tmp_path):
    root = _seed_numbered(tmp_path / "proj")
    for rel in (".env", ".env.local", "server.key", "cert.pem",
                "harness_config.json", ".git/config", ".venv/lib.py"):
        with pytest.raises(write_guard.WriteGuardError):
            ac.read_workspace_slice(str(root), rel)


def test_read_slice_blocks_absolute_missing_malformed(tmp_path):
    root = _seed_numbered(tmp_path / "proj")
    with pytest.raises(write_guard.WriteGuardError):
        ac.read_workspace_slice(str(root), "/etc/passwd")
    with pytest.raises(write_guard.WriteGuardError):
        ac.read_workspace_slice(str(root), "missing.py")
    with pytest.raises(ValueError):
        ac.read_workspace_slice(str(root), "numbered.py", 5, 3)
    with pytest.raises(ValueError):
        ac.read_workspace_slice(str(root), "numbered.py", 0, 5)
    with pytest.raises(write_guard.WriteGuardError):
        ac.read_workspace_slice(str(tmp_path / "nodir"), "x.py")
    with pytest.raises(write_guard.WriteGuardError):
        ac.read_workspace_slice(str(root), "")
    with pytest.raises(ValueError):
        ac.read_workspace_slice(str(root), "numbered.py", "abc", 5)


# --- T51: sandboxed search_workspace_text --------------------------------------


def test_search_finds_symbol_and_bounds_hits(tmp_path):
    root = _seed_t51_project(tmp_path / "proj")
    hits = ac.search_workspace_text(str(root), _T51_MARKER)
    assert hits
    assert any(h.startswith("core.py:5:") for h in hits)
    assert _T51_MARKER in hits[0]
    needle_root = tmp_path / "needle"
    needle_root.mkdir()
    (needle_root / "many.py").write_text(
        "\n".join("needle %02d" % i for i in range(30)), encoding="utf-8")
    (needle_root / "z.py").write_text("needle extra\n", encoding="utf-8")
    capped = ac.search_workspace_text(str(needle_root), "needle", max_hits=5)
    assert len(capped) == 5


def test_search_skips_git_venv_secrets_binary_large(tmp_path):
    root = _seed_t51_project(tmp_path / "proj")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("url = " + _T51_MARKER + "\n",
                                          encoding="utf-8")
    (root / ".venv").mkdir()
    (root / ".venv" / "lib.py").write_text(_T51_MARKER + "\n", encoding="utf-8")
    (root / ".env").write_text(_T51_MARKER + "\n", encoding="utf-8")
    (root / "binary.py").write_bytes(b"\x00" + _T51_MARKER.encode())
    big = "y" * (1024 * 1024 + 100)
    (root / "big.py").write_text(big + "\n" + _T51_MARKER + "\n",
                                 encoding="utf-8")
    outside_marker = tmp_path / "outside_marker.py"
    outside_marker.write_text(_T51_MARKER + "\n", encoding="utf-8")
    (root / "link2.py").symlink_to(outside_marker)
    (root / "noperm.py").write_text(_T51_MARKER + "\n", encoding="utf-8")
    (root / "noperm.py").chmod(0)
    hits = ac.search_workspace_text(str(root), _T51_MARKER)
    assert hits == ["core.py:5: def %s():" % _T51_MARKER]


def test_search_invalid_target_and_empty_pattern(tmp_path):
    root = _seed_t51_project(tmp_path / "proj")
    with pytest.raises(write_guard.WriteGuardError):
        ac.search_workspace_text(str(tmp_path / "nonexistent"), "x")
    with pytest.raises(write_guard.WriteGuardError):
        ac.search_workspace_text(str(root), "")
    with pytest.raises(write_guard.WriteGuardError):
        ac.search_workspace_text(str(root), "   ")
    ok_hits = ac.search_workspace_text(str(root), _T51_MARKER, max_hits="bad")
    assert isinstance(ok_hits, list)


# --- T51: protocol parser + result formatter ------------------------------------


def test_extract_and_format_helpers(tmp_path):
    req = '<read_request>{"files": ["a.py:1-2"], "grep": "sym"}</read_request>'
    assert ac.extract_read_request(req) == {"files": ["a.py:1-2"], "grep": "sym"}
    assert ac.extract_read_request("plain text") is None
    assert ac.extract_read_request(None) is None
    assert ac.extract_read_request(
        "<read_request>not json{</read_request>") is None
    assert ac.extract_read_request(
        '<read_request>{"note": "no tools"}</read_request>') is None
    assert ac.extract_read_request("<read_request></read_request>") is None
    assert ac.extract_read_request(
        "<read_request>[1, 2]</read_request>") is None
    empty = ac.format_read_result_block({"files": [], "grep": ""},
                                        "nonexistent-x")
    assert "no readable content" in empty
    failed = ac.format_read_result_block({"files": [], "grep": "x"},
                                         "nonexistent-x")
    assert "grep failed" in failed


# --- T51: the multi-round read-only inspection loop ------------------------------


def test_chat_read_request_loop_injects_real_content(monkeypatch, tmp_path):
    proj = _seed_numbered(tmp_path / "proj")
    req = '<read_request>{"files": ["numbered.py:3-5"]}</read_request>'
    recorded = _scripted_chat(monkeypatch, [
        "Let me check. " + req,
        "Grounded: the lines are line-03 through line-05.",
    ])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "what do lines 3-5 say?"}],
        target_path=str(proj))
    assert out == "Grounded: the lines are line-03 through line-05."
    assert recorded["calls"] == 2  # initial + one inspection round
    second = recorded["messages"][1]
    assert [m["role"] for m in second] == [
        "system", "user", "assistant", "user"]
    joined = "\n".join(str(m.get("content", "")) for m in second)
    assert "<workspace_read_result>" in joined
    assert "line-03" in joined and "line-05" in joined
    assert "numbered.py" in joined


def test_chat_read_request_round_cap(monkeypatch, tmp_path):
    proj = _seed_numbered(tmp_path / "proj")
    req = '<read_request>{"files": ["numbered.py:1-2"]}</read_request>'
    recorded = _scripted_chat(monkeypatch, [req])  # always requests again
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "go"}], target_path=str(proj))
    assert ac.MAX_CHAT_READ_ROUNDS == 3
    assert recorded["calls"] == 4  # initial + exactly 3 rounds
    assert "<read_request" not in out  # protocol never leaks to the user


def test_chat_grep_request_feeds_search_results(monkeypatch, tmp_path):
    proj = _seed_t51_project(tmp_path / "proj")
    req = '<read_request>{"grep": "%s"}</read_request>' % _T51_MARKER
    recorded = _scripted_chat(monkeypatch, ["check " + req, "done"])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "find it"}], target_path=str(proj))
    assert out == "done"
    joined = "\n".join(str(m.get("content", "")) for m in recorded["messages"][1])
    assert _T51_MARKER in joined
    assert "core.py:" in joined


def test_chat_refused_read_feeds_error_note(monkeypatch, tmp_path):
    proj = _seed_t51_project(tmp_path / "proj")
    (proj / ".env").write_text("PLACEHOLDER=1\n", encoding="utf-8")
    req = '<read_request>{"files": [".env:1-1"]}</read_request>'
    recorded = _scripted_chat(monkeypatch, ["check " + req, "ok"])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "x"}], target_path=str(proj))
    assert out == "ok"
    assert recorded["calls"] == 2
    joined = "\n".join(str(m.get("content", "")) for m in recorded["messages"][1])
    assert "<workspace_read_result>" in joined
    assert ".env" in joined  # the refusal note names the protected path


def test_chat_read_result_notes_bad_entries(monkeypatch, tmp_path):
    proj = _seed_numbered(tmp_path / "proj")
    req = ('<read_request>{"files": ["numbered.py:bad", "", '
           '"numbered.py:9-10"], "grep": "nomatchsymbol"}</read_request>')
    recorded = _scripted_chat(monkeypatch, ["check " + req, "done"])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "x"}], target_path=str(proj))
    assert out == "done"
    joined = "\n".join(str(m.get("content", "")) for m in recorded["messages"][1])
    assert "empty path" in joined
    assert "bad line range" in joined
    assert "no matches" in joined
    assert "line-09" in joined


def test_chat_no_target_backward_compatible(monkeypatch, tmp_path):
    req = '<read_request>{"files": ["x.py:1-1"]}</read_request>'
    recorded = _scripted_chat(monkeypatch, ["plain " + req, "never"])
    out = dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert recorded["calls"] == 1  # no workspace, no loop - ever
    assert out == "plain"  # protocol block stripped, rest preserved
    system = recorded["messages"][0][0]
    assert system["role"] == "system"
    assert system["content"] == ac.ARCHITECT_SYSTEM_PROMPT  # byte-exact pin
    # A non-directory target keeps the same frozen shape.
    recorded2 = _scripted_chat(monkeypatch, ["plain", "never"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}],
        target_path=str(tmp_path / "nonexistent"))
    assert recorded2["calls"] == 1
    assert recorded2["messages"][0][0]["content"] == ac.ARCHITECT_SYSTEM_PROMPT


# --- T51: prompt pieces (conditional block + constant clause) -------------------


def test_chat_file_tools_prompt_when_target_active(monkeypatch, tmp_path):
    proj = _seed_numbered(tmp_path / "proj")
    recorded = _scripted_chat(monkeypatch, ["reply"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}], target_path=str(proj))
    content = recorded["messages"][0][0]["content"]
    assert content.startswith(ac.ARCHITECT_SYSTEM_PROMPT)  # T47 startswith pin
    assert "<file_inspection_tools>" in content
    assert "<read_request>" in content
    # A raising protocol-block builder degrades to the frozen shape.
    def boom():
        raise RuntimeError("boom")
    monkeypatch.setattr(ac, "file_tools_prompt_block", boom)
    recorded3 = _scripted_chat(monkeypatch, ["reply"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}], target_path=str(proj))
    assert ("<file_inspection_tools>"
            not in recorded3["messages"][0][0]["content"])


def test_direct_spec_clause_in_constant():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "structured specification" in low
    assert "scope files" in low
    assert "milestones" in low
    assert "framing lines" in low
    # Frozen pins must survive the additive clause verbatim.
    assert "never jump to a finished specification" in low
    assert prompt.index("clarifying") < prompt.index(ac.CONSENSUS_OPENING)
    assert prompt.index(ac.CONSENSUS_OPENING) < prompt.index(ac.CONSENSUS_CLOSING)


# --- T51: route end-to-end -------------------------------------------------------


def test_chat_route_end_to_end_with_read_request(monkeypatch, base_url,
                                                 tmp_path):
    proj = _seed_numbered(tmp_path / "proj")
    req = '<read_request>{"files": ["numbered.py:1-3"]}</read_request>'
    _scripted_chat(monkeypatch, ["check " + req, "route grounded"])
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200 and body == {"reply": "route grounded"}


# --- Green control pin: the frozen prompt pins survive ----------------------------


def test_existing_prompt_pins_survive():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert "Systems Architect" in prompt
    assert ac.CONSENSUS_OPENING in prompt
    assert ac.CONSENSUS_CLOSING in prompt
    low = prompt.lower()
    assert "clarifying questions" in low
    assert "2-3" in prompt
    assert "each turn" in low
    assert "who uses it" in low
    assert "inputs and outputs" in low
    assert "constraints" in low