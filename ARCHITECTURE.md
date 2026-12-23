# beard-harness — Architecture

Zero-third-party-dependency Python 3.11+ autonomous TDD coding harness, extracted and generalized from the seed `harness.py` / `server_ctl.py` per `HARNESS_UPGRADE_SPEC.md`. This document is the single source of truth for module boundaries, configuration schema, execution semantics, and strict invariants; every ticket in `tasks.json` cites the sections it implements.

## 0. Bootstrap & Dev Dependencies

- Runtime is 100% Python standard library (§6 invariant 1). The only third-party tool is **pytest**, used exclusively for tests and verification commands — never imported by runtime code.
- Dev venv: `python3 -m venv .venv` (this machine: Python 3.14.4). pytest must be importable inside it — `.venv/bin/python -m pytest --version` must succeed. The seeded `.venv` already carries pytest 9.2.0 and has no `pip` module inside; when rebuilding, install pytest via system site-packages or an external installer.
- Committed bootstrap files at the repo root (pre-existing for every ticket — do not recreate or modify):
  - `.gitignore` — `.venv/`, `.pytest_cache/`, `__pycache__/`, `*.tmp`
  - `conftest.py` — puts the repo root on `sys.path` so `import config`, `import boa`, ... work under every pytest invocation style.
  - `pytest.ini` — `testpaths = tests`, so collection never wanders into `examples/`, worktrees, or scratch dirs. The T12 full-suite gate and the §4 stage-3 sanity gate rely on this.
- Every `verify_cmd` in `tasks.json` is a shell string of the form `.venv/bin/python -m pytest <paths> -q`, executed inside the ticket worktree (§3.1). Zero skips everywhere (§6 invariant 4).

## 1. Module Boundaries

| Module | Purpose | Depends on / uses | Must not |
|---|---|---|---|
| `config.py` | Load + validate `harness_config.json` / `projects_queue.json`; role → endpoint resolution (`single_model_mode` honored); defaults mirroring the seed constants; ticket-manifest validation | stdlib `json`, `re`, `os`, `pathlib` | Any IO beyond reading the two config files; no `subprocess`, no network, no LLM calls |
| `boa.py` | Pure BoA reliability primitives: `clip`, `parse_verify_output`, `syntax_gate`, `failure_fingerprint` (§3.5) | stdlib `ast`, `hashlib`, `re` only | Any IO, config access, or side effects — pure functions only |
| `repo_map.py` | AST repo-map context builder (§3.5.1): deterministic signature/bases rendering of the repo | stdlib `ast`, `pathlib`, `fnmatch` | LLM/network calls; non-deterministic ordering; exceeding `context.repo_map.max_chars` |
| `server_ctl.py` | Config-driven model-server lifecycle: health polling, clean unload/reload on role switch, session recycling; no-op when `managed_by_harness: false` | `config`; stdlib `subprocess`, `urllib.request`, `signal`, `time` | Hardcoded binaries/ports/paths; running prompts; two resident servers at once |
| `harness.py` | Core isolated-worktree execution engine: BoA attempt loop (§3.2), escalation & synthesis, 4-stage VRAM-batched expansion (§4), requeue/hints & morning triage (§3.3) | `config`, `boa`, `repo_map`, `server_ctl`; stdlib | Hardcoded user paths/models; bypassing zero-skip (§6.4) or regression (§3.5.3) gates; committing outside `scope_files` |
| `queue_runner.py` | Priority-ordered multi-project driver over `projects_queue.json` | `harness`, `config`; stdlib `subprocess`, `json` | Project-specific logic; parallel model servers; editing project repos beyond the harness's own worktree flow |
| `dashboard.py` | Zero-dependency local web UI on `http.server` (§5) | `config`; stdlib `http.server`, `json`, `subprocess` (nvidia-smi), `pathlib` | Binding anything other than `dashboard.host`; mutating repo/state; importing harness internals beyond reading files |

Dependency order: `queue_runner` → `harness` → {`server_ctl`, `boa`, `repo_map`} → `config`. Tests may import any module.

**Runtime/dev boundary:** `pytest` appears only inside `tests/`, `verify_cmd` strings, and documentation — never in the runtime import graph of the seven modules above.

## 2. Configuration Schema

