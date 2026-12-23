# Local TDD Harness (`local-tdd-harness`) — Architecture & Upgrade Specification

## 1. Mission & Design Constraints
Extract and generalize the existing `harness.py` and `server_ctl.py` into a standalone, zero-external-dependency Python 3.11+ autonomous coding harness (`local-tdd-harness`).
- **Zero External Python Dependencies:** Use Python standard library (`urllib.request`, `subprocess`, `json`, `re`, `pathlib`, `http.server`, `ast`, `datetime`, `time`, `os`, `shutil`) + `git` + `pytest` only. No LangChain, AutoGen, CrewAI, Flask, or FastAPI.
- **No Hardcoded User Paths or Models:** Expand all paths via `os.path.expanduser()` and load all models, endpoints, ports, temperature schedules, and thermal limits from `harness_config.json`.
- **Single-GPU & Multi-Backend Friendly:** Support both managed local engine swapping (`backend.managed_by_harness: true`, e.g., Basalt) and pre-running OpenAI-compatible servers (`managed_by_harness: false`, e.g., Ollama, LM Studio, llama.cpp, vLLM), including single-model mode where all roles point to one endpoint.

## 2. Target Repository File Layout
- `harness_config.json` — User configuration (backend settings, `implementer` / `planner_and_triage` / `deep_audit` roles, per-role `reasoning_effort`, temperatures, retry counts, cutoff schedule, GPU thermal limits).
- `server_ctl.py` — Config-driven server lifecycle manager (health polling, clean unload/reload on role switch, no-op when `managed_by_harness: false`).
- `harness.py` — Core isolated `git worktree` execution engine, best-of-attempts boilerplate synthesis, 3-alternate-approach failure reflection, 4-stage VRAM-batched closed-loop TDD expansion, and `MORNING_REPORT.md` root-cause triage.
- `queue_runner.py` + `projects_queue.json` — Priority-ordered multi-project wrapper (`priority: 1` fixed-scope workspaces with `allow_expansion: false` -> `priority: 2` personal workspaces with `allow_expansion: true`).
- `dashboard.py` — Zero-dependency local web UI (`http.server` on `127.0.0.1:8090`, auto-refreshing every 3s) reading `harness_config.json`, active worktree `tasks.json`, `git log`, `nvidia-smi`, and `MORNING_REPORT.md`.
- `examples/smoke_test_tasks.json` + `examples/smoke_test_spec.md` — 60-second verification project (`tries_per_temp: 1`) proving both the passing TDD path and the blocked -> triage hint -> `MORNING_REPORT.md` path.
- `README.md` — Quickstart, hardware notes (`Pop!_OS Linux · Single RTX 5070 Ti 12GB + 32GB RAM · Basalt · Pure Python stdlib`), VRAM-batched swap architecture, and Contact & Availability footer (`@trustybeard` on Discord).

## 3. Core Algorithmic Upgrades to Implement

### A. Best-of-Attempts Boilerplate Synthesis & Multi-Approach Reflection
1. **Per-Attempt Scorecard:** Track `(attempt_id, temp, passed_count, passed_tests, failed_tests, file_snapshots)` across every attempt rather than discarding partial successes.
2. **Complementary Boilerplate Merger (`synthesize_best_boilerplate`):** On temperature escalation or pass requeue (when `best_passed > 0`), select the top 2 complementary drafts (highest total passed + attempt passing tests the top draft missed). If 2 distinct complementary drafts exist, prompt `planner_and_triage` to merge their passing logic into one valid, syntax-checked Python starting boilerplate on disk before the next round starts; otherwise restore the single highest-passing snapshot.
3. **3 High-Level Alternate Approaches:** During temperature escalations, prompt for a 3-bullet structural root-cause diagnosis plus **3 distinct high-level alternate strategies** (printed live to stdout/log and injected into the fresh context) instead of per-test micromanagement.
4. **Head + Tail Output Slicing:** Clip long `pytest` outputs using `out[:1300] + "\n... [middle truncated] ...\n" + out[-1800:]` so top failure tracebacks are never lost.

### B. 4-Stage VRAM-Batched Closed-Loop TDD Expansion
Batch all `planner_and_triage` work into a **single model residency window** before swapping back to `implementer`:
1. **Post-Commit Diff & Security Review:** Inspect `git diff` of newly landed commits against `ARCHITECTURE.md` and emit targeted hardening tickets if real defects or boundary violations exist.
2. **Spec & Test Authoring:** Propose next-round tickets (`T8`, `T9`, ...) and write complete `tests/test_*.py` suites on disk.
3. **Pre-Implementation Test Sanity Gate:** Run `.venv/bin/python -m pytest --collect-only -q` plus static AST/regex checks (forbidding `time.sleep()`, hardcoded root paths outside `tmp_path`, or missing symbol contracts in `notes`) while `planner_and_triage` is still loaded; auto-repair or revert invalid test files before committing `test(expand-*)`.
4. **Implementer Handoff:** Swap once to `implementer` with `scope_files` restricted strictly to implementation files.

### C. Zero-Dependency Local Web Dashboard (`dashboard.py`)
- Serve a single-page HTML/CSS/JS dashboard on `127.0.0.1:8090` with JSON API endpoints (`/api/state`, `/api/commits`, `/api/report`) using Python's built-in `http.server`.
- Display: active model & GPU telemetry (`nvidia-smi` temp/VRAM), ticket board with pass high-water marks & expandable failure/hint logs, live `git log` feed, active `harness_config.json`, and rendered `MORNING_REPORT.md`.
