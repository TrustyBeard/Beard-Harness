"""Two-step TDD suite for T78 - Live Plain-English Build Narration &
Mid-Build Q&A in Architect Studio (ARCHITECTURE.md §28).

Sections:
  A - narrate_build_progress: jargon-free progress + pacing notes
  B - estimate_build_eta: self-calibrating scope-size ETA
  C - load_cross_project_eta_baseline: numeric-only cross-project timing
  D - live_build_context_block + architect_chat_send injection
  E - GET /api/architect/build-feed route (seam 200 / 405 / graceful)
  F - Studio narration banner + 3 s dedup poll + i18n keys
  G - approve divider (preserved chat) + .harness_chat_history.json archive
  H - accessible 3-dot typing indicator (#chat-thinking)
  I - docs + ticket pins

Committed red up-front; green lands the narrator, ETA, feed route, banner,
divider, transcript archive and typing indicator. Deterministic: live
loopback servers only, no sleeps, no real model calls.
"""
import copy
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import architect_compiler as ac
import config
import dashboard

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


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


def _post(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


def _ticket(tid, title, status):
    return {"id": tid, "title": title, "status": status}


def _write_tasks(directory, tickets):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tasks.json").write_text(
        json.dumps({"tickets": tickets}), encoding="utf-8")


def _write_overlay(directory, ticket_id, status):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ".harness_runtime.json").write_text(
        json.dumps({"current": {"ticket_id": ticket_id, "status": status}}),
        encoding="utf-8")


def _write_analytics(directory, entries):
    """entries: {ticket_id: (elapsed_sec, runs)}."""
    directory.mkdir(parents=True, exist_ok=True)
    data = {}
    for tid, (elapsed, runs) in entries.items():
        data[tid] = {"runs": runs, "elapsed_sec": elapsed,
                     "prompt_tokens": 0, "completion_tokens": 0,
                     "tokens_per_sec": 0.0, "peak_gpu_temp_c": None}
    (directory / ".harness_analytics.json").write_text(
        json.dumps(data), encoding="utf-8")


def _active_target(tmp_path, pending=1, done=2):
    """A target dir with tasks + a live overlay on the first pending ticket."""
    target = tmp_path / "proj"
    tickets = [_ticket("T%d" % (i + 1), "piece %d" % (i + 1), "done")
               for i in range(done)]
    tickets += [_ticket("T%d" % (done + i + 1), "todo %d" % i, "pending")
                for i in range(pending)]
    _write_tasks(target, tickets)
    _write_overlay(target, "T%d" % (done + 1), "running")
    return target


# ---------------------------------------------------------------------------
# A - narrate_build_progress: jargon-free progress + pacing notes
# ---------------------------------------------------------------------------

def test_narrate_shape_and_counts(tmp_path):
    target = _active_target(tmp_path, pending=1, done=2)
    _write_tasks(target, [_ticket("T1", "a", "done"),
                          _ticket("T2", "b", "done"),
                          _ticket("T3", "c", "pending"),
                          _ticket("T4", "d", "blocked")])
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert set(result) >= {"active", "completed_count", "total_count",
                           "current_step_plain", "milestone_updates",
                           "pacing_note", "eta"}
    assert result["active"] is True
    assert result["completed_count"] == 2
    assert result["total_count"] == 4


def test_narrate_current_step_names_active_ticket(tmp_path):
    target = _active_target(tmp_path)
    step = ac.narrate_build_progress(
        str(target), root=str(tmp_path))["current_step_plain"]
    assert "T3" in step
    assert "tests" in step.lower()


def test_narrate_milestones_bounded_and_plain(tmp_path):
    target = tmp_path / "proj"
    tickets = [_ticket("T%d" % (i + 1), "title%d" % (i + 1), "done")
               for i in range(7)]
    _write_tasks(target, tickets)
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert len(result["milestone_updates"]) <= 5
    assert "title7" in result["milestone_updates"][-1]


