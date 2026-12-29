# SPDX-License-Identifier: Apache-2.0
"""write_guard.py - runtime overwrite-protection safety lock (ticket T35).

ARCHITECTURE.md §15.1. Before ANY function copies, backs up, merges, or
overwrites files onto disk (architect_compiler.backup_existing_project,
dashboard.merge_completed_build, dashboard.rollback_last_merge, the
architect_custom_architecture write branch, and guarded_disk_copy),
assert_write_guard_verified() must pass:

1. Dual runtime verification gate - a live pytest run of the overwrite
   prevention suites (tests/test_write_guard.py + tests/test_invariants.py)
   finishing with 0 failed / 0 skipped, AND the in-process meta-test
   verify_overwrite_tests() proving those suites exist, are non-empty, and
   actively guard every disk-copy function.
2. Tamper-evident attestation cache - a SHA-256 digest over the guarded
   runtime files plus both guard suites keys _ATTESTATION_CACHE, so
   verified results stay fast within one tree state and are invalidated
   the instant any guarded file is modified.

A failed gate raises WriteGuardError BEFORE a single byte touches disk.
Pure stdlib; the nested-pytest runner is an injected seam so tests never
spawn a real subprocess.
"""
import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Files whose contents feed the tamper-evident attestation digest: the
# runtime modules that may overwrite disk, plus the guard suites themselves.
GUARDED_SOURCE_FILES = (
    "write_guard.py",
    "architect_compiler.py",
    "dashboard.py",
    "visual_qa.py",
)
GUARD_TEST_FILES = (
    "tests/test_write_guard.py",
    "tests/test_invariants.py",
)
# (module file, function) pairs that must reference write_guard in source.
GUARDED_DISK_FUNCTIONS = (
    ("architect_compiler.py", "backup_existing_project"),
    ("dashboard.py", "merge_completed_build"),
    ("dashboard.py", "rollback_last_merge"),
    ("dashboard.py", "architect_custom_architecture"),
    ("write_guard.py", "guarded_disk_copy"),
)

GUARD_TIMEOUT_SEC = 900


class WriteGuardError(RuntimeError):
    """Raised when the runtime overwrite-protection lock refuses a write."""


# T51 (§14.6): sandboxed read-only workspace access for Studio chat. The
# validator below is policy-only - it joins no attestation path and guards
# no disk writes; it refuses any read that could escape the target folder.
SENSITIVE_READ_NAMES = frozenset({"harness_config.json"})
SENSITIVE_READ_SUFFIXES = (".key", ".pem")
_READ_REFUSED_DIRS = frozenset({".git", ".venv"})


def is_sensitive_read_name(name):
    """True for secret/artifact basenames the Studio read tools never touch."""
    name = str(name or "")
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith(SENSITIVE_READ_SUFFIXES):
        return True
    return name in SENSITIVE_READ_NAMES


def safe_workspace_read_path(target_dir, rel_path):
    """Resolve ``rel_path`` strictly inside ``resolve(target_dir)`` (T51).

    Raises WriteGuardError for: empty/absolute paths, any ``..`` component,
    ``.git``/``.venv`` internals, secret-named files, or a resolved
    (symlink-followed) location outside the target. Returns the resolved
    Path on success. Policy-only: performs no writes and touches no
    attestation state.
    """
    root = Path(str(target_dir or "").strip()).resolve()
    if not root.is_dir():
        raise WriteGuardError("read target is not an existing directory")
    rel = str(rel_path or "").strip()
    if not rel:
        raise WriteGuardError("empty read path")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        raise WriteGuardError("absolute read paths are refused")
    parts = Path(rel).parts
    if any(part == ".." for part in parts):
        raise WriteGuardError("path traversal is refused")
    if any(part in _READ_REFUSED_DIRS for part in parts):
        raise WriteGuardError("refused read inside a protected folder")
    if is_sensitive_read_name(parts[-1]):
        raise WriteGuardError("refused read of a protected file")
    resolved = root.joinpath(*parts).resolve()
    if not resolved.is_relative_to(root):
        raise WriteGuardError("read path escapes the target folder")
    return resolved


# In-memory tamper-evident attestation cache: {tree digest: True}. The
# digest covers every guarded file, so any modification invalidates the
# entry automatically and forces a fresh live verification.
_ATTESTATION_CACHE = {}


_PASS_RE = re.compile(r"(\d+)\s+passed\b")
_FAIL_RE = re.compile(r"(\d+)\s+failed\b")
_SKIP_RE = re.compile(r"(\d+)\s+skipped\b")


def parse_pytest_summary(out):
    """{'passed', 'failed', 'skipped'} ints from a pytest -q summary line."""
    text = str(out or "")

    def _count(pattern):
        match = pattern.search(text)
        return int(match.group(1)) if match else 0

    return {"passed": _count(_PASS_RE),
            "failed": _count(_FAIL_RE),
            "skipped": _count(_SKIP_RE)}


