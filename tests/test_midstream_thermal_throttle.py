"""T84 red suite: mid-stream GPU thermal throttling - a SIGSTOP/SIGCONT
watchdog around in-flight model requests (ARCHITECTURE.md section 34,
HARNESS_ARCHITECTURE.md section 43).

Two-Step TDD: committed red before config's thermal.midstream_* keys +
overlay thermal keys, server_ctl.midstream_thermal_watch, the harness
wrap of the two hot chat_completion sites behind a monkeypatchable
module seam, and the additive Monitor GPU thermal badge land in the
green phase.

Sections: A config defaults/validation + overlay validator, B the
watchdog context manager, C graceful degradation, D harness/dashboard
integration + docs + ticket. Every unit test injects pid/temp/signal/
sleep seams - zero real signals, zero real sleeps, no network, no GPU.
"""
import inspect
import json
import signal
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

import config
import dashboard
import harness
import server_ctl
import write_guard

ROOT = Path(__file__).resolve().parent.parent

MIDSTREAM_KEYS = ("midstream_enabled", "midstream_pause_c",
                  "midstream_resume_c", "thermal_poll_sec")


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------

def _base_cfg():
    """A minimal valid config dict for _validate_config (defaults +
    overrides layered by the caller)."""
    return json.loads(json.dumps(config.DEFAULT_CONFIG))


def _cfg_with_thermal(**thermal_over):
    cfg = _base_cfg()
    cfg["thermal"].update(thermal_over)
    return cfg


def _seam_cfg(**thermal_over):
    """Full-fixture cfg for the harness integration tests (mirrors the
    frozen test_chunked_editing/_cfg shape with a midstream-capable
    thermal block)."""
    thermal = {"enabled": True, "soft_limit_c": 78, "hard_limit_c": 86,
               "soft_cooldown_sec": 0, "hard_cooldown_sec": 0,
               "poll_command": ["nvidia-smi"],
               "midstream_enabled": True, "midstream_pause_c": 82,
               "midstream_resume_c": 74, "thermal_poll_sec": 1.5}
    thermal.update(thermal_over)
    return {
        "backend": {"host": "127.0.0.1", "managed_by_harness": True,
                    "engine_dir": "/tmp/beard-engine", "binary": "bin/basalt",
                    "serve_args": ["serve", "--config"], "health_timeout_sec": 5,
                    "health_poll_interval_sec": 0.1, "stop_timeout_sec": 1,
                    "max_tickets_per_session": 12},
        "single_model_mode": False,
        "single_model": {"url": "http://127.0.0.1:1234/v1/chat/completions",
                         "model": "local-model"},
        "roles": {
            "implementer": {"managed_by_harness": True,
                            "managed": {"port": 8081, "engine_config": "g.json"},
                            "url": "http://impl/v1/chat/completions",
                            "model": "impl-model", "temperature": 0.7,
                            "reasoning_effort": "medium"},
            "planner_and_triage": {"managed_by_harness": True,
                                   "managed": {"port": 8080,
                                               "engine_config": "q.json"},
                                   "url": "http://plan/v1/chat/completions",
                                   "model": "plan-model", "temperature": 0.35,
                                   "reasoning_effort": "high"},
            "deep_audit": {"managed_by_harness": True,
                           "managed": {"port": 8081, "engine_config": "ga.json"},
                           "url": "http://audit/v1/chat/completions",
                           "model": "audit-model", "temperature": 0.7,
                           "reasoning_effort": "high"},
        },
        "escalation": {"temperatures": [0.7], "tries_per_temp": 1,
                       "max_implementer_tokens": 16000},
        "schedule": {"cutoff": None, "max_ticket_passes": 3},
        "expansion": {"enabled": False, "rounds_max": 0},
        "thermal": thermal,
        "runtime": {"cmd_timeout_sec": 5, "chat_timeout_sec": 30},
        "clipping": {"pytest_head": 1300, "pytest_tail": 1800,
                     "result_head": 1000, "result_tail": 2000,
                     "doc_head": 9000},
        "context": {"default_docs": [], "extra_context_globs": [],
                    "repo_map": {"enabled": False}},
        "verify": {"zero_skip_patterns": [r"\b[1-9]\d*\s+skipped\b"],
                   "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
                   "regression_cmd": None},
        "dashboard": {"host": "127.0.0.1", "port": 8090},
        "state_file": ".harness_state.json",
    }