def test_narrate_pacing_note_honest_expectations(tmp_path):
    target = _active_target(tmp_path)
    note = ac.narrate_build_progress(
        str(target), root=str(tmp_path))["pacing_note"]
    assert "one verified piece at a time" in note
    assert "feel free to ask" in note


def test_narrate_inactive_without_overlay(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T1", "a", "done")])
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert result["active"] is False
    assert result["current_step_plain"]


def test_narrate_terminal_status_inactive(tmp_path):
    target = _active_target(tmp_path)
    _write_overlay(target, "T3", "stopped")
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert result["active"] is False
    _write_overlay(target, "T3", "done")
    assert ac.narrate_build_progress(
        str(target), root=str(tmp_path))["active"] is False
    # paused branch with a title-less pending ticket degrades gracefully
    bare = tmp_path / "bare"
    _write_tasks(bare, [{"id": "T1", "status": "pending"}])
    _write_overlay(bare, "T1", "running")
    bare_active = ac.narrate_build_progress(str(bare), root=str(tmp_path))
    assert bare_active["active"] is True
    assert "T1" in bare_active["current_step_plain"]
    _write_overlay(bare, "T1", "stopped")
    bare_paused = ac.narrate_build_progress(str(bare), root=str(tmp_path))
    assert "next in line" in bare_paused["current_step_plain"]


def test_narrate_corrupt_files_never_raise(tmp_path):
    target = tmp_path / "proj"
    target.mkdir()
    (target / "tasks.json").write_text('{"tickets": 42}', encoding="utf-8")
    (target / ".harness_runtime.json").write_text("{bad", encoding="utf-8")
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert result["active"] is False
    assert result["completed_count"] == 0
    # a list with non-dict tickets degrades ticket-by-ticket
    (target / "tasks.json").write_text('{"tickets": [42]}', encoding="utf-8")
    result2 = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert result2["total_count"] == 0
    assert result2["active"] is False


def test_narrate_missing_dir_safe(tmp_path):
    result = ac.narrate_build_progress(str(tmp_path / "nope"),
                                       root=str(tmp_path))
    assert result["active"] is False
    assert result["total_count"] == 0


def test_narrate_eta_key_present_and_calibrated(tmp_path):
    target = _active_target(tmp_path, pending=2, done=3)
    _write_analytics(target, {"T1": (300.0, 1), "T2": (600.0, 1),
                              "T3": (900.0, 1)})
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert isinstance(result["eta"], dict)
    assert "eta_label" in result["eta"]
    assert result["eta"]["calibrated"] is True
    assert "Current pace suggests" in result["pacing_note"]


def test_narrate_overlay_lookup_falls_back_to_root(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T1", "a", "done"),
                          _ticket("T2", "b", "pending")])
    _write_overlay(tmp_path, "T2", "running")
    result = ac.narrate_build_progress(str(target), root=str(tmp_path))
    assert result["active"] is True


# ---------------------------------------------------------------------------
# B - estimate_build_eta: self-calibrating scope-size ETA
# ---------------------------------------------------------------------------

def test_eta_shape_and_types(tmp_path):
    target = _active_target(tmp_path)
    result = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert set(result) >= {"eta_min_sec", "eta_max_sec", "eta_label",
                           "calibrated", "step_away_recommended",
                           "step_away_note"}
    assert isinstance(result["eta_min_sec"], int)
    assert isinstance(result["eta_max_sec"], int)
    assert result["eta_min_sec"] <= result["eta_max_sec"]
    assert isinstance(result["calibrated"], bool)
    assert isinstance(result["step_away_recommended"], bool)
    assert isinstance(result["step_away_note"], str)