def compute_tree_digest(root=None):
    """SHA-256 over the guarded runtime files + both guard suites.

    Every guarded file contributes its repo-relative path and bytes; a
    missing file contributes a 'missing' marker, so deletions change the
    digest too. The same tree state always hashes identically.
    """
    root_path = Path(root) if root else ROOT
    digest = hashlib.sha256()
    rels = sorted(set(GUARDED_SOURCE_FILES) | set(GUARD_TEST_FILES))
    for rel in rels:
        digest.update(rel.encode("utf-8"))
        path = root_path / rel
        try:
            data = path.read_bytes()
        except OSError:
            digest.update(b"<missing>")
            continue
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def _function_source(text, name):
    """Source lines of the top-level ``def name(...)`` block, or None."""
    lines = text.splitlines(keepends=True)
    start = None
    for index, line in enumerate(lines):
        if line.startswith("def " + name + "("):
            start = index
            break
    if start is None:
        return None
    body = []
    for line in lines[start + 1:]:
        if line.strip() and not line[0].isspace():
            break
        body.append(line)
    return "".join(body)


def verify_overwrite_tests(root=None):
    """Meta-test: the overwrite suites exist, are non-empty, define real
    tests, and every guarded disk-copy function still guards (§15.1).

    Returns (ok: bool, detail: str); detail joins all failure reasons.
    """
    root_path = Path(root) if root else ROOT
    errors = []
    for rel in GUARD_TEST_FILES:
        path = root_path / rel
        if not path.is_file():
            errors.append("%s is missing" % rel)
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append("%s unreadable: %s" % (rel, exc))
            continue
        if not text.strip():
            errors.append("%s is empty" % rel)
        elif "def test_" not in text:
            errors.append("%s defines no test_* functions" % rel)
    for rel, func in GUARDED_DISK_FUNCTIONS:
        path = root_path / rel
        if not path.is_file():
            errors.append("%s is missing" % rel)
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append("%s unreadable: %s" % (rel, exc))
            continue
        body = _function_source(text, func)
        if body is None:
            errors.append("%s: %s() not found" % (rel, func))
        elif "write_guard" not in body:
            errors.append("%s: %s() does not guard disk writes"
                          % (rel, func))
    if errors:
        return False, "; ".join(errors)
    return True, ""


def _run_subprocess(cmd, cwd, timeout=GUARD_TIMEOUT_SEC):
    """Stdlib subprocess seam: (rc, combined output); never raises."""
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True,
                          text=True, timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _run_pytest_guard_suites(root, paths):
    """Live verification seam: pytest over both overwrite-prevention suites.

    Default runner: ``[sys.executable, -m, pytest, <suites>, -q]`` in the
    harness root. Tests inject a fake so no nested pytest ever spawns.
    """
    cmd = [sys.executable, "-m", "pytest"]
    cmd.extend(paths)
    cmd.append("-q")
    return _run_subprocess(cmd, cwd=str(root), timeout=GUARD_TIMEOUT_SEC)


def assert_write_guard_verified(root=None):
    """The dual runtime verification gate (§15.1). Raises WriteGuardError.

    Check 1: verify_overwrite_tests() - the overwrite suites are present,
    non-empty, and actively guard every disk-copy function. Check 2: a
    live pytest run of both suites with 0 failed and 0 skipped. A verified
    result is cached under the tamper-evident tree digest; the cache is
    unreachable the moment any guarded file changes, forcing a fresh
    live verification before the next disk write.
    """
    root_path = Path(root) if root else ROOT
    digest = compute_tree_digest(root_path)
    if digest in _ATTESTATION_CACHE:
        return True
    ok, detail = verify_overwrite_tests(root_path)
    if not ok:
        raise WriteGuardError(
            "Overwrite safety check failed before any file was touched: "
            + detail)
    rc, out = _run_pytest_guard_suites(root_path, GUARD_TEST_FILES)
    summary = parse_pytest_summary(out)
    if rc != 0 or summary["failed"] > 0 or summary["skipped"] > 0:
        raise WriteGuardError(
            "Overwrite safety check failed: the overwrite-prevention tests "
            "are not green (rc=%s, failed=%d, skipped=%d). Nothing was "
            "saved to your project. Fix the tests, then try again."
            % (rc, summary["failed"], summary["skipped"]))
    _ATTESTATION_CACHE[digest] = True
    return True


def guard_disk_write(root=None):
    """Public convenience alias used by guarded entry points."""
    return assert_write_guard_verified(root)


def guarded_disk_copy(src, dest, root=None):
    """Copy a file onto disk ONLY after the safety lock passes (§15.1).

    The gate runs first: a WriteGuardError means ``dest`` is never created.
    """
    assert_write_guard_verified(root)
    shutil.copy2(str(src), str(dest))
    return str(dest)


# ---------------------------------------------------------------------------
# Repository hygiene scan (T45, ARCHITECTURE.md §15.4)
#
# Single source of truth for the raw machine-fact patterns shared by the
# merge gate, the dashboard /api/hygiene route, and (from T46 on)
# architect_compiler.find_hygiene_literals. The path patterns are
# assembled from fragments so this module never contains a contiguous
# machine-fact literal itself (§6.2 / HARNESS_ARCHITECTURE.md §3).
# ---------------------------------------------------------------------------

_NAME_CLASS = "[A-Za-z0-9_.\\-]+"

HYGIENE_HOME_RE = re.compile("/" + "home" + "/(" + _NAME_CLASS + ")")
HYGIENE_USERS_RE = re.compile("/" + "Users" + "/(" + _NAME_CLASS + ")")
HYGIENE_WINDOWS_RE = re.compile(
    "(?<![A-Za-z0-9_])[A-Za-z]:" + chr(92) * 2 + "{1,2}Users"
    + chr(92) * 2 + "{1,2}(" + _NAME_CLASS + ")")
