"""Two-step TDD suite for ticket T59 (ARCHITECTURE.md §14.14).

Committed red up front; stays red until the Implicit Product-Needs,
Universal Accessibility & Completeness Expander lands: the BASE §10
screen-reader/ergonomics base-layer rule, infer_implicit_product_needs
(injectable JSON LLM seam + deterministic archetype fallback, respecting
VISION.md Explicit Non-Goals), <implicit_product_needs> injection into
the Stage 1-3 prompts with ticket/red-test enforcement, the plain-English
pre-plan-lock confirmation cue in ARCHITECT_SYSTEM_PROMPT (frozen
framing/ordering pins asserted, never relaxed), and the pure static
UI audit write_guard.audit_ui_accessibility_and_wiring. Hermetic per
§6.5: fake chat/run seams, tmp_path fixtures only - no network, no
subprocesses, no sleeps.
"""
import json
from pathlib import Path

import architect_compiler as ac
import write_guard

ROOT = Path(__file__).resolve().parent.parent


def _base_doc():
    return (ROOT / "BASE_ARCHITECTURE.md").read_text(encoding="utf-8")


def _flat(text):
    return " ".join(text.lower().split())


def _vision(non_goals):
    return ("# Project Vision\n\n## Core Purpose\nA demo.\n\n"
            "## Target Users & Scale Tier\nSolo.\n\n"
            "## In-Scope MVP / v1.0 Ship Criteria\n- [ ] a\n\n"
            "## Explicit Non-Goals (Scope Boundaries)\n" + non_goals + "\n")


ARCH_MD = (
    "# Demo\n\n"
    "## Overview\nA demo project.\n\n"
    "## Directory Layout\ncore.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\n"
    "def func_a() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)

CLEAN_TEST_SRC = "def test_core_marker():\n    assert True\n"


def make_manifest():
    return {
        "project_name": "demo",
        "tickets": [
            {
                "id": "T1",
                "title": "core module",
                "depends_on": [],
                "scope_files": ["core.py"],
                "spec_refs": ["ARCHITECTURE.md Overview"],
                "verify_cmd": ".venv/bin/python -m pytest tests/test_core.py -q",
                "notes": "core.func_a",
            },
        ],
    }


class FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0)


class FakeRun:
    def __init__(self, rc=0, out="collected 1 item"):
        self.rc = rc
        self.out = out
        self.calls = []

    def __call__(self, cmd, cwd, timeout=180):
        self.calls.append((cmd, cwd, timeout))
        return self.rc, self.out


def _stage_replies():
    return [
        "```markdown\n" + ARCH_MD + "```",
        "```json\n" + json.dumps(make_manifest()) + "```",
        '<file path="tests/test_core.py">\n' + CLEAN_TEST_SRC + "</file>",
    ]


# --- A. BASE_ARCHITECTURE.md §10: the accessibility base-layer rule -----------

def test_base_accessibility_section_exists():
    base = _base_doc()
    assert ("## 10. Universal Accessibility, Screen Readers & "
            "Ergonomics") in base
    # append-only guard: every earlier section stays intact
    assert "## 1. Two-Step TDD" in base
    assert "## 9. Scale tiers & backend selection" in base


def test_base_screen_reader_rules():
    flat = _flat(_base_doc())
    for pin in ("<main>", "<header>", "<nav>", "<button>", "<label>",
                "<h1>", "<h3>", "high contrast mode, off",
                "never raw ids or snake_case codes",
                'alt=""', 'aria-hidden="true"', 'aria-live="polite"',
                "aria-label", "screen readers skip noise"):
        assert pin in flat, pin


def test_base_visual_motor_pacing_cli_rules():
    flat = _flat(_base_doc())
    for pin in ("font size >= 16px", "high-contrast", "44x44px",
                "tab, enter/space, escape", "responsive layouts",
                "reduced-motion", "forced timers", "--help",
                "plain-english error messages", "no_color",
                "never color alone"):
        assert pin in flat, pin


def test_base_umbrella_rule_and_audit_pointer():
    flat = _flat(_base_doc())
    assert "even when the user never mentions accessibility" in flat
    assert "vision.md explicit non-goals" in flat
    assert "unless" in flat
    assert "audit_ui_accessibility_and_wiring" in flat


# --- B. infer_implicit_product_needs: shape, fallback, LLM seam, non-goals ----

