"""Two-step TDD suite for ticket T54 (ARCHITECTURE.md §14.9).

Committed red up front; stays red until the model-context-scaled Studio
context budgets land: compute_studio_context_budget maps the planner
role's optional context_window config onto a smoothly growing
studio_context_block budget (9000 baseline at <= 32768, 24000 at 65536,
48000 at >= 131072, piecewise linear in between), the inner section
clips scale proportionally so large-context models really see richer
live previews, and the max_chars=STUDIO_CONTEXT_CLIP default stays
byte-identical so every frozen test in tests/test_studio_consensus.py
stays green. Loopback probes, fake chat seams and tmp_path fixtures
only - no network, no sleeps (§6.5).
"""
import copy
import inspect
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import boa
import config
import dashboard

ROOT = Path(__file__).resolve().parent.parent

_T54_ARCH_MARKER = "T54-ARCH-DEEP-MARKER"
_T54_VISION_MARKER = "T54-VISION-DEEP-MARKER"
_T54_LESSONS_MARKER = "T54-LESSONS-DEEP-MARKER"
_T54_RULES_MARKER = "T54-RULES-DEEP-MARKER"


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


@pytest.fixture()
def make_server(tmp_path):
    """AR-004 (E): inject configuration through the owning server itself -
    the route then propagates the server-owned config to the chat seam
    exactly as in production, instead of mocking the resolution seams."""
    made = []

    def _make(cfg):
        srv = dashboard.create_server("127.0.0.1", 0,
                                      cfg=copy.deepcopy(cfg),
                                      root=str(tmp_path))
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        made.append((srv, thread))
        return "http://127.0.0.1:%d" % srv.server_address[1]

    yield _make
    for srv, thread in made:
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


def _record_chat(monkeypatch):
    """Patch the completion seam (T47 conventions) and return the
    recording dict. AR-004: configuration reaches the seam through the
    owning server (base_url/make_server), never through a mocked
    _require_config - the route propagates the server-owned config."""
    recorded = {}

    def fake_completion(cfg_, messages, role=None):
        recorded["messages"] = messages
        return "reply"

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


def _seed_arch_project(root, marker=_T54_ARCH_MARKER, pos=6000):
    """An existing project whose ARCHITECTURE.md hides ``marker`` at char
    ``pos`` - beyond the frozen 3950 architecture clip but inside the
    scaled clips above the baseline."""
    root.mkdir(parents=True, exist_ok=True)
    header = "## 1. Overview\n"
    doc = (header + "A" * (pos - len(header) - len(marker))
           + marker + "B" * 50000)
    (root / "ARCHITECTURE.md").write_text(doc, encoding="utf-8")
    return root


def _cfg_with_window(window):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg["roles"]["planner_and_triage"]["context_window"] = window
    return cfg


def _frozen_limit(budget):
    """The frozen bound-test formula with a configurable budget (§8.1/§14.4)."""
    return (len(ac.ARCHITECT_SYSTEM_PROMPT) + 2 + budget
            + len(boa.MIDDLE_SEPARATOR))


# --- T54: compute_studio_context_budget curve -------------------------------

def test_budget_none_is_baseline():
    assert ac.compute_studio_context_budget(None) == ac.STUDIO_CONTEXT_CLIP


def test_budget_small_windows_are_baseline():
    for cw in (0, 1, 8192, 32767, 32768, -5):
        assert ac.compute_studio_context_budget(cw) == ac.STUDIO_CONTEXT_CLIP


def test_budget_invalid_types_are_baseline():
    for cw in ("65536", 65536.0, [], {"a": 1}):
        assert ac.compute_studio_context_budget(cw) == ac.STUDIO_CONTEXT_CLIP


def test_budget_anchor_points():
    assert ac.compute_studio_context_budget(65536) == 24000
    assert ac.compute_studio_context_budget(131072) == 48000
    assert ac.compute_studio_context_budget(262144) == 48000


def test_budget_midpoints():
    assert ac.compute_studio_context_budget(49152) == 16500
    assert ac.compute_studio_context_budget(98304) == 36000


def test_budget_monotonic_and_bounded():
    prev = 0
    for cw in range(0, 262145, 1024):
        budget = ac.compute_studio_context_budget(cw)
        assert budget >= prev
        assert ac.STUDIO_CONTEXT_CLIP <= budget <= 48000
        prev = budget


def test_budget_returns_int():
    for cw in (None, 0, 49152, 65536, 131072, "huge"):
        assert isinstance(ac.compute_studio_context_budget(cw), int)


# --- T54: byte-identical default + proportional section scaling -------------

def test_default_block_matches_explicit_baseline(tmp_path):
    proj = _seed_arch_project(tmp_path / "identity")
    default = ac.studio_context_block(str(proj))
    explicit = ac.studio_context_block(str(proj),
                                       max_chars=ac.STUDIO_CONTEXT_CLIP)
    assert default == explicit


def test_max_chars_signature_default_unchanged():
    sig = inspect.signature(ac.studio_context_block)
    assert sig.parameters["max_chars"].default == ac.STUDIO_CONTEXT_CLIP


def test_architecture_deep_marker_hidden_at_default(tmp_path):
    proj = _seed_arch_project(tmp_path / "hidden")
    block = ac.studio_context_block(str(proj))
    assert _T54_ARCH_MARKER not in block
    assert len(block) <= _frozen_limit(ac.STUDIO_CONTEXT_CLIP)


