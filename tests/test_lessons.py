"""LESSONS.md persistent project-memory hook (Two-Step TDD, red first)."""
import datetime as dt

import config
import harness
import architect_compiler


def _load_cfg(tmp_path):
    p = tmp_path / "harness_config.json"
    p.write_text("{}", encoding="utf-8")
    return config.load_config(str(p))


def _ticket_cfg(tmp_path, **over):
    cfg = _load_cfg(tmp_path)
    cfg["escalation"] = {"temperatures": [0.7], "tries_per_temp": 2}
    cfg["thermal"]["enabled"] = False
    cfg["context"]["repo_map"]["enabled"] = False
    cfg["verify"]["regression_cmd"] = None
    cfg["schedule"]["cutoff"] = "23:59"
    for k, v in over.items():
        cfg[k] = v
    return cfg


def _ticket(notes="do thing"):
    return {"id": "T1", "title": "t", "status": "pending", "depends_on": [],
            "scope_files": ["mod.py"], "spec_refs": [], "notes": notes,
            "verify_cmd": ".venv/bin/python -m pytest tests/test_t1.py -q"}


class FakeRunCmd:
    def __init__(self, verify_cmd, verify=None):
        self.verify_cmd = verify_cmd
        self.script = verify
        self.calls = []
        self.staged = False
    def __call__(self, cmd, cwd, shell=False, timeout=180, env=None):
        c = " ".join(cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
        self.calls.append(c)
        if c == self.verify_cmd:
            if isinstance(self.script, list) and self.script:
                return self.script.pop(0) if len(self.script) > 1 else self.script[0]
            return self.script or (0, "1 passed in 0.01s\n")
        if c.startswith("git add"):
            self.staged = True; return (0, "")
        if c.startswith("git diff --cached --quiet"):
            return (1, "") if self.staged else (0, "")
        if c.startswith("git commit"):
            self.staged = False; return (0, "")
        return (0, "")


class FakeChat:
    def __init__(self, router=None, replies=None):
        self.calls = []
        self.router = router
        self.replies = list(replies or [])
    def __call__(self, url, model, messages, temperature=1.0, timeout=1800):
        self.calls.append({"url": url, "model": model, "messages": messages,
                           "temperature": temperature})
        if self.router is not None:
            out = self.router(messages, len(self.calls))
            if out is not None:
                return out
        if self.replies:
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ""


def _patch_clock(monkeypatch):
    real_dt = dt.datetime
    class Clock:
        hour = 0; minute = 0
        @staticmethod
        def now():
            return real_dt(2000, 1, 1, 0, 0)
    monkeypatch.setattr(harness.datetime, "datetime", Clock)
    monkeypatch.setattr(harness, "ensure_server", lambda cfg, role, **k: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)


def test_default_config_includes_lessons():
    assert "LESSONS.md" in config.DEFAULT_CONFIG["context"]["default_docs"]

def test_build_ticket_prompt_skips_missing_lessons_silently(tmp_path):
    wt = tmp_path / "wt"; wt.mkdir()
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    cfg = _load_cfg(tmp_path)
    msgs = harness.build_ticket_prompt(cfg, wt, _ticket())
    assert isinstance(msgs, list) and msgs[-1]["content"]
    assert "LESSONS.md" not in msgs[-1]["content"]

def test_build_ticket_prompt_includes_lessons_when_present(tmp_path):
    wt = tmp_path / "wt"; wt.mkdir()
    (wt / "LESSONS.md").write_text("Always run tests before committing.\n", encoding="utf-8")
    cfg = _load_cfg(tmp_path)
    msgs = harness.build_ticket_prompt(cfg, wt, _ticket())
    assert '<doc path="LESSONS.md">' in msgs[-1]["content"]
    assert "Always run tests before committing." in msgs[-1]["content"]

def test_append_lesson_basic_and_dedup(tmp_path):
    wt = tmp_path / "wt"; wt.mkdir()
    assert harness.append_lesson(wt, "T1", "Run tests before committing.") is True
    assert harness.append_lesson(wt, "T1", "Run tests before committing.") is False
    text = (wt / "LESSONS.md").read_text(encoding="utf-8")
    assert text.count("Run tests before committing.") == 1
    assert "T1" in text

def test_append_lesson_empty_is_noop(tmp_path):
    wt = tmp_path / "wt"; wt.mkdir()
    assert harness.append_lesson(wt, "T1", "   ") is False
    assert not (wt / "LESSONS.md").exists()

def test_append_lesson_collapses_multiline_and_caps(tmp_path):
    wt = tmp_path / "wt"; wt.mkdir()
    assert harness.append_lesson(wt, "T1", "first\nsecond line") is True
    assert "first second line" in (wt / "LESSONS.md").read_text(encoding="utf-8")
    for i in range(5):
        harness.append_lesson(wt, "T1", f"lesson {i}", max_lines=3)
    lines = (wt / "LESSONS.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and "lesson 4" in lines[-1]

def test_append_lesson_cap_keeps_most_recent(tmp_path):
    wt = tmp_path / "wt"; wt.mkdir()
    for i in range(5):
        harness.append_lesson(wt, "T1", f"rule {i}", max_lines=3)
    text = (wt / "LESSONS.md").read_text(encoding="utf-8")
    assert "rule 0" not in text and "rule 1" not in text
    assert "rule 4" in text and "rule 2" in text


def test_execute_ticket_failure_extracts_lesson(tmp_path, monkeypatch):
    wt = tmp_path / "wt"; (wt / "tests").mkdir(parents=True)
    (wt / "ARCHITECTURE.md").write_text("# arch\n", encoding="utf-8")
    t = _ticket()
    fail = (1, "1 failed in 0.3s\nFAILED tests/test_t1.py::test_a - boom\n")
    fake = FakeRunCmd(t["verify_cmd"], verify=fail)
    def router(messages, n):
        blob = messages[-1]["content"]
        if "LESSONS" in blob or "lesson" in blob.lower():
            return "Always run the scoped verify before committing."
        return '<file path="mod.py">\nVALUE: int = 1\n</file>\n'
    chat = FakeChat(router=router)
    _patch_clock(monkeypatch)
    monkeypatch.setattr(harness, "run_cmd", fake)
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _ticket_cfg(tmp_path)
    ok, detail, attempts = harness.execute_ticket(cfg, wt, t)
    assert ok is False and len(attempts) == 2
    lessons = (wt / "LESSONS.md").read_text(encoding="utf-8")
    assert "Always run the scoped verify before committing." in lessons
    assert "T1" in lessons

def test_run_morning_triage_extracts_lessons_for_blockers(tmp_path, monkeypatch):
    wt = tmp_path / "wt"; wt.mkdir()
    _patch_clock(monkeypatch)
    chat = FakeChat(replies=["Use the existing fixture instead of hand-writing setup."])
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _ticket_cfg(tmp_path)
    manifest = {"tickets": [
        {"id": "T2", "title": "x", "status": "blocked",
         "result": "LOCAL: fixture setup duplicated", "notes": ""},
        {"id": "T3", "title": "y", "status": "done", "result": "", "notes": ""},
    ]}
    harness.run_morning_triage(cfg, wt, manifest, "main")
    assert chat.calls
    lessons = (wt / "LESSONS.md").read_text(encoding="utf-8")
    assert "Use the existing fixture instead of hand-writing setup." in lessons
    assert "T2" in lessons

def test_run_morning_triage_no_blockers_no_lessons(tmp_path, monkeypatch):
    wt = tmp_path / "wt"; wt.mkdir()
    _patch_clock(monkeypatch)
    chat = FakeChat(replies=["should not be used"])
    monkeypatch.setattr(harness, "chat_completion", chat)
    cfg = _ticket_cfg(tmp_path)
    harness.run_morning_triage(cfg, wt, {"tickets": [{"id": "T1", "status": "done"}]}, "main")
    assert chat.calls == []
    assert not (wt / "LESSONS.md").exists()

def test_architect_load_existing_context_reads_lessons(tmp_path):
    (tmp_path / "LESSONS.md").write_text("Prefer stdlib only.\n", encoding="utf-8")
    ctx = architect_compiler.load_existing_context(tmp_path)
    assert ctx.get("lessons_md") == "Prefer stdlib only.\n"

def test_architect_stage_prompts_include_lessons():
    ctx = {"lessons_md": "Prefer stdlib only."}
    assert "<lessons>" in architect_compiler.build_architecture_prompt("hi", existing_context=ctx)
    assert "Prefer stdlib only." in architect_compiler.build_architecture_prompt("hi", existing_context=ctx)
    assert "<lessons>" in architect_compiler.build_tasks_prompt("# arch", "hi", existing_context=ctx)
    manifest = {"tickets": [{"id": "T1", "title": "x", "scope_files": ["a.py"],
                             "verify_cmd": "pytest tests/test_a.py -q", "notes": "n"}]}
    assert "<lessons>" in architect_compiler.build_tests_prompt("# arch", manifest, existing_context=ctx)

def test_architect_no_lessons_no_block():
    assert "<lessons>" not in architect_compiler.build_architecture_prompt("hi")
    assert "<lessons>" not in architect_compiler.build_architecture_prompt("hi", existing_context={})

def test_architect_lessons_clipped():
    ctx = {"lessons_md": "A" * 12000}
    prompt = architect_compiler.build_architecture_prompt("hi", existing_context=ctx)
    assert "[middle truncated]" in prompt