def test_infer_shape_and_determinism():
    goal = "a tiny todo list app"
    out = ac.infer_implicit_product_needs(goal)
    assert isinstance(out, dict)
    assert list(out) == list(ac.IMPLICIT_NEED_CATEGORIES)
    for items in out.values():
        assert isinstance(items, list)
        assert items and all(isinstance(i, str) and i.strip() for i in items)
    assert ac.infer_implicit_product_needs(goal) == out
    bare = ac.infer_implicit_product_needs(None)
    assert list(bare) == list(ac.IMPLICIT_NEED_CATEGORIES)


def test_infer_bare_prompt_gets_accessibility_baseline():
    out = ac.infer_implicit_product_needs("make me a thing")
    joined = " ".join(out["universal_accessibility"]).lower()
    for pin in ("aria-label", "high contrast mode, off", "snake_case",
                'alt=""', "aria-hidden", "aria-live", "16px", "44x44",
                "tab, enter/space, escape", "reduced-motion", "no_color",
                "--help", "never raw ids"):
        assert pin in joined, pin


def test_infer_archetype_additions():
    game = ac.infer_implicit_product_needs("a tile matching game")
    assert "tiles, cards, sprites" in " ".join(
        game["end_to_end_interactive_wiring"]).lower()
    cli = ac.infer_implicit_product_needs("a cli todo tool")
    assert "command-line arguments" in " ".join(
        cli["lifecycle_and_navigation"]).lower()
    plain = ac.infer_implicit_product_needs("make me a thing")
    assert "command-line arguments" not in " ".join(
        plain["lifecycle_and_navigation"]).lower()
    form = ac.infer_implicit_product_needs("a todo list app")
    assert "form fields validate" in " ".join(
        form["end_to_end_interactive_wiring"]).lower()


def test_infer_lifecycle_items():
    out = ac.infer_implicit_product_needs("a tiny todo list app")
    joined = " ".join(out["lifecycle_and_navigation"]).lower()
    for pin in ("clean launch", "exit, close, or menu", "new-session",
                "responsive"):
        assert pin in joined, pin


def test_infer_interactive_wiring_items():
    out = ac.infer_implicit_product_needs("a tiny todo list app")
    joined = " ".join(out["end_to_end_interactive_wiring"]).lower()
    for pin in ("mouse, touch, keyboard", "immediate visual feedback",
                "decorative-only"):
        assert pin in joined, pin


def test_infer_persistence_items():
    out = ac.infer_implicit_product_needs("a tiny todo list app")
    joined = " ".join(
        out["state_persistence_and_recovery"]).lower()
    for pin in ("persists safely", "undo or reset", "invalid input",
                "plain-english", "dead-end"):
        assert pin in joined, pin


def test_infer_llm_seam_parses_json_and_falls_back():
    goal = "a tiny todo list app"
    payload = {cat: ["MARKER-" + cat]
               for cat in ac.IMPLICIT_NEED_CATEGORIES}
    out = ac.infer_implicit_product_needs(
        goal, chat_fn=lambda prompt: json.dumps(payload))
    assert out == payload
    fallback = ac.infer_implicit_product_needs(goal)
    for bad in ("not json", "[]", '{"unexpected": 1}', None):
        got = ac.infer_implicit_product_needs(goal, chat_fn=lambda p, b=bad: b)
        assert got == fallback, bad

    def boom(prompt):
        raise RuntimeError("model down")

    assert ac.infer_implicit_product_needs(goal, chat_fn=boom) == fallback


def test_infer_respects_vision_non_goals():
    acc_out = ac.infer_implicit_product_needs(
        "a tiny todo app", _vision("No accessibility features in v1."))
    assert acc_out["universal_accessibility"] == []
    assert acc_out["lifecycle_and_navigation"]
    assert acc_out["end_to_end_interactive_wiring"]
    pers_out = ac.infer_implicit_product_needs(
        "a tiny todo app", _vision("No undo history and no offline storage."))
    assert pers_out["state_persistence_and_recovery"] == []
    assert pers_out["universal_accessibility"]
    assert ac.infer_implicit_product_needs("x", "") == \
        ac.infer_implicit_product_needs("x")


# --- C. Stage 1-3 injection + compile_project integration ---------------------

def test_stage1_prompt_injects_implicit_needs():
    prompt = ac.build_architecture_prompt(
        [{"role": "user", "content": "a tiny todo list app"}])
    assert "<implicit_product_needs>" in prompt
    assert "</implicit_product_needs>" in prompt
    low = prompt.lower()
    assert "lifecycle and navigation:" in low
    assert "universal accessibility:" in low
    assert "high contrast mode, off" in low
    assert "lifecycle controls in the overview" in low