HYGIENE_SECRET_RES = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"ghp_[A-Za-z0-9]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
)
HYGIENE_GENERIC_NAMES = frozenset({
    "user", "users", "username", "account", "name", "you", "your", "yours",
    "me", "my", "example", "examples", "sample", "demo", "test", "tests",
    "testing", "tmp", "temp", "placeholder", "someone", "anyone", "person",
    "people", "admin", "x", "y", "z", "foo", "bar", "baz", "qux", "quux",
})
HYGIENE_PROMPT_KEYWORDS = (
    "never hardcode", "do not hardcode", "don't hardcode", "never embed",
    "do not embed", "never commit", "do not commit", "never include",
    "do not include", "avoid hardcoding", "no hardcoded", "for example",
    "e.g.", "placeholder", "template", "synthetic fixture", "build synthetic",
)

_HYGIENE_EXCLUDE_DIRS = frozenset({
    ".venv", ".git", "__pycache__", ".pytest_cache", ".worktrees",
    ".harness_backups", ".harness_attempts", "node_modules",
})


def mask_secret(token):
    """Mask a raw secret token: keep the prefix + 2 body chars, then ***.

    Unknown shapes keep their first 3 characters. The full token never
    leaves the scanner - reports, logs, and HTTP responses only ever see
    the masked form (§15.4).
    """
    text = str(token)
    for prefix in ("sk-", "ghp_", "AIza"):
        if text.startswith(prefix):
            return prefix + text[len(prefix):len(prefix) + 2] + "***"
    return text[:3] + "***"


def _hygiene_scan_line(line):
    """[(kind, masked_text)] hygiene findings carried by one source line."""
    lowered = line.lower()
    if any(keyword in lowered for keyword in HYGIENE_PROMPT_KEYWORDS):
        return []
    findings = []
    for regex, kind in ((HYGIENE_HOME_RE, "home"),
                        (HYGIENE_USERS_RE, "users"),
                        (HYGIENE_WINDOWS_RE, "windows")):
        for match in regex.finditer(line):
            if match.group(1).lower() in HYGIENE_GENERIC_NAMES:
                continue
            findings.append((kind, match.group(0)))
    for regex in HYGIENE_SECRET_RES:
        for match in regex.finditer(line):
            findings.append(("secret", mask_secret(match.group(0))))
    return findings


def check_repo_hygiene(root=None):
    """[(file_rel, line_no, kind, masked_text)] raw machine-fact violations.

    Line-scans every .py/.md file under root (default: the harness root),
    pruning VCS/venv/cache/worktree/backup directories. Instructional
    lines (HYGIENE_PROMPT_KEYWORDS) and generic placeholder names are
    never flagged; secret tokens are masked before they leave this
    function. Pure stdlib, no subprocess (§15.4).
    """
    root_path = Path(root) if root else ROOT
    findings = []
    for dirpath, dirnames, filenames in os.walk(str(root_path)):
        dirnames[:] = sorted(name for name in dirnames
                             if name not in _HYGIENE_EXCLUDE_DIRS)
        for name in sorted(filenames):
            if not name.endswith((".py", ".md")):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(root_path)
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                for kind, masked in _hygiene_scan_line(line):
                    findings.append((str(rel), line_no, kind, masked))
    return findings


# ---------------------------------------------------------------------------
# T59 (§14.14): static UI accessibility & wiring audit. Pure regex
# heuristics over generated HTML/UI text - no parsing, no IO, never raises.
# Findings are returned in document order; an empty list means clean.
_AUDIT_IMG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_AUDIT_ALT_RE = re.compile(r"\balt\s*=", re.IGNORECASE)
_AUDIT_BUTTON_OPEN_RE = re.compile(r"<button\b[^>]*>", re.IGNORECASE)
_AUDIT_BUTTON_CLOSE_RE = re.compile(r"</button\s*>", re.IGNORECASE)
_AUDIT_ARIA_LABEL_RE = re.compile(
    r"aria-label\s*=\s*\"([^\"]*)\"|aria-label\s*=\s*'([^']*)'",
    re.IGNORECASE)
_AUDIT_FONT_RE = re.compile(
    r"font-size\s*:\s*(\d+(?:\.\d+)?)px", re.IGNORECASE)
_AUDIT_CODE_LABEL_RE = re.compile(r"[a-z0-9]_[A-Za-z0-9]|[a-z][A-Z]")
_AUDIT_SHOUTY_RE = re.compile(r"^[A-Z0-9_]{2,}$")