def test_eta_calibrated_from_analytics(tmp_path):
    target = _active_target(tmp_path, pending=2, done=3)
    _write_analytics(target, {"T1": (300.0, 1), "T2": (600.0, 1),
                              "T3": (900.0, 1)})
    result = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert result["calibrated"] is True
    assert result["eta_min_sec"] >= 60
    # median 600 x 2 pending x 1.5 = 1800 > 1200 -> step away recommended
    assert result["step_away_recommended"] is True
    assert "saved automatically" in result["step_away_note"]


def test_eta_fallback_heuristic_without_samples(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T%d" % i, "p", "pending")
                          for i in range(1, 5)])
    (target / "VISION.md").write_text(
        "# Vision\n- [ ] one\n- [ ] two\n- [ ] three\n", encoding="utf-8")
    result = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert result["calibrated"] is False
    assert result["eta_min_sec"] > 0
    assert "minutes" in result["eta_label"]


def test_eta_never_few_minutes_when_long(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T%d" % i, "p", "pending")
                          for i in range(1, 21)])
    result = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert result["eta_max_sec"] > 900
    assert "few" not in result["eta_label"].lower()


def test_eta_hours_label_for_large_builds(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T%d" % i, "p", "pending")
                          for i in range(1, 41)])
    (target / "VISION.md").write_text(
        "\n".join("- [ ] c%d" % i for i in range(10)) + "\n",
        encoding="utf-8")
    result = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert "hours" in result["eta_label"]
    assert "few" not in result["eta_label"].lower()


def test_eta_step_away_threshold_both_directions(tmp_path):
    small = tmp_path / "small"
    _write_tasks(small, [_ticket("T1", "p", "pending")])
    assert ac.estimate_build_eta(
        str(small), root=str(tmp_path))["step_away_recommended"] is False
    big = tmp_path / "big"
    _write_tasks(big, [_ticket("T%d" % i, "p", "pending")
                       for i in range(1, 15)])
    assert ac.estimate_build_eta(
        str(big), root=str(tmp_path))["step_away_recommended"] is True


def test_eta_recalibrates_after_new_sample(tmp_path):
    target = _active_target(tmp_path, pending=2, done=1)
    _write_analytics(target, {"T1": (600.0, 1)})
    first = ac.estimate_build_eta(str(target), root=str(tmp_path))
    _write_analytics(target, {"T1": (600.0, 1), "T2": (1200.0, 1)})
    second = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert first["calibrated"] is True
    assert second["calibrated"] is True
    assert (first["eta_min_sec"], first["eta_max_sec"]) != \
        (second["eta_min_sec"], second["eta_max_sec"])


def test_eta_missing_files_safe_defaults(tmp_path):
    result = ac.estimate_build_eta(str(tmp_path / "nope"),
                                   root=str(tmp_path))
    assert result["calibrated"] is False
    assert result["eta_min_sec"] <= result["eta_max_sec"]
    assert result["eta_min_sec"] >= 60


def test_eta_blends_cross_project_baseline(tmp_path):
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    _write_analytics(p1, {"T1": (300.0, 1), "T2": (600.0, 1)})
    _write_analytics(p2, {"T1": (900.0, 1), "T2": (1200.0, 1)})
    (tmp_path / "projects_queue.json").write_text(json.dumps(
        {"projects": [{"name": "p1", "path": str(p1)},
                      {"name": "p2", "path": str(p2)}]}), encoding="utf-8")
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T1", "a", "done"),
                          _ticket("T2", "b", "pending"),
                          _ticket("T3", "c", "pending")])
    result = ac.estimate_build_eta(str(target), root=str(tmp_path))
    assert result["calibrated"] is True  # 4 historical samples >= 3
    assert result["eta_min_sec"] > 0


# ---------------------------------------------------------------------------
# C - load_cross_project_eta_baseline: numeric-only cross-project timing
# ---------------------------------------------------------------------------

def test_baseline_shape(tmp_path):
    result = ac.load_cross_project_eta_baseline(str(tmp_path))
    assert set(result) >= {"median_sec_per_ticket", "sample_count",
                           "projects_scanned", "calibrated",
                           "avg_scope_files"}


