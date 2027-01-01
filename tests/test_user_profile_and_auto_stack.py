"""T74 red suite: adaptive USER_PROFILE.md communication memory, household
profile switcher & autonomous ecosystem/stack resolution (ARCHITECTURE.md
§24, HARNESS_ARCHITECTURE.md §33).

Two-Step TDD: committed red before architect_compiler's profile IO +
signal observer + ecosystem resolver + context injection, the dashboard
profile API/UI and the .gitignore/docs entries land in the green phase.

Sections: A profile IO, B observe_user_turn_signals, C ecosystem resolver,
D context injection (Studio chat + Stage 1), E dashboard API, F UI pins,
G hygiene/docs pins. Hermetic: scripted chat seams, tmp_path only, no
network beyond the local dashboard server, no sleeps.
"""
import copy
import http.client
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import architect_compiler as ac
import config
import dashboard

ROOT = Path(__file__).resolve().parent.parent

# Synthetic machine-fact fixture (string concatenation keeps the §15.4
# hygiene literal scan clean by construction).
_RAW_HOME = "/ho" + "me/alice/private"

DENSE_TECH = (
    "The module.json manifest declares the ES module entry point and the "
    "config schema; game.settings persists every option through the "
    "server API, so the JSON payload round-trips through SQLite without "
    "any backend. The function registry then wires each class into the "
    "hook pipeline; the pytest suite covers the regex helpers and the "
    "CLI argument parser end to end."
)


def _scaffold_checks(text):
    """Every scaffold/profile document carries the four plain-English
    sections, the default comfort level and stays inside the line cap."""
    for heading in ac.USER_PROFILE_SECTIONS:
        assert heading in text
    assert "non-technical" in text
    assert len(text.splitlines()) <= ac.USER_PROFILE_MAX_LINES


# --- Section A: profile IO ---------------------------------------------------

def test_load_user_profile_missing_returns_scaffold(tmp_path):
    content = ac.load_user_profile(str(tmp_path))
    _scaffold_checks(content)
    assert (tmp_path / "USER_PROFILE.md").exists() is False


def test_save_then_load_round_trip(tmp_path):
    body = ("# USER_PROFILE\n\n## Technical Comfort Level\n"
            "guided-builder\n\n## Communication & Pacing Preferences\n"
            "- short answers first\n")
    assert ac.save_user_profile(str(tmp_path), body) is True
    loaded = ac.load_user_profile(str(tmp_path))
    assert "guided-builder" in loaded
    assert "short answers first" in loaded
    assert (tmp_path / "USER_PROFILE.md").is_file()


def test_save_user_profile_sanitizes_machine_facts(tmp_path):
    body = "## What Works Well\n- path " + _RAW_HOME + " noted\n"
    assert ac.save_user_profile(str(tmp_path), body) is True
    loaded = ac.load_user_profile(str(tmp_path))
    assert _RAW_HOME not in loaded
    assert "/home/user" in loaded  # generic token after sanitization


def test_save_user_profile_caps_at_max_lines(tmp_path):
    body = "\n".join("line %d" % i for i in range(60))
    assert ac.save_user_profile(str(tmp_path), body) is True
    saved = (tmp_path / "USER_PROFILE.md").read_text(encoding="utf-8")
    assert len(saved.splitlines()) <= ac.USER_PROFILE_MAX_LINES


def test_household_profiles_are_isolated(tmp_path):
    assert ac.save_user_profile(str(tmp_path), "family profile body\n",
                                "family") is True
    assert (tmp_path / "USER_PROFILE_family.md").is_file()
    assert ac.load_user_profile(str(tmp_path),
                                "family") == "family profile body\n"
    assert "family profile body" not in ac.load_user_profile(str(tmp_path))
    assert ac.load_user_profile(str(tmp_path), "guest").strip().startswith(
        "# USER_PROFILE")


def test_profile_name_traversal_is_rejected(tmp_path):
    for bad in ("../evil", "..", "a/b", "", None, 42, "../../etc/passwd"):
        assert ac.save_user_profile(str(tmp_path), "x\n", bad) is False
    assert sorted(p.name for p in tmp_path.iterdir()) == []
    # load falls back to the default scaffold for invalid names
    assert "Technical Comfort Level" in ac.load_user_profile(
        str(tmp_path), "../evil")


