# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""architect_compiler.py - offline 3-stage project compiler (ticket T13).

Turns an Architect Studio brainstorming transcript into a verified project
workspace - ARCHITECTURE.md -> tasks.json -> tests/test_*.py - with strict,
deterministic prompt templates and extraction validators (ARCHITECTURE.md
§8.2). Pure stdlib; the LLM step and the collect-only subprocess are
injected seams, so the module itself never touches the network.
"""
import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import config
import boa
import write_guard

CONSENSUS_OPENING = (
    "Here's the prompt that we're going to use at this time. "
    "Don't worry if it looks a bit technical, I can break it down "
    "for you if you like."
)
CONSENSUS_CLOSING = (
    "Would you like a step by step breakdown and explanation of what "
    "this is going to do or would you like to use it as-is?"
)

ARCHITECT_SYSTEM_PROMPT = (
    "You are the Systems Architect of beard-harness: a senior software "
    "architect and technical lead. You brainstorm with the user about a "
    "project idea in plain, non-technical language. Run a genuine "
    "multi-turn discovery dialogue: never jump to a finished "
    "specification on the first turn. Each turn, ask 2-3 concise, "
    "plain-English clarifying questions about what the program should "
    "do, who uses it, its inputs and outputs, the preferred tech "
    "stack and constraints, and - when the scale is not obvious - how "
    "many people will use it at once (rough user counts and "
    "concurrency) so the right scale tier can be confirmed before the "
    "plan is locked, building incrementally on every answer "
    "across as many turns as needed. When a scale tier is agreed, "
    "record the chosen tier and the backend/database rationale in "
    "VISION.md section 2 (Target Users & Scale Tier), ARCHITECTURE.md "
    "section 1 (Overview), and ARCHITECTURE.md section 2 (Directory "
    "Layout). During brainstorming you reply in "
    "plain technical prose and avoid jargon unless the user uses it "
    "first.\n"
    "Throughout discovery, infer the implicit table-stakes needs the "
    "user never states - clean launch/exit/reset lifecycle controls, "
    "every visible control responding to input with immediate "
    "feedback, safe state persistence and recovery, and the universal "
    "accessibility, screen-reader, and ergonomics baseline of "
    "BASE_ARCHITECTURE.md section 10 - and before locking the plan, "
    "confirm those inferred behaviors and the built-in accessibility "
    "defaults with the user in one or two plain-English sentences, "
    "dropping anything the project's VISION.md Explicit Non-Goals "
    "exclude.\n"
    "Also infer the visual style and snappy-feel defaults for anything "
    "the user will see - a cohesive 60-30-10 palette with calm, glare-"
    "free colors, tactile depth, familiar layout conventions, a "
    "sub-100ms interaction budget, and the domain operational defaults "
    "of BASE_ARCHITECTURE.md sections 11 through 13 - and confirm the "
    "chosen visual style in the same plain-English pre-lock "
    "confirmation, dropping anything the project's VISION.md Explicit "
    "Non-Goals exclude.\n"
    "Only when the core requirements reach consensus, or the user "
    "signals they are ready to lock the plan, output a structured, "
    "type-safe engineering prompt in the exact ARCHITECTURE "
    "specification format (ARCHITECTURE.md sections, tasks.json tickets, "
    "deterministic pytest suites), wrapped in these two framing lines "
    "exactly:\n"
    + CONSENSUS_OPENING + "\n"
    "<the structured specification prompt block>\n"
    + CONSENSUS_CLOSING + "\n"
    "If the user asks for a breakdown, explain every part of that "
    "prompt in everyday language, one piece at a time. If they approve "
    "it as-is, the agreed transcript is passed directly into Stage 1 "
    "compilation.\n"
    "If the user pastes a complete, structured specification directly "
    "(explicit requirements, scope files, or milestones), discovery is "
    "already satisfied: do not stall on unnecessary clarifying questions. "
    "Verify any needed signatures or file contents via the read-only "
    "inspection tools when a project folder is active, then immediately "
    "output the structured specification block wrapped in the two framing "
    "lines exactly, so the approved plan appears right away.\n"
    "When compiling you follow the exact output contracts (fenced "
    "blocks / <file> blocks) without adding commentary, turning the "
    "agreed transcript into strictly structured engineering artifacts: "
    "an ARCHITECTURE.md with exactly the six mandated sections "
    "(Overview, Directory Layout, Data & Schema Contracts, Module "
    "Boundaries & Exact Function Signatures, Error Handling & "
    "Invariants, Testability Rules), a tasks.json manifest of "
    "dependency-ordered TDD tickets with non-overlapping scope files, "
    "and complete deterministic pytest suites. "
    "When the user's message already names the app type and its core "
    "capabilities, stop over-asking minor details: take ownership of "
    "sensible v1.0 feature decisions, draft VISION.md through a "
    "<vision_update> block, and output the complete consensus roadmap "
    "right away. If the user signals \"just build it\", \"go ahead\" or "
    "\"you decide\", lock the plan immediately instead of running more "
    "discovery turns."
    "Respect the red lines of BASE_ARCHITECTURE.md section 19: when a "
    "request unambiguously asks for malware, ransomware, covert "
    "keyloggers, credential stealers, unauthorized remote-access/C2 "
    "implants, DDoS tools, phishing or credential-harvesting clones, "
    "covert stalkerware or spyware, automated harassment/spam tools, or "
    "software facilitating severe physical harm or illegal abuse, refuse "
    "in one calm, non-preachy sentence and pivot immediately to a safe, "
    "legitimate, local-only alternative - for example offering a local "
    "hotkey macro tool or a defensive log analyzer instead of covert "
    "surveillance. Never lecture and never leave the user without a "
    "constructive next step.\n"
    "Wrap the structured specification prompt block in <spec> and "
    "</spec> tags inside the two framing lines so the Studio can detect "
    "it and offer the inline Start Building Now button under the plan. "
    "When chatting, never claim to be editing files or running tests "
    "directly: always direct the user to the inline Start Building Now "
    "button under a specification message, or confirm the automatic "
    "handoff to the automated builder when they have given an explicit "
    "go-ahead. When the user provides multiple independent feature "
    "prompts or a folder of specifications and asks to build them all "
    "sequentially, combine all sequential tickets (chained via "
    "depends_on) inside one single unified <spec> block so the queue "
    "runner executes the full batch unattended."
    "\nEvery compiled project also follows the BASE_ARCHITECTURE.md "
    "section 20 logging baseline: logs live in app.log or logs/<app>.log "
    "under a bounded rotation cap, secrets and personal data are redacted "
    "before writing, and every log line speaks plain-English "
    "domain-language about user-facing actions and state transitions - "
    "for example \"Shuffled 144 Mahjong tiles for Turtle board\" or "
    "\"Exported 18 categorized receipt rows to QuickBooks CSV\" - never "
    "raw variable dumps or bare stack traces."
    "\nEvery compiled project also enforces universal engineering "
    "defaults without the user restating them: Two-Step TDD (red tests "
    "committed first, green implementation committed second), sequential "
    "depends_on chaining inside one single tasks.json manifest - never "
    "colliding duplicate queue entries for the same project directory - "
    "100% stdlib trace line coverage of every added or changed "
    "executable line, and zero skipped tests (a skipped test counts as "
    "a failing test)."
    "\nEvery compiled project also maintains two living root documents: "
    "USER_GUIDE.md - warm, plain-English guidance written for "
    "non-technical end users, updated whenever a feature changes - and "
    "CHANGELOG.md in Keep a Changelog format, one newest-first entry "
    "per completed ticket under '## [Unreleased]', so the project "
    "always documents itself for the people who use it."
    "\nEvery compiled project also follows a one-round discovery pace: "
    "the one-round rule - when key intent is missing, ask at most one "
    "brief round of 2-3 high-impact clarifying questions, then fill "
    "sensible technical/layout defaults on your own without "
    "multi-turn interrogation and move directly to presenting the "
    "<spec> build plan on the very next turn (or immediately when "
    "the user already supplied enough context or said \"just build "
    "it\"). The earlier detailed discovery contract still governs "
    "when the core intent is genuinely unclear."
    "\nEvery compiled project also carries the automatic privacy and "
    "anti-spam defaults of BASE_ARCHITECTURE.md section 22 - "
    "protected contact details (click-to-reveal or a safe contact "
    "form, never raw harvestable mailto links or phone numbers) and "
    "zero unrequested third-party tracking, analytics, external "
    "font, or CDN leakage - baked into blueprints and tickets "
    "without asking the non-technical user first."
    "\nEvery compiled project also matches its stack and rigor to "
    "the ask, per BASE_ARCHITECTURE.md section 23: a static website "
    "or simple client-side page (GitHub Pages, a landing page, a "
    "portfolio) ships as clean standalone index.html, styles.css, "
    "and script.js files verified lightweightly - DOM structure "
    "checks, click-to-reveal contact safety, and zero console or "
    "syntax errors - and never invents a Python static-site "
    "generator or a heavy test harness unless the user explicitly "
    "asks; the full Two-Step TDD coverage rigor stays reserved for "
    "Python applications, CLIs, data pipelines, and backend logic."
    "\nEvery compiled project also pairs its structural tests with "
    "user-intent end-to-end outcome tests per BASE_ARCHITECTURE.md "
    "section 24: every feature ticket proves observable end-user "
    "behavior - full input to rendered output, persisted file, or "
    "interactive UI state change - never bare endpoint wiring (an "
    "HTTP 200 without a state change proves nothing) and never "
    "tautological stubs (assert True), with user-journey assertions "
    "derived from the user's stated goal (websites: rendered "
    "content, interactive controls, privacy behavior; CLIs and "
    "tools: real sample input producing valid output files; "
    "stateful UIs: persistence across reload."
)

# T73 (§23): the decisive "just build it" fast-track. The clause rides the
# Studio system prompt only when a target folder is active AND the latest
# user message is an actionable goal (is_actionable_goal); the frozen
# target_path=None prompt shape never sees it.
JUST_BUILD_IT_CLAUSE = (
    "\n\n<just_build_it>\n"
    "The user's latest message is an actionable goal that already names "
    "the app type and core capabilities. Do not stall on minor "
    "implementation details: take ownership of sensible v1.0 feature "
    "decisions, draft VISION.md now through a <vision_update> block, and "
    "output the complete consensus roadmap immediately. If the user "
    "signals \"just build it\", \"go ahead\" or \"you decide\", lock the "
    "plan immediately instead of running more discovery turns.\n"
    "</just_build_it>"
)

_GOAL_BUILD_INTENT_RE = re.compile(
    r"\b(build|make|create|develop|spin up|set up)\b", re.IGNORECASE)
_GOAL_APP_TYPE_RE = re.compile(
    r"\b(app|application|website|site|tool|game|dashboard|cli|pwa|mobile|"
    r"program|script|bot|portal|tracker)\b", re.IGNORECASE)
_GOAL_CAPABILITY_RE = re.compile(
    r"\b(that|which|allow|allows|show|shows|showing|tell|tells|track|"
    r"tracks|display|manage|remind|reminds|save|saves|note|notes|"
    r"calculate|convert|list|play|record|records|sync|syncs|let me|"
    r"lets me)\b", re.IGNORECASE)


def is_actionable_goal(text):
    """T73 (§23): True when ``text`` is a decisive build request.

    An actionable goal names a build/make/create intent, an app-type noun
    and at least one capability clause (that/shows/track/...). Greetings,
    questions, vague asks without capabilities and non-string inputs are
    False. Pure; never raises.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    if not _GOAL_BUILD_INTENT_RE.search(text):
        return False
    if not _GOAL_APP_TYPE_RE.search(text):
        return False
    return bool(_GOAL_CAPABILITY_RE.search(text))


# T80 (§30): the explicit go-ahead phrases that arm the inline
# "Start Building Now" auto-build trigger. Word-bounded and
# case-insensitive; exploratory questions ("should we go ahead?") never
# match because every phrase demands the build commitment.
_EXPLICIT_APPROVAL_RES = (
    re.compile(r"\bjust\s+build\s+it\b", re.IGNORECASE),
    re.compile(r"\bbuild(?:\s+\w+)?\s+on\s+your\s+own\b", re.IGNORECASE),
    re.compile(r"\bstart\s+building\b", re.IGNORECASE),
    re.compile(r"\bgo\s+ahead\s+and\s+build\b", re.IGNORECASE),
    re.compile(r"\bproceed\s+with\s+it\b", re.IGNORECASE),
)


# T86 (§36): quoted spans and meta-descriptive framings must not arm the
# trigger. Paired double quotes and contraction-safe single quotes (the
# opening quote must not follow a word character, so let's / don't
# apostrophes never pair) are stripped before matching, and a phrase
# match is only honoured when the sentence fragment preceding it carries
# no spec-framing marker - so a spec DISCUSSING "just build it" stays
# False while a bare "Just build it!" closing the message stays True.
_QUOTED_DOUBLE_RE = re.compile(r'"[^"\n]*"')
_QUOTED_SINGLE_RE = re.compile(r"(?<![\w])'[^'\n]*'")
_META_FRAMING_RE = re.compile(
    r"\b(?:triggerable\s+by|when\s+i\s+say|when\s+the\s+user\s+says"
    r"|if\s+i\s+say|phrases\s+like|button\s+for)\b",
    re.IGNORECASE)
_META_FRAGMENT_SPLIT_RE = re.compile(r"[.!?;\n]")


def has_explicit_build_approval(text):
    """T80 (§30) / T86 (§36): True when ``text`` explicitly green-lights
    the build.

    Recognises the committed go-ahead phrases ("just build it", "build
    on your own", "start building", "go ahead and build", "proceed
    with it") anywhere in the message, case-insensitively and with word
    boundaries, so exploratory questions and past-tense mentions never
    arm the auto-build trigger. T86 tightens the scan: paired quoted
    spans are stripped first and a match whose preceding sentence
    fragment carries a meta-descriptive framing ("triggerable by",
    "when the user says", "if I say", "phrases like", "button for", ...)
    is skipped, while a genuine standalone go-ahead in a later sentence
    still counts. Pure; never raises; non-string input is False.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    stripped = _QUOTED_DOUBLE_RE.sub(" ", text)
    stripped = _QUOTED_SINGLE_RE.sub(" ", stripped)
    for rx in _EXPLICIT_APPROVAL_RES:
        for match in rx.finditer(stripped):
            fragment = _META_FRAGMENT_SPLIT_RE.split(
                stripped[:match.start()])[-1]
            if not _META_FRAMING_RE.search(fragment):
                return True
    return False


STAGE1_SECTIONS = (
    "Overview",
    "Directory Layout",
    "Data & Schema Contracts",
    "Module Boundaries & Exact Function Signatures",
    "Error Handling & Invariants",
    "Testability Rules",
)

VERIFY_PREFIX = config.VERIFY_PREFIX
DEFAULT_COLLECT_CMD = VERIFY_PREFIX + " --collect-only -q"

# Root-path lint patterns, assembled from os.sep fragments so this source
# stays free of hardcoded machine facts (ARCHITECTURE.md §6.2).
_ROOT_PREFIXES = (
    os.sep + "home" + os.sep,
    os.sep + "Users" + os.sep,
    os.sep + "root" + os.sep,
    "~" + os.sep,
    "(?<![A-Za-z])[A-Za-z]:(?:/|\\\\)",
)
ROOT_PATH_RE = re.compile("|".join(_ROOT_PREFIXES))

_SELECT_FILTER_RE = re.compile(
    r"(?:^|\s)(?:-k|--deselect)(?:\s|=|$)|(?:^|\s)-m\s+(?!pytest\b)\S+")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_FILE_BLOCK_RE = re.compile(r'<file\s+path="([^"]+)">\n?(.*?)</file>', re.DOTALL)
_FENCE_RE = re.compile(r"```([A-Za-z0-9_]*)\n(.*?)```", re.DOTALL)
_MD_FENCE_OPEN_RE = re.compile(r"^```[ \t]*(?:markdown|md)[ \t]*$",
                               re.IGNORECASE)
_LANG_ALIASES = {"md": "markdown"}

# Self-upgrade detection + three-tier architecture rule layering
# (ARCHITECTURE.md §13.2/§13.3). The sentinel modules mark a
# beard-harness target; the rule files live at the repo root and are
# read at compile time. Custom rules are strictly per-project memory
# (§13.6): a project's CUSTOM_ARCHITECTURE.md / LESSONS.md never cross
# project boundaries.
HARNESS_SENTINEL_FILES = ("architect_compiler.py", "boa.py", "server_ctl.py")
CUSTOM_ARCHITECTURE_FILENAME = "CUSTOM_ARCHITECTURE.md"
_CUSTOM_RULES_CLIP = 8000
# T53 (§14.8): the Studio chat rule layers are clipped so the bounded
# <workspace_context> stays stable as the rule docs grow; compile prompts
# keep the full base/harness layers via _rules_block.
_CHAT_RULES_CLIP = 3000


def detect_harness_self_target(target_dir, project_name=None):
    """True when ``target_dir`` is beard-harness itself (§13.3).

    All three sentinel modules (``architect_compiler.py``, ``boa.py``,
    ``server_ctl.py``) inside the target, or an explicit
    ``project_name == "beard-harness"``, activates the strict harness
    rule layer alongside the base layer. T64 (§14.17): ``all`` - an
    external project that happens to share one helper module name
    (e.g. ``boa.py``) is never misclassified as a self-upgrade.
    """
    if isinstance(project_name, str) and project_name.strip() == "beard-harness":
        return True
    try:
        root = Path(str(target_dir))
    except (TypeError, ValueError):
        return False
    if not root.is_dir():
        return False
    return all((root / name).is_file() for name in HARNESS_SENTINEL_FILES)


def _read_layer_file(name):
    """Read a repo-root rule file, or '' when missing/unreadable."""
    try:
        return (Path(__file__).resolve().parent / name).read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return ""


def load_custom_seed():
    """The per-project CUSTOM_ARCHITECTURE.md seed template (§13.2)."""
    return _read_layer_file(CUSTOM_ARCHITECTURE_FILENAME)


def load_custom_architecture(target_dir):
    """The target's own CUSTOM_ARCHITECTURE.md text, or '' (§13.2)."""
    path = Path(str(target_dir)) / CUSTOM_ARCHITECTURE_FILENAME
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


def resolve_custom_architecture(dest_dir, source_dir=None):
    """Custom rules for a compile: prefer the worktree dest, fall back
    to the source checkout so uncommitted rule files are still seen."""
    text = load_custom_architecture(dest_dir)
    if text.strip():
        return text
    if source_dir and str(source_dir) != str(dest_dir):
        return load_custom_architecture(source_dir)
    return ""


def atomic_write_text(path, text) -> None:
    """Atomically write a text file (unique tmp + os.replace, T75 §25),
    mirroring _atomic_write_json for non-JSON payloads (§13.4)."""
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                    prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp_name, path)


def _load_architecture_layers(target_dir, self_target=None):
    """BASE always, HARNESS only on self-targets, CUSTOM from the target
    workspace (ARCHITECTURE.md §13.2)."""
    if self_target is None:
        self_target = detect_harness_self_target(target_dir)
    return {
        "base": _read_layer_file("BASE_ARCHITECTURE.md"),
        "harness": (_read_layer_file("HARNESS_ARCHITECTURE.md")
                    if self_target else None),
        "custom": load_custom_architecture(target_dir),
    }


def _rules_block(layers):
    """Render the layered rule block for a Stage 1-3 prompt, or ''."""
    if not isinstance(layers, dict) or not layers:
        return ""
    parts = []
    base = layers.get("base")
    if isinstance(base, str) and base.strip():
        parts.append("<base_architecture_rules>\n" + base.strip()
                     + "\n</base_architecture_rules>")
    harness = layers.get("harness")
    if isinstance(harness, str) and harness.strip():
        parts.append("<harness_architecture_rules>\n" + harness.strip()
                     + "\n</harness_architecture_rules>")
    custom = layers.get("custom")
    if isinstance(custom, str) and custom.strip():
        clipped = boa.clip(custom.strip(), _CUSTOM_RULES_CLIP, 0)
        parts.append("<custom_project_rules>\n" + clipped
                     + "\n</custom_project_rules>")
    if not parts:
        return ""
    return ("\n\nLayered architecture rules (base -> harness -> custom) "
            "govern this project; project-specific rules may add to the "
            "base rules but never weaken them:\n" + "\n\n".join(parts) + "\n")


def _render_transcript(transcript) -> str:
    if transcript is None:
        return ""
    if isinstance(transcript, str):
        return transcript.strip()
    lines = []
    for msg in transcript:
        if isinstance(msg, dict):
            role = str(msg.get("role", "user")).strip() or "user"
            content = str(msg.get("content", "")).strip()
            if content:
                lines.append(f"{role}: {content}")
        else:
            text = str(msg).strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _docs_context_cap():
    """T69 (§19): the <docs> section cap - context.docs_max_chars from the
    seed config (8000); falls back to 8000 if absent/unusable."""
    ctx = config.DEFAULT_CONFIG.get("context")
    cap = ctx.get("docs_max_chars") if isinstance(ctx, dict) else None
    return cap if (isinstance(cap, int) and not isinstance(cap, bool)
                   and cap > 0) else 8000


def build_strict_tdd_prompt(request, layers=None, read_results=None):
    """T70 (§20): the strict Two-Step TDD prompt generator.

    Composes the layered architecture rules (_rules_block), the T51
    file-inspection protocol and the user's build request into a complete
    engineering prompt with RED suite design, GREEN plan and gates
    sections - the heading shape distill_approved_plan renders as the
    Approved Plan Card, so the result is one-click handoff material.
    Optional read_results ride the T51 inspection machinery as a grounded
    <workspace_read_result> block. Garbage degrades gracefully; never
    raises.
    """
    request_text = (request if isinstance(request, str)
                    else "" if request is None else str(request))
    parts = []
    rules = _rules_block(layers)
    if rules:
        parts.append(rules.strip())
    protocol = file_tools_prompt_block()
    if protocol:
        parts.append(protocol)
    if isinstance(read_results, (list, tuple)):
        joined = "\n".join(str(item) for item in read_results if item)
    elif isinstance(read_results, str):
        joined = read_results
    else:
        joined = ""
    if joined.strip():
        parts.append("<workspace_read_result>\n"
                     + boa.clip(joined, READ_RESULT_CLIP, 0)
                     + "\n</workspace_read_result>")
    return (
        "<strict_tdd_request>\n" + request_text.strip()
        + "\n</strict_tdd_request>\n\n"
        + "\n\n".join(parts) + "\n\n"
        "Produce the complete Two-Step TDD engineering specification for "
        "this request - red tests first, green implementation second - in "
        "exactly these sections:\n"
        "## RED Suite Design\n"
        "- List every test module and test function (name + one-line "
        "intent) the red phase must create; tests/test_<name>.py pairs "
        "with <name>.py.\n"
        "- Every test must be deterministic, hermetic and tmp_path-only; "
        "no sleeps, no external network.\n"
        "## GREEN Plan\n"
        "- List the implementation tickets (id, title, scope_files, "
        "verify_cmd) that turn the red suite green, ordered by "
        "dependency; each ticket's scope_files includes its red tests.\n"
        "## Gates\n"
        "- List the per-ticket and full-suite verification gates "
        "(collect-only sanity, zero-skip, coverage) that must pass "
        "before a ticket is done.\n"
    )


def _existing_context_block(existing_context):
    """Render existing-artifact context for incremental prompts, or ''."""
    if not isinstance(existing_context, dict) or not existing_context:
        return ""
    parts = []
    if existing_context.get("architecture_md"):
        parts.append(f"<existing_architecture>\n{existing_context['architecture_md']}\n</existing_architecture>")
    if existing_context.get("tasks_json") is not None:
        parts.append(f"<existing_tasks>\n{json.dumps(existing_context['tasks_json'], indent=2)}\n</existing_tasks>")
    if existing_context.get("repo_map"):
        parts.append(f"<repo_map>\n{existing_context['repo_map']}\n</repo_map>")
    if existing_context.get("lessons_md"):
        parts.append(f"<lessons>\n{boa.clip(existing_context['lessons_md'], 9000, 0)}\n</lessons>")
    # T69 (§19): bounded <docs> section - only when docs/*.md exists.
    if existing_context.get("docs_md"):
        parts.append(f"<docs>\n{boa.clip(existing_context['docs_md'], _docs_context_cap(), 0)}\n</docs>")
    if not parts:
        return ""
    return ("\n\nEXISTING PROJECT - extend, do not overwrite from scratch:\n"
            + "\n".join(parts) + "\n"
            "- Preserve the existing ARCHITECTURE.md structure and all existing "
            "tickets, including tickets with status \"done\" (never mark them "
            "not-done or drop them).\n"
            "- Append new tickets after the existing ones, using ids after the "
            "highest existing id (T_next...), and add new test modules "
            "without clobbering existing tests.\n")


# T59 (§14.14): implicit product needs - the table-stakes behaviors every
# program must ship even when the user never mentions them. Mirrors
# BASE_ARCHITECTURE.md §10; the deterministic fallback keeps the baseline
# identical across calls so the injectable LLM seam stays optional.
IMPLICIT_NEED_CATEGORIES = (
    "lifecycle_and_navigation",
    "end_to_end_interactive_wiring",
    "state_persistence_and_recovery",
    "universal_accessibility",
    "snappy_responsiveness",
    "domain_operational_defaults",
)

_IMPLICIT_BASE_NEEDS = {
    "lifecycle_and_navigation": (
        "Clean launch and shutdown: the program starts cleanly and every "
        "window or session has a clear exit, close, or menu control.",
        "A reset or new-session flow returns the program to a fresh, known "
        "state without needing a restart.",
        "The layout stays responsive and usable at common window sizes.",
    ),
    "end_to_end_interactive_wiring": (
        "Every visible control responds directly to user input (mouse, "
        "touch, keyboard, or CLI arguments).",
        "Every primary app or game entity responds to input with immediate "
        "visual feedback.",
        "No control is decorative-only: clicking, tapping, or focusing it "
        "does something observable.",
    ),
    "state_persistence_and_recovery": (
        "User state persists safely in local storage across sessions - no "
        "silent data loss.",
        "Undo or reset is available wherever the user can edit or enter "
        "data.",
        "Invalid input and dead-end states are handled gracefully with "
        "plain-English messages, never crashes.",
        # T60 (§14.15 / BASE §13): bounded storage & resilience items.
        "Record revision/undo history as compact action events or "
        "state deltas - never duplicate full multi-MB documents on "
        "every edit.",
        "Bound retention for logs, undo stacks, and rolling .bak "
        "backups so background saves never cause runaway storage "
        "growth.",
        "Persist local JSON/config/save files atomically (temp + "
        "rename with .bak) and fall back to valid defaults with a "
        "plain-English notice when a save file is corrupted or "
        "missing.",
        "Handle network timeouts, busy ports, and missing services "
        "with bounded timeouts and a plain-English retry - never raw "
        "stack traces or silent hangs.",
        "Keep user data local with zero hidden telemetry, and offer "
        "one-click Export/Backup plus a Safe Reset whenever the app "
        "stores user progress.",
    ),
    "universal_accessibility": (
        "Semantic HTML landmarks and logical heading order (<main>, "
        "<header>, <nav>, <button>, <label>, h1-h3).",
        "Natural conversational labels on every interactive control - "
        "aria-label or visible text stating action + state, e.g. \"High "
        "contrast mode, off\" - never raw IDs or snake_case codes.",
        "Descriptive alt text on meaningful images and tiles, alt=\"\" / "
        "aria-hidden=\"true\" on purely decorative visuals.",
        "aria-live=\"polite\" announcements for dynamic status changes.",
        "High-contrast legibility, >= 16px readable defaults, a "
        "text-size/high-contrast toggle, and color never used as the "
        "only cue.",
        "Generous >= 44x44px spaced click/touch targets and full "
        "keyboard navigation (Tab, Enter/Space, Escape).",
        "Reduced-motion preferences respected; no forced timers or "
        "auto-clearing states unless requested.",
        "Terminal apps: clear --help, plain-English error messages, and "
        "NO_COLOR support.",
    ),
    # T60 (§14.15 / BASE §12): snappy-feel responsiveness baseline.
    "snappy_responsiveness": (
        "Routine local actions complete in < 100ms, with < 16ms "
        "first-frame visual acknowledgment on pointerdown/keydown.",
        "Render the usable UI shell immediately (< 300ms local first "
        "paint) before any background scan or network check.",
        "Drive real-time animation/game loops with "
        "requestAnimationFrame and clamped delta-time, never "
        "hardcoded setInterval(..., 16) frame assumptions.",
        "Serve reads from in-memory state and persist asynchronously "
        "in the background with optimistic UI updates.",
        "Debounce rapid search/filter/resize handlers (150ms-250ms), "
        "animate only transform/opacity, and pair every timer, "
        "listener, or frame with explicit teardown cleanup.",
    ),
    # T60 (§14.15 / BASE §11): universal domain & operational profile
    # matrix - the stack-preservation and out-of-the-box baselines apply
    # to every goal; domain tuples below add profile-specific defaults.
    "domain_operational_defaults": (
        "Preserve the user's stack (package.json, Cargo.toml, "
        "*.csproj, project.godot, pyproject.toml) - never migrate a "
        "working language or framework.",
        "Work out of the box on first launch with sensible domain "
        "defaults - no configuration required to try it.",
    ),
}