@contextmanager
def _nullcontext():
    yield


def _noop_watch(cfg, root=None):
    """A no-op stand-in for the T84 watchdog seam (autouse fixture)."""
    return _nullcontext()


@pytest.fixture(autouse=True)
def _no_real_throttle(monkeypatch):
    """Belt-and-braces: the harness seam is inert unless a test
    deliberately injects a recorder (raising=False keeps collection
clean in the red phase, before the seam exists)."""
    monkeypatch.setattr(harness, "midstream_thermal_watch",
                        _noop_watch, raising=False)


def _ticket(tid="T84", scope=("mod.py",)):
    return {"id": tid, "title": "midstream thermal throttle",
            "status": "pending", "depends_on": [],
            "scope_files": list(scope),
            "spec_refs": ["ARCHITECTURE.md \u00a734"],
            "notes": "watchdog wrap",
            "verify_cmd": ".venv/bin/python -m pytest tests/test_%s.py -q"
                          % tid.lower()}


# ---------------------------------------------------------------------------
# Section A: config defaults, validation, overlay validator
# ---------------------------------------------------------------------------

def test_default_config_carries_midstream_keys():
    th = config.DEFAULT_CONFIG["thermal"]
    for key in MIDSTREAM_KEYS:
        assert key in th, f"thermal.{key} missing from DEFAULT_CONFIG"
    assert th["midstream_enabled"] is True
    assert th["midstream_pause_c"] == 82
    assert th["midstream_resume_c"] == 74
    assert th["thermal_poll_sec"] == 1.5
    assert th["midstream_resume_c"] < th["midstream_pause_c"]


def test_load_config_deep_merges_midstream_keys(tmp_path):
    payload = {"thermal": {"midstream_pause_c": 88}}
    path = tmp_path / "harness_config.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    cfg = config.load_config(str(path))
    th = cfg["thermal"]
    assert th["midstream_pause_c"] == 88      # explicit override wins
    assert th["midstream_resume_c"] == 74     # defaults ride through
    assert th["midstream_enabled"] is True
    assert th["thermal_poll_sec"] == 1.5


def test_validate_config_accepts_wellformed_midstream_block():
    errs = config._validate_config(_cfg_with_thermal())
    assert errs == []


def test_validate_config_rejects_bad_midstream_types():
    errs = config._validate_config(
        _cfg_with_thermal(midstream_enabled="yes"))
    assert any("midstream_enabled" in e for e in errs)
    for key, bad in (("midstream_pause_c", "hot"),
                     ("midstream_resume_c", "cool"),
                     ("thermal_poll_sec", "fast")):
        errs = config._validate_config(_cfg_with_thermal(**{key: bad}))
        assert any(key in e for e in errs), f"{key}={bad!r} not rejected"


def test_validate_config_rejects_hysteresis_violation():
    # pause must stay strictly above resume, else the watchdog chatters
    errs = config._validate_config(_cfg_with_thermal(midstream_pause_c=70,
                                                     midstream_resume_c=80))
    assert any("midstream" in e for e in errs)
    errs = config._validate_config(_cfg_with_thermal(midstream_pause_c=80,
                                                     midstream_resume_c=80))
    assert any("midstream" in e for e in errs)


def test_validate_config_legacy_thermal_block_stays_valid():
    """A config without any midstream keys must still validate once the
    defaults merge in (legacy harness_config.json compatibility)."""
    cfg = _base_cfg()
    cfg["thermal"] = {"enabled": True, "soft_limit_c": 78, "hard_limit_c": 86,
                      "soft_cooldown_sec": 15, "hard_cooldown_sec": 45,
                      "poll_command": ["nvidia-smi"]}
    cfg = config._deep_merge(config.DEFAULT_CONFIG, cfg)
    errs = config._validate_config(cfg)
    assert errs == []
    assert cfg["thermal"]["midstream_pause_c"] == 82