def test_baseline_blends_queue_projects(tmp_path):
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    _write_analytics(p1, {"T1": (300.0, 1), "T2": (600.0, 1)})
    _write_analytics(p2, {"T1": (900.0, 1), "T2": (1200.0, 1)})
    _write_analytics(tmp_path, {"T9": (1500.0, 1)})
    (tmp_path / "projects_queue.json").write_text(json.dumps(
        {"projects": [{"name": "p1", "path": str(p1)},
                      {"name": "p2", "path": str(p2)}]}), encoding="utf-8")
    result = ac.load_cross_project_eta_baseline(str(tmp_path))
    assert result["sample_count"] == 5
    assert result["projects_scanned"] == 3
    assert result["calibrated"] is True
    assert result["median_sec_per_ticket"] == 900.0


def test_baseline_calibrated_threshold(tmp_path):
    p1 = tmp_path / "p1"
    p2 = tmp_path / "p2"
    _write_analytics(p1, {"T1": (300.0, 1), "T2": (600.0, 1)})
    (tmp_path / "projects_queue.json").write_text(json.dumps(
        {"projects": [{"name": "p1", "path": str(p1)}]}),
        encoding="utf-8")
    assert ac.load_cross_project_eta_baseline(
        str(tmp_path))["calibrated"] is False
    _write_analytics(p2, {"T1": (900.0, 1)})
    (tmp_path / "projects_queue.json").write_text(json.dumps(
        {"projects": [{"name": "p1", "path": str(p1)},
                      {"name": "p2", "path": str(p2)}]}), encoding="utf-8")
    assert ac.load_cross_project_eta_baseline(
        str(tmp_path))["calibrated"] is True


def test_baseline_isolation_no_text_leakage(tmp_path):
    p1 = tmp_path / "p1"
    p1.mkdir(parents=True)
    (p1 / "LESSONS.md").write_text("SECRET_LESSON_MARKER do not copy\n",
                                   encoding="utf-8")
    (p1 / "tasks.json").write_text(json.dumps({"tickets": [
        {"id": "T1", "title": "TITLEROW_MARKER", "status": "done",
         "scope_files": ["a.py", "b.py"]}]}), encoding="utf-8")
    _write_analytics(p1, {"T1": (300.0, 1)})
    (tmp_path / "projects_queue.json").write_text(json.dumps(
        {"projects": [{"name": "p1", "path": str(p1)}]}), encoding="utf-8")
    result = ac.load_cross_project_eta_baseline(str(tmp_path))
    dumped = json.dumps(result)
    assert "SECRET_LESSON_MARKER" not in dumped
    assert "TITLEROW_MARKER" not in dumped
    assert result["avg_scope_files"] == 2.0


def test_baseline_missing_everything(tmp_path):
    result = ac.load_cross_project_eta_baseline(str(tmp_path))
    assert result["sample_count"] == 0
    assert result["median_sec_per_ticket"] is None
    assert result["calibrated"] is False
    assert result["projects_scanned"] == 1  # the existing root itself


def test_baseline_never_raises_on_corrupt_files(tmp_path):
    (tmp_path / ".harness_analytics.json").write_text("{bad",
                                                      encoding="utf-8")
    (tmp_path / "projects_queue.json").write_text("{bad", encoding="utf-8")
    result = ac.load_cross_project_eta_baseline(str(tmp_path))
    assert result["sample_count"] == 0
    assert result["projects_scanned"] == 1
    # junk analytics entries and queue entries degrade gracefully
    (tmp_path / ".harness_analytics.json").write_text(json.dumps(
        {"T1": "junk", "T2": {"runs": 0, "elapsed_sec": 5.0},
         "T3": {"runs": "abc", "elapsed_sec": 5.0}}),
        encoding="utf-8")
    (tmp_path / "projects_queue.json").write_text(json.dumps(
        {"projects": [{"name": "gone", "path": str(tmp_path / "gone")},
                      {"name": "dup", "path": str(tmp_path)}]}),
        encoding="utf-8")
    result2 = ac.load_cross_project_eta_baseline(str(tmp_path))
    assert result2["sample_count"] == 0
    assert result2["projects_scanned"] == 1
    # a valid-JSON non-mapping analytics file degrades to zero samples
    (tmp_path / ".harness_analytics.json").write_text("5", encoding="utf-8")
    result3 = ac.load_cross_project_eta_baseline(str(tmp_path))
    assert result3["sample_count"] == 0