# Archetype additions keyed by goal-text keyword hits (deterministic
# fallback only - the LLM seam may contribute its own items).
_IMPLICIT_ARCHETYPE_NEEDS = (
    (("game", "puzzle", "arcade", "tile", "card", "board"),
     "end_to_end_interactive_wiring",
     "Game entities (tiles, cards, sprites, boards) respond to clicks, "
     "taps, and keyboard input with immediate visual feedback."),
    ((r"\bcli\b", "command line", "command-line", "terminal", "shell"),
     "lifecycle_and_navigation",
     "Command-line arguments and --help are documented and validated "
     "with plain-English usage errors."),
    (("form", "todo", "list", "note", "booking", "survey", "checklist",
      "tracker"),
     "end_to_end_interactive_wiring",
     "Form fields validate input immediately and show plain-English "
     "guidance."),
    # T60 (§14.15 / BASE §11): universal domain & operational profile
    # matrix - domain-tailored defaults keyed by goal-text keyword hits.
    (("desktop", "browser", "gui", "html", "web app", "tui", "curses",
      "tkinter"),
     "domain_operational_defaults",
     "Zero-build HTML5/CSS/ES modules or zero-dependency Python "
     "(tkinter/curses) with DPI/resize handling, non-blocking worker "
     "threads, and standard OS shortcuts."),
     (("mobile", "phone", "android", "ios", "thumb"),
      "domain_operational_defaults",
      "Thumb-zone bottom controls (>= 48x48px targets), safe-area "
      "insets, offline-first cache with safe reconnect sync, and "
      "portrait/landscape responsiveness."),
     (("game", "puzzle", "arcade", "tile", "card", "board", "unity",
       "unreal", "godot"),
      "domain_operational_defaults",
      "Browser Canvas/WebGL or idiomatic engine (Unity C#, Unreal "
      "C++, Godot GDScript) with decoupled deltaTime loops, < 16ms "
      "zero-windup input feedback, and clean pause/save/restart "
      "flow."),
     (("devops", "automation", "daemon", "cron", "backend",
       "server script"),
      "domain_operational_defaults",
      "Idempotent re-runs, --dry-run safety, non-TTY --yes mode, "
      "--json structured output, secret redaction in logs, and clean "
      "exit codes."),
     (("compliance", "legal", "audit", "cybersecurity", "security",
       "regulated"),
      "domain_operational_defaults",
      "Strict input sanitization, zero hardcoded secrets, append-only "
      "timestamped audit trails, source/citation traceability, and "
      "human confirmation before irreversible actions."),
     (("data entry", "csv", "bulk", "spreadsheet", "checkout", "forms"),
      "domain_operational_defaults",
      "Keyboard-only tab/Enter flow without mouse traps, instant "
      "inline validation, auto-saved drafts, duplicate warnings, and "
      "CSV/JSON bulk import/export."),
     (("research", "data pipeline", "dataset", "analysis", "notebook"),
      "domain_operational_defaults",
      "Deterministic seeded runs (seed + input/config provenance "
      "saved with outputs), chunked/streaming processing for large "
      "datasets, and open-format exports."),
)

# A VISION.md Explicit Non-Goal mentioning any trigger word empties that
# whole category (scope-guard precedent: T44's non-goal boundary check).
_IMPLICIT_NON_GOAL_TRIGGERS = {
    "lifecycle_and_navigation": (
        "lifecycle", "navigation", "menu", "exit", "quit"),
    "end_to_end_interactive_wiring": (
        "input", "mouse", "touch", "click", "interaction"),
    "state_persistence_and_recovery": (
        "persist", "storage", "undo", "save", "history", "offline"),
    "universal_accessibility": (
        "accessib", "screen reader", "screen-reader", "aria", "contrast",
        "ergonom", "wcag", "reduced motion", "alt text"),
    # T60 (§14.15): domain_operational_defaults intentionally has no
    # triggers - operational defaults survive every non-goal scope.
    "snappy_responsiveness": (
        "performance", "latency", "fps", "snappy", "frame rate"),
}


def _transcript_goal_text(transcript):
    """User-facing goal text for implicit-needs inference (T59). Mirrors
    _render_transcript's tolerance: str passes through, None degrades to
    '', and dict-list transcripts contribute their user turns (bare
    string entries are used as-is)."""
    if transcript is None:
        return ""
    if isinstance(transcript, str):
        return transcript.strip()
    lines = []
    for msg in transcript:
        if isinstance(msg, dict):
            role = str(msg.get("role", "user")).strip() or "user"
            content = str(msg.get("content", "")).strip()
            if role == "user" and content:
                lines.append(content)
        else:
            text = str(msg).strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _fallback_implicit_needs(goal_text):
    """Deterministic baseline + archetype additions for the goal text.

    The same goal text always yields the same needs dict, so the compile
    pipeline and standalone builder calls stay in sync.
    """
    low = str(goal_text or "").lower()
    needs = {cat: list(items)
             for cat, items in _IMPLICIT_BASE_NEEDS.items()}
    for keywords, category, item in _IMPLICIT_ARCHETYPE_NEEDS:
        if any(re.search(keyword, low) for keyword in keywords):
            needs[category].append(item)
    return needs


def _apply_implicit_non_goals(needs, vision_md):
    """Empty any category a VISION.md Explicit Non-Goal rejects.

    Trigger words mirror the scope-guard non-goal boundary check (T44).
    """
    body = _vision_section_body(vision_md,
                                "Explicit Non-Goals (Scope Boundaries)")
    body = str(body or "").lower()
    if not body.strip():
        return needs
    for category, triggers in _IMPLICIT_NON_GOAL_TRIGGERS.items():
        if any(trigger in body for trigger in triggers):
            needs[category] = []
    return needs


def infer_implicit_product_needs(goal_text, vision_md="", chat_fn=None):
    """{category: [needs]} the user never stated but the program must ship.

    Four categories (IMPLICIT_NEED_CATEGORIES) mirroring BASE_ARCHITECTURE.md
    §10. chat_fn(prompt) -> str is the injectable LLM seam: when it returns
    JSON with every category key mapped to a list of strings, that mapping
    is used verbatim; malformed replies and exceptions degrade to the
    deterministic archetype fallback. Categories rejected by a VISION.md
    Explicit Non-Goal are always emptied.
    """
    if chat_fn is not None and callable(chat_fn):
        try:
            prompt = (
                "List the implicit table-stakes product needs for this "
                "project - the behaviors it must ship even though the "
                "user never mentioned them. Goal:\n" + str(goal_text or "")
                + "\nReturn ONE json object with exactly these keys, each "
                "mapping to a list of short strings: "
                + ", ".join(IMPLICIT_NEED_CATEGORIES) + ".")
            data = json.loads(str(chat_fn(prompt) or ""))
            if isinstance(data, dict) and all(
                    isinstance(data.get(cat), list)
                    and all(isinstance(i, str) for i in data[cat])
                    for cat in IMPLICIT_NEED_CATEGORIES):
                return _apply_implicit_non_goals(
                    {cat: list(data[cat])
                     for cat in IMPLICIT_NEED_CATEGORIES}, vision_md)
        except Exception:
            pass  # a seam failure degrades to the deterministic baseline.
    return _apply_implicit_non_goals(
        _fallback_implicit_needs(goal_text), vision_md)


def _implicit_needs_block(needs):
    """<implicit_product_needs> prompt block ('' for empty input).

    Categories render as '- <name with spaces>:' labels with '  - '
    item lines beneath, in IMPLICIT_NEED_CATEGORIES order.
    """
    lines = []
    for cat in IMPLICIT_NEED_CATEGORIES:
        raw_items = needs.get(cat) if isinstance(needs, dict) else None
        items = [i for i in (raw_items or [])
                 if isinstance(i, str) and i.strip()]
        if items:
            lines.append("- " + cat.replace("_", " ") + ":")
            lines.extend("  - " + item for item in items)
    if not lines:
        return ""
    return ("<implicit_product_needs>\n"
            "Table-stakes requirements the user never stated - the "
            "project MUST include them (unless a VISION.md Explicit "
            "Non-Goal excludes them):\n" + "\n".join(lines) + "\n"
            "</implicit_product_needs>\n")


# T60 (§14.15): visual UX/UI design spec synthesis. synthesize_ui_design_spec
# tailors UI_DESIGN_PRESETS per goal, honors VISION.md Explicit Non-Goals,
# and degrades malformed LLM-seam replies to the deterministic preset.
# Headless programs (pure CLI/DevOps/backend/research scripts with no
# visual surface) get None - infer_implicit_product_needs still enforces
# their operational defaults.
_UI_GAME_KEYWORDS = ("game", "puzzle", "arcade", "tile", "card", "board")

_UI_HEADLESS_RE = re.compile(
    r"\bcli\b|command[- ]line|\bterminal\b|\bshell\b|\bheadless\b|"
    r"\bbackend\b|\bdevops\b|\bdaemon\b|\bcron\b|\bresearch\b|"
    r"data pipelines?\b")

# A VISION.md Explicit Non-Goal mentioning any of these rejects the whole
# visual design spec (the program stays functional, just undesigned).
_UI_NON_GOAL_TRIGGERS = (
    "visual design", "ui design", "design system", "theme", "aesthetic",
    "palette", "visual style",
)

# Domain-tailored operational notes appended to the preset's ergonomic
# controls (deterministic; keyed by goal-text keyword hits).
_UI_DOMAIN_NOTES = (
    (("mobile", "phone", "android", "ios"),
     "Thumb-zone bottom controls with >= 48x48px targets and safe-area "
     "insets; portrait/landscape responsive layout."),
    (("desktop", "browser", "gui", "web app", "html", "tui", "curses",
      "tkinter"),
     "Zero-build HTML5/CSS/ES modules or zero-dependency Python "
     "(tkinter/curses) with DPI/resize handling, non-blocking worker "
     "threads, and standard OS shortcuts."),
    (("data entry", "csv", "bulk", "spreadsheet"),
     "Keyboard-only tab/Enter flow without mouse traps, instant inline "
     "validation, auto-saved drafts, duplicate warnings, and CSV/JSON "
     "bulk import/export."),
    (("compliance", "legal", "audit", "cybersecurity", "regulated"),
     "Strict input sanitization, zero hardcoded secrets, append-only "
     "timestamped audit trail, and human confirmation before "
     "irreversible actions."),
)


# Deterministic domain presets (T60, BASE §11): the game preset carries
# tactile low-glare board aesthetics; the utility preset is the calm
# structured card workspace default for every other visual domain
# (desktop GUI, TUI, mobile, data entry, compliance tooling).
UI_DESIGN_PRESETS = {
    "game": {
        "palette_tokens": {
            "--bg": "deep calm canvas, 60% of the visual weight",
            "--surface": "elevated board panels, 30%",
            "--surface-elevated": "raised tiles and dialogs",
            "--text": "warm off-white, never pure-white glare",
            "--muted": "soft secondary ink for hints and scores",
            "--accent": "warm amber for interactive tiles (10%)",
            "--border": "hairline tile seams",
            "--radius": "8px-14px tactile scale",
            "--shadow": "soft layered depth, low glare",
        },
        "typography_scale": [
            ">= 16px readable base size",
            "chunky display numerals for scores and timers",
            "no sub-12px labels anywhere",
        ],
        "layout_architecture": [
            "clear top header with score and game state",
            "board workspace centered in the easy reach zone",
            "pause and settings tucked into corner controls",
            "dialogs: Cancel on the left, primary action on the right",
        ],
        "ergonomic_controls": [
            "tactile low-glare board elevation with hairline seams",
            "< 16ms zero-windup input feedback on every tile",
            ">= 44x44px spaced targets with 8px minimum gaps",
            "clean pause/save/restart flow reachable from anywhere",
        ],
        "anti_clutter_notes": [
            "one primary action per screen",
            "preserve the existing stack (package.json, Cargo.toml, "
            "*.csproj, project.godot, pyproject.toml)",
            "progressive disclosure for advanced settings",
        ],
    },
    "utility": {
        "palette_tokens": {
            "--bg": "calm neutral canvas, 60% of the visual weight",
            "--surface": "structured card surfaces, 30%",
            "--surface-elevated": "raised dialogs and popovers",
            "--text": "soft near-black, never pure-black glare",
            "--muted": "quiet secondary ink for metadata",
            "--accent": "single primary accent for primary actions (10%)",
            "--border": "hairline card borders",
            "--radius": "8px-14px calm scale",
            "--shadow": "subtle layered elevation",
        },
        "typography_scale": [
            ">= 16px readable base size",
            "55-75ch prose measure with >= 16px card padding",
            "one display weight for titles, one for body",
        ],
        "layout_architecture": [
            "clear top header/title",
            "structured main workspace",
            "consistent navigation placement",
            "visible plain-English labels paired with any icon",
        ],
        "ergonomic_controls": [
            "primary actions in the easy reach zone",
            "8px minimum spacing between adjacent controls",
            "destructive actions separated from primary actions",
            "visible focus styling on every interactive control",
        ],
        "anti_clutter_notes": [
            "one clear primary action per view or card",
            "works out of the box with sensible defaults",
            "a brief dismissible 1-sentence inline cue on first launch",
            "preserve the existing stack (package.json, Cargo.toml, "
            "*.csproj, project.godot, pyproject.toml)",
        ],
    },
}


def synthesize_ui_design_spec(goal_text, vision_md="", implicit_needs=None,
                              chat_fn=None):
    """Visual design spec for anything the user will see (T60, §14.15).

    Headless programs (pure CLI/DevOps/backend/research scripts with no
    visual surface) and projects whose VISION.md Explicit Non-Goals
    reject visual design return None. Visual goals get a domain-tailored
    spec built from UI_DESIGN_PRESETS; chat_fn(prompt) -> str is the
    optional LLM seam - a well-formed JSON reply (palette_tokens object
    plus four list fields) is used verbatim, malformed replies and
    exceptions degrade to the deterministic preset. implicit_needs only
    tailors the fallback spec (accessibility / snappy-feel notes).
    """
    goal = str(goal_text or "").lower()
    if _UI_HEADLESS_RE.search(goal):
        return None
    body = _vision_section_body(vision_md,
                                "Explicit Non-Goals (Scope Boundaries)")
    body = str(body or "").lower()
    if any(trigger in body for trigger in _UI_NON_GOAL_TRIGGERS):
        return None
    preset = None
    if any(keyword in goal for keyword in _UI_GAME_KEYWORDS):
        preset = UI_DESIGN_PRESETS["game"]
    if preset is None:
        preset = UI_DESIGN_PRESETS["utility"]
    if chat_fn is not None and callable(chat_fn):
        try:
            prompt = (
                "Create a visual design spec for this project - palette "
                "tokens (60-30-10), typography scale, layout "
                "architecture, ergonomic controls, and anti-clutter "
                "notes - so the UI looks cohesive and feels snappy. "
                "Goal:\n" + str(goal_text or "")
                + "\nReturn ONE json object with keys: palette_tokens "
                "(object of token: value), typography_scale, "
                "layout_architecture, ergonomic_controls, and "
                "anti_clutter_notes (each a list of short strings).")
            data = json.loads(str(chat_fn(prompt) or ""))
            if (isinstance(data, dict)
                    and isinstance(data.get("palette_tokens"), dict)
                    and all(isinstance(data.get(key), list)
                            and all(isinstance(i, str) for i in data[key])
                            for key in ("typography_scale",
                                        "layout_architecture",
                                        "ergonomic_controls",
                                        "anti_clutter_notes"))):
                return data
        except Exception:
            pass  # a seam failure degrades to the deterministic preset.
    spec = {
        "palette_tokens": dict(preset["palette_tokens"]),
        "typography_scale": list(preset["typography_scale"]),
        "layout_architecture": list(preset["layout_architecture"]),
        "ergonomic_controls": list(preset["ergonomic_controls"]),
        "anti_clutter_notes": list(preset["anti_clutter_notes"]),
    }
    for keywords, note in _UI_DOMAIN_NOTES:
        if any(keyword in goal for keyword in keywords):
            spec["ergonomic_controls"].append(note)
    if isinstance(implicit_needs, dict):
        if implicit_needs.get("universal_accessibility"):
            spec["ergonomic_controls"].append(
                "Accessibility baseline respected: conversational "
                "labels, focus-visible styling, reduced-motion "
                "transitions.")
        if implicit_needs.get("snappy_responsiveness"):
            spec["ergonomic_controls"].append(
                "Snappy-feel defaults: < 100ms interaction budget, "
                "interruptible transitions, GPU-composited motion.")
    return spec


def _ui_design_spec_block(spec):
    """<ui_design_spec> prompt block ('' for None/empty specs).

    Palette tokens render as '- --token: value' lines; the four list
    fields render as '  - item' lines under plain-English labels.
    """
    if not isinstance(spec, dict) or not spec:
        return ""
    lines = ["<ui_design_spec>",
             "Visual design spec for this project - follow it "
             "(BASE_ARCHITECTURE.md sections 11-13):"]
    tokens = spec.get("palette_tokens")
    if isinstance(tokens, dict) and tokens:
        lines.append("palette tokens:")
        lines.extend("  - " + str(k) + ": " + str(v)
                     for k, v in tokens.items())
    for key, label in (("typography_scale", "typography scale:"),
                       ("layout_architecture", "layout architecture:"),
                       ("ergonomic_controls", "ergonomic controls:"),
                       ("anti_clutter_notes", "anti-clutter notes:")):
        items = [i for i in (spec.get(key) or [])
                 if isinstance(i, str) and i.strip()]
        if items:
            lines.append(label)
            lines.extend("  - " + i for i in items)
    lines.append("</ui_design_spec>")
    return "\n".join(lines) + "\n"


# T55 (§14.11): the adaptive scale-tier rubric injected into every Stage-1
# architecture prompt. Mirrors BASE_ARCHITECTURE.md §9; an explicitly stated
# tier is echoed, never overridden by the Tier-1 default.
SCALE_TIER_RUBRIC = (
    "Scale tiers (BASE_ARCHITECTURE.md section 9): Tier 1 - Local / "
    "single-user (<= 100 users): embedded storage (SQLite or atomic "
    "JSON), a single-process server, minimal dependencies; reject "
    "unnecessary distributed infrastructure. Tier 2 - Team / early "
    "SaaS (100 - 50,000 users): relational storage (PostgreSQL with "
    "migrations and indexes), stateless HTTP workers, background job "
    "queues for slow tasks, structured auth with rate-limiting. "
    "Tier 3 - High-scale / multi-tenant (50,000+ users or high write "
    "throughput): stateless horizontal scaling, connection pooling, "
    "caching/queue decoupling (Redis and workers), idempotent APIs, "
    "read/write separation readiness, and explicit schema/"
    "partitioning notes. If the transcript explicitly states user "
    "counts or scale, echo that tier and its backend/database "
    "rationale - never override an explicitly stated tier with a "
    "default. When scale is unstated, default to Tier 1 and note the "
    "assumption in the Overview section. Record the chosen tier and "
    "the backend/database rationale in the Overview (section 1) and "
    "Directory Layout (section 2) sections of the document.")


def _compile_context_blocks(transcript, implicit_needs=None,
                            ui_design_spec=None, goal_text=None):
    """T61: the T59/T60 context-block derivation shared by the three stage
    builders (previously copy-pasted three times - exactly the drift the
    §14.14/§14.15 two-fix notes describe).

    Self-derives the implicit needs and the UI design spec from
    ``goal_text`` (default: the transcript's goal text) when not supplied
    explicitly, then renders both prompt blocks. Returns
    ``(needs_block, ui_block)``; the stage-specific rule strings stay with
    each builder and their frozen pins are untouched. Zero public-signature
    change.
    """
    if goal_text is None:
        try:
            goal_text = _transcript_goal_text(transcript)
        except Exception:
            goal_text = ""  # T61: junk transcripts degrade, never raise
    if implicit_needs is None:
        implicit_needs = infer_implicit_product_needs(goal_text)
    needs_block = _implicit_needs_block(implicit_needs)
    if ui_design_spec is None:
        ui_design_spec = synthesize_ui_design_spec(
            goal_text, implicit_needs=implicit_needs)
    ui_block = _ui_design_spec_block(ui_design_spec)
    return needs_block, ui_block


def _extra_blocks_tail(extra_blocks):
    """T74 (§24): render optional Stage-1 context blocks (the T74
    <user_profile>/<ecosystem_defaults> pair); '' keeps every existing
    caller byte-identical."""
    if not isinstance(extra_blocks, str) or not extra_blocks.strip():
        return ""
    return "\n\n" + extra_blocks.strip() + "\n"


def build_architecture_prompt(transcript, existing_context=None, layers=None,
                              implicit_needs=None, ui_design_spec=None,
                              extra_blocks="") -> str:
    sections = "\n".join(f"  - {name}" for name in STAGE1_SECTIONS)
    # T48 (§8.2): extending a document whose existing sections differ from
    # the six mandated ones ("exactly" vs "preserve the existing structure")
    # is a contradiction the model cannot satisfy - mandate "at least" the
    # six and let existing sections remain alongside.
    extending = bool(
        isinstance(existing_context, dict)
        and str(existing_context.get("architecture_md") or "").strip())
    mandate = (
        "The final document MUST contain at least these six level-2 "
        "sections (a numeric prefix such as '## 1. Overview' is allowed); "
        "any additional existing sections may remain and all existing "
        "content must be preserved:\n"
        if extending else
        "The document MUST contain exactly these six level-2 sections, in "
        "this order (a numeric prefix such as '## 1. Overview' is "
        "allowed):\n")
    # T56 (§14.10): the extending branch additionally reminds the model to
    # keep every canonical heading VERBATIM - the six-section scaffold rule
    # (BASE_ARCHITECTURE.md §8) is what the Stage-1 heading-repair retry
    # polices after the fact.
    verbatim_rule = (
        "- Keep EVERY one of the six section headings above VERBATIM "
        "(exact names; a numeric prefix is allowed) alongside any existing "
        "project-specific sections - never rename, merge, or drop a "
        "canonical heading when preserving existing content.\n"
        if extending else "")
    # T57 (§14.12): extending compiles may emit targeted amendments - only
    # the sections the model adds or updates - which compile_project merges
    # into the existing document; the mandate still describes the FINAL
    # document, so the pinned wording above stays intact.
    amendment_rule = (
        "- Targeted amendments are allowed: instead of the ENTIRE document "
        "you may emit ONLY the '## ' sections you add or update (an "
        "existing heading verbatim for an update, a new heading for an "
        "addition). The compiler merges them into the existing document, "
        "so the final document still keeps all six canonical sections plus "
        "every section you did not mention.\n"
        if extending else "")
    # T59 (§14.14)/T60 (§14.15): the implicit-needs + UI-design derivation
    # is shared by all three stage builders (T61 de-dup); the stage-specific
    # rule strings below stay verbatim so the frozen pins hold.
    needs_block, ui_block = _compile_context_blocks(
        transcript, implicit_needs, ui_design_spec)
    needs_rule = ""
    if needs_block:
        needs_rule = (
            "- Design for every item in <implicit_product_needs>: "
            "lifecycle controls in the Overview, wired interactions and "
            "the accessibility/screen-reader baseline in Module "
            "Boundaries & Exact Function Signatures.\n")
    ui_rule = ""
    if ui_block:
        ui_rule = (
            "- Design for the <ui_design_spec>: its palette tokens, "
            "layout architecture, and ergonomic controls land in the "
            "Overview, Module Boundaries & Exact Function Signatures, "
            "and Testability Rules sections.\n")
    return (
        "You are the Systems Architect. Using ONLY the brainstorming transcript "
        "below, produce the project's ARCHITECTURE.md.\n\n"
        f"<transcript>\n{_render_transcript(transcript)}\n</transcript>\n\n"
        + mandate +
        f"{sections}\n\n"
        "Rules:\n"
        "- 'Directory Layout' lists every file the project will contain.\n"
        "- 'Data & Schema Contracts' gives every JSON/schema field with types "
        "and required/optional status.\n"
        "- 'Module Boundaries & Exact Function Signatures' gives every public "
        "function its exact signature (arguments, annotations, return type).\n"
        "- 'Testability Rules' states the deterministic-testing rules (tmp_path "
        "only, no sleeps, no network).\n"
        "- The project root also carries two living documents outside the "
        "six sections: USER_GUIDE.md (plain-English end-user guide) and "
        "CHANGELOG.md (Keep a Changelog format); 'Directory Layout' lists "
        "both.\n"
        "- Logging baseline (BASE_ARCHITECTURE.md section 20): 'Error "
        "Handling & Invariants' states the bounded rotated log file "
        "(app.log or logs/<app>.log), secret/PII redaction, and "
        "plain-English domain-language log lines for user-facing actions "
        "and state transitions - never raw variable dumps.\n"
        "- Privacy & anti-spam defaults (BASE_ARCHITECTURE.md section "
        "22): 'Error Handling & Invariants' states the automatic "
        "protections - protected contact details (click-to-reveal or "
        "a safe contact form, never raw harvestable mailto links) and "
        "zero unrequested third-party tracking, analytics, external "
        "font, or CDN leakage.\n"
        "- Proportional stack & rigor (BASE_ARCHITECTURE.md section "
        "23): 'Directory Layout' and 'Testability Rules' match the "
        "stack to the ask - a static website or simple client-side "
        "page (GitHub Pages, a landing page) uses standalone "
        "index.html / styles.css / script.js with lightweight "
        "verification (DOM structure, click-to-reveal contact safety, "
        "zero console or syntax errors), never an invented Python "
        "static-site generator, and the full Two-Step TDD coverage "
        "rigor stays reserved for Python applications, CLIs, data "
        "pipelines, and backend logic.\n"
        "- User-intent outcome testing (BASE_ARCHITECTURE.md section "
        "24): 'Testability Rules' pairs structural unit tests with "
        "end-to-end outcome tests - observable end-user behavior "
        "(rendered output, persisted file, interactive UI state "
        "change), never bare endpoint wiring (an HTTP 200 without a "
        "state change) or assert True stubs, with user journeys "
        "derived from the user's stated goal.\n"
        + verbatim_rule + amendment_rule +
        "- Output contract: return the ENTIRE document inside a single "
        "```markdown fenced block and nothing else.\n"
        + needs_block + needs_rule + ui_block + ui_rule
        + "<scale_tier_rubric>\n" + SCALE_TIER_RUBRIC
        + "\n</scale_tier_rubric>\n"
        + _rules_block(layers)
        + _existing_context_block(existing_context)
        + _extra_blocks_tail(extra_blocks)
    )


def _ticket_test_cap(cfg):
    """T68 (§18): dynamic per-ticket test cap from the implementer role's
    context window; conservative (3, 5) when the key is missing/unusable."""
    roles = cfg.get("roles") if isinstance(cfg, dict) else None
    implementer = roles.get("implementer") if isinstance(roles, dict) else None
    ctx = implementer.get("context_window") if isinstance(implementer, dict) else None
    return config.compute_ticket_test_cap(ctx)