def test_validate_runtime_overlay_accepts_thermal_keys():
    errs = config.validate_runtime_overlay(
        {"thermal_paused": True, "gpu_temp_c": 85,
         "thermal_resume_c": 74})
    assert errs == []


def test_validate_runtime_overlay_rejects_bad_thermal_types():
    errs = config.validate_runtime_overlay({"thermal_paused": "yes"})
    assert any("thermal_paused" in e for e in errs)
    errs = config.validate_runtime_overlay({"gpu_temp_c": "warm"})
    assert any("gpu_temp_c" in e for e in errs)
    errs = config.validate_runtime_overlay({"thermal_resume_c": 74.5})
    assert any("thermal_resume_c" in e for e in errs)
    errs = config.validate_runtime_overlay({"thermal": {"midstream_enabled": True}})
    assert any("thermal" in e for e in errs)


# ---------------------------------------------------------------------------
# Section B: the midstream_thermal_watch context manager
# ---------------------------------------------------------------------------

class WatchHarness:
    """Injectable seams for one midstream_thermal_watch exercise.

    ``temps`` is the scripted temperature sequence (the last value
    repeats once exhausted). ``sleep_fn`` drives the poll loop
    deterministically: the first call lets the thread proceed to its
    first sample; later calls set ``stop`` (the test's visibility
    event) and return immediately, so the loop keeps sampling until
    the watch's own stop event flips in ``__exit__``.
    """

    def __init__(self, temps, cfg=None, root=None):
        self.temps = list(temps)
        self.cfg = cfg if cfg is not None else _cfg_with_thermal()
        self.root = root if root is not None else Path("/tmp/t84-missing-root")
        self.signals = []          # (sig, pid, pgid) triples
        self.pid_getter_calls = 0
        self.stop = threading.Event()
        self._sleep_calls = 0
        self._temp_i = 0

    def wait_for(self, pred, timeout=5.0):
        """Poll ``pred`` until true or the timeout expires."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pred():
                return True
            time.sleep(0.005)
        return pred()

    # --- injected seams (keyword-only on midstream_thermal_watch) ---
    def pid_getter(self):
        self.pid_getter_calls += 1
        return 4242

    def temp_getter(self, cfg):
        if self._temp_i < len(self.temps):
            val = self.temps[self._temp_i]
            self._temp_i += 1
            return val
        return self.temps[-1]

    def signal_fn(self, sig, pid=None, pgid=None):
        self.signals.append((sig, pid, pgid))

    def sleep_fn(self, sec):
        self._sleep_calls += 1
        if self._sleep_calls == 1:
            return  # first sample proceeds without blocking
        self.stop.set()

    def count(self, sig):
        return len([s for s in self.signals if s[0] == sig])


def _watch(wh):
    """Enter the watchdog with every seam injected."""
    return server_ctl.midstream_thermal_watch(
        wh.cfg, root=wh.root, pid_getter=wh.pid_getter,
        temp_getter=wh.temp_getter, signal_fn=wh.signal_fn,
        sleep_fn=wh.sleep_fn)


def test_watch_pauses_once_at_pause_threshold():
    wh = WatchHarness([60, 90, 90, 70])
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 1
                           and wh.count(signal.SIGCONT) >= 1)
    assert wh.count(signal.SIGSTOP) == 1, wh.signals
    assert wh.count(signal.SIGCONT) == 1, wh.signals
    # hysteresis: resume only at <= resume_c (74), never right after pause
    assert wh.temps[2] == 90


def test_watch_signals_target_process_group():
    wh = WatchHarness([90, 70])
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 1
                           and wh.count(signal.SIGCONT) >= 1)
    for sig, pid, pgid in wh.signals:
        assert pid is None
        assert pgid == 4242


def test_watch_resume_uses_hysteresis_not_pause_level(tmp_path):
    # 78 sits between resume_c (74) and pause_c (82): a buggy resume
    # threshold would thaw at 78; the overlay's gpu_temp_c proves the
    # resume only ever happened at the 74 level.
    wh = WatchHarness([90, 78, 78, 74], root=tmp_path)
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGCONT) >= 1)
    data = json.loads(
        (tmp_path / config.RUNTIME_FILE).read_text(encoding="utf-8"))
    assert data["gpu_temp_c"] == 74
    assert data["thermal_paused"] is False
    assert [s[0] for s in wh.signals] == [signal.SIGSTOP, signal.SIGCONT]


def test_watch_exits_clean_when_never_hot():
    wh = WatchHarness([55, 55, 55])
    with _watch(wh):
        assert wh.wait_for(lambda: wh._sleep_calls >= 4)
    assert wh.signals == []
    assert wh.pid_getter_calls >= 1


def test_watch_repauses_after_cooling_below_pause_only():
    # hot -> cool to 78 (still paused) -> cool to 74 (resumed) -> hot
    # again; __exit__'s safety resume closes the sequence.
    wh = WatchHarness([90, 78, 74, 85])
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 2
                           and wh.count(signal.SIGCONT) >= 1)
    seq = [s[0] for s in wh.signals]
    assert seq == [signal.SIGSTOP, signal.SIGCONT,
                   signal.SIGSTOP, signal.SIGCONT]


def test_watch_exit_safety_resumes_if_still_paused():
    """If the body raises while the process group is paused, __exit__
    must SIGCONT so nothing is left frozen."""
    wh = WatchHarness([90])  # hot for the whole body
    with pytest.raises(RuntimeError):
        with _watch(wh):
            assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 1)
            raise RuntimeError("body blew up")
    seq = [s[0] for s in wh.signals]
    assert seq == [signal.SIGSTOP, signal.SIGCONT]


def test_watch_writes_overlay_on_transitions(tmp_path):
    root = tmp_path
    wh = WatchHarness([90, 70], root=root)
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 1
                           and wh.count(signal.SIGCONT) >= 1)
    overlay_path = root / config.RUNTIME_FILE
    data = json.loads(overlay_path.read_text(encoding="utf-8"))
    assert data["thermal_paused"] is False
    assert isinstance(data.get("gpu_temp_c"), (int, float))
    assert data.get("thermal_resume_c") == 74


def test_watch_overlay_write_errors_never_raise(tmp_path, monkeypatch):
    def boom(path, overlay):
        raise OSError("disk on fire")
    monkeypatch.setattr(config, "write_runtime_overlay", boom)
    wh = WatchHarness([90, 70], root=tmp_path)
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 1)
    assert wh.count(signal.SIGSTOP) == 1


def test_watch_logs_plain_english_transitions(capsys):
    wh = WatchHarness([90, 70])
    with _watch(wh):
        assert wh.wait_for(lambda: wh.count(signal.SIGSTOP) >= 1
                           and wh.count(signal.SIGCONT) >= 1)
    text = capsys.readouterr().out
    assert "thermal" in text.lower()
    assert "82" in text          # pause threshold mentioned
    assert "74" in text          # resume threshold mentioned
    assert "paused" in text.lower()
    assert "resumed" in text.lower()


class _LiveProc:
    pid = 31337

    def poll(self):
        return None


class _DeadProc:
    pid = 99

    def poll(self):
        return 0


def test_default_midstream_pid_helper(monkeypatch):
    """The frozen default seam resolves the live model-server process."""
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", None)
    assert server_ctl._default_midstream_pid() is None
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _DeadProc())
    assert server_ctl._default_midstream_pid() is None

    class _ExplodingProc:
        pid = 7

        def poll(self):
            raise RuntimeError("zombie")

    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _ExplodingProc())
    assert server_ctl._default_midstream_pid() is None
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _LiveProc())
    assert server_ctl._default_midstream_pid() == 31337


def test_watch_default_pid_getter_path(tmp_path, monkeypatch):
    """With pid_getter omitted the default reads ACTIVE_PROC and the
    cool-GPU loop signals nothing."""
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _LiveProc())
    wh = WatchHarness([55, 55])
    with server_ctl.midstream_thermal_watch(
            wh.cfg, root=wh.root, temp_getter=wh.temp_getter,
            signal_fn=wh.signal_fn, sleep_fn=wh.sleep_fn):
        assert wh.wait_for(lambda: wh._sleep_calls >= 3)
    assert wh.signals == []
    assert wh.pid_getter_calls == 0   # the injected getter was not used


def test_default_midstream_signal_uses_killpg(monkeypatch):
    calls = []
    monkeypatch.setattr(server_ctl.os, "killpg",
                        lambda pgid, sig: calls.append((pgid, sig)))
    server_ctl._default_midstream_signal(signal.SIGSTOP, pgid=4242)
    assert calls == [(4242, signal.SIGSTOP)]
    server_ctl._default_midstream_signal(signal.SIGCONT, pid=99)
    assert calls[-1] == (99, signal.SIGCONT)


def test_default_midstream_temp_reads_poll_command(monkeypatch):
    def fake_co(cmd, text=None, timeout=None):
        return "81\n"
    monkeypatch.setattr(server_ctl.subprocess, "check_output", fake_co)
    assert server_ctl._default_midstream_temp({}) == 81


def test_default_midstream_temp_failure_returns_none(monkeypatch):
    def raiser(cmd, text=None, timeout=None):
        raise OSError("no nvidia-smi")
    monkeypatch.setattr(server_ctl.subprocess, "check_output", raiser)
    assert server_ctl._default_midstream_temp({}) is None


def test_watch_exercises_default_temp_and_signal_seams(tmp_path, monkeypatch):
    """End-to-end through every default seam: poll_command temp +
    killpg signal + ACTIVE_PROC pid."""
    seq = iter(["90\n", "70\n", "70\n", "70\n"])

    def fake_co(cmd, text=None, timeout=None):
        return next(seq)
    monkeypatch.setattr(server_ctl.subprocess, "check_output", fake_co)
    killpg_calls = []
    monkeypatch.setattr(server_ctl.os, "killpg",
                        lambda pgid, sig: killpg_calls.append((pgid, sig)))
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", _LiveProc())
    wh = WatchHarness([0])
    with server_ctl.midstream_thermal_watch(
            wh.cfg, root=tmp_path, sleep_fn=wh.sleep_fn):
        assert wh.wait_for(lambda: len(killpg_calls) >= 2)
    assert [s for _, s in killpg_calls] == [signal.SIGSTOP,
                                            signal.SIGCONT]


def test_watch_default_sleep_is_the_module_seam():
    """The default sleep_fn seam must be the module-level _sleep so
    tests never really wait."""
    src = inspect.getsource(server_ctl.midstream_thermal_watch)
    assert "_sleep" in src


def test_watch_poll_thread_is_daemon():
    """No blocking thread joins on the caller: the poll thread is a
    daemon and __exit__ flips the stop event + joins with a timeout."""
    wh = WatchHarness([55, 55])
    with _watch(wh):
        assert wh.wait_for(lambda: wh._sleep_calls >= 2)
    threads = [t for t in threading.enumerate()
               if t is not threading.current_thread()]
    assert all(t.daemon or not t.is_alive() for t in threads)


# ---------------------------------------------------------------------------
# Section C: graceful degradation (never raises, never blocks)
# ---------------------------------------------------------------------------

def test_watch_disabled_thermal_passthrough():
    """thermal.enabled=False -> zero polling, zero signals."""
    wh = WatchHarness([90, 90], cfg=_cfg_with_thermal(enabled=False))
    with _watch(wh):
        pass
    assert wh.signals == []
    assert wh.pid_getter_calls == 0


def test_watch_midstream_disabled_passthrough():
    wh = WatchHarness([90, 90],
                      cfg=_cfg_with_thermal(midstream_enabled=False))
    with _watch(wh):
        pass
    assert wh.signals == []
    assert wh.pid_getter_calls == 0


def test_watch_no_live_process_passthrough(monkeypatch):
    """No resident model server -> the watchdog degrades to a no-op."""
    monkeypatch.setattr(server_ctl, "ACTIVE_PROC", None)
    wh = WatchHarness([90, 90])
    with server_ctl.midstream_thermal_watch(
            wh.cfg, root=wh.root, temp_getter=wh.temp_getter,
            signal_fn=wh.signal_fn, sleep_fn=wh.sleep_fn):
        pass
    assert wh.signals == []


def test_watch_missing_sigstop_support_passthrough(monkeypatch):
    """Platforms without SIGSTOP degrade silently (no signals ever)."""
    monkeypatch.setattr(server_ctl.signal, "SIGSTOP", None)
    wh = WatchHarness([90, 90])
    with _watch(wh):
        pass
    assert wh.signals == []


def test_watch_bad_thresholds_passthrough():
    """Non-numeric thresholds degrade to a no-op, never raise."""
    wh = WatchHarness([90, 90], cfg=_cfg_with_thermal(midstream_pause_c="hot"))
    with _watch(wh):
        pass
    assert wh.signals == []
    assert wh.pid_getter_calls == 0


def test_watch_temp_getter_failure_never_raises():
    def hot_temp(cfg):
        raise RuntimeError("nvidia-smi exploded")
    wh = WatchHarness([90])
    wh.temp_getter = hot_temp
    with _watch(wh):
        assert wh.wait_for(lambda: wh._sleep_calls >= 2)
    assert wh.signals == []


def test_watch_none_temperature_never_signals():
    wh = WatchHarness([None, None, None])
    with _watch(wh):
        assert wh.wait_for(lambda: wh._sleep_calls >= 2)
    assert wh.signals == []


def test_watch_signal_failure_never_raises():
    def bad_signal(sig, pid=None, pgid=None):
        raise OSError("no permission")
    wh = WatchHarness([90, 70])
    wh.signal_fn = bad_signal
    with _watch(wh):
        assert wh.wait_for(lambda: wh._sleep_calls >= 2)


def test_watch_resume_signal_failure_never_raises():
    """A failing SIGCONT mid-loop is swallowed; the watch never raises
    and the paused flag simply stays set (the __exit__ safety retries)."""
    seen = []

    def flaky(sig, pid=None, pgid=None):
        seen.append(sig)
        if sig == signal.SIGCONT:
            raise OSError("no permission")

    wh = WatchHarness([90, 70])
    wh.signal_fn = flaky
    with _watch(wh):
        assert wh.wait_for(lambda: wh._sleep_calls >= 2)
    assert seen[0] == signal.SIGSTOP


def test_watch_exit_safety_signal_failure_never_raises():
    """__exit__'s safety SIGCONT swallows signal failures too."""
    seen = []

    def flaky(sig, pid=None, pgid=None):
        seen.append(sig)
        if sig == signal.SIGCONT:
            raise OSError("no permission")

    wh = WatchHarness([90])
    wh.signal_fn = flaky
    with _watch(wh):
        assert wh.wait_for(lambda: seen and seen[0] == signal.SIGSTOP)
    assert seen == [signal.SIGSTOP, signal.SIGCONT]


