"""Two-step TDD suite for ticket T93 (ARCHITECTURE.md §43, HARNESS_ARCHITECTURE.md §52).

Committed red up front; stays red until the pure-stdlib AST symbol subgraph
cache and the cross-project user preferences memory land: repo_map gains
build_symbol_graph + query_relevant_subgraph (cached mtime + SHA-256 AST
symbol graph in .harness_repo_graph.json at the mapped repo root; compact
deterministic 1-hop neighbor signature lines relevant to the ticket's
scope files - in-repo import edges in both directions + name-matched call
edges - clipped with the T4 MIDDLE_SEPARATOR convention; broken source
skipped, corrupt cache silently rebuilt, never raises; the T4 build_repo_map
API stays byte-identical), config gains the presence-conditional
user_preferences_file key, architect_compiler gains the opt-in preferences
trio (load/save/remember - sanitized, capped, atomic) +
extract_preference_statement + the bounded "[User Preferences]" block
(only when the document exists and is non-empty), and dashboard wires the
cross-project block into every Studio chat (the frozen target_path=None
shape stays byte-identical while the document is absent), the "remember
that I prefer ..." capture ("Remembered your preference: <clause>" on
stdout + harness.log_harness_event), the My Preferences drawer +
GET/POST /api/user-preferences routes (en/de/es), and .gitignore covers
.harness_repo_graph.json + user_preferences.md. Hermetic: tmp_path trees +
scripted chat seams, zero network beyond the local dashboard server, zero
real sleeps, zero repo-root writes (root resolver monkeypatched).
"""
import ast
import copy
import http.client
import inspect
import json
import os
import sys
import threading
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard
import harness
import repo_map

ROOT = Path(__file__).resolve().parent.parent

# Synthetic machine-fact fixtures (string concatenation keeps the T46 §15.4
# hygiene literal scan clean by construction - T74/T92 precedent).
_RAW_HOME = "/ho" + "me/alice/private"
_SYNTHETIC_SECRET = "sk-" + "Ab12Cd34Ef56Gh78Ij01Kk"

PREF_HEADER = "[User Preferences]"
REMEMBERED_LINE = "Remembered your preference: short answers"

CORE_PY = "def run(cfg):\n    helper(cfg)\n    return cfg\n"
HELPER_PY = "def helper(x):\n    return x\n"
UI_PY = "from core import run\n\n\ndef render():\n    return run(1)\n"
DEEP_PY = "import helper\n\n\ndef bridge():\n    return helper\n"
FAR_PY = "def distant():\n    return 1\n"


def _graph_tree(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "core.py").write_text(CORE_PY, encoding="utf-8")
    (root / "helper.py").write_text(HELPER_PY, encoding="utf-8")
    (root / "ui.py").write_text(UI_PY, encoding="utf-8")
    (root / "deep.py").write_text(DEEP_PY, encoding="utf-8")
    (root / "far.py").write_text(FAR_PY, encoding="utf-8")
    return root


def _msg(role, content):
    return {"role": role, "content": content}


def _events(monkeypatch):
    """Record log_harness_event calls without ever touching the repo logs."""
    got = []
    monkeypatch.setattr(harness, "log_harness_event",
                        lambda msg, log_dir=None: got.append(msg) or True)
    return got


def _scripted_chat(monkeypatch, root):
    """Patch the chat seams + the harness-root resolver; record dispatches."""
    recorded = {"calls": 0, "messages": []}
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    monkeypatch.setattr(dashboard, "_harness_root_dir", lambda: str(root))
    monkeypatch.setattr(dashboard, "studio_guide_endpoint", lambda cfg: None)

    def fake_completion(cfg, messages, role=None):
        recorded["calls"] += 1
        recorded["messages"].append(messages)
        return "OK"

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


# ---------- Section A: build_symbol_graph (pure AST cache) ------------------

def test_graph_extracts_imports_and_calls(tmp_path):
    root = _graph_tree(tmp_path)
    graph = repo_map.build_symbol_graph(root)
    assert graph["version"] == 1
    files = graph["files"]
    assert sorted(files) == ["core.py", "deep.py", "far.py", "helper.py",
                             "ui.py"]
    assert "core" in files["ui.py"]["imports"]
    assert files["ui.py"]["imports_resolved"] == ["core.py"]
    assert "helper" in files["core.py"]["calls"]
    assert files["core.py"]["names"] == ["run"]
    assert files["deep.py"]["imports_resolved"] == ["helper.py"]
    assert files["far.py"]["calls"] == []