# ---------------------------------------------------------------------------
# D - live_build_context_block + architect_chat_send injection
# ---------------------------------------------------------------------------

def _capture_system_prompt(monkeypatch):
    captured = {}

    def fake_planner(cfg, messages, role="planner_and_triage"):
        captured["messages"] = messages
        return "ok"

    monkeypatch.setattr(dashboard, "_planner_chat_completion", fake_planner)
    monkeypatch.setattr(dashboard, "studio_guide_endpoint",
                        lambda cfg: None)
    return captured


def test_context_block_empty_when_inactive(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [_ticket("T1", "a", "done")])
    assert ac.live_build_context_block(
        str(target), root=str(tmp_path)) == ""


def test_context_block_missing_dir_safe(tmp_path):
    assert ac.live_build_context_block(
        str(tmp_path / "nope"), root=str(tmp_path)) == ""


def test_context_block_never_raises_when_narrator_breaks(tmp_path,
                                                         monkeypatch):
    target = _active_target(tmp_path)

    def raiser(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(ac, "narrate_build_progress", raiser)
    assert ac.live_build_context_block(str(target), root=str(tmp_path)) == ""


def test_context_block_renders_when_active(tmp_path):
    target = _active_target(tmp_path, pending=8, done=3)
    _write_analytics(target, {"T1": (600.0, 1), "T2": (600.0, 1),
                              "T3": (600.0, 1)})
    block = ac.live_build_context_block(str(target), root=str(tmp_path))
    assert block.startswith("<live_build_status>")
    assert block.rstrip().endswith("</live_build_status>")
    assert "T4" in block  # the active ticket id
    assert "Time estimate" in block
    assert len(block.splitlines()) <= 14
    assert len(block) <= 1600


def test_context_block_bounded_with_many_milestones(tmp_path):
    target = tmp_path / "proj"
    tickets = [_ticket("T%d" % i, "long title " * 90, "done")
               for i in range(1, 8)]
    _write_tasks(target, tickets)
    _write_overlay(target, "T8", "running")
    block = ac.live_build_context_block(str(target), root=str(tmp_path))
    assert len(block) <= 1600
    assert block.count("<live_build_status>") == 1


def test_context_block_sanitizes_machine_facts(tmp_path):
    target = tmp_path / "proj"
    _write_tasks(target, [
        _ticket("T1", "synthetic fixture path C:\\Users\\Bob\\bug", "done"),
        _ticket("T2", "next", "pending")])
    _write_overlay(target, "T2", "running")
    block = ac.live_build_context_block(str(target), root=str(tmp_path))
    assert "<live_build_status>" in block
    assert "Bob" not in block


def test_chat_send_none_target_prompt_has_no_block(monkeypatch,
                                                   hermetic_config):
    captured = _capture_system_prompt(monkeypatch)
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}],
        role="planner_and_triage")
    sys_prompt = captured["messages"][0]["content"]
    assert "<live_build_status>" not in sys_prompt
    assert "<user_profile>" not in sys_prompt


def test_chat_send_active_target_injects_block(monkeypatch,
                                               tmp_path, hermetic_config):
    captured = _capture_system_prompt(monkeypatch)
    target = _active_target(tmp_path)
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}],
        role="planner_and_triage", target_path=str(target))
    sys_prompt = captured["messages"][0]["content"]
    assert "<live_build_status>" in sys_prompt


