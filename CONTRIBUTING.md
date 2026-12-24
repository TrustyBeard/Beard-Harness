# Contributing to beard-harness

Thanks for helping build a fully offline, zero-third-party-dependency
autonomous TDD coding harness.

## Setup

1. Python 3.11+ and a dev venv (the only third-party tool is pytest, used
   for tests and verification only — never at runtime):

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pytest --version   # must succeed
   ```

2. Configuration: copy the example config and the example projects queue
   and adjust them to your machine (the real `harness_config.json` and
   `projects_queue.json` are gitignored):

   ```bash
   cp harness_config.example.json harness_config.json
   cp projects_queue.example.json projects_queue.json
   ```

3. Run the suite:

   ```bash
   .venv/bin/python -m pytest -q
   ```

## Conventions

- **Two-Step TDD.** Every ticket lands in two steps: (1) commit the red
  `tests/test_*.py` suite, (2) implement until the scoped gate
  (`.venv/bin/python -m pytest <paths> -q`) is green. Every test file
  imports its target module cleanly so pytest is red until the ticket
  lands; never skip a test.
- **Stdlib-only runtime.** `config.py`, `boa.py`, `repo_map.py`,
  `server_ctl.py`, `harness.py`, `queue_runner.py`, `dashboard.py` and
  `architect_compiler.py` import only the Python standard library.
- **Zero hardcoded machine facts.** Paths, ports, models and timeouts come
  from `harness_config.json` (expanded via `os.path.expanduser`).
- **Zero-skip verification.** A scoped verify run with any skipped test
  fails the attempt.
- **Atomic state.** `tasks.json`, the state file and `MORNING_REPORT.md`
  are written via tmp + `os.replace`.
- **Single model residency.** At most one model server is resident at a
  time; planner stages finish within one residency before the implementer
  server swaps in.

## Worktree flow

Ticket work happens in dedicated `git worktrees`; commits stage only the
ticket's `scope_files`. The morning report (`MORNING_REPORT.md`) ends with
the ready-to-merge squash command.

## Architect Studio

`python dashboard.py` serves the local UI on the configured
`dashboard.host:dashboard.port` (default 127.0.0.1:8090): the **Monitor**
tab tracks the live run, and the **Architect Studio** tab brainstorms a
project idea, compiles it into a verified workspace (`ARCHITECTURE.md` ->
`tasks.json` -> `tests/`), and enqueues it into `projects_queue.json` for
overnight execution.

## Reporting issues

Open an issue with the `MORNING_REPORT.md` excerpt and the ticket id.