def audit_ui_accessibility_and_wiring(html_text):
    """[str] static accessibility/wiring findings in generated UI text.

    Flags (BASE_ARCHITECTURE.md §10; heuristics by design): <img> without
    any alt attribute; <button> with neither aria-label/aria-labelledby
    nor visible text; aria-label values that read like code (snake_case,
    camelCase, SCREAMING_SNAKE); dead buttons with no onclick,
    data-action, form association or submit type; and any font-size
    below 12px. Pure function - never raises, non-strings degrade to no
    findings.
    """
    text = str(html_text or "")
    findings = []
    for match in _AUDIT_IMG_RE.finditer(text):
        if not _AUDIT_ALT_RE.search(match.group(0)):
            findings.append("img missing alt attribute: "
                            + match.group(0)[:60])
    for match in _AUDIT_BUTTON_OPEN_RE.finditer(text):
        tag = match.group(0)
        close = _AUDIT_BUTTON_CLOSE_RE.search(text, match.end())
        inner = text[match.end():close.start()] if close else ""
        visible = " ".join(re.sub(r"<[^>]+>", " ", inner).split())
        if not (re.search(r"aria-label(?:ledby)?\s*=", tag,
                          re.IGNORECASE) or visible):
            findings.append("button without label: " + tag[:60])
        if not (re.search(r"onclick\s*=|data-action\s*=|\bform\s*=",
                          tag, re.IGNORECASE)
                or re.search(r"type\s*=\s*[\"']?submit", tag,
                             re.IGNORECASE)):
            findings.append("dead button: no click/submit/form wiring: "
                            + tag[:60])
    for match in _AUDIT_ARIA_LABEL_RE.finditer(text):
        value = match.group(1) if match.group(1) is not None \
            else match.group(2)
        if (_AUDIT_CODE_LABEL_RE.search(value)
                or _AUDIT_SHOUTY_RE.match(value.strip())):
            findings.append("aria-label reads like code: '" + value + "'")
    for match in _AUDIT_FONT_RE.finditer(text):
        if float(match.group(1)) < 12:
            findings.append("font-size below 12px: " + match.group(1) + "px")
    return findings


# T60 (§14.15): static design-coherence and performance audits for
# generated projects. Pure regex heuristics over the file text - they
# never raise and never mutate; audit_generated_ui_and_perf routes
# generated files to the right audits by extension.

_AUDIT_CSS_SIGNAL_RE = re.compile(r"\{[^}]*:")
_AUDIT_ROOT_RE = re.compile(r":root\b", re.IGNORECASE)
_AUDIT_FOCUS_RE = re.compile(r":focus\b", re.IGNORECASE)
_AUDIT_INTERACTIVE_RE = re.compile(r"<button\b|<input\b|<a\s", re.IGNORECASE)
_AUDIT_INLINE_STYLE_RE = re.compile(r"\bstyle\s*=\s*[\"']", re.IGNORECASE)
_AUDIT_DOC_SHELL_RE = re.compile(r"<html\b|<!doctype", re.IGNORECASE)
_AUDIT_VIEWPORT_RE = re.compile(
    r"<meta[^>]+name\s*=\s*[\"']viewport", re.IGNORECASE)
_AUDIT_CURLY_LEAK_RE = re.compile(r"\{\{\s*[\w.\-]+\s*\}\}")
_AUDIT_UNDEFINED_RE = re.compile(r"\bundefined\b|\bNaN\b", re.IGNORECASE)
_AUDIT_SET_INTERVAL_RE = re.compile(r"\bsetInterval\s*\(")
_AUDIT_CLEAR_INTERVAL_RE = re.compile(r"\bclearInterval\s*\(")
_AUDIT_HARD_LOOP_RE = re.compile(r"\bsetInterval\s*\([^;\n]*,\s*1[67]\s*\)")
_AUDIT_SYNC_XHR_RE = re.compile(
    r"\.open\s*\(\s*[\"'][A-Z]+[\"']\s*,[^)]*,\s*false\s*\)",
    re.IGNORECASE)
_AUDIT_TRANSITION_ALL_RE = re.compile(r"transition\s*:\s*all\b",
                                      re.IGNORECASE)
_AUDIT_LAYOUT_ANIM_RE = re.compile(
    r"(transition|animation)[^;{}]*\b(top|left|width|height)\b",
    re.IGNORECASE)
_AUDIT_FRAME_LOOP_RE = re.compile(r"\b(Update|_process|Tick)\s*\(")
_AUDIT_CHURN_PATTERNS = (
    (re.compile(r"\bGameObject\.Find\s*\("), "GameObject.Find"),
    (re.compile(r"\bFindObjectOfType\s*\("), "FindObjectOfType"),
    (re.compile(r"\bGetComponent\s*[<(]"), "GetComponent"),
    (re.compile(r"\bget_node\s*\("), "get_node("),
    (re.compile(r"\bGetAllActorsOfClass\s*\("), "GetAllActorsOfClass"),
)
_AUDIT_SLEEP_NAMES = (
    (re.compile(r"\bThread\.Sleep\s*\("), "Thread.Sleep"),
    (re.compile(r"\bOS\.delay_msec\s*\("), "OS.delay_msec"),
    (re.compile(r"\bFPlatformProcess::Sleep\s*\("),
     "FPlatformProcess::Sleep"),
)

# T67 (§14.19): security-baseline patterns for generated application
# code - same never-raise, never-mutate regex heuristic contract as
# the audits above.
_SEC_SHELL_TRUE_RE = re.compile(r"shell\s*=\s*(?:True|1)\b")
_SEC_EVAL_RE = re.compile(r"\b(?<!\.)eval\s*\(")
_SEC_EXEC_RE = re.compile(r"\b(?<!\.)exec\s*\(")
_SEC_PICKLE_RE = re.compile(r"\bpickle\.loads\s*\(")
_SEC_WILDCARD_BIND_RE = re.compile(r"[\"']0\.0\.0\.0[\"']")

# T76 (BASE_ARCHITECTURE.md section 19): high-confidence anti-malware
# red-line patterns - keystroke capture, outbound exfiltration, and
# persistence droppers. Standard GUI/game input handlers (pygame,
# tkinter, browser keydown) match none of these.
_MAL_KEYLOG_CAPTURE_RE = re.compile(
    r"pynput\.keyboard|GetAsyncKeyState|SetWindowsHookEx"
    r"|\bkeyboard\.(?:Listener|on_press|read_key)\s*\(",
    re.IGNORECASE)
