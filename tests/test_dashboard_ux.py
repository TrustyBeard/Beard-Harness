"""Two-step TDD suite for tickets T26-T28 (ARCHITECTURE.md section 12).

Committed red up front; stays red until the v3.2 UX pass lands in
dashboard.index_html(). Static marker/structure checks over the rendered
HTML only - no server, no network, no sleeps (section 6.5). The frozen
marker suites (tests/test_dashboard.py, tests/test_dashboard_v3.py,
tests/test_dashboard_v31.py, tests/test_dashboard_architect.py,
tests/test_dashboard_ui_integrity.py) are untouched by this file; the
de-jargon pass may not drop any of their markers (technical terms survive
in title/aria attributes, collapsed Technical details blocks, or JS
comments).
"""

import re

import dashboard


def _html():
    return dashboard.index_html()


def _low():
    return dashboard.index_html().lower()


# --- T26: purpose line + plain-language labels ----------------------------

def test_purpose_line_present_and_stdlib_gone():
    html = _html()
    assert "Builds and runs your coding projects" in html
    assert "stdlib" not in html.lower()
    assert "100% offline" not in html


def test_plain_language_labels_present():
    low = _low()
    for label in (
        "stop working at",
        "run until finished",
        "how many times to retry",
        "auto-improve rounds (max)",
        "auto-improve enabled",
        "tidy up only",
        "start the run",
        "tests passing",
        "your tasks",
        "graphics card",
        "project progress",
        "coding helper",
        "planning helper",
        "save stop time",
        "save retry settings",
        "save auto-improve",
        "run settings",
        "advanced settings",
        "build your project files",
        "build project files",
        "project folder",
        "put it to work",
        "order (1 = first)",
        "start right away",
        "add to queue",
        "recent activity log",
        "technical configuration",
        "what happened while you slept",
        "nothing queued yet",
        "continue an existing project",
        ">helper<",
        "what happened (details)",
        "search tasks by name",
        "recent changes",
        "no changes recorded yet",
        "technical details",
        "not available on this machine",
        "memory used:",
        "writes your code",
        "plans and reviews",
        "show recent log lines",
        "open the architect studio",
    ):
        assert label in low, "missing plain-language label: %r" % label


def test_old_jargon_labels_gone():
    low = _low()
    for banned in (
        "gpu telemetry",
        "mib vram",
        "nvidia-smi not detected",
        "ticket progress",
        "best pass",
        "no cutoff (run until complete)",
        "tries per temperature",
        "expansion rounds max",
        "expansion enabled",
        "live runtime controls",
        "save cutoff",
        "save tries",
        "save expansion",
        ".harness_runtime.json overlay",
        "get /api/logs",
        "active configuration (harness_config.json)",
        "target workspace path",
        "workspace path",
        "enqueue autonomous run",
        "compile offline spec",
        "compile project",
    ):
        assert banned not in low, "jargon still visible: %r" % banned


def test_technical_terms_survive_in_details_or_titles():
    html = _html()
    low = html.lower()
    for marker in (
        "no cutoff", "polish only", "model role", "start queue runner",
        "stop after current attempt", "status banner", "render guard",
        "3000", "draggable", "show completed", "architect studio",
        "worktree_path", "backup_dir", "git diff", "cleanup",
        "/api/state", "/api/commits", "/api/report", "api/roles",
        "api/schedule", "api/queue/reorder", "compile-output", "progress",
    ):
        assert marker in low, "frozen marker dropped: %r" % marker
    # the Model Role select is relabeled Helper but keeps its tooltip
    assert '<label for="chat-role">Helper</label>' in html
    assert 'title="Model Role' in html
# --- T27: information architecture + readability floor --------------------

def test_monitor_ia_order_and_advanced_disclosure():
    html = _html()
    for anchor in ('id="gpu"', 'id="report-card"', 'id="tasks"',
                   'id="queue-list"', 'id="advanced"', 'id="cutoff-time"',
                   'id="logs-panel"', 'id="config"'):
        assert anchor in html, "missing anchor: %s" % anchor
    i_gpu = html.index('id="gpu"')
    i_report = html.index('id="report-card"')
    i_tasks = html.index('id="tasks"')
    i_queue = html.index('id="queue-list"')
    i_adv = html.index('id="advanced"')
    i_cutoff = html.index('id="cutoff-time"')
    i_logs = html.index('id="logs-panel"')
    i_config = html.index('id="config"')
    assert i_gpu < i_report < i_tasks < i_queue < i_adv < i_cutoff
    assert i_adv < i_logs < i_config
    assert '<details id="advanced"' in html


def test_empty_states_offer_jump_actions():
    html = _html()
    assert "Nothing queued yet" in html
    assert "switchTab('architect')" in html
    assert "Open the Architect Studio" in html


def test_readability_and_accessibility_floor():
    html = _html()
    sizes = [float(m) for m in re.findall(r"font-size:\s*([0-9.]+)rem", html)]
    assert sizes, "expected rem font sizes in the page CSS"
    small = sorted(s for s in sizes if s < 0.75)
    assert not small, "font sizes below the 0.75rem floor: %s" % small
    assert ":focus-visible" in html
    assert "aria-label" in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html


# --- T28: button hierarchy + confirmation guards --------------------------

def _button_tag(html, pattern):
    m = re.search(pattern, html)
    assert m, "button not found: %s" % pattern
    return m.group(0)


def test_destructive_controls_confirm_before_acting():
    html = _html()
    stop_tag = _button_tag(html, r'<button[^>]*id="stop-btn"[^>]*>')
    assert "primary" not in stop_tag
    assert "Stop after current attempt?" in html
    assert "Clear the whole conversation?" in html


def test_confirmation_handler_functions_defined():
    html = _html()
    for fn in ("askStopConfirm", "doStopAfterCurrent", "cancelStopConfirm",
               "askClearChatConfirm", "doClearChat", "cancelClearChat"):
        assert ("function %s(" % fn) in html, "missing handler: %s" % fn


def test_stop_button_uses_danger_style():
    html = _html()
    stop_tag = _button_tag(html, r'<button[^>]*id="stop-btn"[^>]*>')
    assert "danger" in stop_tag


def test_runtime_save_buttons_are_not_primary():
    html = _html()
    tag = _button_tag(html, r'<button[^>]*onclick="saveSchedule\(\)"[^>]*>')
    assert "primary" not in tag


def test_errors_are_human_readable_not_json_dumps():
    html = _html()
    assert "JSON.stringify(data.errors || data)" not in html
    assert "The build could not be completed." in html
    assert "Technical details" in html