def test_normalize_profile_name():
    assert ac.normalize_profile_name("default") == "default"
    assert ac.normalize_profile_name("Family") == "family"
    assert ac.normalize_profile_name("guest-1") == "guest-1"
    for bad in ("../evil", "a b", "", None, 42, "x" * 30):
        assert ac.normalize_profile_name(bad) is None


def test_save_user_profile_never_raises(tmp_path):
    file_root = tmp_path / "not_a_dir"
    file_root.write_text("x", encoding="utf-8")
    assert ac.save_user_profile(str(file_root), "body\n") is False
    assert ac.save_user_profile(None, "body\n") is False
    assert ac.save_user_profile(str(tmp_path), None) is False
    assert ac.save_user_profile(str(tmp_path), 42) is False


def test_load_user_profile_never_raises(tmp_path):
    # a directory where the profile file should be -> OSError -> scaffold
    (tmp_path / "USER_PROFILE.md").mkdir()
    content = ac.load_user_profile(str(tmp_path))
    _scaffold_checks(content)
    assert "Technical Comfort Level" in ac.load_user_profile(None)
    assert "Technical Comfort Level" in ac.load_user_profile(
        str(tmp_path / "missing"))


def test_load_user_profile_read_failure_degrades(tmp_path, monkeypatch):
    (tmp_path / "USER_PROFILE.md").write_text("body\n", encoding="utf-8")

    def _boom(*args, **kwargs):
        raise OSError("read down")

    monkeypatch.setattr(Path, "read_text", _boom)
    assert ac.load_user_profile(str(tmp_path)) == ac.USER_PROFILE_SCAFFOLD


def test_save_user_profile_write_failure_returns_false(tmp_path, monkeypatch):
    def _boom(*args, **kwargs):
        raise OSError("write down")

    monkeypatch.setattr(ac, "atomic_write_text", _boom)
    assert ac.save_user_profile(str(tmp_path), "body\n") is False


# --- Section B: observe_user_turn_signals ------------------------------------

def test_confusion_cue_adds_friction_bullet():
    updated = ac.observe_user_turn_signals(
        "huh? what is that supposed to mean", "", None)
    assert updated is not None
    assert "confusion/friction signal" in updated
    assert "## Confusion & Friction Triggers" in updated


def test_break_this_down_cue_detected():
    updated = ac.observe_user_turn_signals(
        "can you break this down please", "plain reply", None)
    assert updated is not None
    assert "break this down" in updated.lower()
    assert "confusion/friction signal" in updated


def test_im_lost_and_too_technical_cues():
    for msg in ("I'm lost already", "this is too technical for me"):
        updated = ac.observe_user_turn_signals(msg, "", None)
        assert updated is not None, msg
        assert "confusion/friction signal" in updated


def test_terse_uncertain_after_dense_technical_turn():
    updated = ac.observe_user_turn_signals("hmm not sure", DENSE_TECH, None)
    assert updated is not None
    assert "confusion/friction signal" in updated
    # the same terse reply after a short plain turn is NOT a signal
    assert ac.observe_user_turn_signals("hmm not sure", "ok!", None) is None


def test_clarity_cue_adds_works_well_bullet():
    updated = ac.observe_user_turn_signals(
        "perfect, that makes sense", "", None)
    assert updated is not None
    assert "clarity/engagement signal" in updated
    assert "## What Works Well" in updated


def test_dedup_second_identical_signal_is_none():
    first = ac.observe_user_turn_signals("huh?", "", None)
    assert first is not None
    second = ac.observe_user_turn_signals("huh?", "", first)
    assert second is None
    assert first.count("confusion/friction signal") == 1


def test_plain_message_without_signals_returns_none():
    assert ac.observe_user_turn_signals(
        "what should the app do next?", "ok", None) is None


def test_cap_enforced_with_oldest_bullet_dropped():
    filler = "\n".join("- filler %d (confusion/friction signal)" % i
                       for i in range(28))
    base = ac.USER_PROFILE_SCAFFOLD.replace(
        "## Confusion & Friction Triggers\n- (nothing observed yet)",
        "## Confusion & Friction Triggers\n" + filler)
    assert len(base.splitlines()) == ac.USER_PROFILE_MAX_LINES
    updated = ac.observe_user_turn_signals("huh?", "", base)
    assert updated is not None
    lines = updated.splitlines()
    assert len(lines) <= ac.USER_PROFILE_MAX_LINES
    assert any("huh?" in ln for ln in lines)
    for heading in ac.USER_PROFILE_SECTIONS:
        assert heading in updated