def test_watch_non_dict_cfg_passthrough():
    """A garbage cfg (None / list / str) degrades to a no-op, never
    raises (the bad cfg goes straight to the watch; the harness only
    supplies the seams)."""
    for bad_cfg in (None, [], "thermal"):
        wh = WatchHarness([90, 90])
        with server_ctl.midstream_thermal_watch(
                bad_cfg, root=wh.root, pid_getter=wh.pid_getter,
                temp_getter=wh.temp_getter, signal_fn=wh.signal_fn,
                sleep_fn=wh.sleep_fn):
            pass
        assert wh.signals == []
        assert wh.pid_getter_calls == 0


# ---------------------------------------------------------------------------
# Section D: harness/dashboard integration, docs, ticket, hygiene
# ---------------------------------------------------------------------------

class WatchRecorder:
    """Records midstream_thermal_watch seam usage from harness sites."""

    def __init__(self, cfg=None, root=None):
        self.calls = []
        self.cfg = cfg
        self.root = root

    @contextmanager
    def __call__(self, cfg, root=None):
        self.calls.append((cfg, root))
        yield


def _stub_harness_seams(monkeypatch, verify_script=None):
    """Inert harness seams; ``verify_script`` scripts the successive
    run_scoped_verify results (default: instant pass)."""
    script = list(verify_script or [(0, "1 passed in 0.01s")])
    state = {"n": 0}

    def fake_verify(wt, ticket, timeout=180):
        state["n"] += 1
        if state["n"] <= len(script):
            return script[state["n"] - 1]
        return script[-1]

    monkeypatch.setattr(harness, "ensure_server",
                        lambda cfg, role, **kw: None)
    monkeypatch.setattr(harness, "note_ticket_completed", lambda: None)
    monkeypatch.setattr(harness, "stop_active_server", lambda cfg: None)
    monkeypatch.setattr(harness, "thermal_guard", lambda cfg: None)
    monkeypatch.setattr(harness, "runtime_stop_requested",
                        lambda cfg=None: False)
    monkeypatch.setattr(harness, "past_cutoff", lambda cfg: False)
    monkeypatch.setattr(harness, "get_gpu_temp", lambda cfg: None)
    monkeypatch.setattr(harness, "run_scoped_verify", fake_verify)
    monkeypatch.setattr(harness, "commit_scope",
                        lambda wt, ticket, message=None, timeout=180,
                        manifest_data=None, result_summary="":
                        (True, "ok"))
    monkeypatch.setattr(harness, "run_cmd", lambda *a, **kw: (0, ""))


