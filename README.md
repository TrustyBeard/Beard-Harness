# beard-harness

A zero-third-party-dependency, Python 3.11+ autonomous TDD coding harness.
It extracts and generalizes the seed `harness.py` / `server_ctl.py` into a
standalone harness that runs tickets in isolated `git` worktrees, uses
best-of-attempts boilerplate synthesis, and batches planner work into
VRAM-batched model residency windows before handing off to the
implementer. Runtime code uses only the Python standard library; the only
third-party tool is `pytest`, used exclusively for tests and verification
commands.

> **Pre-Alpha WIP** — beard-harness is pre-alpha, work-in-progress software:
> APIs, prompt templates, and the Studio UI change without notice, and rough
> edges are expected.

## Development Documentation

Beard-Harness is undergoing architectural review and incremental
development toward an accessible, local-first software engineering
and maintenance environment.

The following documents distinguish intended product behavior,
current implementation evidence, development priorities, and
engineering procedures:

- [Design & Direction](development/DESIGN_AND_DIRECTION.md) — product
  vision, requirements, engineering obligations, and architectural decisions.
- [Implementation Assessment](development/IMPLEMENTATION_ASSESSMENT.md) —
  implementation findings, verification evidence, and unresolved concerns.
- [Development Roadmap](development/DEVELOPMENT_ROADMAP.md) — development
  priorities, sprint objectives, and progress tracking.
- [Development Process](development/DEVELOPMENT_PROCESS.md) — planning,
  authorization, implementation, verification, and acceptance procedures.

These documents describe development governance and intended direction.
They do not imply that all proposed capabilities are currently implemented
or verified.

## Quickstart

**Platform:** POSIX only (Linux/macOS). The harness relies on `fcntl` file
locks and process-group signals (`os.killpg`, `SIGSTOP`/`SIGCONT`); Windows
is not supported.

**Recommended (first run):** the root `setup.sh` bootstrap script does the
whole first-run for you - Python check, `.venv` creation, pytest install,
config seeding from the example, an advisory GPU-based engine-preset
recommendation, and finally `harness.py --doctor` diagnostics:

```bash
./setup.sh
```

The manual steps below are exactly what `setup.sh` performs.

### 1. Bootstrap the virtual environment

```bash
python3 -m venv .venv
.venv/bin/python -m pytest --version
.venv/bin/python -m pytest -q
```

The seeded `.venv` already carries pytest. When rebuilding the venv,
install pytest via system site-packages or an external installer, then
verify that `.venv/bin/python -m pytest --version` succeeds inside it.

### 2. Configure the harness

Copy the example config (the real `harness_config.json` is gitignored)
and edit it:

```bash
cp harness_config.example.json harness_config.json
```

It defines:

- `backend` - managed-engine settings (`managed_by_harness`,
  `engine_dir`, `binary`, `serve_args`, health polling timeouts, and
  `max_tickets_per_session`).
- `roles` - `implementer`, `planner_and_triage`, and `deep_audit`, each
  with a URL, model, temperature, `reasoning_effort`, and managed-server
  port / engine config.
- `single_model_mode` / `single_model` - collapse every role onto one
  pre-running endpoint (for example Ollama, LM Studio, llama.cpp, or
  vLLM).
- `roles_mode` - `"auto"` or `"manual"`: how role assignment happens
  (T68 engine presets set it; hand-built role configs stay `"manual"`).
- `escalation`, `schedule`, `expansion`, `thermal`, `runtime`,
  `clipping`, `context`, `verify`, `dashboard`, and `state_file`.

Set `backend.managed_by_harness: false` (or a role's own
`managed_by_harness: false`) to use pre-running servers instead of
managed ones. All paths are expanded with `os.path.expanduser()`; no
user paths or model names are hardcoded in runtime code.

### 3. Run a queue

Projects are listed in `projects_queue.json` in priority order
(priority 1 = fixed-scope, never expands; priority 2 = personal,
expansion-eligible). Create the live queue from the tracked example
first (the real `projects_queue.json` is gitignored), then run the
queue sequentially:

```bash
cp projects_queue.example.json projects_queue.json
.venv/bin/python queue_runner.py
.venv/bin/python -m queue_runner
```

`queue_runner` loads each project's manifest (`tasks.json` or a
project-specific manifest such as `smoke_test_tasks.json`), applies
`config_overrides`, and runs the harness for each project in priority
order. Each ticket is executed in an isolated worktree and verified
with its own `verify_cmd`, for example:

```bash
.venv/bin/python -m pytest tests/test_config.py -q
```

### 4. Open the dashboard

```bash
.venv/bin/python dashboard.py
```

Then open the dashboard in a browser:

http://127.0.0.1:8090

The zero-dependency dashboard is built on `http.server`, auto-refreshes
every 3 seconds, and shows the active model and GPU telemetry, the
ticket board with pass high-water marks, the live `git log`, the active
`harness_config.json`, and `MORNING_REPORT.md`.

## Hardware Notes

- Operating system: Pop!_OS Linux
- GPU: Single RTX 5070 Ti 12GB
- Memory: 32GB RAM
- Engine: Basalt
- Runtime: Pure Python stdlib (standard library only, zero third-party
  Python dependencies)

In short: Pop!_OS Linux - Single RTX 5070 Ti 12GB + 32GB RAM - Basalt -
Pure Python stdlib.

Thermal limits, poll commands, and cooldowns are configurable via the
`thermal` section of `harness_config.json`; the harness checks GPU
temperature before every LLM call and cools down at soft and hard
limits.

## VRAM-Batched Swap Architecture

A single GPU hosts one resident model server at a time. `server_ctl`
manages the lifecycle: health polling, clean unload/reload on role
switch, and session recycling after `max_tickets_per_session` tickets.
It is a no-op when `managed_by_harness` is false.

Expansion work is batched into a single `planner_and_triage` residency
window before swapping back to `implementer`:

1. **Post-commit diff and security review** - inspect `git diff` of newly
   landed commits against `ARCHITECTURE.md` and emit hardening tickets.
2. **Spec and test authoring** - propose next-round tickets and write
   complete `tests/test_*.py` suites on disk.
3. **Pre-implementation test sanity gate** - run
   `.venv/bin/python -m pytest --collect-only -q` plus AST/regex checks
   while `planner_and_triage` is still loaded; auto-repair or revert
   invalid test files before committing `test(expand-*)`.
4. **Implementer handoff** - swap once to `implementer` with
   `scope_files` restricted strictly to implementation files.

The core attempt loop tracks a per-attempt scorecard, escalates
temperatures, merges complementary drafts into synthesized boilerplate,
and restores the highest-passing snapshot when no complementary draft
exists. Blocked tickets are requeued with hints and summarized in
`MORNING_REPORT.md` by morning triage.

## Contact and Availability

**Contact and Availability:** @trustybeard on Discord. Available for
questions, hardware notes, and harness support via Discord.

## License

beard-harness is released under the Apache License, Version 2.0. See
[LICENSE](LICENSE) for the full text and [NOTICE](NOTICE) for attribution.

Copyright 2026 Marcus Eley (TrustyBeard).
