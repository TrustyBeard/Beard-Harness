"""T79 red suite: Stage-2 Context Distilling, Resilient JSON Extraction,
1-Shot Format-Repair Retry & Rejected Reply Persistence
(ARCHITECTURE.md §29, HARNESS_ARCHITECTURE.md §38).

Two-Step TDD: committed red before the architect_compiler green phase
lands. Sections: A resilient extract_fenced_json, B the one-shot
Stage-2 format-repair retry, C bounded distill injection, D the
stage_reject.log diagnostics, E frozen regression pins, F docs +
manifest + gitignore pins. Hermetic per ARCHITECTURE.md §6.5/§7:
scripted chat seams, tmp_path targets, no network, no real sleeps.
Machine-fact fixtures are constructed from safe fragments so this file
never trips the repo hygiene scanners (T45/T46 §15.4).
"""
import json
import re
from pathlib import Path

import architect_compiler as ac
import boa

ROOT = Path(__file__).resolve().parent.parent

ARCH_MD = (
    "# Demo\n\n"
    "## Overview\nA demo project.\n\n"
    "## Directory Layout\ncore.py, cli.py\n\n"
    "## Data & Schema Contracts\nNone.\n\n"
    "## Module Boundaries & Exact Function Signatures\n"
    "def func_a() -> int: ...\n\n"
    "## Error Handling & Invariants\nRaise ValueError.\n\n"
    "## Testability Rules\ntmp_path only, no sleeps.\n"
)

CLEAN_TEST_SRC = (
    "def test_demo_passes():\n"
    "    assert True\n"
)


def make_manifest():
    return {
        "project_name": "demo",
        "tickets": [
            {"id": "T1", "title": "core module", "depends_on": [],
             "scope_files": ["core.py", "tests/test_demo.py"],
             "spec_refs": ["ARCHITECTURE.md §3"],
             "verify_cmd": ".venv/bin/python -m pytest tests/test_demo.py -q",
             "notes": "core.func_a, core.func_b"},
            {"id": "T2", "title": "cli wrapper", "depends_on": ["T1"],
             "scope_files": ["cli.py", "tests/test_cli.py"],
             "spec_refs": ["ARCHITECTURE.md §4"],
             "verify_cmd": ".venv/bin/python -m pytest tests/test_cli.py -q",
             "notes": "cli.main"},
        ],
    }


def md_fence(body, lang="markdown"):
    return f"```{lang}\n{body}```"


def file_block(path, body):
    return f'<file path="{path}">\n{body}</file>'


def stage_replies():
    return [md_fence(ARCH_MD),
            md_fence(json.dumps(make_manifest()), lang="json"),
            file_block("tests/test_demo.py", CLEAN_TEST_SRC)]