def _reply(scope_file="mod.py", body="VALUE = 1\n"):
    return '<file path="%s">\n%s</file>' % (scope_file, body)


def test_harness_exposes_midstream_seam():
    assert hasattr(harness, "midstream_thermal_watch")
    assert callable(harness.midstream_thermal_watch)


def test_harness_boa_chat_site_runs_inside_watch(tmp_path, monkeypatch):
    """The BoA implementer chat call is wrapped by the midstream seam.

    The first scoped verify fails so the pre-check shortcut cannot skip
    the LLM path; the second passes and the ticket completes.
    """
    _stub_harness_seams(monkeypatch,
                        verify_script=[(1, "1 failed in 0.01s"),
                                       (0, "1 passed in 0.01s")])
    (tmp_path / "mod.py").write_text("VALUE = 0\n", encoding="utf-8")
    rec = WatchRecorder()
    monkeypatch.setattr(harness, "midstream_thermal_watch", rec)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _reply())
    ticket = _ticket()
    cfg = _seam_cfg()
    ok, detail, attempts = harness.execute_ticket(cfg, tmp_path, ticket)
    assert ok is True, detail
    assert len(rec.calls) >= 1, "BoA chat site not wrapped"


def test_harness_substep_chat_site_runs_inside_watch(tmp_path, monkeypatch):
    """The expansion sub-step chat call is wrapped by the same seam."""
    _stub_harness_seams(monkeypatch)
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "feature.py").write_text("A = 1\n", encoding="utf-8")
    rec = WatchRecorder()
    monkeypatch.setattr(harness, "midstream_thermal_watch", rec)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _reply("src/feature.py",
                                                "A = 2\n"))
    step = {"id": "T84_s1", "instruction": "patch",
            "files": ["src/feature.py"], "line_range": ""}
    ticket = _ticket()
    ticket["scope_files"] = ["src/feature.py"]
    cfg = _seam_cfg()
    ok, detail, attempts = harness._run_substeps(cfg, tmp_path, ticket,
                                                 [step])
    assert ok is True, detail
    assert len(rec.calls) >= 1, "sub-step chat site not wrapped"


