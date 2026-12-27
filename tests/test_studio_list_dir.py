"""Two-step TDD suite for ticket T82 (ARCHITECTURE.md §32).

Committed red up front; stays red until the Studio workspace directory
enumeration tool lands: architect_compiler.list_project_dir (total,
never-raising, sandbox-contained single-level listing), the
<list_dir path="..."/> protocol tag (extract_list_dir_request +
format_list_dir_result_block), the file_tools_prompt_block documentation,
strip_read_request tag stripping, _DISTILL_NOISE_RES coverage, and the
list_dir dispatch branch inside the architect_chat_send inspection loop
(<read_request> keeps precedence; MAX_CHAT_READ_ROUNDS and the frozen
T51 pins stay byte-compatible). Loopback probes and hermetic fake seams
only - no server sleeps, no network, no real subprocesses (§6.5).
"""
import copy
import json
import os
import threading
import urllib.error
import urllib.request

import pytest

import architect_compiler as ac
import config
import dashboard
import write_guard


_T82_MARKER = "MARKER_T82_BETA"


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


def _seed_t82_project(root):
    """A tiny project for the listing tests (mirrors the T51 fixture style)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "prompts").mkdir()
    (root / "prompts" / "system.txt").write_text("be kind\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print(1)\n", encoding="utf-8")
    (root / "core.py").write_text("VALUE = 7\n", encoding="utf-8")
    (root / "README.md").write_text("# Hi\n", encoding="utf-8")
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


# --- T82: list_project_dir units -------------------------------------------------


def test_list_dir_root_shows_dirs_and_files_with_sizes(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    out = ac.list_project_dir(str(root))
    assert out == ("prompts/\nsrc/\n"
                   "core.py (10 bytes)\nREADME.md (5 bytes)")
    assert "prompts/" in out  # user folders stay visible


def test_list_dir_subdirectory_and_nested_paths(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    assert (ac.list_project_dir(str(root), "prompts")
            == "system.txt (8 bytes)")
    assert ac.list_project_dir(str(root), "src") == "app.py (9 bytes)"
    (root / "docs").mkdir()
    (root / "docs" / "sub").mkdir()
    (root / "docs" / "sub" / "deep.md").write_text("deep\n", encoding="utf-8")
    assert (ac.list_project_dir(str(root), "docs/sub")
            == "deep.md (5 bytes)")
    assert (ac.list_project_dir(str(root), ".")
            == ac.list_project_dir(str(root)))


def test_list_dir_skips_noisy_internals_and_secrets(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    noisy = (".git", ".venv", "venv", "node_modules", "__pycache__",
             ".worktrees", ".harness_backups")
    for name in noisy:
        (root / name).mkdir()
        (root / name / (_T82_MARKER + ".txt")).write_text("x\n",
                                                          encoding="utf-8")
    (root / ".env").write_text(_T82_MARKER + "=1\n", encoding="utf-8")
    (root / "server.key").write_text(_T82_MARKER + "\n", encoding="utf-8")
    out = ac.list_project_dir(str(root))
    for name in noisy + (".env", "server.key"):
        assert name not in out
    assert _T82_MARKER not in out
    assert "prompts/" in out and "core.py" in out


def test_list_dir_bounds_max_entries(tmp_path):
    root = tmp_path / "many"
    root.mkdir()
    for i in range(150):
        (root / ("f%03d.py" % i)).write_text("x\n", encoding="utf-8")

    def _entries(out):
        return [ln for ln in out.splitlines() if not ln.startswith("+")]

    default = ac.list_project_dir(str(root))
    assert len(_entries(default)) == 100
    assert "+ 50 more entries (capped at 100)" in default
    small = ac.list_project_dir(str(root), max_entries=5)
    assert len(_entries(small)) == 5
    assert "+ 145 more entries (capped at 5)" in small
    bad = ac.list_project_dir(str(root), max_entries="bad")
    assert len(_entries(bad)) == 100
    one = ac.list_project_dir(str(root), max_entries=0)
    assert len(_entries(one)) == 1
    assert "+ 149 more entries (capped at 1)" in one


def test_list_dir_blocks_traversal_and_absolute_never_raises(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    (root / "docs").mkdir()
    for rel in ("../outside", "docs/../../x", "..", "/etc", "a/../../b"):
        out = ac.list_project_dir(str(root), rel)
        assert isinstance(out, str)
        assert "could not list" in out
        assert _T82_MARKER not in out


def test_list_dir_blocks_symlink_escape(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / (_T82_MARKER + ".txt")).write_text("x\n", encoding="utf-8")
    (root / "link").symlink_to(outside, target_is_directory=True)
    out = ac.list_project_dir(str(root), "link")
    assert isinstance(out, str)
    assert "could not list" in out and _T82_MARKER not in out
    # The symlink itself stays visible at the root level (never traversed).
    assert "link/" in ac.list_project_dir(str(root))


def test_list_dir_never_raises_on_bad_inputs(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    missing = ac.list_project_dir(str(tmp_path / "nonexistent"))
    assert "could not list" in missing
    assert "could not list" in ac.list_project_dir(None)
    assert "could not list" in ac.list_project_dir("")
    root_out = ac.list_project_dir(str(root))
    assert ac.list_project_dir(str(root), "") == root_out
    assert ac.list_project_dir(str(root), "   ") == root_out
    not_dir = ac.list_project_dir(str(root), "core.py")
    assert "could not list" in not_dir and "not a directory" in not_dir


def test_list_dir_never_raises_when_sandbox_or_scan_explodes(tmp_path,
                                                             monkeypatch):
    root = _seed_t82_project(tmp_path / "proj")
    real_validator = write_guard.safe_workspace_read_path

    def validator_boom(target_dir, rel_path):
        raise RuntimeError("validator down")

    monkeypatch.setattr(write_guard, "safe_workspace_read_path",
                        validator_boom)
    out = ac.list_project_dir(str(root), "prompts")
    assert "could not list" in out and "validator down" in out

    monkeypatch.setattr(write_guard, "safe_workspace_read_path",
                        real_validator)

    def scan_boom(_path):
        raise OSError("scan failed")

    monkeypatch.setattr(os, "scandir", scan_boom)
    out2 = ac.list_project_dir(str(root))
    assert "could not list" in out2 and "scan failed" in out2


def test_list_dir_sorted_dirs_first_case_insensitive(tmp_path):
    root = tmp_path / "sort"
    root.mkdir()
    (root / "Zeta").mkdir()
    (root / "alpha").mkdir()
    (root / "1numeric.txt").write_text("n\n", encoding="utf-8")
    (root / "apple.py").write_text("a\n", encoding="utf-8")
    (root / "Beta.txt").write_text("b\n", encoding="utf-8")
    out = ac.list_project_dir(str(root))
    assert out == ("alpha/\nZeta/\n1numeric.txt (2 bytes)\n"
                   "apple.py (2 bytes)\nBeta.txt (2 bytes)")


def test_list_dir_empty_directory_note(tmp_path):
    root = tmp_path / "empty_root"
    (root / "emptydir").mkdir(parents=True)
    assert ac.list_project_dir(str(root), "emptydir") == "(empty directory)"
    assert (ac.list_project_dir(str(root / "emptydir"))
            == "(empty directory)")


def test_list_dir_dangling_symlink_renders_size_unknown(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "broken.py").symlink_to(tmp_path / "missing_target.py")
    out = ac.list_project_dir(str(root))
    assert "broken.py (size unknown)" in out


# --- T82: <list_dir> protocol parser ---------------------------------------------


def test_extract_list_dir_request_shapes():
    assert ac.extract_list_dir_request('<list_dir path="prompts"/>') == "prompts"
    assert ac.extract_list_dir_request('<list_dir path="src">') == "src"
    assert ac.extract_list_dir_request('<list_dir  path = "a b" />') == "a b"
    assert (ac.extract_list_dir_request(
        '<list_dir path="docs/x"></list_dir>') == "docs/x")
    assert ac.extract_list_dir_request('<list_dir path=""/>') == "."
    assert ac.extract_list_dir_request('<list_dir path="   "/>') == "."
    assert (ac.extract_list_dir_request(
        '<list_dir path="a"/><list_dir path="b"/>') == "a")  # first wins
    assert ac.extract_list_dir_request("<list_dir>root</list_dir>") is None
    assert ac.extract_list_dir_request("<list_dir path=prompts/>") is None
    assert ac.extract_list_dir_request("plain text") is None
    assert ac.extract_list_dir_request("") is None
    assert ac.extract_list_dir_request(None) is None
    assert ac.extract_list_dir_request(42) is None


def test_format_list_dir_result_block_wraps_listing(tmp_path):
    root = _seed_t82_project(tmp_path / "proj")
    block = ac.format_list_dir_result_block("prompts", str(root))
    assert "<workspace_read_result>" in block
    assert '<dir path="prompts">' in block
    assert "system.txt (8 bytes)" in block
    assert block.endswith("Continue with your final answer grounded in "
                          "these excerpts.")
    refused = ac.format_list_dir_result_block("../escape", str(root))
    assert "could not list" in refused
    assert "<workspace_read_result>" in refused


# --- T82: the <list_dir> inspection loop rounds ------------------------------------


def test_chat_list_dir_round_injects_listing(monkeypatch, tmp_path):
    proj = _seed_t82_project(tmp_path / "proj")
    recorded = _scripted_chat(monkeypatch, [
        'Let me look. <list_dir path="prompts"/>',
        "Grounded: the prompts folder holds system.txt.",
    ])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "what is in prompts?"}],
        target_path=str(proj))
    assert out == "Grounded: the prompts folder holds system.txt."
    assert recorded["calls"] == 2  # initial + one listing round
    second = recorded["messages"][1]
    assert [m["role"] for m in second] == [
        "system", "user", "assistant", "user"]
    joined = "\n".join(str(m.get("content", "")) for m in second)
    assert "<workspace_read_result>" in joined
    assert '<dir path="prompts">' in joined
    assert "system.txt (8 bytes)" in joined


def test_chat_list_dir_round_cap_and_no_leak(monkeypatch, tmp_path):
    proj = _seed_t82_project(tmp_path / "proj")
    tag = '<list_dir path="."/>'
    recorded = _scripted_chat(monkeypatch, [tag])  # always lists again
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "go"}], target_path=str(proj))
    assert ac.MAX_CHAT_READ_ROUNDS == 3
    assert recorded["calls"] == 4  # initial + exactly 3 rounds
    assert "<list_dir" not in out  # protocol never leaks to the user


def test_chat_list_dir_refused_feeds_error_note(monkeypatch, tmp_path):
    proj = _seed_t82_project(tmp_path / "proj")
    recorded = _scripted_chat(monkeypatch, [
        'check <list_dir path="../escape"/>',
        "ok - staying inside the workspace.",
    ])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "x"}], target_path=str(proj))
    assert out == "ok - staying inside the workspace."
    assert recorded["calls"] == 2
    joined = "\n".join(str(m.get("content", ""))
                       for m in recorded["messages"][1])
    assert "<workspace_read_result>" in joined
    assert "could not list" in joined  # the note feeds self-correction


def test_chat_read_request_keeps_precedence_over_list_dir(monkeypatch,
                                                          tmp_path):
    proj = _seed_t82_project(tmp_path / "proj")
    (proj / "numbered.py").write_text(
        "\n".join("line-%02d" % i for i in range(1, 6)) + "\n",
        encoding="utf-8")
    req = '<read_request>{"files": ["numbered.py:1-2"]}</read_request>'
    recorded = _scripted_chat(monkeypatch, [
        req + ' <list_dir path="src"/>',  # both tags: read_request wins
        '<list_dir path="src"/>',         # next round lists the folder
        "done",
    ])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "x"}], target_path=str(proj))
    assert out == "done"
    assert recorded["calls"] == 3
    first = "\n".join(str(m.get("content", ""))
                      for m in recorded["messages"][1])
    assert "line-01" in first and "line-02" in first
    assert '<dir path="src">' not in first  # list_dir waits for round 2
    second = "\n".join(str(m.get("content", ""))
                       for m in recorded["messages"][2])
    assert '<dir path="src">' in second
    assert "app.py" in second
    assert "<list_dir" not in out and "<read_request" not in out


def test_chat_list_dir_stripped_without_target(monkeypatch, tmp_path):
    recorded = _scripted_chat(monkeypatch, [
        'plain <list_dir path="x"/>tail', "never"])
    out = dashboard.architect_chat_send([{"role": "user", "content": "hi"}])
    assert recorded["calls"] == 1  # no workspace, no loop - ever
    assert out == "plain tail"  # tag stripped, surrounding text preserved
    assert (recorded["messages"][0][0]["content"]
            == ac.ARCHITECT_SYSTEM_PROMPT)


def test_chat_file_tools_prompt_documents_list_dir(monkeypatch, tmp_path):
    proj = _seed_t82_project(tmp_path / "proj")
    recorded = _scripted_chat(monkeypatch, ["reply"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}], target_path=str(proj))
    content = recorded["messages"][0][0]["content"]
    assert content.startswith(ac.ARCHITECT_SYSTEM_PROMPT)  # T47 pin
    assert "<file_inspection_tools>" in content
    assert "<read_request>" in content  # frozen T51 substring
    assert "<list_dir" in content       # T82 documentation

    def boom():
        raise RuntimeError("boom")

    monkeypatch.setattr(ac, "file_tools_prompt_block", boom)
    recorded3 = _scripted_chat(monkeypatch, ["reply"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}], target_path=str(proj))
    assert ("<file_inspection_tools>"
            not in recorded3["messages"][0][0]["content"])


def test_chat_route_end_to_end_with_list_dir(monkeypatch, base_url,
                                             tmp_path):
    proj = _seed_t82_project(tmp_path / "proj")
    _scripted_chat(monkeypatch, [
        'see <list_dir path="src"/>', "route grounded"])
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200 and body == {"reply": "route grounded"}


# --- Green control pins: frozen T51 contract + distill noise ------------------------


def test_t51_read_request_contract_untouched():
    req = ('<read_request>{"files": ["a.py:1-2"], "grep": '
           '"sym"}</read_request>')
    assert ac.extract_read_request(req) == {"files": ["a.py:1-2"],
                                            "grep": "sym"}
    assert ac.extract_read_request("plain text") is None
    assert ac.extract_read_request(None) is None
    assert (ac.extract_read_request(
        '<read_request>{"note": "no tools"}</read_request>') is None)
    assert ac.strip_read_request("plain text") == "plain text"
    assert ac.strip_read_request(None) is None


def test_t51_read_loop_still_injects_content(monkeypatch, tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "numbered.py").write_text(
        "\n".join("line-%02d" % i for i in range(1, 6)) + "\n",
        encoding="utf-8")
    req = '<read_request>{"files": ["numbered.py:3-4"]}</read_request>'
    recorded = _scripted_chat(monkeypatch, ["check " + req, "grounded"])
    out = dashboard.architect_chat_send(
        [{"role": "user", "content": "x"}], target_path=str(root))
    assert out == "grounded"
    assert recorded["calls"] == 2
    joined = "\n".join(str(m.get("content", ""))
                       for m in recorded["messages"][1])
    assert "<workspace_read_result>" in joined
    assert "line-03" in joined


def test_distill_noise_covers_list_dir_chatter():
    conv = [
        {"role": "user", "content": "I want a CLI todo app"},
        {"role": "assistant",
         "content": 'I will <list_dir path="src"/> and inspect app.py.'},
        {"role": "assistant",
         "content": "list_project_dir shows app.py with 12 lines."},
        {"role": "assistant", "content": "- core.py defines VALUE = 7"},
    ]
    out = ac.distill_approved_plan(conv)
    assert "list_dir" not in out
    assert "list_project_dir" not in out
    assert "core.py" in out


def test_list_dir_constants_and_prompt_block():
    assert ac.LIST_DIR_DEFAULT_ENTRIES == 100
    for noisy in (".git", ".venv", "venv", "node_modules", "__pycache__",
                  ".worktrees", ".harness_backups"):
        assert noisy in ac.LIST_DIR_SKIP_NAMES
    block = ac.file_tools_prompt_block()
    assert "<file_inspection_tools>" in block
    assert "<read_request>" in block
    assert "<list_dir" in block