def test_chat_fn_condenses_when_cap_reached():
    filler = "\n".join("- filler %d (confusion/friction signal)" % i
                       for i in range(38))
    base = ac.USER_PROFILE_SCAFFOLD.replace(
        "## Confusion & Friction Triggers\n- (nothing observed yet)",
        "## Confusion & Friction Triggers\n" + filler)
    calls = []

    def condense(text):
        calls.append(text)
        return ("## Technical Comfort Level\nnon-technical\n\n"
                "## Confusion & Friction Triggers\n- condensed\n")

    updated = ac.observe_user_turn_signals("huh?", "", base,
                                           chat_fn=condense)
    assert calls, "chat_fn must be consulted when the cap is exceeded"
    assert updated is not None
    assert "condensed" in updated
    assert len(updated.splitlines()) <= ac.USER_PROFILE_MAX_LINES


def test_chat_fn_failure_falls_back_to_deterministic_trim():
    filler = "\n".join("- filler %d (confusion/friction signal)" % i
                       for i in range(38))
    base = ac.USER_PROFILE_SCAFFOLD.replace(
        "## Confusion & Friction Triggers\n- (nothing observed yet)",
        "## Confusion & Friction Triggers\n" + filler)

    def broken(_text):
        raise RuntimeError("chat_fn down")

    updated = ac.observe_user_turn_signals("huh?", "", base, chat_fn=broken)
    assert updated is not None
    assert len(updated.splitlines()) <= ac.USER_PROFILE_MAX_LINES


def test_missing_section_is_appended():
    base = "# USER_PROFILE\n\n## Technical Comfort Level\nnon-technical\n"
    updated = ac.observe_user_turn_signals("too technical", "", base)
    assert updated is not None
    assert "## Confusion & Friction Triggers" in updated
    assert "too technical" in updated.lower()


def test_bullet_inserts_after_existing_bullets():
    base = ("# USER_PROFILE\n\n## Confusion & Friction Triggers\n"
            "- first thing (confusion/friction signal)\n\n"
            "## What Works Well\n- (nothing observed yet)\n")
    updated = ac.observe_user_turn_signals("huh?", "", base)
    assert updated is not None
    lines = updated.splitlines()
    i_first = next(i for i, ln in enumerate(lines) if "first thing" in ln)
    i_new = next(i for i, ln in enumerate(lines) if "huh?" in ln)
    assert i_new > i_first


def test_bullet_inserts_after_heading_for_empty_section():
    base = ("# USER_PROFILE\n\n## Confusion & Friction Triggers\n\n"
            "## What Works Well\n- (nothing observed yet)\n")
    updated = ac.observe_user_turn_signals("huh?", "", base)
    assert updated is not None
    lines = updated.splitlines()
    i_head = lines.index("## Confusion & Friction Triggers")
    assert "huh?" in lines[i_head + 1]


def test_garbage_inputs_never_raise():
    assert ac.observe_user_turn_signals(None, None, None) is None
    assert ac.observe_user_turn_signals(42, 43, 44) is None
    assert ac.observe_user_turn_signals("", "", "") is None
    out = ac.observe_user_turn_signals("huh?", None, 99)
    assert out is not None  # the scaffold base is used


# --- Section C: infer_ecosystem_and_stack ------------------------------------

def test_foundry_vtt_ecosystem():
    result = ac.infer_ecosystem_and_stack(
        "build a foundry vtt module for my tabletop game")
    assert result["ecosystem"] == "foundry-vtt"
    assert result["known"] is True
    stack = result["stack"]
    assert "module.json" in stack.get("manifest", "")
    assert "game.settings" in stack.get("settings", "")
    assert "zero backend" in stack.get("backend", "")
    assert result["signals"]


def test_browser_game_ecosystem():
    result = ac.infer_ecosystem_and_stack(
        "a mahjong tile matching browser game")
    assert result["ecosystem"] == "browser-game"
    stack = result["stack"]
    assert "localStorage" in stack.get("persistence", "")
    assert "60-30-10" in stack.get("theme", "")
    assert "Canvas" in stack.get("runtime", "")


def test_stream_tools_ecosystem():
    result = ac.infer_ecosystem_and_stack(
        "an obs vod clipper for twitch highlights")
    assert result["ecosystem"] == "stream-tools"
    stack = result["stack"]
    assert "FFmpeg" in stack.get("runtime", "")
    assert "atomic JSON" in stack.get("persistence", "")
    assert "bounded worker pool" in stack.get("workers", "")