def test_harness_wrap_degrades_when_watch_disabled(tmp_path, monkeypatch):
    """With midstream disabled the wrap is still entered (the seam
    itself decides), so the chat call shape is unchanged."""
    _stub_harness_seams(monkeypatch,
                        verify_script=[(1, "1 failed in 0.01s"),
                                       (0, "1 passed in 0.01s")])
    (tmp_path / "mod.py").write_text("VALUE = 0\n", encoding="utf-8")
    rec = WatchRecorder()
    monkeypatch.setattr(harness, "midstream_thermal_watch", rec)
    monkeypatch.setattr(harness, "chat_completion",
                        lambda *a, **kw: _reply())
    cfg = _seam_cfg(midstream_enabled=False)
    ok, detail, attempts = harness.execute_ticket(cfg, tmp_path, _ticket())
    assert ok is True, detail
    assert len(rec.calls) >= 1


def test_run_overnight_pass_points_watch_root_at_repo(tmp_path, monkeypatch):
    """The overnight pass aims the watchdog overlay writes at the repo
    root (the dashboard reads the runtime overlay from there)."""
    _stub_harness_seams(monkeypatch)
    monkeypatch.setattr(harness, "requeue_blocked_with_hints",
                        lambda *a, **kw: False)
    monkeypatch.setattr(harness, "maybe_expand_scope",
                        lambda *a, **kw: [])
    monkeypatch.setattr(harness, "_THERMAL_WATCH_ROOT", [None],
                        raising=False)
    manifest = {"tickets": [dict(_ticket(), status="done")]}
    harness.run_overnight_pass(_seam_cfg(), tmp_path, manifest, tmp_path)
    assert harness._THERMAL_WATCH_ROOT[0] == str(tmp_path)


