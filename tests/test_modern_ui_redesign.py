"""Two-step TDD suite for T96 (ARCHITECTURE.md §46, HARNESS_ARCHITECTURE.md
§55) - committed red up-front; stays red until the calm, modern dark-slate
dashboard redesign & beginner-friendly progressive disclosure lands.

Static checks over ui/styles.css + ui/index.html + dashboard.index_html()
only - no server, no network, no sleeps (BASE_ARCHITECTURE.md §2). The
frozen suites (tests/test_dashboard_ui_integrity.py,
tests/test_dashboard_ux.py, tests/test_i18n_and_analytics.py,
tests/test_workflow_ux_polish.py, tests/test_ui_split_and_task_archive.py)
stay untouched by this file; every DOM id, onclick handler, data-i18n key,
form input name and API route pinned there survives the redesign, and the
visual_qa.WALKTHROUGH_STEPS selectors stay clickable.
"""
import json
import re
from pathlib import Path

import config
import dashboard
import visual_qa
import write_guard

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"

# --- the calm dark-slate design-token contract (ARCHITECTURE.md §46) -------

REQUIRED_TOKENS = (
    "--bg-canvas", "--bg-surface", "--bg-elevated", "--border-subtle",
    "--text-primary", "--text-secondary", "--accent-primary",
    "--status-ok", "--status-warn", "--status-err",
)

# Every element id frozen by the T24-T95 UI passes + the GUI Tester pilot.
FROZEN_IDS = (
    # header
    "btn-monitor", "btn-architect", "btn-visual-qa", "lang-select",
    "user-profile-details", "user-profile-select", "user-profile-view",
    "user-profile-save", "user-preferences-details",
    "user-preferences-view", "user-preferences-save", "reload-studio-btn",
    # monitor
    "status-banner", "tab-monitor", "gpu", "merge-card", "merge-list",
    "merge-confirm", "merge-confirm-text", "undo-wrap", "undo-merge-btn",
    "checkpoint-wrap", "restore-checkpoint-btn", "checkpoint-confirm",
    "undo-confirm", "merge-output", "hygiene-output", "merge-test-cmd",
    "report-card", "report", "morning-prompt-box", "analytics-card",
    "analytics-grid", "readiness-card", "readiness-score", "ticket-summary",
    "show-completed", "ticket-search", "tasks", "runner-btn", "queue-list",
    "commits", "advanced", "cutoff-time", "no-cutoff-toggle",
    "tries-per-temp", "rounds-max", "expansion-enabled", "polish-only-toggle",
    "stop-confirm", "runtime-output", "stop-btn", "stop-all-btn",
    "doctor-btn", "doctor-output", "logs-panel", "log-name", "log-lines",
    "log-tail", "config",
    # architect studio
    "tab-architect", "studio-mode-toggle", "generate-plan-btn",
    "batch-prompts-btn", "chat-confirm", "chat-messages", "consensus-notice",
    "studio-approval-banner", "build-narration-banner", "studio-plan-card",
    "plan-goal", "plan-files", "plan-tests", "plan-badge-folder",
    "plan-badge-mode", "plan-badge-tasks", "revise-plan-btn",
    "approve-plan-btn", "batch-prompts-panel", "batch-prompts-list",
    "batch-prompts-output", "batch-prompts-queue-btn", "chat-thinking",
    "chat-role", "chat-input", "chat-send", "vision-drawer", "vision-text",
    "vision-load-btn", "vision-save-btn", "vision-output", "compile-mode",
    "compile-target", "self-badge", "compile-btn", "publish-blueprints-btn",
    "compile-output", "adopt-btn", "adopt-output", "format-prompt-btn",
    "format-prompt-output", "custom-arch-block", "custom-arch",
    "custom-arch-apply", "custom-arch-output", "expand-scope-input",
    "expand-scope-target", "expand-scope-btn", "expand-scope-output",
    "pre-release-audit-target", "pre-release-audit-btn",
    "pre-release-audit-autofix-btn", "pre-release-audit-output",
    "queue-name", "queue-path", "queue-priority", "queue-run-now",
    "queue-btn", "queue-output",
    # GUI tester + safety modal
    "tab-visualqa", "visual-qa-run", "visual-qa-stop", "visual-qa-status",
    "visual-qa-viewport", "visual-qa-screenshot", "visual-qa-cursor",
    "visual-qa-caption", "visual-qa-prompt-box", "write-guard-modal",
    "write-guard-modal-text",
)