def test_architecture_expands_at_large_budget(tmp_path):
    proj = _seed_arch_project(tmp_path / "expand")
    mid = ac.studio_context_block(str(proj), max_chars=24000)
    big = ac.studio_context_block(str(proj), max_chars=48000)
    assert _T54_ARCH_MARKER in mid
    assert _T54_ARCH_MARKER in big
    assert len(big) <= 48000 + len(boa.MIDDLE_SEPARATOR)


def test_vision_section_scales(tmp_path):
    proj = tmp_path / "vision"
    proj.mkdir()
    (proj / "VISION.md").write_text(
        "V" * 3000 + _T54_VISION_MARKER + "W" * 5000, encoding="utf-8")
    default = ac.studio_context_block(str(proj))
    mid = ac.studio_context_block(str(proj), max_chars=24000)
    assert _T54_VISION_MARKER not in default
    assert _T54_VISION_MARKER in mid


def test_lessons_section_scales(tmp_path):
    proj = tmp_path / "lessons"
    proj.mkdir()
    (proj / "LESSONS.md").write_text(
        "L" * 3000 + _T54_LESSONS_MARKER + "x" * 5000, encoding="utf-8")
    default = ac.studio_context_block(str(proj))
    mid = ac.studio_context_block(str(proj), max_chars=24000)
    assert _T54_LESSONS_MARKER not in default
    assert _T54_LESSONS_MARKER in mid


def test_rules_clip_scales(tmp_path, monkeypatch):
    proj = tmp_path / "rules"
    proj.mkdir()
    header = "## Base Rule\n"
    big = (header + "R" * (6000 - len(header) - len(_T54_RULES_MARKER))
           + _T54_RULES_MARKER + "r" * 5000)
    monkeypatch.setattr(ac, "_read_layer_file", lambda name: big)
    default = ac.studio_context_block(str(proj))
    big_block = ac.studio_context_block(str(proj), max_chars=48000)
    assert _T54_RULES_MARKER not in default
    assert _T54_RULES_MARKER in big_block


def test_sub_baseline_budget_never_scales_sections_up(tmp_path):
    proj = _seed_arch_project(tmp_path / "small")
    small = ac.studio_context_block(str(proj), max_chars=1000)
    assert len(small) <= 1000 + len(boa.MIDDLE_SEPARATOR)
    assert _T54_ARCH_MARKER not in small


# --- T54: dashboard wiring (planner context_window) --------------------------

def test_chat_default_config_keeps_frozen_bound(monkeypatch, base_url,
                                                tmp_path):
    recorded = _record_chat(monkeypatch)
    proj = _seed_arch_project(tmp_path / "chat-default")
    status, _body = _request("POST", base_url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": str(proj)})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert _T54_ARCH_MARKER not in content
    assert len(content) <= _frozen_limit(ac.STUDIO_CONTEXT_CLIP)


def test_chat_large_context_window_expands_block(monkeypatch, make_server,
                                                 tmp_path):
    url = make_server(_cfg_with_window(131072))
    recorded = _record_chat(monkeypatch)
    proj = _seed_arch_project(tmp_path / "chat-big")
    status, _body = _request("POST", url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": str(proj)})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert _T54_ARCH_MARKER in content
    tools = ac.file_tools_prompt_block()
    assert tools
    limit = (len(ac.ARCHITECT_SYSTEM_PROMPT) + 2 + 48000
             + len(boa.MIDDLE_SEPARATOR) + 2 + len(tools))
    assert len(content) <= limit
    assert len(content) > _frozen_limit(ac.STUDIO_CONTEXT_CLIP)


def test_chat_midpoint_context_window(monkeypatch, make_server, tmp_path):
    url = make_server(_cfg_with_window(65536))
    recorded = _record_chat(monkeypatch)
    proj = _seed_arch_project(tmp_path / "chat-mid")
    status, _body = _request("POST", url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": str(proj)})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert _T54_ARCH_MARKER in content
    tools = ac.file_tools_prompt_block()
    limit = (len(ac.ARCHITECT_SYSTEM_PROMPT) + 2 + 24000
             + len(boa.MIDDLE_SEPARATOR) + 2 + len(tools))
    assert len(content) <= limit


def test_chat_invalid_context_window_falls_back(monkeypatch, make_server,
                                                tmp_path):
    url = make_server(_cfg_with_window("huge"))
    recorded = _record_chat(monkeypatch)
    proj = _seed_arch_project(tmp_path / "chat-invalid")
    status, _body = _request("POST", url + "/api/architect/chat",
                             {"messages": [{"role": "user", "content": "hi"}],
                              "target_path": str(proj)})
    assert status == 200
    content = recorded["messages"][0]["content"]
    assert _T54_ARCH_MARKER not in content
    assert len(content) <= _frozen_limit(ac.STUDIO_CONTEXT_CLIP)


def test_studio_context_block_one_arg_call_unchanged(monkeypatch, tmp_path):
    proj = _seed_arch_project(tmp_path / "one-arg")
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    block = dashboard._studio_context_block(str(proj))
    assert block == ac.studio_context_block(str(proj))


# --- T54: manifest entry -----------------------------------------------------

def test_t54_manifest_entry():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = {t.get("id"): t for t in data.get("tickets", [])}
    assert "T54" in tickets
    t54 = tickets["T54"]
    assert t54.get("status") in ("pending", "done")
    assert t54.get("verify_cmd") == (
        ".venv/bin/python -m pytest tests/test_studio_context_scaling.py -q")
    assert "tests/test_studio_context_scaling.py" in t54.get("scope_files", [])