_MAL_EXFIL_RE = re.compile(
    r"requests\.(?:post|put)\s*\(|urllib\.request\.urlopen\s*\("
    r"|socket\.socket\s*\(|smtplib\.SMTP|http\.client\.HTTPS\w*Connection",
    re.IGNORECASE)
_MAL_PERSIST_RE = re.compile(
    r"CurrentVersion\\Run|reg\s+add[^\n]*\\Run\b|crontab|/etc/cron"
    r"|LaunchAgents|LaunchDaemons|Start Menu\\Programs\\Startup",
    re.IGNORECASE)


def audit_ui_design_coherence(content):
    """Static design-coherence findings for one generated UI file (T60).

    Pure regex heuristics (never raises, never mutates): missing :root
    design tokens when CSS-like content is present, missing :focus
    styling when interactive markup is present, inline style="..."
    sprawl (> 10 attributes), a missing viewport meta in document
    shells, and unrendered template leaks ({{ token }} everywhere;
    undefined/NaN only inside markup-like text). Returns a list of
    plain-English finding strings; a clean file returns [].
    """
    text = str(content or "")
    findings = []
    if (_AUDIT_CSS_SIGNAL_RE.search(text)
            and not _AUDIT_ROOT_RE.search(text)):
        findings.append("missing :root CSS design tokens (60-30-10 "
                        "palette variables)")
    if (_AUDIT_INTERACTIVE_RE.search(text)
            and not _AUDIT_FOCUS_RE.search(text)):
        findings.append("missing :focus/:focus-visible keyboard focus "
                        "styling for interactive controls")
    inline = _AUDIT_INLINE_STYLE_RE.findall(text)
    if len(inline) > 10:
        findings.append("inline style sprawl: " + str(len(inline))
                        + " style attributes - move them into CSS "
                          "classes")
    if (_AUDIT_DOC_SHELL_RE.search(text)
            and not _AUDIT_VIEWPORT_RE.search(text)):
        findings.append("missing <meta name=\"viewport\"> responsive "
                        "declaration")
    if _AUDIT_CURLY_LEAK_RE.search(text):
        findings.append("unrendered template leak: {{ token }} "
                        "placeholder in output")
    if "<" in text and _AUDIT_UNDEFINED_RE.search(text):
        findings.append("template leak: undefined/NaN value rendered "
                        "in markup")
    return findings


def audit_runtime_performance_patterns(content):
    """Static performance findings for generated UI/game/runtime files.

    Pure regex heuristics (never raises): setInterval without
    clearInterval, hardcoded 16/17ms loop assumptions, synchronous
    XMLHttpRequest, transition: all and top/left/width/height
    animations, game-engine per-frame scene-lookup churn (GameObject.
    Find, FindObjectOfType, GetComponent, get_node(,
    GetAllActorsOfClass), and blocking sleeps (Thread.Sleep,
    OS.delay_msec, FPlatformProcess::Sleep) co-occurring with a frame
    loop (Update/_process/Tick) in the same file. Returns plain-English
    finding strings; a clean file returns [].
    """
    text = str(content or "")
    findings = []
    if (_AUDIT_SET_INTERVAL_RE.search(text)
            and not _AUDIT_CLEAR_INTERVAL_RE.search(text)):
        findings.append("setInterval without clearInterval - timer "
                        "leak")
    if _AUDIT_HARD_LOOP_RE.search(text):
        findings.append("hardcoded setInterval(..., 16) frame "
                        "assumption - use requestAnimationFrame")
    if _AUDIT_SYNC_XHR_RE.search(text):
        findings.append("synchronous XMLHttpRequest blocks the main "
                        "thread")
    if _AUDIT_TRANSITION_ALL_RE.search(text):
        findings.append("transition: all animates non-composited "
                        "properties")
    if _AUDIT_LAYOUT_ANIM_RE.search(text):
        findings.append("animating top/left/width/height triggers "
                        "layout thrash - use transform/opacity")
    for pattern, name in _AUDIT_CHURN_PATTERNS:
        if pattern.search(text):
            findings.append("per-frame scene lookup churn: " + name)
    if _AUDIT_FRAME_LOOP_RE.search(text):
        for pattern, name in _AUDIT_SLEEP_NAMES:
            if pattern.search(text):
                findings.append("blocking sleep " + name
                                + " inside a frame loop")
    return findings


def audit_security_baseline(source_text):
    """Static security-baseline findings for generated application code.

    Pure regex heuristics (T67, §14.19 - never raises, never mutates):
    `shell=True` in subprocess calls, `eval(` / `exec(` /
    `pickle.loads(` usage, and wildcard `"0.0.0.0"` network binds.
    Returns plain-English finding strings; a clean file returns [].
    """
    text = str(source_text or "")
    findings = []
    if _SEC_SHELL_TRUE_RE.search(text):
        findings.append("shell=True in a subprocess call - pass an "
                        "argument list, never a shell string built "
                        "from user input")
    if _SEC_EVAL_RE.search(text):
        findings.append("eval() on untrusted input - never eval "
                        "generated code or expressions")
    if _SEC_EXEC_RE.search(text):
        findings.append("exec() on untrusted input - never exec "
                        "generated code or statements")
    if _SEC_PICKLE_RE.search(text):
        findings.append("pickle.loads() on untrusted input - use a "
                        "data format like json instead")
    if _SEC_WILDCARD_BIND_RE.search(text):
        findings.append("wildcard 0.0.0.0 bind - bind 127.0.0.1 "
                        "unless an explicit public bind is configured")
    return findings


