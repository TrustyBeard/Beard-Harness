# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""boa.py - pure BoA reliability primitives (ticket T3).

Pure functions only: no config access, no IO, no subprocess, no network;
stdlib ast / hashlib / re only (ARCHITECTURE.md §3.4, §3.5.2, §3.5.4).
Frozen API (tasks.json T3, T21): clip, clip_pytest_output,
parse_verify_output, syntax_gate, failure_fingerprint.
"""
import ast
import hashlib
import re

MIDDLE_SEPARATOR = "\n... [middle truncated] ...\n"
ALL_FAILING_MARKER = "--- All Failing Tests ---"

_FAILED_LINE_RE = re.compile(r"^(FAILED|ERROR)\b")
_IN_DURATION_RE = re.compile(r"\s+in\s+\d+(?:\.\d+)?s\b")
_BARE_DURATION_RE = re.compile(r"\b\d+(?:\.\d+)?s\b")
_COUNT_RES = {
    "passed_count": re.compile(r"(\d+)\s+passed\b"),
    "failed_count": re.compile(r"(\d+)\s+failed\b"),
    "skipped_count": re.compile(r"(\d+)\s+skipped\b"),
    "error_count": re.compile(r"(\d+)\s+errors?\b"),
}


def clip(text, head, tail):
    """Head+tail slice with the exact §3.4 separator; unchanged when it fits.

    tail <= 0 means head-only truncation (the §3.4 separator is appended);
    head <= 0 is clamped to 0.
    """
    h = head if head > 0 else 0
    t = tail if tail > 0 else 0
    if len(text) <= h + t:
        return text
    if t == 0:
        return text[:h] + MIDDLE_SEPARATOR
    return text[:h] + MIDDLE_SEPARATOR + text[-t:]


def clip_pytest_output(text, head=1300, tail=1800):
    """§11.1 (T21): failure-preserving pytest clipping.

    Wraps :func:`clip`; when the middle is truncated, every FAILED/ERROR
    summary line from the FULL output is appended under a dedicated
    ``--- All Failing Tests ---`` block so multi-failure runs never lose
    failing test names to middle truncation. Outputs that fit are returned
    unchanged; truncated outputs without failure lines get no block.
    """
    h = head if head > 0 else 0
    t = tail if tail > 0 else 0
    if len(text) <= h + t:
        return text
    clipped = clip(text, h, t)
    lines = []
    seen = set()
    for ln in text.splitlines():
        ln = ln.strip()
        if not _FAILED_LINE_RE.match(ln) or ln in seen:
            continue
        seen.add(ln)
        lines.append(ln)
    if not lines:
        return clipped
    return clipped + "\n" + ALL_FAILING_MARKER + "\n" + "\n".join(lines) + "\n"


def parse_verify_output(rc, out, zero_skip_patterns):
    """Parse a pytest -q scoped run into the §3.1 attempt fields.

    passed is False when rc != 0 or any zero_skip_patterns regex matches
    (§6.4 zero-skip rule); counts default to 0; the LAST summary match wins.
    """
    counts = {key: 0 for key in _COUNT_RES}
    for key, rx in _COUNT_RES.items():
        matches = rx.findall(out)
        if matches:
            counts[key] = int(matches[-1])
    violation = None
    for pat in zero_skip_patterns or []:
        if re.search(pat, out):
            violation = "ZERO-SKIP VIOLATION"
            break
    result = {"passed": (rc == 0 and violation is None), "violation": violation}
    result.update(counts)
    return result


def syntax_gate(source):
    """Fast ast.parse pre-gate (§3.5.2): (True, '') or (False, SyntaxError msg)."""
    try:
        ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        return False, str(exc)
    return True, ""


def estimate_token_count(text):
    """Pure chars/4 token estimate for the §16.2 context-budget gate.

    No tokenizer, no IO, no network: ``ceil(len(text) / 4)``, with 0 for
    empty input. Deterministic and side-effect free like every other boa
    primitive.
    """
    if not text:
        return 0
    return (len(text) + 3) // 4


def failure_fingerprint(out):
    """sha256 over sorted, timing-stripped FAILED/ERROR lines (§3.5.4).

    Stable across runs of the same failure (line order and pytest durations
    removed); empty string when the output carries no failure lines.
    """
    lines = []
    for ln in out.splitlines():
        ln = ln.strip()
        if not _FAILED_LINE_RE.match(ln):
            continue
        ln = _IN_DURATION_RE.sub("", ln)
        ln = _BARE_DURATION_RE.sub("", ln)
        lines.append(ln.strip())
    if not lines:
        return ""
    lines.sort()
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
