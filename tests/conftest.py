"""Shared test fixtures.

The autouse fixture keeps the section-15.1 runtime overwrite-protection
safety lock hermetic: every test that reaches a guarded disk-write entry
point sees a fresh attestation cache and an injected subprocess stub, so no
test ever spawns a nested pytest subprocess. The import is defensive so the
red Two-Step-TDD commit (before write_guard.py lands) still collects
cleanly.
"""
import pytest

try:
    import write_guard
except ImportError:  # pragma: no cover - red phase before write_guard.py
    write_guard = None


@pytest.fixture(autouse=True)
def _hermetic_write_guard(monkeypatch):
    if write_guard is None:
        yield
        return
    monkeypatch.setattr(write_guard, "_ATTESTATION_CACHE", {})

    # keep the real seam reachable for the one test that exercises it
    monkeypatch.setattr(write_guard, "_ORIGINAL_RUN_SUBPROCESS",
                        write_guard._run_subprocess, raising=False)

    def _fake_runner(cmd, cwd=None, timeout=900):
        return 0, "1 passed in 0.01s"

    monkeypatch.setattr(write_guard, "_run_subprocess", _fake_runner)
    yield