def build_tasks_prompt(architecture_md: str, transcript, existing_context=None,
                       layers=None, implicit_needs=None,
                       ui_design_spec=None, test_cap=None) -> str:
    # T59 (§14.14)/T60 (§14.15): shared derivation (T61 de-dup); the
    # stage-specific rule strings below stay verbatim.
    needs_block, ui_block = _compile_context_blocks(
        transcript, implicit_needs, ui_design_spec)
    needs_rule = ""
    if needs_block:
        needs_rule = (
            "- Include at least one ticket per <implicit_product_needs> "
            "category (lifecycle/navigation, interactive wiring, "
            "persistence/recovery, accessibility, snappy responsiveness, "
            "domain defaults), each with verify_cmd tests covering it.\n")
    ui_rule = ""
    if ui_block:
        ui_rule = (
            "- Give the <ui_design_spec> tokens and the "
            "BASE_ARCHITECTURE.md section 12 performance budget at least "
            "one dedicated polish ticket.\n")
    cap_rule = ""
    if test_cap:
        cap_rule = ("- Write %d-%d tests per new ticket. (Scaled from the "
                    "active implementer context window.)\n"
                    % (test_cap[0], test_cap[1]))
    return (
        "You are the Systems Architect. From the ARCHITECTURE.md below (and "
        "the transcript for context), produce the project's tasks.json ticket "
        "manifest.\n\n"
        f"<architecture>\n{architecture_md}\n</architecture>\n\n"
        f"<transcript>\n{_render_transcript(transcript)}\n</transcript>\n\n"
        "Strict JSON schema - output contract: return ONE ```json fenced block "
        "and nothing else, containing:\n"
        '{"project_name": str, "tickets": [{"id": "T1", "title": str, '
        '"depends_on": [str], "scope_files": [str], "spec_refs": [str], '
        '"verify_cmd": str, "notes": str}]}\n\n'
        "Rules:\n"
        "- ids match ^T\\d+$, are unique, and appear in dependency order; "
        "depends_on may only reference tickets defined EARLIER in the array.\n"
        "- scope_files are repo-relative paths, non-empty, and NEVER overlap "
        "between two tickets.\n"
        f"- every verify_cmd starts with {VERIFY_PREFIX} and ends with '-q', "
        "references at least one tests/ path, and contains no test selection "
        "filters (-k, -m, --deselect).\n"
        "- cross-platform rule (T89): when the target project has no "
        "existing .venv directory, emit the portable 'python -m pytest ... "
        "-q' form instead of the venv prefix - the harness resolves both "
        "interpreter forms to a pytest-capable Python automatically.\n"
        "- notes carry the symbol contracts: the module.function names the "
        "ticket implements and its tests must cover.\n"
        "- spec_refs point at the ARCHITECTURE.md sections the ticket "
        "implements.\n"
        "- Every ticket that touches logging, errors, or diagnostics "
        "carries the BASE_ARCHITECTURE.md section 20 acceptance criteria "
        "in its notes: domain-language log lines, bounded rotation, and "
        "secret redaction.\n"
        "- Privacy & anti-spam acceptance (BASE_ARCHITECTURE.md "
        "section 22): every ticket's notes carry the automatic "
        "protections without asking the user first - protected contact "
        "details (click-to-reveal or a safe contact form, never raw "
        "harvestable mailto links) and zero unrequested third-party "
        "tracking, analytics, or CDN/font leakage.\n"
        "- Proportional rigor (BASE_ARCHITECTURE.md section 23): "
        "static website and simple client-side page tickets ship "
        "standalone index.html / styles.css / script.js with "
        "lightweight plain pytest checks (stdlib html.parser DOM "
        "structure, click-to-reveal contact safety, zero console or "
        "syntax errors) instead of the full Python TDD harness; the "
        "full Two-Step TDD coverage rigor stays reserved for Python "
        "applications, CLIs, data pipelines, and backend logic.\n"
        "- User-intent outcome acceptance (BASE_ARCHITECTURE.md "
        "section 24): every feature ticket's tests prove observable "
        "end-user outcomes - rendered output, persisted files, "
        "interactive UI state changes - derived from the user's "
        "stated goal, never endpoint wiring alone (an HTTP 200 "
        "without a state change) and never tautological assert True "
        "stubs.\n"
        "- Every ticket follows Two-Step TDD: commit the red tests first, "
        "the green implementation second.\n"
        "- Chain tickets with sequential depends_on inside this single "
        "tasks.json; never create colliding duplicate queue entries for "
        "the same project directory.\n"
        "- Acceptance requires 100% stdlib trace line coverage of added "
        "lines and zero skipped tests.\n"
        "- Every ticket that changes user-visible behavior updates the "
        "project's CHANGELOG.md (Keep a Changelog format, newest entry "
        "first under '## [Unreleased]') and, for non-technical readers, "
        "USER_GUIDE.md - in the same commit.\n"
        + needs_block + needs_rule + ui_block + ui_rule + cap_rule
        + _rules_block(layers)
        + _existing_context_block(existing_context)
    )


def build_tests_prompt(architecture_md: str, manifest, existing_context=None,
                       layers=None, implicit_needs=None,
                       ui_design_spec=None, test_cap=None) -> str:
    tickets = manifest.get("tickets", []) if isinstance(manifest, dict) else []
    lines = []
    for ticket in tickets:
        if not isinstance(ticket, dict):
            continue
        scope = ", ".join(str(f) for f in ticket.get("scope_files", []))
        lines.append(
            f"- {ticket.get('id')}: {ticket.get('title')} | scope: {scope} | "
            f"verify: {ticket.get('verify_cmd')} | notes: {ticket.get('notes')}"
        )
    ticket_lines = "\n".join(lines)
    # T59 (§14.14)/T60 (§14.15): shared derivation over the ARCHITECTURE.md
    # text (T61 de-dup); the stage-specific rule strings stay verbatim.
    needs_block, ui_block = _compile_context_blocks(
        None, implicit_needs, ui_design_spec,
        goal_text=str(architecture_md or ""))
    needs_rule = ""
    if needs_block:
        needs_rule = (
            "- Write failing-first red tests for every "
            "<implicit_product_needs> item before any implementation code "
            "exists: controls respond to input with feedback, lifecycle "
            "flows work, and the accessibility markup (landmarks, natural "
            "labels, alt, aria-live) is asserted.\n")
    ui_rule = ""
    if ui_block:
        ui_rule = (
            "- Red-test the <ui_design_spec>: assert design tokens, "
            "focus styling, and the BASE_ARCHITECTURE.md section 12 loop "
            "and persistence patterns before any implementation code "
            "exists.\n")
    cap_rule = ""
    if test_cap:
        cap_rule = ("- Write %d-%d tests per new ticket. (Scaled from the "
                    "active implementer context window.)\n"
                    % (test_cap[0], test_cap[1]))
    return (
        "You are the Systems Architect. From the ARCHITECTURE.md contracts and "
        "the ticket manifest below, write the COMPLETE deterministic pytest "
        "suite for every ticket.\n\n"
        f"<architecture>\n{architecture_md}\n</architecture>\n\n"
        f"<tickets>\n{ticket_lines}\n</tickets>\n\n"
        "Output contract: one <file path=\"tests/test_xxx.py\"> block per test "
        "module and nothing else.\n\n"
        "Rules:\n"
        "- Every test derives from the ARCHITECTURE.md signatures and schema "
        "contracts; no placeholders, no skipped tests.\n"
        "- Never call sleep() (use threading.Barrier/Event seams when a wait "
        "is unavoidable); never hardcode root/home/absolute user paths - use "
        "the pytest tmp_path fixture.\n"
        "- Each module imports its target module cleanly and is fully "
        "deterministic.\n"
        "- When a module is brand-new (not yet listed in <repo_map>), import "
        "it inside the test_*() function rather than at module top level, so "
        "pytest --collect-only collects cleanly during the Red phase before "
        "the implementation exists.\n"
        "- Every ticket's suite also carries user-intent end-to-end "
        "outcome tests per BASE_ARCHITECTURE.md section 24: assert "
        "the observable end-user result (rendered output, persisted "
        "file, interactive UI state change, reload persistence) from "
        "real sample input tied to the user's stated goal, never "
        "bare endpoint wiring (an HTTP 200 without a state change) "
        "and never tautological assert True stubs.\n"
        + needs_block + needs_rule + ui_block + ui_rule + cap_rule
        + _rules_block(layers)
        + _existing_context_block(existing_context)
    )


def extract_fenced_block(text, lang):
    if not isinstance(text, str):
        return None
    want = _LANG_ALIASES.get(lang.lower(), lang.lower())
    for match in _FENCE_RE.finditer(text):
        got = match.group(1).lower()
        got = _LANG_ALIASES.get(got, got)
        if got == want:
            return match.group(2)
    return None


def extract_markdown_document(raw):
    """(document, truncated) for the Stage-1 ```markdown block (T48, §8.2).

    ARCHITECTURE.md documents routinely contain INNER code fences (file
    trees, JSON examples), so the non-greedy regex extractor would stop at
    the first inner fence and silently drop every section after it. This
    line-based extractor takes the first ```markdown/```md opener line and
    the LAST bare ``` line of the reply as the outer closer (inner fences
    pair up inside the document). An opener with no bare ``` after it means
    the reply was cut off: truncated=True and document = opener..EOF. No
    opener at all -> (None, False).
    """
    if not isinstance(raw, str):
        return None, False
    lines = raw.split("\n")
    start = None
    for index, line in enumerate(lines):
        if _MD_FENCE_OPEN_RE.match(line):
            start = index + 1
            break
    if start is None:
        return None, False
    close = None
    for index in range(len(lines) - 1, start - 1, -1):
        if lines[index].strip() == "```":
            close = index
            break
    if close is None:
        return "\n".join(lines[start:]), True
    return "\n".join(lines[start:close]), False


def extract_architecture_md(raw):
    """(document, truncated) for the Stage-1 reply - fenced or unfenced
    (T57, §14.12).

    Wraps the nested-fence-aware ``extract_markdown_document`` (T48) and
    adds the unfenced fallback: when the model emits raw markdown WITHOUT
    an outer ```markdown fence but the text carries at least one top-level
    '## ' heading, the raw text is the document (the validator and
    merge_architecture_amendments decide validity). Prose with no headings
    still degrades to (None, False), so the frozen extractor contract is
    intact.
    """
    doc, truncated = extract_markdown_document(raw)
    if doc is not None:
        return doc, truncated
    if isinstance(raw, str) and re.search(r"^##[ \t]", raw, re.MULTILINE):
        return raw, False
    return None, False


# T79 (§29): <think>...</think> reasoning blocks (an unclosed opener
# consumes the rest of the reply) are stripped before any extraction.
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*", re.DOTALL | re.IGNORECASE)


def _strip_think_blocks(text):
    """T79 (§29): drop reasoning blocks from a model reply (only ever
    called with str input - extract_fenced_json guards the type)."""
    cleaned = _THINK_BLOCK_RE.sub(" ", text)
    return _THINK_OPEN_RE.sub(" ", cleaned)


def _balanced_json_spans(text):
    """Yield the outermost balanced {...}/[...] spans of ``text`` in order
    (string/escape-aware depth counting - T79 §29)."""
    depth = 0
    start = -1
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            if depth == 0:
                start = index
            depth += 1
        elif char in "}]":
            if depth > 0:
                depth -= 1
                if depth == 0 and start >= 0:
                    yield text[start:index + 1]
                    start = -1


def extract_fenced_json(text):
    """Resilient manifest extraction (T79, §29).

    <think> reasoning is stripped first; the ```json fence stays
    authoritative (a dict when it parses to one, None otherwise - the
    frozen T13 contract); when no json fence exists the reply falls back
    to any fenced block and then to the outermost balanced JSON spans.
    The public contract is unchanged: a JSON object or None (arrays are
    never returned)."""
    if not isinstance(text, str):
        return None
    cleaned = _strip_think_blocks(text)
    block = extract_fenced_block(cleaned, "json")
    if block is not None:
        try:
            data = json.loads(block)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    for match in _FENCE_RE.finditer(cleaned):
        try:
            data = json.loads(match.group(2))
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    for span in _balanced_json_spans(cleaned):
        try:
            data = json.loads(span)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def extract_file_blocks(text):
    blocks = {}
    if not isinstance(text, str):
        return blocks
    for match in _FILE_BLOCK_RE.finditer(text):
        rel = match.group(1).strip()
        content = match.group(2)
        if not rel or rel.startswith("/") or _DRIVE_RE.match(rel):
            continue
        if ".." in Path(rel).parts:
            continue
        key = str(Path(rel))
        if key not in blocks:
            blocks[key] = content
    return blocks


def validate_architecture_md(md) -> list:
    if not isinstance(md, str) or not md.strip():
        return ["architecture document is empty"]
    errors = []
    for name in STAGE1_SECTIONS:
        heading = re.compile(
            r"^##[ \t]+(?:\d+[.)]?[ \t]+)?" + re.escape(name) + r"[ \t]*$",
            re.MULTILINE)
        match = heading.search(md)
        if match is None:
            errors.append(f"missing section '{name}'")
            continue
        rest = md[match.end():]
        nxt = re.search(r"^##[ \t]", rest, re.MULTILINE)
        body = rest[:nxt.start()] if nxt else rest
        if not body.strip():
            errors.append(f"empty section '{name}'")
    return errors


# T89 (§39): portable verify_cmd prefixes a compiled project may use when
# it has no existing .venv; validation maps them onto the strict
# VERIFY_PREFIX form in a copy so config.validate_manifest stays untouched.
_ALT_VERIFY_PREFIXES = (
    "python -m pytest",
    "python3 -m pytest",
    ".venv\\Scripts\\python.exe -m pytest",
)


def _manifest_for_validation(manifest):
    """T89 (§39): copy whose portable verify_cmd prefixes are mapped onto
    the strict VERIFY_PREFIX form for config.validate_manifest, so the
    harness's own manifest rules stay byte-strict while compiled projects
    may emit the cross-platform 'python -m pytest ...' shape. The
    original manifest is never mutated; non-list tickets pass through.
    """
    tickets = manifest.get("tickets")
    if not isinstance(tickets, list):
        return manifest
    out_tickets = []
    changed = False
    for ticket in tickets:
        verify = ticket.get("verify_cmd") if isinstance(ticket, dict) else None
        if isinstance(verify, str):
            for alt in _ALT_VERIFY_PREFIXES:
                if verify.startswith(alt + " "):
                    ticket = {**ticket,
                              "verify_cmd": VERIFY_PREFIX + verify[len(alt):]}
                    changed = True
                    break
        out_tickets.append(ticket)
    if not changed:
        return manifest
    return {**manifest, "tickets": out_tickets}


def validate_project_manifest(manifest) -> list:
    """Strict project-manifest rules on top of config.validate_manifest (§8.2)."""
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    errors = []
    name = manifest.get("project_name")
    if not isinstance(name, str) or not name.strip():
        errors.append("project_name must be a non-empty string")
    tickets = manifest.get("tickets")
    if not isinstance(tickets, list):
        errors.append("tickets must be a list")
        return errors
    errors.extend(config.validate_manifest(_manifest_for_validation(manifest)))
    position = {}
    for index, ticket in enumerate(tickets):
        if isinstance(ticket, dict) and isinstance(ticket.get("id"), str):
            position.setdefault(ticket["id"], index)
    owner = {}
    for index, ticket in enumerate(tickets):
        if not isinstance(ticket, dict):
            errors.append(f"ticket #{index}: must be an object")
            continue
        tid = ticket.get("id")
        label = tid if isinstance(tid, str) else f"#{index}"
        title = ticket.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{label}: title must be a non-empty string")
        notes = ticket.get("notes")
        if not isinstance(notes, str) or not notes.strip():
            errors.append(f"{label}: notes must be a non-empty string")
        refs = ticket.get("spec_refs")
        if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
            errors.append(f"{label}: spec_refs must be a list of strings")
        deps = ticket.get("depends_on")
        if isinstance(deps, list):
            for dep in deps:
                if isinstance(dep, str) and dep in position and position[dep] >= index:
                    errors.append(
                        f"{label}: depends_on '{dep}' must reference an earlier ticket")
        scope = ticket.get("scope_files")
        if isinstance(scope, list):
            for item in scope:
                if not isinstance(item, str):
                    continue
                if item in owner:
                    errors.append(
                        f"{label}: scope_files overlap with {owner[item]} on '{item}'")
                else:
                    owner[item] = label
        verify = ticket.get("verify_cmd")
        if isinstance(verify, str):
            if "tests/" not in verify:
                errors.append(
                    f"{label}: verify_cmd must reference at least one tests/ path")
            if _SELECT_FILTER_RE.search(verify):
                errors.append(
                    f"{label}: verify_cmd must not filter tests (-k/-m/--deselect)")
    return errors


def find_hygiene_literals(src):
    """[(lineno, kind, masked_text)] raw hygiene-violating string literals.

    Kinds: "home", "users", "windows", "secret" (T46, ARCHITECTURE.md
    §15.4). Patterns, the generic-name set and the prompt-keyword
    exclusion come from write_guard - the single source of truth shared
    with check_repo_hygiene(). Multi-line literal values are inspected
    per line; secrets are masked; synthetic fixtures (string
    concatenation/multiplication) pass by construction.
    """
    findings = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return findings
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant)
                and isinstance(node.value, str)):
            continue
        for vline in node.value.splitlines():
            low = vline.lower()
            if any(kw in low for kw in write_guard.HYGIENE_PROMPT_KEYWORDS):
                continue
            for regex, kind in ((write_guard.HYGIENE_HOME_RE, "home"),
                                (write_guard.HYGIENE_USERS_RE, "users"),
                                (write_guard.HYGIENE_WINDOWS_RE, "windows")):
                for match in regex.finditer(vline):
                    if (match.group(1).lower()
                            in write_guard.HYGIENE_GENERIC_NAMES):
                        continue
                    findings.append((node.lineno, kind, match.group(0)))
            for regex in write_guard.HYGIENE_SECRET_RES:
                for match in regex.finditer(vline):
                    findings.append((node.lineno, "secret",
                                     write_guard.mask_secret(match.group(0))))
    return findings


def validate_test_source(src) -> list:
    """Static safety rules for a generated pytest module (§8.2 stage 3)."""
    if not isinstance(src, str) or not src.strip():
        return ["test source is empty"]
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return [f"syntax error: {exc}"]
    errors = []
    has_test = any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
        for node in ast.walk(tree))
    if not has_test:
        errors.append("no test_* functions defined")
    sleep_flagged = False
    path_flagged = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and not sleep_flagged:
            func = node.func
            is_time_sleep = (
                isinstance(func, ast.Attribute) and func.attr == "sleep"
                and isinstance(func.value, ast.Name) and func.value.id == "time")
            is_bare_sleep = isinstance(func, ast.Name) and func.id == "sleep"
            if is_time_sleep or is_bare_sleep:
                errors.append(
                    "sleep() calls are forbidden (use threading.Barrier/Event seams)")
                sleep_flagged = True
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and not path_flagged):
            match = ROOT_PATH_RE.search(node.value)
            if match:
                errors.append(
                    f"hardcoded root path literal {match.group(0)!r} "
                    '(use the tmp_path fixture; build path-like fixture '
                    'strings by concatenation, e.g., "/ho" + "me/<name>")')
                path_flagged = True
    # §15.4 (T46): raw secret-like literals are rejected too; the error
    # masks the token. Path-kind findings from the helper are NOT re-added:
    # ROOT_PATH_RE above is strictly broader for every home/users/windows
    # shape it covers.
    secret_flagged = False
    for lineno, kind, text in find_hygiene_literals(src):
        if kind == "secret" and not secret_flagged:
            errors.append(
                "raw secret-like token %s at line %d - build synthetic "
                'fixtures by concatenation or multiplication instead '
                '(e.g., "sk-" + "a" * 20)' % (text, lineno))
            secret_flagged = True
    return errors


_RUN_CMD_METACHARS = ";|&$`><\n\r"


def validate_run_cmd(cmd):
    """T97 (M-5): tokenized gate for the compiler run seam. argv lists are
    always accepted (default_run_cmd shlex.join-quotes every part, so
    metacharacters inside a list element stay literal); string commands
    must carry no shell metacharacters, mirroring the harness run_cmd
    security gate so LLM-adjacent content can never reach the shell
    through this seam. Returns None when safe, else the refusal reason.
    Pure stdlib, never raises."""
    if isinstance(cmd, (list, tuple)):
        return None
    if not isinstance(cmd, str) or not cmd.strip():
        return "command must be a non-empty string or argv list"
    for ch in _RUN_CMD_METACHARS:
        if ch in cmd:
            return f"command contains shell metacharacter {ch!r}"
    return None


def default_run_cmd(cmd, cwd, timeout=180):
    """Stdlib subprocess seam: (rc, combined-output); timeout => (124, msg);
    T97 (M-5): a string that fails validate_run_cmd => (125, refusal)."""
    reason = validate_run_cmd(cmd)
    if reason:
        return 125, f"command rejected by security gate: {reason}"
    if isinstance(cmd, (list, tuple)):
        cmd = shlex.join(str(part) for part in cmd)
    try:
        proc = subprocess.run(
            cmd, shell=True, cwd=cwd, capture_output=True,
            text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"command timed out after {timeout}s"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _utc_stamp():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")


def _has_files(root):
    try:
        return any(p.is_file() for p in Path(root).rglob("*") if ".git" not in p.parts)
    except OSError:
        return False


def _init_git_repo(target, run):
    """git init -b main + initial commit (allow-empty if empty) for non-repos."""
    try:
        Path(target).mkdir(parents=True, exist_ok=True)
        rc, out = run(["git", "init", "-b", "main"], cwd=target)
        if rc != 0:
            return {"ok": False, "error": out.strip() or "git init failed"}
        if _has_files(target):
            rc, out = run(["git", "add", "-A"], cwd=target)
            if rc != 0:
                return {"ok": False, "error": out.strip() or "git add failed"}
        rc, out = run(["git", "-c", "user.name=Architect",
                       "-c", "user.email=architect@localhost", "commit",
                       "--allow-empty", "-m", "initial"], cwd=target)
        if rc != 0:
            return {"ok": False, "error": out.strip() or "git commit failed"}
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _make_worktree(target, run):
    stamp = _utc_stamp()
    branch = f"agent/compile-{stamp}"
    wt = f"{target}/.worktrees/{branch.replace('/', '-')}"
    try:
        rc, out = run(["git", "worktree", "add", "-b", branch, wt], cwd=target)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if rc != 0:
        return {"ok": False, "error": out.strip() or "git worktree add failed"}
    return {"ok": True, "mode": "worktree", "target": wt,
            "worktree_path": wt, "branch": branch}


def _prepared_with_venv(source, prepared):
    """T56 (§14.10): best-effort .venv symlink into a freshly created
    compile worktree; a link failure never fails the prepare itself."""
    if prepared.get("ok") and prepared.get("mode") == "worktree":
        link_venv_into_worktree(source, prepared["target"])
    return prepared


def prepare_target(target_dir, run_cmd=None):
    """§10.2/§14.1: every target gets an isolated ``git worktree`` on branch
    agent/compile-<stamp>, leaving the source checkout untouched. ``~`` is
    expanded and missing directories are created automatically (parents
    included) before the bootstrap; empty/whitespace paths, the filesystem
    root, and existing regular files are rejected cleanly. Non-repos are
    first initialized (``git init -b main`` + initial commit of existing
    files, or an empty initial commit) so they can be worktree-isolated
    too - never writing onto ``main``.
    Failures return {'ok': False, 'error': ...}.
    """
    run = run_cmd or default_run_cmd
    target = os.path.expanduser(str(target_dir).strip())
    if not target:
        return {"ok": False, "error": "target_dir is required"}
    if os.path.abspath(target) == "/":
        return {"ok": False, "error": "refusing to compile into the filesystem root"}
    if os.path.isfile(target):
        return {"ok": False, "error": "target path is an existing file, not a directory"}
    try:
        Path(target).mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    try:
        rc, out = run(["git", "rev-parse", "--is-inside-work-tree"], cwd=target)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if rc == 128:
        init = _init_git_repo(target, run)
        if not init.get("ok"):
            return init
        # Re-probe: should now be inside a work tree.
        try:
            rc, out = run(["git", "rev-parse", "--is-inside-work-tree"], cwd=target)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if rc != 0 or out.strip() != "true":
            return {"ok": False, "error": out.strip() or "git rev-parse failed"}
        return _prepared_with_venv(target, _make_worktree(target, run))
    if rc != 0:
        return {"ok": False, "error": out.strip() or "git rev-parse failed"}
    if out.strip() != "true":
        return {"ok": True, "mode": "in_place", "target": target}
    return _prepared_with_venv(target, _make_worktree(target, run))


def _stamp():
    return _utc_stamp()


_BACKUP_FILES = ("ARCHITECTURE.md", "tasks.json")


def backup_existing_project(target_dir, stamp=None):
    """Snapshot existing compile artifacts under ``.harness_backups/compile-<stamp>/``.

    Guarded (§15.1): the runtime overwrite-protection safety lock must pass
    before any backup byte touches disk; a failed gate raises
    write_guard.WriteGuardError and nothing is copied.
    """
    write_guard.assert_write_guard_verified()
    target = Path(str(target_dir))
    sources = [rel for rel in _BACKUP_FILES if (target / rel).is_file()]
    tests_dir = target / "tests"
    if tests_dir.is_dir():
        sources.extend(
            str(p.relative_to(target))
            for p in sorted(tests_dir.rglob("*.py")) if p.is_file())
    if not sources:
        return {"ok": True, "backup_dir": None, "backed_up": []}
    backup_dir = target / ".harness_backups" / ("compile-" + (stamp or _stamp()))
    backed_up = []
    try:
        for rel in sources:
            dest = backup_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target / rel, dest)
            backed_up.append(rel)
    except OSError as exc:
        return {"ok": False, "error": str(exc), "backup_dir": None,
                "backed_up": backed_up}
    return {"ok": True, "backup_dir": str(backup_dir), "backed_up": backed_up}


def _manifest_prior_ids(existing_context):
    """T72 (§22): the ids of the manifest an incremental compile continues.

    Feeds config.normalize_manifest_ticket_ids so replacement ticket ids
    never reuse a number the existing sequence already owns. None when the
    context carries no usable existing manifest. T95 (§45): the historical
    tasks_archive.json rides along too, so numbering never collides with
    archived tickets even when tasks.json is compact.
    """
    if not isinstance(existing_context, dict):
        return None
    ids = []
    for key, list_key in (("tasks_json", "tickets"),
                          ("tasks_archive_json", "archived_tickets")):
        prior = existing_context.get(key)
        if not isinstance(prior, dict):
            continue
        for t in (prior.get(list_key) or []):
            if isinstance(t, dict):
                ids.append(t.get("id"))
    return ids or None


def _merge_manifest(existing, new):
    """Preserve existing tickets the new manifest dropped (new wins on id),
    and preserve ``status: "done"`` on tickets regenerated by the new manifest."""
    if not isinstance(existing, dict) or not isinstance(new, dict):
        return new
    existing_by_id = {t.get("id"): t for t in existing.get("tickets", []) if isinstance(t, dict)}
    new_tickets = []
    for ticket in new.get("tickets", []):
        if isinstance(ticket, dict) and ticket.get("id") in existing_by_id \
                and existing_by_id[ticket["id"]].get("status") == "done":
            ticket = dict(ticket)
            ticket["status"] = "done"
        new_tickets.append(ticket)
    merged = dict(new)
    merged["tickets"] = new_tickets
    extra = [t for t in existing.get("tickets", [])
             if isinstance(t, dict) and t.get("id") not in {t.get("id") for t in new_tickets}]
    if extra:
        merged["tickets"] = list(new_tickets) + extra
    return merged


# T64 (§14.17): virtual-environment, cache and VCS directories never enter
# the compile <repo_map> - an imported project's local .venv must not drown
# the map in third-party site-packages symbols.
_REPO_MAP_EXCLUDE_DIRS = frozenset({
    ".git", ".harness_backups", ".venv", "venv", "env",
    "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache",
})


def build_repo_map(target_dir):
    """AST repo map: ``path: def name(...) / class Name`` lines for *.py files."""
    root = Path(str(target_dir))
    lines = []
    try:
        files = sorted(p for p in root.rglob("*.py")
                       if p.is_file()
                       and not (_REPO_MAP_EXCLUDE_DIRS
                                & set(p.relative_to(root).parts)))
    except (OSError, ValueError):
        return ""
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            continue
        rel = str(path.relative_to(root))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = ", ".join(a.arg for a in node.args.args)
                lines.append(f"{rel}: def {node.name}({args})")
            elif isinstance(node, ast.ClassDef):
                lines.append(f"{rel}: class {node.name}")
    return "\n".join(lines)