# Every inline handler wired in the markup by the frozen UI passes.
FROZEN_HANDLERS = (
    "switchTab", "applyLanguage", "loadUserProfile", "saveUserProfile",
    "loadUserPreferences", "saveUserPreferences", "reloadStudio", "doMerge",
    "cancelMergeConfirm", "askUndoMergeConfirm", "askRestoreCheckpointConfirm",
    "doRestoreCheckpoint", "cancelRestoreCheckpointConfirm", "doUndoMerge",
    "cancelUndoMergeConfirm", "checkRepoHygiene", "toggleNoCutoff",
    "saveExpansion", "togglePolish", "saveSchedule", "saveTries",
    "askStopConfirm", "stopAllAndUnload", "doStopAfterCurrent",
    "cancelStopConfirm", "checkSystemSetup", "loadLogs", "toggleStudioMode",
    "generatePlanSummary", "askClearChatConfirm", "openBatchPrompts",
    "doClearChat", "cancelClearChat", "approvePlan", "revisePlan",
    "queueBatchPrompts", "sendChat", "loadVision", "saveVision",
    "detectSelfTarget", "compileProject", "publishBlueprints", "adoptProject",
    "formatPrompt", "loadCustomRules", "saveCustomRules", "expandProjectScope",
    "runPreReleaseAudit", "preReleaseAuditAutoFix", "enqueueProject",
    "startQueueRunner", "toggleShowCompleted", "filterTickets", "runVisualQa",
    "stopVisualQa", "copyVisualQaPrompt", "sendVisualQaToStudio",
    "sendToExpandScope", "copyMorningPrompt", "refreshHealthScore",
    "dismissWriteGuard",
)


def _css():
    return (UI_DIR / "styles.css").read_text(encoding="utf-8")


def _html():
    return dashboard.index_html()


def _script():
    m = re.search(r"<script>(.*?)</script>", _html(), re.DOTALL)
    assert m, "index_html() must keep exactly one inline <script> block"
    return m.group(1)


def _tokens():
    css = _css()
    m = re.search(r":root\s*\{(.*?)\}", css, re.DOTALL)
    assert m, ":root design-token block missing from ui/styles.css"
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", m.group(1)))


def _token(name):
    tokens = _tokens()
    assert name in tokens, "design token %s missing from :root" % name
    return tokens[name].strip()


def _button_tag(html, element_id):
    m = re.search(r'<button[^>]*id="%s"[^>]*>' % re.escape(element_id), html)
    assert m, "button #%s not found" % element_id
    return m.group(0)


# ---------------------------------------------------------------------------
# A. dark-slate design tokens
# ---------------------------------------------------------------------------

def test_design_tokens_defined():
    tokens = _tokens()
    missing = [t for t in REQUIRED_TOKENS if t not in tokens]
    assert not missing, "design tokens missing: %s" % missing


def test_legacy_aliases_keep_resolving():
    # T24-T95 rules + inline var() references keep resolving through the
    # alias remap, so no frozen consumer ever breaks.
    tokens = _tokens()
    for alias in ("--bg", "--panel", "--panel-2", "--border", "--text",
                  "--muted", "--accent", "--green", "--red", "--yellow",
                  "--mono", "--sans"):
        assert alias in tokens, "legacy alias %s dropped" % alias


def test_no_pure_black_or_pure_white_glare():
    for name in ("--bg-canvas", "--bg-surface", "--bg-elevated",
                 "--text-primary"):
        value = _token(name).lower()
        assert value not in ("#000000", "#000", "#ffffff", "#fff"), (
            "%s must stay a calm dark-slate tone, not pure glare: %s"
            % (name, value))


