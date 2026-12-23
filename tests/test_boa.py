"""T3 tests: boa.py - pure BoA reliability primitives.

Frozen API (tasks.json T3, ARCHITECTURE.md §3.4, §3.5.2, §3.5.4): clip,
parse_verify_output, syntax_gate, failure_fingerprint. Pure-function tests;
no IO, no network, no subprocess, no sleeps.
"""
import hashlib

import boa

SEP = "\n... [middle truncated] ...\n"
SKIP_PATTERNS = [r"\b[1-9]\d*\s+skipped\b"]


# ---------- clip (§3.4) ----------

def test_clip_short_text_unchanged():
    assert boa.clip("abc", 10, 10) == "abc"
    assert boa.clip("", 0, 0) == ""


def test_clip_exact_separator():
    long = "A" * 100
    out = boa.clip(long, 10, 20)
    assert out == "A" * 10 + SEP + "A" * 20
    assert SEP in out


def test_clip_boundary_len_eq_head_plus_tail_unchanged():
    assert boa.clip("abcdef", 3, 3) == "abcdef"


def test_clip_zero_tail_head_only():
    long = "A" * 100
    assert boa.clip(long, 5, 0) == "A" * 5 + SEP


def test_clip_zero_head_zero_tail():
    assert boa.clip("A" * 100, 0, 0) == SEP


def test_clip_negative_head_clamps_to_zero():
    long = "A" * 100
    assert boa.clip(long, -5, 5) == SEP + "A" * 5


def test_clip_head_keeps_traceback_tail_keeps_summary():
    text = "TOP_TRACEBACK_LINE\n" + "x" * 5000 + "\nFINAL_SUMMARY_LINE"
    out = boa.clip(text, 20, 20)
    assert out.startswith("TOP_TRACEBACK_LINE")
    assert out.endswith("FINAL_SUMMARY_LINE")
    assert "[middle truncated]" in out


# ---------- parse_verify_output (§3.1) ----------

def test_parse_all_pass():
    r = boa.parse_verify_output(0, "5 passed in 0.10s\n", SKIP_PATTERNS)
    assert r["passed"] is True
    assert (r["passed_count"], r["failed_count"], r["skipped_count"], r["error_count"]) == (5, 0, 0, 0)
    assert r["violation"] is None


def test_parse_failures():
    r = boa.parse_verify_output(1, "3 passed, 1 failed in 0.42s\n", SKIP_PATTERNS)
    assert r["passed"] is False
    assert (r["passed_count"], r["failed_count"]) == (3, 1)


def test_parse_errors():
    r = boa.parse_verify_output(1, "1 error in 0.05s\n", SKIP_PATTERNS)
    assert r["passed"] is False
    assert r["error_count"] == 1
    r = boa.parse_verify_output(2, "2 errors in 0.05s\n", SKIP_PATTERNS)
    assert r["error_count"] == 2


def test_parse_missing_counts_default_zero():
    r = boa.parse_verify_output(0, "", SKIP_PATTERNS)
    assert r["passed"] is True
    assert (r["passed_count"], r["failed_count"], r["skipped_count"], r["error_count"]) == (0, 0, 0, 0)


def test_parse_last_summary_line_wins():
    r = boa.parse_verify_output(1, "1 failed in 0.1s\nFAILED x\n2 passed, 3 failed in 0.9s\n", SKIP_PATTERNS)
    assert r["failed_count"] == 3
    assert r["passed_count"] == 2


def test_zero_skip_violation_even_when_rc_zero():
    r = boa.parse_verify_output(0, "2 passed, 1 skipped in 0.3s\n", SKIP_PATTERNS)
    assert r["passed"] is False
    assert r["violation"] == "ZERO-SKIP VIOLATION"
    assert r["skipped_count"] == 1


def test_zero_skip_violation_with_nonzero_rc():
    r = boa.parse_verify_output(1, "1 failed, 1 skipped in 0.3s\n", SKIP_PATTERNS)
    assert r["passed"] is False
    assert r["violation"] == "ZERO-SKIP VIOLATION"


def test_zero_skip_no_patterns_no_violation():
    r = boa.parse_verify_output(0, "2 passed, 1 skipped in 0.3s\n", [])
    assert r["passed"] is True
    assert r["violation"] is None
    assert r["skipped_count"] == 1


def test_zero_skip_single_zero_skipped_not_violation():
    # pattern requires [1-9]\d* -> "0 skipped" never matches
    r = boa.parse_verify_output(0, "3 passed, 0 skipped in 0.3s\n", SKIP_PATTERNS)
    assert r["passed"] is True


# ---------- syntax_gate (§3.5.2) ----------

def test_syntax_gate_valid():
    ok, err = boa.syntax_gate("def f():\n    return 1\n")
    assert ok is True
    assert err == ""


def test_syntax_gate_empty():
    ok, err = boa.syntax_gate("")
    assert ok is True and err == ""


def test_syntax_gate_invalid():
    ok, err = boa.syntax_gate("def broken(:\n")
    assert ok is False
    assert isinstance(err, str) and err


def test_syntax_gate_truncated():
    ok, err = boa.syntax_gate("x = (1,\n")
    assert ok is False and err


def test_syntax_gate_null_bytes_no_raise():
    ok, err = boa.syntax_gate("def f():\n    pass\n\x00")
    assert ok is False and err


# ---------- failure_fingerprint (§3.5.4) ----------

def test_fingerprint_empty_and_pass_only():
    assert boa.failure_fingerprint("") == ""
    assert boa.failure_fingerprint("5 passed in 0.10s\n") == ""


def test_fingerprint_exact_algorithm():
    out = "FAILED b.py::test_b - boom\nFAILED a.py::test_a - kaboom\n"
    expected = hashlib.sha256("FAILED a.py::test_a - kaboom\nFAILED b.py::test_b - boom".encode("utf-8")).hexdigest()
    assert boa.failure_fingerprint(out) == expected


def test_fingerprint_order_independent():
    a = "FAILED z.py::t3 - c\nFAILED a.py::t1 - x\nFAILED m.py::t2 - y\n"
    b = "FAILED a.py::t1 - x\nFAILED m.py::t2 - y\nFAILED z.py::t3 - c\n"
    assert boa.failure_fingerprint(a) == boa.failure_fingerprint(b)


def test_fingerprint_timing_stripped():
    a = "FAILED t.py::x - boom in 1.23s\n"
    b = "FAILED t.py::x - boom in 0.02s\n"
    c = "FAILED t.py::x - boom (1.23s)\n"
    d = "FAILED t.py::x - boom (0.02s)\n"
    assert boa.failure_fingerprint(a) == boa.failure_fingerprint(b)
    assert boa.failure_fingerprint(c) == boa.failure_fingerprint(d)


def test_fingerprint_error_lines_included():
    a = "ERROR t.py::y fixture boom\n"
    b = "FAILED t.py::y fixture boom\n"
    assert boa.failure_fingerprint(a) != boa.failure_fingerprint(b)
    assert boa.failure_fingerprint(a) != ""


def test_fingerprint_different_sets_differ():
    a = "FAILED t.py::x - boom\n"
    b = "FAILED t.py::y - boom\n"
    assert boa.failure_fingerprint(a) != boa.failure_fingerprint(b)


def test_fingerprint_strips_line_whitespace():
    a = "  FAILED t.py::x - boom  \n"
    b = "FAILED t.py::x - boom\n"
    assert boa.failure_fingerprint(a) == boa.failure_fingerprint(b)
