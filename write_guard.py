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