def test_chat_send_block_helper_never_raises(monkeypatch,
                                             tmp_path, hermetic_config):
    captured = _capture_system_prompt(monkeypatch)
    target = _active_target(tmp_path)

    def raiser(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(ac, "live_build_context_block", raiser)
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}],
        role="planner_and_triage", target_path=str(target))
    sys_prompt = captured["messages"][0]["content"]
    assert "<live_build_status>" not in sys_prompt


def test_chat_send_missing_target_no_block(monkeypatch,
                                           tmp_path, hermetic_config):
    captured = _capture_system_prompt(monkeypatch)
    dashboard.architect_chat_send(
        [{"role": "user", "content": "hi"}],
        role="planner_and_triage", target_path=str(tmp_path / "nope"))
    sys_prompt = captured["messages"][0]["content"]
    assert "<live_build_status>" not in sys_prompt


# ---------------------------------------------------------------------------
# E - GET /api/architect/build-feed route
# ---------------------------------------------------------------------------

def test_build_feed_get_active_target(base_url, tmp_path):
    target = _active_target(tmp_path, pending=1, done=2)
    url = "%s/api/architect/build-feed?target_path=%s" % (
        base_url, urllib.parse.quote(str(target)))
    status, data = _get(url)
    assert status == 200
    assert data["active"] is True
    assert data["completed_count"] == 2
    assert data["total_count"] == 3
    assert data["milestone_updates"]


def test_build_feed_get_default_root(base_url):
    status, data = _get(base_url + "/api/architect/build-feed")
    assert status == 200
    assert set(data) >= {"active", "completed_count", "total_count",
                         "current_step_plain", "milestone_updates",
                         "pacing_note", "eta"}
    assert data["active"] is False


def test_build_feed_missing_target_dir_graceful(base_url, tmp_path):
    url = "%s/api/architect/build-feed?target_path=%s" % (
        base_url, urllib.parse.quote(str(tmp_path / "nope")))
    status, data = _get(url)
    assert status == 200
    assert data["active"] is False


def test_build_feed_post_405(base_url):
    status, data = _post(base_url + "/api/architect/build-feed", {})
    assert status == 405
    assert data.get("error")


def test_build_feed_route_literal_registered():
    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    assert '"/api/architect/build-feed"' in src
    script = re.search(r"<script>(.*?)</script>",
                       dashboard.index_html(), re.DOTALL).group(1)
    assert '"/api/architect/build-feed?target_path="' in script