# ---------------------------------------------------------------------------
# B. clear action hierarchy + button ergonomics
# ---------------------------------------------------------------------------

def test_button_hierarchy_rules_present():
    css = _css()
    assert re.search(r"button\.primary\s*\{[^}]*background:\s*"
                     r"var\(--accent-primary\)", css), (
        "primary CTAs must use the solid high-contrast accent token")
    assert re.search(r"button\.secondary\s*\{[^}]*border:", css), (
        "secondary actions must stay subtle bordered buttons")
    assert re.search(r"\.secondary\.danger\s*\{[^}]*var\(--status-err\)",
                     css), "destructive actions need muted danger styling"


def test_primary_ctas_and_destructive_actions_classified():
    html = _html()
    for button_id in ("compile-btn", "approve-plan-btn", "queue-btn",
                      "chat-send", "expand-scope-btn", "pre-release-audit-btn",
                      "visual-qa-run"):
        tag = _button_tag(html, button_id)
        assert "primary" in tag, "#%s must read as a primary CTA" % button_id
    for button_id in ("stop-btn", "stop-all-btn", "undo-merge-btn",
                      "restore-checkpoint-btn"):
        tag = _button_tag(html, button_id)
        assert "secondary" in tag and "danger" in tag, (
            "#%s must carry the muted danger styling" % button_id)
        assert "primary" not in tag, (
            "#%s must never read as a primary CTA" % button_id)


def test_button_click_targets_and_press_feedback():
    css = _css()
    assert "min-height: 38px" in css, (
        "buttons need comfortable click targets (36px-40px band)")
    assert re.search(r"button:not\(:disabled\):active\s*\{[^}]*"
                     r"translateY\(1px\)", css), (
        "buttons need tactile :active press feedback")
    assert re.search(r"button:disabled\s*\{[^}]*opacity:\s*0\.5[^}]*"
                     r"cursor:\s*not-allowed", css), (
        "disabled buttons need a clear opacity + not-allowed cursor")


def test_focus_visible_outline_across_controls():
    css = _css()
    assert re.search(r"button:focus-visible[^{]*\{[^}]*"
                     r"outline:\s*2px solid var\(--accent-primary\)[^}]*"
                     r"outline-offset:\s*2px", css, re.DOTALL), (
        "buttons/inputs/tabs/summaries need the consistent focus-visible "
        "outline")
    for selector in ("input:focus-visible", "select:focus-visible",
                     "textarea:focus-visible", "summary:focus-visible"):
        assert selector in css, "focus-visible missing for %s" % selector


def test_reduced_motion_suppresses_motion():
    css = _css()
    idx = css.find("@media (prefers-reduced-motion: reduce)")
    assert idx != -1, "prefers-reduced-motion block missing"
    window = css[idx:idx + 500]
    assert "transition-duration" in window and "animation" in window, (
        "reduced motion must cleanly suppress transitions + animations")


def test_active_tab_is_unmistakable():
    css = _css()
    assert re.search(r"\.tabs button\.active\s*\{[^}]*var\(--bg-elevated\)"
                     r"[^}]*var\(--accent-primary\)", css, re.DOTALL), (
        "the active workspace tab needs an elevated surface + accent "
        "indicator")


# ---------------------------------------------------------------------------
# C. structured grid, card rhythm & progressive disclosure
# ---------------------------------------------------------------------------

def test_monitor_grid_two_column_desktop_one_column_narrow():
    css = _css()
    assert ".monitor-grid" in css, "responsive workspace grid missing"
    idx = css.find("@media (min-width: 1200px)")
    assert idx != -1, "desktop grid breakpoint missing"
    wide = css[idx:idx + 400]
    assert ".monitor-grid" in wide and "repeat(2" in wide, (
        "the grid must be 2 columns on >= 1200px desktops")
    idx = css.find("@media (max-width: 900px)")
    assert idx != -1, "narrow breakpoint missing"
    narrow = css[idx:idx + 600]
    assert ".monitor-grid" in narrow and "1fr" in narrow, (
        "the grid must fall back to a single column below 900px")


