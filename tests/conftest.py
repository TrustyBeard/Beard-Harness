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


@pytest.fixture(autouse=True)
def _hermetic_thermal_guard(monkeypatch):
    """T64 (§14.17): keep every unit test strictly zero-sleep on a hot GPU -
    the dashboard's module-level thermal_guard seam is a no-op here unless a
    test deliberately monkeypatches it (the T64 suite injects recorders and
    exercises harness.thermal_guard directly)."""
    try:
        import dashboard
    except ImportError:  # pragma: no cover - dashboard absent
        return
    monkeypatch.setattr(dashboard, "thermal_guard", lambda cfg: None,
                        raising=False)


@pytest.fixture()
def hermetic_config(tmp_path, monkeypatch):
    """AR-004: real configuration resolution for operations whose
    subject-under-test is not configuration provisioning.

    A minimal valid configuration (``{}``: the authoritative loader
    deep-merges it onto the documented defaults and validates it) is
    written into an isolated temporary CWD, so the strict resolver runs
    end-to-end against a real file through the supported CWD-relative
    mechanism; machine-local configuration is never consulted. Tests
    exercising missing/invalid configuration must not request this
    fixture - their AR-004 failure semantics stay untouched."""
    (tmp_path / "harness_config.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
