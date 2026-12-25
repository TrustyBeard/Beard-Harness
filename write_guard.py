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
