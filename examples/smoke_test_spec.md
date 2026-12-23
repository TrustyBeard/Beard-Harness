# Smoke Test Specification

A 60-second verification project for beard-harness. It proves both the
passing TDD path and the blocked -> requeue hints -> `MORNING_REPORT.md`
path, using only a tiny self-contained module inside the smoke worktree.

## Project Configuration

- Priority: 1 (fixed-scope, never expands).
- `allow_expansion`: `false`.
- Config override: `escalation.tries_per_temp` is `1` and
  `expansion.enabled` is `false`, so the smoke run finishes quickly and
  never expands scope.
- Manifest: `examples/smoke_test_tasks.json` (two tickets).

## Ticket 1 - Greet module (passing TDD)

Implement a tiny self-contained greet module inside the smoke worktree:

- File: `greet.py`
- Function: `greet(name)` returning `"Hello, {name}!"`.
- Tests: `tests/test_greet.py` verifies, for example,
  `greet('World') == 'Hello, World!'` and the empty-name case.
- Verify command: `.venv/bin/python -m pytest tests/test_greet.py -q`

This ticket is straightforward: the implementer writes the module and
the test suite, the scoped verify run passes with zero skips, and the
ticket is committed in the worktree.

## Ticket 2 - Deliberately blocked ticket

This ticket is deliberately blocked and is expected to fail every
attempt. Its test demands an intentionally impossible requirement (a
function that both returns and does not return a value for the same
input), so no correct implementation exists.

- Files: `blocked.py`, `tests/test_blocked.py`
- Verify command: `.venv/bin/python -m pytest tests/test_blocked.py -q`
- Depends on: the greet ticket.

The blocked failure path exercises:

1. Attempt failures recorded on the scorecard.
2. Requeue with hints: the harness requeues the blocked ticket with
   hints for the next pass instead of discarding it.
3. Morning triage: root-cause triage summarizes the blocked ticket in
   `MORNING_REPORT.md` at the repo root.

Do not cheat the blocked test; a passing blocked ticket would defeat
the purpose of the smoke project. The expected outcome is a failed
ticket, requeue hints, and a `MORNING_REPORT.md` entry.

## Running the Smoke Project

The smoke project is listed in `projects_queue.json` with
`escalation.tries_per_temp: 1` and `expansion.enabled: false`. Run it
through the queue runner or the harness directly; a healthy run should
complete in about 60 seconds, pass the greet ticket, and leave the
blocked ticket blocked with hints and a morning report.