def audit_malicious_patterns(source_text):
    """Static anti-malware red-line scan for generated application code.

    Pure stdlib, never raises (T76, BASE_ARCHITECTURE.md section 19):
    flags high-confidence malware combinations - a global keystroke-capture
    hook (pynput / GetAsyncKeyState / SetWindowsHookEx) combined with
    outbound HTTP/socket exfiltration, or unauthorized registry/cron/
    LaunchAgents/Startup persistence droppers - while standard GUI/game
    input handlers (pygame, tkinter, browser keydown) stay clean.
    Returns plain-English finding strings; a clean file returns [].
    """
    text = str(source_text or "")
    findings = []
    if _MAL_KEYLOG_CAPTURE_RE.search(text) and _MAL_EXFIL_RE.search(text):
        findings.append("keystroke-capture hook combined with outbound "
                        "exfiltration - covert keylogging is a red line; "
                        "build a local-only tool instead")
    if _MAL_PERSIST_RE.search(text):
        findings.append("persistence dropper (registry Run key, cron, "
                        "LaunchAgents or Startup folder) - software must "
                        "not install itself without explicit consent")
    return findings


# ---------------------------------------------------------------------------
# T83 (BASE_ARCHITECTURE.md section 20): domain-language logging hygiene -
# standalone static audit for generated projects. Pure stdlib, never raises,
# never mutates; the frozen audit_generated_ui_and_perf routing below stays
# untouched by design.
# ---------------------------------------------------------------------------
_LOG_CALL_RE = re.compile(
    r"\b(?:logger|logging|log)\s*\.\s*(?:debug|info|warning|warn|error"
    r"|exception|critical|log)\s*\(|\bprint\s*\(",
    re.IGNORECASE)
_LOG_SECRET_NAME_RE = re.compile(
    r"\b(?:api[_-]?keys?|apikey|secrets?|pass(?:word|wd)|pwd|tokens?"
    r"|access[_-]?keys?|private[_-]?keys?|credentials?|auth)\b",
    re.IGNORECASE)
_LOG_MASK_HELPER_RE = re.compile(
    r"\b\w*(?:mask|redact|sanitiz|obfusc)\w*\s*\(", re.IGNORECASE)
_LOG_FILE_SETUP_RE = re.compile(
    r"FileHandler\s*\(|filename\s*=\s*[^\n)]*\.log\b"
    r"|open\s*\([^)]*\.log[^)]*[\"']a")
_LOG_ROTATION_RE = re.compile(
    r"RotatingFileHandler|TimedRotatingFileHandler|maxBytes|backupCount"
    r"|\brotate\b|when\s*=\s*[\"'][dHMS]", re.IGNORECASE)


def audit_logging_hygiene(source_text, rel_path=""):
    """Static domain-language logging findings for generated code (T83).

    Pure stdlib, never raises, never mutates (BASE_ARCHITECTURE.md
    section 20): flags log/print lines that write a raw secret or token
    variable straight to the log without a mask/redact helper, log lines
    carrying a raw secret token shape (the finding shows the masked form
    via mask_secret), and log-file setups (FileHandler, filename=...log,
    append-open on .log) without any rotation marker. Plain-English
    domain-language logging passes clean. Returns plain-English finding
    strings; a clean file returns []. When rel_path is truthy every
    finding is prefixed with it.
    """
    text = str(source_text or "")
    findings = []
    for line in text.splitlines():
        if not _LOG_CALL_RE.search(line):
            continue
        names = [match.group(0)
                 for match in _LOG_SECRET_NAME_RE.finditer(line)]
        if names and not _LOG_MASK_HELPER_RE.search(line):
            findings.append(
                "raw secret logging: %s written straight into a log line - "
                "redact or mask it first (BASE_ARCHITECTURE.md section 20)"
                % ", ".join(sorted(set(names))))
        for regex in HYGIENE_SECRET_RES:
            for match in regex.finditer(line):
                findings.append(
                    "log line carries a raw secret token (%s) - mask it "
                    "before logging (BASE_ARCHITECTURE.md section 20)"
                    % mask_secret(match.group(0)))
    if _LOG_FILE_SETUP_RE.search(text) and not _LOG_ROTATION_RE.search(text):
        findings.append(
            "log file setup without rotation - cap and rotate app.log or "
            "logs/<app>.log (BASE_ARCHITECTURE.md section 20)")
    if rel_path and findings:
        findings = ["%s: %s" % (rel_path, finding) for finding in findings]
    return findings