def test_monitor_grid_wrapper_preserves_dom_order():
    html = _html()
    assert '<div class="monitor-grid">' in html, (
        "the Monitor workspace cards must live in the responsive grid")
    assert html.index('id="tab-monitor"') < html.index(
        '<div class="monitor-grid">')
    order = [html.index(x) for x in ('id="report-card"', 'id="tasks"',
                                     'id="queue-list"')]
    assert order == sorted(order), (
        "the T27 Monitor information-architecture order must survive")


def test_card_rhythm_and_tabular_numbers():
    css = _css()
    assert re.search(r"\.card\s*\{[^}]*border-radius:\s*12px", css), (
        "cards need the crisp 12px radius")
    assert re.search(r"\.card\s*\{[^}]*padding:\s*2[0-4]px", css), (
        "cards need generous 20px-24px padding")
    assert "tabular-nums" in css, (
        "GPU temperature / memory / progress / ETA numbers must be "
        "tabular monospace")


def test_diagnostics_are_collapsible_drawers():
    html = _html()
    for card_id in ("report-card", "analytics-card", "readiness-card"):
        m = re.search(r'<details[^>]*id="%s"[^>]*>(.*?)</details>'
                      % re.escape(card_id), html, re.DOTALL)
        assert m, "#%s must be a collapsible <details> disclosure drawer" \
            % card_id
        assert "<summary" in m.group(1), (
            "#%s drawer needs a <summary> disclosure header" % card_id)


def test_primary_action_cards_stay_visible():
    # Beginners must immediately see the main next step: the Finished
    # Builds card stays a plain visible section, not a collapsed drawer.
    html = _html()
    assert re.search(r'<section[^>]*id="merge-card"', html), (
        "#merge-card must stay a visible section")


# ---------------------------------------------------------------------------
# D. zero-regression DOM & wiring preservation (hard constraint)
# ---------------------------------------------------------------------------

def test_frozen_dom_ids_preserved():
    html = _html()
    missing = [i for i in FROZEN_IDS if ('id="%s"' % i) not in html]
    assert not missing, "frozen ids lost: %s" % missing


def test_frozen_inline_handlers_preserved_and_defined():
    html = _html()
    script = _script()
    missing_markup = [h for h in FROZEN_HANDLERS if ("%s(" % h) not in html]
    assert not missing_markup, "frozen handlers dropped from markup: %s" \
        % missing_markup
    missing_def = [h for h in FROZEN_HANDLERS
                   if ("function %s(" % h) not in script]
    assert not missing_def, "frozen handlers undefined in the script: %s" \
        % missing_def


def test_frozen_data_i18n_keys_resolve_in_all_languages():
    html = _html()
    keys = set(re.findall(r'data-i18n="([^"]+)"', html))
    placeholders = set(re.findall(r'data-i18n-ph="([^"]+)"', html))
    assert keys and placeholders
    for lang in ("en", "de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        bad = sorted(k for k in (keys | placeholders) if k not in table)
        assert not bad, "i18n keys missing in %s: %s" % (lang, bad)
    # the beginner-facing label inventory survives the redesign
    for key in ("tab_monitor", "tab_architect", "tab_visualqa", "purpose",
                "finished_builds", "morning_report", "analytics_title",
                "readiness_title", "your_tasks", "run_now_btn",
                "stop_all_unload", "add_to_queue", "build_project_files",
                "approve_plan_reset", "gui_tester"):
        assert key in keys, "frozen i18n key dropped: %s" % key


def test_visual_qa_walkthrough_selectors_survive():
    html = _html()
    for step in visual_qa.WALKTHROUGH_STEPS:
        selector = step["selector"]
        assert selector.startswith("#"), step
        assert ('id="%s"' % selector[1:]) in html, (
            "GUI Tester step #%s lost its selector %s" % (step["id"],
                                                          selector))


def test_assembled_page_stays_single_script_and_token_free():
    html = _html()
    assert html.count("<script>") == 1
    assert html.count("</script>") == 1
    assert "<link" not in html and "<script src" not in html
    for token in ("__UI_STYLES__", "__UI_SCRIPT__", "__I18N_CATALOG__"):
        assert token not in html, "placeholder %s leaked into the page" % token
    assert _css() in html, "the stylesheet bytes must stay embedded"


def test_api_route_literals_stay_registered():
    src = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    for route in ('"/api/state"', '"/api/merge"', '"/api/analytics"',
                  '"/api/hygiene"', '"/api/roles"', '"/api/architect/chat"',
                  '"/api/checkpoint/restore"', '"/api/shutdown"',
                  '"/api/user-preferences"'):
        assert route in src, "route literal %s dropped from dashboard.py" \
            % route


# ---------------------------------------------------------------------------
# E. WCAG AA text contrast across all three tab surfaces
# ---------------------------------------------------------------------------

def _srgb_to_linear(channel_8):
    c = channel_8 / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color):
    h = hex_color.strip().lstrip("#")
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return (0.2126 * _srgb_to_linear(r) + 0.7152 * _srgb_to_linear(g)
            + 0.0722 * _srgb_to_linear(b))


