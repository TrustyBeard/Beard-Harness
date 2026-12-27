"""Two-step TDD suite for T77 - 1-Button Pre-Release Security, Concurrency
& Leak Audit (write_guard.run_pre_release_audit + POST /api/pre-release-audit
+ the Studio Pre-Release Audit card + the harness --pre-release-audit hook).

Sections:
  A - engine shape, never-raise, pruning
  B - the seven audit categories
  C - dashboard route (seam-injected 200 / 400 / 405 / end-to-end)
  D - UI card + i18n pins
  E - harness CLI hook
  F - docs pins

Committed red up-front; green lands the engine, route, card and CLI hook.
Deterministic: live loopback servers only, no sleeps, no real model calls.
"""
import copy
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import config
import dashboard
import harness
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


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, {}


def _make_ready_project(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (directory / "README.md").write_text("# Demo App\n\nA calm demo.\n",
                                         encoding="utf-8")
    (directory / "app.py").write_text(
        'def greet(name):\n    return "hi " + name\n', encoding="utf-8")
    return directory


def _dirty_project(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "app.py").write_text(
        "import subprocess\nsubprocess.run('ls', shell=True)\n",
        encoding="utf-8")
    return directory


# ---------------------------------------------------------------------------
# A - engine shape, never-raise, pruning
# ---------------------------------------------------------------------------

def test_ready_project_returns_ready_shape(tmp_path):
    result = write_guard.run_pre_release_audit(
        str(_make_ready_project(tmp_path / "clean")))
    assert set(result) >= {"ok", "status", "summary", "findings",
                           "fix_prompt"}
    assert result["status"] == "ready"
    assert result["ok"] is True
    assert result["findings"] == []
    assert result["fix_prompt"] == ""
    assert isinstance(result["summary"], str) and result["summary"]


def test_missing_target_is_blocked_never_raises():
    result = write_guard.run_pre_release_audit(
        str(ROOT / "tests" / "definitely-missing-audit-target"))
    assert result["status"] == "blocked"
    assert result["ok"] is False
    assert result["findings"]
    assert result["findings"][0]["category"] == "target"


def test_empty_dir_needs_attention(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = write_guard.run_pre_release_audit(str(empty))
    assert result["status"] == "needs_attention"
    assert result["ok"] is False
    categories = {f["category"] for f in result["findings"]}
    assert "release" in categories


def test_finding_entry_shape(tmp_path):
    result = write_guard.run_pre_release_audit(
        str(_dirty_project(tmp_path / "dirty")))
    assert result["findings"]
    for finding in result["findings"]:
        assert set(finding) >= {"severity", "category", "file", "line",
                                "message"}
        assert finding["severity"] in ("high", "medium", "low")
        assert isinstance(finding["file"], str)
        assert isinstance(finding["line"], int)
        assert isinstance(finding["message"], str) and finding["message"]


def test_prunes_venv_git_worktrees_backups(tmp_path):
    target = _make_ready_project(tmp_path / "pruned")
    for junk_dir in ("venv", ".git", ".worktrees", ".harness_backups"):
        junk = target / junk_dir
        junk.mkdir()
        (junk / "payload.py").write_text(
            "import subprocess\nsubprocess.run('x', shell=True)\n",
            encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    assert result["status"] == "ready", result["findings"]


def test_fix_prompt_ready_when_findings(tmp_path):
    result = write_guard.run_pre_release_audit(
        str(_dirty_project(tmp_path / "dirty")))
    assert result["fix_prompt"]
    assert "audit" in result["fix_prompt"].lower()


def test_junk_and_unreadable_files_never_raise(tmp_path, monkeypatch):
    target = tmp_path / "junk"
    target.mkdir()
    (target / "broken.py").write_text("def (:\n", encoding="utf-8")
    (target / "bad.py").write_text("x = 1\n", encoding="utf-8")
    real_read = Path.read_text

    def flaky(self, *args, **kwargs):
        if self.name == "bad.py":
            raise OSError("unreadable")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky)
    result = write_guard.run_pre_release_audit(str(target))
    assert isinstance(result, dict) and result["status"]


# ---------------------------------------------------------------------------
# B - the seven audit categories
# ---------------------------------------------------------------------------

def test_security_baseline_finding(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "app.py").write_text(
        "import subprocess\nsubprocess.run('ls', shell=True)\n",
        encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "security" in cats
    assert result["status"] == "blocked"


def test_secret_masked_in_findings(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    token = "sk-" + "ab" * 20
    (target / "keys.py").write_text('TOKEN = "%s"\n' % token,
                                    encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    messages = " ".join(f["message"] for f in result["findings"])
    assert "***" in messages
    assert token not in messages


def test_home_path_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    home = "/ho" + "me/alice/app"
    (target / "paths.py").write_text('DATA = "%s/data.json"\n' % home,
                                     encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    messages = " ".join(f["message"] for f in result["findings"]).lower()
    assert "machine fact" in messages
    assert "alice" in messages


def test_non_atomic_json_write_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "state.py").write_text(
        "from pathlib import Path\n"
        "Path('state.json').write_text('{}')\n", encoding="utf-8")
    (target / "state2.py").write_text(
        "open('cache.json', 'w').write('{}')\n", encoding="utf-8")
    (target / "state3.py").write_text(
        "open('notes.txt', 'w').write('x')\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "atomicity" in cats


def test_atomic_json_write_clean(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "state.py").write_text(
        "import tempfile, os\n"
        "def save(state):\n"
        "    fd, tmp = tempfile.mkstemp(suffix='.json')\n"
        "    os.write(fd, str(state).encode())\n"
        "    os.close(fd)\n"
        "    os.replace(tmp, 'state.json')\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "atomicity" not in cats


def test_socket_leak_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "net.py").write_text(
        "import socket\n"
        "def fetch():\n"
        "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "    s.connect(('example.net', 80))\n"
        "    return s\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "leaks" in cats


def test_managed_handles_clean(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "net.py").write_text(
        "import socket, subprocess\n"
        "def fetch():\n"
        "    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:\n"
        "        return s.getsockname()\n"
        "def run():\n"
        "    return subprocess.Popen(['true']).wait()\n"
        "def closed():\n"
        "    s = socket.socket()\n"
        "    s.close()\n"
        "    return s\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "leaks" not in cats


def test_popen_bare_statement_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "run.py").write_text(
        "import subprocess\n"
        "subprocess.Popen(['payload.sh'])\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    leaks = [f for f in result["findings"] if f["category"] == "leaks"]
    assert leaks


def test_license_and_readme_presence(tmp_path):
    target = tmp_path / "t"
    target.mkdir()
    (target / "app.py").write_text("x = 1\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    release = [f for f in result["findings"] if f["category"] == "release"]
    assert len(release) == 2
    (target / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (target / "README.md").write_text("# t\n", encoding="utf-8")
    result2 = write_guard.run_pre_release_audit(str(target))
    assert not [f for f in result2["findings"]
                if f["category"] == "release"]


def test_personal_fan_use_manifest_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "assets.json").write_text(
        '{"license": "personal-fan-use"}\n', encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "ip_readiness" in cats
    assert result["status"] == "blocked"


def test_dependency_wildcards_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "requirements.txt").write_text(
        "# pinned below\nrequests==*\nflask>=1.0\n", encoding="utf-8")
    (target / "package.json").write_text(
        '{\n  "dependencies": {\n    "dep": "*"\n  }\n}\n',
        encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    deps = [f for f in result["findings"]
            if f["category"] == "dependencies"]
    assert deps and "wildcard" in deps[0]["message"].lower()
    target2 = _make_ready_project(tmp_path / "t2")
    (target2 / "requirements.txt").write_text(
        "requests==2.31.0\n", encoding="utf-8")
    result2 = write_guard.run_pre_release_audit(str(target2))
    assert not [f for f in result2["findings"]
                if f["category"] == "dependencies"]


def test_copyleft_license_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nlicense = "GPL-3.0-or-later"\n',
        encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    deps = [f for f in result["findings"]
            if f["category"] == "dependencies"]
    assert deps and "copyleft" in deps[0]["message"].lower()
    target2 = _make_ready_project(tmp_path / "t2")
    (target2 / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nlicense = "MIT"\n', encoding="utf-8")
    result2 = write_guard.run_pre_release_audit(str(target2))
    assert not [f for f in result2["findings"]
                if f["category"] == "dependencies"]


def test_privacy_endpoints_and_disclosure_draft(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "api.py").write_text(
        "import requests\n"
        "requests.get('https://api.example.net/v1/status')\n",
        encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    cats = {f["category"] for f in result["findings"]}
    assert "privacy" in cats
    draft = result.get("privacy_disclosure_draft") or ""
    assert "api.example.net" in draft
    (target / "PRIVACY.md").write_text("# Privacy\nAll good.\n",
                                       encoding="utf-8")
    result2 = write_guard.run_pre_release_audit(str(target))
    assert "privacy" not in {f["category"] for f in result2["findings"]}
    target3 = _make_ready_project(tmp_path / "t3")
    (target3 / "local.py").write_text(
        "import requests\n"
        "requests.get('http://127.0.0.1:9999/health')\n", encoding="utf-8")
    result3 = write_guard.run_pre_release_audit(str(target3))
    assert "privacy" not in {f["category"] for f in result3["findings"]}
    assert not result3.get("privacy_disclosure_draft")


def test_corrupt_save_resilience(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "load.py").write_text(
        "import json\n"
        "def load(path):\n"
        "    return json.loads(open(path).read())\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    res = [f for f in result["findings"]
           if f["category"] == "resilience"]
    assert res
    (target / "load.py").write_text(
        "import json\n"
        "def load(path):\n"
        "    try:\n"
        "        return json.loads(open(path).read())\n"
        "    except (ValueError, OSError):\n"
        "        return {}\n", encoding="utf-8")
    result2 = write_guard.run_pre_release_audit(str(target))
    assert not [f for f in result2["findings"]
                if f["category"] == "resilience"]


def test_unbounded_log_growth_flagged(tmp_path):
    target = _make_ready_project(tmp_path / "t")
    (target / "log.py").write_text(
        "def log(msg):\n"
        "    open('app.log', 'a').write(msg + '\\n')\n", encoding="utf-8")
    result = write_guard.run_pre_release_audit(str(target))
    res = [f for f in result["findings"]
           if f["category"] == "resilience"
           and "log" in f["message"].lower()]
    assert res
    (target / "log.py").write_text(
        "from logging.handlers import RotatingFileHandler\n"
        "handler = RotatingFileHandler('app.log', maxBytes=5000000)\n",
        encoding="utf-8")
    result2 = write_guard.run_pre_release_audit(str(target))
    assert not [f for f in result2["findings"]
                if f["category"] == "resilience"
                and "log" in f["message"].lower()]


# ---------------------------------------------------------------------------
# C - dashboard route: seam-injected 200 / 400 / 405 / end-to-end
# ---------------------------------------------------------------------------

def test_route_posts_through_injectable_seam(base_url, tmp_path, monkeypatch):
    canned = {"ok": False, "status": "needs_attention", "summary": "s",
              "findings": [], "fix_prompt": "",
              "privacy_disclosure_draft": None}
    monkeypatch.setattr(dashboard, "architect_pre_release_audit",
                        lambda target: canned)
    status, body = _post(base_url + "/api/pre-release-audit",
                         {"target_path": str(tmp_path)})
    assert status == 200
    assert body == canned


def test_route_rejects_invalid_target(base_url, tmp_path):
    for payload in ({}, {"target_path": ""}, {"target_path": 123},
                    {"target_path": None}):
        status, body = _post(base_url + "/api/pre-release-audit", payload)
        assert status == 400, payload
        assert body.get("error")
    req = urllib.request.Request(base_url + "/api/pre-release-audit",
                                 data=b"not json", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    assert status == 400


def test_route_get_returns_405(base_url):
    status, _ = _get(base_url + "/api/pre-release-audit")
    assert status == 405


def test_route_end_to_end_real_seam(base_url, tmp_path):
    target = _dirty_project(tmp_path / "app")
    status, body = _post(base_url + "/api/pre-release-audit",
                         {"target_path": str(target)})
    assert status == 200
    assert body["status"] == "blocked"
    assert body["findings"]


def test_seam_callable_directly():
    result = dashboard.architect_pre_release_audit(
        str(ROOT / "tests" / "definitely-missing-audit-target"))
    assert result["status"] == "blocked"
    assert result["ok"] is False


# ---------------------------------------------------------------------------
# D - UI card + i18n pins
# ---------------------------------------------------------------------------

def test_audit_card_ids_present():
    html = dashboard.index_html()
    for dom_id in ("pre-release-audit-btn", "pre-release-audit-output",
                   "pre-release-audit-autofix-btn",
                   "pre-release-audit-target"):
        assert 'id="%s"' % dom_id in html, dom_id


def test_autofix_handler_wired():
    html = dashboard.index_html()
    assert 'onclick="runPreReleaseAudit()"' in html
    assert 'onclick="preReleaseAuditAutoFix()"' in html
    script = html.split("<script>")[1].split("</script>")[0]
    assert "function runPreReleaseAudit()" in script
    assert "function preReleaseAuditAutoFix()" in script
    assert 'getElementById("expand-scope-input")' in script


def test_fetch_route_registered():
    html = dashboard.index_html()
    assert 'fetch("/api/pre-release-audit"' in html
    source = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    assert '"/api/pre-release-audit"' in source


def test_i18n_keys_present_in_all_locales():
    for lang in ("en", "de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        for key in ("pre_release_audit_title", "pre_release_audit_sub",
                    "pre_release_audit_btn",
                    "pre_release_audit_autofix_btn"):
            assert key in table, (lang, key)
            assert table[key]
    html = dashboard.index_html()
    for key in ("pre_release_audit_title", "pre_release_audit_sub",
                "pre_release_audit_btn", "pre_release_audit_autofix_btn"):
        assert 'data-i18n="%s"' % key in html


# ---------------------------------------------------------------------------
# E - harness CLI hook
# ---------------------------------------------------------------------------

def test_cli_hook_runs_engine(tmp_path, monkeypatch, capsys):
    clean = _make_ready_project(tmp_path / "clean")
    monkeypatch.setattr(sys, "argv",
                        ["harness.py", "--pre-release-audit", str(clean)])
    rc = harness._run_pre_release_audit_cli(repo_root=tmp_path)
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["status"] == "ready"
    dirty = _dirty_project(tmp_path / "dirty")
    monkeypatch.setattr(sys, "argv",
                        ["harness.py", "--pre-release-audit", str(dirty)])
    rc = harness._run_pre_release_audit_cli(repo_root=tmp_path)
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["status"] == "blocked"


def test_cli_hook_dispatches_from_main(tmp_path, monkeypatch, capsys):
    clean = _make_ready_project(tmp_path / "clean")
    monkeypatch.setattr(sys, "argv",
                        ["harness.py", "--pre-release-audit", str(clean)])
    with pytest.raises(SystemExit) as excinfo:
        harness.main(repo_root=tmp_path)
    assert excinfo.value.code == 0
    json.loads(capsys.readouterr().out)


# ---------------------------------------------------------------------------
# F - docs pins
# ---------------------------------------------------------------------------

def test_docs_pins():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    harness_arch = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(
        encoding="utf-8")
    assert "## 27." in arch
    assert "## 36." in harness_arch


# ---------------------------------------------------------------------------
# Regression pins - green at red; they protect the frozen behaviour
# ---------------------------------------------------------------------------

def test_i18n_catalog_parity_regression():
    en = set(dashboard.I18N_CATALOG["en"])
    for lang in ("de", "es"):
        assert set(dashboard.I18N_CATALOG[lang]) == en


def test_check_repo_hygiene_clean_dir_regression(tmp_path):
    target = _make_ready_project(tmp_path / "clean")
    assert write_guard.check_repo_hygiene(str(target)) == []