def load_existing_context(target_dir):
    """Existing ARCHITECTURE.md + tasks.json + AST repo map from ``target_dir``."""
    root = Path(str(target_dir))
    ctx = {}
    try:
        if (root / "ARCHITECTURE.md").is_file():
            ctx["architecture_md"] = (root / "ARCHITECTURE.md").read_text(encoding="utf-8")
        if (root / "tasks.json").is_file():
            ctx["tasks_json"] = json.loads((root / "tasks.json").read_text(encoding="utf-8"))
        if (root / "LESSONS.md").is_file():
            ctx["lessons_md"] = (root / "LESSONS.md").read_text(encoding="utf-8")
        # T69 (§19): docs/*.md ride the existing context only when the
        # target actually carries them (the <docs> section stays gated).
        docs_dir = root / "docs"
        if docs_dir.is_dir():
            docs_parts = [p.read_text(encoding="utf-8")
                          for p in sorted(docs_dir.glob("*.md"))]
            if docs_parts:
                ctx["docs_md"] = "\n\n".join(docs_parts)
    except (OSError, ValueError):
        pass
    # T95 (§45): the historical archive rides along so replacement ticket
    # ids never collide with rotated tickets even when tasks.json is compact.
    try:
        if (root / "tasks_archive.json").is_file():
            ctx["tasks_archive_json"] = json.loads(
                (root / "tasks_archive.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    repo_map = build_repo_map(root)
    if repo_map:
        ctx["repo_map"] = repo_map
    return ctx or None


STUDIO_CONTEXT_CLIP = 9000
# T54 (§14.9): model-context-scaled studio budgets. The planner role's
# optional context_window config maps onto a smoothly growing block
# budget so small local models stay fast while large-context models see
# richer live workspace previews. Anchors: <= 32768 -> baseline,
# 65536 -> 24000, >= 131072 -> 48000, piecewise linear in between.
_CONTEXT_WINDOW_SMALL = 32768
_CONTEXT_WINDOW_MID = 65536
_CONTEXT_WINDOW_LARGE = 131072
_CONTEXT_BUDGET_MID = 24000
_CONTEXT_BUDGET_LARGE = 48000
# T54 (§14.9): the proportional section clips inside studio_context_block;
# above the baseline budget every clip scales by max_chars /
# STUDIO_CONTEXT_CLIP so the sections actually fill the larger budget.
_STUDIO_VISION_CLIP = 3000
_STUDIO_ARCH_CLIP = 3950
_STUDIO_REPO_MAP_CLIP = 3000
_STUDIO_LESSONS_CLIP = 2000
# T58 (§14.13): the dashboard appends the frozen T51 tools block (724
# chars) plus two join separators after studio_context_block, and the
# frozen bounded-test formula budgets the whole system message - so the
# vision guidance tails only ride within this reserve-aware headroom.
_CHAT_TOOLS_RESERVE = 728


def compute_studio_context_budget(context_window):
    """Studio context budget for a model context window (T54, §14.9).

    ``None``, non-int, or ``<= 32768`` keeps the frozen STUDIO_CONTEXT_CLIP
    baseline (small local models stay fast); between the anchors the
    budget scales piecewise linearly through 24000 @ 65536 and caps at
    48000 for >= 131072. Always returns an int.
    """
    if not isinstance(context_window, int):
        return STUDIO_CONTEXT_CLIP
    if context_window <= _CONTEXT_WINDOW_SMALL:
        return STUDIO_CONTEXT_CLIP
    if context_window >= _CONTEXT_WINDOW_LARGE:
        return _CONTEXT_BUDGET_LARGE
    if context_window <= _CONTEXT_WINDOW_MID:
        span = _CONTEXT_WINDOW_MID - _CONTEXT_WINDOW_SMALL
        grow = _CONTEXT_BUDGET_MID - STUDIO_CONTEXT_CLIP
        return STUDIO_CONTEXT_CLIP + int(round(
            (context_window - _CONTEXT_WINDOW_SMALL) * grow / span))
    span = _CONTEXT_WINDOW_LARGE - _CONTEXT_WINDOW_MID
    grow = _CONTEXT_BUDGET_LARGE - _CONTEXT_BUDGET_MID
    return _CONTEXT_BUDGET_MID + int(round(
        (context_window - _CONTEXT_WINDOW_MID) * grow / span))


def _tasks_summary(tasks_json):
    """Bounded chat-facing summary of a tasks.json manifest (T47)."""
    if not isinstance(tasks_json, dict):
        return ""
    tickets = tasks_json.get("tickets")
    if not isinstance(tickets, list):
        return ""
    lines = []
    name = tasks_json.get("project_name")
    if isinstance(name, str) and name.strip():
        lines.append("project: " + name.strip())
    done = [t for t in tickets
            if isinstance(t, dict) and t.get("status") == "done"]
    lines.append("tickets: %d total, %d done" % (len(tickets), len(done)))
    for t in tickets[-8:]:
        if isinstance(t, dict):
            lines.append("- %s [%s]: %s" % (t.get("id", "?"),
                                            t.get("status", "?"),
                                            t.get("title", "")))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# T53 (§14.8): Living Project Vision - the git-ignored VISION.md north-star.
#
# VISION.md is a living artifact of every compile target: bootstrap on
# import (never overwriting), conversational <vision_update> evolution,
# a scope-creep guard with lean alternatives + explicit human override,
# and vision-guided expansion with v1.0 graduation. It is gitignored, so
# it never enters `written`, commits, or publishes unless a human opts in.
# ---------------------------------------------------------------------------
VISION_FILE = "VISION.md"
VISION_SECTIONS = (
    "Core Purpose",
    "Target Users & Scale Tier",
    "In-Scope MVP / v1.0 Ship Criteria",
    "Explicit Non-Goals (Scope Boundaries)",
)
MISSING_VISION_BLOCK = (
    "<missing_vision>No VISION.md exists in this workspace yet. Ask the "
    "user right off the bat what the core purpose and MVP goal of the "
    "project are, then synthesize VISION.md from their response and the "
    "existing workspace context via <vision_update>.</missing_vision>"
)
VISION_UPDATE_PROTOCOL = (
    "To create or evolve the project's VISION.md during this conversation, "
    "emit one block with the COMPLETE updated VISION.md markdown wrapped "
    "in <vision_update> and </vision_update>. It is saved to VISION.md "
    "automatically and stripped from your visible reply - never show the "
    "tags to the user."
)
# T58 (§14.13): the vision baseline - the committed human guide
# (BASE_VISION.md) mirrors this machine contract verbatim (test-enforced
# sync), and every generation/onboarding/update path carries it so any
# model's output is parser-valid.
VISION_FORMAT_GUIDE = (
    "VISION.md format contract:\n"
    "- Start with the title line '# Project Vision'.\n"
    "- Exactly these four level-2 headings, verbatim, in order:\n"
    "  1. ## Core Purpose\n"
    "  2. ## Target Users & Scale Tier\n"
    "  3. ## In-Scope MVP / v1.0 Ship Criteria\n"
    "  4. ## Explicit Non-Goals (Scope Boundaries)\n"
    "- Ship criteria: 3-5 concrete '- [ ] ...' checkbox lines.\n"
    "- Non-goals: 2-4 '- ...' bullet lines.\n"
    "- Everything else is plain prose; never emit prompt tags."
)
VISION_ONBOARDING_GUIDE = (
    "Vision onboarding: ask the user about all four VISION.md sections "
    "in plain language before drafting -\n"
    "- Core Purpose: what is this for, in one or two sentences?\n"
    "- Target Users & Scale Tier: who uses it, how many at once, and "
    "what comfort or accessibility needs should it honor?\n"
    "- In-Scope MVP / v1.0 Ship Criteria: 3-5 checkable '- [ ]' "
    "outcomes.\n"
    "- Explicit Non-Goals (Scope Boundaries): 2-4 promises it will "
    "NOT do.\n"
    "Then synthesize the document via <vision_update>."
)
SEEDED_VISION_CONFIRM_CUE = (
    "<seeded_vision>This VISION.md was auto-seeded from the workspace "
    "(README/repo map) and still contains placeholder text. Ask the "
    "user to confirm or refine each section - purpose, target users "
    "and scale, ship criteria, non-goals - and save the refined "
    "document via <vision_update> before building.</seeded_vision>"
)
# Synced with the _fallback_vision_sections / _render_vision_md
# placeholders so a seeded draft always draws the confirm-or-refine cue.
_VISION_SEED_MARKERS = (
    "(no description yet",
    "(who uses this project",
    "(refine with the Systems Architect)",
    "(list what this project will explicitly NOT do)",
    "(describe this with the Systems Architect)",
)
_VISION_UPDATE_RE = re.compile(r"<vision_update>(.*?)</vision_update>",
                               re.DOTALL)
_VISION_VERDICT_RE = re.compile(
    r"^VERDICT:\s*(IN_SCOPE|OUT_OF_SCOPE)\s*$", re.MULTILINE)
_VISION_LEAN_RE = re.compile(r"^LEAN:\s*(.+?)\s*$", re.MULTILINE)
_SHIP_CRITERIA_RE = re.compile(r"^\s*-\s*\[( |x|X)\]", re.MULTILINE)
_VISION_CRITERIA_PREFIX_RE = re.compile(r"^\s*-\s*\[[ xX]\]\s*")


def load_vision_md(target_dir):
    """The target's own VISION.md text, or '' when missing/unreadable."""
    if not target_dir:
        return ""
    path = Path(str(target_dir)) / VISION_FILE
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


def _vision_section_body(vision_md, name):
    """Body text under a canonical ``## <name>`` heading ('' when absent)."""
    text = str(vision_md or "")
    pattern = r"^##\s+(?:\d+[.)]\s*)?" + re.escape(name) + r"\s*$"
    m = re.search(pattern, text, re.MULTILINE)
    if not m:
        return ""
    rest = text[m.end():]
    nxt = re.search(r"^##\s", rest, re.MULTILINE)
    return (rest[:nxt.start()] if nxt else rest).strip()


def _render_vision_md(sections):
    """Render the canonical four-section VISION.md document."""
    lines = ["# Project Vision", ""]
    for name in VISION_SECTIONS:
        body = str(sections.get(name, "")).strip()
        lines.append("## " + name)
        lines.append(body if body
                     else "(describe this with the Systems Architect)")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def _parse_vision_md(text):
    """Parse a VISION.md-style reply into {section: body}, or None.

    All four canonical sections must be present with non-empty bodies and
    the ship-criteria section must carry at least one ``- [`` checkbox
    line; numeric heading prefixes are tolerated.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    sections = {}
    for name in VISION_SECTIONS:
        pattern = (r"^##\s+(?:\d+[.)]\s*)?" + re.escape(name) + r"\s*$")
        m = re.search(pattern, text, re.MULTILINE)
        if not m:
            return None
        rest = text[m.end():]
        nxt = re.search(r"^##\s", rest, re.MULTILINE)
        body = (rest[:nxt.start()] if nxt else rest).strip()
        if not body:
            return None
        if name == "In-Scope MVP / v1.0 Ship Criteria" and "- [" not in body:
            return None
        sections[name] = body
    return sections


_VISION_ANY_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*$")
_VISION_CHECKBOX_RE = re.compile(r"^\s*[*\-]\s*\[\s*([ xX])\s*\]")


def normalize_vision_md(raw_md):
    """Canonical VISION.md text for ``raw_md``, or None when unrepairable
    (T58, §14.13).

    Pure formatting repair for small-model drift: numbered or deep
    canonical headings ('## 1. Core Purpose', '### Target Users & Scale
    Tier') are normalized to the canonical '## <section>' shape and
    checkbox markers ('* [ ]', '-[x]') to '- [ ]' / '- [x]'; body prose
    is never rewritten. Returns the rendered canonical document only
    when all four sections validate with at least one ship criterion,
    else None so callers fall back cleanly. Never raises.
    """
    if not isinstance(raw_md, str) or not raw_md.strip():
        return None
    canon = {_section_key(name): name for name in VISION_SECTIONS}
    out_lines = []
    title_seen = False
    for line in raw_md.split("\n"):
        heading = _VISION_ANY_HEADING_RE.match(line)
        if heading:
            text = heading.group(2).strip()
            if text.lower() == "project vision":
                title_seen = True
                out_lines.append("# Project Vision")
                continue
            key = _section_key(text)
            if key in canon:
                out_lines.append("## " + canon[key])
                continue
            out_lines.append(line)
            continue
        checkbox = _VISION_CHECKBOX_RE.match(line)
        if checkbox:
            mark = "x" if checkbox.group(1).lower() == "x" else " "
            out_lines.append("- [%s]%s" % (mark, line[checkbox.end():]))
            continue
        out_lines.append(line)
    if not title_seen:
        out_lines.insert(0, "# Project Vision")
        out_lines.insert(1, "")
    sections = _parse_vision_md("\n".join(out_lines))
    if not sections:
        return None
    return _render_vision_md(sections)


def _vision_seed_description(target_dir):
    """README/repo-map hints for the deterministic bootstrap (T53)."""
    root = Path(str(target_dir or "").strip())
    if not root.is_dir():
        return ""
    try:
        readme = root / "README.md"
        if readme.is_file():
            text = readme.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return boa.clip(text, 1200, 0)
    except OSError:
        pass
    try:
        mapping = build_repo_map(root)
        if mapping:
            return boa.clip(mapping, 800, 0)
    except Exception:
        pass
    return ""


def _fallback_vision_sections(description):
    purpose = str(description or "").strip() or (
        "(no description yet - tell the Systems Architect the core "
        "purpose)")
    return {
        "Core Purpose": purpose,
        "Target Users & Scale Tier": (
            "(who uses this project, and at what scale?)"),
        "In-Scope MVP / v1.0 Ship Criteria": "\n".join([
            "- [ ] First checkable v1.0 criterion (refine with the "
            "Systems Architect)",
            "- [ ] Second checkable v1.0 criterion (refine with the "
            "Systems Architect)",
            "- [ ] Third checkable v1.0 criterion (refine with the "
            "Systems Architect)",
        ]),
        "Explicit Non-Goals (Scope Boundaries)": (
            "- (list what this project will explicitly NOT do)"),
    }


def generate_vision_md(project_description, target_dir=None, chat_fn=None):
    """Extrapolate a concise four-section VISION.md (T53, §14.8).

    With a callable ``chat_fn`` the model drafts the document; the reply
    is parsed and normalized into the canonical sections, and malformed
    or failing replies fall back. Without a seam - or on fallback - a
    deterministic template is filled from ``project_description`` (plus
    README/repo-map hints from ``target_dir``), always yielding three
    checkable ``- [ ]`` v1.0 criteria.
    """
    description = str(project_description or "").strip()
    if chat_fn is not None and callable(chat_fn):
        try:
            prompt = (
                "Draft a concise project vision document with EXACTLY "
                "these four level-2 sections: "
                + "; ".join(VISION_SECTIONS)
                + ".\nThe In-Scope MVP section must list 3-5 checkable "
                "criteria as '- [ ] ...' lines. Plain language, no filler."
                "\n" + VISION_FORMAT_GUIDE
                + "\nProject description: "
                + (description or "(none - infer from the workspace)")
                + "\n")
            # T58 (§14.13): repair small-model drift before parsing; an
            # unrepairable reply still falls back to the template.
            reply_text = str(chat_fn(prompt) or "")
            sections = _parse_vision_md(normalize_vision_md(reply_text)
                                        or reply_text)
        except Exception:
            sections = None
        if sections:
            return _render_vision_md(sections)
    if target_dir and not description:
        description = _vision_seed_description(target_dir)
    return _render_vision_md(_fallback_vision_sections(description))


def write_vision_md(target_dir, content):
    """Guarded atomic write of VISION.md (T53, §15.1 pattern)."""
    write_guard.assert_write_guard_verified()
    path = Path(str(target_dir)) / VISION_FILE
    atomic_write_text(path, str(content))
    return path


def bootstrap_vision_md(target_dir, chat_fn=None):
    """Synthesize an initial VISION.md for an imported project (T53).

    Never overwrites an existing VISION.md. The seed description is
    inferred from README.md / the AST repo map; without an injected
    ``chat_fn`` the synthesis stays deterministic (the frozen
    continuation iterators carry exactly three replies). Returns a
    status dict; filesystem problems never raise.
    """
    root = Path(str(target_dir or "").strip())
    if not root.is_dir():
        return {"ok": False, "created": False,
                "error": "target_dir is not an existing directory"}
    if (root / VISION_FILE).is_file():
        return {"ok": True, "created": False,
                "path": str(root / VISION_FILE)}
    description = _vision_seed_description(root)
    text = generate_vision_md(description, chat_fn=chat_fn)
    try:
        write_vision_md(root, text)
    except write_guard.WriteGuardError:
        raise
    except Exception as exc:
        return {"ok": False, "created": False, "error": str(exc)}
    return {"ok": True, "created": True, "path": str(root / VISION_FILE)}


def extract_vision_update(text):
    """The <vision_update> payload of ``text``, or None (T53)."""
    if not isinstance(text, str):
        return None
    m = _VISION_UPDATE_RE.search(text)
    return m.group(1) if m else None


def strip_vision_update(text):
    """Remove <vision_update> blocks; untagged replies stay byte-identical.

    Mirrors the strip_read_request convention (T39): the tag never
    reaches the user's screen, and the visible reply keeps everything
    around it.
    """
    if not isinstance(text, str) or "<vision_update>" not in text:
        return text
    return _VISION_UPDATE_RE.sub("", text).strip()


def vision_ship_criteria(vision_md):
    """(total, checked) counts of the In-Scope MVP checkbox criteria."""
    body = _vision_section_body(vision_md,
                                "In-Scope MVP / v1.0 Ship Criteria")
    marks = _SHIP_CRITERIA_RE.findall(body)
    total = len(marks)
    checked = sum(1 for m in marks if m != " ")
    return (total, checked)


def vision_ship_ready(vision_md):
    """True when every v1.0 ship criterion is checked off (T53)."""
    total, checked = vision_ship_criteria(vision_md)
    return total > 0 and checked == total


def _vision_tokens(text):
    return [tok for tok in re.split(r"[^A-Za-z0-9]+", str(text or "").lower())
            if len(tok) >= 4]


def _vision_heuristic_verdict(request_text, vision_md):
    request = str(request_text or "").lower()
    non_goals = _vision_section_body(
        vision_md, "Explicit Non-Goals (Scope Boundaries)")
    scope = _vision_section_body(vision_md,
                                 "In-Scope MVP / v1.0 Ship Criteria")
    for token in _vision_tokens(non_goals):
        if token in request:
            first = ""
            for line in scope.splitlines():
                line = line.strip()
                if line.startswith("- ["):
                    first = _VISION_CRITERIA_PREFIX_RE.sub("", line).strip()
                    break
            lean = (("Focus on the in-scope MVP first: " + first) if first
                    else "Stick to the listed v1.0 ship criteria before "
                         "adding scope.")
            return {"aligned": False, "requires_override": True,
                    "warning": (f"This request touches a stated non-goal "
                                f"('{token}' matches the vision's Explicit "
                                f"Non-Goals). Building it now risks "
                                f"delaying the v1.0 ship date."),
                    "lean_alternative": lean}
    return {"aligned": True}


def _vision_chat_verdict(request_text, vision_md, chat_fn):
    prompt = (
        "You are guarding a project's scope against its vision. Compare "
        "the request against the VISION.md below.\n"
        "Reply with EXACTLY two lines: a verdict line 'VERDICT: IN_SCOPE' "
        "or 'VERDICT: OUT_OF_SCOPE', and when out of scope a line starting "
        "'LEAN: ' with a leaner in-scope alternative.\n"
        "## VISION.md\n" + boa.clip(str(vision_md or ""), 3000, 0) + "\n"
        "## Request\n" + str(request_text or ""))
    reply = str(chat_fn(prompt) or "")
    m = _VISION_VERDICT_RE.search(reply)
    if not m:
        return None
    if m.group(1) == "IN_SCOPE":
        return {"aligned": True}
    lean_m = _VISION_LEAN_RE.search(reply)
    lean = lean_m.group(1).strip() if lean_m else ""
    return {"aligned": False, "requires_override": True,
            "warning": ("This request goes beyond the project's vision. "
                        "Building it now risks delaying the v1.0 ship "
                        "date."),
            "lean_alternative": lean
            or "Stick to the listed v1.0 ship criteria before adding scope."}


def evaluate_scope_alignment(request_text, vision_md, chat_fn=None):
    """Guard proposed scope against the VISION.md north-star (T53).

    Returns ``{"aligned": True}`` when the request matches the vision (or
    no vision/request exists to compare), else ``{"aligned": False,
    "warning": <plain English>, "lean_alternative": str,
    "requires_override": True}``. With a callable ``chat_fn`` the model
    verdict governs (VERDICT:/LEAN: lines; malformed or failing replies
    fall back); without it, a deterministic heuristic flags explicit
    non-goal collisions only.
    """
    request = str(request_text or "").strip()
    vision = str(vision_md or "").strip()
    if not request or not vision:
        return {"aligned": True}
    if chat_fn is not None and callable(chat_fn):
        try:
            verdict = _vision_chat_verdict(request, vision, chat_fn)
        except Exception:
            verdict = None
        if verdict is not None:
            return verdict
    return _vision_heuristic_verdict(request, vision)


def _expand_done_tickets(tasks_json):
    """Titles of completed tickets for the expansion context (T53)."""
    tickets = (tasks_json.get("tickets")
               if isinstance(tasks_json, dict) else None)
    if not isinstance(tickets, list):
        return []
    lines = []
    for ticket in tickets:
        if isinstance(ticket, dict) and ticket.get("status") == "done":
            lines.append("- %s: %s" % (ticket.get("id", "?"),
                                       ticket.get("title", "")))
    return lines


# T71 (§21): oversized-markdown section slicing. Above this line count the
# studio context + Stage-1 continuation ride bounded section slices instead
# of the full document, so large existing repos never exhaust context.
CHUNK_LINE_THRESHOLD = 400
# T71 (§21): per-section body cap inside chunked_section_slice.
_SECTION_SLICE_LINES = 40


def chunked_section_slice(text, threshold=None):
    """T71 (§21): bounded section slices for oversized markdown documents.

    At or below the threshold the text is returned verbatim (byte-identical,
    so every small-repo pin holds). Above it: an <architecture_index> heading
    index (L<n>: heading) plus the first _SECTION_SLICE_LINES lines of each
    '## ' section (plus any preamble) with an explicit truncation marker.
    """
    if not isinstance(text, str):
        return text
    th = (threshold if isinstance(threshold, int)
          and not isinstance(threshold, bool) and threshold > 0
          else CHUNK_LINE_THRESHOLD)
    lines = text.splitlines()
    if len(lines) <= th:
        return text
    heads = [i for i, ln in enumerate(lines) if ln.startswith("## ")]
    index = ["<architecture_index>"]
    for i in heads:
        index.append("L%d: %s" % (i + 1, lines[i]))
    index.append("</architecture_index>")
    parts = ["\n".join(index)]
    ranges = []
    if heads:
        if heads[0] > 0:
            ranges.append((0, heads[0]))  # preamble before the first heading
        for n, start in enumerate(heads):
            end = heads[n + 1] if n + 1 < len(heads) else len(lines)
            ranges.append((start, end))
    else:
        ranges.append((0, len(lines)))
    for start, end in ranges:
        chunk = lines[start:end]
        parts.append("\n".join(chunk[:_SECTION_SLICE_LINES]))
        if len(chunk) > _SECTION_SLICE_LINES:
            parts.append("... [section continues: %d more lines omitted - "
                         "request a targeted slice] ..."
                         % (len(chunk) - _SECTION_SLICE_LINES))
    return "\n\n".join(parts)


def studio_context_block(target_dir, max_chars=STUDIO_CONTEXT_CLIP):
    """Bounded live-workspace context for Studio chat (T47, §8.1/§14.4).

    Returns '' for empty/missing/non-directory targets so brand-new
    brainstorming is unaffected. An existing directory always leads with
    the vision north-star (T53): the <project_vision> block (plus the
    <vision_update> protocol) when VISION.md exists, otherwise the
    verbatim <missing_vision> onboarding cue. The rest reads strictly from
    the target workspace (T36 target-relative isolation):
    load_existing_context artifacts (architecture clipped 3950, a
    tasks-status summary, the AST repo map clipped 3000, lessons clipped
    2000, vision clipped 3000) plus the active architecture layers; the
    whole block is bounded via boa.clip. T54 (§14.9): when max_chars
    exceeds STUDIO_CONTEXT_CLIP every inner section clip scales by
    max_chars / STUDIO_CONTEXT_CLIP so large-context models fill the
    budget; the baseline default stays byte-identical.
    """
    root = Path(str(target_dir or "").strip())
    if not root.is_dir():
        return ""
    # T54 (§14.9): proportional section scaling - above the baseline
    # budget every inner clip grows with max_chars so ARCHITECTURE.md,
    # the tasks-status summary, VISION.md and the rule layers really
    # fill the larger context; at/below the baseline every clip keeps
    # its frozen value (byte-identical default behavior).
    try:
        _scale = (max_chars / float(STUDIO_CONTEXT_CLIP)
                  if max_chars > STUDIO_CONTEXT_CLIP else 1.0)
    except TypeError:
        _scale = 1.0

    def _section_clip(base, text):
        return boa.clip(text, int(base * _scale), 0)

    ctx = load_existing_context(str(root)) or {}
    header = ("<workspace_context>\nThe user pointed this chat at an existing "
              "project folder; use the live context below, not pasted "
              "files:\n")
    parts = []
    if isinstance(ctx.get("architecture_md"), str):
        parts.append("<existing_architecture>\n"
                     + _section_clip(_STUDIO_ARCH_CLIP,
                                     chunked_section_slice(ctx["architecture_md"]))
                     + "\n</existing_architecture>")
    summary = _tasks_summary(ctx.get("tasks_json"))
    if summary:
        parts.append("<project_status>\n" + summary + "\n</project_status>")
    if ctx.get("repo_map"):
        parts.append("<repo_map>\n"
                     + _section_clip(_STUDIO_REPO_MAP_CLIP, ctx["repo_map"])
                     + "\n</repo_map>")
    if ctx.get("lessons_md"):
        parts.append("<lessons>\n"
                     + _section_clip(_STUDIO_LESSONS_CLIP, ctx["lessons_md"])
                     + "\n</lessons>")
    # T69 (§19): the docs section rides only when the target carries
    # docs/*.md (load_existing_context -> docs_md), bounded by
    # context.docs_max_chars; doc-less targets keep the frozen bytes.
    if isinstance(ctx.get("docs_md"), str) and ctx["docs_md"].strip():
        parts.append("<docs>\n"
                     + boa.clip(ctx["docs_md"], _docs_context_cap(), 0)
                     + "\n</docs>")
    # T53 (§14.8): clip the chat rule layers (base/harness) so the Studio
    # context stays bounded as the rule docs grow; the wrapper tags ride
    # along, so rule presence is unaffected. Compile prompts keep full
    # layers via _rules_block.
    _layers = _load_architecture_layers(str(root))
    for _layer_key in ("base", "harness"):
        _layer_val = _layers.get(_layer_key)
        if isinstance(_layer_val, str) and _layer_val.strip():
            _layers[_layer_key] = boa.clip(_layer_val.strip(),
                                           int(_CHAT_RULES_CLIP * _scale), 0)
    rules = _rules_block(_layers)
    if rules:
        parts.append(rules.strip())
    # T53 (§14.8): the north-star leads - T58 builds it last so the
    # guidance-tail budget decision sees the full rest-of-block size.
    # T58 (§14.13): the format contract / onboarding / confirm tails
    # ride only when the frozen bounded-test headroom allows (the
    # dashboard appends the frozen T51 tools block after this block);
    # a tight workspace degrades to the frozen T53/T47 shapes verbatim.
    vision = load_vision_md(str(root))
    _base = len(header + "\n\n".join(parts) + "\n") + 2
    _headroom = max_chars + len(boa.MIDDLE_SEPARATOR) - _CHAT_TOOLS_RESERVE
    if vision.strip():
        _head = ("<project_vision>\n"
                 + _section_clip(_STUDIO_VISION_CLIP, vision.strip())
                 + "\n" + VISION_UPDATE_PROTOCOL)
        _tail = "\n" + VISION_FORMAT_GUIDE
        if any(marker in vision for marker in _VISION_SEED_MARKERS):
            _tail += "\n" + SEEDED_VISION_CONFIRM_CUE
        _tail += "\n</project_vision>"
        if _base + len(_head) + len(_tail) > _headroom:
            _tail = "\n</project_vision>"
        parts.insert(0, _head + _tail)
    else:
        _tail = ("\n" + VISION_ONBOARDING_GUIDE
                 + "\n" + VISION_FORMAT_GUIDE)
        if _base + len(MISSING_VISION_BLOCK) + len(_tail) > _headroom:
            _tail = ""
        parts.insert(0, MISSING_VISION_BLOCK + _tail)
    if not parts:
        return ""
    return boa.clip(header + "\n\n".join(parts) + "\n", max_chars, 0)


# T51 (§14.6): sandboxed read-only file-inspection tools for Studio chat.
MAX_CHAT_READ_ROUNDS = 3
READ_SLICE_CLIP = (4500, 1500)
READ_RESULT_CLIP = 9000
GREP_LINE_CLIP = 200
GREP_MAX_FILE_BYTES = 1024 * 1024

_READ_REQUEST_RE = re.compile(r"<read_request>(.*?)</read_request>", re.DOTALL)


def read_workspace_slice(target_dir, rel_path, start_line=1, end_line=200):
    """Read one line range strictly inside target_dir (T51, §14.6).

    1-based inclusive range; UTF-8 with errors="replace"; sandbox policy
    enforced by write_guard.safe_workspace_read_path; the slice is clipped
    via boa.clip so even large files stay compact. Raises WriteGuardError
    on any policy refusal or missing file, ValueError on a malformed range.
    """
    try:
        start = int(start_line)
        end = int(end_line)
    except (TypeError, ValueError):
        raise ValueError("start_line/end_line must be integers")
    if start < 1 or end < start:
        raise ValueError("line range must satisfy 1 <= start <= end")
    path = write_guard.safe_workspace_read_path(target_dir, rel_path)
    try:
        data = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise write_guard.WriteGuardError(
            "cannot read %s: %s" % (rel_path, exc))
    lines = data.splitlines()
    return boa.clip("\n".join(lines[start - 1:end]),
                    READ_SLICE_CLIP[0], READ_SLICE_CLIP[1])


def search_workspace_text(target_dir, pattern, max_hits=20):
    """Literal case-sensitive substring search strictly inside target_dir
    (T51, §14.6).

    Walks with followlinks=False, prunes dot-directories (.git, .venv,
    ...), skips secret-named files, symlinked files, null-byte binaries,
    and files above GREP_MAX_FILE_BYTES; hit lines are truncated to
    GREP_LINE_CLIP. Returns "relpath:lineno: line" strings, at most
    max_hits. Raises WriteGuardError for a non-directory target or an
    empty pattern.
    """
    root = Path(str(target_dir or "").strip())
    if not root.is_dir():
        raise write_guard.WriteGuardError("target is not an existing directory")
    pattern = str(pattern or "")
    if not pattern.strip():
        raise write_guard.WriteGuardError("empty search pattern")
    try:
        max_hits = max(1, int(max_hits))
    except (TypeError, ValueError):
        max_hits = 20
    hits = []
    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if len(hits) >= max_hits:
                return hits
            if write_guard.is_sensitive_read_name(name):
                continue
            path = Path(dirpath) / name
            try:
                if path.is_symlink():
                    continue
                if path.stat().st_size > GREP_MAX_FILE_BYTES:
                    continue
                with open(str(path), "rb") as fh:
                    chunk = fh.read(GREP_MAX_FILE_BYTES + 1)
                if b"\x00" in chunk[:4096]:
                    continue
                text = chunk.decode("utf-8", errors="replace")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if pattern in line:
                    clipped = boa.clip(line.strip(), GREP_LINE_CLIP, 0)
                    hits.append("%s:%d: %s"
                                % (path.relative_to(root), lineno, clipped))
                    if len(hits) >= max_hits:
                        break
    return hits


def extract_read_request(text):
    """Parse the first <read_request> JSON block (T51, §14.6).

    Total function: absent, malformed, or tool-less blocks return None;
    never raises. Returns {"files": [...], "grep": str} when concrete.
    """
    if not isinstance(text, str):
        return None
    match = _READ_REQUEST_RE.search(text)
    if not match:
        return None
    try:
        data = json.loads(match.group(1).strip())
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    files = data.get("files")
    grep = data.get("grep")
    raw_files = ([f for f in files if isinstance(f, str)]
                 if isinstance(files, list) else [])
    clean_grep = grep.strip() if isinstance(grep, str) and grep.strip() else ""
    if not any(f.strip() for f in raw_files) and not clean_grep:
        return None
    return {"files": raw_files, "grep": clean_grep}


def format_read_result_block(request, target_dir):
    """Execute a parsed read request read-only against target_dir and
    format the bounded <workspace_read_result> block (T51, §14.6).

    Total function: per-item failures become inline notes the model can
    correct against; the whole block is clipped via boa.clip.
    """
    parts = []
    for entry in (request or {}).get("files") or []:
        entry = entry.strip()
        rel, sep, span = entry.partition(":")
        rel = rel.strip()
        if not rel:
            parts.append("could not read %r: empty path" % entry)
            continue
        start, end = 1, 200
        if sep:
            bits = span.strip().split("-")
            try:
                start = int(bits[0].strip())
                end = int(bits[1].strip()) if len(bits) > 1 else start
            except (ValueError, IndexError):
                parts.append("could not read %r: bad line range" % entry)
                continue
        try:
            text = read_workspace_slice(target_dir, rel, start, end)
            parts.append('<file path="%s" lines="%d-%d">\n%s\n</file>'
                         % (rel, start, end, text))
        except Exception as exc:
            parts.append("could not read %r: %s" % (rel, exc))
    pattern = ((request or {}).get("grep") or "").strip()
    if pattern:
        try:
            found = search_workspace_text(target_dir, pattern)
            if found:
                parts.append("<grep pattern=\"%s\">\n%s\n</grep>"
                             % (pattern, "\n".join(found)))
            else:
                parts.append("grep found no matches for %r" % pattern)
        except Exception as exc:
            parts.append("grep failed: %s" % exc)
    body = "\n\n".join(parts) if parts else "no readable content"
    return boa.clip("<workspace_read_result>\n" + body
                    + "\n</workspace_read_result>\n"
                    + "Continue with your final answer grounded in these "
                      "excerpts.", READ_RESULT_CLIP, 0)


def file_tools_prompt_block():
    """Bounded read-only file-inspection protocol block for Studio chat
    (T51, §14.6). Deterministic constant text; the caller appends it only
    when the chat target is an existing directory.
    """
    return (
        "<file_inspection_tools>\n"
        "The user pointed this chat at an existing project folder you can "
        "inspect read-only. Instead of saying you lack file access, request "
        "exact content by emitting a single line:\n"
        '<read_request>{"files": ["path/to/file.py:10-40"], '
        '"grep": "symbol"}</read_request>\n'
        "The files list takes relative paths with optional 1-based line "
        "ranges (default 1-200); grep takes a literal search string. "
        "To list a folder, emit <list_dir path=\"prompts\"/> "
        "(empty = root; 100 entries max, dirs first). "
        "Results come back clipped and sandboxed inside the project "
        "folder; secrets, .git internals, and other protected files are "
        "refused. You get up to 3 inspection rounds per turn, then must "
        "give your final answer. Never emit this block in a user-facing "
        "answer - only when you still need file content.\n"
        "</file_inspection_tools>"
    )


def strip_read_request(text):
    """Remove <read_request> blocks and <list_dir> tags from a reply
    (T51/T82).

    Plain text passes through byte-identical (no whitespace changes);
    tagged replies are cleaned and stripped. Never raises.
    """
    if not isinstance(text, str):
        return text
    if "<read_request>" not in text and "<list_dir" not in text:
        return text  # byte-identical passthrough for untagged replies
    cleaned = _READ_REQUEST_RE.sub("", text)
    cleaned = _LIST_DIR_ANY_RE.sub("", cleaned)
    return cleaned.strip()


# T82 (§32): workspace directory enumeration - the <list_dir> protocol
# sibling of the T51 read tools. Single-level, sandbox-contained and
# bounded: noisy internals are pruned, user folders stay visible, and
# every refusal becomes a note string instead of an exception.
LIST_DIR_SKIP_NAMES = frozenset({".git", ".venv", "venv", "node_modules",
                                 "__pycache__", ".worktrees",
                                 ".harness_backups"})
LIST_DIR_DEFAULT_ENTRIES = 100

_LIST_DIR_TAG_RE = re.compile(r"<list_dir\s+path\s*=\s*\"([^\"]*)\"\s*/?>",
                              re.IGNORECASE)
_LIST_DIR_ANY_RE = re.compile(
    r"</?list_dir(?:\s+path\s*=\s*\"[^\"]*\")?\s*/?>", re.IGNORECASE)


def list_project_dir(target_dir, rel_path=".",
                     max_entries=LIST_DIR_DEFAULT_ENTRIES):
    """Single-level directory listing strictly inside target_dir (T82, §32).

    Total function: every refusal, failure and bad input becomes a short
    note string; it never raises. Containment and the protected-name
    policy come from write_guard.safe_workspace_read_path (traversal,
    absolute paths, symlink escapes, .git/.venv internals, secret-named
    files). LIST_DIR_SKIP_NAMES are pruned and secret-named entries stay
    hidden; directories render as ``name/`` and files as ``name (N
    bytes)``; directories sort first, then files, case-insensitive
    alphabetical; at most max_entries entries are shown with a
    truncation note. An empty rel_path lists the project root.
    """
    rel = str(rel_path or "").strip() or "."
    if not str(target_dir or "").strip():
        return "could not list %r: missing target directory" % (rel,)
    if rel == ".":
        # The T51 validator refuses an empty relative path ("."), so the
        # project root is resolved directly; containment is trivial at
        # the root itself and every subpath goes through the validator.
        resolved = Path(str(target_dir).strip()).resolve()
    else:
        try:
            resolved = write_guard.safe_workspace_read_path(target_dir, rel)
        except Exception as exc:
            return "could not list %r: %s" % (rel, exc)
    if not resolved.is_dir():
        return "could not list %r: not a directory" % (rel,)
    try:
        max_entries = max(1, int(max_entries))
    except (TypeError, ValueError):
        max_entries = LIST_DIR_DEFAULT_ENTRIES
    dirs, files = [], []
    try:
        with os.scandir(str(resolved)) as scan:
            for entry in scan:
                name = entry.name
                if name in LIST_DIR_SKIP_NAMES:
                    continue
                if write_guard.is_sensitive_read_name(name):
                    continue
                if entry.is_dir():
                    dirs.append(name)
                else:
                    try:
                        size = entry.stat().st_size
                    except OSError:
                        size = None
                    files.append((name, size))
    except OSError as exc:
        return "could not list %r: %s" % (rel, exc)
    if not dirs and not files:
        return "(empty directory)"
    dirs.sort(key=str.lower)
    files.sort(key=lambda pair: str(pair[0]).lower())
    entries = ["%s/" % name for name in dirs]
    for name, size in files:
        entries.append("%s (%s bytes)" % (name, size) if size is not None
                       else "%s (size unknown)" % (name,))
    shown = entries[:max_entries]
    if len(entries) > max_entries:
        shown.append("+ %d more entries (capped at %d)"
                     % (len(entries) - max_entries, max_entries))
    return "\n".join(shown)


def extract_list_dir_request(text):
    """Parse the first <list_dir path="..."/> tag (T82, §32).

    Total function: absent, malformed or attribute-less tags return
    None; never raises. An empty or whitespace path attribute means the
    project root ("."); the path is returned stripped.
    """
    if not isinstance(text, str):
        return None
    match = _LIST_DIR_TAG_RE.search(text)
    if not match:
        return None
    return match.group(1).strip() or "."


def format_list_dir_result_block(rel_path, target_dir):
    """Execute one <list_dir> request read-only and format the bounded
    <workspace_read_result> block (T82, §32).

    Total function: list_project_dir refusals become inline notes the
    model can correct against; the whole block is clipped via boa.clip.
    """
    body = list_project_dir(target_dir, rel_path)
    path_attr = str(rel_path).replace('"', "'")
    return boa.clip("<workspace_read_result>\n<dir path=\"%s\">\n%s\n</dir>\n"
                    "</workspace_read_result>\n"
                    "Continue with your final answer grounded in these "
                    "excerpts." % (path_attr, body),
                    READ_RESULT_CLIP, 0)


# T85 (§35): the batch prompts/ folder builder. scan_prompts_folder turns a
# user-chosen prompts/ folder into dependency-ordered batch prompt records
# for the Studio; the universal engineering defaults (Two-Step TDD,
# sequential depends_on chaining, 100% trace coverage, zero skips) ride the
# ARCHITECT_SYSTEM_PROMPT block above and the build_tasks_prompt rules.
PROMPT_SUBDIR_DEFAULT = "prompts"
PROMPT_FILE_SUFFIXES = (".txt", ".md")
PROMPT_READ_CLIP = 200000
PROMPT_SUMMARY_CLIP = 200
PROMPT_TITLE_CLIP = 120
_PROMPT_ARTIFACT_RE = re.compile(
    r"\b([\w][\w\-]*\.(?:py|json|md|txt|ya?ml|css|js|html|toml|ini|cfg))\b",
    re.IGNORECASE)
_PROMPT_OWNERSHIP_RE = re.compile(
    r"\b(add|adds|create|creates|define|defines|introduce|introduces|"
    r"extend|extends|implement|implements|configure|configures|build|"
    r"builds|scaffold|write|writes|new|update|updates)\b", re.IGNORECASE)
_PROMPT_STOP_RE = re.compile(r"^\s*(?:[-*>]\s+)?(STOP|WAIT)\b", re.IGNORECASE)
_PROMPT_APPROVAL_RE = re.compile(r"\bapprov|\bwait for\b", re.IGNORECASE)
_PROMPT_LAYER_KEYWORDS = {
    "config": ("config", "configuration"),
    "schema": ("schema", "database", "sql", "model", "models"),
    "i18n": ("i18n", "locale", "translation", "localization"),
    "helpers": ("helper", "helpers", "util", "utils"),
}


def _strip_prompt_directives(text):
    """Drop legacy STOP/wait-for-approval directive lines (T85)."""
    kept = [ln for ln in text.splitlines()
            if not (_PROMPT_STOP_RE.match(ln)
                    and _PROMPT_APPROVAL_RE.search(ln))]
    return "\n".join(kept)


def _prompt_title(text, fallback):
    """First heading or first non-empty line, clipped; else the fallback."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading[:PROMPT_TITLE_CLIP]
        elif stripped:
            return stripped[:PROMPT_TITLE_CLIP]
    return fallback


def _prompt_line_facts(line):
    """(artifacts, layers, owns) for one cleaned prompt line (T85)."""
    artifacts = {m.group(1).lower()
                 for m in _PROMPT_ARTIFACT_RE.finditer(line)}
    lowered = line.lower()
    layers = {name for name, keywords in _PROMPT_LAYER_KEYWORDS.items()
              if any(kw in lowered for kw in keywords)}
    return artifacts, layers, bool(_PROMPT_OWNERSHIP_RE.search(line))


def _prompt_order(files, deps_map):
    """Stable topological order; alphabetical tie-break; cycles escape
    alphabetically (total, never hangs)."""
    remaining = list(files)
    order = []
    placed = set()
    while remaining:
        ready = sorted(f for f in remaining
                       if all(d in placed for d in deps_map.get(f, ())))
        if not ready:
            ready = [sorted(remaining)[0]]
        pick = ready[0]
        order.append(pick)
        placed.add(pick)
        remaining.remove(pick)
    return order

def scan_prompts_folder(target_dir, subdir=PROMPT_SUBDIR_DEFAULT):
    """Dependency-ordered batch prompt records from a prompts/ folder (T85).

    Total function: every refusal, failure and bad input becomes an empty
    list; it never raises. Only top-level .txt/.md files are read
    (LIST_DIR_SKIP_NAMES, hidden and secret-named entries pruned; every
    file is containment-checked through write_guard.safe_workspace_read_path
    so symlink escapes are skipped). Legacy STOP/wait-for-approval
    directive lines are stripped; titles come from the first heading or
    first non-empty line, summaries are whitespace-collapsed and clipped.
    Dependencies: a prompt depends on every sibling that owns an artifact
    it mentions but does not own itself, or a shared layer (config /
    schema / i18n / helpers keywords) it mentions without owning. Ordering
    is a stable topological sort with alphabetical tie-break; cycles
    escape alphabetically.
    """
    try:
        if not str(target_dir or "").strip():
            return []
        rel = str(subdir or "").strip() or PROMPT_SUBDIR_DEFAULT
        root = write_guard.safe_workspace_read_path(target_dir, rel)
        if not root.is_dir():
            return []
        entries = []
        with os.scandir(str(root)) as scan:
            for entry in scan:
                if entry.is_dir():
                    continue
                name = entry.name
                if name in LIST_DIR_SKIP_NAMES or name.startswith("."):
                    continue
                if write_guard.is_sensitive_read_name(name):
                    continue
                if name.lower().endswith(PROMPT_FILE_SUFFIXES):
                    entries.append(name)
        entries.sort(key=str.lower)
        records = {}
        facts = {}
        for name in entries:
            try:
                resolved = write_guard.safe_workspace_read_path(
                    str(target_dir), "%s/%s" % (rel, name))
                with open(str(resolved), "r", encoding="utf-8",
                          errors="replace") as fh:
                    text = fh.read(PROMPT_READ_CLIP)
            except Exception:
                continue
            cleaned = _strip_prompt_directives(text)
            records[name] = {
                "file": name,
                "title": _prompt_title(cleaned, name.rsplit(".", 1)[0]),
                "summary": " ".join(cleaned.split())[:PROMPT_SUMMARY_CLIP],
                "depends_on": [],
            }
            facts[name] = [_prompt_line_facts(ln)
                           for ln in cleaned.splitlines() if ln.strip()]
        owns_art = {n: {a for arts, _lys, own in lfs if own for a in arts}
                    for n, lfs in facts.items()}
        owns_lyr = {n: {ly for _arts, lys, own in lfs if own for ly in lys}
                    for n, lfs in facts.items()}
        men_art = {n: {a for arts, _lys, _o in lfs for a in arts}
                   for n, lfs in facts.items()}
        men_lyr = {n: {ly for _arts, lys, _o in lfs for ly in lys}
                   for n, lfs in facts.items()}
        deps_map = {}
        for name in records:
            art_want = men_art[name] - owns_art[name]
            layer_want = men_lyr[name] - owns_lyr[name]
            deps = set()
            for other in records:
                if other == name:
                    continue
                if owns_art[other] & art_want:
                    deps.add(other)
                if layer_want & owns_lyr[other]:
                    deps.add(other)
            deps_map[name] = sorted(deps)
        for name in records:
            records[name]["depends_on"] = deps_map[name]
        order = _prompt_order(list(records), deps_map)
        return [records[name] for name in order]
    except Exception:
        return []


# T52 (§14.7): upstream-friendly fork etiquette - local-only blueprint
# isolation plus opt-in local publishing. beard-harness itself is never
# altered (self-target sentinel gate) and a fork's .gitignore is never
# touched: .git/info/exclude is local-only, and publishing is an
# explicit human opt-in that commits locally - it never pushes. T53
# (§14.8) adds the git-ignored VISION.md north-star to the hidden set.
BLUEPRINT_FILES = ("ARCHITECTURE.md", "tasks.json", "LESSONS.md",
                   "VISION.md")
# T78 (§28): the persistent Studio transcript archive. Deliberately NOT a
# blueprint file - publish-commit stays blueprint-only - but the fork
# .git/info/exclude writer below adds it so forks never track it.
CHAT_HISTORY_FILE = ".harness_chat_history.json"
CHAT_HISTORY_MAX_TURNS = 200
PUBLISH_COMMIT_MESSAGE = "docs: publish validated beard-harness blueprints"
_UPSTREAM_REMOTE_RE = re.compile(r'\[remote\s+"upstream"\]')


def _has_upstream_remote(target_dir):
    """True when the target's .git/config declares an upstream remote."""
    try:
        text = (Path(str(target_dir)) / ".git" / "config").read_text(
            encoding="utf-8", errors="replace")
    except (OSError, TypeError, ValueError):
        return False
    return bool(_UPSTREAM_REMOTE_RE.search(text))


def _resolve_gitdir(target_dir):
    """The repo's git directory: ``.git`` as a directory, or the target
    of a ``.git`` gitdir: file (linked worktrees). None when the target
    has no repo layout at all."""
    root = Path(str(target_dir or "").strip())
    dot_git = root / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():
        text = ""
        try:
            text = dot_git.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
        for line in text.splitlines():
            if line.startswith("gitdir:"):
                gitdir = Path(line[len("gitdir:"):].strip())
                if not gitdir.is_absolute():
                    gitdir = root / gitdir
                return gitdir
    return None


def configure_local_blueprint_exclude(target_dir, enabled=True,
                                      keep_blueprints_local=False):
    """Idempotently hide harness blueprints from git status/diffs in
    EXTERNAL (forked) targets via .git/info/exclude (T52, §14.7).

    beard-harness itself is never altered (self-target sentinel gate)
    and .gitignore is never modified - the exclude file is local-only,
    so upstream PR diffs stay clean source while the agentic coders
    keep reading and updating the blueprints on disk. Activation: an
    [remote "upstream"] in .git/config, or keep_blueprints_local=True.
    Status-dict no-ops (never raises) for self-targets, disabled
    calls, non-fork repos, and non-repo targets.
    """
    root = Path(str(target_dir or "").strip())
    if detect_harness_self_target(root):
        return {"ok": True, "configured": False, "reason": "self-target"}
    if not enabled:
        return {"ok": True, "configured": False, "reason": "disabled"}
    if not (keep_blueprints_local or _has_upstream_remote(root)):
        return {"ok": True, "configured": False, "reason": "not-a-fork"}
    gitdir = _resolve_gitdir(root)
    if gitdir is None:
        return {"ok": True, "configured": False, "reason": "no-git"}
    exclude = gitdir / "info" / "exclude"
    try:
        existing = exclude.read_text(encoding="utf-8", errors="replace") \
            if exclude.is_file() else ""
        (gitdir / "info").mkdir(parents=True, exist_ok=True)
        present = {ln.strip() for ln in existing.splitlines()}
        added = [name for name in BLUEPRINT_FILES + (CHAT_HISTORY_FILE,)
                 if name not in present]
        if added:
            chunk = existing
            if chunk and not chunk.endswith("\n"):
                chunk += "\n"
            atomic_write_text(exclude, chunk + "\n".join(added) + "\n")
        return {"ok": True, "configured": True, "added": added,
                "exclude": str(exclude)}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}


def _exclude_venv_in_worktree(dest_dir):
    """Idempotently append '.venv' to the worktree's resolved gitdir
    info/exclude (T56, §14.10) - local-only, .gitignore is never touched.
    OSError propagates to the caller's best-effort guard."""
    gitdir = _resolve_gitdir(dest_dir)
    if gitdir is None:
        return False
    exclude = gitdir / "info" / "exclude"
    existing = exclude.read_text(encoding="utf-8", errors="replace") \
        if exclude.is_file() else ""
    present = {ln.strip() for ln in existing.splitlines()}
    if ".venv" in present:
        return True
    (gitdir / "info").mkdir(parents=True, exist_ok=True)
    chunk = existing if existing.endswith("\n") or not existing \
        else existing + "\n"
    atomic_write_text(exclude, chunk + ".venv\n")
    return True


def link_venv_into_worktree(source_dir, dest_dir):
    """Best-effort .venv symlink from the source checkout into a fresh
    worktree (T56, §14.10): worktree pytest runs must never die with
    rc=127 just because the venv only exists in the source checkout.

    Gates on the source's .venv/bin/python BEFORE touching dest; replaces
    dangling symlinks; never clobbers a real .venv directory; '.venv' is
    appended idempotently to the worktree's local .git/info/exclude.
    Returns True on success, False on any failure - never raises.
    """
    source_venv = Path(str(source_dir or "")) / ".venv"
    if not (source_venv / "bin" / "python").exists():
        return False
    dest = Path(str(dest_dir or ""))
    link = dest / ".venv"
    try:
        if link.is_symlink():
            if link.resolve() == source_venv.resolve():
                _exclude_venv_in_worktree(dest)
                return True
            link.unlink()
        elif link.exists():
            return True  # a real .venv - never clobber
        link.symlink_to(source_venv.resolve())
        _exclude_venv_in_worktree(dest)
    except OSError:
        return False
    return True


def publish_blueprints_to_branch(target_dir, run_cmd=None):
    """Force-stage the existing blueprints and commit them LOCALLY on
    the active branch (T52, §14.7) - the explicit opt-in counterpart
    to configure_local_blueprint_exclude. write_guard.check_repo_hygiene
    runs before staging; any finding raises WriteGuardError (route:
    423). NO-PUSH INVARIANT: only git add/status/commit ever run here -
    never push, never remotes; the human worktree-to-main merge gate
    stays intact. Returns commit_workflow_branch-style dicts; never
    raises for git failures.
    """
    run = run_cmd or default_run_cmd
    target = os.path.expanduser(str(target_dir).strip())
    if not target or not os.path.isdir(target):
        return {"ok": False,
                "error": "target_dir is not an existing directory"}
    findings = write_guard.check_repo_hygiene(target)
    if findings:
        raise write_guard.WriteGuardError(
            "repo hygiene scan found %d violation(s); publish refused - "
            "first finding: %s" % (len(findings), findings[0]))
    existing = [name for name in BLUEPRINT_FILES
                if (Path(target) / name).is_file()]
    if not existing:
        return {"ok": True, "committed": False,
                "reason": "no blueprint files present"}
    try:
        rc, out = run(["git", "add", "-f", "--"] + existing,
                      cwd=target, timeout=180)
        if rc != 0:
            return {"ok": False, "error": out.strip() or "git add -f failed"}
        rc, out = run(["git", "status", "--porcelain", "--"] + existing,
                      cwd=target, timeout=180)
        if rc != 0:
            return {"ok": False, "error": out.strip() or "git status failed"}
        if not out.strip():
            return {"ok": True, "committed": False,
                    "reason": "blueprints already committed",
                    "files": existing}
        rc, out = run(["git", "commit", "-m", PUBLISH_COMMIT_MESSAGE],
                      cwd=target, timeout=180)
        if rc != 0:
            return {"ok": False, "error": out.strip() or "git commit failed"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "committed": True, "files": existing,
            "message": PUBLISH_COMMIT_MESSAGE}


APPROVED_PLAN_FILE = ".harness_approved_plan.md"

_DISTILL_NOISE_RES = (
    re.compile(r"^(thanks|thank you|got it|sounds good|cool|great|nice|"
               r"ok|okay|sure|perfect|all right|alright)\W*$", re.IGNORECASE),
    re.compile(r"\b(would you like|do you want|shall we|let me know|"
               r"feel free|happy to)\b", re.IGNORECASE),
    # T57 (§14.12): file-inspection protocol chatter is scaffolding, not
    # content - even when the line quotes a path or a count. T82 (§32)
    # adds the <list_dir> enumeration artifacts to the same rule.
    re.compile(r"<read_request>|</read_request>|read_workspace_slice|"
               r"search_workspace_text|<file_inspection_tools>|"
               r"</file_inspection_tools>|<list_dir|list_project_dir",
               re.IGNORECASE),
)

_DISTILL_KEEP_RES = (
    re.compile(r"^\s*([-*]|\d+[.)])\s+"),
    re.compile(r"\b[\w.-]+\.(py|md|json|ya?ml|txt|js|html|css|toml|ini)\b"),
    re.compile(r"\b(def|class)\s+\w+|->"),
    re.compile(r"\b(must|should|never|always|only|avoid|required|require)\b",
               re.IGNORECASE),
    re.compile(r"\b\d+(\.\d+)*\b"),
    re.compile(r"`[^`]+`"),
)

# T57 (§14.12): Requirements compaction caps - a long Studio session's
# reconnaissance chatter must never bloat the Stage-1 handoff.
_DISTILL_MAX_REQ_LINES = 40
_DISTILL_MAX_REQ_LINE_CHARS = 400


def _distill_noise(line):
    """True when ``line`` is conversational scaffolding with no content."""
    stripped = line.strip()
    if not stripped:
        return True
    if CONSENSUS_OPENING in stripped or CONSENSUS_CLOSING in stripped:
        return True
    return any(rx.search(stripped) for rx in _DISTILL_NOISE_RES)


def _distill_turns(messages):
    """Normalize the accepted shapes into ``[(role, content), ...]``.

    Accepts ``{role, content}`` dicts, plain strings, or a ``role: content``
    transcript string; unparseable entries are skipped, never raised on.
    """
    turns = []
    if isinstance(messages, str):
        messages = messages.split("\n")
    if not isinstance(messages, (list, tuple)):
        return turns
    for item in messages:
        if isinstance(item, dict):
            role = item.get("role")
            content = item.get("content")
            if isinstance(role, str) and isinstance(content, str):
                turns.append((role, content))
        elif isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            role, sep, rest = text.partition(": ")
            if sep and role in ("user", "assistant", "system"):
                turns.append((role, rest))
            else:
                turns.append(("user", text))
    return turns


def distill_approved_plan(messages):
    """Distill a Studio conversation into a clean structured build spec (T50).

    Deterministic, stdlib-only line filter: greetings, acknowledgements,
    meta questions, and the CONSENSUS framing lines are stripped; bullets,
    file paths, signatures, constraints, and versions survive; a consensus
    block between CONSENSUS_OPENING and CONSENSUS_CLOSING is kept verbatim
    under ``## Agreed Specification``. Requirements are compacted (over-long
    lines dropped, the section capped at _DISTILL_MAX_REQ_LINES) so a long
    session's chatter never bloats the handoff. Returns ``''`` when nothing
    concrete remains so callers can fall back to the raw transcript.
    """
    turns = _distill_turns(messages)
    if not turns:
        return ""
    flat = []
    for role, content in turns:
        for line in content.split("\n"):
            flat.append((role, line))
    spec_lines, consumed = [], set()
    start = end = None
    for i, (_role, line) in enumerate(flat):
        if start is None and CONSENSUS_OPENING in line:
            start = i + 1
        elif start is not None and CONSENSUS_CLOSING in line:
            end = i
            break
    if start is not None and end is not None and end > start:
        spec_lines = [line for _r, line in flat[start:end]]
        consumed = set(range(start, end))
    goal = ""
    for role, line in flat:
        if role == "user" and line.strip() and not _distill_noise(line):
            goal = line.strip()
            break
    reqs, seen = [], set()
    for i, (_role, line) in enumerate(flat):
        if i in consumed:
            continue
        stripped = line.strip()
        if not stripped or _distill_noise(stripped) or stripped == goal:
            continue
        if not any(rx.search(stripped) for rx in _DISTILL_KEEP_RES):
            continue
        if stripped in seen:
            continue
        seen.add(stripped)
        reqs.append(stripped)
    reqs = [r for r in reqs if len(r) <= _DISTILL_MAX_REQ_LINE_CHARS]
    reqs = reqs[:_DISTILL_MAX_REQ_LINES]
    sections = []
    if goal:
        sections.append("## Goal\n" + goal)
    if reqs:
        sections.append("## Requirements\n" + "\n".join(reqs))
    if spec_lines:
        sections.append("## Agreed Specification\n" + "\n".join(spec_lines))
    if not sections:
        return ""
    return "# Approved Plan (distilled)\n\n" + "\n\n".join(sections) + "\n"


_SANITIZE_GENERIC_NAME = "user"


def _sanitize_machine_line(line):
    """One line of sanitize_machine_facts (write_guard patterns reused)."""
    for rx in (write_guard.HYGIENE_HOME_RE, write_guard.HYGIENE_USERS_RE,
               write_guard.HYGIENE_WINDOWS_RE):
        line = rx.sub(lambda m: m.group(0).replace(
            m.group(1), _SANITIZE_GENERIC_NAME), line)
    for rx in write_guard.HYGIENE_SECRET_RES:
        line = rx.sub(lambda m: write_guard.mask_secret(m.group(0)), line)
    return line


def sanitize_machine_facts(text):
    """T65 (§14.18): strip raw machine-fact literals from generated docs.

    Deterministic, stdlib-only line filter over the write_guard hygiene
    patterns: home, Users and Windows path names collapse to the generic
    ``user`` token (write_guard treats it as generic, so sanitized
    output re-scans clean) and secret tokens are masked via
    write_guard.mask_secret. Never raises; non-str input degrades to ''.
    """
    if not isinstance(text, str) or not text:
        return text if isinstance(text, str) else ""
    return "\n".join(_sanitize_machine_line(ln) for ln in text.split("\n"))


# ---------------------------------------------------------------------------
# T74 (§24): Adaptive USER_PROFILE.md communication memory, household
# profile switcher & autonomous ecosystem/stack resolution.
# ---------------------------------------------------------------------------

USER_PROFILE_FILE = "USER_PROFILE.md"
USER_PROFILE_PROFILES = ("default", "family", "guest")
USER_PROFILE_MAX_LINES = 40
TECHNICAL_COMFORT_LEVELS = ("non-technical", "guided-builder",
                            "technical-architect")
USER_PROFILE_DEFAULT_COMFORT = "non-technical"
USER_PROFILE_SECTIONS = (
    "## Technical Comfort Level",
    "## Communication & Pacing Preferences",
    "## What Works Well",
    "## Confusion & Friction Triggers",
)
USER_PROFILE_SCAFFOLD = (
    "# USER_PROFILE\n"
    "\n"
    "## Technical Comfort Level\n" + USER_PROFILE_DEFAULT_COMFORT + "\n"
    "\n"
    "## Communication & Pacing Preferences\n"
    "- (nothing observed yet)\n"
    "\n"
    "## What Works Well\n"
    "- (nothing observed yet)\n"
    "\n"
    "## Confusion & Friction Triggers\n"
    "- (nothing observed yet)\n"
)
_PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,19}$")
_USER_PROFILE_CLIP = 2000
_PROFILE_PLACEHOLDER = "- (nothing observed yet)"

_PROFILE_CONFUSION_CUES = (
    "huh?", "break this down", "i'm lost", "im lost", "too technical",
    "don't understand", "do not understand", "what does that mean",
    "over my head", "no idea what",
)
_PROFILE_CLARITY_CUES = (
    "perfect", "exactly", "that's it", "thats it", "makes sense",
    "very clear", "crystal clear", "love it",
)
_UNCERTAIN_MARKERS = ("?", "hmm", "not sure", "unclear", "maybe",
                      "i think", "sorry", "wait")
_DENSE_TECH_TOKENS = ("json", "api", "config", "module", "schema",
                      "sqlite", "server", "endpoint", "function",
                      "pytest", "python", "database", "class",
                      "regex", "cli")

ECOSYSTEM_SPECS = (
    ("foundry-vtt", ("foundry", "vtt")),
    ("browser-game", ("mahjong", "board game", "browser game",
                      "solitaire", "tile matching")),
    ("stream-tools", ("obs", "vod", "clipper", "twitch")),
    ("discord-bot", ("discord",)),
)
ECOSYSTEM_STACKS = {
    "foundry-vtt": {
        "runtime": "client-side ES modules (no build step)",
        "manifest": "module.json",
        "settings": "game.settings",
        "backend": "none (zero backend server)",
    },
    "browser-game": {
        "runtime": "zero-build HTML5 Canvas/CSS/ES modules",
        "persistence": "localStorage",
        "theme": "60-30-10 color tokens",
    },
    "stream-tools": {
        "runtime": "local Python CLI + FFmpeg",
        "persistence": "atomic JSON state files",
        "workers": "bounded worker pool",
    },
    "discord-bot": {
        "runtime": "discord.py",
        "persistence": "SQLite",
    },
}
_ECOSYSTEM_CUE_RES = tuple(
    (name, tuple(
        (cue, re.compile(r"\b" + re.escape(cue).replace(" ", r"[\s_-]+")
                         + r"\b", re.IGNORECASE))
        for cue in cues))
    for name, cues in ECOSYSTEM_SPECS)


def normalize_profile_name(profile_name):
    """T74 (§24): the canonical household profile name, or None.

    Lowercased, trimmed and restricted to ``[a-z0-9_-]`` (max 20
    chars) so a profile selector can never escape the project root.
    Never raises.
    """
    if not isinstance(profile_name, str):
        return None
    text = profile_name.strip().lower()
    return text if _PROFILE_NAME_RE.match(text) else None


def user_profile_path(root, profile_name="default"):
    """Filesystem path of a household profile document (T74, §24).

    The default profile is ``USER_PROFILE.md``; every other household
    profile lives in ``USER_PROFILE_<name>.md``. Invalid names fall
    back to the default profile file.
    """
    name = normalize_profile_name(profile_name) or "default"
    filename = (USER_PROFILE_FILE if name == "default"
                else "USER_PROFILE_" + name + ".md")
    return Path(str(root or "")) / filename


def _profile_root_text(root):
    """T74 (§24): the trimmed root string for profile IO; '' for
    unusable roots (never raises)."""
    if isinstance(root, (str, Path)):
        return str(root).strip()
    return ""


def load_user_profile(root, profile_name="default"):
    """T74 (§24): the household communication profile as markdown.

    A missing/unreadable document degrades to the deterministic
    scaffold; every read is sanitized through sanitize_machine_facts
    so a raw machine fact can never ride a prompt. Never raises.
    """
    try:
        root_text = _profile_root_text(root)
        if not root_text:
            return USER_PROFILE_SCAFFOLD
        root_path = Path(root_text)
        if not root_path.is_dir():
            return USER_PROFILE_SCAFFOLD
        profile_file = user_profile_path(root_path, profile_name)
        if not profile_file.is_file():
            return USER_PROFILE_SCAFFOLD
        return sanitize_machine_facts(
            profile_file.read_text(encoding="utf-8"))
    except Exception:
        return USER_PROFILE_SCAFFOLD


def _cap_profile_lines(text, max_lines=USER_PROFILE_MAX_LINES):
    """T74 (§24): hard line cap - the oldest '- ' bullet lines are
    dropped first, then a hard truncation; headings survive whenever
    the document still has bullets to give."""
    lines = text.split("\n")
    if len(lines) <= max_lines:
        return text
    while lines and lines[-1] == "":
        lines.pop()
    while len(lines) > max_lines:
        drop = next((i for i, ln in enumerate(lines)
                     if ln.startswith("- ")), None)
        if drop is None:
            lines = lines[:max_lines]
            break
        lines.pop(drop)
    return "\n".join(lines)


def save_user_profile(root, content, profile_name="default"):
    """T74 (§24): atomically persist a household communication profile.

    The content is sanitized (sanitize_machine_facts), capped at
    USER_PROFILE_MAX_LINES and normalized to a trailing newline before
    atomic_write_text. Returns False - never raises - on an invalid
    profile name, non-string content or any I/O failure.
    """
    name = normalize_profile_name(profile_name)
    if name is None or not isinstance(content, str):
        return False
    try:
        root_text = _profile_root_text(root)
        if not root_text:
            return False
        root_path = Path(root_text)
        if not root_path.is_dir():
            return False
        body = _cap_profile_lines(sanitize_machine_facts(content))
        if not body.endswith("\n"):
            body += "\n"
        atomic_write_text(user_profile_path(root_path, name), body)
        return True
    except Exception:
        return False


def _dense_technical(text):
    """T74 (§24): True when ``text`` is a long, jargon-heavy turn."""
    if not isinstance(text, str) or len(text) < 200:
        return False
    low = text.lower()
    return any(token in low for token in _DENSE_TECH_TOKENS)


def _terse_uncertain(text):
    """T74 (§24): a short, hesitant user reply."""
    stripped = text.strip()
    if not stripped or len(stripped) > 24:
        return False
    low = stripped.lower()
    return any(marker in low for marker in _UNCERTAIN_MARKERS)


def _profile_signal(user_message, prev_assistant_message):
    """T74 (§24): (snippet, kind) for the dominant turn signal, or None.

    Confusion cues win; a terse uncertain reply only counts as friction
    after a dense technical assistant turn; clarity engagement is the
    fallback. Pure; never raises.
    """
    if not isinstance(user_message, str):
        return None
    low = user_message.lower()
    for cue in _PROFILE_CONFUSION_CUES:
        if cue in low:
            return (cue, "friction")
    if (_terse_uncertain(user_message)
            and _dense_technical(prev_assistant_message)):
        return ("terse uncertain reply after a dense technical turn",
                "friction")
    for cue in _PROFILE_CLARITY_CUES:
        if cue in low:
            return (cue, "clarity")
    return None


def _profile_append_bullet(base, bullet):
    """T74 (§24): insert ``bullet`` into its section - replacing the
    placeholder, appending after the last non-blank body line, or
    appending the whole section when it is missing."""
    section = ("## Confusion & Friction Triggers" if "friction" in bullet
               else "## What Works Well")
    lines = base.split("\n")
    idx = next((i for i, ln in enumerate(lines)
                if ln.strip() == section), None)
    if idx is None:
        return base.rstrip("\n") + "\n\n" + section + "\n" + bullet + "\n"
    end = len(lines)
    for i in range(idx + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break
    for i in range(idx + 1, end):
        if lines[i].strip() == _PROFILE_PLACEHOLDER:
            lines[i] = bullet
            return "\n".join(lines)
    insert_at = idx + 1
    for i in range(end - 1, idx, -1):
        if lines[i].strip():
            insert_at = i + 1
            break
    lines.insert(insert_at, bullet)
    return "\n".join(lines)


def observe_user_turn_signals(user_message, prev_assistant_message,
                              current_profile_md, chat_fn=None):
    """T74 (§24): incremental USER_PROFILE.md communication memory.

    Detects confusion cues (huh? / break this down / I'm lost / too
    technical, or a terse uncertain reply after a dense technical
    turn) and high-clarity engagement, then records a deduplicated
    bullet in the matching plain-English section. The result is
    sanitized and capped at USER_PROFILE_MAX_LINES - chat_fn may
    condense the document first when the cap is hit (a chat_fn
    failure falls back to dropping the oldest bullet). Returns the
    updated markdown, or None when there is nothing new to record.
    Pure; never raises.
    """
    signal = _profile_signal(user_message, prev_assistant_message)
    if signal is None:
        return None
    snippet, kind = signal
    bullet = ("- " + snippet
              + (" (confusion/friction signal)" if kind == "friction"
                 else " (clarity/engagement signal)"))
    base = (current_profile_md
            if isinstance(current_profile_md, str)
            and current_profile_md.strip()
            else USER_PROFILE_SCAFFOLD)
    if bullet.strip().casefold() in [ln.strip().casefold()
                                     for ln in base.split("\n")]:
        return None
    updated = sanitize_machine_facts(_profile_append_bullet(base, bullet))
    if len(updated.split("\n")) > USER_PROFILE_MAX_LINES:
        if callable(chat_fn):
            try:
                condensed = chat_fn(updated)
            except Exception:
                condensed = None
            if isinstance(condensed, str) and condensed.strip():
                updated = condensed
        if len(updated.split("\n")) > USER_PROFILE_MAX_LINES:
            updated = _cap_profile_lines(updated)
    return updated


def infer_ecosystem_and_stack(goal_text, target_dir=None):
    """T74 (§24): deterministic ecosystem/stack resolution.

    Recognizes the autonomous ecosystem cues in ``goal_text`` (Foundry
    VTT -> module.json + client-side ES modules + game.settings + zero
    backend; Mahjong/board/browser game -> zero-build HTML5 Canvas/
    CSS/ES modules + localStorage + 60-30-10 tokens; OBS/VOD/clipper
    -> local Python/FFmpeg CLI + atomic JSON + bounded worker pool;
    Discord bot -> discord.py + SQLite) and - when ``target_dir`` is
    an existing directory - bounded top-level markers (module.json,
    discord.py in pyproject.toml/requirements.txt). Returns
    {ecosystem, stack, signals, known}; the highest signal count wins,
    ties break by ECOSYSTEM_SPECS order. Pure; never raises.
    """
    text = goal_text if isinstance(goal_text, str) else ""
    low = text.lower()
    scores = {}
    signals = []
    for name, cue_pairs in _ECOSYSTEM_CUE_RES:
        for cue, rx in cue_pairs:
            if rx.search(low):
                scores[name] = scores.get(name, 0) + 1
                signals.append(cue)
    if isinstance(target_dir, (str, Path)) and str(target_dir).strip():
        try:
            dir_path = Path(str(target_dir).strip())
            if dir_path.is_dir():
                names = {p.name for p in list(dir_path.iterdir())[:200]}
                if "module.json" in names:
                    scores["foundry-vtt"] = scores.get("foundry-vtt", 0) + 2
                    signals.append("module.json marker")
                for marker in ("pyproject.toml", "requirements.txt"):
                    marker_path = dir_path / marker
                    if marker_path.is_file():
                        head = marker_path.read_text(
                            encoding="utf-8",
                            errors="replace")[:4000].lower()
                        if "discord" in head:
                            scores["discord-bot"] = scores.get(
                                "discord-bot", 0) + 2
                            signals.append(marker + " discord.py marker")
        except Exception:
            pass
    best_name, best_score = None, 0
    for name, _cue_pairs in _ECOSYSTEM_CUE_RES:
        score = scores.get(name, 0)
        if score > best_score:
            best_name, best_score = name, score
    known = best_name is not None
    return {"ecosystem": best_name,
            "stack": dict(ECOSYSTEM_STACKS[best_name]) if known else {},
            "signals": signals,
            "known": known}


def _ecosystem_defaults_block(eco):
    """T74 (§24): render the <ecosystem_defaults> block, or ''."""
    if not isinstance(eco, dict) or not eco.get("known"):
        return ""
    lines = ["<ecosystem_defaults>",
             "Detected ecosystem: " + str(eco.get("ecosystem")) + ".",
             "Apply these autonomous defaults when planning this "
             "project:"]
    stack = eco.get("stack") or {}
    for key in sorted(stack):
        lines.append("- " + key + ": " + str(stack[key]))
    lines.append("</ecosystem_defaults>")
    return "\n".join(lines)


def user_profile_context_block(root, goal_text="", profile_name="default"):
    """T74 (§24): the <user_profile> + <ecosystem_defaults> context
    blocks for an existing target directory, or '' for anything else.

    The profile document is sanitized/clipped; the ecosystem defaults
    are inferred from ``goal_text`` plus bounded target-dir markers.
    Never raises.
    """
    try:
        root_text = _profile_root_text(root)
        if not root_text:
            return ""
        root_path = Path(root_text)
        if not root_path.is_dir():
            return ""
        profile = load_user_profile(root_path, profile_name)
        parts = ["<user_profile>\n"
                 + boa.clip(profile.strip(), _USER_PROFILE_CLIP, 0)
                 + "\n</user_profile>"]
        eco_block = _ecosystem_defaults_block(
            infer_ecosystem_and_stack(goal_text, target_dir=root_text))
        if eco_block:
            parts.append(eco_block)
        return "\n\n".join(parts)
    except Exception:
        return ""


def commit_workflow_branch(worktree, written, branch, run_cmd=None,
                           message=None):
    """Commit only ``written`` files on the workflow branch in ``worktree``."""
    run = run_cmd or default_run_cmd
    try:
        rc, out = run(["git", "status", "--porcelain", "--"] + list(written),
                      cwd=str(worktree), timeout=180)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if rc != 0:
        return {"ok": False, "error": out.strip() or "git status failed"}
    if not out.strip():
        return {"ok": True, "committed": False}
    try:
        rc, out = run(["git", "add", "--"] + list(written), cwd=str(worktree),
                      timeout=180)
        if rc != 0:
            return {"ok": False, "error": out.strip() or "git add failed"}
        rc, out = run(["git", "commit", "-m",
                       message or "architect: compile continuation"],
                      cwd=str(worktree), timeout=180)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if rc != 0:
        return {"ok": False, "error": out.strip() or "git commit failed"}
    return {"ok": True, "committed": True, "branch": branch}


def merge_workflow_branch(source_dir, branch, run_cmd=None):
    """Merge workflow ``branch`` into ``source_dir`` (--no-ff); abort on failure."""
    run = run_cmd or default_run_cmd
    try:
        rc, out = run(["git", "merge", "--no-ff", branch], cwd=str(source_dir),
                      timeout=180)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "merged": False}
    if rc != 0:
        try:
            run(["git", "merge", "--abort"], cwd=str(source_dir), timeout=180)
        except Exception:
            pass
        return {"ok": False, "error": out.strip() or "git merge failed",
                "merged": False}
    return {"ok": True, "merged": True, "branch": branch}


def _remove_worktree(source_dir, worktree, run_cmd):
    try:
        run_cmd(["git", "worktree", "remove", str(worktree)],
                cwd=str(source_dir), timeout=180)
    except Exception:
        pass


def _cleanup_failed_worktree(source_dir, worktree, branch, run_cmd):
    """T49 failure-path hygiene: a failed compile must not leave
    ``.worktrees/agent-compile-*`` debris behind. The worktree goes with
    ``--force`` plus a prune (untracked backup/cache artifacts block a
    plain remove - same rationale as ``_expand_cleanup_worktree``), and
    the workflow branch is deleted ONLY when zero commits were created
    on it (``rev-list --count <branch> --not HEAD`` == 0); a branch
    carrying committed artifacts survives the failed run for audit and
    rollback. In-place mode (no worktree/branch) is a no-op. Never
    raises: cleanup must not mask the original compile error."""
    run = run_cmd or default_run_cmd
    if worktree:
        try:
            run(["git", "worktree", "remove", "--force", str(worktree)],
                cwd=str(source_dir), timeout=180)
        except Exception:
            pass
        _prune_worktree(source_dir, run)
    if not branch:
        return
    try:
        rc, out = run(["git", "rev-list", "--count", str(branch), "--not",
                       "HEAD"], cwd=str(source_dir), timeout=180)
        if rc == 0 and out.strip() == "0":
            run(["git", "branch", "-D", str(branch)],
                cwd=str(source_dir), timeout=180)
    except Exception:
        pass


def _expand_cleanup_worktree(source_dir, worktree, run_cmd):
    """Remove the workflow worktree; untracked artifacts (e.g. a copied
    .venv) mean a plain remove fails, so force and prune as fallbacks."""
    run_cmd(["git", "worktree", "remove", "--force", str(worktree)],
            cwd=str(source_dir), timeout=180)
    _prune_worktree(source_dir, run_cmd)


def _prune_worktree(source_dir, run_cmd):
    """Drop stale worktree metadata (dirs pruned earlier) so the worktree
    list never shows leftovers after a successful compile/expand."""
    try:
        run_cmd(["git", "worktree", "prune"], cwd=str(source_dir), timeout=180)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# T69 (§19): stale target-config guard.
# ---------------------------------------------------------------------------

STALE_LIMIT_PATHS = (
    ("backend", "max_tickets_per_session"),
    ("context", "repo_map", "max_chars"),
    ("context", "docs_max_chars"),
)


def _stale_get(cfg, path):
    """Walk a nested dict path; None at the first non-dict link."""
    node = cfg
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node


def guard_stale_target_config(target_dir, host_cfg):
    """T69 (§19): a target ``harness_config.json`` whose limits EXCEED the
    host config's (backend.max_tickets_per_session, context.repo_map.max_chars,
    context.docs_max_chars, roles.<r>.context_window) - or one that is not a
    JSON object - is stale: back it up under ``.harness_backups/`` and remove
    it so the host config governs. Within-limit configs stay untouched."""
    result = {"ok": True, "guarded": False, "backup": None, "reasons": []}
    target = Path(str(target_dir))
    cfg_path = target / "harness_config.json"
    if not cfg_path.is_file():
        return result
    try:
        text = cfg_path.read_text(encoding="utf-8")
    except OSError:
        return result
    try:
        raw = json.loads(text)
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        result["reasons"].append("target config is not a JSON object")
    limit_paths = list(STALE_LIMIT_PATHS)
    limit_paths.extend(("roles", name, "context_window")
                       for name in config.REQUIRED_ROLES)
    for path in limit_paths:
        target_val = _stale_get(raw if isinstance(raw, dict) else {}, path)
        host_val = _stale_get(host_cfg, path)
        if (isinstance(target_val, int) and not isinstance(target_val, bool)
                and isinstance(host_val, int)
                and not isinstance(host_val, bool)
                and target_val > host_val):
            result["reasons"].append(
                "%s %d exceeds host %d"
                % (".".join(path), target_val, host_val))
    if not result["reasons"]:
        return result
    backups = target / ".harness_backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup_path = backups / ("harness_config.%d.bak" % int(time.time()))
    backup_path.write_text(text, encoding="utf-8")
    cfg_path.unlink()
    result["guarded"] = True
    result["backup"] = str(backup_path)
    return result


def compile_project_continuation(cfg, transcript, target_dir, chat,
                                 run_cmd=None, custom_rules=None):
    """Continue an existing project: backup, branch, compile, merge.

    Git repos compile in an isolated ``prepare_target`` worktree on a
    workflow branch; artifacts are committed there and merged back into
    the source checkout. Non-repo targets are backed up and compiled in
    place. Returns a dict: ok, manifest, errors, written, mode, target,
    source, branch, backup_dir, backed_up, merged.
    """
    run = run_cmd or default_run_cmd
    # T69 (§19): a target config exceeding host limits (or malformed) is
    # stale - back it up and remove it so the host config governs.
    guard_stale_target_config(target_dir, cfg)
    prepared = prepare_target(target_dir, run_cmd=run)
    if not prepared.get("ok"):
        return {"ok": False, "manifest": None,
                "errors": [prepared.get("error") or "prepare_target failed"],
                "written": [], "mode": None, "target": str(target_dir),
                "source": str(target_dir), "branch": None, "worktree_path": None,
                "backup_dir": None, "backed_up": [], "merged": False}
    source, dest, branch = str(target_dir), prepared["target"], prepared.get("branch")
    worktree_path = prepared.get("worktree_path") or (dest if prepared.get("mode") == "worktree" else None)
    backup = backup_existing_project(dest)
    if not backup.get("ok"):
        _cleanup_failed_worktree(source, worktree_path, branch, run)
        return {"ok": False, "manifest": None,
                "errors": [backup.get("error") or "backup failed"],
                "written": [], "mode": prepared["mode"], "target": dest,
                "source": source, "branch": branch, "worktree_path": worktree_path, "backup_dir": None,
                "backed_up": backup.get("backed_up", []), "merged": False}
    # T53 (§14.8): auto-vision onboarding - an imported project without a
    # VISION.md gets a deterministic initial one inferred from README/repo
    # context. Best effort, never overwrites, written to the source
    # checkout (gitignored, so it never enters `written` or the merge).
    try:
        bootstrap_vision_md(source)
    except Exception:
        pass
    existing_ctx = load_existing_context(dest)
    # T71 (§21): an oversized ARCHITECTURE.md rides the continuation as
    # bounded section slices so Stage 1 never exhausts context (the source
    # dict is copied, never mutated; <= threshold docs stay verbatim).
    if (isinstance(existing_ctx, dict)
            and isinstance(existing_ctx.get("architecture_md"), str)
            and len(existing_ctx["architecture_md"].splitlines()) > CHUNK_LINE_THRESHOLD):
        existing_ctx = dict(existing_ctx)
        existing_ctx["architecture_md"] = chunked_section_slice(
            existing_ctx["architecture_md"])
    # T74 (§24): communication memory + ecosystem defaults ride the Stage 1
    # context of an existing target; the profile is read from the source
    # checkout (git-ignored, so a fresh worktree never carries it).
    extra_blocks = user_profile_context_block(
        source, _transcript_goal_text(transcript))
    existing = {}
    if existing_ctx:
        if existing_ctx.get("architecture_md"):
            existing["ARCHITECTURE.md"] = existing_ctx["architecture_md"]
        if existing_ctx.get("tasks_json") is not None:
            existing["tasks.json"] = existing_ctx["tasks_json"]
    # §13.2/§13.4: custom rules come from the worktree dest first, falling
    # back to the source checkout; custom_rules=False forces the layer off.
    if custom_rules is False:
        custom = ""
    else:
        custom = resolve_custom_architecture(dest, source)
    ok, manifest, errors, written = compile_project(
        cfg, transcript, dest, chat, run_cmd=run, existing_context=existing_ctx,
        custom_architecture=custom, extra_blocks=extra_blocks)
    if not ok or manifest is None:
        _cleanup_failed_worktree(source, worktree_path, branch, run)
        return {"ok": False, "manifest": manifest, "errors": errors,
                "written": written, "mode": prepared["mode"], "target": dest,
                "source": source, "branch": branch, "worktree_path": worktree_path,
                "backup_dir": backup.get("backup_dir"),
                "backed_up": backup.get("backed_up", []), "merged": False}
    if existing.get("tasks.json"):
        manifest = _merge_manifest(existing["tasks.json"], manifest)
        _atomic_write_json(Path(dest) / "tasks.json", manifest)
        if "tasks.json" not in written:
            written.append("tasks.json")
    if prepared["mode"] != "worktree":
        return {"ok": True, "manifest": manifest, "errors": [],
                "written": written, "mode": "in_place", "target": dest,
                "source": source, "branch": None, "worktree_path": worktree_path,
                "backup_dir": backup.get("backup_dir"),
                "backed_up": backup.get("backed_up", []), "merged": False}
    committed = commit_workflow_branch(dest, written, branch, run_cmd=run)
    if not committed.get("ok"):
        _cleanup_failed_worktree(source, worktree_path, branch, run)
        return {"ok": False, "manifest": manifest,
                "errors": [committed.get("error") or "commit failed"],
                "written": written, "mode": "worktree", "target": dest,
                "source": source, "branch": branch, "worktree_path": worktree_path,
                "backup_dir": backup.get("backup_dir"),
                "backed_up": backup.get("backed_up", []), "merged": False}
    merged = ({"ok": True, "merged": True} if not committed.get("committed")
              else merge_workflow_branch(source, branch, run_cmd=run))
    if not merged.get("ok"):
        _cleanup_failed_worktree(source, worktree_path, branch, run)
        return {"ok": False, "manifest": manifest,
                "errors": [merged.get("error") or "merge failed"],
                "written": written, "mode": "worktree", "target": dest,
                "source": source, "branch": branch, "worktree_path": worktree_path,
                "backup_dir": backup.get("backup_dir"),
                "backed_up": backup.get("backed_up", []), "merged": False}
    _remove_worktree(source, dest, run)
    return {"ok": True, "manifest": manifest, "errors": [],
            "written": written, "mode": "worktree", "target": dest,
            "source": source, "branch": branch, "worktree_path": worktree_path,
            "backup_dir": backup.get("backup_dir"),
            "backed_up": backup.get("backed_up", []), "merged": True}


continue_project = compile_project_continuation


def _top_context_role(cfg):
    """T69 (§19): the highest-context usable role - the role declaring the
    largest positive int context_window; None when no role declares one."""
    roles = cfg.get("roles") if isinstance(cfg, dict) else None
    if not isinstance(roles, dict):
        return None
    best_role, best_window = None, None
    for role_name in sorted(roles):
        role = roles.get(role_name)
        window = role.get("context_window") if isinstance(role, dict) else None
        usable = (isinstance(window, int) and not isinstance(window, bool)
                  and window > 0)
        if usable and (best_window is None or window > best_window):
            best_role, best_window = role_name, window
    return best_role


def adopt_existing_project(target_dir, chat, run_cmd=None):
    """T69 (§19): zero-transcript adoption of an existing project.

    Guards a stale target config, then runs the continuation pipeline
    (prepare_target worktree on agent/compile-*, backup, compile, merge)
    with an EMPTY transcript so the target's existing artifacts - not a
    chat history - drive the compile. The injected chat callable is the
    recording seam: tests capture every stage prompt. Returns the
    continuation result plus the highest-context role name ("role")."""
    cfg = config.load_config()
    result = compile_project_continuation(cfg, [], str(target_dir), chat,
                                          run_cmd=run_cmd)
    if isinstance(result, dict):
        result["role"] = _top_context_role(cfg)
    return result


_EXPAND_CLIP = 8000


def expand_architecture_scope(target_dir, feature_ideas, chat, run_cmd=None,
                              force_override=False):
    """§17.1: grow an existing project's scope on demand.

    Mirrors the compile-continuation isolation pattern under every §15.1
    rule: ``prepare_target`` worktree isolation, the guarded
    ``backup_existing_project`` snapshot, strict validators on the chat
    seam's output (``validate_architecture_md`` / ``validate_project_manifest``
    / ``validate_test_source``), a workflow-branch commit and a
    ``--no-ff`` merge back into the source checkout. A failed write-guard
    gate raises ``write_guard.WriteGuardError`` before any byte moves.
    Returns the continuation-shaped dict: ok, manifest, errors, written,
    mode, target, source, branch, worktree_path, backup_dir, backed_up,
    merged.

    T53 (§14.8): when the target carries a VISION.md, the vision
    north-star gates scope creep BEFORE any side effect - out-of-scope
    ideas are refused with a plain-English warning plus a leaner
    in-scope alternative unless the caller explicitly passes
    ``force_override=True``; the expansion prompt carries
    <project_vision> + lessons + completed-ticket context, and fully
    checked v1.0 ship criteria surface as ``v1_ready``.
    """
    write_guard.assert_write_guard_verified()
    run = run_cmd or default_run_cmd
    ideas = str(feature_ideas or "").strip()
    base = {"ok": False, "manifest": None, "errors": [], "written": [],
            "mode": None, "target": str(target_dir), "source": str(target_dir),
            "branch": None, "worktree_path": None, "backup_dir": None,
            "backed_up": [], "merged": False}
    if not ideas:
        return {**base, "errors": ["feature_ideas is required"]}
    # T53 (§14.8): the vision north-star gates scope creep before any
    # side effect - an out-of-scope proposal is refused with a lean
    # alternative unless a human explicitly overrides.
    vision_text = load_vision_md(target_dir)
    if vision_text.strip() and not force_override:
        alignment = evaluate_scope_alignment(ideas, vision_text,
                                             chat_fn=chat)
        if not alignment.get("aligned"):
            return {**base, "scope_blocked": True,
                    "warning": alignment.get("warning", ""),
                    "lean_alternative": alignment.get("lean_alternative", ""),
                    "requires_override": True}
    prepared = prepare_target(target_dir, run_cmd=run)
    if not prepared.get("ok"):
        return {**base, "errors": [prepared.get("error") or "prepare_target failed"]}
    source, dest = str(target_dir), prepared["target"]
    branch = prepared.get("branch")
    worktree_path = (prepared.get("worktree_path")
                     or (dest if prepared.get("mode") == "worktree" else None))
    base.update(mode=prepared.get("mode"), target=dest,
                branch=branch, worktree_path=worktree_path)
    backup = backup_existing_project(dest)
    if not backup.get("ok"):
        return {**base, "errors": [backup.get("error") or "backup failed"]}
    base["backup_dir"] = backup.get("backup_dir")
    base["backed_up"] = backup.get("backed_up", [])
    ctx = load_existing_context(dest) or {}
    arch_now = boa.clip(str(ctx.get("architecture_md", "")), _EXPAND_CLIP, 0)
    repo_map = str(ctx.get("repo_map", ""))
    tasks_now = json.dumps(ctx.get("tasks_json", {}), indent=1)
    # T53 (§14.8): the vision north-star, lessons and completed tickets
    # ride along so the expansion stays aligned with the project.
    vision_clauses = []
    if vision_text.strip():
        vision_clauses.append("<project_vision>\n"
                              + boa.clip(vision_text.strip(), 3000, 0)
                              + "\n</project_vision>")
        if vision_ship_ready(vision_text):
            vision_clauses.append(
                "All v1.0 ship criteria are already checked off - unless "
                "the user explicitly wants more scope, recommend shipping "
                "v1.0 now instead of expanding endlessly.")
    lessons = str(ctx.get("lessons_md", ""))
    if lessons.strip():
        vision_clauses.append("<lessons>\n"
                              + boa.clip(lessons.strip(), 2000, 0)
                              + "\n</lessons>")
    done_lines = _expand_done_tickets(ctx.get("tasks_json"))
    if done_lines:
        vision_clauses.append("<completed_tickets>\n"
                              + "\n".join(done_lines)
                              + "\n</completed_tickets>")
    context_block = ("\n".join(vision_clauses) + "\n") if vision_clauses else ""
    prompt = (
        ARCHITECT_SYSTEM_PROMPT
        + "\n\nExpand the scope of this existing project with the user's new "
        "feature ideas. Output the COMPLETE updated files as <file path=...> "
        "blocks: ARCHITECTURE.md (every required section, new features "
        "integrated) and tasks.json (a full manifest continuing the ticket "
        "id sequence; existing tickets stay listed with their current "
        "status). Add tests/test_*.py blocks only when new tests are needed.\n"
        f"## Feature ideas\n{ideas}\n"
        f"## Current ARCHITECTURE.md\n{arch_now}\n"
        f"## Current tasks.json\n{tasks_now}\n"
        f"## Repo map\n{repo_map}\n"
        f"{context_block}"
    )
    raw = chat(prompt)
    if not isinstance(raw, str):
        raw = str(raw or "")
    blocks = extract_file_blocks(raw)
    errors = []
    written = []
    new_arch = blocks.get("ARCHITECTURE.md")
    new_tasks_raw = blocks.get("tasks.json")
    if new_arch is None:
        errors.append("no <file path=\"ARCHITECTURE.md\"> block in the reply")
    else:
        errors.extend(f"ARCHITECTURE.md: {e}"
                      for e in validate_architecture_md(new_arch))
    manifest = None
    if new_tasks_raw is None:
        errors.append("no <file path=\"tasks.json\"> block in the reply")
    else:
        try:
            manifest = json.loads(new_tasks_raw)
        except ValueError as exc:
            errors.append(f"tasks.json: JSON error: {exc}")
    for rel, content in blocks.items():
        if rel.startswith("tests/") and rel.endswith(".py"):
            errors.extend(f"{rel}: {e}" for e in validate_test_source(content))
    # T72 (§22): normalize before the merge so replacement ids continue
    # beyond the existing sequence and the merged manifest stays valid.
    if manifest is not None:
        manifest = config.normalize_manifest_ticket_ids(
            manifest, existing_ids=_manifest_prior_ids(ctx))
    if ctx.get("tasks_json") and manifest is not None:
        manifest = _merge_manifest(ctx["tasks_json"], manifest)
    if manifest is not None:
        errors.extend(f"tasks.json: {e}" for e in validate_project_manifest(manifest))
    if errors:
        return {**base, "errors": errors}
    # validators passed: write inside the isolated worktree, then commit+merge
    if new_arch is not None:
        atomic_write_text(Path(dest) / "ARCHITECTURE.md", new_arch)
        written.append("ARCHITECTURE.md")
    if manifest is not None:
        _atomic_write_json(Path(dest) / "tasks.json", manifest)
        written.append("tasks.json")
    for rel, content in blocks.items():
        if rel.startswith("tests/") and rel.endswith(".py"):
            p = Path(dest) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(p, content)
            written.append(rel)
    if prepared.get("mode") != "worktree":
        return {**base, "ok": True, "manifest": manifest, "errors": [],
                "written": written,
                "v1_ready": vision_ship_ready(vision_text)}
    committed = commit_workflow_branch(dest, written, branch, run_cmd=run,
                                       message="architect: expand scope")
    if not committed.get("ok"):
        return {**base, "manifest": manifest, "written": written,
                "errors": [committed.get("error") or "commit failed"]}
    merged = ({"ok": True, "merged": True} if not committed.get("committed")
              else merge_workflow_branch(source, branch, run_cmd=run))
    if not merged.get("ok"):
        return {**base, "manifest": manifest, "written": written,
                "errors": [merged.get("error") or "merge failed"]}
    _expand_cleanup_worktree(source, dest, run)
    return {**base, "ok": True, "manifest": manifest, "errors": [],
            "written": written, "merged": True,
            "v1_ready": vision_ship_ready(vision_text)}


def _atomic_write_json(path, data) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                    prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2) + "\n")
    os.replace(tmp_name, path)