def audit_generated_ui_and_perf(content, filename=""):
    """Route one generated file to the right static audits (T60).

    .html/.htm single-file apps and PWAs embed <script>/<style>, so
    they run through ALL THREE audits (accessibility wiring, design
    coherence, performance); .css runs coherence + performance;
    .js/.ts and game-engine/runtime sources (.cs/.cpp/.h/.gd) run the
    performance patterns; .py additionally runs the T67 security
    baseline + the T76 anti-malware red-line scan; anything else gets
    no audits ([]).
    """
    name = str(filename or "").lower()
    findings = []
    if name.endswith((".html", ".htm")):
        findings += audit_ui_accessibility_and_wiring(content)
        findings += audit_ui_design_coherence(content)
        findings += audit_runtime_performance_patterns(content)
    elif name.endswith(".css"):
        findings += audit_ui_design_coherence(content)
        findings += audit_runtime_performance_patterns(content)
    elif name.endswith(".py"):
        findings += audit_runtime_performance_patterns(content)
        findings += audit_security_baseline(content)
        findings += audit_malicious_patterns(content)
    elif name.endswith((".js", ".ts", ".cs", ".cpp", ".h", ".gd")):
        findings += audit_runtime_performance_patterns(content)
    return findings


# ---------------------------------------------------------------------------
# T77 (§27): one-button pre-release audit - static seven-category scan
# ---------------------------------------------------------------------------

_AUDIT_PRUNE_DIRS = frozenset({
    "venv", ".venv", ".git", ".worktrees", ".harness_backups",
    "__pycache__", ".pytest_cache", ".harness_attempts", "node_modules",
})
_AUDIT_CODE_SUFFIXES = (".py", ".js", ".ts", ".cs", ".cpp", ".h", ".gd")
_AUDIT_MANIFEST_NAMES = frozenset({"requirements.txt", "pyproject.toml",
                                   "package.json", "Cargo.toml"})
_AUDIT_COPYLEFT_RE = re.compile(r"\b(agpl|sspl|gpl)\b", re.IGNORECASE)
_AUDIT_LICENSE_FIELD_RE = re.compile(
    r"(?:license|licenses)[\"']?\s*[:=]\s*[\"']([^\"']+)", re.IGNORECASE)
_AUDIT_URL_RE = re.compile(r"https?://[^\s\"')>\]]+")
_AUDIT_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
_AUDIT_ATOMIC_MARKERS = ("mkstemp", "os.replace", "atomic")
_AUDIT_ROTATION_MARKERS = ("RotatingFileHandler", "maxBytes", "rotate",
                           "truncate")
_AUDIT_HANDLE_NAMES = ("socket.socket", "Popen", "subprocess.Popen")
_AUDIT_CLEANUP_METHODS = ("close", "wait", "terminate", "communicate")


def _audit_dotted_name(node):
    """Dotted source name of a call target ('socket.socket', 'open')."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _audit_parent_map(tree):
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    return parents


def _audit_has_ancestor(node, parents, kind):
    current = parents.get(id(node))
    while current is not None:
        if isinstance(current, kind):
            return True
        current = parents.get(id(current))
    return False


def _audit_subtree_has(node, needle):
    for sub in ast.walk(node):
        if (isinstance(sub, ast.Constant) and isinstance(sub.value, str)
                and needle in sub.value):
            return True
    return False


def _audit_call_mode(node):
    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
        return str(node.args[1].value)
    return "r"


def _audit_scan_manifest(rel, text, name, add):
    """Category 5: wildcard versions + copyleft licenses (T77 §27)."""
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//")):
            continue
        license_match = _AUDIT_LICENSE_FIELD_RE.search(line)
        if license_match and _AUDIT_COPYLEFT_RE.search(
                license_match.group(1)):
            add("medium", "dependencies", rel, lineno,
                "copyleft license (%s) conflicts with proprietary/commercial "
                "distribution" % license_match.group(1).strip())
            continue
        if name == "requirements.txt":
            if "*" in stripped or "latest" in stripped.lower():
                add("medium", "dependencies", rel, lineno,
                    "unpinned wildcard dependency version - pin an exact "
                    "release")
        elif "*" in line or "latest" in line.lower():
            add("medium", "dependencies", rel, lineno,
                "unpinned wildcard dependency version - pin an exact "
                "release")


def _audit_scan_python(rel, text, add):
    """AST categories for one generated .py file (T77 §27): atomicity,
    handle leaks, corrupt-save resilience, unbounded log growth."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return
    has_atomic = any(m in text for m in _AUDIT_ATOMIC_MARKERS)
    has_rotation = any(m in text for m in _AUDIT_ROTATION_MARKERS)
    parents = _audit_parent_map(tree)
    if not has_atomic:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            dotted = _audit_dotted_name(node.func)
            if dotted == "write_text":
                if _audit_subtree_has(node.func.value, ".json"):
                    add("medium", "atomicity", rel, node.lineno,
                        "non-atomic .json write - use a temp-file + "
                        "os.replace helper")
            elif dotted == "open":
                mode = _audit_call_mode(node)
                if ("w" in mode and node.args
                        and _audit_subtree_has(node.args[0], ".json")):
                    add("medium", "atomicity", rel, node.lineno,
                        "non-atomic .json write - use a temp-file + "
                        "os.replace helper")
    closed = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _AUDIT_CLEANUP_METHODS
                and isinstance(node.func.value, ast.Name)):
            closed.add(node.func.value.id)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _audit_dotted_name(node.func) not in _AUDIT_HANDLE_NAMES:
            continue
        if _audit_has_ancestor(node, parents, ast.With):
            continue
        parent = parents.get(id(node))
        if isinstance(parent, ast.Attribute):
            continue
        assigned = None
        if isinstance(parent, ast.Assign) and node is parent.value:
            if parent.targets and isinstance(parent.targets[0], ast.Name):
                assigned = parent.targets[0].id
        if assigned is not None and assigned in closed:
            continue
        add("medium", "leaks", rel, node.lineno,
            "unmanaged socket/Popen handle - use a with-block or "
            "close()/wait() it")
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and _audit_dotted_name(node.func)
                in ("json.load", "json.loads")
                and not _audit_has_ancestor(node, parents, ast.Try)):
            add("medium", "resilience", rel, node.lineno,
                "json load without a corrupt-save fallback - guard it with "
                "try/except (JSONDecodeError, OSError)")
    if not has_rotation:
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and _audit_dotted_name(node.func) == "open"):
                mode = _audit_call_mode(node)
                if ("a" in mode and node.args
                        and _audit_subtree_has(node.args[0], ".log")):
                    add("low", "resilience", rel, node.lineno,
                        "unbounded log append - rotate or cap the log file")


