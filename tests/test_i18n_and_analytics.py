"""v3.6 T42/T43 red suite: pure-stdlib i18n catalog + build-telemetry
ledger (ARCHITECTURE.md §17.3-§17.4).

Two-Step TDD: committed red before dashboard.I18N_CATALOG / #lang-select /
applyLanguage and harness.ANALYTICS_FILE / load_analytics /
record_ticket_telemetry / the additive execute_ticket telemetry kwarg /
GET /api/analytics / the Monitor telemetry card land.
"""
import copy
import json
import re
import threading
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard
import harness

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
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


# --------------------------------------------------------------------------
# i18n: catalog completeness + wiring
# --------------------------------------------------------------------------

def test_catalog_languages_and_completeness():
    assert set(dashboard.I18N_CATALOG) == {"en", "de", "es"}
    en = dashboard.I18N_CATALOG["en"]
    assert en
    for lang in ("de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        missing = [k for k in en if k not in table]
        extra = [k for k in table if k not in en]
        assert not missing, f"{lang} catalog missing keys: {missing}"
        assert not extra, f"{lang} catalog has extra keys: {extra}"


def test_lang_select_and_apply_language_wiring():
    html = dashboard.index_html()
    assert 'id="lang-select"' in html
    for opt in ('value="en"', 'value="de"', 'value="es"'):
        assert opt in html
    assert 'onchange="applyLanguage(this.value)"' in html
    assert "function applyLanguage" in html
    assert "function initLanguage" in html
    assert "localStorage" in html
    assert "function uiText" in html  # catalog-aware label lookup


def test_data_i18n_keys_resolve_in_catalog():
    html = dashboard.index_html()
    keys = re.findall(r'data-i18n="([^"]+)"', html)
    assert keys, "expected data-i18n attributes on the UI labels"
    en = dashboard.I18N_CATALOG["en"]
    for key in keys:
        assert key in en, f"data-i18n key {key!r} missing from the catalog"
    for key in re.findall(r'data-i18n-ph="([^"]+)"', html):
        assert key in en, f"data-i18n-ph key {key!r} missing from the catalog"


def test_frozen_dom_ids_preserved():
    html = dashboard.index_html()
    frozen = ["gpu", "merge-card", "merge-list", "report-card", "report",
              "ticket-summary", "tasks", "chat-input", "chat-messages",
              "compile-btn", "compile-output", "custom-arch", "queue-btn",
              "queue-output", "visual-qa-viewport", "visual-qa-screenshot",
              "visual-qa-cursor", "visual-qa-caption", "visual-qa-prompt-box",
              "write-guard-modal", "status-banner", "btn-monitor",
              "btn-architect", "btn-visual-qa"]
    for fid in frozen:
        assert f'id="{fid}"' in html, f"frozen id {fid} was lost"


# --------------------------------------------------------------------------
# telemetry ledger: harness side
# --------------------------------------------------------------------------

def test_analytics_constants_and_missing_file(tmp_path):
    assert harness.ANALYTICS_FILE == ".harness_analytics.json"
    assert harness.load_analytics(tmp_path) == {}
    (tmp_path / harness.ANALYTICS_FILE).write_text("{not json",
                                                   encoding="utf-8")
    assert harness.load_analytics(tmp_path) == {}


def test_record_ticket_telemetry_accumulates(tmp_path):
    harness.record_ticket_telemetry(tmp_path, "T1", prompt_tokens=100,
                                    completion_tokens=50, elapsed_sec=5.0,
                                    gpu_temp=60)
    harness.record_ticket_telemetry(tmp_path, "T1", prompt_tokens=200,
                                    completion_tokens=100, elapsed_sec=5.0,
                                    gpu_temp=70)
    entry = harness.load_analytics(tmp_path)["T1"]
    assert entry["runs"] == 2
    assert entry["prompt_tokens"] == 300
    assert entry["completion_tokens"] == 150
    assert entry["elapsed_sec"] == 10.0
    assert entry["tokens_per_sec"] == 45.0  # (300 + 150) / 10.0
    assert entry["peak_gpu_temp_c"] == 70


def test_record_telemetry_zero_elapsed_and_temp_tracking(tmp_path):
    harness.record_ticket_telemetry(tmp_path, "T2", prompt_tokens=10,
                                    completion_tokens=0, elapsed_sec=0.0,
                                    gpu_temp=None)
    entry = harness.load_analytics(tmp_path)["T2"]
    assert entry["tokens_per_sec"] == 0.0
    assert entry["peak_gpu_temp_c"] is None
    harness.record_ticket_telemetry(tmp_path, "T2", prompt_tokens=0,
                                    completion_tokens=0, elapsed_sec=2.0,
                                    gpu_temp=80)
    entry = harness.load_analytics(tmp_path)["T2"]
    assert entry["runs"] == 2
    assert entry["tokens_per_sec"] == 5.0  # 10 tokens over 2.0s
    assert entry["peak_gpu_temp_c"] == 80


def _exec_cfg():
    return {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://local/v1/chat/completions",
                         "model": "local-model"},
        "roles": {
            "implementer": {"url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7},
            "planner_and_triage": {"url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35},
            "deep_audit": {"url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.7},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 1,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": None, "max_ticket_passes": 3},
        "expansion": {"enabled": True, "rounds_max": 4},
        "thermal": {"enabled": False, "soft_limit_c": 78, "hard_limit_c": 86,
                    "soft_cooldown_sec": 0, "hard_cooldown_sec": 0,
                    "poll_command": ["nvidia-smi"]},
        "runtime": {"cmd_timeout_sec": 30, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "polish_only": False,
    }


def test_execute_ticket_telemetry_kwarg_is_additive(tmp_path, monkeypatch):
    """The frozen (ok, detail, attempts) contract survives the new kwarg."""
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: 55)

    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        if shell and "pytest" in str(cmd):
            return 1, "1 failed in 0.01s"  # pre-check fails; LLM never recovers
        return 0, ""

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: "no file blocks here")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A = 0\n", encoding="utf-8")
    ticket = {"id": "T9", "title": "t", "scope_files": ["src/a.py"],
              "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q",
              "depends_on": [], "notes": "n", "status": "pending"}
    telemetry = {}
    ok, detail, attempts = harness.execute_ticket(_exec_cfg(), tmp_path,
                                                  ticket, telemetry=telemetry)
    # frozen shape intact
    assert ok is False
    assert isinstance(detail, str)
    assert isinstance(attempts, list)
    # telemetry filled: prompts were built + answered, GPU sampled
    assert telemetry["prompt_tokens"] > 0
    assert telemetry["completion_tokens"] > 0
    assert telemetry["elapsed_sec"] >= 0.0
    assert telemetry["peak_gpu_temp_c"] == 55


def test_execute_ticket_telemetry_on_precheck_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, force_restart=False: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: 40)

    def fake_run(cmd, cwd, shell=False, timeout=180, env=None):
        if shell and "pytest" in str(cmd):
            return 0, "1 passed in 0.01s"
        return 0, ""

    monkeypatch.setattr(harness, "run_cmd", fake_run)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    ticket = {"id": "T9", "title": "t", "scope_files": ["src/a.py"],
              "verify_cmd": ".venv/bin/python -m pytest tests/test_a.py -q",
              "depends_on": [], "notes": "n", "status": "pending"}
    telemetry = {}
    ok, detail, attempts = harness.execute_ticket(_exec_cfg(), tmp_path,
                                                  ticket, telemetry=telemetry)
    assert ok is True  # pre-check shortcut: no LLM tokens spent
    assert telemetry["prompt_tokens"] == 0
    assert telemetry["completion_tokens"] == 0
    assert telemetry["peak_gpu_temp_c"] == 40


# --------------------------------------------------------------------------
# telemetry ledger: dashboard side
# --------------------------------------------------------------------------

def test_analytics_route_live(base_url, tmp_path):
    status, body = _get(base_url + "/api/analytics")
    assert status == 200
    assert body == {"analytics": {}}
    (tmp_path / harness.ANALYTICS_FILE).write_text(
        json.dumps({"T1": {"runs": 1, "tokens_per_sec": 12.5}}),
        encoding="utf-8")
    status, body = _get(base_url + "/api/analytics")
    assert status == 200
    assert body["analytics"]["T1"]["runs"] == 1


def test_monitor_analytics_card_markers():
    html = dashboard.index_html()
    assert 'id="analytics-card"' in html
    assert 'id="analytics-grid"' in html
    assert "function loadAnalytics" in html
    assert '"/api/analytics"' in html
    assert "loadAnalytics()" in html  # wired into loadAll()


def test_new_route_literals_registered_in_source():
    src = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    assert '"/api/analytics"' in src


def test_gitignore_covers_v36_runtime_artifacts():
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".harness_analytics.json" in gi
    assert ".harness_expansion.json" in gi