`harness_config.json` (values below mirror the seed constants exactly):

```json
{
  "backend": {
    "host": "127.0.0.1",
    "managed_by_harness": true,
    "engine_dir": "~/ai/basalt",
    "binary": "bin/basalt",
    "serve_args": ["serve", "--config"],
    "health_timeout_sec": 180,
    "health_poll_interval_sec": 1.5,
    "stop_timeout_sec": 15,
    "max_tickets_per_session": 12
  },
  "single_model_mode": false,
  "single_model": {
    "url": "http://127.0.0.1:1234/v1/chat/completions",
    "model": "local-model"
  },
  "roles": {
    "implementer": {
      "managed_by_harness": true,
      "managed": { "port": 8081, "engine_config": "glimmer_32k.json" },
      "url": "http://127.0.0.1:8081/v1/chat/completions",
      "model": "Muse-Glimmer-1.5-30B-STQ-2.50bpw-Attn3.00",
      "temperature": 0.7,
      "reasoning_effort": "medium"
    },
    "planner_and_triage": {
      "managed_by_harness": true,
      "managed": { "port": 8080, "engine_config": "qwen4_128k.json" },
      "url": "http://127.0.0.1:8080/v1/chat/completions",
      "model": "Qwen4-35B-A3B",
      "temperature": 0.35,
      "reasoning_effort": "high"
    },
    "deep_audit": {
      "managed_by_harness": true,
      "managed": { "port": 8081, "engine_config": "glimmer_128k.json" },
      "url": "http://127.0.0.1:8081/v1/chat/completions",
      "model": "Muse-Glimmer-1.5-30B-STQ-2.50bpw-Attn3.00",
      "temperature": 0.7,
      "reasoning_effort": "high"
    }
  },
  "escalation": { "temperatures": [0.7, 0.95, 1.15], "tries_per_temp": 3 },
  "schedule": { "cutoff": "14:30", "max_ticket_passes": 3 },
  "expansion": { "enabled": true, "rounds_max": 4 },
  "thermal": {
    "enabled": true,
    "soft_limit_c": 78,
    "hard_limit_c": 86,
    "soft_cooldown_sec": 15,
    "hard_cooldown_sec": 45,
    "poll_command": ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"]
  },
  "runtime": { "cmd_timeout_sec": 180, "chat_timeout_sec": 1800 },
  "clipping": {
    "pytest_head": 1300,
    "pytest_tail": 1800,
    "result_head": 1000,
    "result_tail": 2000,
    "doc_head": 9000
  },
  "context": {
    "default_docs": ["ARCHITECTURE.md", "docs/API_SPECS.md"],
    "extra_context_globs": [],
    "repo_map": {
      "enabled": true,
      "max_chars": 12000,
      "include_globs": ["*.py"],
      "exclude_dirs": [".venv", ".git", "__pycache__", "build", "dist"]
    }
  },
  "verify": {
    "zero_skip_patterns": ["\\b[1-9]\\d*\\s+skipped\\b"],
    "sanity_collect_cmd": ".venv/bin/python -m pytest --collect-only -q",
    "regression_cmd": null
  },
  "dashboard": { "host": "127.0.0.1", "port": 8090 },
  "state_file": ".harness_state.json"
}
```

`projects_queue.json` (priority 1 = fixed-scope, never expands; priority 2 = personal, expansion-eligible):

```json
{
  "projects": [
    {
      "name": "smoke",
      "path": "~/projects/beard-harness/examples",
      "tasks": "smoke_test_tasks.json",
      "priority": 1,
      "allow_expansion": false,
      "config_overrides": { "escalation": { "tries_per_temp": 1 }, "expansion": { "enabled": false } }
    },
    {
      "name": "beard-harness",
      "path": "~/projects/beard-harness",
      "tasks": "tasks.json",
      "priority": 2,
      "allow_expansion": true,
      "config_overrides": {}
    }
  ]
}
```

Schema notes:

- `single_model_mode: true` collapses every role onto `single_model.url` / `single_model.model` (pre-running servers: Ollama, LM Studio, llama.cpp, vLLM).
- `backend.managed_by_harness: false` (or a role's own `managed_by_harness: false`) makes `server_ctl` a no-op for that role. Managed servers launch as `[binary, *serve_args, <expanduser(engine_dir)>/<engine_config>]` with `cwd=expanduser(engine_dir)`.
- `escalation.temperatures` must be non-empty and strictly ascending; `tries_per_temp >= 1`.
- `verify.regression_cmd` defaults to `null` (§3.5.3 disabled). When set, it is a shell string run in the pristine worktree at ticket start to capture baseline failure keys.
- `verify.zero_skip_patterns` are regex strings; any match in a scoped verify run fails the attempt (§6.4).
- `clipping.*` sizes feed `boa.clip` (§3.4); defaults reproduce the seed's `out[:1300] + ... + out[-1800:]` behavior.
- `schedule.cutoff` is 24-hour `"HH:MM"`; the loop halts at/after it.
- Every path-like value is expanded with `os.path.expanduser` at load time; runtime source must contain no user paths (§6.2).
- `config.validate_manifest(manifest, allow_subticket_suffix=False)` enforces the §6/§7 ticket rules; with `allow_subticket_suffix=True` ticket ids may carry one lowercase suffix (`^T\d+[a-z]?$`) for runtime re-scoped sub-tickets (§3.3) - the repo's committed manifest never uses suffixes (T12 scans `^T\d+$`).

## 3. Execution Model

### 3.1 Attempt records & verify parsing

Every coding attempt produces an `AttemptRecord` (plain dict, appended to `attempts` in the order it happened):

- `temp`, `try` — escalation coordinates (1-based try within the temp).
- `passed` — bool from `boa.parse_verify_output(rc, out, zero_skip_patterns)`.
- `passed_count`, `failed_count`, `skipped_count`, `error_count` — ints parsed from the pytest `-q` summary line (missing counts default to 0).
- `fingerprint` — `boa.failure_fingerprint(out)`; empty string when the attempt passed.
- `output` — the scoped verify output, clipped via `boa.clip` (§3.4) before it is embedded anywhere.
- `files` — scope files written by this attempt (snapshot dir path, §3.2).

Parsing rules: `rc != 0` ⇒ failed; any `zero_skip_patterns` match ⇒ failed with a `ZERO-SKIP VIOLATION` detail prefix (§6.4). The scoped run never judges the full suite.

Every log embedded in prompts, notes, or reports goes through `boa.clip` with runtime sizes from `clipping.*` — raw multi-KB pytest output never enters a prompt.

### 3.2 Attempt loop, escalation & synthesis

Per ticket, inside a dedicated worktree:

1. **Pre-check:** if all `scope_files` exist and the scoped verify already passes, commit and return without spending tokens.
2. For each `temp` in `escalation.temperatures` (ascending): reset the worktree (`git reset --hard HEAD`; `git clean -fd` excluding the `.venv` symlink), then run up to `tries_per_temp` attempts:
   - Build the prompt: target blobs for `scope_files` only, `spec_refs` docs, `context.default_docs`, `extra_context_globs`, the repo-map blob when enabled (§3.5.1), and the rolling failure summary.
   - `thermal_guard()` (§6.7) before every LLM call.
   - Apply `<file path=...>` blocks (`apply_file_blocks`: think-block strip, scope allowlist, traversal guard, single-file fenced fallback), then the `syntax_gate` pre-gate (§3.5.2) on every written file.
   - Scoped verify → `AttemptRecord`. Pass ⇒ path-scoped commit (`git add -- <scope_files>`), `note_ticket_completed()`, return `(True, detail, attempts)`.
   - Fail ⇒ append the assistant reply + clipped failure feedback to the conversation; record the fingerprint (§3.5.4).
3. **Escalation boundary** (each temp boundary, and final failure with `best_passed > 0`): `summarize_temp_failures` via `planner_and_triage` (temperature = role temperature from cfg) producing a 3-bullet structural root-cause diagnosis plus **3 distinct high-level alternate strategies**, printed live to stdout/log with a `[reflect]` prefix and injected into the fresh context — never per-test micromanagement.
4. **`synthesize_best_boilerplate`:** select the top snapshot (`select_top`: most passed, tie-break latest) and a complementary draft (`select_complement`: highest passing among drafts that pass tests the top draft missed). When two distinct complementary drafts exist, prompt `planner_and_triage` to merge their passing logic into one valid, syntax-checked starting boilerplate; validate with `syntax_gate`, fall back to restoring the top snapshot when the merge fails to parse, and preserve worktree state either way. The merged boilerplate is path-scoped committed (`boa(synthesis): <ticket-id> merged draft`) so it survives the per-temp worktree reset (step 2) and becomes the on-disk starting point for the next attempt and for any re-scoped sub-tickets (3.3).
5. Track the high-water mark `{temp, try, best_passed_count}` of the best attempt across the whole escalation (`best_passed_count` = max `passed_count` across attempts; feeds the 3.3 split eligibility) and include it in the ticket result detail; persist it on the ticket dict.
6. Cutoff check (`schedule.cutoff`) between attempts and temps; halting mid-escalation returns `(False, cutoff detail, attempts)`.

Return contract (frozen in T5): `execute_ticket(cfg, wt_dir, ticket) -> (ok: bool, detail: str, attempts: list[AttemptRecord])`.

### 3.3 Requeue, hints, stuck-ticket re-scoping & morning report

- After a pass with blocked tickets and `pass_num < schedule.max_ticket_passes`: `requeue_blocked_with_hints` asks `planner_and_triage` for a concise root-cause hint per blocked ticket (error tail clipped via `boa.clip`), appends `[hint]` to the ticket notes, resets blocked → pending, and revives `skipped_dep` tickets; the per-ticket planner verdict is strict JSON choosing either the hint or a split (below). When `best_passed > 0`, §3.2.4 synthesis runs before the requeue so the next pass starts from merged boilerplate.
- **Automatic stuck-ticket re-scoping (split branch):** when a ticket remains blocked after Pass 1 and is split-eligible - its best attempt shows partial progress (`passed_count > 0`) or it is high-complexity (`len(scope_files) > 2` or `len(notes) > 800`) - `requeue_blocked_with_hints` lets `planner_and_triage` either inject the 4-bullet `[Root-Cause Hint]` (default) or **split** the blocked ticket into two smaller, dependency-ordered sub-tickets (e.g., `T7a` -> `T7b`). Sub-ticket ids are `<parent-id>a` / `<parent-id>b` matching `^T\d+[a-z]$`, both share the parent's `scope_files`, `T7b` gets `depends_on: ["T7a"]`, `T7a` inherits the parent's `depends_on`, each is scoped to roughly half the assertions, and both start from the synthesized Best-of-Attempts boilerplate on disk (§3.2.4, committed) so the implementer solves half the assertions at a time. The blocked parent entry is replaced by the two sub-tickets; the re-scoped worktree manifest is revalidated via `config.validate_manifest(..., allow_subticket_suffix=True)` before `atomic_write`. A malformed planner verdict falls back to hint-only.
- `MORNING_REPORT.md` (atomic write): date header, worktree/branch line, completed/blocked/skipped counts, per-ticket LOCAL vs SYSTEMIC triage by `planner_and_triage` (strict JSON verdicts; on call failure, fallback verdicts mark every blocked ticket LOCAL), and for SYSTEMIC items a high-context read-only audit by `deep_audit` over a stdlib-built repo bundle (repo-map + key docs, clipped). Ends with the ready-to-merge squash command for the actual worktree branch. `stop_active_server()` always runs in `finally`.

### 3.4 Log clipping

`boa.clip(text, head, tail)` returns `text[:head] + "\n... [middle truncated] ...\n" + text[-tail:]` (exact separator; when `len(text) <= head + tail` the text is returned unchanged). Head preserves the top failure tracebacks, tail preserves the final summary; sizes come from `clipping.pytest_head` / `clipping.pytest_tail` (defaults 1300/1800, matching the seed's behavior).

### 3.5 Stdlib reliability primitives

Four primitives, all pure-stdlib, added to break the three failure modes observed in the seed's overnight runs: silent loops on unchanged failures, syntax-broken code burning full pytest cycles, and context-free prompting. The primitives themselves land in T3 (`boa.py`) and T4 (`repo_map.py`); all wiring lands in **T7**.

#### 3.5.1 AST repo map (`repo_map.py`)

`build_repo_map(root, include_globs, exclude_dirs, max_chars) -> str`: deterministic sorted `pathlib` walk; per `.py` file, `ast.parse` and render the top-level contract surface - module path header, every top-level class (bases via `ast.unparse` of the base nodes), every function/method with its full signature (args and annotations rendered via `ast.unparse`) plus the first line of its docstring, and module-level annotated assignments (type signatures) - so tickets see exact cross-file contracts in minimal tokens; skip unparseable files silently (the map never raises on broken source); clip to `max_chars` with the §3.4 separator semantics. Injected as a `<doc path="repo-map">` blob into every ticket prompt when `context.repo_map.enabled`. **Wiring (T7).**

#### 3.5.2 `syntax_gate` (`boa.py`)

`boa.syntax_gate(source) -> (ok: bool, error: str)`: fast `ast.parse` pre-gate. Run on every written scope file immediately after `apply_file_blocks`, **before** pytest. A syntax failure records the attempt as failed with the `SyntaxError` detail and skips the pytest run entirely — `ast.parse` rejects truncated or invalid syntax in well under 1 ms, so neither a model round-trip nor a full test cycle is wasted on code that cannot parse. **Wiring (T7).**

#### 3.5.3 Baseline-diff full-suite regression gate

`verify.regression_cmd` (default `null` ⇒ disabled). When set, the harness runs it once in the pristine worktree at ticket start and captures the **baseline failure keys** (test node ids from FAILED/ERROR lines). After each attempt it recomputes the keys; `regressions = current − baseline` non-empty ⇒ the commit is blocked even when the scoped verify passed, and the detail lists the regressed tests. Only previously-green tests can block — pre-committed red or expansion suites never do. **Wiring (T7).**

#### 3.5.4 `failure_fingerprint` (`boa.py`)

`boa.failure_fingerprint(out) -> str`: `hashlib.sha256` over the **sorted, timing-stripped** `FAILED`/`ERROR` lines (tokens like ` in 1.23s` and bare durations removed) — stable across runs of the same failure. Recorded on every `AttemptRecord`; when the same fingerprint appears on consecutive attempts at the same temp, the remaining tries at that temp are broken early and escalation moves to the next temp - breaking out immediately to temperature escalation and (§3.2.3-4) the Best-of-Attempts reflection/synthesis instead of repeating a stuck loop. This breaks stuck loops instead of burning `tries_per_temp` on identical output. **Wiring (T7).**

## 4. 4-Stage VRAM-Batched Expansion

Gated by `expansion.enabled`, `expansion.rounds_max`, `schedule.cutoff`, and the per-project `allow_expansion` flag (§2 queue). All `planner_and_triage` stages run in a **single model residency window** before swapping to `implementer` (invariant §6.7):

1. **Post-commit diff & security review** — inspect `git diff` of newly landed commits against `ARCHITECTURE.md`; emit targeted hardening tickets only for real defects or boundary violations (a round may emit zero).
2. **Spec & test authoring** — propose next-round tickets continuing the `^T\d+$` id sequence and write complete `tests/test_*.py` suites on disk (`<file>` blocks; `tests/` paths only).
3. **Pre-implementation test sanity gate** — while the planner is still loaded: run `verify.sanity_collect_cmd` (`.venv/bin/python -m pytest --collect-only -q`) in the worktree plus static AST/regex checks forbidding `time.sleep(`, hardcoded root paths outside `tmp_path`, and tickets whose `notes` lack symbol contracts; auto-repair trivial issues or revert invalid test files; commit `test(expand-<round>): ...` only when the gate passes.
4. **Implementer handoff** — swap once to `implementer`; expansion tickets' `scope_files` are strictly implementation files (`tests/` entries stripped) and execute through the standard `execute_ticket` flow.

Expanded tickets follow the same generalized id/uniqueness/acyclicity/`verify_cmd`-prefix rules as the seed manifest (§6, §7 — not hardcoded to T1–T7). Rounds stop at `rounds_max` or cutoff.

## 5. Dashboard (`dashboard.py`)

Single-page HTML/CSS/JS served by stdlib `http.server` (`ThreadingHTTPServer`), bound strictly to `dashboard.host:dashboard.port` (default `127.0.0.1:8090`), auto-refreshing every 3 s.

| Route | Method | Response |
|---|---|---|
| `/` | GET | The dashboard page: ticket board with pass high-water marks & expandable failure/hint logs, live `git log` feed, active config view, GPU telemetry, rendered report |
| `/api/state` | GET | JSON: active `harness_config.json` view, state file contents, tasks board (per-ticket status + high-water marks + notes/result) |
| `/api/commits?n=N` | GET | JSON: last N commits from `git log` (default N=20, bounds-checked) |
| `/api/report` | GET | Rendered `MORNING_REPORT.md`; 404 JSON when absent |
| anything else | any | 404 JSON; non-GET on API routes ⇒ 405 JSON |

- GPU telemetry: `nvidia-smi` temp/VRAM via `subprocess`, rendered as "unavailable" when the command is missing or fails (timeout-bounded, injectable).
- Markdown rendering: minimal stdlib renderer (headings, bullets, code fences, bold, inline code) — no third-party markdown library, no external JS frameworks or CDNs.
- Read-only: the dashboard never mutates the repo, state, or servers.

## 6. Strict Invariants

1. **Zero external Python dependencies at runtime.** The seven runtime modules (`config.py`, `boa.py`, `repo_map.py`, `server_ctl.py`, `harness.py`, `queue_runner.py`, `dashboard.py`) import only the Python standard library; `git` and `pytest` are the only external tools, and pytest is dev/test-only. No LangChain, AutoGen, CrewAI, Flask, FastAPI, or any other third-party package may appear in a runtime import graph. Enforced by an AST scan in `tests/test_invariants.py` (T12).
2. **Zero hardcoded machine facts.** No user paths, home directories, hostnames, ports, URLs, model names, or absolute paths in runtime source; every machine fact comes from `harness_config.json` and is expanded via `os.path.expanduser`. Enforced by regex/AST scans in `tests/test_invariants.py` (T12).
3. **Scoped isolation.** All ticket work happens in a dedicated `git worktree`; commits stage only the ticket's `scope_files` (path-scoped `git add --`); `apply_file_blocks` rejects any path escaping the worktree; worktrees are never shared across roles or projects.
4. **Zero-skip verification.** Every ticket's scoped verify runs `.venv/bin/python -m pytest <paths> -q` in the worktree venv; a non-zero skipped count (any `verify.zero_skip_patterns` match) fails the attempt. The zero-skip rule applies to the ticket's scoped run only — never to the full suite.
5. **Test hygiene.** Tests never call `time.sleep(` (use `threading.Barrier`/`Event` for concurrency), never touch the network or a real GPU, and use `tmp_path`/monkeypatch injection seams; every test file must import its target module cleanly so pytest is red until the ticket lands.
6. **Atomic, resumable state.** `tasks.json`, the state file, and `MORNING_REPORT.md` are written via `atomic_write` (tmp + `os.replace`); recorded phase/worktree/branch let a crashed run be resumed or cleaned.
7. **Single-residency VRAM batching & thermal safety.** At most one model server is resident at a time; every expansion round's planner stages complete within one residency before the implementer server starts; `thermal_guard` (config soft/hard limits + cooldowns) runs before every LLM call.

## 7. Testing Strategy

- Every ticket ships pytest tests under `tests/`; the ticket's scoped gate **is** its `verify_cmd` (`.venv/bin/python -m pytest … -q`, zero skips).
- `tests/test_harness.py` is created in T5 and **append-only** in T6–T9: later tickets add tests but never rewrite or delete existing ones. Because each scoped gate re-runs the whole file, the shared harness suite doubles as a built-in regression gate for every wiring ticket.
- T3/T4 (`boa.py`, `repo_map.py`) and T10/T11 (`queue_runner.py`, `dashboard.py`) are parallel-safe leaves; the strictly serial chain is T5 → T6 → T7 → T8, with T12 as the final gate.
- T12 adds `tests/test_invariants.py` (repo-wide §6 scans with generalized ticket-id checks: `^T\d+$`, unique, acyclic deps, `verify_cmd` prefix) and runs the **full suite** (`.venv/bin/python -m pytest -q`) as the closing gate.
- `pytest.ini` (`testpaths = tests`) keeps `examples/` and scratch dirs out of collection; pre-committed red/expansion suites never block a ticket (§3.5.3 blocks only on regressions vs baseline).