class FakeChat:
    """Scripted chat seam - replies.pop(0) raises IndexError when a test
    exhausts the script, which the compiler's best-effort repair guards
    absorb exactly like a live seam failure."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0)


class FakeRun:
    def __init__(self, rc=0, out="collected 2 items"):
        self.rc = rc
        self.out = out
        self.calls = []

    def __call__(self, cmd, cwd, timeout=180):
        self.calls.append((cmd, cwd, timeout))
        return self.rc, self.out


def _compile(tmp_path, chat, transcript=None, run=None, target_name="w"):
    target = tmp_path / target_name
    if chat is None:
        chat = FakeChat(stage_replies())
    if transcript is None:
        transcript = [{"role": "user", "content": "Build a demo project"}]
    ok, manifest, errors, written = ac.compile_project(
        {}, transcript, str(target), chat, run or FakeRun())
    return ok, manifest, errors, written, chat, target


def _reject_log(target):
    path = target / ".harness_backups" / "stage_reject.log"
    if not path.is_file():
        return None
    return [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _transcript_payload(prompt):
    start = prompt.index("<transcript>\n") + len("<transcript>\n")
    end = prompt.index("\n</transcript>")
    return prompt[start:end]


# --- A. Resilient extract_fenced_json (T79 §29) ------------------------------

def test_extract_strips_closed_think_block():
    text = ('<think>\n```json\n{"fake": 1}\n```\nreasoning\n</think>\n'
            '```json\n{"real": 2}\n```')
    assert ac.extract_fenced_json(text) == {"real": 2}


def test_extract_think_only_json_is_none():
    text = '<think>```json\n{"a": 1}\n```</think>'
    assert ac.extract_fenced_json(text) is None


def test_extract_unclosed_think_consumes_to_eof():
    text = '<think> let me reason ```json\n{"a": 1}\n```'
    assert ac.extract_fenced_json(text) is None


def test_extract_think_tags_case_insensitive():
    text = '<THINK>noise</THINK>\n```json\n{"k": 1}\n```'
    assert ac.extract_fenced_json(text) == {"k": 1}


def test_extract_untagged_fence_fallback():
    text = 'prose\n```\n{"k": 3}\n```\nmore'
    assert ac.extract_fenced_json(text) == {"k": 3}


def test_extract_first_valid_dict_fence_wins():
    text = '```\nnot json\n```\n```\n{"k": 4}\n```'
    assert ac.extract_fenced_json(text) == {"k": 4}


def test_extract_tagged_nonjson_fence_fallback():
    text = '```python\n{"k": 5}\n```'
    assert ac.extract_fenced_json(text) == {"k": 5}


def test_extract_balanced_prose_object():
    text = 'Sure! Here you go: {"project_name": "demo"} - enjoy'
    assert ac.extract_fenced_json(text) == {"project_name": "demo"}


def test_extract_balanced_scan_is_string_aware():
    text = 'prefix {"k": "}", "j": 1} suffix'
    assert ac.extract_fenced_json(text) == {"k": "}", "j": 1}


def test_extract_array_only_is_none():
    text = 'here [1, 2] there'
    assert ac.extract_fenced_json(text) is None


def test_extract_nested_outermost_wins():
    text = '{"a": {"b": 1}} trailing {"c": 2}'
    assert ac.extract_fenced_json(text) == {"a": {"b": 1}}


def test_extract_first_parseable_span_wins():
    text = '{"broken": } and {"k": 6}'
    assert ac.extract_fenced_json(text) == {"k": 6}


def test_extract_balanced_scan_handles_escaped_quotes():
    text = 'note {"msg": "say \\"hi\\""} end'
    assert ac.extract_fenced_json(text) == {"msg": 'say "hi"'}


def test_extract_non_string_is_none():
    assert ac.extract_fenced_json(42) is None
    assert ac.extract_fenced_json(None) is None


def test_extract_json_fence_stays_terminal():
    # a ```json fence is authoritative: invalid content never falls
    # through to the untagged/balanced fallbacks
    text = '```json\n{oops\n```\n```\n{"k": 7}\n```'
    assert ac.extract_fenced_json(text) is None


# --- B. One-shot Stage-2 format-repair retry (T79 §29) -----------------------

def test_stage2_repair_retry_succeeds(tmp_path):
    replies = [md_fence(ARCH_MD), md_fence("{not json", lang="json"),
               md_fence(json.dumps(make_manifest()), lang="json"),
               file_block("tests/test_demo.py", CLEAN_TEST_SRC)]
    ok, manifest, errors, written, chat, target = _compile(
        tmp_path, FakeChat(replies), transcript="idea")
    assert ok is True, errors
    assert len(chat.prompts) == 4
    assert "REPAIR NOTE" in chat.prompts[2]
    assert "ONLY one ```json fenced block" in chat.prompts[2]
    assert (target / "tasks.json").is_file()


def test_stage2_repair_on_invalid_manifest(tmp_path):
    bad = make_manifest()
    bad["tickets"][1]["scope_files"] = ["core.py", "tests/test_demo.py"]
    replies = [md_fence(ARCH_MD), md_fence(json.dumps(bad), lang="json"),
               md_fence(json.dumps(make_manifest()), lang="json"),
               file_block("tests/test_demo.py", CLEAN_TEST_SRC)]
    ok, manifest, errors, written, chat, target = _compile(
        tmp_path, FakeChat(replies), transcript="idea")
    assert ok is True, errors
    assert len(chat.prompts) == 4
    assert "REPAIR NOTE" in chat.prompts[2]
    assert (target / "tasks.json").is_file()


def test_stage2_retry_failure_keeps_frozen_error(tmp_path):
    replies = [md_fence(ARCH_MD), md_fence("{not json", lang="json"),
               md_fence("{still not json", lang="json")]
    ok, manifest, errors, written, chat, target = _compile(
        tmp_path, FakeChat(replies), transcript="idea")
    assert ok is False and manifest is None
    assert errors[0].startswith("stage 2")
    assert len(chat.prompts) == 3
    assert not (target / "tasks.json").exists()


def test_stage2_retry_seam_exception_is_best_effort(tmp_path):
    replies = [md_fence(ARCH_MD), md_fence("{not json", lang="json")]
    ok, manifest, errors, written, chat, target = _compile(
        tmp_path, FakeChat(replies), transcript="idea")
    assert ok is False
    assert errors[0].startswith("stage 2")
    # the retry IS sent; the exhausted-script IndexError is absorbed by
    # the repair guard (stage 1 + stage 2 initial + retry)
    assert len(chat.prompts) == 3


def test_stage2_retry_adopts_only_clean_manifests(tmp_path):
    bad = make_manifest()
    bad["tickets"][1]["scope_files"] = ["core.py", "tests/test_demo.py"]
    replies = [md_fence(ARCH_MD), md_fence("{not json", lang="json"),
               md_fence(json.dumps(bad), lang="json")]
    ok, manifest, errors, written, chat, target = _compile(
        tmp_path, FakeChat(replies), transcript="idea")
    assert ok is False
    assert errors[0].startswith("stage 2")
    assert "no valid ```json block" in errors[0]
    assert not (target / "tasks.json").exists()


def test_stage2_repair_note_constant():
    assert "REPAIR NOTE" in ac.STAGE2_REPAIR_NOTE
    assert "ONLY one ```json fenced block" in ac.STAGE2_REPAIR_NOTE
    assert "no prose" in ac.STAGE2_REPAIR_NOTE


# --- C. Bounded distill injection into Stage 1/2 (T79 §29) -------------------

_BLOAT_CHATTER = ("hmm okay so that is interesting indeed",
                  "let me ponder that little detail a bit more",
                  "oh wow that sounds quite nice to me")


def _bloated_transcript():
    msgs = [{"role": "user",
             "content": "Build a habit tracker CLI with SQLite storage"}]
    for i in range(150):
        msgs.append({"role": "assistant", "content": _BLOAT_CHATTER[i % 3]})
        msgs.append({"role": "user", "content": _BLOAT_CHATTER[(i + 1) % 3]})
    msgs.append({"role": "assistant",
                 "content": "- SQLite storage keeps the streak history"})
    return msgs


def test_bloated_transcript_is_distilled_in_prompts(tmp_path):
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, _ = _compile(
        tmp_path, chat, transcript=_bloated_transcript())
    assert ok is True, errors
    for prompt in (chat.prompts[0], chat.prompts[1]):
        payload = _transcript_payload(prompt)
        assert "Build a habit tracker CLI" in payload
        assert "SQLite storage keeps the streak history" in payload
        assert "hmm okay so that is interesting" not in payload
        assert "let me ponder that little detail" not in payload
        assert len(payload) < 5000


def test_distill_clip_caps_the_payload_at_12000(tmp_path):
    spec_lines = [ac.CONSENSUS_OPENING]
    for i in range(40):
        spec_lines.append("- Keep the " + ("habit" * 80)
                          + " streak logic in core.py line " + str(i))
    spec_lines.append(ac.CONSENSUS_CLOSING)
    transcript = [{"role": "user", "content": "Build a habit tracker CLI"},
                  {"role": "assistant", "content": "\n".join(spec_lines)}]
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, _ = _compile(tmp_path, chat, transcript=transcript)
    assert ok is True, errors
    payload = _transcript_payload(chat.prompts[0])
    assert len(payload) <= 12000
    assert boa.MIDDLE_SEPARATOR in payload
    assert payload.startswith("# Approved Plan (distilled)")
    assert "Build a habit tracker CLI" in payload


def test_single_turn_transcript_survives_distill(tmp_path):
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, _ = _compile(
        tmp_path, chat, transcript="Build a tiny todo CLI")
    assert ok is True, errors
    assert "Build a tiny todo CLI" in _transcript_payload(chat.prompts[0])
    assert "Build a tiny todo CLI" in _transcript_payload(chat.prompts[1])


def test_empty_transcript_shape_stays_identical(tmp_path):
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, _ = _compile(tmp_path, chat, transcript=[])
    assert ok is True, errors
    assert _transcript_payload(chat.prompts[0]) == ""
    assert "<transcript>\n\n</transcript>" in chat.prompts[0]


def test_distill_exception_falls_back_to_raw(tmp_path, monkeypatch):
    def raiser(messages):
        raise RuntimeError("boom")
    monkeypatch.setattr(ac, "distill_approved_plan", raiser)
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, _ = _compile(
        tmp_path, chat, transcript=_bloated_transcript())
    assert ok is True, errors
    payload = _transcript_payload(chat.prompts[0])
    assert "hmm okay so that is interesting" in payload


def test_distill_non_string_falls_back_to_raw(tmp_path, monkeypatch):
    monkeypatch.setattr(ac, "distill_approved_plan",
                        lambda messages: 42)
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, _ = _compile(
        tmp_path, chat, transcript="Build a demo project")
    assert ok is True, errors
    assert "Build a demo project" in _transcript_payload(chat.prompts[0])


def test_bounded_plan_text_unit(monkeypatch):
    transcript = [{"role": "user", "content": "Build a demo project"}]
    bounded = ac._bounded_plan_text(transcript)
    assert bounded.startswith("# Approved Plan (distilled)")
    assert len(bounded) <= 12000
    assert ac._bounded_plan_text([]) == []
    monkeypatch.setattr(ac, "distill_approved_plan", lambda messages: "")
    assert ac._bounded_plan_text(transcript) is transcript


# --- D. stage_reject.log diagnostics (T79 §29) -------------------------------

def test_reject_log_stage1_no_fence(tmp_path):
    chat = FakeChat(["just prose, no fence"])
    ok, _, errors, _, _, target = _compile(tmp_path, chat,
                                           transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert entries is not None
    assert len(entries) == 1
    assert entries[0]["stage"] == "stage 1"
    assert "markdown" in entries[0]["reason"]
    assert entries[0]["excerpt"] == "just prose, no fence"
    assert re.fullmatch(r"\d{8}-\d{6}", entries[0]["ts"])


def test_reject_log_stage1_truncated(tmp_path):
    chat = FakeChat(["```markdown\n# Only\n\n## Overview\nthin text"])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 1
    assert "truncat" in entries[0]["reason"]


def test_reject_log_stage1_sections_exhausted_retry(tmp_path):
    thin = md_fence("# Only\n\n## Overview\nthin\n")
    chat = FakeChat([thin])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 1
    assert entries[0]["stage"] == "stage 1"
    assert "missing section" in entries[0]["reason"]


def test_reject_log_stage1_failed_retry_reply(tmp_path):
    thin = md_fence("# Only\n\n## Overview\nthin\n")
    chat = FakeChat([thin, thin])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 2
    assert entries[0]["excerpt"] == thin
    assert entries[1]["excerpt"] == thin


def test_reject_log_stage1_unusable_retry_reply(tmp_path):
    thin = md_fence("# Only\n\n## Overview\nthin\n")
    chat = FakeChat([thin, "still no document here at all"])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 2
    assert entries[1]["excerpt"] == "still no document here at all"
    assert "unusable" in entries[1]["reason"]


def test_reject_log_stage1_mixed_errors_no_retry(tmp_path):
    mixed = md_fence("# Only\n\n## Overview\n\n## Directory Layout\nx\n")
    chat = FakeChat([mixed])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 1
    assert "empty section" in entries[0]["reason"]


def test_reject_log_stage2_bad_json(tmp_path):
    replies = [md_fence(ARCH_MD), md_fence("{not json", lang="json")]
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 1
    assert entries[0]["stage"] == "stage 2"
    assert "json" in entries[0]["reason"]


def test_reject_log_stage2_failed_retry(tmp_path):
    replies = [md_fence(ARCH_MD), md_fence("{not json", lang="json"),
               md_fence("{still bad", lang="json")]
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 2
    assert all(e["stage"] == "stage 2" for e in entries)
    assert entries[0]["excerpt"] == replies[1]
    assert entries[1]["excerpt"] == replies[2]


def test_reject_log_stage2_invalid_manifest_retry(tmp_path):
    bad = make_manifest()
    bad["tickets"][1]["scope_files"] = ["core.py", "tests/test_demo.py"]
    replies = [md_fence(ARCH_MD), md_fence(json.dumps(bad), lang="json"),
               md_fence("{also bad", lang="json")]
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 2
    assert "overlap" in entries[0]["reason"]
    assert entries[1]["excerpt"] == replies[2]


def test_reject_log_stage3_no_blocks(tmp_path):
    replies = stage_replies()
    replies[2] = "no file blocks at all here"
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    assert any("stage 3" in e for e in errors)
    entries = _reject_log(target)
    assert len(entries) == 1
    assert entries[0]["stage"] == "stage 3"
    assert "file path" in entries[0]["reason"]


def test_reject_log_stage3_failed_retry(tmp_path):
    replies = stage_replies()
    replies[2] = "no file blocks"
    chat = FakeChat(replies + ["still no blocks"])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 2
    assert entries[1]["excerpt"] == "still no blocks"


def test_reject_log_stage3_offenders(tmp_path):
    replies = stage_replies()
    replies[2] = file_block("tests/test_bad.py",
                            "import time\n\n\ndef test_a():\n    time.sleep(1)\n")
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 1
    assert entries[0]["stage"] == "stage 3"
    assert "sleep" in entries[0]["reason"]


def test_reject_log_stage3_retry_blocks_adopted(tmp_path):
    replies = [md_fence(ARCH_MD),
               md_fence(json.dumps(make_manifest()), lang="json"),
               "no blocks here",
               file_block("tests/test_demo.py", CLEAN_TEST_SRC)]
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is True, errors
    entries = _reject_log(target)
    assert len(entries) == 1  # only the initial no-blocks reject logged


def test_reject_log_stage3_retry_still_offending(tmp_path):
    bad = file_block("tests/test_bad.py",
                     "import time\n\n\ndef test_a():\n    time.sleep(1)\n")
    replies = [md_fence(ARCH_MD),
               md_fence(json.dumps(make_manifest()), lang="json"), bad, bad]
    chat = FakeChat(replies)
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 2
    assert "sleep" in entries[0]["reason"]
    assert "sleep" in entries[1]["reason"]


def test_reject_log_stage3_collect_failure(tmp_path):
    chat = FakeChat(stage_replies())
    run = FakeRun(rc=1, out="ERROR: collection failed")
    ok, _, errors, _, _, target = _compile(tmp_path, chat,
                                           transcript="idea", run=run)
    assert ok is False
    entries = _reject_log(target)
    assert len(entries) == 1
    assert entries[0]["stage"] == "stage 3"
    assert "collect" in entries[0]["reason"]


def test_reject_log_success_writes_nothing(tmp_path):
    chat = FakeChat(stage_replies())
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is True, errors
    assert _reject_log(target) is None


def test_reject_log_sanitizes_machine_facts(tmp_path):
    # synthetic fixture - constructed from safe fragments (T46 §15.4)
    home = "/ho" + "me/alice/secret"
    secret = "sk-" + "a1b2c3d4e5f6g7h8"
    chat = FakeChat(["prose " + home + " " + secret])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    excerpt = entries[0]["excerpt"]
    assert "alice" not in excerpt
    assert secret not in excerpt


def test_reject_log_excerpt_is_clipped(tmp_path):
    chat = FakeChat(["x" * 5000])
    ok, _, errors, _, _, target = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    entries = _reject_log(target)
    assert len(entries[0]["excerpt"]) <= 400
    assert boa.MIDDLE_SEPARATOR in entries[0]["excerpt"]


def test_reject_log_stays_bounded(tmp_path):
    target = tmp_path / "w"
    target.mkdir(parents=True)
    backups = target / ".harness_backups"
    backups.mkdir()
    junk = "\n".join('{"old": %d}' % i for i in range(250))
    (backups / "stage_reject.log").write_text(junk + "\n", encoding="utf-8")
    chat = FakeChat(["prose"])
    ok, _, errors, _, _, _ = _compile(tmp_path, chat, transcript="idea")
    assert ok is False
    lines = (backups / "stage_reject.log").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == ac._STAGE_REJECT_LOG_MAX_LINES
    entry = json.loads(lines[-1])
    assert entry["stage"] == "stage 1"
    assert '"old": 0' not in lines[0]


def test_reject_log_never_raises(tmp_path, monkeypatch):
    def raiser(path, text):
        raise OSError("disk on fire")
    monkeypatch.setattr(ac, "atomic_write_text", raiser)
    chat = FakeChat(["just prose, no fence"])
    ok, _, errors, written, _, target = _compile(tmp_path, chat,
                                                 transcript="idea")
    assert ok is False
    assert errors and errors[0].startswith("stage 1")  # compile unaffected
    assert not (target / ".harness_backups" / "stage_reject.log").exists()


# --- E. Frozen regression pins (T13/T48/T56/T64 contracts) -------------------

def test_frozen_extract_fenced_json_pins():
    assert ac.extract_fenced_json("```json\n{\"k\": 2}\n```") == {"k": 2}
    assert ac.extract_fenced_json("```json\nnot json\n```") is None
    assert ac.extract_fenced_json("```json\n[1, 2]\n```") is None
    assert ac.extract_fenced_json("no fence") is None


def test_frozen_extract_fenced_block_pins():
    text = "prose\n```json\n{\"a\": 1}\n```\ntrailing"
    assert ac.extract_fenced_block(text, "json") == '{"a": 1}\n'
    assert ac.extract_fenced_block("```markdown\n# Doc\n```", "markdown") \
        == "# Doc\n"
    assert ac.extract_fenced_block("no fences here", "json") is None


def test_frozen_success_prompt_count(tmp_path):
    chat = FakeChat(stage_replies())
    ok, _, errors, written, chat, target = _compile(
        tmp_path, chat, transcript="idea")
    assert ok is True, errors
    assert len(chat.prompts) == 3
    assert set(written) == {"ARCHITECTURE.md", "tasks.json",
                            "tests/test_demo.py"}


def test_frozen_stage_error_prefixes(tmp_path):
    chat = FakeChat(["just prose, no fence"])
    ok, _, errors, _, _, _ = _compile(tmp_path, chat, transcript="idea",
                                      target_name="w1")
    assert ok is False and errors[0].startswith("stage 1")
    chat2 = FakeChat([md_fence(ARCH_MD), md_fence("{not json", lang="json")])
    ok2, _, errors2, _, _, _ = _compile(tmp_path, chat2, transcript="idea",
                                        target_name="w2")
    assert ok2 is False and errors2[0].startswith("stage 2")


def test_frozen_builder_prompt_pins():
    prompt = ac.build_architecture_prompt(
        [{"role": "user", "content": "I want a tiny todo CLI."}])
    for name in ac.STAGE1_SECTIONS:
        assert name in prompt
    assert "I want a tiny todo CLI." in prompt
    assert "```markdown" in prompt
    tasks = ac.build_tasks_prompt(ARCH_MD, "a transcript")
    assert "a transcript" in tasks
    assert "```json" in tasks


def test_frozen_zero_transcript_compile(tmp_path):
    chat = FakeChat(stage_replies())
    ok, _, errors, _, chat, _ = _compile(tmp_path, chat, transcript=[])
    assert ok is True, errors
    assert len(chat.prompts) == 3
    assert "<transcript>\n\n</transcript>" in chat.prompts[0]


# --- F. Docs + manifest + gitignore pins (T79 §29/§38) -----------------------

def test_architecture_doc_section_29():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 29. " in text
    assert "stage_reject.log" in text
    assert "12,000" in text
    assert "format-repair" in text.lower()


def test_architecture_section_one_row_mentions_t79():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    row = [ln for ln in text.splitlines()
           if ln.startswith("| `architect_compiler.py`")]
    assert row and "T79" in row[0] and "§29" in row[0]


def test_harness_architecture_doc_section_38():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 38. T79" in text
    assert "stage_reject.log" in text


def test_ticket_t79_in_manifest():
    data = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = data["tickets"] if isinstance(data, dict) else data
    t79 = [t for t in tickets if t.get("id") == "T79"]
    assert len(t79) == 1
    t79 = t79[0]
    assert t79["depends_on"] == ["T78"]
    assert t79["verify_cmd"] == \
        ".venv/bin/python -m pytest tests/test_stage2_resilience.py -q"
    assert t79["scope_files"] == [
        "architect_compiler.py", "ARCHITECTURE.md", "HARNESS_ARCHITECTURE.md",
        ".gitignore", "tasks.json", "tests/test_stage2_resilience.py"]
    assert t79["spec_refs"] == ["ARCHITECTURE.md §29",
                                "HARNESS_ARCHITECTURE.md §38"]
    assert t79["status"] in ("pending", "done")
    assert t79["notes"].strip()


def test_gitignore_covers_reject_log():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    patterns = {ln.strip() for ln in text.splitlines() if ln.strip()}
    assert ".harness_backups/" in patterns
    assert "*.log" in patterns