def _contrast_ratio(foreground, background):
    light = _relative_luminance(foreground)
    dark = _relative_luminance(background)
    if light < dark:
        light, dark = dark, light
    return (light + 0.05) / (dark + 0.05)


def test_wcag_aa_contrast_across_surfaces():
    surfaces = [_token(name) for name in ("--bg-canvas", "--bg-surface",
                                          "--bg-elevated")]
    for name in ("--text-primary", "--text-secondary", "--accent-primary",
                 "--status-ok", "--status-warn", "--status-err"):
        color = _token(name)
        assert color.startswith("#") and len(color.strip()) == 7, (
            "%s must be a plain hex color for the contrast gate" % name)
        for surface in surfaces:
            ratio = _contrast_ratio(color, surface)
            assert ratio >= 4.5, (
                "%s on %s is only %.2f:1 - WCAG AA needs 4.5:1"
                % (name, surface, ratio))


def test_primary_cta_label_contrast():
    ratio = _contrast_ratio(_token("--on-accent"), _token("--accent-primary"))
    assert ratio >= 4.5, (
        "primary CTA label on the accent is only %.2f:1" % ratio)


# ---------------------------------------------------------------------------
# F. ticket shape, docs currency & repo hygiene
# ---------------------------------------------------------------------------

def test_t96_ticket_shape_in_manifest():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = {t["id"]: t for t in data["tickets"]}
    assert "T96" in tickets, "T96 ticket missing from tasks.json"
    t96 = tickets["T96"]
    assert t96.get("title", "").strip()
    assert t96.get("status") in ("pending", "done")
    assert t96.get("depends_on") == ["T95"]
    assert t96.get("verify_cmd") == (
        ".venv/bin/python -m pytest tests/test_modern_ui_redesign.py -q")
    for rel in ("CHANGELOG.md", "ui/index.html", "ui/styles.css",
                "dashboard.py", "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
                "tasks.json", "tests/test_modern_ui_redesign.py"):
        assert rel in t96.get("scope_files", []), "scope_files missing %s" % rel
    refs = " ".join(t96.get("spec_refs", []))
    assert "§46" in refs and "§55" in refs
    assert config.validate_manifest(data) == []


def test_docs_sections_exist():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    harness_arch = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(
        encoding="utf-8")
    assert re.search(r"^## 46\. T96", arch, re.MULTILINE), (
        "ARCHITECTURE.md section 46 for T96 missing")
    assert re.search(r"^## 55\. T96", harness_arch, re.MULTILINE), (
        "HARNESS_ARCHITECTURE.md section 55 for T96 missing")


def test_changelog_records_t96():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(r"^- T96 ", text, re.MULTILINE), (
        "CHANGELOG.md must carry the T96 bullet under ## [Unreleased]")


def test_repo_hygiene_clean():
    assert write_guard.check_repo_hygiene() == []