def test_build_feed_seam_never_raises(monkeypatch, tmp_path):
    def raiser(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(ac, "narrate_build_progress", raiser)
    result = dashboard.architect_build_feed(str(tmp_path))
    assert result["active"] is False
    assert result["total_count"] == 0
    missing = dashboard.architect_build_feed(str(tmp_path / "nope"))
    assert missing["active"] is False


# ---------------------------------------------------------------------------
# F - Studio narration banner + 3 s dedup poll + i18n keys
# ---------------------------------------------------------------------------

def test_narration_banner_element_and_lookup():
    html = dashboard.index_html()
    assert 'id="build-narration-banner"' in html
    script = re.search(r"<script>(.*?)</script>", html, re.DOTALL).group(1)
    assert 'getElementById("build-narration-banner")' in script


def test_narration_banner_outside_wiped_chat_container():
    html = dashboard.index_html()
    approval_pos = html.index('id="studio-approval-banner"')
    banner_pos = html.index('id="build-narration-banner"')
    card_pos = html.index('id="studio-plan-card"')
    assert approval_pos < banner_pos < card_pos


def test_narration_poll_functions_defined():
    script = re.search(r"<script>(.*?)</script>",
                       dashboard.index_html(), re.DOTALL).group(1)
    assert "function refreshBuildNarration(" in script
    assert "function startBuildNarrationPoll(" in script
    assert "setInterval(refreshBuildNarration, 3000)" in script
    assert script.count("startBuildNarrationPoll()") >= 2


def test_narration_dedupe_and_fetch_markers():
    script = re.search(r"<script>(.*?)</script>",
                       dashboard.index_html(), re.DOTALL).group(1)
    assert "narrationSeenKeys" in script
    assert 'fetch("/api/architect/build-feed?target_path="' in script


def test_narration_i18n_key_in_all_locales():
    for lang in ("en", "de", "es"):
        assert "build_narration_title" in dashboard.I18N_CATALOG[lang]
    script = re.search(r"<script>(.*?)</script>",
                       dashboard.index_html(), re.DOTALL).group(1)
    assert 'uiText("build_narration_title")' in script


# ---------------------------------------------------------------------------
# G - approve divider (preserved chat) + .harness_chat_history.json archive
# ---------------------------------------------------------------------------

def _js_fn(name):
    script = re.search(r"<script>(.*?)</script>",
                       dashboard.index_html(), re.DOTALL).group(1)
    match = re.search(r"function %s\(\)\s*\{(.*?)\n\}" % name,
                      script, re.DOTALL)
    assert match, "function %s not found" % name
    return match.group(1)


def test_approve_plan_preserves_visible_thread():
    body = _js_fn("approvePlan")
    assert "chatHistory.slice()" in body
    assert "Scroll up anytime to review our discussion" in body
    assert "chatHistory.length = 0" not in body
    assert "chat-messages" not in body
    assert 'setStudioMode("act")' in body
    assert "renderChat()" in body
    assert "approveAndBuild()" in body


def test_chat_history_reset_count_still_two():
    script = re.search(r"<script>(.*?)</script>",
                       dashboard.index_html(), re.DOTALL).group(1)
    assert script.count("chatHistory = []") == 2


def test_transcript_roundtrip_and_cap(tmp_path):
    assert ac.CHAT_HISTORY_FILE == ".harness_chat_history.json"
    messages = [{"role": "user", "content": "q%d" % i} for i in range(250)]
    messages.append({"role": "assistant", "content": "last"})
    assert ac.save_chat_transcript(str(tmp_path), messages) is True
    loaded = ac.load_chat_transcript(str(tmp_path))
    assert len(loaded) == 200
    assert loaded[-1]["content"] == "last"
    assert loaded[0]["content"] == "q51"


def test_transcript_sanitizes_machine_facts(tmp_path):
    ac.save_chat_transcript(str(tmp_path), [
        {"role": "user",
         "content": "synthetic fixture path C:\\Users\\Bob\\x"}])
    loaded = ac.load_chat_transcript(str(tmp_path))
    assert "Bob" not in loaded[0]["content"]


def test_transcript_filters_junk(tmp_path):
    ok = ac.save_chat_transcript(str(tmp_path), [
        "not-a-dict", {"role": "user"}, {"role": "boss", "content": "x"},
        {"role": "user", "content": 42}, {"role": "user", "content": "ok"}])
    assert ok is True
    assert ac.load_chat_transcript(str(tmp_path)) == \
        [{"role": "user", "content": "ok"}]
    assert ac.save_chat_transcript(str(tmp_path), []) is False
    # an all-junk batch stores nothing
    assert ac.save_chat_transcript(
        str(tmp_path), [{"role": "boss", "content": "x"}]) is False


def test_transcript_load_missing_and_corrupt(tmp_path):
    assert ac.load_chat_transcript(str(tmp_path)) == []
    (tmp_path / ac.CHAT_HISTORY_FILE).write_text("{bad", encoding="utf-8")
    assert ac.load_chat_transcript(str(tmp_path)) == []
    (tmp_path / ac.CHAT_HISTORY_FILE).write_text('{"messages": 5}',
                                                 encoding="utf-8")
    assert ac.load_chat_transcript(str(tmp_path)) == []
    (tmp_path / ac.CHAT_HISTORY_FILE).write_text(json.dumps(
        {"messages": ["x", {"role": "boss", "content": "y"},
                          {"role": "user", "content": "ok"}]}),
        encoding="utf-8")
    assert ac.load_chat_transcript(str(tmp_path)) == \
        [{"role": "user", "content": "ok"}]


def test_transcript_save_guards(tmp_path, monkeypatch):
    assert ac.save_chat_transcript(
        str(tmp_path / "nope"),
        [{"role": "user", "content": "x"}]) is False

    def raiser(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ac, "atomic_write_text", raiser)
    assert ac.save_chat_transcript(
        str(tmp_path),
        [{"role": "user", "content": "x"}]) is False


def test_gitignore_covers_chat_history():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".harness_chat_history.json" in text


def test_chat_history_not_a_blueprint_but_fork_excluded(tmp_path,
                                                        monkeypatch):
    assert ".harness_chat_history.json" not in ac.BLUEPRINT_FILES
    gitdir = tmp_path / ".git"
    (gitdir / "info").mkdir(parents=True)
    monkeypatch.setattr(ac, "_resolve_gitdir", lambda root: gitdir)
    result = ac.configure_local_blueprint_exclude(
        str(tmp_path), keep_blueprints_local=True)
    assert result["configured"] is True
    assert ".harness_chat_history.json" in result["added"]
    exclude = (gitdir / "info" / "exclude").read_text(encoding="utf-8")
    assert ".harness_chat_history.json" in exclude


def test_chat_route_saves_transcript(base_url, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "architect_chat_send",
                        lambda *a, **k: "ok reply")
    target = tmp_path / "proj"
    target.mkdir()
    status, _data = _post(base_url + "/api/architect/chat",
                          {"messages": [{"role": "user", "content": "hi"}],
                           "target_path": str(target)})
    assert status == 200
    loaded = ac.load_chat_transcript(str(target))
    assert loaded[0] == {"role": "user", "content": "hi"}
    assert loaded[-1]["content"] == "ok reply"


def test_approve_route_saves_transcript(base_url, tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "architect_approve_plan",
                        lambda payload: {"ok": True})
    target = tmp_path / "proj"
    target.mkdir()
    status, _data = _post(base_url + "/api/architect/approve-plan",
                          {"target_path": str(target),
                           "transcript": "user: hi"})
    assert status == 200
    loaded = ac.load_chat_transcript(str(target))
    assert "Scroll up anytime" in loaded[-1]["content"]


# ---------------------------------------------------------------------------
# H - accessible 3-dot typing indicator (#chat-thinking)
# ---------------------------------------------------------------------------

def test_typing_dots_markup_present():
    html = dashboard.index_html()
    assert 'id="chat-thinking"' in html
    assert "Thinking..." in html
    assert ('<span class="typing-dots" aria-hidden="true">'
            "<span></span><span></span><span></span></span>") in html


def test_typing_indicator_a11y_attributes():
    html = dashboard.index_html()
    match = re.search(r'<div id="chat-thinking"[^>]*>', html)
    assert match, "#chat-thinking div not found"
    tag = match.group(0)
    assert 'role="status"' in tag
    assert 'aria-live="polite"' in tag


def test_typing_dots_css_and_reduced_motion():
    html = dashboard.index_html()
    assert ".typing-dots" in html
    assert "typing-bounce" in html
    assert "@media (prefers-reduced-motion: reduce)" in html


def test_thinking_indicator_js_untouched():
    body = _js_fn("sendChat")
    assert 'getElementById("chat-thinking")' in body
    assert "display" in body


# ---------------------------------------------------------------------------
# I - docs + ticket pins
# ---------------------------------------------------------------------------

def test_architecture_section_28():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 28." in text


def test_harness_architecture_section_37():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 37." in text


def test_ticket_t78_in_manifest():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    ids = [t.get("id") for t in data["tickets"]]
    assert "T78" in ids