def _audit_finalize(findings, draft):
    """Shape the audit result (T77 §27)."""
    severities = {f["severity"] for f in findings}
    if "high" in severities:
        status = "blocked"
    elif findings:
        status = "needs_attention"
    else:
        status = "ready"
    if findings:
        counts = {s: sum(1 for f in findings if f["severity"] == s)
                  for s in ("high", "medium", "low")}
        summary = ("%d finding(s): %d high, %d medium, %d low."
                   % (len(findings), counts["high"], counts["medium"],
                      counts["low"]))
        fix_prompt = ("Expand Scope - pre-release audit remediation "
                      "prompt:\n"
                      + "\n".join(
                          "- [%s] %s (%s:%d) %s"
                          % (f["severity"], f["category"],
                             f["file"] or ".", f["line"], f["message"])
                          for f in findings)
                      + "\nFix each finding, keep the suite green, and "
                        "re-run the audit until status is ready.")
    else:
        summary = "No findings - the target looks release-ready."
        fix_prompt = ""
    return {"ok": status == "ready", "status": status, "summary": summary,
            "findings": findings, "fix_prompt": fix_prompt,
            "privacy_disclosure_draft": draft}


def run_pre_release_audit(target_dir):
    """T77 (§27): one-button pre-release audit of a target project.

    Pure stdlib + AST, never raises. Prunes venv/.git/.worktrees/
    .harness_backups (and caches). Seven categories: security & secrets,
    atomic state writes, resource/handle leaks, release & IP readiness,
    dependency licenses, outbound-network privacy disclosure, and
    cold-start/corrupt-save resilience. Returns
    {"ok": bool, "status": "ready"|"needs_attention"|"blocked",
     "summary": str, "findings": [{"severity", "category", "file", "line",
     "message"}], "fix_prompt": str, "privacy_disclosure_draft":
     str|None} - fix_prompt is a ready-to-run Expand Scope remediation
    prompt; any high-severity finding blocks the release.
    """
    root = Path(str(target_dir or ""))
    findings = []

    def add(severity, category, file, line, message):
        findings.append({"severity": severity, "category": category,
                         "file": str(file), "line": int(line),
                         "message": message})

    if not root.is_dir():
        add("high", "target", "", 0,
            "target directory does not exist: %s" % root)
        return _audit_finalize(findings, None)

    root_names = []
    external_endpoints = set()
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = sorted(name for name in dirnames
                             if name not in _AUDIT_PRUNE_DIRS)
        if dirpath == str(root):
            root_names = [name.lower() for name in filenames]
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = str(path.relative_to(str(root)))
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if name.endswith(".py"):
                for message in audit_security_baseline(text):
                    add("high", "security", rel, 0, message)
                _audit_scan_python(rel, text, add)
            if name.endswith((".py", ".md")):
                for lineno, line in enumerate(text.splitlines(), 1):
                    for kind, masked in _hygiene_scan_line(line):
                        add("high", "secrets", rel, lineno,
                            "raw %s machine fact: %s" % (kind, masked))
            if name.endswith(_AUDIT_CODE_SUFFIXES):
                for match in _AUDIT_URL_RE.finditer(text):
                    url = match.group(0)
                    host = url.split("//", 1)[1].split("/")[0].split(":")[0]
                    if host not in _AUDIT_LOOPBACK_HOSTS:
                        external_endpoints.add(url)
            if name in _AUDIT_MANIFEST_NAMES:
                _audit_scan_manifest(rel, text, name, add)
            if name.endswith(".json") and "personal-fan-use" in text:
                add("high", "ip_readiness", rel, 0,
                    "personal-fan-use asset manifest - not releasable for "
                    "public/commercial distribution")

    if not any(n.startswith("license") for n in root_names):
        add("low", "release", "LICENSE", 0,
            "LICENSE file missing - public/commercial release needs an "
            "explicit license")
    if not any(n.startswith("readme") for n in root_names):
        add("low", "release", "README.md", 0,
            "README.md missing - document what the project does and how "
            "to run it")

    draft = None
    if external_endpoints:
        draft = ("# Privacy Disclosure\n\nThis project contacts the "
                 "following external endpoints:\n"
                 + "".join("- %s\n" % u
                           for u in sorted(external_endpoints))
                 + "\nEverything else runs offline; no other data "
                   "leaves the machine.\n")
        if not (root / "PRIVACY.md").is_file():
            add("medium", "privacy", "PRIVACY.md", 0,
                "%d external endpoint(s) detected without a plain-English "
                "PRIVACY.md disclosure" % len(external_endpoints))
    return _audit_finalize(findings, draft)