def test_discord_bot_ecosystem():
    result = ac.infer_ecosystem_and_stack("a discord bot for my community")
    assert result["ecosystem"] == "discord-bot"
    stack = result["stack"]
    assert stack.get("runtime") == "discord.py"
    assert stack.get("persistence") == "SQLite"


def test_generic_goal_has_no_ecosystem():
    result = ac.infer_ecosystem_and_stack("a todo list app for groceries")
    assert result["ecosystem"] is None
    assert result["known"] is False
    assert result["stack"] == {}
    assert result["signals"] == []


def test_target_dir_module_json_marker(tmp_path):
    (tmp_path / "module.json").write_text("{}", encoding="utf-8")
    result = ac.infer_ecosystem_and_stack("my project",
                                          target_dir=str(tmp_path))
    assert result["ecosystem"] == "foundry-vtt"
    assert any("module.json" in s for s in result["signals"])


def test_target_dir_pyproject_discord_marker(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["discord.py>=2"]\n', encoding="utf-8")
    result = ac.infer_ecosystem_and_stack("my project",
                                          target_dir=str(tmp_path))
    assert result["ecosystem"] == "discord-bot"


def test_infer_never_raises_and_is_deterministic(tmp_path, monkeypatch):
    for goal in (None, 42, "", "discord bot"):
        first = ac.infer_ecosystem_and_stack(goal, target_dir=str(tmp_path))
        second = ac.infer_ecosystem_and_stack(goal, target_dir=str(tmp_path))
        assert first == second
        assert set(first) == {"ecosystem", "stack", "signals", "known"}
    # a broken directory scan degrades to the goal-text result, never raises

    def _boom(*args, **kwargs):
        raise OSError("iterdir down")

    monkeypatch.setattr(Path, "iterdir", _boom)
    result = ac.infer_ecosystem_and_stack("discord bot",
                                          target_dir=str(tmp_path))
    assert result["ecosystem"] == "discord-bot"  # goal-text cue still wins


# --- Section D: context injection --------------------------------------------

def _scripted_chat(monkeypatch, replies):
    """Patch the chat seam with scripted replies; record every call."""
    recorded = {"calls": 0, "messages": []}
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["calls"] += 1
        recorded["messages"].append(messages)
        idx = min(recorded["calls"] - 1, len(replies) - 1)
        return replies[idx]

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


def _seed_proj(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "ARCHITECTURE.md").write_text("# A\n## Overview\nx\n",
                                          encoding="utf-8")
    return proj


def test_user_profile_context_block_shapes(tmp_path):
    proj = _seed_proj(tmp_path)
    block = ac.user_profile_context_block(str(proj), goal_text="")
    assert "<user_profile>" in block and "</user_profile>" in block
    assert "Technical Comfort Level" in block
    assert "<ecosystem_defaults>" not in block  # no ecosystem cue
    eco = ac.user_profile_context_block(
        str(proj), goal_text="a discord bot for my community")
    assert "<ecosystem_defaults>" in eco
    assert "discord.py" in eco


def test_user_profile_context_block_non_dir(tmp_path):
    assert ac.user_profile_context_block(str(tmp_path / "missing")) == ""
    assert ac.user_profile_context_block(None) == ""
    assert ac.user_profile_context_block(42) == ""


def test_user_profile_context_block_never_raises(tmp_path, monkeypatch):
    proj = _seed_proj(tmp_path)

    def _boom(*args, **kwargs):
        raise RuntimeError("resolver down")

    monkeypatch.setattr(ac, "infer_ecosystem_and_stack", _boom)
    assert ac.user_profile_context_block(str(proj)) == ""


def test_user_profile_context_non_dir_target(tmp_path):
    assert dashboard._user_profile_context(str(tmp_path / "missing")) == ""


def test_user_profile_context_seam_never_raises(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()

    def _boom(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(ac, "user_profile_context_block", _boom)
    assert dashboard._user_profile_context(str(proj)) == ""


def test_chat_send_target_active_injects_blocks(tmp_path, monkeypatch):
    proj = _seed_proj(tmp_path)
    recorded = _scripted_chat(monkeypatch, ["done"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "a discord bot idea"}],
        target_path=str(proj))
    content = recorded["messages"][0][0]["content"]
    assert content.startswith(ac.ARCHITECT_SYSTEM_PROMPT)
    assert "<user_profile>" in content
    assert "<ecosystem_defaults>" in content
    assert "discord.py" in content


def test_chat_send_none_path_stays_byte_identical(monkeypatch):
    recorded = _scripted_chat(monkeypatch, ["done"])
    dashboard.architect_chat_send(
        [{"role": "user", "content": "a discord bot idea"}])
    system = recorded["messages"][0][0]
    assert system["content"] == ac.ARCHITECT_SYSTEM_PROMPT  # frozen pin


def test_build_architecture_prompt_extra_blocks_default_identical():
    base = ac.build_architecture_prompt("build a todo app")
    assert ac.build_architecture_prompt("build a todo app",
                                        extra_blocks="") == base
    assert ac.build_architecture_prompt("build a todo app",
                                        extra_blocks="   ") == base


def test_build_architecture_prompt_extra_blocks_appended():
    block = "<user_profile>\npreferred: short answers\n</user_profile>"
    out = ac.build_architecture_prompt("build a todo app",
                                       extra_blocks=block)
    assert block in out


def test_compile_project_forwards_extra_blocks(tmp_path):
    captured = {}

    def chat(prompt):
        captured.setdefault("prompt", prompt)
        return ""

    cfg = {"runtime": {"chat_timeout_sec": 30, "cmd_timeout_sec": 60}}
    ok, manifest, errors, written = ac.compile_project(
        cfg, [{"role": "user", "content": "build a todo app"}],
        str(tmp_path), chat,
        extra_blocks="<ecosystem_defaults>\nX\n</ecosystem_defaults>")
    assert ok is False  # the empty stage-1 reply fails the compile cleanly
    assert "<ecosystem_defaults>" in captured["prompt"]


def test_compile_project_repair_retry_carries_extra_blocks(tmp_path):
    captured = []

    def chat(prompt):
        captured.append(prompt)
        if len(captured) == 1:
            # stage 1: a markdown block missing the required sections
            return ("```markdown\n# Broken\n\n"
                    "## Overview\nonly one section\n```")
        return ""  # the heading-repair retry fails cleanly

    cfg = {"runtime": {"chat_timeout_sec": 30, "cmd_timeout_sec": 60}}
    ok, manifest, errors, written = ac.compile_project(
        cfg, [{"role": "user", "content": "build a todo app"}],
        str(tmp_path), chat,
        extra_blocks="<ecosystem_defaults>\nX\n</ecosystem_defaults>")
    assert ok is False
    assert len(captured) == 2  # stage 1 + the T56 heading-repair retry
    assert "REPAIR NOTE" in captured[1]
    assert "<ecosystem_defaults>" in captured[1]


def test_continuation_injects_profile_into_stage1(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main"],
                 ["config", "user.email", "t@t.local"],
                 ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-q", "-m", "seed"]):
        proc = subprocess.run(["git"] + args, cwd=str(repo),
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    captured = {}

    def chat(prompt):
        captured.setdefault("prompt", prompt)
        return ""

    cfg = {"runtime": {"chat_timeout_sec": 30, "cmd_timeout_sec": 60}}
    result = ac.compile_project_continuation(
        cfg, [{"role": "user", "content": "a mahjong game idea"}],
        str(repo), chat)
    assert result["ok"] is False  # the empty stage-1 reply fails cleanly
    assert "<user_profile>" in captured["prompt"]
    assert "<ecosystem_defaults>" in captured["prompt"]
    assert "localStorage" in captured["prompt"]


# --- Section E: dashboard API -------------------------------------------------

def _fake_gpu_ok(cmd, timeout=None):
    return SimpleNamespace(returncode=0, stdout="42, 1024, 12288\n",
                           stderr="")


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


@pytest.fixture
def profile_server(tmp_path):
    # AR-004: dashboard.port inside an injected configuration must be a
    # real port - the ephemeral bind stays in the explicit port=0 below.
    cfg = {"dashboard": {"host": "127.0.0.1"},
           "state_file": ".harness_state.json"}
    server = dashboard.create_server(
        cfg, host="127.0.0.1", port=0, root=tmp_path,
        gpu_runner=_fake_gpu_ok)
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


def test_api_user_profile_get_default(profile_server):
    _, port, root = profile_server
    status, headers, data = _request(port, "GET", "/api/user-profile")
    assert status == 200
    assert "application/json" in headers["content-type"]
    payload = json.loads(data)
    assert payload["ok"] is True
    assert payload["profile"] == "default"
    assert payload["exists"] is False
    assert "Technical Comfort Level" in payload["content"]
    assert (root / "USER_PROFILE.md").exists() is False  # GET never writes


def test_api_user_profile_get_returns_saved(profile_server):
    _, port, root = profile_server
    ac.save_user_profile(str(root), "## What Works Well\n- calm pacing\n")
    status, _, data = _request(port, "GET",
                               "/api/user-profile?profile=default")
    payload = json.loads(data)
    assert status == 200 and payload["exists"] is True
    assert "calm pacing" in payload["content"]


def test_api_user_profile_get_selector(profile_server):
    _, port, root = profile_server
    ac.save_user_profile(str(root), "family body\n", "family")
    status, _, data = _request(port, "GET",
                               "/api/user-profile?profile=family")
    payload = json.loads(data)
    assert status == 200 and payload["profile"] == "family"
    assert "family body" in payload["content"]


def test_api_user_profile_get_traversal_rejected(profile_server):
    _, port, _ = profile_server
    status, _, data = _request(port, "GET",
                               "/api/user-profile?profile=../../etc")
    assert status == 400
    payload = json.loads(data)
    assert payload["status"] == 400 and "error" in payload


def test_api_user_profile_post_saves(profile_server):
    _, port, root = profile_server
    status, _, data = _request(
        port, "POST", "/api/user-profile",
        body=json.dumps({"content": "guest body\n", "profile": "guest"}))
    assert status == 200
    assert json.loads(data)["ok"] is True
    assert ((root / "USER_PROFILE_guest.md").read_text(encoding="utf-8")
            == "guest body\n")


def test_api_user_profile_post_default_profile(profile_server):
    _, port, root = profile_server
    status, _, _ = _request(
        port, "POST", "/api/user-profile",
        body=json.dumps({"content": "plain body\n"}))
    assert status == 200
    assert (root / "USER_PROFILE.md").is_file()


def test_api_user_profile_post_invalid_payloads(profile_server):
    _, port, _ = profile_server
    status, _, data = _request(
        port, "POST", "/api/user-profile",
        body=json.dumps({"profile": "default"}))
    assert status == 400 and "error" in json.loads(data)
    status, _, _ = _request(
        port, "POST", "/api/user-profile",
        body=json.dumps({"content": "x", "profile": "../evil"}))
    assert status == 400
    status, _, _ = _request(
        port, "POST", "/api/user-profile",
        body=json.dumps({"content": "x", "profile": 42}))
    assert status == 400


def test_api_user_profile_post_save_failure_502(profile_server, monkeypatch):
    _, port, _ = profile_server

    def _fail(*args, **kwargs):
        return False

    monkeypatch.setattr(ac, "save_user_profile", _fail)
    status, _, data = _request(
        port, "POST", "/api/user-profile",
        body=json.dumps({"content": "x\n"}))
    assert status == 502
    assert json.loads(data)["status"] == 502


# --- Section F: UI pins --------------------------------------------------------

def test_profile_selector_present_and_wired():
    html = dashboard.index_html()
    assert 'id="user-profile-select"' in html
    for value in ("default", "family", "guest"):
        assert 'value="%s"' % value in html
    assert 'onchange="loadUserProfile(this.value)"' in html
    assert 'id="user-profile-save"' in html
    assert 'onclick="saveUserProfile()"' in html
    assert "function loadUserProfile" in html
    assert "function saveUserProfile" in html
    assert 'id="user-profile-view"' in html


def test_profile_i18n_keys_present_in_all_languages():
    for key in ("user_profile_label", "user_profile_save"):
        for lang in ("en", "de", "es"):
            assert key in dashboard.I18N_CATALOG[lang], (lang, key)
    html = dashboard.index_html()
    assert 'data-i18n="user_profile_label"' in html
    assert 'data-i18n="user_profile_save"' in html


def test_i18n_catalog_key_parity_holds():
    en = set(dashboard.I18N_CATALOG["en"])
    for lang in ("de", "es"):
        assert set(dashboard.I18N_CATALOG[lang]) == en


# --- Section G: hygiene & docs pins --------------------------------------------

def test_gitignore_covers_user_profile_files():
    entries = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "USER_PROFILE.md" in entries
    assert "USER_PROFILE_*.md" in entries


def test_docs_document_the_user_profile():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    harness_doc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(
        encoding="utf-8")
    base = (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "USER_PROFILE.md" in arch
    assert "USER_PROFILE" in harness_doc
    assert "USER_PROFILE" in base