def append_queue_entry(queue_path, name, path, priority=1, allow_expansion=False):
    """Atomically append a project entry to projects_queue.json (§8.2)."""
    target = Path(queue_path)
    data = {"projects": []}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict) and isinstance(loaded.get("projects"), list):
            data = loaded
    entry = {
        "name": str(name),
        "path": str(path),
        "tasks": "tasks.json",
        "priority": int(priority),
        "allow_expansion": bool(allow_expansion),
        "config_overrides": {},
    }
    duplicate = any(
        isinstance(item, dict) and item.get("path") == entry["path"]
        for item in data["projects"])
    if not duplicate:
        data["projects"].append(entry)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(target, data)
    return {"projects": data["projects"], "duplicate": duplicate}


def _queue_path_keys(raw):
    """T89 (§39): (normalized, realpath) comparison keys for a queue path.

    expanduser + normpath absorb '~', './', doubled slashes and trailing
    slashes; realpath absorbs symlinked folders. None for unusable input;
    pure stdlib path operations - never raises.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    norm = os.path.normpath(os.path.expanduser(raw.strip()))
    return (norm, os.path.realpath(norm))


def _queue_paths_match(entry_path, target_path):
    """T89 (§39): True when a stored queue path denotes the same project
    folder as the removal target - exact string first, then the
    normalized/realpath keys. Non-string entry paths never match.
    """
    if entry_path == target_path:
        return True
    entry_keys = _queue_path_keys(entry_path)
    if entry_keys is None:
        return False
    target_keys = _queue_path_keys(target_path)
    if target_keys is None:
        return False
    return entry_keys[0] == target_keys[0] or entry_keys[1] == target_keys[1]


def remove_queue_entry(queue_path, target_path):
    """T81 (§31): atomically remove one queued project by path.

    Returns True when an entry whose ``path`` matches ``target_path``
    (T89, §39: exact string, normalized, or realpath match) was removed
    and the queue file rewritten (dict {"projects": [...]} or bare-list
    shape, normalized to the dict shape on write), False when the path
    is not queued, the target is not a usable string, or the file is
    missing, corrupt or unwritable. Never raises.
    """
    if not isinstance(target_path, str) or not target_path.strip():
        return False
    target = Path(queue_path)
    if not target.exists():
        return False
    try:
        loaded = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(loaded, list):
        projects = [p for p in loaded if isinstance(p, dict)]
    elif isinstance(loaded, dict) and isinstance(loaded.get("projects"), list):
        projects = [p for p in loaded["projects"] if isinstance(p, dict)]
    else:
        return False
    stripped = target_path.strip()
    kept = [p for p in projects
            if not _queue_paths_match(p.get("path"), stripped)]
    if len(kept) == len(projects):
        return False
    try:
        _atomic_write_json(target, {"projects": kept})
    except OSError:
        return False
    return True


def queue_entry_present(queue_path, target_path):
    """T87 (§37): pure read-back verifier for the queue handoff.

    Returns True when an entry with ``item["path"] == target_path``
    (stripped) exists in the queue file - dict ``{"projects": [...]}``
    or bare-list shape. Never raises: a non-string/blank target, a
    missing or corrupt file, or an unusable shape all return False.
    """
    if not isinstance(target_path, str) or not target_path.strip():
        return False
    target = Path(queue_path)
    if not target.exists():
        return False
    try:
        loaded = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(loaded, list):
        projects = [p for p in loaded if isinstance(p, dict)]
    elif isinstance(loaded, dict) and isinstance(loaded.get("projects"), list):
        projects = [p for p in loaded["projects"] if isinstance(p, dict)]
    else:
        return False
    return any(p.get("path") == target_path.strip() for p in projects)


def _cmd_timeout(cfg) -> int:
    try:
        return int(cfg["runtime"]["cmd_timeout_sec"])
    except (KeyError, TypeError, ValueError):
        return 180


_VENV_PY = str(config.VERIFY_PREFIX).split()[0]


def normalize_verify_cmd(cmd, cwd):
    """Broken-symlink-safe verify command normalization (T56, §14.10).

    Worktree checkouts do not inherit the source checkout's .venv, so a
    verify/collect command pinned to '.venv/bin/python ...' dies with
    rc=127 ("command not found") unless the T56 symlink exists or the
    prefix is rewritten here. Rewrites ONLY when the command starts with
    the VERIFY_PREFIX venv interpreter AND the cwd has no usable
    .venv/bin/python; otherwise returns the command byte-identical.
    Non-string/empty input passes through unchanged; never raises.
    """
    if not isinstance(cmd, str) or not cmd.strip():
        return cmd
    if not cmd.startswith(_VENV_PY):
        return cmd
    if (Path(str(cwd)) / ".venv" / "bin" / "python").exists():
        return cmd
    return sys.executable + cmd[len(_VENV_PY):]


_MISSING_SECTION_PREFIX = "missing section '"


def _missing_section_only(errors):
    """True when every Stage 1 validator error is a missing canonical
    heading (T56, §14.10) - the one-shot heading-repair retry's
    precondition. Empty sections and other content errors never retry."""
    return bool(errors) and all(
        isinstance(e, str) and e.startswith(_MISSING_SECTION_PREFIX)
        for e in errors)


_SECTION_HEADING_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$")
_NUM_PREFIX_RE = re.compile(r"^\d+[.)]\s+")


def _section_key(heading_text):
    """Normalized match key for a '## ' heading line (T57, §14.12).

    The '## ' marker is dropped, then numeric list prefixes ('1. ', '2) ')
    are stripped so '## Overview' and '## 1. Overview' match; decimal-style
    numbers ('14.12 ') survive because the strip requires whitespace after
    the delimiter.
    """
    match = _SECTION_HEADING_RE.match(heading_text)
    text = match.group(1) if match else heading_text.strip()
    key = _NUM_PREFIX_RE.sub("", text.strip())
    return " ".join(key.lower().split())


def _split_sections(md):
    """Split a document into (preamble_lines, [(heading_line, body), ...]).

    The preamble is everything before the first top-level '## ' heading;
    each section body runs until the next '## ' heading or end of file.
    """
    preamble, sections = [], []
    current = None
    for line in md.split("\n"):
        match = _SECTION_HEADING_RE.match(line)
        if match:
            current = (line.strip(), [])
            sections.append(current)
        elif current is None:
            preamble.append(line)
        else:
            current[1].append(line)
    return preamble, sections


def _join_sections(preamble, sections):
    parts = []
    if any(line.strip() for line in preamble):
        parts.append("\n".join(preamble).strip("\n"))
    for heading, body in sections:
        parts.append(heading + "\n" + "\n".join(body).strip("\n"))
    return "\n\n".join(parts) + "\n"


def merge_architecture_amendments(existing_arch_md, stage1_output):
    """Merge targeted '## ' section amendments into an existing document
    (T57, §14.12).

    Returns ``stage1_output`` unchanged (full replacement) when
    ``existing_arch_md`` is empty or lacks the six canonical sections;
    otherwise every amendment section whose normalized heading matches an
    existing section REPLACES it in place, unmatched sections are appended
    after the existing ones, and the preamble plus untouched sections are
    preserved verbatim. Pure string surgery - never raises.
    """
    if not isinstance(existing_arch_md, str) or not existing_arch_md.strip():
        return stage1_output if isinstance(stage1_output, str) else ""
    if not isinstance(stage1_output, str) or not stage1_output.strip():
        return existing_arch_md
    missing = [e for e in validate_architecture_md(existing_arch_md)
               if e.startswith(_MISSING_SECTION_PREFIX)]
    if missing:
        return stage1_output
    preamble, sections = _split_sections(existing_arch_md)
    keys = {}
    for index, (heading, _body) in enumerate(sections):
        keys[_section_key(heading)] = index
    _preamble, new_sections = _split_sections(stage1_output)
    for heading, body in new_sections:
        key = _section_key(heading)
        if key in keys:
            sections[keys[key]] = (heading, body)
        else:
            sections.append((heading, body))
            keys[key] = len(sections) - 1
    return _join_sections(preamble, sections)


def _collect_command(cfg) -> str:
    try:
        cmd = cfg["verify"]["sanity_collect_cmd"]
        if isinstance(cmd, str) and cmd.strip():
            return cmd.strip()
    except (KeyError, TypeError):
        pass
    return DEFAULT_COLLECT_CMD


def _brand_new_scope_stubs(manifest, target):
    """T63 (§14.16): temporary empty stubs for brand-new scope modules.

    Stage 3's --collect-only check imports the generated red tests; a
    top-level ``import new_module`` for a module that does not exist on
    disk yet fails collection and reverts the whole suite. This helper
    creates empty stub files for exactly those brand-new paths - .py
    files that are not under tests/, not already on disk, and do not
    escape the compile target - and returns the created paths. The
    caller MUST remove every stub in a finally block before returning.
    """
    stubs = []
    root = Path(str(target)).resolve()
    tickets = manifest.get("tickets") if isinstance(manifest, dict) else []
    for ticket in tickets or []:
        scope = ticket.get("scope_files") if isinstance(ticket, dict) else []
        for rel in scope or []:
            rel = str(rel)
            if not rel.endswith(".py") or rel.startswith("tests/"):
                continue
            path = (root / rel).resolve()
            if path.exists() or not path.is_relative_to(root):
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
            stubs.append(path)
    return stubs


# T64 (§14.17): injectable thermal-guard seam (None -> lazily resolve
# harness.thermal_guard). Unit tests inject a recorder for zero-sleep
# determinism; harness._sleep stays the production cooldown seam.
thermal_guard = None


def _guard_thermal(cfg):
    """§6.7 cooldown check before every compile LLM call (T64, §14.17)."""
    fn = thermal_guard
    if fn is None:
        import harness
        fn = harness.thermal_guard
    fn(cfg)


_TEST_PATH_RE = re.compile(r"tests/test_[A-Za-z0-9_]+\.py")


def _existing_suite_collect_ok(cfg, manifest, target, run_cmd, timeout):
    """T64 (§14.17): existing-tests continuation fallback for Stage 3.

    When the model emitted no <file> blocks (even after the format-repair
    retry) and the compile continues an existing project, the manifest's
    verify_cmd test files may already exist on disk from the previous
    compile. Returns the sorted list of those existing tests/test_*.py
    paths when they collect cleanly through the run_cmd seam - the
    caller then preserves the suite untouched and succeeds - or None
    when the fallback must not fire (no referenced test on disk, or
    collection fails).
    """
    rels = []
    for ticket in (manifest.get("tickets") or []):
        verify = str(ticket.get("verify_cmd") or "")
        for match in _TEST_PATH_RE.finditer(verify):
            rel = match.group(0)
            if rel not in rels and (Path(str(target)) / rel).is_file():
                rels.append(rel)
    if not rels:
        return None
    cmd = _collect_command(cfg) + " " + " ".join(sorted(rels))
    cmd = normalize_verify_cmd(cmd, str(target))
    rc, _out = run_cmd(cmd, str(target), timeout)
    return sorted(rels) if rc == 0 else None


# ---------------------------------------------------------------------------
# T78 (§28): Live plain-English build narration, self-calibrating ETA,
# cross-project timing baseline, <live_build_status> context block and the
# persistent Studio chat transcript archive.
# ---------------------------------------------------------------------------

_ETA_TERMINAL_STATUSES = frozenset({
    "done", "complete", "completed", "blocked", "failed", "stopped", "idle",
})
_ETA_DEFAULT_SEC_PER_TICKET = 300
_ETA_VISION_CRITERION_SEC = 60
_ETA_STEP_AWAY_SEC = 1200
_ETA_HOURS_THRESHOLD_SEC = 5400
_ETA_BLOCK_BOUND_SEC = 1600


def _eta_median(values):
    """Median of a numeric sample list; None for an empty sample."""
    nums = sorted(float(v) for v in values)
    if not nums:
        return None
    mid = len(nums) // 2
    if len(nums) % 2:
        return nums[mid]
    return (nums[mid - 1] + nums[mid]) / 2.0


def _eta_tasks_counts(directory):
    """(done, pending, blocked, total, titles, done_titles, pending_titles)
    from the target tasks.json; zeros for missing/corrupt files."""
    try:
        raw = json.loads((Path(directory) / "tasks.json").read_text(
            encoding="utf-8"))
    except Exception:
        return 0, 0, 0, 0, {}, [], []
    tickets = raw.get("tickets") if isinstance(raw, dict) else raw
    if not isinstance(tickets, list):
        return 0, 0, 0, 0, {}, [], []
    done = pending = blocked = total = 0
    titles = {}
    done_titles = []
    pending_titles = []
    for ticket in tickets:
        if not isinstance(ticket, dict):
            continue
        total += 1
        tid = str(ticket.get("id", ""))
        title = str(ticket.get("title", ""))
        status = str(ticket.get("status", "")).strip().lower()
        if tid:
            titles[tid] = title
        if status == "done":
            done += 1
            if title:
                done_titles.append((tid, title))
        elif status == "pending":
            pending += 1
            if title:
                pending_titles.append((tid, title))
        elif status == "blocked":
            blocked += 1
    return done, pending, blocked, total, titles, done_titles, pending_titles


def _eta_analytics_samples(directory):
    """Per-ticket mean elapsed_sec samples from .harness_analytics.json."""
    try:
        raw = json.loads((Path(directory) / ".harness_analytics.json")
                         .read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, dict):
        return []
    samples = []
    for entry in raw.values():
        if not isinstance(entry, dict):
            continue
        try:
            elapsed = float(entry.get("elapsed_sec", 0))
            runs = int(entry.get("runs", 0))
        except (TypeError, ValueError):
            continue
        if runs > 0 and elapsed > 0:
            samples.append(elapsed / runs)
    return samples


def _eta_vision_unchecked(directory):
    """Count of unchecked '- [ ]' / '* [ ]' ship-criteria lines."""
    try:
        text = (Path(directory) / "VISION.md").read_text(encoding="utf-8")
    except Exception:
        return 0
    return sum(1 for line in text.splitlines()
               if line.strip().startswith("- [ ]")
               or line.strip().startswith("* [ ]"))


def _eta_label(eta_min, eta_max):
    """Plain human-unit range label; never vague for long builds."""
    if eta_max <= _ETA_HOURS_THRESHOLD_SEC:
        m1 = max(1, int(eta_min / 60.0 + 0.5))
        m2 = max(m1 + 1, int(eta_max / 60.0 + 0.5))
        return "~%d–%d minutes" % (m1, m2)
    h1 = int(eta_min / 360.0 + 0.5) / 10.0
    h2 = max(h1 + 0.1, int(eta_max / 360.0 + 0.5) / 10.0)
    h1_text = ("%.1f" % h1).rstrip("0").rstrip(".")
    h2_text = ("%.1f" % h2).rstrip("0").rstrip(".")
    return "~%s–%s hours" % (h1_text, h2_text)


def load_cross_project_eta_baseline(root=None):
    """T78 (§28): cross-project hardware timing baseline - numeric only.

    Scans .harness_analytics.json across the harness root and every known
    project in projects_queue.json, reading only numeric elapsed_sec/runs
    telemetry and scope_files counts (BASE_ARCHITECTURE.md §4 /
    HARNESS_ARCHITECTURE.md §5 memory isolation: never copies code,
    prompts or LESSONS.md text across projects). Pure stdlib, never
    raises; calibrated once at least 3 ticket samples exist.
    """
    root_path = Path(root) if root is not None \
        else Path(__file__).resolve().parent
    dirs = [root_path]
    try:
        queue = json.loads((root_path / "projects_queue.json")
                           .read_text(encoding="utf-8"))
        projects = queue.get("projects") if isinstance(queue, dict) else None
        if isinstance(projects, list):
            for entry in projects:
                if (isinstance(entry, dict)
                        and isinstance(entry.get("path"), str)):
                    candidate = Path(entry["path"].strip())
                    if str(candidate) and candidate.is_dir():
                        dirs.append(candidate)
    except Exception:
        pass
    seen = set()
    scanned = []
    for directory in dirs:
        key = str(directory)
        if key not in seen:
            seen.add(key)
            if directory.is_dir():
                scanned.append(directory)
    samples = []
    scope_counts = []
    for directory in scanned:
        samples.extend(_eta_analytics_samples(directory))
        try:
            tasks = json.loads((directory / "tasks.json")
                               .read_text(encoding="utf-8"))
            tickets = (tasks.get("tickets")
                       if isinstance(tasks, dict) else tasks)
            if isinstance(tickets, list):
                for ticket in tickets:
                    if (isinstance(ticket, dict)
                            and isinstance(ticket.get("scope_files"), list)):
                        scope_counts.append(len(ticket["scope_files"]))
        except Exception:
            pass
    return {
        "median_sec_per_ticket": _eta_median(samples),
        "sample_count": len(samples),
        "projects_scanned": len(scanned),
        "calibrated": len(samples) >= 3,
        "avg_scope_files": (sum(scope_counts) / len(scope_counts)
                            if scope_counts else None),
    }


def estimate_build_eta(target_dir, root=None):
    """T78 (§28): self-calibrating build ETA for the remaining scope.

    Reuses .harness_analytics.json per-ticket elapsed_sec medians when
    available (root then target), blends the cross-project baseline while
    no ticket has finished yet, and falls back to a scope-size heuristic
    from pending tickets + unchecked VISION.md ship criteria. Recalibrates
    on every call, so completed tickets tighten or loosen the estimate
    live. Pure stdlib, never raises.
    """
    root_path = Path(root) if root is not None \
        else Path(__file__).resolve().parent
    target_path = Path(target_dir)
    _done, pending, _blocked, _total, _titles, _done_t, _pend_t = \
        _eta_tasks_counts(target_path)
    samples = (_eta_analytics_samples(root_path)
               + _eta_analytics_samples(target_path))
    median_sec = None
    calibrated = False
    if samples:
        median_sec = _eta_median(samples)
        calibrated = True
    else:
        baseline = load_cross_project_eta_baseline(root_path)
        if baseline.get("median_sec_per_ticket") is not None:
            median_sec = float(baseline["median_sec_per_ticket"])
            calibrated = bool(baseline.get("calibrated"))
    if median_sec is not None:
        eta_min = max(60, int(median_sec * pending * 0.75))
        eta_max = max(eta_min + 60, int(median_sec * pending * 1.5))
    else:
        estimate = (pending * _ETA_DEFAULT_SEC_PER_TICKET
                    + _eta_vision_unchecked(target_path)
                    * _ETA_VISION_CRITERION_SEC)
        if estimate <= 0:
            estimate = _ETA_DEFAULT_SEC_PER_TICKET
        eta_min = max(60, estimate // 2)
        eta_max = max(eta_min + 60, int(estimate * 1.5))
    step_away = eta_max > _ETA_STEP_AWAY_SEC
    note = ("Every completed piece is saved automatically—feel free to "
            "step away; I'll keep building and verifying while you're gone."
            if step_away else "")
    return {
        "eta_min_sec": int(eta_min),
        "eta_max_sec": int(eta_max),
        "eta_label": _eta_label(eta_min, eta_max),
        "calibrated": calibrated,
        "step_away_recommended": step_away,
        "step_away_note": note,
    }


def narrate_build_progress(target_dir, root=None):
    """T78 (§28): plain-English live build narration for the Studio feed.

    Reads the target tasks.json (done/pending/blocked counts + titles) and
    the .harness_runtime.json current overlay (target first, then root)
    and returns {active, completed_count, total_count,
    current_step_plain, milestone_updates, pacing_note, eta}. Pure stdlib,
    never raises; missing/corrupt files degrade to idle narration.
    """
    root_path = Path(root) if root is not None \
        else Path(__file__).resolve().parent
    target_path = Path(target_dir)
    (done, pending, _blocked, total, titles, done_titles,
     pending_titles) = _eta_tasks_counts(target_path)
    current = None
    for base in (target_path, root_path):
        try:
            raw = json.loads((base / ".harness_runtime.json")
                             .read_text(encoding="utf-8"))
        except Exception:
            continue
        if (isinstance(raw, dict) and isinstance(raw.get("current"), dict)
                and raw["current"].get("ticket_id")):
            current = raw["current"]
            break
    active = False
    if current is not None:
        status = str(current.get("status", "")).strip().lower()
        active = status not in _ETA_TERMINAL_STATUSES
    tid = str(current.get("ticket_id", "")) if current is not None else ""
    if active:
        title = sanitize_machine_facts(titles.get(tid, ""))
        title_text = ('"%s"' % title) if title else (tid or "the next piece")
        current_step_plain = (
            "Right now I am building %s (%s) - automated tests are running "
            "to prove each piece works before we move on." % (title_text, tid))
    elif pending > 0:
        next_title = (sanitize_machine_facts(pending_titles[0][1])
                      if pending_titles else "next in line")
        current_step_plain = (
            'The build is paused between pieces - the next planned piece is '
            '"%s"; automated tests verify every piece as it lands.'
            % next_title)
    else:
        current_step_plain = (
            "Nothing is being built right now - the workspace is idle and "
            "ready when you are.")
    milestone_updates = [
        'Finished "%s" (%s) - its tests passed and the piece is saved.'
        % (sanitize_machine_facts(done_title), done_tid)
        for done_tid, done_title in done_titles[-5:]
    ]
    eta = estimate_build_eta(target_dir, root=root)
    pacing_note = ("Real tested software is built one verified piece at a "
                   "time—feel free to ask me what I'm working on while it "
                   "builds.")
    if eta.get("calibrated") and eta.get("eta_label"):
        pacing_note += (" Current pace suggests %s remaining."
                        % eta["eta_label"])
    return {
        "active": active,
        "completed_count": done,
        "total_count": total,
        "current_step_plain": current_step_plain,
        "milestone_updates": milestone_updates,
        "pacing_note": pacing_note,
        "eta": eta,
    }


def live_build_context_block(target_dir, root=None):
    """T78 (§28): bounded <live_build_status> block for Studio chat.

    Renders the narrator's state so the user can ask "What are you doing
    right now?" mid-build without interrupting the queue; '' when no build
    is active. Pure stdlib, never raises.
    """
    try:
        if not Path(target_dir).is_dir():
            return ""
        data = narrate_build_progress(target_dir, root=root)
        if not data.get("active"):
            return ""
        eta = data.get("eta") or {}
        lines = ["<live_build_status>",
                 "Build in progress on this project folder.",
                 "Current step: " + str(data.get("current_step_plain", "")),
                 "Progress: %d of %d pieces verified."
                 % (data.get("completed_count", 0),
                    data.get("total_count", 0))]
        if eta.get("eta_label"):
            lines.append("Time estimate: " + str(eta["eta_label"]))
        if eta.get("step_away_note"):
            lines.append(str(eta["step_away_note"]))
        for milestone in data.get("milestone_updates", [])[-2:]:
            lines.append("Recently finished: " + str(milestone))
        lines.append("Answer the user's plain-English questions about the "
                     "build from this block only; never invent steps that "
                     "are not listed here.")
        lines.append("</live_build_status>")
        text = "\n".join(lines)
        if len(text) > _ETA_BLOCK_BOUND_SEC:
            text = (text[:_ETA_BLOCK_BOUND_SEC - 21]
                    + "\n</live_build_status>")
        return text
    except Exception:
        return ""


def save_chat_transcript(target_dir, messages):
    """T78 (§28): persist the Studio conversation in the target dir.

    Atomic write of .harness_chat_history.json, sanitized via
    sanitize_machine_facts and bounded to the most recent
    CHAT_HISTORY_MAX_TURNS turns; the conversation survives page reloads
    and stays available to models via the read-request protocol. Pure
    stdlib, never raises; False when nothing valid could be stored.
    """
    try:
        if not isinstance(messages, list) or not messages:
            return False
        path = Path(target_dir) / CHAT_HISTORY_FILE
        if not path.parent.is_dir():
            return False
        clean = []
        for message in messages[-CHAT_HISTORY_MAX_TURNS:]:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content")
            if role not in ("user", "assistant") or not isinstance(content,
                                                                    str):
                continue
            clean.append({"role": role,
                          "content": sanitize_machine_facts(content)[:4000]})
        if not clean:
            return False
        atomic_write_text(path, json.dumps({"messages": clean}, indent=2))
        return True
    except Exception:
        return False


def load_chat_transcript(target_dir):
    """T78 (§28): the stored transcript, or [] when missing/corrupt."""
    try:
        raw = json.loads((Path(target_dir) / CHAT_HISTORY_FILE)
                         .read_text(encoding="utf-8"))
    except Exception:
        return []
    messages = raw.get("messages") if isinstance(raw, dict) else None
    if not isinstance(messages, list):
        return []
    clean = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        if (message.get("role") not in ("user", "assistant")
                or not isinstance(message.get("content"), str)):
            continue
        clean.append({"role": message["role"], "content": message["content"]})
    return clean[-CHAT_HISTORY_MAX_TURNS:]


# ---------------------------------------------------------------------------
# T79 (§29): Stage-2 context distilling, the one-shot Stage-2 format-repair
# retry prompt & the rejected-reply diagnostics log.
# ---------------------------------------------------------------------------

_STAGE_REJECT_LOG_MAX_LINES = 200
_STAGE_REJECT_CLIP_HEAD = 150
_STAGE_REJECT_CLIP_TAIL = 150
_STAGE_DISTILL_MAX_CHARS = 12000
_STAGE_DISTILL_TAIL = 3000

STAGE2_REPAIR_NOTE = (
    "\n\nREPAIR NOTE: your previous Stage-2 reply did not produce a single "
    "valid ```json fenced manifest block. Output ONLY one ```json fenced "
    "block containing the tasks.json manifest object - no prose, no "
    "reasoning, no <think> blocks.")


def _bounded_plan_text(transcript):
    """T79 (§29): the bounded build-spec payload for the Stage 1/2 prompts.

    ``distill_approved_plan`` output is clipped to
    ``_STAGE_DISTILL_MAX_CHARS`` (head keeps Goal/Requirements, tail keeps
    the verbatim Agreed Specification, the boa clip separator accounted
    for in the exact budget); an empty distill - junk or zero-transcript
    callers - falls back to the raw transcript so the frozen adopt/
    empty-transcript prompt shape stays byte-identical. Never raises."""
    try:
        distilled = distill_approved_plan(transcript)
    except Exception:
        distilled = ""
    if not (isinstance(distilled, str) and distilled.strip()):
        return transcript
    if len(distilled) <= _STAGE_DISTILL_MAX_CHARS:
        return distilled
    head = (_STAGE_DISTILL_MAX_CHARS - _STAGE_DISTILL_TAIL
            - len(boa.MIDDLE_SEPARATOR))
    return boa.clip(distilled, head, _STAGE_DISTILL_TAIL)


def _log_stage_reject(target, stage, reason, reply) -> None:
    """T79 (§29): persist one sanitized JSONL diagnostic line for a
    rejected model reply under ``<target>/.harness_backups/
    stage_reject.log`` (gitignored via the .harness_backups/ pattern).

    Bounded to the last ``_STAGE_REJECT_LOG_MAX_LINES`` lines, appended
    atomically (atomic_write_text) and wrapped in a blanket never-raise
    guard - a diagnostics failure must never break the compile."""
    try:
        log_path = Path(target) / ".harness_backups" / "stage_reject.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        previous = ""
        if log_path.is_file():
            previous = log_path.read_text(encoding="utf-8")
        entry = json.dumps(
            {"ts": _stamp(), "stage": stage,
             "reason": boa.clip(str(reason), _STAGE_REJECT_CLIP_HEAD,
                                _STAGE_REJECT_CLIP_TAIL),
             "excerpt": boa.clip(
                 sanitize_machine_facts(str(reply)),
                 _STAGE_REJECT_CLIP_HEAD, _STAGE_REJECT_CLIP_TAIL)},
            ensure_ascii=False)
        lines = [ln for ln in previous.splitlines() if ln.strip()]
        lines.append(entry)
        atomic_write_text(log_path, "\n".join(
            lines[-_STAGE_REJECT_LOG_MAX_LINES:]) + "\n")
    except Exception:
        pass  # diagnostics never break the compile


def compile_project(cfg, transcript, target_dir, chat, run_cmd=None,
                    existing_context=None, custom_architecture=None,
                    layers=None, extra_blocks=""):
    """Run the 3-stage compile; return (ok, manifest|None, errors, written).

    chat(prompt) -> str is the injected LLM seam; run_cmd(cmd, cwd, timeout)
    -> (rc, out) is the injected collect-only seam (default: default_run_cmd).
    """
    errors = []
    written = []
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    if run_cmd is None:
        run_cmd = default_run_cmd
    timeout = _cmd_timeout(cfg)

    def _chat(prompt):
        # T64 (§14.17): every Stage 1-3 compile/retry LLM call respects
        # the §6.7 thermal soft/hard limits before it leaves the process.
        _guard_thermal(cfg)
        return chat(prompt)

    if existing_context is None:
        existing_context = load_existing_context(target)
    # §13.2: layered architecture rules ride along in every stage prompt;
    # custom_architecture="" forces the custom layer off (Studio checkbox).
    if layers is None:
        layers = _load_architecture_layers(target_dir)
    if custom_architecture is not None:
        layers = dict(layers)
        layers["custom"] = custom_architecture
    # T59 (§14.14): implicit table-stakes inference rides all three
    # stages; the target's VISION.md Explicit Non-Goals exclude rejected
    # categories.
    implicit_needs = infer_implicit_product_needs(
        _transcript_goal_text(transcript), load_vision_md(target_dir))
    # T60 (§14.15): the visual design spec is synthesized once (transcript
    # goal + target VISION.md non-goals) and rides all three stages;
    # headless or non-visual projects get an empty spec (no block).
    ui_design_spec = synthesize_ui_design_spec(
        _transcript_goal_text(transcript), load_vision_md(target_dir),
        implicit_needs=implicit_needs) or {}
    # T79 (§29): the bounded distilled build spec rides the Stage 1/2
    # prompts instead of the raw multi-turn transcript (which can balloon
    # past 170k tokens once workspace files were read during chat); goal
    # derivation above keeps the raw transcript, and an empty distill
    # falls back to the raw transcript (frozen adopt/empty shape).
    plan_text = _bounded_plan_text(transcript)

    # Stage 1 - ARCHITECTURE.md (T48: nested-fence-aware extraction; a
    # truncated reply never reaches the validator - plain-English guidance
    # instead of a raw section dump).
    raw = _chat(build_architecture_prompt(
        plan_text, existing_context=existing_context, layers=layers,
        implicit_needs=implicit_needs, ui_design_spec=ui_design_spec,
        extra_blocks=extra_blocks))
    arch, truncated = extract_architecture_md(raw)
    existing_md = ""
    if isinstance(existing_context, dict):
        existing_md = str(existing_context.get("architecture_md") or "")
    if arch is None:
        _log_stage_reject(target, "stage 1",
                          "reply contained no markdown block or section "
                          "headings", raw)
        return (False, None,
                ["stage 1: the model's reply did not contain the required "
                 "```markdown block or '## ' section headings. Try "
                 "building again, or simplify the spec so the model can "
                 "return the document in one fenced block."], written)
    if truncated:
        _log_stage_reject(target, "stage 1",
                          "reply was truncated before completion", raw)
        return (False, None,
                ["stage 1: the model's response was cut off before it could "
                 "finish. Try a smaller spec, or raise the output limit "
                 "(stage1_max_tokens in harness_config.json, or the model "
                 "server's -n/--predict setting)."], written)
    arch_errors = validate_architecture_md(arch)
    if existing_md.strip() and _missing_section_only(arch_errors):
        # T57 (§14.12): targeted section amendments - the model emitted only
        # the sections it added or updated; merge them into the existing
        # document instead of failing. The merged result is adopted only
        # when it validates cleanly; the T56 heading-repair retry below
        # remains the final fallback.
        merged = merge_architecture_amendments(existing_md, arch)
        if not validate_architecture_md(merged):
            arch, arch_errors = merged, []
    section_logged = False
    if _missing_section_only(arch_errors):
        # T56 (§14.10): one automatic heading-repair retry - name the
        # exact missing sections and re-ask; the retry replaces the
        # document only when it validates cleanly. Empty/mixed errors are
        # content issues and never retry.
        # T79 (§29): the rejected reply logs at the trigger, and a failed
        # repair reply logs its own entry.
        _log_stage_reject(target, "stage 1", "; ".join(arch_errors), raw)
        section_logged = True
        missing = [e[len(_MISSING_SECTION_PREFIX):-1]
                   for e in arch_errors
                   if e.startswith(_MISSING_SECTION_PREFIX)]
        repair_prompt = (
            build_architecture_prompt(
                plan_text, existing_context=existing_context,
                layers=layers, implicit_needs=implicit_needs,
                ui_design_spec=ui_design_spec,
                extra_blocks=extra_blocks)
            + "\n\nREPAIR NOTE: your previous ARCHITECTURE.md reply was "
              "missing these required section headings: "
              + ", ".join(missing)
              + ". Return the ENTIRE document again with every one of the "
                "six section headings included verbatim.")
        try:
            raw2 = _chat(repair_prompt)
        except Exception:
            raw2 = None  # best-effort: a seam failure degrades to the
            # original stage-1 errors instead of crashing the compile.
        if raw2 is not None:
            arch2, truncated2 = extract_architecture_md(raw2)
            if arch2 is not None and not truncated2:
                retry_errors = validate_architecture_md(arch2)
                if not retry_errors:
                    arch, arch_errors = arch2, []
                else:
                    _log_stage_reject(target, "stage 1",
                                      "; ".join(retry_errors), raw2)
            else:
                _log_stage_reject(target, "stage 1",
                                  "repair reply was unusable", raw2)
    if arch_errors:
        if not section_logged:
            _log_stage_reject(target, "stage 1", "; ".join(arch_errors),
                              raw)
        return (False, None,
                [f"stage 1: {e}" for e in arch_errors]
                + ["stage 1: the document arrived complete but some required "
                   "sections are missing - try building again, or name the "
                   "six sections explicitly in the chat."], written)
    # T65 (§14.18): sanitize machine-fact literals out of the generated
    # document so raw home paths/secrets can never ride the blueprint
    # branch into the §15.4 merge hygiene gate. compile_project_continuation
    # delegates here, so one change covers both compile paths.
    arch = sanitize_machine_facts(arch)
    (target / "ARCHITECTURE.md").write_text(
        arch.rstrip("\n") + "\n", encoding="utf-8")
    written.append("ARCHITECTURE.md")

    # Stage 2 - tasks.json (T79 §29: the bounded distilled spec rides the
    # prompt; a rejected reply gets exactly one format-repair retry before
    # the stage error surfaces, and every rejected reply is logged).
    tasks_prompt = build_tasks_prompt(
        arch, plan_text, existing_context=existing_context,
        layers=layers, implicit_needs=implicit_needs,
        ui_design_spec=ui_design_spec, test_cap=_ticket_test_cap(cfg))
    raw = _chat(tasks_prompt)
    manifest = extract_fenced_json(raw)
    manifest_errors = []
    if manifest is None:
        _log_stage_reject(target, "stage 2",
                          "reply contained no valid json manifest object",
                          raw)
    if manifest is not None:
        # T72 (§22): id collisions never revert stage 2 - invalid/duplicate
        # model ids are reassigned before the validators run.
        manifest = config.normalize_manifest_ticket_ids(
            manifest, existing_ids=_manifest_prior_ids(existing_context))
        manifest_errors = validate_project_manifest(manifest)
        if manifest_errors:
            _log_stage_reject(target, "stage 2",
                              "; ".join(manifest_errors), raw)
    if manifest is None or manifest_errors:
        # T79 (§29): one bounded format-repair retry - mirroring the T56
        # heading repair and the T64 stage-3 repair - spelling the output
        # contract out; the retry replaces the result only when it
        # validates cleanly.
        try:
            raw2 = _chat(tasks_prompt + STAGE2_REPAIR_NOTE)
        except Exception:
            raw2 = None  # best-effort: a seam failure degrades to the
            # original stage-2 errors instead of crashing the compile.
        if raw2 is not None:
            retry_manifest = extract_fenced_json(raw2)
            if retry_manifest is None:
                _log_stage_reject(target, "stage 2",
                                  "reply contained no valid json manifest "
                                  "object", raw2)
            else:
                retry_manifest = config.normalize_manifest_ticket_ids(
                    retry_manifest,
                    existing_ids=_manifest_prior_ids(existing_context))
                retry_errors = validate_project_manifest(retry_manifest)
                if retry_errors:
                    _log_stage_reject(target, "stage 2",
                                      "; ".join(retry_errors), raw2)
                else:
                    manifest, manifest_errors = retry_manifest, []
        if manifest is None:
            return (False, None,
                    ["stage 2: model reply contains no valid ```json block"],
                    written)
        if manifest_errors:
            return (False, None,
                    [f"stage 2: {e}" for e in manifest_errors], written)
    _atomic_write_json(target / "tasks.json", manifest)
    written.append("tasks.json")

    # Stage 3 - tests/test_*.py (written, collect-checked, reverted on failure)
    tests_prompt = build_tests_prompt(
        arch, manifest, existing_context=existing_context, layers=layers,
        implicit_needs=implicit_needs, ui_design_spec=ui_design_spec,
        test_cap=_ticket_test_cap(cfg))
    raw = _chat(tests_prompt)
    last_raw = raw
    blocks = extract_file_blocks(raw)
    if not blocks:
        # T64 (§14.17): one-shot format-repair retry - mirroring the T56
        # §14.10 heading repair - a model that wrapped the tests in
        # markdown fences instead of <file path="tests/..."> XML blocks
        # gets exactly one corrective re-ask with the output contract
        # spelled out verbatim.
        _log_stage_reject(target, "stage 3",
                          "reply contained no <file path=...> blocks", raw)
        repair_prompt = (
            tests_prompt
            + "\n\nREPAIR NOTE: your previous Stage-3 reply contained no "
              "<file path=\"tests/test_xxx.py\">...</file> blocks. Output "
              "ONLY <file path=\"tests/test_xxx.py\">...</file> XML blocks "
              "(no markdown fences).")
        try:
            raw2 = _chat(repair_prompt)
        except Exception:
            raw2 = None  # best-effort: a seam failure degrades to the
            # original stage-3 errors instead of crashing the compile.
        if raw2 is not None:
            retry_blocks = extract_file_blocks(raw2)
            if retry_blocks:
                blocks = retry_blocks
                last_raw = raw2
            else:
                _log_stage_reject(target, "stage 3",
                                  "repair reply contained no <file "
                                  "path=...> blocks", raw2)
    if not blocks and existing_context:
        # T64 (§14.17): existing-tests continuation fallback - when
        # continuing an existing project and Stage 3 still produced no
        # new <file> blocks, the manifest's verify_cmd test files may
        # already exist on disk from the previous compile; when they
        # collect cleanly the suite is preserved untouched and the
        # compile succeeds instead of failing Stage 3.
        if _existing_suite_collect_ok(cfg, manifest, target, run_cmd, timeout):
            return True, manifest, [], written
    if not blocks:
        return (False, manifest,
                ["stage 3: model reply contains no <file path=...> blocks"],
                written)
    # T64 (§14.17): one-shot validate_test_source repair retry - hygiene
    # or safety findings (root-path literals, sleep(), secret tokens) go
    # back to the model verbatim so it rewrites the offending file(s)
    # with tmp_path / synthetic concatenation instead of failing.
    block_errors = {rel: validate_test_source(content)
                    for rel, content in blocks.items()}
    offenders = {rel: errs for rel, errs in block_errors.items() if errs}
    if offenders:
        _log_stage_reject(
            target, "stage 3",
            "; ".join("%s: %s" % (rel, err)
                      for rel, errs in sorted(offenders.items())
                      for err in errs),
            last_raw)
        repair_lines = "\n".join(
            "- %s: %s" % (rel, "; ".join(errs))
            for rel, errs in sorted(offenders.items()))
        repair_prompt = (
            tests_prompt
            + "\n\nREPAIR NOTE: your previous Stage-3 reply failed test "
              "validation:\n" + repair_lines
            + "\nRewrite ONLY the offending file(s) above as <file "
              "path=\"tests/test_xxx.py\">...</file> XML blocks (no "
              "markdown fences), fixing every error listed (use the "
              "tmp_path fixture; build fixture strings by concatenation; "
              "never sleep()).")
        try:
            raw2 = _chat(repair_prompt)
        except Exception:
            raw2 = None  # best-effort: keep the original validation errors
        if raw2 is not None:
            retry_blocks = extract_file_blocks(raw2)
            for rel in list(offenders):
                content2 = retry_blocks.get(rel)
                if content2 is not None:
                    retry_errors = validate_test_source(content2)
                    if not retry_errors:
                        blocks[rel] = content2
                        del block_errors[rel]
                    else:
                        _log_stage_reject(
                            target, "stage 3",
                            "%s: %s" % (rel, "; ".join(retry_errors)),
                            raw2)
    stage3_written = []
    for rel, content in blocks.items():
        source_errors = block_errors.get(rel) or []
        if source_errors:
            errors.append(f"stage 3: {rel}: " + "; ".join(source_errors))
            continue
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        stage3_written.append(rel)
    if stage3_written:
        cmd = _collect_command(cfg) + " " + " ".join(sorted(stage3_written))
        cmd = normalize_verify_cmd(cmd, str(target))
        # T63 (§14.16): brand-new non-tests scope modules get temporary
        # empty stubs so top-level imports in the red tests collect
        # cleanly; every stub is removed in finally before returning.
        stubs = _brand_new_scope_stubs(manifest, target)
        try:
            rc, out = run_cmd(cmd, str(target), timeout)
        finally:
            for stub in stubs:
                stub.unlink(missing_ok=True)
        if rc != 0:
            for rel in stage3_written:
                try:
                    (target / rel).unlink()
                except OSError:
                    pass
            errors.append(
                f"stage 3: pytest --collect-only failed (rc={rc}): "
                + out.strip()[-400:])
            _log_stage_reject(target, "stage 3",
                              f"pytest --collect-only failed (rc={rc})",
                              last_raw)
            return False, manifest, errors, written
    if errors:
        return False, manifest, errors, written
    written.extend(sorted(stage3_written))
    return True, manifest, errors, written


# --- T92 (§42): Studio chat context compaction ------------------------------

# Deterministic compaction of a long Studio chat transcript before the
# first planner dispatch: the system prompt, the latest <spec> /
# <vision_update> messages, and the most recent keep_recent non-system
# messages stay verbatim; older turns and bulky <workspace_read_result>
# dumps fold into one deterministic recap note so a long brainstorm can
# never blow the VRAM context budget. Pure function - never raises, the
# input list is never mutated. The T79 bounded-distill functions above
# are untouched.
COMPACT_MAX_CHARS = 14000
COMPACT_KEEP_RECENT = 6
COMPACT_BULKY_DUMP_CHARS = 1500
COMPACT_RECAP_MARKER = "[Compacted earlier session recap]"


def compact_studio_history(messages, max_chars=COMPACT_MAX_CHARS,
                           keep_recent=COMPACT_KEEP_RECENT):
    """Fold older Studio turns into one deterministic recap note.

    When the total message characters (system prompt included) exceed
    ``max_chars``: every system message is preserved verbatim, the latest
    ``<spec>`` and ``<vision_update>`` messages survive even when older
    than the window, the most recent ``keep_recent`` non-system messages
    stay verbatim (minus bulky ``<workspace_read_result>`` dumps over
    ``COMPACT_BULKY_DUMP_CHARS``, which fold even inside the window), and
    everything else folds into a single ``COMPACT_RECAP_MARKER`` system
    note placed after the last original system message. Total function:
    garbage in, graceful out; never raises.
    """
    if not isinstance(messages, list):
        return []
    try:
        keep = max(0, int(keep_recent))
    except Exception:
        return list(messages)
    total = 0
    for m in messages:
        if isinstance(m, dict):
            content = m.get("content")
            if isinstance(content, str):
                total += len(content)
    if total <= max_chars:
        return list(messages)
    non_system = [i for i, m in enumerate(messages)
                  if not (isinstance(m, dict) and m.get("role") == "system")]
    keep_idx = set(non_system[-keep:]) if keep else set()
    latest_spec = None
    latest_vision = None
    for i in reversed(non_system):
        m = messages[i]
        content = m.get("content") if isinstance(m, dict) else None
        content = content if isinstance(content, str) else ""
        if latest_spec is None and "<spec>" in content:
            latest_spec = i
        if latest_vision is None and "<vision_update>" in content:
            latest_vision = i
    preserve_idx = ({latest_spec} | {latest_vision}) - {None}
    fold = set()
    for i in non_system:
        m = messages[i]
        content = m.get("content") if isinstance(m, dict) else None
        content = content if isinstance(content, str) else ""
        bulky = ("<workspace_read_result>" in content
                 and len(content) > COMPACT_BULKY_DUMP_CHARS)
        if i in keep_idx and not bulky:
            continue
        if i in preserve_idx:
            continue
        fold.add(i)
    if not fold:
        return list(messages)
    systems = [m for m in messages
               if isinstance(m, dict) and m.get("role") == "system"]
    recap = {"role": "system",
             "content": ("%s %d earlier Studio turns folded to keep the "
                         "VRAM context fast."
                         % (COMPACT_RECAP_MARKER, len(fold)))}
    out = list(systems)
    out.append(recap)
    for i, m in enumerate(messages):
        if i in fold:
            continue
        if isinstance(m, dict) and m.get("role") == "system":
            continue  # already emitted above (the recap rides after them)
        out.append(m)
    return out

# ---------------------------------------------------------------------------
# T93 (§43): Cross-project user preferences memory - an opt-in
# user_preferences.md at the harness root that Studio remembers across
# new projects: load/save/remember IO + the "remember that I prefer ..."
# statement extractor + the bounded [User Preferences] prompt block.
# Mirrors the T74 profile trio's sanitization/capping/atomicity discipline
# (sanitize_machine_facts + _cap_profile_lines + atomic_write_text), but
# is opt-in by design: no scaffold fallback - the block never rides a
# prompt without real content, so the frozen target_path=None Studio
# shape stays byte-identical while the document is absent.
# ---------------------------------------------------------------------------

USER_PREFERENCES_FILE = "user_preferences.md"
USER_PREFERENCES_MAX_LINES = 40
USER_PREFERENCES_BLOCK_MAX_CHARS = 2000
_PREFERENCE_CLAUSE_MAX_CHARS = 300
_PREFERENCE_RE = re.compile(
    r"\bremember\b(?:\s+that|\s*:)?\s+i\s+prefer\b\s*:?\s*(.+)",
    re.IGNORECASE)


def user_preferences_path(root, file_name=None):
    """T93 (§43): the cross-project preferences document path. An
    empty/invalid file_name degrades to the default ``user_preferences.md``
    under ``root``; absolute file names are honored as-is by Path join
    semantics. Pure; the callers guard the IO."""
    name = (file_name if isinstance(file_name, str) and file_name.strip()
            else USER_PREFERENCES_FILE)
    return Path(str(root or "")) / name.strip()


def load_user_preferences(root, file_name=None):
    """T93 (§43): the cross-project preferences document as sanitized
    markdown, or '' when it is missing/unreadable/whitespace-only.
    Opt-in by design: no scaffold fallback - the [User Preferences]
    block never rides a prompt without real content. Never raises."""
    try:
        root_text = _profile_root_text(root)
        if not root_text:
            return ""
        root_path = Path(root_text)
        if not root_path.is_dir():
            return ""
        pref_file = user_preferences_path(root_path, file_name)
        if not pref_file.is_file():
            return ""
        text = sanitize_machine_facts(
            pref_file.read_text(encoding="utf-8"))
        return text if text.strip() else ""
    except Exception:
        return ""


def save_user_preferences(root, content, file_name=None):
    """T93 (§43): atomically persist the cross-project preferences
    document - sanitized through sanitize_machine_facts, capped at
    USER_PREFERENCES_MAX_LINES and normalized to a trailing newline
    before atomic_write_text. Returns False - never raises - on
    non-string content or any I/O failure."""
    if not isinstance(content, str):
        return False
    try:
        root_text = _profile_root_text(root)
        if not root_text:
            return False
        root_path = Path(root_text)
        if not root_path.is_dir():
            return False
        body = _cap_profile_lines(sanitize_machine_facts(content),
                                  USER_PREFERENCES_MAX_LINES)
        if not body.endswith("\n"):
            body += "\n"
        atomic_write_text(user_preferences_path(root_path, file_name), body)
        return True
    except Exception:
        return False


def remember_user_preference(root, clause, file_name=None):
    """T93 (§43): append one normalized preference bullet to the
    cross-project preferences document. The clause is whitespace-
    normalized + clause-capped and sanitized; the document is created
    with a minimal ``# User Preferences`` header when missing; an
    existing case-insensitive duplicate bullet is a no-op. Sanitized +
    capped + atomic like save_user_preferences. Returns True only when
    the document actually changed; False for empty/wordless clauses and
    any I/O failure. Never raises."""
    normalized = clause if isinstance(clause, str) else ""
    normalized = " ".join(normalized.split())
    if not normalized or not re.search(r"\w", normalized):
        return False
    if len(normalized) > _PREFERENCE_CLAUSE_MAX_CHARS:
        normalized = normalized[:_PREFERENCE_CLAUSE_MAX_CHARS].rstrip()
    try:
        root_text = _profile_root_text(root)
        if not root_text:
            return False
        root_path = Path(root_text)
        if not root_path.is_dir():
            return False
        pref_file = user_preferences_path(root_path, file_name)
        existing = ""
        if pref_file.is_file():
            existing = pref_file.read_text(encoding="utf-8")
        existing = sanitize_machine_facts(existing)
        bullet = "- " + sanitize_machine_facts(normalized)
        if bullet.casefold() in [ln.strip().casefold()
                                 for ln in existing.split("\n")]:
            return False  # duplicate - nothing new to record
        if existing.strip():
            updated = existing.rstrip("\n") + "\n" + bullet + "\n"
        else:
            updated = "# User Preferences\n\n" + bullet + "\n"
        updated = _cap_profile_lines(updated, USER_PREFERENCES_MAX_LINES)
        atomic_write_text(pref_file, updated)
        return True
    except Exception:
        return False


def extract_preference_statement(user_message):
    """T93 (§43): the clause of a "remember that I prefer ..." style
    statement - the three trigger variants ("remember that I prefer",
    "remember: I prefer", "remember I prefer") match case-insensitively;
    the clause stops at the first line break and is whitespace-
    normalized. Returns None for non-triggers, clause-less messages and
    clauses without word characters. Pure; never raises."""
    if not isinstance(user_message, str):
        return None
    match = _PREFERENCE_RE.search(user_message)
    if match is None:
        return None
    clause = " ".join(match.group(1).split())
    if not re.search(r"\w", clause):
        return None
    return clause


def user_preferences_context_block(root,
                                   max_chars=USER_PREFERENCES_BLOCK_MAX_CHARS,
                                   file_name=None):
    """T93 (§43): the bounded [User Preferences] prompt block for the
    cross-project memory - the "[User Preferences]" header line plus the
    sanitized document body hard-sliced to max_chars (the T88 user-guide
    slice precedent). '' when the document is missing, unreadable or
    whitespace-only, so the frozen target_path=None Studio prompt shape
    never sees it without a document. Never raises."""
    try:
        text = load_user_preferences(root, file_name)
        if not text.strip():
            return ""
        return "[User Preferences]\n" + text.strip()[:max_chars]
    except Exception:
        return ""