def test_stage2_prompt_injects_ticket_enforcement():
    prompt = ac.build_tasks_prompt(
        "## Overview\nA tiny todo list app.", "idea")
    assert "<implicit_product_needs>" in prompt
    low = prompt.lower()
    assert "at least one ticket per" in low
    assert "interactive wiring" in low
    assert "verify_cmd tests covering it" in low


def test_stage3_prompt_injects_red_first_enforcement():
    prompt = ac.build_tests_prompt(
        "## Overview\nA puzzle game with tiles.", {"tickets": []})
    assert "<implicit_product_needs>" in prompt
    low = prompt.lower()
    assert "failing-first red tests" in low
    assert "before any implementation code exists" in low
    assert "sprites" in low


def test_explicit_implicit_needs_override_and_empty():
    needs = {cat: ["MARKER-C4 " + cat]
             for cat in ac.IMPLICIT_NEED_CATEGORIES}
    prompt = ac.build_architecture_prompt("idea", implicit_needs=needs)
    assert "marker-c4 universal_accessibility" in prompt.lower()
    empty = {cat: [] for cat in ac.IMPLICIT_NEED_CATEGORIES}
    prompt2 = ac.build_architecture_prompt("idea", implicit_needs=empty)
    assert "<implicit_product_needs>" not in prompt2


def test_builders_derive_standalone():
    prompt = ac.build_architecture_prompt(None)
    assert "<implicit_product_needs>" in prompt
    prompt_bare = ac.build_architecture_prompt(["a bare string turn"])
    assert "<implicit_product_needs>" in prompt_bare
    prompt3 = ac.build_tests_prompt("a puzzle game board", {})
    assert "sprites" in prompt3


def test_compile_project_injects_needs_into_all_stages(tmp_path):
    target = tmp_path / "workspace"
    chat = FakeChat(_stage_replies())
    run = FakeRun()
    ok, manifest, errors, written = ac.compile_project(
        {}, [{"role": "user", "content": "a tiny todo list app"}],
        str(target), chat, run)
    assert ok is True and errors == []
    assert manifest["project_name"] == "demo"
    assert len(chat.prompts) == 3
    for prompt in chat.prompts:
        assert "<implicit_product_needs>" in prompt


def test_compile_repair_prompt_carries_needs(tmp_path):
    chat = FakeChat(["```markdown\n# Only\n\n## Overview\nthin\n```",
                     "```markdown\n" + ARCH_MD + "```",
                     "```json\n" + json.dumps(make_manifest()) + "```",
                     '<file path="tests/test_core.py">\n'
                     + CLEAN_TEST_SRC + "</file>"])
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "demo idea", str(tmp_path / "w"), chat, FakeRun())
    assert ok is True and not errors
    assert "<implicit_product_needs>" in chat.prompts[1]


def test_compile_project_honors_vision_non_goals(tmp_path):
    target = tmp_path / "workspace"
    target.mkdir(parents=True)
    (target / "VISION.md").write_text(
        _vision("No accessibility features in v1."), encoding="utf-8")
    chat = FakeChat(_stage_replies())
    ok, _manifest, errors, _written = ac.compile_project(
        {}, [{"role": "user", "content": "a tiny todo list app"}],
        str(target), chat, FakeRun())
    assert ok is True and not errors
    low = chat.prompts[0].lower()
    assert "<implicit_product_needs>" in low
    # The accessibility category is emptied by the VISION.md non-goal;
    # the other categories (and their items) still ride the block.
    assert "universal accessibility:" not in low
    assert "lifecycle and navigation:" in low
    assert "clean launch" in low


# --- D. write_guard.audit_ui_accessibility_and_wiring (static, pure) ----------

def test_audit_clean_html_and_garbage():
    clean = ('<main><h1>Hi</h1>'
             '<button onclick="go()">High contrast mode, off</button>'
             '<img src="a.png" alt="A red tile">'
             '<p style="font-size: 16px">x</p></main>')
    assert write_guard.audit_ui_accessibility_and_wiring(clean) == []
    assert write_guard.audit_ui_accessibility_and_wiring(None) == []
    assert write_guard.audit_ui_accessibility_and_wiring("") == []
    assert write_guard.audit_ui_accessibility_and_wiring(12345) == []


