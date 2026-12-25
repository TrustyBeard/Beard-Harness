"""Two-step TDD suite for ticket T60 (ARCHITECTURE.md §14.15).

Committed red up front; stays red until the Visual UX/UI Design,
Aesthetic Craft, High-FPS Responsiveness & Resilience/Storage baseline
lands: BASE_ARCHITECTURE.md §11-§13 rules (incl. the universal domain
& operational profile matrix), synthesize_ui_design_spec (domain
presets, headless skip, LLM seam + fallback, non-goal respect),
infer_implicit_product_needs performance/storage/domain propagation,
<ui_design_spec> injection across Stage 1-3, the system-prompt
visual-style confirmation cue (frozen pins asserted, never relaxed),
and the write_guard design-coherence / multi-stack performance /
aggregator audits. Hermetic per §6.5: fake chat/run seams, tmp_path
fixtures only - no network, no subprocesses, no sleeps.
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


def _spec_join(spec):
    """Every string value in a design spec, flattened + lowered."""
    out = []
    for value in spec.values():
        if isinstance(value, dict):
            for key, item in value.items():
                out.append(str(key) + ": " + str(item))
        elif isinstance(value, (list, tuple)):
            out.extend(str(i) for i in value)
        else:
            out.append(str(value))
    return _flat(" ".join(out))


# --- A. BASE_ARCHITECTURE.md §11: UX design, aesthetic craft & comfort ------

def test_base_ux_section_exists_and_palette_tokens():
    base = _base_doc()
    assert ("## 11. Visual UX/UI Design, Aesthetic Craft & "
            "Operational Comfort") in base
    # append-only guard: earlier sections stay intact
    assert "## 1. Two-Step TDD" in base
    assert "## 9. Scale tiers & backend selection" in base
    assert "## 10. Universal Accessibility, Screen Readers & " in base
    flat = _flat(base)
    for pin in (":root", "--bg", "--surface", "--surface-elevated",
                "--text", "--muted", "--accent", "--border", "--radius",
                "--shadow", "60-30-10", "60% calm neutral canvas",
                "30% elevated card surfaces",
                "10% single primary accent",
                "pure-black/pure-white glare",
                "eye-comfort theme toggle"):
        assert pin in flat, pin


def test_base_depth_rhythm_tactile_polish():
    flat = _flat(_base_doc())
    for pin in ("box-shadow", "hairline borders", "radius scale",
                "8pt spacing scale",
                "4px, 8px, 16px, 24px, 32px, 48px",
                "inline-flex; align-items: center",
                "micro-transitions", "prefers-reduced-motion",
                "optical center alignment"):
        assert pin in flat, pin


def test_base_familiar_conventions_jakobs_law():
    flat = _flat(_base_doc())
    for pin in ("jakob's law", "mystery icons",
                "clear top header/title", "structured main workspace",
                "consistent navigation placement",
                "plain-english labels paired with any icon",
                "on the left, primary action on the right"):
        assert pin in flat, pin


def test_base_fitts_reach_spacing_zero_shift():
    flat = _flat(_base_doc())
    for pin in ("fitts's law", "easy reach zones", "mis-tap",
                "buttons never jump mid-click", "zero layout shift",
                "destructive actions",
                "separated from primary actions",
                "reset`, `delete`, `clear`"):
        assert pin in flat, pin


def test_base_cognitive_load_safe_defaults():
    flat = _flat(_base_doc())
    for pin in ("works out of the box", "sensible defaults on first launch",
                "one clear primary action per view", "55-75ch",
                ">= 16px card padding", "progressive disclosure",
                "dismissible 1-sentence inline cue",
                "multi-step modal tutorials", "error/recovery states",
                "never wipe user input on error"):
        assert pin in flat, pin


def test_base_unmistakable_selection_forgiving_controls():
    flat = _flat(_base_doc())
    for pin in ("aria-current", "aria-pressed", "ctrl/cmd+z",
                "close/deselect", "never override standard browser/os hotkeys",
                "safe recovery without losing user progress"):
        assert pin in flat, pin


def test_base_domain_matrix_web_mobile_games():
    flat = _flat(_base_doc())
    for pin in ("universal domain & operational profile matrix",
                "package.json", "cargo.toml", "*.csproj",
                "project.godot", "pyproject.toml",
                "zero-build html5/css/es modules",
                "tkinter/curses", "dpi/resize handling",
                "non-blocking worker threads", "standard os shortcuts",
                "thumb-zone bottom controls", "48x48px",
                "safe-area insets", "offline-first cache",
                "reconnect sync", "portrait/landscape responsiveness",
                "canvas/webgl", "unity c#", "unreal c++",
                "godot gdscript", "deltatime loops",
                "< 16ms zero-windup input feedback",
                "pause/save/restart flow"):
        assert pin in flat, pin


def test_base_domain_matrix_ops_compliance_entry_research():
    flat = _flat(_base_doc())
    for pin in ("idempotent re-runs", "--dry-run", "non-tty `--yes` mode",
                "--json structured output", "secret redaction in logs",
                "clean exit codes", "strict input sanitization",
                "zero hardcoded secrets",
                "append-only timestamped audit trails",
                "source/citation traceability",
                "human confirmation before irreversible actions",
                "keyboard-only tab/enter flow", "mouse traps",
                "instant inline validation", "auto-saved drafts",
                "duplicate warnings", "bulk import/export",
                "deterministic seeded runs", "provenance saved with outputs",
                "chunked/streaming processing", "open-format exports",
                "audit_generated_ui_and_perf"):
        assert pin in flat, pin


# --- B. BASE_ARCHITECTURE.md §12: performance & snappy-feel -------------------

def test_base_performance_section_and_latency_budget():
    base = _base_doc()
    assert ("## 12. Performance, High-FPS & Snappy-Feel "
            "Responsiveness") in base
    flat = _flat(base)
    for pin in ("< 100ms", "< 16ms first-frame visual acknowledgment",
                "pointerdown", "keydown", "< 300ms local first paint",
                "background scans or network checks",
                "tab switch, filter, game move"):
        assert pin in flat, pin


def test_base_in_memory_async_persistence():
    flat = _flat(_base_doc())
    for pin in ("in-memory state", "asynchronously in the background",
                "optimistic ui updates",
                "rolling back with a plain-english message",
                "snap-out easing", "interruptible",
                "rapid clicks/taps are never blocked"):
        assert pin in flat, pin


def test_base_high_fps_loops():
    flat = _flat(_base_doc())
    for pin in ("requestanimationframe", "60hz", "120hz", "144hz+",
                "delta-time", "fixed-timestep", "setinterval(..., 16)",
                "gc stutters", "hot loops", "buffering rapid sequential inputs"):
        assert pin in flat, pin


def test_base_gpu_batching_bounded_lists_teardown():
    flat = _flat(_base_doc())
    for pin in ("gpu-composited properties", "transform", "opacity",
                "batch dom updates", "debounce", "150ms", "250ms",
                "<= 200` visible items", "teardown", "cleanup",
                "n+1 query/file-read loops"):
        assert pin in flat, pin


# --- C. BASE_ARCHITECTURE.md §13: resilience & bounded storage ----------------

def test_base_resilience_section_compact_storage():
    base = _base_doc()
    assert ("## 13. Fault Resilience, Bounded Storage & Local Data "
            "Ownership") in base
    flat = _flat(base)
    for pin in ("sqlite or compact json/markdown", "action events",
                "state deltas", "multi-mb files/pdfs/word documents",
                "heavy export documents on demand"):
        assert pin in flat, pin


def test_base_retention_caps_pruning():
    flat = _flat(_base_doc())
    for pin in ("bounded retention windows", "logs, undo stacks",
                "rolling `.bak` backups", "runaway storage growth"):
        assert pin in flat, pin


def test_base_atomic_writes_corrupted_recovery():
    flat = _flat(_base_doc())
    for pin in ("atomically", "temp + rename", "`.bak` backup",
                "valid defaults with a plain-english notice",
                "corrupted or missing"):
        assert pin in flat, pin


def test_base_timeout_offline_degradation():
    flat = _flat(_base_doc())
    for pin in ("network timeouts", "busy ports", "missing external services",
                "bounded timeouts", "plain-english retry",
                "raw stack traces", "hanging silently"):
        assert pin in flat, pin


def test_base_local_ownership_export_reset():
    flat = _flat(_base_doc())
    for pin in ("keep user data local", "zero hidden telemetry",
                "export/backup", "safe reset",
                "stores user progress or records"):
        assert pin in flat, pin


# --- D. synthesize_ui_design_spec: presets, headless skip, seam, non-goals ---

def test_synthesize_shape_determinism_and_presets():
    assert isinstance(ac.UI_DESIGN_PRESETS, dict)
    assert "game" in ac.UI_DESIGN_PRESETS
    assert "utility" in ac.UI_DESIGN_PRESETS
    spec = ac.synthesize_ui_design_spec("a tiny todo list app")
    assert isinstance(spec, dict)
    assert set(spec) == {"palette_tokens", "typography_scale",
                         "layout_architecture", "ergonomic_controls",
                         "anti_clutter_notes"}
    assert ac.synthesize_ui_design_spec("a tiny todo list app") == spec
    assert isinstance(spec["palette_tokens"], dict) and spec["palette_tokens"]
    for key in ("typography_scale", "layout_architecture",
                "ergonomic_controls", "anti_clutter_notes"):
        assert isinstance(spec[key], list) and spec[key]
        assert all(isinstance(i, str) and i.strip() for i in spec[key])
    # the framework-preservation rule rides every spec
    joined = _spec_join(spec)
    for pin in ("package.json", "cargo.toml", "*.csproj",
                "project.godot", "pyproject.toml"):
        assert pin in joined, pin


def test_synthesize_domain_presets():
    game = ac.synthesize_ui_design_spec("a tile matching game")
    gjoin = _spec_join(game)
    for pin in ("tactile low-glare board", "warm amber", "board workspace"):
        assert pin in gjoin, pin
    util = ac.synthesize_ui_design_spec("a tiny todo list app")
    ujoin = _spec_join(util)
    for pin in ("calm neutral canvas", "card surfaces",
                "single primary accent"):
        assert pin in ujoin, pin
    default = ac.synthesize_ui_design_spec("make me a thing")
    assert "card surfaces" in _spec_join(default)


def test_synthesize_headless_returns_none():
    for goal in ("a cli todo tool", "a terminal shell utility",
                 "a devops automation script", "a backend api service",
                 "a research data pipeline"):
        assert ac.synthesize_ui_design_spec(goal) is None, goal


def test_synthesize_llm_seam_valid_json():
    payload = {
        "palette_tokens": {"--bg": "calm", "--accent": "one"},
        "typography_scale": ["16px base"],
        "layout_architecture": ["header", "workspace"],
        "ergonomic_controls": ["reach zones"],
        "anti_clutter_notes": ["one primary action"],
    }
    out = ac.synthesize_ui_design_spec(
        "a tiny todo list app", chat_fn=lambda prompt: json.dumps(payload))
    assert out == payload


def test_synthesize_llm_seam_malformed_falls_back():
    goal = "a tiny todo list app"
    fallback = ac.synthesize_ui_design_spec(goal)
    for bad in ("not json", "[1, 2]", '{"palette_tokens": {}}', None):
        got = ac.synthesize_ui_design_spec(
            goal, chat_fn=lambda p, b=bad: b)
        assert got == fallback, bad

    def boom(prompt):
        raise RuntimeError("model down")

    assert ac.synthesize_ui_design_spec(goal, chat_fn=boom) == fallback


def test_synthesize_respects_vision_non_goals():
    excluded = _vision("No visual design system or custom theme.")
    assert ac.synthesize_ui_design_spec("a tiny todo app", excluded) is None
    assert ac.synthesize_ui_design_spec("a tiny todo app", "") is not None
    palette_off = _vision("No custom palette experiments.")
    assert ac.synthesize_ui_design_spec("a tiny todo app",
                                        palette_off) is None


def test_synthesize_domain_tailored_notes():
    mobile = _spec_join(ac.synthesize_ui_design_spec("a mobile fitness app"))
    for pin in ("thumb-zone", "safe-area insets", "portrait/landscape"):
        assert pin in mobile, pin
    desktop = _spec_join(ac.synthesize_ui_design_spec(
        "a desktop gui dashboard"))
    for pin in ("zero-build", "dpi/resize", "worker threads"):
        assert pin in desktop, pin
    entry = _spec_join(ac.synthesize_ui_design_spec(
        "a bulk csv data entry tool"))
    for pin in ("keyboard-only", "auto-saved drafts", "csv/json"):
        assert pin in entry, pin
    compliance = _spec_join(ac.synthesize_ui_design_spec(
        "a compliance audit tool"))
    for pin in ("sanitization", "audit trail", "irreversible"):
        assert pin in compliance, pin


def test_synthesize_implicit_needs_tailoring():
    goal = "a tiny todo list app"
    tailored = ac.synthesize_ui_design_spec(
        goal, implicit_needs={"universal_accessibility": ["x"],
                              "snappy_responsiveness": ["y"]})
    join = _spec_join(tailored)
    assert "focus-visible" in join
    assert "gpu-composited" in join
    plain = ac.synthesize_ui_design_spec(goal)
    assert "focus-visible" not in _spec_join(plain)
    assert plain == ac.synthesize_ui_design_spec(goal, implicit_needs=None)
    assert plain == ac.synthesize_ui_design_spec(
        goal, implicit_needs={"universal_accessibility": []})


# --- E. infer_implicit_product_needs: performance/storage/domain propagation --

def test_infer_new_categories_and_determinism():
    assert "snappy_responsiveness" in ac.IMPLICIT_NEED_CATEGORIES
    assert "domain_operational_defaults" in ac.IMPLICIT_NEED_CATEGORIES
    out = ac.infer_implicit_product_needs("a tiny todo list app")
    assert list(out) == list(ac.IMPLICIT_NEED_CATEGORIES)
    for items in out.values():
        assert items and all(isinstance(i, str) and i.strip()
                             for i in items)
    assert ac.infer_implicit_product_needs("a tiny todo list app") == out


def test_infer_snappy_responsiveness_items():
    out = ac.infer_implicit_product_needs("a tiny todo list app")
    joined = " ".join(out["snappy_responsiveness"]).lower()
    for pin in ("< 100ms", "requestanimationframe", "in-memory",
                "debounce", "teardown", "pointerdown"):
        assert pin in joined, pin


def test_infer_persistence_resilience_items():
    out = ac.infer_implicit_product_needs("a tiny todo list app")
    joined = " ".join(out["state_persistence_and_recovery"]).lower()
    for pin in ("delta", "retention", "atomic", "corrupted", "timeout",
                "telemetry", "export"):
        assert pin in joined, pin


def test_infer_snappy_category_non_goal_exclusion():
    out = ac.infer_implicit_product_needs(
        "a tiny todo app", _vision("No performance tuning in v1."))
    assert out["snappy_responsiveness"] == []
    assert out["lifecycle_and_navigation"]
    assert out["domain_operational_defaults"]


def test_infer_domain_profiles():
    mobile = " ".join(ac.infer_implicit_product_needs(
        "a mobile fitness app")["domain_operational_defaults"]).lower()
    for pin in ("thumb-zone", "safe-area insets", "offline-first"):
        assert pin in mobile, pin
    ops = " ".join(ac.infer_implicit_product_needs(
        "a devops automation tool")["domain_operational_defaults"]).lower()
    for pin in ("idempotent", "--dry-run", "exit codes"):
        assert pin in ops, pin
    research = " ".join(ac.infer_implicit_product_needs(
        "a research data pipeline")["domain_operational_defaults"]).lower()
    for pin in ("seeded", "provenance", "streaming"):
        assert pin in research, pin
    game = " ".join(ac.infer_implicit_product_needs(
        "a tile matching game")["domain_operational_defaults"]).lower()
    for pin in ("deltatime", "pause/save/restart"):
        assert pin in game, pin
    compliance = " ".join(ac.infer_implicit_product_needs(
        "a compliance audit tool")["domain_operational_defaults"]).lower()
    for pin in ("sanitization", "audit trails", "irreversible"):
        assert pin in compliance, pin
    entry = " ".join(ac.infer_implicit_product_needs(
        "a bulk csv data entry tool")["domain_operational_defaults"]).lower()
    for pin in ("mouse traps", "csv/json", "drafts"):
        assert pin in entry, pin


def test_infer_domain_stack_preservation_baseline():
    joined = " ".join(ac.infer_implicit_product_needs(
        "make me a thing")["domain_operational_defaults"]).lower()
    for pin in ("package.json", "cargo.toml", "*.csproj",
                "project.godot", "pyproject.toml", "out of the box"):
        assert pin in joined, pin


# --- F. Stage 1-3 <ui_design_spec> injection + compile integration -----------

def test_stage1_injects_ui_design_spec():
    prompt = ac.build_architecture_prompt(
        [{"role": "user", "content": "a tile matching game"}])
    assert "<ui_design_spec>" in prompt
    assert "</ui_design_spec>" in prompt
    low = prompt.lower()
    assert "palette tokens, layout architecture" in low
    assert "warm amber" in low


def test_stage2_injects_ui_design_spec():
    prompt = ac.build_tasks_prompt(
        "## Overview\nA tile matching game.", "idea")
    assert "<ui_design_spec>" in prompt
    low = prompt.lower()
    assert "at least one dedicated polish ticket" in low


def test_stage3_injects_ui_design_spec():
    prompt = ac.build_tests_prompt(
        "## Overview\nA tile matching game.", {"tickets": []})
    assert "<ui_design_spec>" in prompt
    low = prompt.lower()
    assert "red-test the <ui_design_spec>" in low
    assert "assert design tokens, focus styling" in low


def test_ui_spec_override_and_cli_absence():
    spec = {"palette_tokens": {"--bg": "MARKER-F4"},
            "typography_scale": ["16px"], "layout_architecture": ["hdr"],
            "ergonomic_controls": ["reach"], "anti_clutter_notes": ["calm"]}
    prompt = ac.build_architecture_prompt(
        "idea", ui_design_spec=spec)
    assert "marker-f4" in prompt.lower()
    cli_prompt = ac.build_architecture_prompt("a cli todo tool")
    assert "<ui_design_spec>" not in cli_prompt


def test_builders_derive_ui_spec_standalone():
    prompt = ac.build_architecture_prompt(None)
    assert "<ui_design_spec>" in prompt
    prompt3 = ac.build_tests_prompt("a puzzle game board", {})
    assert "warm amber" in prompt3.lower()


def test_compile_project_injects_ui_spec_all_stages(tmp_path):
    chat = FakeChat(_stage_replies())
    ok, _manifest, errors, _written = ac.compile_project(
        {}, [{"role": "user", "content": "a tile matching game"}],
        str(tmp_path / "visual"), chat, FakeRun())
    assert ok is True and not errors
    assert len(chat.prompts) == 3
    for prompt in chat.prompts:
        assert "<ui_design_spec>" in prompt
    cli_chat = FakeChat(_stage_replies())
    ok2, _m2, errors2, _w2 = ac.compile_project(
        {}, [{"role": "user", "content": "a cli todo tool"}],
        str(tmp_path / "headless"), cli_chat, FakeRun())
    assert ok2 is True and not errors2
    for prompt in cli_chat.prompts:
        assert "<ui_design_spec>" not in prompt


def test_compile_repair_prompt_carries_ui_spec(tmp_path):
    chat = FakeChat(["```markdown\n# Only\n\n## Overview\nthin\n```",
                     "```markdown\n" + ARCH_MD + "```",
                     "```json\n" + json.dumps(make_manifest()) + "```",
                     '<file path="tests/test_core.py">\n'
                     + CLEAN_TEST_SRC + "</file>"])
    ok, _manifest, errors, _written = ac.compile_project(
        {}, "a tile matching game", str(tmp_path / "w"), chat, FakeRun())
    assert ok is True and not errors
    assert "<ui_design_spec>" in chat.prompts[1]


# --- G. ARCHITECT_SYSTEM_PROMPT: visual-style pre-lock confirmation cue ------

def test_system_prompt_visual_style_confirmation_cue():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    low = prompt.lower()
    for pin in ("visual style", "snappy-feel", "60-30-10", "sub-100ms",
                "domain operational defaults",
                "base_architecture.md sections 11 through 13",
                "plain-english pre-lock confirmation"):
        assert pin in low, pin
    # frozen T59 paragraph stays intact and ordered around the new cue
    assert "base_architecture.md section 10" in low
    assert "vision.md explicit non-goals" in low
    cue_at = low.find("visual style")
    disc_at = low.find("clarifying")
    open_at = prompt.find(ac.CONSENSUS_OPENING)
    assert cue_at > disc_at and open_at > low.find(
        "non-goals exclude", cue_at)


def test_system_prompt_frozen_framing_untouched():
    prompt = ac.ARCHITECT_SYSTEM_PROMPT
    assert "systems architect" in prompt.lower()
    assert "senior software architect" in prompt.lower()
    assert ac.CONSENSUS_OPENING in prompt
    assert ac.CONSENSUS_CLOSING in prompt
    low = prompt.lower()
    for pin in ("table-stakes", "screen-reader",
                "before locking the plan", "plain-english"):
        assert pin in low, pin
    open_at = prompt.find(ac.CONSENSUS_OPENING)
    close_at = prompt.find(ac.CONSENSUS_CLOSING)
    clarifying_at = low.find("clarifying")
    assert clarifying_at < open_at < close_at


# --- H. write_guard: coherence, multi-stack performance, aggregator ----------

def test_coherence_flags_missing_tokens():
    html = ('<!doctype html>\n<html><head><meta name="viewport" '
            'content="width=device-width">\n<style>body{margin:0}'
            '</style>\n</head><body><button>Go</button></body></html>\n')
    findings = write_guard.audit_ui_design_coherence(html)
    assert any("root" in f.lower() and "design tokens" in f.lower()
               for f in findings)
    assert findings == write_guard.audit_ui_design_coherence(html)


def test_coherence_flags_missing_focus_and_sprawl():
    parts = ["<html><body>"]
    for i in range(12):
        parts.append('<div style="color: red">%d</div>' % i)
    parts.append("<button>Go</button></body></html>")
    html_text = "\n".join(parts)
    findings = write_guard.audit_ui_design_coherence(html_text)
    low = [f.lower() for f in findings]
    assert any("inline style sprawl" in f for f in low)
    assert any("focus" in f for f in low)


def test_coherence_flags_leaks_and_viewport():
    html = ('<html><head><style>:root{--x:1}button:focus{outline:2px}'
            '</style></head><body><p>{{ user_name }} and '
            '<span>score: NaN</span></p></body></html>')
    findings = write_guard.audit_ui_design_coherence(html)
    low = [f.lower() for f in findings]
    assert any("{{" in f for f in low)
    assert any("nan" in f for f in low)
    assert any("viewport" in f for f in low)
    ok_html = ('<!doctype html><html><head><meta name="viewport" '
               'content="width=device-width"><style>:root{--x:1}'
               'button:focus{outline:2px}</style></head><body>'
               '<button>Go</button></body></html>')
    assert write_guard.audit_ui_design_coherence(ok_html) == []


def test_perf_flags_timers_and_sync_xhr():
    bad = ("timer = setInterval(() => tick(), 250);\n"
           "const xhr = new XMLHttpRequest();\n"
           "xhr.open('GET', '/data', false);\n")
    findings = write_guard.audit_runtime_performance_patterns(bad)
    low = [f.lower() for f in findings]
    assert any("setinterval without clearinterval" in f for f in low)
    assert any("synchronous xmlhttprequest" in f for f in low)


def test_perf_flags_css_and_hardcoded_loops():
    css = ("a { transition: all 0.2s; }\n"
           "b { transition: top 0.2s, left 0.2s; }\n")
    findings = write_guard.audit_runtime_performance_patterns(css)
    low = [f.lower() for f in findings]
    assert any("transition: all" in f for f in low)
    assert any("top/left/width/height" in f for f in low)
    loop = "setInterval(() => draw(), 16);\nclearInterval(timer);\n"
    findings2 = write_guard.audit_runtime_performance_patterns(loop)
    assert any("requestanimationframe" in f.lower() for f in findings2)
    clean = ("let timer = setInterval(() => tick(), 250);\n"
             "clearInterval(timer);\n"
             "requestAnimationFrame(frame);\n")
    assert write_guard.audit_runtime_performance_patterns(clean) == []


def test_perf_flags_engine_churn_and_frame_loop_sleeps():
    cs = ("void Start() { obj = GameObject.Find(\"Tile\"); }\n"
          "void Update() { GetComponent<Transform>(); }\n")
    findings = write_guard.audit_runtime_performance_patterns(cs)
    low = [f.lower() for f in findings]
    assert any("gameobject.find" in f for f in low)
    assert any("getcomponent" in f for f in low)
    godot = ("func _process(delta):\n\tOS.delay_msec(50)\n")
    findings2 = write_guard.audit_runtime_performance_patterns(godot)
    assert any("os.delay_msec" in f.lower() for f in findings2)
    clean_loop = ("void Update() {\n"
                  "\tdelta = Time.deltaTime;\n}\n")
    assert write_guard.audit_runtime_performance_patterns(clean_loop) == []
    sleep_only = ("void Shutdown() {\n"
                  "\tThread.Sleep(100);\n}\n")
    assert write_guard.audit_runtime_performance_patterns(sleep_only) == []


def test_coherence_and_perf_never_raise():
    for bad in (None, 42, ""):
        findings = write_guard.audit_ui_design_coherence(bad)
        assert isinstance(findings, list) and findings == []
        findings2 = write_guard.audit_runtime_performance_patterns(bad)
        assert isinstance(findings2, list) and findings2 == []
    # odd types never raise either - they may produce findings, not crash
    for weird in ({"a": 1}, [1, 2], 3.5):
        assert isinstance(write_guard.audit_ui_design_coherence(weird),
                          list)
        assert isinstance(write_guard.audit_runtime_performance_patterns(
            weird), list)


def test_aggregator_routes_multi_stack_files():
    html = ('<button onclick="go()">Go</button><button>Save</button>'
            '<script>setInterval(t, 250);</script>'
            '<style>div{color:red}</style>')
    out = write_guard.audit_generated_ui_and_perf(html, "app.html")
    kinds = " | ".join(out).lower()
    assert "dead button" in kinds or "wiring" in kinds
    assert "design tokens" in kinds or "inline style" in kinds
    assert "setinterval" in kinds
    css_out = write_guard.audit_generated_ui_and_perf(
        "a { transition: all 0.2s; }", "app.css")
    assert any("transition: all" in f.lower() for f in css_out)
    js_out = write_guard.audit_generated_ui_and_perf(
        "setInterval(t, 250);", "app.js")
    assert any("setinterval" in f.lower() for f in js_out)
    for name in ("game.cs", "main.cpp", "util.h", "player.gd", "core.py"):
        found = write_guard.audit_generated_ui_and_perf(
            "void Update() { OS.delay_msec(5); }", name)
        assert any("delay_msec" in f.lower() for f in found), name
    assert write_guard.audit_generated_ui_and_perf(html, "notes.txt") == []
    assert write_guard.audit_generated_ui_and_perf(html, "") == []


# --- I. Manifest guard -------------------------------------------------------

def test_t60_manifest_entry_valid():
    manifest = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    t60 = [t for t in manifest["tickets"] if t["id"] == "T60"]
    assert len(t60) == 1
    entry = t60[0]
    assert entry["depends_on"] == ["T58", "T59"]
    assert "tests/test_ux_design_and_performance.py" in entry["scope_files"]
    assert entry["verify_cmd"].endswith(
        "tests/test_ux_design_and_performance.py -q")