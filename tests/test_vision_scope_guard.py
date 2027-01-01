"""Two-step TDD suite for ticket T53 (ARCHITECTURE.md §14.8).

Committed red up front; stays red until the Living Project Vision lands:
the git-ignored VISION.md north-star, first-turn missing-vision onboarding
and <project_vision> injection in the Studio chat context, the
<vision_update> conversational evolution loop, the scope-creep guard with
lean alternatives + explicit human override, vision-guided
expand_architecture_scope with v1.0 graduation, the GET/POST
/api/architect/vision routes, the #vision-drawer UI and the en/de/es
catalog keys. Loopback probes, fake chat/run seams and tmp_path fixtures
only - no network, no sleeps (§6.5). The frozen marker suites stay
untouched; the verbatim <missing_vision> cue and the frozen byte-identical
system-prompt pins are pinned here, not relaxed.
"""
import copy
import json
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import boa
import config
import dashboard
import write_guard

ROOT = Path(__file__).resolve().parent.parent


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


def _script():
    html = dashboard.index_html()
    match = re.search(r"<script>(.*?)</script>", html, re.DOTALL)
    assert match, "index_html must contain a <script> block"
    return match.group(1)


def _git_repo(tmp_path, extra_files=None):
    """A seeded git repo target (real git subprocesses, test_v36 style)."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("seed readme\n", encoding="utf-8")
    for rel, body in (extra_files or {}).items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    def git(*args):
        proc = subprocess.run(["git", *args], cwd=str(repo),
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    git("init", "-b", "main")
    git("config", "user.email", "test@test.local")
    git("config", "user.name", "test")
    git("add", "-A")
    git("commit", "-m", "seed")
    return repo


def _record_chat(monkeypatch, reply="reply"):
    """Patch the chat seams; the fake completion always returns ``reply``."""
    recorded = {}
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))

    def fake_completion(cfg, messages, role=None):
        recorded["messages"] = messages
        return reply

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_completion)
    return recorded


def _raise_guard(*args, **kwargs):
    raise write_guard.WriteGuardError("guard says no")


VISION_DOC = (
    "# Project Vision\n\n"
    "## Core Purpose\n"
    "A booking book for local barbers.\n\n"
    "## Target Users & Scale Tier\n"
    "Solo barbers; small scale.\n\n"
    "## In-Scope MVP / v1.0 Ship Criteria\n"
    "- [ ] Book an appointment in under one minute\n"
    "- [ ] Send SMS reminders\n"
    "- [ ] Work on mobile browsers\n\n"
    "## Explicit Non-Goals (Scope Boundaries)\n"
    "- No social network features\n"
    "- No group chat or multiplayer\n"
)

VISION_MARKER = "VISION-MARKER-9Q"


def _seed_vision_repo(tmp_path, vision=VISION_DOC):
    """A git repo carrying a VISION.md north-star (test_v36 style)."""
    done_manifest = json.dumps({"project_name": "demo", "tickets": [
        {"id": "T1", "title": "MARKER-DONE-TICKET", "depends_on": [],
         "scope_files": ["src/x.py"], "spec_refs": [],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_x.py -q",
         "notes": "x.f", "status": "done"}]})
    return _git_repo(tmp_path, extra_files={
        "ARCHITECTURE.md": "# Old\n\n## Overview\nOld overview.\n",
        "tasks.json": done_manifest,
        "LESSONS.md": "- MARKER-LESSON-7Z: keep tests hermetic\n",
        "VISION.md": vision,
    })


# --- T53: constants, .gitignore, blueprint hiding ---------------------------

def test_vision_file_constant_and_gitignore():
    assert ac.VISION_FILE == "VISION.md"
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert "VISION.md" in lines
    assert "VISION.md" in ac.BLUEPRINT_FILES


def test_vision_missing_block_verbatim():
    assert ac.MISSING_VISION_BLOCK == (
        "<missing_vision>No VISION.md exists in this workspace yet. Ask the "
        "user right off the bat what the core purpose and MVP goal of the "
        "project are, then synthesize VISION.md from their response and the "
        "existing workspace context via <vision_update>.</missing_vision>")


def test_exclude_hides_vision_on_forks(tmp_path):
    root = tmp_path / "fork"
    root.mkdir()
    git = root / ".git"
    git.mkdir()
    (git / "config").write_text(
        '[core]\n\trepositoryformatversion = 0\n\n'
        '[remote "upstream"]\n\turl = https://example.invalid/f.git\n',
        encoding="utf-8")
    out = ac.configure_local_blueprint_exclude(str(root))
    assert out["ok"] is True and out["configured"] is True
    lines = (git / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    assert "VISION.md" in lines
    assert all(name in lines for name in ac.BLUEPRINT_FILES)


# --- T53: studio_context_block vision injection ------------------------------

def test_context_block_missing_vision_injects_onboarding(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "ARCHITECTURE.md").write_text("## 1. Overview\nx\n",
                                          encoding="utf-8")
    block = ac.studio_context_block(str(proj))
    assert ac.MISSING_VISION_BLOCK in block
    assert "<missing_vision>" in block
    assert "<vision_update>" in block  # protocol clause rides along
    assert "<project_vision>" not in block


def test_context_block_bare_dir_still_gets_missing_vision(tmp_path):
    proj = tmp_path / "bare"
    proj.mkdir()  # no context files at all
    block = ac.studio_context_block(str(proj))
    assert ac.MISSING_VISION_BLOCK in block


def test_context_block_existing_vision_injects_north_star(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    doc = VISION_DOC.replace("A booking book for local barbers.",
                             "Core purpose " + VISION_MARKER + ".")
    (proj / "VISION.md").write_text(doc, encoding="utf-8")
    block = ac.studio_context_block(str(proj))
    assert "<project_vision>" in block
    assert VISION_MARKER in block
    assert "<vision_update>" in block
    assert "<missing_vision>" not in block


def test_context_block_non_directory_untouched(tmp_path):
    assert ac.studio_context_block(str(tmp_path / "nope")) == ""


def test_context_block_bounded_with_huge_vision(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "VISION.md").write_text(
        "# V\n\n## Core Purpose\n" + "X" * 50000, encoding="utf-8")
    block = ac.studio_context_block(str(proj))
    assert block
    assert len(block) <= ac.STUDIO_CONTEXT_CLIP + len(boa.MIDDLE_SEPARATOR)


# --- T53: load / generate / bootstrap ---------------------------------------

def test_load_vision_md_missing_and_present(tmp_path):
    assert ac.load_vision_md(str(tmp_path / "nope")) == ""
    (tmp_path / "VISION.md").write_text("# V\n", encoding="utf-8")
    assert ac.load_vision_md(str(tmp_path)) == "# V\n"


def test_generate_vision_md_fallback_has_four_sections_and_criteria():
    doc = ac.generate_vision_md("A tiny CLI for renaming photos.")
    for section in ac.VISION_SECTIONS:
        assert "## " + section in doc
    assert doc.count("- [ ]") == 3
    assert "A tiny CLI for renaming photos." in doc


def test_generate_vision_md_empty_description_placeholder():
    doc = ac.generate_vision_md("")
    for section in ac.VISION_SECTIONS:
        assert "## " + section in doc
    assert doc.count("- [ ]") == 3


def test_generate_vision_md_chat_path_preserves_model_sections():
    model_doc = (
        "# Project Vision\n\n"
        "## Core Purpose\n" + VISION_MARKER + " haircuts booked fast.\n\n"
        "## Target Users & Scale Tier\n"
        "Solo barbers.\n\n"
        "## In-Scope MVP / v1.0 Ship Criteria\n"
        "- [ ] book\n- [ ] remind\n- [ ] mobile\n\n"
        "## Explicit Non-Goals (Scope Boundaries)\n"
        "- nothing social\n")
    out = ac.generate_vision_md("desc", chat_fn=lambda prompt: model_doc)
    assert VISION_MARKER in out
    assert out.count("- [ ]") == 3


def test_generate_vision_md_malformed_chat_falls_back():
    out = ac.generate_vision_md("desc", chat_fn=lambda prompt: "sorry, nope")
    for section in ac.VISION_SECTIONS:
        assert "## " + section in out
    assert out.count("- [ ]") == 3


def test_generate_vision_md_chat_exception_falls_back():
    def boom(prompt):
        raise RuntimeError("model down")
    out = ac.generate_vision_md("desc", chat_fn=boom)
    assert "## Core Purpose" in out
    assert out.count("- [ ]") == 3


def test_bootstrap_creates_from_readme(tmp_path):
    (tmp_path / "README.md").write_text(
        "MARKER-README-4K: a photo renaming CLI.\n", encoding="utf-8")
    out = ac.bootstrap_vision_md(str(tmp_path))
    assert out["ok"] is True and out["created"] is True
    doc = (tmp_path / "VISION.md").read_text(encoding="utf-8")
    assert "MARKER-README-4K" in doc
    assert doc.count("- [ ]") == 3


def test_bootstrap_preserves_existing(tmp_path):
    (tmp_path / "VISION.md").write_text("MY VISION\n", encoding="utf-8")
    out = ac.bootstrap_vision_md(str(tmp_path))
    assert out["ok"] is True and out["created"] is False
    assert (tmp_path / "VISION.md").read_text(encoding="utf-8") == "MY VISION\n"


def test_bootstrap_non_dir_is_status_dict(tmp_path):
    out = ac.bootstrap_vision_md(str(tmp_path / "nope"))
    assert out["ok"] is False and out.get("error")


def test_bootstrap_no_readme_placeholder(tmp_path):
    out = ac.bootstrap_vision_md(str(tmp_path))
    assert out["created"] is True
    doc = (tmp_path / "VISION.md").read_text(encoding="utf-8")
    assert "## Core Purpose" in doc


# --- T53: continuation auto-vision onboarding -------------------------------

def _continuation_cfg():
    return {"verify": {"sanity_collect_cmd":
                       sys.executable + " -m pytest --collect-only -q"}}


def _continuation_replies():
    arch_md = (
        "# Demo\n\n## Overview\nA demo.\n\n## Directory Layout\ncore.py\n\n"
        "## Data & Schema Contracts\nNone.\n\n"
        "## Module Boundaries & Exact Function Signatures\n"
        "def f() -> int: ...\n\n"
        "## Error Handling & Invariants\nRaise ValueError.\n\n"
        "## Testability Rules\ntmp_path only, no sleeps.\n")
    manifest = {"project_name": "new", "tickets": [{
        "id": "T1", "title": "new ticket", "depends_on": [],
        "scope_files": ["new.py"], "spec_refs": [],
        "verify_cmd": ".venv/bin/python -m pytest tests/test_new.py -q",
        "notes": "new.f"}]}
    return [
        "```markdown\n" + arch_md + "```",
        "```json\n" + json.dumps(manifest) + "```",
        '<file path="tests/test_new.py">\n'
        "def test_new():\n    assert True\n</file>",
    ]


def _chat_from(replies):
    it = iter(replies)
    return lambda prompt: next(it)


def test_continuation_synthesizes_missing_vision(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target = tmp_path / "proj"
    target.mkdir()
    (target / "README.md").write_text(
        "MARKER-README-CONT: a demo.\n", encoding="utf-8")
    out = ac.compile_project_continuation(
        _continuation_cfg(), "idea", str(target),
        _chat_from(_continuation_replies()))
    assert out["ok"], out
    vision_path = target / "VISION.md"
    assert vision_path.is_file()
    assert "MARKER-README-CONT" in vision_path.read_text(encoding="utf-8")
    # gitignored artifact: never committed by the compile flow
    assert "VISION.md" not in out["written"]


def test_continuation_preserves_existing_vision(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@harness.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Beard Harness Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@harness.invalid")
    target = tmp_path / "proj"
    target.mkdir()
    (target / "README.md").write_text("demo\n", encoding="utf-8")
    (target / "VISION.md").write_text("KEEP-ME-VISION\n", encoding="utf-8")
    out = ac.compile_project_continuation(
        _continuation_cfg(), "idea", str(target),
        _chat_from(_continuation_replies()))
    assert out["ok"], out
    assert (target / "VISION.md").read_text(encoding="utf-8") == "KEEP-ME-VISION\n"


# --- T53: chat <vision_update> loop (dashboard) ------------------------------

def test_chat_vision_update_written_and_stripped(monkeypatch, base_url,
                                                 tmp_path):
    tagged = ("Here is the vision:<vision_update>\n"
              "# Project Vision\n" + VISION_MARKER + "\n</vision_update>\n"
              "Shall we refine it?")
    _record_chat(monkeypatch, reply=tagged)
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200
    assert "<vision_update>" not in body["reply"]
    assert VISION_MARKER not in body["reply"]
    assert "Shall we refine it?" in body["reply"]
    assert (proj / "VISION.md").is_file()
    assert VISION_MARKER in (proj / "VISION.md").read_text(encoding="utf-8")


def test_chat_untagged_reply_byte_identical(monkeypatch, base_url, tmp_path):
    _record_chat(monkeypatch, reply="reply")
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200 and body == {"reply": "reply"}
    assert not (proj / "VISION.md").exists()


def test_chat_vision_guard_refusal_still_strips(monkeypatch, base_url,
                                                tmp_path):
    tagged = "<vision_update>\n# V\n" + VISION_MARKER + "\n</vision_update>"
    _record_chat(monkeypatch, reply=tagged)
    monkeypatch.setattr(write_guard, "assert_write_guard_verified",
                        _raise_guard)
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/chat",
                            {"messages": [{"role": "user", "content": "hi"}],
                             "target_path": str(proj)})
    assert status == 200
    assert "<vision_update>" not in body["reply"]
    assert not (proj / "VISION.md").exists()


def test_chat_system_prompt_carries_vision_blocks(monkeypatch, base_url,
                                                  tmp_path):
    recorded = _record_chat(monkeypatch)
    proj = tmp_path / "proj"
    proj.mkdir()
    _request("POST", base_url + "/api/architect/chat",
             {"messages": [{"role": "user", "content": "hi"}],
              "target_path": str(proj)})
    content = recorded["messages"][0]["content"]
    assert ac.MISSING_VISION_BLOCK in content
    (proj / "VISION.md").write_text(
        VISION_DOC.replace("A booking book for local barbers.",
                           "Core purpose " + VISION_MARKER + "."),
        encoding="utf-8")
    _request("POST", base_url + "/api/architect/chat",
             {"messages": [{"role": "user", "content": "hi"}],
              "target_path": str(proj)})
    content = recorded["messages"][0]["content"]
    assert "<project_vision>" in content
    assert VISION_MARKER in content


# --- T53: evaluate_scope_alignment ------------------------------------------

def test_scope_alignment_in_scope_passes():
    out = ac.evaluate_scope_alignment(
        "make booking finish under one minute", VISION_DOC)
    assert out["aligned"] is True


def test_scope_alignment_creep_flagged_with_lean_alternative():
    out = ac.evaluate_scope_alignment("add a group chat for barbers",
                                      VISION_DOC)
    assert out["aligned"] is False
    assert out["requires_override"] is True
    assert "delay" in out["warning"].lower()
    assert out["lean_alternative"]


def test_scope_alignment_empty_inputs_aligned():
    assert ac.evaluate_scope_alignment("anything", "")["aligned"] is True
    assert ac.evaluate_scope_alignment("", VISION_DOC)["aligned"] is True


def test_scope_alignment_chat_verdict_out_of_scope():
    def fake_chat(prompt):
        assert "group chat" in prompt  # the request is embedded
        return "VERDICT: OUT_OF_SCOPE\nLEAN: keep SMS reminders as the hook\n"
    out = ac.evaluate_scope_alignment("add group chat", VISION_DOC,
                                      chat_fn=fake_chat)
    assert out["aligned"] is False
    assert out["requires_override"] is True
    assert out["lean_alternative"] == "keep SMS reminders as the hook"
    assert "delay" in out["warning"].lower()


def test_scope_alignment_chat_verdict_in_scope():
    out = ac.evaluate_scope_alignment(
        "add SMS reminders", VISION_DOC,
        chat_fn=lambda prompt: "VERDICT: IN_SCOPE")
    assert out["aligned"] is True


def test_scope_alignment_malformed_chat_falls_back_to_heuristic():
    out = ac.evaluate_scope_alignment("add group chat", VISION_DOC,
                                      chat_fn=lambda prompt: "no verdict here")
    assert out["aligned"] is False  # heuristic non-goal collision
    out2 = ac.evaluate_scope_alignment("make booking faster", VISION_DOC,
                                       chat_fn=lambda prompt: "garbage")
    assert out2["aligned"] is True


def test_scope_alignment_chat_exception_falls_back():
    def boom(prompt):
        raise RuntimeError("down")
    out = ac.evaluate_scope_alignment("add group chat", VISION_DOC,
                                      chat_fn=boom)
    assert out["aligned"] is False


# --- T53: ship-criteria graduation ------------------------------------------

def test_ship_criteria_counts_and_ready():
    assert ac.vision_ship_criteria(VISION_DOC) == (3, 0)
    done = VISION_DOC.replace("- [ ]", "- [x]")
    assert ac.vision_ship_criteria(done) == (3, 3)
    assert ac.vision_ship_ready(done) is True
    assert ac.vision_ship_ready(VISION_DOC) is False
    assert ac.vision_ship_ready("") is False


# --- T53: expand_architecture_scope vision guidance --------------------------

def _expand_out():
    arch = "\n".join([
        "# Expanded Architecture", "",
        "## Overview", "The project greets users.", "",
        "## Directory Layout", "src/ and tests/.", "",
        "## Data & Schema Contracts", "None.", "",
        "## Module Boundaries & Exact Function Signatures",
        "greet(name) -> str", "",
        "## Error Handling & Invariants", "Raises ValueError on empty name.",
        "", "## Testability Rules", "Pure functions; tmp_path only.", ""])
    manifest = {"project_name": "demo", "tickets": [
        {"id": "T2", "title": "greet", "depends_on": [],
         "scope_files": ["src/greet.py"],
         "verify_cmd": ".venv/bin/python -m pytest tests/test_greet.py -q",
         "notes": "greet returns hello", "spec_refs": ["ARCHITECTURE.md"]}]}
    return ('<file path="ARCHITECTURE.md">\n' + arch + "\n</file>\n"
            '<file path="tasks.json">\n' + json.dumps(manifest) + "\n</file>\n")


def test_expand_injects_vision_lessons_and_completed_tickets(tmp_path):
    repo = _seed_vision_repo(tmp_path)
    prompts = []

    def chat(prompt, **kw):
        prompts.append(str(prompt))
        return _expand_out()

    res = ac.expand_architecture_scope(str(repo), "add SMS reminders", chat)
    assert res["ok"] is True, res
    joined = "\n".join(prompts)
    assert "<project_vision>" in joined
    assert "Book an appointment" in joined
    assert "MARKER-LESSON-7Z" in joined
    assert "MARKER-DONE-TICKET" in joined
    assert res.get("v1_ready") is False


def test_expand_blocks_scope_creep_before_side_effects(tmp_path, monkeypatch):
    repo = _seed_vision_repo(tmp_path)
    called = []
    monkeypatch.setattr(ac, "prepare_target",
                        lambda td, run_cmd=None: called.append(td)
                        or {"ok": True, "mode": "in_place", "target": td})
    res = ac.expand_architecture_scope(str(repo), "add group chat now",
                                       lambda p, **kw: _expand_out())
    assert res["ok"] is False
    assert res["scope_blocked"] is True
    assert res["requires_override"] is True
    assert res["warning"] and res["lean_alternative"]
    assert called == []  # the gate ran before any prepare/backup/merge


def test_expand_force_override_bypasses_guard(tmp_path):
    repo = _seed_vision_repo(tmp_path)
    res = ac.expand_architecture_scope(str(repo), "add group chat now",
                                       lambda p, **kw: _expand_out(),
                                       force_override=True)
    assert res["ok"] is True, res


def test_expand_detects_v1_ready_and_recommends_shipping(tmp_path):
    repo = _seed_vision_repo(tmp_path, vision=VISION_DOC.replace("- [ ]",
                                                                 "- [x]"))
    prompts = []

    def chat(prompt, **kw):
        prompts.append(str(prompt))
        return _expand_out()

    res = ac.expand_architecture_scope(str(repo), "add SMS reminders", chat)
    assert res["ok"] is True, res
    assert res.get("v1_ready") is True
    assert "ship" in "\n".join(prompts).lower()


def test_expand_seam_passes_force_override(monkeypatch, tmp_path):
    recorded = {}

    def fake_expand(target_dir, ideas, chat, run_cmd=None, **kw):
        recorded.update(kw)
        return {"ok": True}

    monkeypatch.setattr(ac, "expand_architecture_scope", fake_expand)
    monkeypatch.setattr(dashboard, "_require_config",
                        lambda path=None: copy.deepcopy(config.DEFAULT_CONFIG))
    dashboard.architect_expand_scope(
        {"target_path": str(tmp_path), "ideas": "x", "force_override": True})
    assert recorded.get("force_override") is True


def test_expand_route_passes_scope_blocked_dict(monkeypatch, base_url,
                                                tmp_path):
    monkeypatch.setattr(dashboard, "architect_expand_scope",
                        lambda payload, cfg=None: {"ok": False, "scope_blocked": True,
                                                   "warning": "w",
                                                   "lean_alternative": "l",
                                                   "requires_override": True})
    status, body = _request("POST", base_url + "/api/architect/expand-scope",
                            {"target_path": str(tmp_path), "ideas": "x"})
    assert status == 200 and body["scope_blocked"] is True


# --- T53: GET/POST /api/architect/vision routes ------------------------------

def test_vision_route_get(tmp_path, base_url):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "VISION.md").write_text(VISION_DOC, encoding="utf-8")
    url = (base_url + "/api/architect/vision?target_path="
           + urllib.parse.quote(str(proj)))
    status, body = _request("GET", url)
    assert status == 200
    assert body["exists"] is True
    assert "Book an appointment" in body["content"]
    # missing file -> exists False with empty content
    empty = tmp_path / "empty"
    empty.mkdir()
    url2 = (base_url + "/api/architect/vision?target_path="
            + urllib.parse.quote(str(empty)))
    status2, body2 = _request("GET", url2)
    assert status2 == 200
    assert body2["exists"] is False and body2["content"] == ""
    # missing / invalid target_path -> 400
    status3, _body3 = _request("GET", base_url + "/api/architect/vision")
    assert status3 == 400
    status4, _body4 = _request(
        "GET", base_url + "/api/architect/vision?target_path="
        + urllib.parse.quote(str(tmp_path / "nope")))
    assert status4 == 400


def test_vision_route_post_write(tmp_path, base_url):
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/vision",
                            {"target_path": str(proj), "content": VISION_DOC})
    assert status == 200 and body["ok"] is True
    assert body["written"] == "VISION.md"
    assert (proj / "VISION.md").read_text(encoding="utf-8") == VISION_DOC


def test_vision_route_post_bad_shapes(tmp_path, base_url):
    proj = tmp_path / "proj"
    proj.mkdir()
    status, _body = _request("POST", base_url + "/api/architect/vision",
                             {"target_path": str(proj)})  # no content
    assert status == 400
    status, _body = _request("POST", base_url + "/api/architect/vision",
                             {"content": "x"})  # no target_path
    assert status == 400
    status, _body = _request("POST", base_url + "/api/architect/vision",
                             {"target_path": str(tmp_path / "nope"),
                              "content": "x"})
    assert status == 400


def test_vision_route_post_guard_refusal_423(tmp_path, base_url, monkeypatch):
    monkeypatch.setattr(write_guard, "assert_write_guard_verified",
                        _raise_guard)
    proj = tmp_path / "proj"
    proj.mkdir()
    status, body = _request("POST", base_url + "/api/architect/vision",
                            {"target_path": str(proj), "content": "x"})
    assert status == 423 and body["write_guard_blocked"] is True
    assert not (proj / "VISION.md").exists()


# --- T53: Studio vision drawer + i18n ---------------------------------------

def test_vision_drawer_ui_wired():
    html = dashboard.index_html()
    assert 'id="vision-drawer"' in html
    assert 'data-i18n="project_vision"' in html
    for eid in ("vision-text", "vision-load-btn", "vision-save-btn",
                "vision-output"):
        assert 'id="%s"' % eid in html
    assert 'onclick="loadVision()"' in html
    assert 'onclick="saveVision()"' in html
    script = _script()
    assert "function loadVision(" in script
    assert "function saveVision(" in script
    assert "function overrideVisionExpand(" in script
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/architect/vision"' in src  # registered route literal


def test_vision_i18n_keys_all_languages():
    en_keys = set(dashboard.I18N_CATALOG["en"])
    for lang in ("de", "es"):
        assert set(dashboard.I18N_CATALOG[lang]) == en_keys  # symmetry
        for key in ("project_vision", "vision_load", "vision_save"):
            assert key in dashboard.I18N_CATALOG[lang]
            assert dashboard.I18N_CATALOG[lang][key]
    for key in ("project_vision", "vision_load", "vision_save"):
        assert key in en_keys


# --- T53: manifest entry ----------------------------------------------------

def test_t53_manifest_entry():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = {t.get("id"): t for t in data.get("tickets", [])}
    assert "T53" in tickets
    t53 = tickets["T53"]
    assert t53.get("status") in ("pending", "done")
    assert t53.get("verify_cmd") == (
        ".venv/bin/python -m pytest tests/test_vision_scope_guard.py -q")
    assert "tests/test_vision_scope_guard.py" in t53.get("scope_files", [])


# --- T53: GET/POST /api/architect/vision endpoints --------------------------

def test_vision_get_endpoint_returns_content(base_url, tmp_path):
    (tmp_path / "VISION.md").write_text("# Purpose\nVISION-CONTENT\n",
                                        encoding="utf-8")
    qs = urllib.parse.quote(str(tmp_path), safe="")
    status, body = _request("GET", base_url + "/api/architect/vision?target_path=" + qs)
    assert status == 200
    assert body["ok"] is True
    assert body["exists"] is True
    assert "VISION-CONTENT" in body["content"]


def test_vision_get_endpoint_absent_vision(base_url, tmp_path):
    status, body = _request("GET",
                            base_url + "/api/architect/vision?target_path="
                            + urllib.parse.quote(str(tmp_path), safe=""))
    assert status == 200
    assert body["ok"] is True
    assert body["exists"] is False
    assert body["content"] == ""


def test_vision_get_endpoint_400_missing_target(base_url):
    status, body = _request("GET", base_url + "/api/architect/vision")
    assert status == 400
    assert "error" in body


def test_vision_get_endpoint_502_on_seam_failure(monkeypatch, base_url, tmp_path):
    def boom(tp):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(dashboard, "architect_vision_read", boom)
    status, body = _request("GET",
                            base_url + "/api/architect/vision?target_path="
                            + urllib.parse.quote(str(tmp_path), safe=""))
    assert status == 502
    assert "error" in body


def test_vision_post_endpoint_writes_file(base_url, tmp_path):
    status, body = _request("POST", base_url + "/api/architect/vision",
                            {"target_path": str(tmp_path), "content": "# Purpose\nNEW-VISION\n"})
    assert status == 200
    assert body["ok"] is True
    assert body["written"] == ac.VISION_FILE
    assert "NEW-VISION" in (tmp_path / "VISION.md").read_text(encoding="utf-8")


def test_vision_post_endpoint_400_bad_shape(base_url, tmp_path):
    status, body = _request("POST", base_url + "/api/architect/vision",
                            {"target_path": str(tmp_path)})  # content missing
    assert status == 400
    assert "error" in body


def test_vision_post_endpoint_423_guard_refusal(monkeypatch, base_url, tmp_path):
    def boom(payload):
        raise write_guard.WriteGuardError("hygiene finding")

    monkeypatch.setattr(dashboard, "architect_vision_write", boom)
    status, body = _request("POST", base_url + "/api/architect/vision",
                            {"target_path": str(tmp_path), "content": "x"})
    assert status == 423
    assert body["ok"] is False
    assert body["write_guard_blocked"] is True