def test_audit_img_alt():
    out = write_guard.audit_ui_accessibility_and_wiring(
        '<img src="a.png">')
    assert any("alt" in f for f in out)
    assert write_guard.audit_ui_accessibility_and_wiring(
        '<img src="a.png" alt="">') == []
    assert write_guard.audit_ui_accessibility_and_wiring(
        '<img src="a.png" alt="A red tile">') == []


def test_audit_unlabelled_button():
    out = write_guard.audit_ui_accessibility_and_wiring(
        '<main><button></button></main>')
    assert any("label" in f for f in out)
    assert write_guard.audit_ui_accessibility_and_wiring(
        '<main><button aria-label="High contrast mode, off" '
        'onclick="toggle()"></button></main>') == []
    out2 = write_guard.audit_ui_accessibility_and_wiring(
        '<main><button onclick="x()">Save</button></main>')
    assert not any("label" in f for f in out2)


def test_audit_code_like_aria_label():
    for bad in ('<button aria-label="submit_btn">x</button>',
                '<button aria-label="submitBtn">x</button>',
                '<button aria-label="SUBMIT_BTN">x</button>'):
        out = write_guard.audit_ui_accessibility_and_wiring(
            '<main><button onclick="x()">' + bad + '</button></main>')
        assert any("code" in f for f in out), bad
    good = write_guard.audit_ui_accessibility_and_wiring(
        '<main><button aria-label="High contrast mode, off" '
        'onclick="x()"></button></main>')
    assert not any("code" in f for f in good)


def test_audit_dead_button():
    wired_out = write_guard.audit_ui_accessibility_and_wiring(
        '<main><button onclick="save()">Save</button></main>')
    assert not any("dead" in f for f in wired_out)
    dead_out = write_guard.audit_ui_accessibility_and_wiring(
        '<main><button>Save</button></main>')
    assert any("dead" in f for f in dead_out)
    for wired in ('<button type="submit">Go</button>',
                  "<button type='submit'>Go</button>",
                  '<button data-action="save">Go</button>',
                  '<button form="f1">Go</button>'):
        out = write_guard.audit_ui_accessibility_and_wiring(
            '<main>' + wired + '</main>')
        assert not any("dead" in f for f in out), wired


def test_audit_sub_12px_font():
    for bad in ("font-size: 10px", "font-size:11.5px", "FONT-SIZE: 8PX"):
        out = write_guard.audit_ui_accessibility_and_wiring(
            '<p style="%s">x</p>' % bad)
        assert any("12px" in f for f in out), bad
    for good in ("font-size: 12px", "font-size: 16px", "font-size: 1rem"):
        out = write_guard.audit_ui_accessibility_and_wiring(
            '<p style="%s">x</p>' % good)
        assert out == [], good


# --- E. ARCHITECT_SYSTEM_PROMPT: pre-plan-lock confirmation cue ---------------

def test_system_prompt_confirms_implicit_needs_before_plan_lock():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    assert "implicit" in low
    assert "table-stakes" in low
    assert "screen-reader" in low
    assert "before locking the plan" in low
    assert "plain-english" in low
    assert "base_architecture.md section 10" in low
    assert "vision.md explicit non-goals" in low


def test_system_prompt_frozen_ordering_and_framing_intact():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert ac.CONSENSUS_OPENING in prompt
    assert ac.CONSENSUS_CLOSING in prompt
    assert "Systems Architect" in prompt
    assert prompt.index("clarifying") < prompt.index(ac.CONSENSUS_OPENING)
    assert (prompt.index(ac.CONSENSUS_OPENING)
            < prompt.index(ac.CONSENSUS_CLOSING))


# --- F. tasks.json guard -------------------------------------------------------

def test_t59_manifest_entry_present_and_well_formed():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = [t for t in data.get("tickets", []) if t.get("id") == "T59"]
    assert len(tickets) == 1
    t59 = tickets[0]
    assert t59["status"] in ("pending", "done")
    assert {"T55", "T58"} <= set(t59["depends_on"])
    assert t59["verify_cmd"] == (
        ".venv/bin/python -m pytest tests/test_implicit_product_needs.py -q")
    scope = t59["scope_files"]
    for name in ("BASE_ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
                 "ARCHITECTURE.md", "architect_compiler.py",
                 "write_guard.py", "tasks.json",
                 "tests/test_implicit_product_needs.py"):
        assert name in scope