def test_dashboard_state_exposes_thermal_runtime_keys(tmp_path):
    """build_state's runtime payload carries the T84 overlay keys when
    the watchdog wrote them."""
    overlay = {"thermal_paused": True, "gpu_temp_c": 85,
               "thermal_resume_c": 74}
    (tmp_path / config.RUNTIME_FILE).write_text(
        json.dumps(overlay), encoding="utf-8")
    state = dashboard.build_state(cfg=_base_cfg(), root=str(tmp_path),
                                  gpu_runner=lambda cmd, timeout=None:
                                  (1, ""))
    rt = state["runtime"]
    assert rt.get("thermal_paused") is True
    assert rt.get("gpu_temp_c") == 85
    assert rt.get("thermal_resume_c") == 74


def test_dashboard_catalog_has_thermal_badge_key():
    for lang in ("en", "de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        assert "thermal_badge" in table, f"{lang} missing thermal_badge"
        assert table["thermal_badge"]


def test_dashboard_catalog_parity_kept():
    en = dashboard.I18N_CATALOG["en"]
    for lang in ("de", "es"):
        table = dashboard.I18N_CATALOG[lang]
        missing = [k for k in en if k not in table]
        extra = [k for k in table if k not in en]
        assert not missing, f"{lang} missing: {missing}"
        assert not extra, f"{lang} extra: {extra}"


def test_dashboard_html_has_thermal_badge_hook():
    html = dashboard.index_html()
    assert "thermal-paused" in html or "thermal_paused" in html
    assert "thermal_badge" in html


def test_architecture_documents_t84():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 34." in text
    assert "midstream" in text.lower()
    assert "SIGSTOP" in text
    assert "SIGCONT" in text


def test_harness_architecture_documents_t84():
    text = (ROOT / "HARNESS_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## 43." in text
    assert "midstream" in text.lower()


def test_architecture_table_lists_midstream_seam():
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "midstream_thermal_watch" in text


def test_t84_ticket_exists_and_validates():
    manifest = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    tickets = manifest["tickets"]
    t84 = [t for t in tickets if t.get("id") == "T84"]
    assert t84, "T84 ticket missing from tasks.json"
    assert t84[0]["depends_on"] == ["T83"]
    assert t84[0]["verify_cmd"] == (
        ".venv/bin/python -m pytest tests/test_midstream_thermal_throttle.py -q")
    assert config.validate_manifest(manifest) == []


def test_t84_ticket_is_done():
    manifest = json.loads((ROOT / "tasks.json").read_text(encoding="utf-8"))
    t84 = [t for t in manifest["tickets"] if t.get("id") == "T84"]
    assert t84 and t84[0]["status"] == "done"


def test_repo_hygiene_stays_clean():
    assert write_guard.check_repo_hygiene(str(ROOT)) == []