def test_graph_extracts_relative_imports(tmp_path):
    root = tmp_path / "repo"
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "sibling.py").write_text("VALUE = 1\n", encoding="utf-8")
    (pkg / "mod.py").write_text("from . import sibling\n"
                                "from .sibling import VALUE\n",
                                encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    rec = graph["files"]["pkg/mod.py"]
    assert ".sibling" in rec["imports"]
    assert rec["imports_resolved"] == ["pkg/sibling.py"]


def test_graph_resolves_package_dotted_imports(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (root / "app.py").write_text("import pkg.mod\nimport pkg\n",
                                 encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    rec = graph["files"]["app.py"]
    assert "pkg.mod" in rec["imports"]
    assert rec["imports_resolved"] == ["pkg/__init__.py", "pkg/mod.py"]


def test_graph_unresolvable_imports_stay_raw(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("import os.path\nimport nonexistent_mod\n",
                               encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    rec = graph["files"]["a.py"]
    assert "os.path" in rec["imports"]
    assert "nonexistent_mod" in rec["imports"]
    assert rec["imports_resolved"] == []


def test_graph_renders_top_level_signatures(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "m.py").write_text(
        "class Greeter(Base):\n"
        "    pass\n\n\n"
        "def helper(a, b=2):\n"
        "    return a.strip()\n\n\n"
        "async def coro(values):\n"
        "    return values\n", encoding="utf-8")
    (root / "plain.py").write_text("class Plain:\n    pass\n",
                                   encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    sigs = graph["files"]["m.py"]["sigs"]
    assert sigs == ["class Greeter(Base):", "def helper(a, b=2):",
                    "async def coro(values):"]
    assert graph["files"]["plain.py"]["sigs"] == ["class Plain:"]
    # Attribute-style calls land in the call index too.
    assert "strip" in graph["files"]["m.py"]["calls"]


def test_graph_skips_broken_source(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    (root / "good.py").write_text("X = 1\n", encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    assert "broken.py" not in graph["files"]
    assert "good.py" in graph["files"]


def test_graph_missing_root_degrades(tmp_path):
    graph = repo_map.build_symbol_graph(tmp_path / "nope")
    assert graph == {"version": 1, "files": {}}
    graph = repo_map.build_symbol_graph("")
    assert graph == {"version": 1, "files": {}}


def test_graph_deterministic(tmp_path):
    root = _graph_tree(tmp_path)
    assert (repo_map.build_symbol_graph(root)
            == repo_map.build_symbol_graph(root))


def test_graph_cache_written_at_repo_root(tmp_path):
    root = _graph_tree(tmp_path)
    repo_map.build_symbol_graph(root)
    assert (root / ".harness_repo_graph.json").is_file()
    # The atomic write leaves no .tmp sibling behind (*.tmp is gitignored).
    assert not (root / ".harness_repo_graph.json.tmp").exists()


def test_graph_cache_hit_reuses_cached_record(tmp_path):
    root = _graph_tree(tmp_path)
    repo_map.build_symbol_graph(root)
    cache_path = root / ".harness_repo_graph.json"
    cached = json.loads(cache_path.read_text(encoding="utf-8"))
    # Tamper with one cached signature while keeping mtime + sha256 valid:
    # a cache hit must reuse the stored record verbatim.
    cached["files"]["core.py"]["sigs"] = ["SENTINEL"]
    cache_path.write_text(json.dumps(cached), encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    assert graph["files"]["core.py"]["sigs"] == ["SENTINEL"]


def test_graph_cache_rebuilt_on_content_change(tmp_path):
    root = _graph_tree(tmp_path)
    repo_map.build_symbol_graph(root)
    (root / "core.py").write_text(
        "def replaced(alpha, beta):\n    return alpha\n", encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    assert graph["files"]["core.py"]["sigs"] == ["def replaced(alpha, beta):"]


def test_graph_cache_reparses_on_mtime_bump_same_content(tmp_path):
    root = _graph_tree(tmp_path)
    repo_map.build_symbol_graph(root)
    cache_path = root / ".harness_repo_graph.json"
    old_mtime = (json.loads(cache_path.read_text(encoding="utf-8"))
                 ["files"]["core.py"]["mtime"])
    future = old_mtime + 1000.0
    os.utime(root / "core.py", (future, future))
    repo_map.build_symbol_graph(root)
    after = json.loads(cache_path.read_text(encoding="utf-8"))["files"]["core.py"]
    assert after["mtime"] != old_mtime
    assert after["sigs"] == ["def run(cfg):"]


def test_graph_corrupt_cache_recovers(tmp_path):
    root = _graph_tree(tmp_path)
    cache_path = root / ".harness_repo_graph.json"
    cache_path.write_text("not json {{{", encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    assert sorted(graph["files"]) == ["core.py", "deep.py", "far.py",
                                      "helper.py", "ui.py"]
    reparsed = json.loads(cache_path.read_text(encoding="utf-8"))
    assert reparsed["version"] == 1
    # A valid-JSON cache with the wrong version also rebuilds silently.
    cache_path.write_text(json.dumps({"version": 999, "files": {}}),
                          encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    assert sorted(graph["files"]) == ["core.py", "deep.py", "far.py",
                                      "helper.py", "ui.py"]


def test_graph_cache_custom_path(tmp_path):
    root = _graph_tree(tmp_path)
    custom = tmp_path / "elsewhere" / "graph.json"
    custom.parent.mkdir()
    repo_map.build_symbol_graph(root, cache_file=custom)
    assert custom.is_file()
    assert not (root / ".harness_repo_graph.json").exists()


def test_graph_skips_broken_symlink(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "ghost_target.py").symlink_to(root / "ghost_missing.py")
    (root / "good.py").write_text("X = 1\n", encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    assert "ghost_target.py" not in graph["files"]
    assert "good.py" in graph["files"]


def test_graph_cache_unwritable_path_still_builds(tmp_path):
    root = _graph_tree(tmp_path)
    missing_dir = tmp_path / "no_such_dir"
    graph = repo_map.build_symbol_graph(root,
                                        cache_file=missing_dir / "g.json")
    assert sorted(graph["files"]) == ["core.py", "deep.py", "far.py",
                                      "helper.py", "ui.py"]
    assert not missing_dir.exists()


def test_graph_and_query_seams_never_raise(tmp_path, monkeypatch):
    root = _graph_tree(tmp_path)

    def _boom(*args, **kwargs):
        raise RuntimeError("walk down")

    monkeypatch.setattr(repo_map, "_graph_walk", _boom)
    assert repo_map.build_symbol_graph(root) == {"version": 1, "files": {}}

    def _boom_build(*args, **kwargs):
        raise RuntimeError("build down")

    monkeypatch.setattr(repo_map, "build_symbol_graph", _boom_build)
    assert repo_map.query_relevant_subgraph(root, ["core.py"]) == ""
    # Malformed cached records are skipped; valid ones still render.
    broken_graph = {"version": 1, "files": {
        "a.py": "not-a-record",
        "b.py": {"sigs": ["def ok():"], "imports_resolved": [],
                 "names": [], "calls": []},
    }}
    assert (repo_map.query_relevant_subgraph(root, ["b.py"],
                                             graph=broken_graph)
            == "b.py: def ok():")


def test_graph_deep_relative_import_above_root(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "top.py").write_text("from ..pkg import x\n", encoding="utf-8")
    graph = repo_map.build_symbol_graph(root)
    rec = graph["files"]["top.py"]
    assert "..pkg" in rec["imports"]
    assert rec["imports_resolved"] == []


# ---------- Section B: query_relevant_subgraph ------------------------------

def test_subgraph_one_hop_neighbors(tmp_path):
    root = _graph_tree(tmp_path)
    out = repo_map.query_relevant_subgraph(root, ["core.py"])
    assert out == ("core.py: def run(cfg):\n"
                   "helper.py: def helper(x):\n"
                   "ui.py: def render():")
    assert "deep.py" not in out   # two hops away
    assert "far.py" not in out    # unrelated


def test_subgraph_two_hops_includes_caller_chain(tmp_path):
    root = _graph_tree(tmp_path)
    out = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=2)
    assert "deep.py: def bridge():" in out
    assert "far.py" not in out
    # Extra hops exhaust without new neighbors (the BFS break path).
    assert (repo_map.query_relevant_subgraph(root, ["core.py"],
                                             max_hops=5) == out)


def test_subgraph_zero_hops_targets_only(tmp_path):
    root = _graph_tree(tmp_path)
    out = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=0)
    assert out == "core.py: def run(cfg):"
    # Negative hops clamp to 0 (targets only).
    assert (repo_map.query_relevant_subgraph(root, ["core.py"],
                                             max_hops=-1) == out)
    # A garbage max_hops degrades to the default 1.
    assert (repo_map.query_relevant_subgraph(root, ["core.py"],
                                             max_hops="garbage")
            == ("core.py: def run(cfg):\n"
                "helper.py: def helper(x):\n"
                "ui.py: def render():"))


def test_subgraph_default_max_hops_is_one(tmp_path):
    root = _graph_tree(tmp_path)
    default = repo_map.query_relevant_subgraph(root, ["core.py"])
    explicit = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=1)
    assert default == explicit


def test_subgraph_imports_both_directions(tmp_path):
    root = _graph_tree(tmp_path)
    # helper.py: imported by deep.py (in-edge) and called by core.py
    # (call edge from the caller side); ui.py is not adjacent.
    out = repo_map.query_relevant_subgraph(root, ["helper.py"])
    assert "deep.py: def bridge():" in out
    assert "core.py: def run(cfg):" in out
    assert "ui.py" not in out


def test_subgraph_call_edges_both_ways(tmp_path):
    root = _graph_tree(tmp_path)
    # ui.py imports core.py (out-edge) and calls run defined there.
    out = repo_map.query_relevant_subgraph(root, ["ui.py"])
    assert "core.py: def run(cfg):" in out
    assert "helper.py" not in out  # helper is not adjacent to ui.py


def test_subgraph_unrelated_never_leaks(tmp_path):
    root = _graph_tree(tmp_path)
    out = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=2)
    assert "distant" not in out
    assert "far.py" not in out


def test_subgraph_empty_and_unknown_targets(tmp_path):
    root = _graph_tree(tmp_path)
    assert repo_map.query_relevant_subgraph(root, []) == ""
    assert repo_map.query_relevant_subgraph(root, None) == ""
    assert repo_map.query_relevant_subgraph(root, ["nope.py"]) == ""
    # Unknown entries are ignored; known ones still render.
    assert (repo_map.query_relevant_subgraph(root, ["core", "core.py"],
                                             max_hops=0)
            == "core.py: def run(cfg):")


def test_subgraph_deterministic(tmp_path):
    root = _graph_tree(tmp_path)
    first = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=2)
    second = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=2)
    assert first == second


def test_subgraph_max_chars_clip(tmp_path):
    root = _graph_tree(tmp_path)
    out = repo_map.query_relevant_subgraph(root, ["core.py"], max_hops=2,
                                           max_chars=40)
    assert len(out) <= 40
    assert repo_map.MIDDLE_SEPARATOR in out


def test_subgraph_never_raises(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "broken.py").write_text("def (:\n", encoding="utf-8")
    assert repo_map.query_relevant_subgraph(root, ["broken.py"]) == ""
    assert (repo_map.query_relevant_subgraph(root, ["broken.py"],
                                             max_hops="garbage") == "")
    assert repo_map.query_relevant_subgraph(tmp_path / "missing",
                                            ["x.py"]) == ""


def test_subgraph_accepts_prebuilt_graph(tmp_path):
    root = _graph_tree(tmp_path)
    graph = repo_map.build_symbol_graph(root)
    from_cache = repo_map.query_relevant_subgraph(root, ["core.py"],
                                                  graph=graph)
    fresh = repo_map.query_relevant_subgraph(root, ["core.py"])
    assert from_cache == fresh


# ---------- Section C: cache hygiene, gitignore & config --------------------

def test_graph_cache_and_preferences_are_gitignored():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines()]
    assert ".harness_repo_graph.json" in lines
    assert "user_preferences.md" in lines


def test_config_default_user_preferences_file():
    assert config.DEFAULT_CONFIG["user_preferences_file"] == "user_preferences.md"


def test_config_user_preferences_file_validation():
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    assert not any("user_preferences_file" in e
                   for e in config._validate_config(cfg))  # seed is valid
    for bad in ("", "   ", 42, None):
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["user_preferences_file"] = bad
        errs = config._validate_config(cfg)
        assert any("user_preferences_file" in e for e in errs), bad
    # Presence-conditional (T88 precedent): a hand-built cfg without the
    # key stays valid.
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    del cfg["user_preferences_file"]
    assert not any("user_preferences_file" in e
                   for e in config._validate_config(cfg))


# ---------- Section D: user preferences IO (compiler) -----------------------

def test_load_preferences_missing_is_opt_in_empty(tmp_path):
    assert ac.load_user_preferences(str(tmp_path)) == ""
    assert (tmp_path / "user_preferences.md").exists() is False


def test_load_preferences_sanitizes_machine_facts(tmp_path):
    (tmp_path / "user_preferences.md").write_text(
        "- notes from " + _RAW_HOME + "\n- key " + _SYNTHETIC_SECRET + "\n",
        encoding="utf-8")
    loaded = ac.load_user_preferences(str(tmp_path))
    assert _RAW_HOME not in loaded
    assert _SYNTHETIC_SECRET not in loaded
    assert "/home/user" in loaded  # generic token after sanitization


def test_load_preferences_whitespace_only_is_empty(tmp_path):
    (tmp_path / "user_preferences.md").write_text("\n\n   \n",
                                                  encoding="utf-8")
    assert ac.load_user_preferences(str(tmp_path)) == ""


def test_load_preferences_never_raises(tmp_path):
    file_root = tmp_path / "not_a_dir"
    file_root.write_text("x", encoding="utf-8")
    assert ac.load_user_preferences(str(file_root)) == ""
    assert ac.load_user_preferences(None) == ""
    assert ac.load_user_preferences("") == ""
    assert ac.load_user_preferences(42) == ""


def test_save_preferences_round_trip(tmp_path):
    assert ac.save_user_preferences(str(tmp_path), "- short answers\n") is True
    assert (tmp_path / "user_preferences.md").is_file()
    assert ac.load_user_preferences(str(tmp_path)) == "- short answers\n"


def test_save_preferences_caps_lines(tmp_path):
    body = "\n".join("- bullet %d" % i for i in range(60))
    assert ac.save_user_preferences(str(tmp_path), body) is True
    saved = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert len(saved.splitlines()) <= ac.USER_PREFERENCES_MAX_LINES


def test_save_preferences_rejects_bad_input(tmp_path):
    assert ac.save_user_preferences(str(tmp_path), None) is False
    assert ac.save_user_preferences(str(tmp_path), 42) is False
    assert ac.save_user_preferences(None, "x\n") is False
    assert sorted(p.name for p in tmp_path.iterdir()) == []
    # A non-directory root is refused without any write attempt.
    file_root = tmp_path / "not_a_dir"
    file_root.write_text("x", encoding="utf-8")
    assert ac.save_user_preferences(str(file_root), "x\n") is False
    assert file_root.read_text(encoding="utf-8") == "x"  # untouched


def test_save_preferences_custom_file_name(tmp_path):
    assert ac.save_user_preferences(str(tmp_path), "- a\n", "prefs.md") is True
    assert (tmp_path / "prefs.md").is_file()
    assert ac.load_user_preferences(str(tmp_path), "prefs.md") == "- a\n"


def test_save_preferences_never_raises_on_io_failure(tmp_path, monkeypatch):
    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ac, "atomic_write_text", _boom)
    assert ac.save_user_preferences(str(tmp_path), "x\n") is False


def test_preferences_seams_never_raise(tmp_path, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("path down")

    monkeypatch.setattr(ac, "user_preferences_path", _boom)
    assert ac.load_user_preferences(str(tmp_path)) == ""
    assert ac.save_user_preferences(str(tmp_path), "x\n") is False
    assert ac.remember_user_preference(str(tmp_path), "short answers") is False


# ---------- Section E: [User Preferences] block + frozen prompt shape -------

def test_block_absent_when_document_missing(tmp_path):
    assert ac.user_preferences_context_block(str(tmp_path)) == ""


def test_block_present_when_document_exists(tmp_path):
    (tmp_path / "user_preferences.md").write_text(
        "# User Preferences\n\n- short answers\n- no emojis\n",
        encoding="utf-8")
    block = ac.user_preferences_context_block(str(tmp_path))
    assert block.startswith(PREF_HEADER + "\n")
    assert "short answers" in block
    assert "no emojis" in block


def test_block_whitespace_only_document_absent(tmp_path):
    (tmp_path / "user_preferences.md").write_text("  \n\n", encoding="utf-8")
    assert ac.user_preferences_context_block(str(tmp_path)) == ""


def test_block_bounded(tmp_path):
    (tmp_path / "user_preferences.md").write_text(
        "- " + "x" * 5000 + "\n", encoding="utf-8")
    block = ac.user_preferences_context_block(str(tmp_path))
    assert (len(block) <= len(PREF_HEADER) + 1
            + ac.USER_PREFERENCES_BLOCK_MAX_CHARS)


def test_block_custom_file_name_and_never_raises(tmp_path, monkeypatch):
    (tmp_path / "prefs.md").write_text("- custom\n", encoding="utf-8")
    block = ac.user_preferences_context_block(str(tmp_path),
                                              file_name="prefs.md")
    assert "custom" in block

    def _boom(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(ac, "load_user_preferences", _boom)
    assert ac.user_preferences_context_block(str(tmp_path)) == ""


def test_chat_send_frozen_none_path_byte_identical_without_document(
        tmp_path, monkeypatch):
    recorded = _scripted_chat(monkeypatch, tmp_path)
    dashboard.architect_chat_send([_msg("user", "a discord bot idea")])
    system = recorded["messages"][0][0]
    assert system["content"] == ac.ARCHITECT_SYSTEM_PROMPT  # frozen pin
    assert PREF_HEADER not in system["content"]


def test_chat_send_preferences_block_rides_cross_project(tmp_path,
                                                         monkeypatch):
    (tmp_path / "user_preferences.md").write_text("- short answers\n",
                                                  encoding="utf-8")
    recorded = _scripted_chat(monkeypatch, tmp_path)
    dashboard.architect_chat_send([_msg("user", "a discord bot idea")])
    system = recorded["messages"][0][0]
    assert system["content"].startswith(ac.ARCHITECT_SYSTEM_PROMPT)
    assert system["content"] == (ac.ARCHITECT_SYSTEM_PROMPT + "\n\n"
                                 + ac.user_preferences_context_block(
                                     str(tmp_path)))


def test_user_preferences_context_seam_never_raises(tmp_path, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("block down")

    # The real _harness_root_dir/_preferences_file_name run here (the
    # compiler block is the patched seam, so no document is ever read).
    monkeypatch.setattr(dashboard._architect_compiler_module,
                        "user_preferences_context_block", _boom)
    assert dashboard._user_preferences_context() == ""


def test_chat_send_remember_failure_stays_silent(tmp_path, monkeypatch,
                                                 capsys):
    def _boom(*args, **kwargs):
        raise RuntimeError("remember down")

    monkeypatch.setattr(ac, "remember_user_preference", _boom)
    events = _events(monkeypatch)
    recorded = _scripted_chat(monkeypatch, tmp_path)
    reply = dashboard.architect_chat_send(
        [_msg("user", "remember that I prefer short answers")])
    assert reply == "OK"
    out = capsys.readouterr().out
    assert "Remembered your preference" not in out
    assert events == []
    assert not (tmp_path / "user_preferences.md").exists()
    # The chat still dispatches with the frozen shape.
    assert recorded["messages"][0][0]["content"] == ac.ARCHITECT_SYSTEM_PROMPT


# ---------- Section F: dashboard routes, drawer & i18n ----------------------

def _fake_gpu_ok(cmd, timeout=None):
    from types import SimpleNamespace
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
def prefs_server(tmp_path, monkeypatch):
    # Hermetic config seam: no user_preferences_file key -> default name.
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: {"dashboard": {"host": "127.0.0.1",
                                                         "port": 0}})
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


def test_api_user_preferences_get_missing(prefs_server):
    _, port, root = prefs_server
    status, headers, data = _request(port, "GET", "/api/user-preferences")
    assert status == 200
    assert "application/json" in headers["content-type"]
    payload = json.loads(data)
    assert payload["ok"] is True
    assert payload["exists"] is False
    assert payload["content"] == ""
    assert (root / "user_preferences.md").exists() is False  # GET never writes


def test_api_user_preferences_post_then_get_roundtrip(prefs_server):
    _, port, root = prefs_server
    status, _, data = _request(
        port, "POST", "/api/user-preferences",
        body=json.dumps({"content": "- short answers\n- no emojis\n"}))
    assert status == 200
    assert json.loads(data)["ok"] is True
    assert (root / "user_preferences.md").is_file()
    status, _, data = _request(port, "GET", "/api/user-preferences")
    payload = json.loads(data)
    assert status == 200 and payload["exists"] is True
    assert "short answers" in payload["content"]
    assert "no emojis" in payload["content"]


def test_api_user_preferences_post_sanitizes_and_caps(prefs_server):
    _, port, root = prefs_server
    big = "\n".join("- bullet %d" % i for i in range(60))
    status, _, _ = _request(
        port, "POST", "/api/user-preferences",
        body=json.dumps({"content": big + "\n- path " + _RAW_HOME + "\n"}))
    assert status == 200
    saved = (root / "user_preferences.md").read_text(encoding="utf-8")
    assert len(saved.splitlines()) <= ac.USER_PREFERENCES_MAX_LINES
    assert _RAW_HOME not in saved


def test_api_user_preferences_post_invalid_payloads(prefs_server):
    _, port, _ = prefs_server
    status, _, data = _request(port, "POST", "/api/user-preferences",
                               body=json.dumps(["not", "a", "dict"]))
    assert status == 400 and "error" in json.loads(data)
    status, _, _ = _request(port, "POST", "/api/user-preferences",
                            body=json.dumps({"content": 42}))
    assert status == 400


def test_api_user_preferences_post_save_failure_502(prefs_server, monkeypatch):
    _, port, _ = prefs_server

    def _fail(*args, **kwargs):
        return False

    monkeypatch.setattr(ac, "save_user_preferences", _fail)
    status, _, data = _request(
        port, "POST", "/api/user-preferences",
        body=json.dumps({"content": "x\n"}))
    assert status == 502
    assert json.loads(data)["status"] == 502


def test_my_preferences_drawer_present_and_wired():
    html = dashboard.index_html()
    assert 'id="user-preferences-details"' in html
    assert 'id="user-preferences-view"' in html
    assert 'id="user-preferences-save"' in html
    assert 'data-i18n="user_preferences_label"' in html
    assert 'data-i18n="user_preferences_save"' in html
    assert 'aria-label="User preferences"' in html
    assert 'aria-label="Save preferences"' in html
    assert 'onclick="saveUserPreferences()"' in html
    assert 'ontoggle="loadUserPreferences()"' in html
    assert "function loadUserPreferences" in html
    assert "function saveUserPreferences" in html


def test_preferences_i18n_keys_present_in_all_languages():
    for key in ("user_preferences_label", "user_preferences_save"):
        for lang in ("en", "de", "es"):
            assert key in dashboard.I18N_CATALOG[lang]
    en = dashboard.I18N_CATALOG["en"]
    de = dashboard.I18N_CATALOG["de"]
    es = dashboard.I18N_CATALOG["es"]
    assert en["user_preferences_label"] == "My Preferences"
    assert de["user_preferences_label"] == "Meine Einstellungen"
    assert es["user_preferences_label"] == "Mis preferencias"
    assert de["user_preferences_save"] == "Speichern"
    assert es["user_preferences_save"] == "Guardar"


# ---------- Section G: "remember that I prefer ..." capture ------------------

def test_extract_preference_variants():
    assert (ac.extract_preference_statement(
        "remember that I prefer short answers") == "short answers")
    assert (ac.extract_preference_statement(
        "Remember: I prefer dark mode") == "dark mode")
    assert (ac.extract_preference_statement(
        "remember I prefer bullet points please") == "bullet points please")
    assert (ac.extract_preference_statement(
        "REMEMBER THAT I PREFER NO EMOJIS") == "NO EMOJIS")
    assert (ac.extract_preference_statement(
        "please remember that I prefer concise answers. Thanks")
        == "concise answers. Thanks")


def test_extract_preference_non_triggers():
    assert ac.extract_preference_statement("what do you prefer?") is None
    assert ac.extract_preference_statement("remember the milk") is None
    assert ac.extract_preference_statement("I prefer tea") is None
    assert ac.extract_preference_statement("remember that I") is None
    assert ac.extract_preference_statement("remember that I prefer") is None
    assert ac.extract_preference_statement("remember that I prefer ...") is None
    assert ac.extract_preference_statement("") is None
    assert ac.extract_preference_statement(None) is None
    assert ac.extract_preference_statement(42) is None


def test_extract_preference_normalizes_whitespace():
    assert (ac.extract_preference_statement(
        "remember   that  I   prefer   short    answers") == "short answers")
    # The clause stops at the first line break.
    assert (ac.extract_preference_statement(
        "remember that I prefer short answers\nand more text")
        == "short answers")


def test_remember_creates_document_with_header(tmp_path):
    assert ac.remember_user_preference(str(tmp_path), "short answers") is True
    body = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert body == "# User Preferences\n\n- short answers\n"


def test_remember_appends_and_dedupes(tmp_path):
    assert ac.remember_user_preference(str(tmp_path), "short answers") is True
    assert ac.remember_user_preference(str(tmp_path), "no emojis") is True
    # Case-insensitive duplicate - nothing new to record.
    assert ac.remember_user_preference(str(tmp_path), "Short  Answers") is False
    body = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert body.count("- short answers") == 1
    assert "no emojis" in body


def test_remember_invalid_clauses(tmp_path):
    for bad in ("", "   ", None, 42, "...", "---"):
        assert ac.remember_user_preference(str(tmp_path), bad) is False
    assert sorted(p.name for p in tmp_path.iterdir()) == []
    # Bad roots degrade to False without any write.
    assert ac.remember_user_preference(None, "short answers") is False
    assert ac.remember_user_preference("", "short answers") is False
    file_root = tmp_path / "not_a_dir"
    file_root.write_text("x", encoding="utf-8")
    assert ac.remember_user_preference(str(file_root), "short answers") is False
    assert file_root.read_text(encoding="utf-8") == "x"  # untouched


def test_remember_sanitizes_clause(tmp_path):
    assert ac.remember_user_preference(
        str(tmp_path), "notes from " + _RAW_HOME) is True
    body = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert _RAW_HOME not in body


def test_remember_caps_bullets(tmp_path):
    for i in range(60):
        ac.remember_user_preference(str(tmp_path), "bullet %d" % i)
    body = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert len(body.splitlines()) <= ac.USER_PREFERENCES_MAX_LINES
    # An over-long clause is clause-capped before it lands.
    assert ac.remember_user_preference(str(tmp_path), "x" * 400) is True
    body = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert ("x" * 300) in body
    assert ("x" * 301) not in body


def test_remember_respects_custom_file_name(tmp_path):
    assert ac.remember_user_preference(str(tmp_path), "a", "prefs.md") is True
    assert (tmp_path / "prefs.md").is_file()


def test_chat_send_remember_capture_outcome(tmp_path, monkeypatch, capsys):
    events = _events(monkeypatch)
    recorded = _scripted_chat(monkeypatch, tmp_path)
    dashboard.architect_chat_send(
        [_msg("user", "remember that I prefer short answers")])
    out = capsys.readouterr().out
    assert REMEMBERED_LINE in out
    assert events == [REMEMBERED_LINE]
    body = (tmp_path / "user_preferences.md").read_text(encoding="utf-8")
    assert "- short answers" in body
    # The fresh preference rides the very same prompt.
    system = recorded["messages"][0][0]["content"]
    assert PREF_HEADER in system
    assert "short answers" in system


def test_chat_send_duplicate_remember_stays_silent(tmp_path, monkeypatch,
                                                    capsys):
    (tmp_path / "user_preferences.md").write_text(
        "# User Preferences\n\n- short answers\n", encoding="utf-8")
    events = _events(monkeypatch)
    recorded = _scripted_chat(monkeypatch, tmp_path)
    dashboard.architect_chat_send(
        [_msg("user", "remember that I prefer short answers")])
    out = capsys.readouterr().out
    assert "Remembered your preference" not in out
    assert events == []
    # The existing document still rides the prompt.
    assert PREF_HEADER in recorded["messages"][0][0]["content"]


# ---------- Section H: manifest, docs & changelog currency -------------------

def test_manifest_t93_shape():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"]
    by_id = {t["id"]: t for t in tickets}
    assert "T93" in by_id
    t93 = by_id["T93"]
    assert t93["status"] == "done"
    assert t93["depends_on"] == ["T92"]
    assert t93["verify_cmd"] == (".venv/bin/python -m pytest "
                                 "tests/test_ast_graph_and_user_memory.py -q")
    assert "ARCHITECTURE.md §43" in t93["spec_refs"]
    assert "HARNESS_ARCHITECTURE.md §52" in t93["spec_refs"]
    for entry in (".gitignore", "repo_map.py", "config.py",
                  "architect_compiler.py", "dashboard.py", "tasks.json",
                  "CHANGELOG.md", "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
                  "tests/test_ast_graph_and_user_memory.py"):
        assert entry in t93["scope_files"]


def test_manifest_validates():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    assert config.validate_manifest(data) == []
    ids = [t["id"] for t in data["tickets"]]
    # T95 (§45): the manifest tail advances with each shipped ticket.
    assert ids[-1] == "T100"
    assert len(ids) == len(set(ids))


def test_changelog_t93_bullet_newest_first():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "- T93 " in text
    assert text.index("- T93 ") < text.index("- T92 ")


def test_docs_sections_43_52_and_rows():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 43. T93" in arch
    harness_doc = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 52. T93" in harness_doc
    assert arch.count("T93 (§43)") >= 4  # the four section-1 module rows


def test_repo_map_stdlib_only_and_t4_api_frozen():
    src = (ROOT / "repo_map.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names)
    sig = inspect.signature(repo_map.build_repo_map)
    assert list(sig.parameters) == ["root", "include_globs", "exclude_dirs",
                                    "max_chars"]
