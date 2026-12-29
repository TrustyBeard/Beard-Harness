# beard-harness — Architecture

Zero-third-party-dependency Python 3.11+ autonomous TDD coding harness, extracted and generalized from the seed `harness.py` / `server_ctl.py`. This document is the single source of truth for module boundaries, configuration schema, execution semantics, and strict invariants; every ticket in `tasks.json` cites the sections it implements.

## 0. Bootstrap & Dev Dependencies

- Runtime is 100% Python standard library (§6 invariant 1). The only third-party tool is **pytest**, used exclusively for tests and verification commands — never imported by runtime code.
- Dev venv: `python3 -m venv .venv` (this machine: Python 3.14.4). pytest must be importable inside it — `.venv/bin/python -m pytest --version` must succeed. The seeded `.venv` already carries pytest 9.2.0 and has no `pip` module inside; when rebuilding, install pytest via system site-packages or an external installer.
- Root bootstrap script `setup.sh` (T68, §18): POSIX `sh` first-run bootstrap - Python ≥3.10 check, `.venv` + pytest creation, config seeding from `harness_config.example.json`, advisory GPU detection (engine-preset recommendation only; never hard-fails), and a final `harness.py --doctor` diagnostics run. Idempotent; safe to re-run.
- Committed bootstrap files at the repo root (pre-existing for every ticket — do not recreate or modify):
  - `.gitignore` — `.venv/`, `.pytest_cache/`, `__pycache__/`, `*.tmp`; the T15 release ticket extends it with the runtime artifacts of §9 (it is the only ticket allowed to modify the bootstrap file)
  - `conftest.py` — puts the repo root on `sys.path` so `import config`, `import boa`, ... work under every pytest invocation style.
  - `pytest.ini` — `testpaths = tests`, so collection never wanders into `examples/`, worktrees, or scratch dirs. The T12 full-suite gate and the §4 stage-3 sanity gate rely on this.
- Every `verify_cmd` in `tasks.json` is a shell string of the form `.venv/bin/python -m pytest <paths> -q`, executed inside the ticket worktree (§3.1). Zero skips everywhere (§6 invariant 4).

## 1. Module Boundaries

| Module | Purpose | Depends on / uses | Must not |
|---|---|---|---|
| `config.py` | Load + validate `harness_config.json` / `projects_queue.json`; role → endpoint resolution (`single_model_mode` honored); defaults mirroring the seed constants; ticket-manifest validation; T68 (§18) engine quick-presets (`ENGINE_PRESETS` / `apply_engine_preset`), `roles_mode` inference, local engine discovery (`discover_local_models`), dynamic test caps (`compute_ticket_test_cap`), T70 (§20) studio_guide sidekick resolver (`resolve_studio_guide`), T72 (§22) ticket-id auto-normalization (`normalize_manifest_ticket_ids`), T75 (§25) advisory-locked runtime-overlay read-modify-write (`_overlay_write_lock`: sibling `.lock` file held with `fcntl.flock` + module thread lock, unique-tmp writes), T81 (§31) `effective_ticket_status` pure pending-default status helper, T84 (§34) midstream thermal keys (`midstream_enabled`/`midstream_pause_c`/`midstream_resume_c`/`thermal_poll_sec`) + overlay `thermal_paused`/`gpu_temp_c`/`thermal_resume_c` validator keys, T88 (§38) per-ticket budget keys (`max_ticket_minutes`/`max_ticket_tokens`, presence-conditional validation), T93 (§43) cross-project preferences file name (`user_preferences_file`, presence-conditional validation) , T94 (§44) Colibri discovery endpoint (`DISCOVERY_ENDPOINTS["colibri"]` port 8000) + `colibri` engine preset, T95 (§45) historical archive rotation (`archive_completed_tickets` + `_atomic_write_json`), archive-aware `validate_manifest(archived_ids=...)`, `auto_archive_completed` opt-in key (seed False, presence-conditional validation) | stdlib `json`, `re`, `os`, `pathlib`, `urllib.request` (discovery probe seam only), `contextlib`/`fcntl`/`tempfile`/`threading` (T75 overlay lock) | Any IO beyond reading the two config files plus the §18 bounded loopback engine-probe seam (injectable `probe`, loopback-only URLs from `DISCOVERY_ENDPOINTS`, short timeout), the T95 (§45) tasks.json/tasks_archive.json rotation writes; no `subprocess`, no other network, no LLM calls |
| `boa.py` | Pure BoA reliability primitives: `clip`, `parse_verify_output`, `syntax_gate`, `failure_fingerprint` (§3.5) | stdlib `ast`, `hashlib`, `re` only | Any IO, config access, or side effects — pure functions only |
| `repo_map.py` | AST repo-map context builder (§3.5.1): deterministic signature/bases rendering of the repo; T93 (§43) cached symbol graph (`build_symbol_graph` / `query_relevant_subgraph` - mtime+SHA-256 `.harness_repo_graph.json` cache, compact 1-hop neighbor subgraph) | stdlib `ast`, `fnmatch`, `os`, `hashlib`, `json` | LLM/network calls; non-deterministic ordering; exceeding `context.repo_map.max_chars` |
| `server_ctl.py` | Config-driven model-server lifecycle: health polling, clean unload/reload on role switch, session recycling; no-op when `managed_by_harness: false`; T75 (§25) `_serialized` RLock guard around ensure/stop/note for concurrent dashboard handler threads, T84 (§34) `midstream_thermal_watch` SIGSTOP/SIGCONT mid-stream throttle watchdog | `config`; stdlib `subprocess`, `urllib.request`, `signal`, `threading`, `time` | Hardcoded binaries/ports/paths; running prompts; two resident servers at once |
| `harness.py` | Core isolated-worktree execution engine: BoA attempt loop (§3.2), escalation & synthesis, 4-stage VRAM-batched expansion (§4), requeue/hints & morning triage (§3.3), persistent `LESSONS.md` memory (§3.6), periodic full-suite regression checkpoints (§3.5.3), one-shot environment diagnostics (`run_doctor` / `--doctor`, §18), T71 (§21) surgical `<edit>` search/replace patches + chunked line-window prompts, T73 (§23) vision-driven dynamic run horizon (`compute_dynamic_run_budget` / `check_off_vision_criteria`), T75 (§25) tokenized command gate (`validate_executable_cmd` at the `run_cmd` shell choke point), unique-tmp `atomic_write`, bounded readiness walk (`_HEALTH_MAX_FILES`), T77 (§27) `--pre-release-audit` CLI hook (`_run_pre_release_audit_cli`, doctor precedent, T81 (§31) effective-status pending normalization (overnight pending filter + morning-report/next-step `[pending]` display), T84 (§34) mid-stream thermal wrap of the BoA + sub-step chat sites, T88 (§38) pre-run checkpoints (`create_prerun_checkpoint`/`restore_prerun_checkpoint`) + per-ticket runaway budgets (`_ticket_budget_hit`) + auto CHANGELOG entries (`append_changelog_entry`), T89 (§39) cross-platform verify interpreter fallback (`resolve_verify_cmd` + `_log` seam), T92 (§42) hash-based repeat-edit loop guard (`compute_edit_signature` / `detect_repeat_edit_loop` cross-temperature early break) + bounded domain event log (`log_harness_event` -> rotating `logs/beard-harness.log`, masked via the reused write_guard shapes) , T94 (§44) bounded one-round `<read_request>` implementer inspection (`_implementer_read_round`) + cached 1-hop subgraph ticket-prompt repo context (`_repo_context_blob`), T95 (§45) opt-in archive rotation hook (`maybe_archive_manifest` + the `run_overnight_pass` `auto_archive_completed` seam) | `config`, `boa`, `repo_map`, `server_ctl`, `write_guard` (T77 audit seam); stdlib | Hardcoded user paths/models; bypassing zero-skip (§6.4) or regression (§3.5.3) gates; committing outside `scope_files` |
| `queue_runner.py` | Priority-ordered multi-project driver over `projects_queue.json` | `harness`, `config`; stdlib `subprocess`, `json` | Project-specific logic; parallel model servers; editing project repos beyond the harness's own worktree flow |
| `dashboard.py` | Zero-dependency local web UI on `http.server` (§5) + the Architect Studio tab (§8.1) + Monitor v3 (§10.4) + T70 (§20) studio_guide chat routing & format-prompt/blueprint-handoff seams, T73 (§23) just-build-it fast-track wiring & rounds_max 0-12 UI cap, T75 (§25) loopback-only bind guard (`validate_bind_host`), 10 MB POST body cap (413), log-tail realpath containment, flock queue-spawn guard, unique-tmp queue/merge writes, T77 (§27) pre-release audit seam + `POST /api/pre-release-audit` route + Studio Auto-Fix card, T78 (§28) build-feed narration seam + `GET /api/architect/build-feed` route + Studio narration banner + preserved-chat approve divider + accessible typing indicator, T80 (§30) inline Start Building Now CTA in `<spec>` bubbles + conditional `auto_build` server flag + auto-triggered approvePlan + transient status note, T81 (§31) queue-row remove button + `POST /api/queue/remove`, Studio build-handoff banner + relabeled action buttons, `#stop-all-btn` + confirm-gated `POST /api/shutdown` + `shutdown_hook`/atexit model-unload cleanup, T82 (§32) `<list_dir>` directory-listing rounds in the Studio chat loop, T84 (§34) GPU thermal-paused badge on the Graphics Card KPI, T85 (§35) batch prompts/ folder builder (`scan-prompts`/`batch-prompts` routes, Studio preview checklist, depends_on-chained ticket batching, go-ahead auto-trigger), T87 (§37) verified queue handoff (read-back verifier + 409 guard) + auto runner start + empty-queue Run-button guard, T88 (§38) one-click pre-run checkpoint restore (route + Monitor button + question-gated USER_GUIDE context injection), T89 (§39) queue-remove ✕ failure warning (`removed === true` re-render + localized `queue_remove_failed` err-text), T92 (§42) Studio chat context compaction wiring (pre-dispatch `compact_studio_history` + VRAM-context domain line), T93 (§43) My Preferences drawer + `GET/POST /api/user-preferences` routes + cross-project `[User Preferences]` prompt injection + "remember that I prefer" capture , T94 (§44) live discovered-models picker payload + `model_override` chat routing + Colibri preset label, T95 (§45) static ui/ asset extraction (ui/index.html + ui/styles.css + ui/app.js + ui/i18n/{en,de,es}.json via load_i18n_catalog/_read_ui_asset, byte-identical inline index_html() reassembly) + allowlisted /ui/ GET serving (_serve_ui_asset/_send_asset with write-guard containment) | `config`, `architect_compiler`, `server_ctl`, the harness chat client + the §18 doctor seam (`run_doctor`); stdlib `http.server`, `json`, `subprocess` (nvidia-smi), `fcntl` (T75 spawn guard), `pathlib` | Binding anything other than `dashboard.host`; mutating repo/state beyond the explicit §8.1 compile target + `projects_queue.json` + the §10.1 runtime overlay (+ the §18 apply-preset rewrite of the server-root `harness_config.json`); importing harness internals beyond the chat client and the doctor seam |
| `architect_compiler.py` | Offline 3-stage project compiler (§8.2): deterministic prompt templates + extraction validators turning a brainstorm transcript into verified `ARCHITECTURE.md` / `tasks.json` / `tests/test_*.py`, plus safe-branching `prepare_target` (§10.2), T70 (§20) strict Two-Step TDD prompt generator (`build_strict_tdd_prompt`), T71 (§21) oversized-markdown section slicing (`chunked_section_slice`), T72 (§22) manifest id normalization wiring (`_manifest_prior_ids`), T73 (§23) decisive-discovery prompt paragraph + `is_actionable_goal` / `JUST_BUILD_IT_CLAUSE`, T76 (§26) end-appended ethics paragraph in `ARCHITECT_SYSTEM_PROMPT` (BASE_ARCHITECTURE.md §19 red lines, calm non-preachy refusal + local-only pivot), T78 (§28) plain-English build narration + self-calibrating ETA + cross-project timing baseline + `<live_build_status>` context block + `.harness_chat_history.json` transcript archive, T79 (§29) bounded distill plan payload (≤ 12,000 chars) for the Stage 1/2 prompts + `<think>`-stripping resilient `extract_fenced_json` + one-shot Stage-2 format-repair retry + `.harness_backups/stage_reject.log` reject diagnostics, T80 (§30) `<spec>` wrapper + honest-handoff + multi-feature batch framing prompt append + `has_explicit_build_approval` go-ahead detector, T81 (§31) `remove_queue_entry` atomic by-path queue removal, T82 (§32) `list_project_dir` workspace directory enumeration + `<list_dir>` protocol (`extract_list_dir_request` / `format_list_dir_result_block`), T85 (§35) `scan_prompts_folder` prompts/ batch scanner + universal TDD/coverage default prompt clauses, T86 (§36) quoted/meta false-positive guard in `has_explicit_build_approval`, T87 (§37) `queue_entry_present` queue read-back verifier, T88 (§38) living USER_GUIDE.md/CHANGELOG.md maintenance clauses, T89 (§39) normalized queue-path removal matching + portable verify_cmd validation accommodation, T90 (§40) one-round concise discovery pacing + automatic privacy/anti-spam defaults (BASE §22) + proportional stack & rigor (BASE §23) prompt clauses, T91 (§41) user-intent end-to-end outcome testing clauses (BASE §24), T92 (§42) deterministic Studio chat context compaction (`compact_studio_history`), T93 (§43) cross-project user preferences memory (`load/save/remember_user_preferences`, `extract_preference_statement`, bounded `[User Preferences]` block), T95 (§45) archive-aware prior-id scan (`_manifest_prior_ids` tasks ∪ tasks_archive) + batch-prompts archived max-id scan (`_max_ticket_number`) | `config`; stdlib `ast`, `json`, `os`, `re`, `subprocess`, `pathlib` | Its own network/LLM calls (chat + collect are injected seams); writing outside the compile target; skipping any stage validation |
| `write_guard.py` | Runtime overwrite-protection safety lock (§15.1): dual runtime verification gate (live pytest of the overwrite suites + the guard-coverage meta-test), tamper-evident SHA-256 attestation cache, and hard refusal (`WriteGuardError`) before any disk copy/backup/merge/overwrite; plus the T51 read-sandbox validator (`safe_workspace_read_path` / `is_sensitive_read_name`) that refuses traversal, symlink escape, `.git`/`.venv` internals, and secret-named files for Studio chat reads (policy-only, joins no attestation path); plus the T67 static security-baseline audit (`audit_security_baseline`: shell=True / eval / exec / pickle.loads / wildcard binds in generated .py files, §14.19), T76 (§26) static anti-malware red-line audit (`audit_malicious_patterns`: keystroke-capture + exfil combos, registry/cron/LaunchAgents/Startup persistence droppers), T77 (§27) one-button pre-release audit engine (`run_pre_release_audit`: 7-category static scan + Expand-Scope fix prompt) | stdlib `ast`, `hashlib`, `re`, `shutil`, `subprocess`, `sys`, `pathlib` | Importing any runtime module; touching disk before the gate passes; caching a verified result across tree-state changes |
| `visual_qa.py` | Native local-VLM GUI pilot (§15.2): stdlib CDP WebSocket client + native OS screenshot/input drivers, OpenAI-compatible vision evaluation with text-only fallback, live `.harness_visual_qa.json` state, and the `CLINE_PROMPT`-formatted UX/UI remediation prompt | `config`; stdlib `base64`, `json`, `socket`, `struct`, `shutil`, `tempfile`, `urllib.request`, `subprocess`, `pathlib` | Third-party browser libraries (Playwright/Selenium); any network beyond localhost model endpoints |

Dependency order: `queue_runner` → `harness` → {`server_ctl`, `boa`, `repo_map`} → `config`; `dashboard` → {`config`, `server_ctl`, harness chat client + §18 doctor seam, `architect_compiler`, `write_guard`, `visual_qa`}; `architect_compiler` → {`config`, `write_guard`}; `write_guard` and `visual_qa` depend only on the stdlib (`visual_qa` may read `config`). Tests may import any module.

**Intentional seam duplication.** The per-module subprocess runners (`harness.run_cmd`, `dashboard._merge_default_run_cmd`, `architect_compiler.default_run_cmd`) and the per-module atomic-write helpers (`harness.atomic_write`, `architect_compiler.atomic_write_text`, `dashboard.write_merge_state`) are deliberate separation of concerns, not duplication to consolidate: each is an injectable test seam with module-specific timeout/kill semantics, and merging them would violate the purity boundaries above (`boa` is IO-free; `config` performs no subprocesses). The T61 audit classifies these as intentional seam separation; the consolidations it does mandate are intra-module only - the thirteen lazy `import architect_compiler as _ac` sites in `dashboard.py` fold into the single top-level `_architect_compiler_module` binding, and the T59/T60 context-block derivation shared by the three `architect_compiler.py` stage builders moves into `_compile_context_blocks`.

**Runtime/dev boundary:** `pytest` appears only inside `tests/`, `verify_cmd` strings, and documentation — never in the runtime import graph of the ten modules above.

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
  "escalation": { "temperatures": [0.7, 0.95], "tries_per_temp": 3 },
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
  "stage1_max_tokens": 32768,
  "clipping": {
    "pytest_head": 1300,
    "pytest_tail": 1800,
    "result_head": 1000,
    "result_tail": 2000,
    "doc_head": 9000
  },
  "context": {
    "default_docs": ["ARCHITECTURE.md", "docs/API_SPECS.md", "LESSONS.md"],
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
    "regression_cmd": null,
    "full_suite_interval": 5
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
- `verify.full_suite_interval` (default `5`; `0` or a missing key disables) schedules periodic baseline-diff full-suite checkpoints inside `run_overnight_pass` (§3.5.3 sibling, T67): a pristine baseline is captured at pass start, the `normalize_verify_cmd`-normalized full suite (`.venv/bin/python -m pytest -q`) re-runs every N **completed** tickets and once at end of pass when tickets landed since the last checkpoint; pre-existing reds (pending tickets' red-first suites) are baselined out and regressions are recorded as `[checkpoint]` run-summary lines - never blocking or rolling back committed tickets.
- `verify.zero_skip_patterns` are regex strings; any match in a scoped verify run fails the attempt (§6.4).
- `clipping.*` sizes feed `boa.clip` (§3.4); defaults reproduce the seed's `out[:1300] + ... + out[-1800:]` behavior.
- `schedule.cutoff` is 24-hour `"HH:MM"`; the loop halts at/after it.
- Every path-like value is expanded with `os.path.expanduser` at load time; runtime source must contain no user paths (§6.2).
- Configuration resolution order: explicit `--config` / `config_path` argument -> `<target_repo>/harness_config.json` -> `<beard-harness_root>/harness_config.json` fallback so target workspaces do not require a local config copy.
- `config.validate_manifest(manifest, allow_subticket_suffix=False)` enforces the §6/§7 ticket rules; with `allow_subticket_suffix=True` ticket ids may carry one lowercase suffix (`^T\d+[a-z]?$`) for runtime re-scoped sub-tickets (§3.3) - the repo's committed manifest never uses suffixes (T12 scans `^T\d+$`).
- Runtime changes during a run go through the `.harness_runtime.json` overlay (§10.1), never by editing `harness_config.json`; the overlay is partial and read-modify-write, with `current` reserved for the harness.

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
   - Build the prompt: target blobs for `scope_files` only, `spec_refs` docs, `context.default_docs` (including the persistent `LESSONS.md` memory, §3.6, silently skipped when absent), `extra_context_globs`, the repo-map blob when enabled (§3.5.1), and the rolling failure summary.
   - `thermal_guard()` (§6.7) before every LLM call.
   - Apply `<file path=...>` blocks (`apply_file_blocks`: think-block strip, scope allowlist, traversal guard, single-file fenced fallback), then the `syntax_gate` pre-gate (§3.5.2) on every written file.
   - Scoped verify → `AttemptRecord`. Pass ⇒ path-scoped commit (`git add -- <scope_files>`; when the ticket ran under an overnight pass the done-status + result summary are flushed into `tasks.json` and staged in the SAME commit - the per-ticket checkpoint, §14.18), `note_ticket_completed()`, return `(True, detail, attempts)`.
   - Fail ⇒ append the assistant reply + clipped failure feedback to the conversation; record the fingerprint (§3.5.4).
3. **Escalation boundary** (each temp boundary, and final failure with `best_passed > 0`): `summarize_temp_failures` via `planner_and_triage` (temperature = role temperature from cfg) producing a 3-bullet structural root-cause diagnosis plus **3 distinct high-level alternate strategies**, printed live to stdout/log with a `[reflect]` prefix and injected into the fresh context — never per-test micromanagement.
4. **`synthesize_best_boilerplate`:** select the top snapshot (`select_top`: most passed, tie-break latest) and a complementary draft (`select_complement`: highest passing among drafts that pass tests the top draft missed). When two distinct complementary drafts exist, prompt `planner_and_triage` to merge their passing logic into one valid, syntax-checked starting boilerplate; validate with `syntax_gate`, fall back to restoring the top snapshot when the merge fails to parse, and preserve worktree state either way. The merged boilerplate is path-scoped committed (`boa(synthesis): <ticket-id> merged draft`) so it survives the per-temp worktree reset (step 2) and becomes the on-disk starting point for the next attempt and for any re-scoped sub-tickets (3.3).
5. Track the high-water mark `{temp, try, best_passed_count}` of the best attempt across the whole escalation (`best_passed_count` = max `passed_count` across attempts; feeds the 3.3 split eligibility) and include it in the ticket result detail; persist it on the ticket dict.
6. Cutoff check (`schedule.cutoff`) between attempts and temps; halting mid-escalation returns `(False, cutoff detail, attempts)`.
7. **Final failure (escalation exhausted, with attempts):** after the worktree reset, `_extract_lesson` asks `planner_and_triage` for exactly one durable lesson from the clipped failure tail and appends it to `LESSONS.md` (§3.6); extraction failures are swallowed and never change the return contract. Cutoff early returns skip this step.

Return contract (frozen in T5): `execute_ticket(cfg, wt_dir, ticket) -> (ok: bool, detail: str, attempts: list[AttemptRecord])`.

### 3.3 Requeue, hints, stuck-ticket re-scoping & morning report

- After a pass with blocked tickets and `pass_num < schedule.max_ticket_passes`: `requeue_blocked_with_hints` asks `planner_and_triage` for a concise root-cause hint per blocked ticket (error tail clipped via `boa.clip`), appends `[hint]` to the ticket notes, resets blocked → pending, and revives `skipped_dep` tickets; the per-ticket planner verdict is strict JSON choosing either the hint or a split (below). When `best_passed > 0`, §3.2.4 synthesis runs before the requeue so the next pass starts from merged boilerplate.
- **Automatic stuck-ticket re-scoping (split branch):** when a ticket remains blocked after Pass 1 and is split-eligible - its best attempt shows partial progress (`passed_count > 0`) or it is high-complexity (`len(scope_files) > 2` or `len(notes) > 800`) - `requeue_blocked_with_hints` lets `planner_and_triage` either inject the 4-bullet `[Root-Cause Hint]` (default) or **split** the blocked ticket into two smaller, dependency-ordered sub-tickets (e.g., `T7a` -> `T7b`). Sub-ticket ids are `<parent-id>a` / `<parent-id>b` matching `^T\d+[a-z]$`, both share the parent's `scope_files`, `T7b` gets `depends_on: ["T7a"]`, `T7a` inherits the parent's `depends_on`, each is scoped to roughly half the assertions, and both start from the synthesized Best-of-Attempts boilerplate on disk (§3.2.4, committed) so the implementer solves half the assertions at a time. The blocked parent entry is replaced by the two sub-tickets; the re-scoped worktree manifest is revalidated via `config.validate_manifest(..., allow_subticket_suffix=True)` before `atomic_write`. A malformed planner verdict falls back to hint-only.
- `MORNING_REPORT.md` (atomic write): date header, worktree/branch line, completed/blocked/skipped counts, per-ticket LOCAL vs SYSTEMIC triage by `planner_and_triage` (strict JSON verdicts; on call failure, fallback verdicts mark every blocked ticket LOCAL), and for SYSTEMIC items a high-context read-only audit by `deep_audit` over a stdlib-built repo bundle (repo-map + key docs, clipped). Ends with the ready-to-merge squash command for the actual worktree branch. `stop_active_server()` always runs in `finally`.
- **Persistent lessons from blocked tickets:** `run_morning_triage` additionally extracts 1–2 durable lessons (§3.6) for blocked tickets whose `result`/`notes`/`title` mention `LOCAL` or `SYSTEMIC` (case-insensitive); with no such candidates it makes no planner call.

### 3.4 Log clipping

`boa.clip(text, head, tail)` returns `text[:head] + "\n... [middle truncated] ...\n" + text[-tail:]` (exact separator; when `len(text) <= head + tail` the text is returned unchanged). Head preserves the top failure tracebacks, tail preserves the final summary; sizes come from `clipping.pytest_head` / `clipping.pytest_tail` (defaults 1300/1800, matching the seed's behavior).

**v3.1 (§11.1):** `boa.clip_pytest_output(out, head=1300, tail=1800)` wraps `clip` for pytest output: when the middle is truncated, every `FAILED ...` / `ERROR ...` summary line from the FULL output is appended under a dedicated `--- All Failing Tests ---` block, so multi-failure runs never lose failing test names to middle truncation.

### 3.5 Stdlib reliability primitives

Four primitives, all pure-stdlib, added to break the three failure modes observed in the seed's overnight runs: silent loops on unchanged failures, syntax-broken code burning full pytest cycles, and context-free prompting. The primitives themselves land in T3 (`boa.py`) and T4 (`repo_map.py`); all wiring lands in **T7**.

#### 3.5.1 AST repo map (`repo_map.py`)

`build_repo_map(root, include_globs, exclude_dirs, max_chars) -> str`: deterministic sorted `pathlib` walk; per `.py` file, `ast.parse` and render the top-level contract surface - module path header, every top-level class (bases via `ast.unparse` of the base nodes), every function/method with its full signature (args and annotations rendered via `ast.unparse`) plus the first line of its docstring, and module-level annotated assignments (type signatures) - so tickets see exact cross-file contracts in minimal tokens; skip unparseable files silently (the map never raises on broken source); clip to `max_chars` with the §3.4 separator semantics. Injected as a `<doc path="repo-map">` blob into every ticket prompt when `context.repo_map.enabled`. **Wiring (T7).**

#### 3.5.2 `syntax_gate` (`boa.py`)

`boa.syntax_gate(source) -> (ok: bool, error: str)`: fast `ast.parse` pre-gate. Run on every written scope file immediately after `apply_file_blocks`, **before** pytest. A syntax failure records the attempt as failed with the `SyntaxError` detail and skips the pytest run entirely — `ast.parse` rejects truncated or invalid syntax in well under 1 ms, so neither a model round-trip nor a full test cycle is wasted on code that cannot parse. **Wiring (T7).**

#### 3.5.3 Baseline-diff full-suite regression gate

`verify.regression_cmd` (default `null` ⇒ disabled). When set, the harness runs it once in the pristine worktree at ticket start and captures the **baseline failure keys** (test node ids from FAILED/ERROR lines). After each attempt it recomputes the keys; `regressions = current − baseline` non-empty ⇒ the commit is blocked even when the scoped verify passed, and the detail lists the regressed tests. Only previously-green tests can block — pre-committed red or expansion suites never do. **Wiring (T7).**

**Periodic pass-level sibling (T67, §14.19).** `verify.full_suite_interval` (default `5`; `0`/missing key disables) adds checkpoint full-suite runs inside `run_overnight_pass`: a pristine baseline of failure keys is captured at pass start; every N **completed** tickets - and once at end of pass when tickets landed since the last checkpoint - the `normalize_verify_cmd`-normalized full suite re-runs and `regressions = current − baseline` is **recorded** as a `[checkpoint]` summary line. It never blocks a commit and never rolls back: pre-existing reds from pending tickets' red-first suites are baselined out, and individual tickets keep running only their fast scoped `verify_cmd` (zero full-suite overhead per ticket).

#### 3.5.4 `failure_fingerprint` (`boa.py`)

`boa.failure_fingerprint(out) -> str`: `hashlib.sha256` over the **sorted, timing-stripped** `FAILED`/`ERROR` lines (tokens like ` in 1.23s` and bare durations removed) — stable across runs of the same failure. Recorded on every `AttemptRecord`; when the same fingerprint appears on consecutive attempts at the same temp, the remaining tries at that temp are broken early and escalation moves to the next temp - breaking out immediately to temperature escalation and (§3.2.3-4) the Best-of-Attempts reflection/synthesis instead of repeating a stuck loop. This breaks stuck loops instead of burning `tries_per_temp` on identical output. **Wiring (T7).**

### 3.6 Persistent project memory: `LESSONS.md`

An append-only, worktree-local memory of durable rules learned from failures, written only by the harness (never by models directly) and re-injected into later prompts so the same mistake is not repeated.

- **Format & write rules.** One entry per line, `- [<ticket-id>] <lesson>`, in the worktree root. `append_lesson(wt_dir, ticket_id, lesson_text, max_lines=80) -> bool` normalizes input to a single line of at most 160 characters (whitespace collapsed, leading bullets/numbering/markdown headers stripped), no-ops on empty or exact-duplicate entries, keeps only the most recent `max_lines` entries, and writes atomically via `atomic_write` (§6.6). Pure stdlib; no external dependencies.
- **Extraction sources.** (1) On final failure of `execute_ticket` (§3.2 step 7), `_extract_lesson` asks `planner_and_triage` for exactly one lesson from the clipped failure tail (`clipping.result_tail`), strips `<think>` blocks, and appends it; all errors are swallowed. (2) `run_morning_triage` (§3.3) extracts 1–2 lessons per blocked `LOCAL`/`SYSTEMIC` ticket, one per line, at most 160 characters each. Both prompts request durable, future-applicable rules — not per-test micromanagement.
- **Injection.** Ticket prompts read `LESSONS.md` automatically because it is in `context.default_docs` (§2); a missing file is silently skipped. The architect compiler loads it via `load_existing_context()` (`ctx["lessons_md"]`) and `_existing_context_block()` renders it as a `<lessons>` block clipped with `boa.clip(..., 9000, 0)` in the Stage 1–3 prompt builders, so incremental compiles also see prior lessons.

## 4. 4-Stage VRAM-Batched Expansion

> **Superseded by §16 (v3.6, ticket T39):** the expansion loop is now an
> explicit **5-stage lifecycle** (Plan → Review → Act → Test →
> Review-Tests) implemented by `harness.run_expansion_round`. The single
> planner residency window and VRAM swap rules below still bind the new
> Plan/Review stages; this section is retained as the historical contract.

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
| `/` | GET | The dashboard page: **Monitor** tab (ticket board with pass high-water marks & expandable failure/hint logs, live `git log` feed, active config view, GPU telemetry, rendered report) + **Architect Studio** tab (§8.1) |
| `/api/state` | GET | JSON: active `harness_config.json` view, state file contents, tasks board (per-ticket status + high-water marks + notes/result) |
| `/api/commits?n=N` | GET | JSON: last N commits from `git log` (default N=20, bounds-checked) |
| `/api/report` | GET | Rendered `MORNING_REPORT.md`; 404 JSON when absent |
| `/api/architect/chat` | POST | Studio brainstorming turn (§8.1): forwards `messages` + the embedded Systems Architect system prompt to the `planner_and_triage` endpoint; 200 `{"reply": str}`, 400 bad body, 502 model failure |
| `/api/architect/compile` | POST | Runs the 3-stage offline compiler (§8.2) over the transcript into the target workspace; 200 `{"ok", "errors", "written"}` |
| `/api/architect/queue` | POST | Appends the compiled workspace to `projects_queue.json` (§8.1); 200 `{"queued", "projects", "duplicate"}` |
| `/api/architect/detect-self` | POST | v3.3 (§13.3/§13.5): `{"target_path": str}` probes whether the target folder is beard-harness itself; 200 `{"self_target": bool}`, 400 bad shape, 502 seam failure |
| `/api/architect/custom-architecture` | POST | v3.3 (§13.4): `{"target_path": str, "action"?: "read"\|"write", "content"?: str}` reads or atomically writes the per-project `CUSTOM_ARCHITECTURE.md` inside the user-chosen folder; 200 seam dict, 400 bad shape, 502 seam failure |
| `/api/runtime` | GET / POST | Read/write the `.harness_runtime.json` overlay (§10.1, §10.5): POST validates and atomically merges dashboard-owned keys; 400 bad shape |
| `/api/logs` | GET | Bounded tail of a named log file (§10.4): `?name=<file>&lines=<n>`; 400 unsafe name, 404 absent |
| `/api/roles` | GET | v3.1 (§11.4): role catalog for the Studio Model Role Selector dropdowns - `{"roles": [{role, model, temperature}...], "single_model_mode", "single_model"}` |
| `/api/schedule` | POST | v3.1 (§11.4): `{"cutoff": "HH:MM"}` or `{"no_cutoff": true}` validates + atomically merges the cutoff into `.harness_runtime.json`; 400 bad shape, 200 `{"ok", "runtime"}` |
| `/api/queue/reorder` | POST | v3.1 (§11.4): `{"order": [names], "run_now"?: bool}` rewrites `projects_queue.json` in the given order with priorities reassigned 1..N (1 = Highest ... 10 = Lowest); 400 unknown/missing names, 200 `{"ok", "projects", "order"}`; `run_now` spawns the `spawn_queue_runner` seam |
| `/api/queue/remove` | POST | T81 (§31): `{"path": str}` removes one queued project from `projects_queue.json` via the `remove_queue_entry` seam (atomic rewrite); 400 bad shape, 200 `{"ok", "removed", "projects"}`; GET 405 |
| `/api/shutdown` | POST | T81 (§31): `{"confirm": true}` writes runtime-overlay `stop_requested`, unloads the resident model server (`server_ctl.stop_active_server`) and schedules a clean server shutdown; 400 without confirm, 200 `{"ok", "stopping"}`; GET 405 |
| `/api/merge` | POST | v3.2 (§12.4): merges a finished `agent/*` build branch into a queued project with an automatic backup; 400 bad shape, 200 seam dict, 502 seam failure |
| `/api/merge/rollback` | POST | v3.2 (§12.4): undoes the most recent merge via `git reset --hard` to the recorded pre-merge head; 200 seam dict, 502 seam failure |
| `/api/server/restart` | POST | T62 (HARNESS_ARCHITECTURE.md §22): in-place restart of the dashboard process after a self-upgrade - `200 {"ok": true, "restarting": true}` arms a 0.25 s daemon `os.execv` timer (the JSON response flushes first) and is refused with `403 {"ok": false, "restarting": false}` unless the server root is the harness repo itself; the module-level `_restart_server_fn` seam replaces the timer in tests |
| `/api/architect/format-prompt` | POST | T70 (§20): `{"request": str, "target_path"?: str}` renders the strict Two-Step TDD prompt (`architect_compiler.build_strict_tdd_prompt` over the target's rule layers); 200 `{"ok": true, "prompt": str}`, 400 missing/invalid request, 423 on `WriteGuardError`, 502 on seam failure |
| `/api/architect/handoff` | POST | T70 (§20): `{"project_path": str, "branch"?: str, "worktree_path"?: str, "test_cmd"?: str}` runs the seamless blueprint handoff (`handoff_compiled_blueprint`: sanitize + bypass merge + worktree remove + queue + spawn); 200 seam dict, 400 missing/invalid project_path, 423 on `WriteGuardError`, 502 on seam failure |
| anything else | any | 404 JSON; unsupported methods on API routes (e.g. GET on `/api/architect/*`, POST on `/api/state`) ⇒ 405 JSON |

- GPU telemetry: `nvidia-smi` temp/VRAM via `subprocess`, rendered as "unavailable" when the command is missing or fails (timeout-bounded, injectable).
- Markdown rendering: minimal stdlib renderer (headings, bullets, code fences, bold, inline code) — no third-party markdown library, no external JS frameworks or CDNs.
- Read-only with respect to the harness: the dashboard never mutates the repo, state, or servers. The only writes are the §8.1 Studio endpoints' explicit targets — the user-chosen compile workspace and `projects_queue.json` — plus the §10.1 runtime overlay, and the §12.4 merge endpoints' explicit queued-project targets (protected by an automatic backup + rollback). The §13.4 per-project rules endpoint may write exactly one file — `CUSTOM_ARCHITECTURE.md` — inside the user-chosen compile target. The single deliberate exception is the T62 `POST /api/server/restart` endpoint: it never touches the repo or state — it replaces the dashboard process itself in-place, and only when serving the harness repo root (HARNESS_ARCHITECTURE.md §22).
- Monitor v3 (§10.4): non-finalized tickets by default with a "Show Completed (N)" toggle, weighted progress bar, drag-and-drop reorder with ↑/↓ fallback, live status banner, and a render guard pausing DOM writes while dragging or typing.
- Test seams (§8.1): `create_server(host, port, cfg=None)` returns the `ThreadingHTTPServer` (port 0 allowed) so tests serve on 127.0.0.1 without binding the default port; the Studio handler defaults `architect_chat_send` / `architect_compile` / `architect_enqueue` / `spawn_queue_runner` are module-level and monkeypatchable.
- Header action (T62, §22): the `#reload-studio-btn` button posts `/api/server/restart`, shows "Reloading Studio..." in the status banner, polls `/api/state` every 300 ms (capped at 100 tries) and calls `window.location.reload()` once the restarted server answers; the label is localized via the `reload_studio` key in all three catalog languages.

## 6. Strict Invariants

1. **Zero external Python dependencies at runtime.** The ten runtime modules (`config.py`, `boa.py`, `repo_map.py`, `server_ctl.py`, `harness.py`, `queue_runner.py`, `dashboard.py`, `architect_compiler.py`, `write_guard.py`, `visual_qa.py`) import only the Python standard library; `git` and `pytest` are the only external tools, and pytest is dev/test-only. No LangChain, AutoGen, CrewAI, Flask, FastAPI, or any other third-party package may appear in a runtime import graph. Enforced by an AST scan in `tests/test_invariants.py` (T12).
2. **Zero hardcoded machine facts.** No user paths, home directories, hostnames, ports, URLs, model names, or absolute paths in runtime source; every machine fact comes from `harness_config.json` and is expanded via `os.path.expanduser`. Enforced by regex/AST scans in `tests/test_invariants.py` (T12).
3. **Scoped isolation.** All ticket work happens in a dedicated `git worktree`; commits stage only the ticket's `scope_files` (path-scoped `git add --`); `apply_file_blocks` rejects any path escaping the worktree; worktrees are never shared across roles or projects. The same isolation covers Studio compiles (§10.2, §11.4): `dashboard.architect_compile` always routes through `compile_project_continuation` / `prepare_target` — never a direct `compile_project` call — so compiling against an existing directory (Git repo or plain directory) always isolates in an `agent/compile-*` worktree and never modifies files in the original checkout; new artifacts reach it only via the reviewed branch merge. Enforced by `tests/test_invariants.py`.
4. **Zero-skip verification.** Every ticket's scoped verify runs `.venv/bin/python -m pytest <paths> -q` in the worktree venv; a non-zero skipped count (any `verify.zero_skip_patterns` match) fails the attempt. The zero-skip rule applies to the ticket's scoped run only — never to the full suite.
5. **Test hygiene.** Tests never call `time.sleep(` (use `threading.Barrier`/`Event` for concurrency), never touch the network (loopback `127.0.0.1` servers/clients for the dashboard are allowed) or a real GPU, and use `tmp_path`/monkeypatch injection seams; every test file must import its target module cleanly so pytest is red until the ticket lands.
6. **Atomic, resumable state.** `tasks.json`, the state file, and `MORNING_REPORT.md` are written via `atomic_write` (tmp + `os.replace`); recorded phase/worktree/branch let a crashed run be resumed or cleaned.
7. **Single-residency VRAM batching & thermal safety.** At most one model server is resident at a time; every expansion round's planner stages complete within one residency before the implementer server starts; `thermal_guard` (config soft/hard limits + cooldowns) runs before every LLM call. T64 (§14.17) extends the same guard to every Studio chat and compile LLM call: `dashboard._planner_chat_completion` and `compile_project`'s `_chat` wrapper run `thermal_guard` before each call (injectable seams keep unit tests strictly zero-sleep).
8. **Runtime overlay discipline (§10.1).** Live control changes go only through the partial `.harness_runtime.json` overlay (dashboard-owned keys vs. harness-owned `current`); `harness_config.json` is never written during a run.

## 7. Testing Strategy

- Every ticket ships pytest tests under `tests/`; the ticket's scoped gate **is** its `verify_cmd` (`.venv/bin/python -m pytest … -q`, zero skips).
- `tests/test_harness.py` is created in T5 and **append-only** in T6–T9: later tickets add tests but never rewrite or delete existing ones. Because each scoped gate re-runs the whole file, the shared harness suite doubles as a built-in regression gate for every wiring ticket.
- T3/T4 (`boa.py`, `repo_map.py`), T10/T11 (`queue_runner.py`, `dashboard.py`), T13 (`architect_compiler.py`) and T15 (release polish) are parallel-safe (T13/T15 hang off T1); the strictly serial core chain is T5 → T6 → T7 → T8, and T14 (Architect Studio endpoints) follows T11+T13. The original fifteen-ticket plan long ago outgrew itself - as of T61 `tasks.json` is the source of truth for what shipped (61 tickets) - and every ticket's scoped `verify_cmd` is its gate, with the full suite (`.venv/bin/python -m pytest -q`) remaining the closing regression gate T12 introduced.
- T12 adds `tests/test_invariants.py` (repo-wide §6 scans with generalized ticket-id checks: `^T\d+$`, unique, acyclic deps, `verify_cmd` prefix) and runs the **full suite** (`.venv/bin/python -m pytest -q`) as the closing gate.
- End-to-end workflow suites: `tests/test_architect_compiler.py` (T13), `tests/test_dashboard_architect.py` (T14 — committed red up-front, stays red until T11+T14 land per §6.5) and `tests/test_release.py` (T15). The compiler suite is hermetic: fake `chat`/`run_cmd` seams plus one trivial `echo` subprocess check.
- `pytest.ini` (`testpaths = tests`) keeps `examples/` and scratch dirs out of collection; pre-committed red/expansion suites never block a ticket (§3.5.3 blocks only on regressions vs baseline).

## 8. Architect Studio & Offline Compiler

The end-to-end workflow: brainstorm an idea in the Studio → compile it into a verified project workspace → enqueue it → the overnight harness executes it TDD-first (§3) → morning triage reports (§3.3). Every step stays 100% offline (localhost model endpoints only) and stdlib-only.

### 8.1 Studio tab & endpoints (`dashboard.py`, ticket T14)

The single page (§5) carries two tabs: **Monitor** (the live execution view) and **Architect Studio** — a chat pane (message list + composer), a compile panel (target workspace path + Compile button + artifact/validation output), and a queue panel (name/path/priority + Enqueue button). Vanilla JS only; no CDNs or external frameworks.

| Endpoint | Request body | Response |
|---|---|---|
| `POST /api/architect/chat` | `{"messages": [{"role", "content"}], "role"?: str, "target_path"?: str}` | `200 {"reply": str}`; `400` malformed body; `502 {"error"}` on model/transport failure (T47: an empty, missing, or non-directory `target_path` still answers 200; T51: with a directory target the reply may take up to 3 extra server-internal inspection rounds, the response shape is unchanged) |
| `POST /api/architect/compile` | `{"transcript": [...] or str, "target_path": str, "approved_plan"?: bool}` | `200 {"ok": bool, "errors": [str], "written": [str]}` (`ok=false` is a valid 200 result); `approved_plan: true` distills the transcript first (§14.5); `400` missing fields |
| `POST /api/architect/approve-plan` | `{"target_path": str, "transcript": str or [...]}` | `200 {ok: true, artifact_written: bool, plan_chars: int}` - server-side approval record (distilled `.harness_approved_plan.md` handoff, §14.10); `400` bad shape; `502` on seam failure; `405` on GET (T56) |
| `POST /api/architect/queue` | `{"name": str, "path": str, "priority"?: int, "allow_expansion"?: bool, "run_now"?: bool}` | `200 {"queued": true, "projects": int, "duplicate": bool}`; `400` missing name/path |
| `POST /api/architect/detect-self` | `{"target_path": str}` | `200 {"self_target": bool}`; `400` bad shape; `405` on GET (§13.5) |
| `POST /api/architect/custom-architecture` | `{"target_path": str, "action"?: "read"\|"write", "content"?: str}` | read: `200 {"ok", "exists", "content", "seed"}`; write: `200 {"ok", "written"}`; `400` bad shape; `405` on GET (§13.4) |
| `POST /api/architect/publish-blueprints` | `{"target_path": str}` | `200 {ok, committed, files, message?, reason?}` - the local-commit result (an `ok=false` no-op reason is a valid 200, as above); `400` missing/invalid `target_path`; `423 {ok: false, write_guard_blocked: true}` when the pre-stage hygiene scan finds violations; `502` on general failure (T52, §14.7) |
| `GET /api/architect/vision` | `?target_path=...` (query) | `200 {ok, exists, content, target_path}` - the target's VISION.md; `400` missing/invalid `target_path`; `502` on general failure (T53, §14.8) |
| `POST /api/architect/vision` | `{"target_path": str, "content": str}` | `200 {ok, written, target_path}` - guarded atomic write of VISION.md; `400` bad shape/target; `423 {ok: false, write_guard_blocked: true}` on guard refusal; `502` on general failure (T53, §14.8) |
| `POST /api/architect/format-prompt` | `{"request": str, "target_path"?: str}` | `200 {ok: true, prompt: str}` - the strict Two-Step TDD prompt (RED suite design / GREEN plan / gates) from `build_strict_tdd_prompt`; `400` missing/invalid request; `423 {ok: false, write_guard_blocked: true}` on guard refusal; `502` on seam failure; `405` on GET (T70, §20) |
| `POST /api/architect/handoff` | `{"project_path": str, "branch"?: str, "worktree_path"?: str, "test_cmd"?: str}` | `200` merge dict (`gate: "bypassed"`, `sanitized`, `worktree_removed`, `queued`, `handoff: true`) - sanitize the blueprint artifacts on the agent branch, merge with the opt-in red-test bypass, remove the compile worktree, queue + spawn the runner; `400` missing/invalid project_path; `423` on guard refusal; `502` on seam failure; `405` on GET (T70, §20) |

- **Chat wiring** (default `architect_chat_send`): prepend `architect_compiler.ARCHITECT_SYSTEM_PROMPT` as the system message, call `server_ctl.ensure_server(cfg, "planner_and_triage")` (no-op when the role/backend is unmanaged or `single_model_mode`), resolve the endpoint via `config.resolve_endpoint`, and send with the harness chat client at the role temperature. **Context-aware chat (T47, §14.4):** an optional `target_path` is expanded (`os.path.expanduser`, mirrors §14.1) and, when it points at an existing directory, `architect_compiler.studio_context_block` appends a bounded `<workspace_context>` block (existing ARCHITECTURE.md clipped 3950, tasks-status summary, AST repo map clipped 3000, LESSONS.md clipped 2000, plus the active `_rules_block` layers) to the system prompt; `sendChat()` sends the `#compile-target` value and the seam call stays signature-checked (§11.4). **Living vision (T53, §14.8):** for an existing directory the block additionally leads with the verbatim `<missing_vision>` onboarding cue (VISION.md absent) or the `<project_vision>` north-star (clipped 3000) + the `<vision_update>` protocol; `<vision_update>` blocks in replies are saved atomically to the target's VISION.md and stripped from the returned reply. **Model-context scaling (T54, §14.9):** the block budget is computed from the planner role's optional `context_window` config (`compute_studio_context_budget` - 9000 baseline, 24000 @ 65536, 48000 @ >=131072), scaling every inner section clip proportionally above the baseline; without the key the block stays byte-identical. **File-inspection loop (T51, §14.6):** when `target_path` resolves to an existing directory, `architect_compiler.file_tools_prompt_block` additionally joins a bounded `<file_inspection_tools>` protocol block and `architect_chat_send` runs up to `MAX_CHAT_READ_ROUNDS = 3` grounded inspection rounds - each `<read_request>` is executed read-only by `read_workspace_slice` / `search_workspace_text` (sandboxed by `write_guard.safe_workspace_read_path`, clipped via `boa.clip`) and fed back as a `<workspace_read_result>` user turn; `<read_request>` blocks are always stripped from the returned reply, and `target_path=None` keeps the byte-identical frozen system message and the single seam call.
- **Studio guide sidekick (T70, §20):** with no explicit role selected, `architect_chat_send` consults `studio_guide_endpoint(cfg)` - `config.resolve_studio_guide` in auto mode with a discovered/configured small model - and routes the turn (system prompt included) through `_guide_chat_completion` at the guide's loopback endpoint and low temperature when one resolves; manual mode, garbage input or an unresolved guide keep the frozen `planner_and_triage` path byte-identical.
- **Compile wiring** (default `architect_compile`): `architect_compiler.compile_project` with the planner chat as the stage seam and the default `run_cmd`.
- **Plan/Act handoff (T50, §14.5):** the Studio carries a `#studio-mode-toggle` (default **Plan Mode**): brainstorming stays read-only and Build Project Files is gated behind explicit plan approval; consensus (or `#generate-plan-btn`) renders the `#studio-plan-card` (goal, planned files, planned red-first test suites, pre-flight badges, Revise/Approve buttons); **Approve** snapshots the turns, switches to Act Mode, clears the buffer via `chatHistory.length = 0`, and the next compile posts the snapshot with `approved_plan: true` - the handler distills via `distill_approved_plan` and best-effort writes the git-ignored `.harness_approved_plan.md` handoff artifact before the unchanged continuation routing.
- **Queue wiring** (default `architect_enqueue`): `architect_compiler.append_queue_entry` against `projects_queue.json`, deduped by exact path; `run_now: true` additionally spawns `queue_runner.py` detached via the module-level `spawn_queue_runner` seam.
- **Publish wiring** (T52, §14.7, default `architect_publish_blueprints`): the Studio's Publish Blueprints button force-stages the target's existing blueprints (`git add -f`) and commits them locally on the active branch - never pushes; the pre-stage `write_guard.check_repo_hygiene` scan maps any finding to `423 write_guard_blocked` before a single git call runs.
- The four handler defaults are module-level functions so tests monkeypatch them; the default chat wiring imports `chat_completion`, `ensure_server`, `resolve_endpoint` into the dashboard namespace for the same reason.

### 8.2 `architect_compiler.py` — the 3-stage offline compiler (ticket T13)

Pure stdlib (`ast`, `json`, `os`, `re`, `subprocess`, `pathlib`, plus `config`). The module never calls the network itself: the LLM step and the collect-only subprocess are injected seams — `chat(prompt) -> str` and `run_cmd(cmd, cwd, timeout) -> (rc, out)` (default runner: `subprocess.run` with `capture_output`). Prompt builders are deterministic pure functions of their inputs and teach any local model (Qwen4, Glimmer, Llama, Mistral, ...) the exact output contracts:

1. **Stage 1 — `ARCHITECTURE.md`.** `build_architecture_prompt(transcript)`; the model must return the entire document inside a single fenced `markdown` block. Extraction is nested-fence aware (T48): `extract_markdown_document(raw) -> (document, truncated)` scans line-based from the first ` ```markdown `/` ```md ` opener line to the LAST bare ` ``` ` line, because real architecture documents routinely contain INNER code fences (file trees, JSON examples) that a non-greedy regex would cut at — silently dropping every section after the first inner fence. An opener with no bare closer means the reply was cut off (`truncated=True`): Stage 1 then fails with plain-English guidance (smaller spec, or raise `stage1_max_tokens` / the server's `-n/--predict`) instead of passing truncated text to the validator. `validate_architecture_md` requires all six sections as level-2 headings (numeric prefixes like `## 1. Overview` or `## 2) ...` allowed) with non-empty bodies: **Overview; Directory Layout; Data & Schema Contracts; Module Boundaries & Exact Function Signatures; Error Handling & Invariants; Testability Rules**. In extend mode (existing `architecture_md` in context) the prompt mandates "at least these six" sections so legacy structures may remain alongside; continuation safety comes from the worktree + backup + merge flow (§11.4), and `dashboard._planner_chat_completion` forwards the top-level `stage1_max_tokens` (§2) through `harness.chat_completion`'s optional `max_tokens` parameter (T49): the key goes on the wire only when a value is set - omitted otherwise, keeping every other caller's payload byte-identical - and the signature check still tolerates chat seams that do not accept the keyword (§11.4).
2. **Stage 2 — `tasks.json`.** `build_tasks_prompt(architecture_md, transcript)`; the model must return a single fenced `json` block. `extract_fenced_json` + `validate_project_manifest` enforce: top-level `project_name` (non-empty str); every ticket carries `id` (`^T\d+$`, unique), non-empty `title`, `depends_on` referencing only earlier tickets (strict ordering ⇒ acyclic), non-empty `scope_files` that never overlap between two tickets, `spec_refs` list[str], non-empty `notes` (symbol contracts), and a zero-skip `verify_cmd`: starts with `.venv/bin/python -m pytest`, ends with `-q`, references at least one `tests/` path, and contains no selection filters (`-k`, `-m`, `--deselect`). Base rules delegate to `config.validate_manifest`.
3. **Stage 3 — `tests/test_*.py`.** `build_tests_prompt(architecture_md, manifest)`; the model emits one `<file path="tests/test_x.py">` block per module. `extract_file_blocks` rejects absolute/traversal paths (first block wins on duplicates); `validate_test_source` requires: `ast.parse` success, at least one `test_*` function, no `sleep()` calls (AST-level: `time.sleep` attribute or bare `sleep` name), no root-path string literals (`/home/`, `/Users/`, `/root/`, `~/`, drive letters — assembled from `os.sep` fragments in source so the compiler itself stays §6.2-clean), no raw secret-token literals (the error masks the token; synthetic construction like `"sk-" + "a" * 20` is required), and synthetic-fixture guidance in both path and secret errors (T46). Valid files are written into the target, then the collect check (`cfg.verify.sanity_collect_cmd` scoped to the generated files) runs in the target via the `run_cmd` seam; a non-zero rc reverts (deletes) the generated test files and fails the compile with the clipped output tail. T63 (§14.16) adds two complementary red-phase collection layers: `build_tests_prompt` pins the lazy-import rule (a module that is brand-new - not yet listed in `<repo_map>` - must be imported inside the `test_*()` functions rather than at module top level, so `--collect-only` collects cleanly before the implementation exists), and before the collect check runs `_brand_new_scope_stubs` creates temporary empty stub files for the brand-new non-`tests/` `.py` paths from the manifest's `scope_files` that are not on disk yet and do not escape the target, with a `try`/`finally` around the `run_cmd` call removing every stub (`missing_ok=True`) before the compile returns regardless of pass/fail. Real failures still fail: an import of a module NOT in `scope_files`, or a syntax error in a generated test, breaks collection / Stage-3 validation exactly as before. T64 (§14.17) adds three recovery layers to Stage 3: a one-shot format-repair retry when the reply carries no `<file>` blocks (the verbatim output-contract note, T56 §14.10 pattern); an existing-tests continuation fallback that preserves `verify_cmd`-referenced `tests/test_*.py` already on disk when they pass `--collect-only`; and a one-shot `validate_test_source` repair retry that returns the exact findings to the model for a `tmp_path`/concatenation rewrite.

`compile_project(cfg, transcript, target_dir, chat, run_cmd=None) -> (ok, manifest | None, errors, written)`: stages run 1→2→3 with early return on the first stage failure; errors are stage-prefixed; each artifact is written only after its own validation passes; stage-3 files are reverted on collect failure. For incremental compiles, `load_existing_context()` also loads `LESSONS.md` from the target (`ctx["lessons_md"]`), and `_existing_context_block()` renders it as a `<lessons>` block clipped with `boa.clip(..., 9000, 0)` in the Stage 1–3 prompt builders (§3.6). `append_queue_entry(queue_path, name, path, priority=1, allow_expansion=False) -> {"projects": [...], "duplicate": bool}` atomically read-modify-writes `{"projects": [...]}`; entries carry `tasks: "tasks.json"` so `config.load_queue` accepts them.

### 8.3 End-to-end offline flow

**v3.3 layered rules (§13.2).** Every Stage 1-3 prompt additionally carries the three-tier architecture rule layers: `BASE_ARCHITECTURE.md` (always), `HARNESS_ARCHITECTURE.md` (only when `detect_harness_self_target(target_dir)` — sentinel files `architect_compiler.py` / `boa.py` / `server_ctl.py`, or `project_name == "beard-harness"`), and the target's `CUSTOM_ARCHITECTURE.md` (resolved dest-then-source via `resolve_custom_architecture`, clipped with `boa.clip(..., 8000, 0)`), injected by `_rules_block(layers)` through the `layers=` keyword of all three `build_*_prompt` functions. `compile_project(..., custom_architecture=None)` auto-loads them; `custom_architecture=""` forces the custom layer off (the Studio checkbox). `compile_project_continuation(..., custom_rules=None)` maps `custom_rules=False` to the forced-off path while keeping the frozen five-positional-argument call shape intact.

Studio brainstorm → compile (validated `ARCHITECTURE.md` + `tasks.json` + `tests/` in the target workspace) → enqueue (`projects_queue.json`) → `queue_runner.py` (T10) picks the project up by priority → the harness executes its tickets TDD-first (§3) → morning triage + `MORNING_REPORT.md` (§3.3). No step ever leaves localhost.

## 9. Open-Source Release Hygiene (ticket T15)

- `LICENSE` — MIT, copyright trustybeard.
- `.gitignore` — the §0 bootstrap entries plus every runtime artifact the harness writes into a project root: `harness_config.json` + `projects_queue.json` (the real config/queue are never committed), `.harness_state.json`, `.harness_runtime.json`, `.harness_merge_state.json`, `.harness_analytics.json`, `.harness_expansion.json`, `.harness_visual_qa.json`, `.harness_approved_plan.md`, `.harness_attempts/`, `.harness_backups/`, `.worktrees/`, `MORNING_REPORT.md`, `LESSONS.md`, `VISION.md`, `VISUAL_QA_REPORT.md`, `EXPANSION_ROADMAP.md`, `*.tmp`, `*.log`, `USER_PROFILE.md` + `USER_PROFILE_*.md` (the T74 private communication memory, §24). T15 established the list, T44 extended it, T50 added `.harness_approved_plan.md`, T53 added `VISION.md`, and T74 added the user-profile entries under explicit ticket scope - release/hygiene tickets (T15, T44, the T50 artifact entry, the T53 vision entry, plus the T74 profile entries) are the only ones allowed to modify the bootstrap file.
- `harness_config.example.json` — the full default config mirroring §2; it must load cleanly through `config.load_config`.
- `CONTRIBUTING.md` — venv bootstrap, config setup, the Two-Step TDD convention, the §6 invariants summary, worktree flow, Studio pointer.
- Fork etiquette (T52, §14.7) — on external/forked targets the harness blueprints stay local-only via `.git/info/exclude` (never the fork's committed `.gitignore`), and the opt-in publish action commits locally with `git add -f` and never pushes, so upstream diffs stay clean source; beard-harness's own tracked blueprints and the `.gitignore` list above are unchanged.
## 10. v3 Studio & Monitor (tickets T16–T20)

The v3 upgrades add live runtime control and a safer compile path without
changing the v1/v2 contracts: `harness_config.json` stays read-only during a
run, and the ten runtime modules stay stdlib-only (§6.1).

### 10.1 Runtime control overlay (T16)

`.harness_runtime.json` is a partial, read-modify-write overlay, read at
every checkpoint (never cached at startup). The dashboard writes
`schedule`, `escalation`, `expansion`, `polish_only`, and `stop_requested`;
the harness writes `current` only. `config.load_runtime_overlay` /
`config.write_runtime_overlay` / `config.apply_runtime_overlay` /
`config.validate_runtime_overlay` own the schema; writes are atomic
(tmp + `os.replace`) and preserve keys the writer does not own.
`harness.apply_runtime_overlay(cfg, root)` re-reads the overlay on demand
and merges it over the loaded config; `harness.runtime_stop_requested`
and `harness.read_runtime_overlay` are the checkpoint seams. A
`stop_requested` overlay halts the main loop / `execute_ticket` between
attempts; a `schedule.cutoff` change takes effect on the next checkpoint.

### 10.2 Roles & safe branching (T17)

`architect_compiler.prepare_target(target_dir, run_cmd=None)` is the
safe-branching seam for compiles: non-repo targets compile in place
(`{"ok": True, "mode": "in_place", ...}`); git repos get an isolated
`git worktree` on an `agent/compile-<stamp>` branch, leaving the source
checkout and any dirty state untouched. The `run_cmd` seam is injected
for tests; the default runner is `default_run_cmd`.

Failure paths leave no debris (T49): a failed backup/compile/commit/merge
removes the temporary worktree with `git worktree remove --force` plus
`git worktree prune` and deletes the `agent/compile-*` branch when zero
commits were created on it; a branch carrying committed artifacts survives
the failed run for audit and rollback.

### 10.3 Polish Only (T18)

`polish_only` restricts the implementer to non-functional clarity changes
inside `scope_files`: `build_ticket_prompt` adds a polish-only system
instruction, `execute_ticket` passes the flag through, `maybe_expand_scope`
refuses to expand while polish-only, and `requeue_blocked_with_hints`
does not split or re-scope a polish-only ticket. The scoped `verify_cmd`
must still pass.

### 10.4 Monitor v3 (T19)

The Monitor shows non-finalized tickets by default with a
"Show Completed (N)" toggle, a weighted progress bar (done weight 1,
blocked 0.5, skipped 0.25, pending 0), drag-and-drop queue reorder with
↑/↓ fallback buttons, a live status banner, and a bounded
`GET /api/logs` tail. A render guard pauses DOM writes while dragging or
typing, and the 3 s auto-refresh preserves expanded details panels. T81 (§31) adds a per-row ✕ Remove button on every queue entry (`POST /api/queue/remove`) and a "Stop All & Unload Model" button (`POST /api/shutdown`) next to the existing stop control.

### 10.5 Runtime controls (T20)

`POST /api/runtime` (dashboard) writes the overlay via
`config.write_runtime_overlay` (validated; 400 on bad shape, 200
`{"ok": true, "runtime": <merged overlay>}`), `GET /api/runtime` reads
it back, and `GET /api/logs` returns a bounded tail of a named log file
(400 for an unsafe name, 404 when absent). `build_state` embeds the
overlay so the Monitor renders live control state.

- `examples/sample_morning_report.md` — a filled example of the §3.3 report format (date header, counts, LOCAL triage, SYSTEMIC audit, squash-merge command).

## 11. v3.1 Reliability + Studio/Monitor UI Upgrade (tickets T21-T25)

The v3.1 upgrade keeps every v1/v2/v3 contract frozen while hardening the
reliability path and completing the dashboard UI. Runtime modules stay
100% stdlib (§6.1); `harness_config.json` stays read-only during a run
(§6.8/§10.1); every new suite is committed red first (Two-Step TDD).

### 11.1 Failure-preserving pytest clipping (T21)

`boa.clip_pytest_output(out, head=1300, tail=1800) -> str` wraps §3.4
`boa.clip`: when the middle is truncated, every `FAILED ...` / `ERROR ...`
summary line from the FULL output is extracted and appended under a dedicated
`--- All Failing Tests ---` block, so multi-failure runs (e.g. 16 failures)
never lose failing test names or assertion summaries to middle truncation.
Outputs that fit (`len(out) <= head + tail`) are returned unchanged with no
block; truncated outputs without failure lines get no block either. `harness.py`
uses it everywhere scoped/regression pytest output is clipped for prompts and
`AttemptRecord["output"]` (§3.1/§3.2), replacing the bare `boa.clip` calls at
those sites.

### 11.2 Per-ticket role routing & safer escalation defaults (T22)

- Any ticket in `tasks.json` may carry an optional `"role"` field
  (`"planner_and_triage"`, `"implementer"`, or `"deep_audit"`); omitted or
  empty falls back to `"implementer"`. `execute_ticket` resolves
  `(url, model)` and calls `ensure_server(cfg, role)` for that role, so large
  or UI-heavy tickets run directly on the planner model (Qwen4, 393K context)
  with zero server-swap overhead. Unknown roles fall back to `implementer`
  with a logged warning; `single_model_mode` still collapses every role.
- `DEFAULT_CONFIG["escalation"]["temperatures"]` is now `[0.7, 0.95]`: the
  old third step `1.15` caused XML `<file>` envelope loss. Escalation stays
  fully configurable through `harness_config.json` (strictly ascending).
- The runtime overlay accepts `schedule.cutoff: null` = "No Cutoff (Run Until
  Complete)": `harness.past_cutoff` returns False whenever the effective
  cutoff is falsy, and `config.validate_runtime_overlay` accepts the null
  while still rejecting malformed `HH:MM` strings.

### 11.3 Forced sub-ticket splitting on broad failures (T23)

In `requeue_blocked_with_hints` (§3.3), a ticket blocked after Pass 1 whose
worst attempt shows `failed_count >= 8` (or `> 10` total tests:
`passed + failed + error`) is split-eligible even without partial progress or
high complexity, and the `planner_and_triage` verdict MUST be a split: a
hint-only or malformed verdict (or a failed planner call) is replaced by a
synthesized fallback split so a hint-only verdict is never returned for these
broad failures. Sub-tickets `<id>a` -> `<id>b` stay dependency-ordered with
shared `scope_files` and start from the synthesized Best-of-Attempts
boilerplate on disk (§3.2.4). Polish-only tickets are never split (§10.3),
and a split that fails `validate_manifest(..., allow_subticket_suffix=True)`
still reverts to a hint (§3.3 safety). `attach_scorecard` now persists
per-attempt `failed_count` / `error_count` so the threshold is computable
from the manifest alone.

### 11.4 Studio/Monitor UI completion + runtime endpoints (T24)

`dashboard.index_html()` is a single raw-string page (`r"""..."""`, exactly
one `<script>` block, zero broken JS escapes) preserving every pre-existing
DOM id, API route, and test marker. New backend routes (all JSON, stdlib
`http.server`; see the §5 table):

- `GET /api/roles` - `{"roles": [{"role", "model", "temperature"}...],
  "single_model_mode": bool, "single_model": {"model"}}` with roles in
  `planner_and_triage`, `implementer`, `deep_audit` order; populates the
  Studio Model Role Selector dropdowns (plus a `single_model_mode` option
  when the flag is on).
- `POST /api/schedule` - `{"cutoff": "HH:MM"}` or `{"no_cutoff": true}`
  validates and atomically merges `{"schedule": {"cutoff": ...}}` into
  `.harness_runtime.json`; 400 bad shape, 200 `{"ok": true, "runtime": merged}`.
- `POST /api/queue/reorder` - `{"order": [names], "run_now"?: bool}` rewrites
  `projects_queue.json` in the given order with priorities reassigned `1..N`
  (1 = Highest ... 10 = Lowest); 400 unknown/missing names, 200
  `{"ok": true, "projects": count, "order": [...]}`; `run_now` additionally
  spawns the module-level `spawn_queue_runner` seam. `POST /api/roles` and
  GET on the two POST-only routes return 405 JSON.

Monitor v3.1: hardware KPI cards (GPU temp, VRAM bar, token-weighted
progress bar via `weighted_progress` embedded as `build_state["progress"]`,
active Implementer & Planner models); a Live Runtime Controls card
(`POST /api/runtime` + `POST /api/schedule` -> `.harness_runtime.json`:
cutoff time + "No Cutoff (Run Until Complete)" toggle, `tries_per_temp`
1-10, `expansion.enabled` + `rounds_max` + Polish Only toggle, and "Stop
After Current Attempt" -> `{"stop_requested": true}`, which `execute_ticket`
honors between attempts); the non-finalized ticket default view with a
"Show Completed (N)" toggle + search filter, open `<details>` preserved and
DOM re-renders paused while typing/dragging (render guard); and a
drag-and-drop queue panel (`POST /api/queue/reorder`, HTML5 DnD with
up/down fallback buttons, "Start queue runner" button, collapsible
`GET /api/logs` tail).

Architect Studio v3.1: multi-turn `chatHistory` chat with Enter-to-send,
clear button, and Model Role Selector dropdowns populated from `GET
/api/roles`. `POST /api/architect/chat` accepts an optional `"role"` - the
frozen one-arg `architect_chat_send(messages)` seam keeps working via a
TypeError fallback, and the default seam resolves the endpoint/temperature
for the selected role. `POST /api/architect/compile` accepts an optional
`"mode"` (`"new"` / `"existing"`), which is **advisory UI state only**: routing
always goes through the safe continuation path
(`compile_project_continuation` / `prepare_target` - timestamped backup +
isolated `agent/compile-*` worktree). Per the §6.3 invariant `compile_project`
is never called directly, so an existing checkout is never written onto `main`
regardless of the toggle; the response surfaces `requested_mode` alongside the
actual worktree/backup/branch details. The UI shows backup
path + branch + worktree path, auto-fills the Queue path, and auto-switches
the New/Existing toggle when a compile reveals the target was an existing
project.

### 11.5 HTML/JS integrity gate (T25)

`tests/test_dashboard_ui_integrity.py` parses the single `<script>` block of
`dashboard.index_html()` and asserts: (a) every `getElementById('...')`
resolves to a real `id="..."` in the HTML; (b) every `onclick="fn(...)"`
handler name is defined as `function fn(` in the script; (c) every
`fetch('/api/...')` URL maps to a real `DashboardHandler` route - a static
route-literal check plus live loopback probes with the frontend's HTTP
method (no 404/405 mismatches); and (d) no unescaped literal newline exists
inside any single- or double-quoted JS string literal (mini-lexer over the
script body). This gate is what keeps earlier UI features from silently
going unwired again.
## 12. v3.2 Dashboard UX for Non-Technical Users (tickets T26-T29)

The v3.2 upgrade makes the dashboard usable by someone who has never opened
a terminal. Every §11.4/§11.5 marker set, DOM id, API route, and JS handler
name stays frozen; technical terms survive only inside `title`/`aria`
attributes, collapsed Technical details blocks, or JS comments. The gate
`tests/test_dashboard_ux.py` enforces the visible layer only; the frozen
marker suites (`tests/test_dashboard_v3.py`, `tests/test_dashboard_v31.py`,
`tests/test_dashboard_architect.py`, `tests/test_dashboard.py`,
`tests/test_dashboard_ui_integrity.py`) stay untouched and green.

### 12.1 Plain-language labels + purpose line (T26)

- A one-line purpose statement sits under the page header: "Builds and runs
  your coding projects for you. ..." The `stdlib` tag leaves the visible
  chrome; the header tag becomes "private - runs on your machine".
- Label mapping (old visible label -> new visible label; the technical
  alias is kept wherever a frozen marker requires it):

| Old visible label | New visible label | Technical alias kept |
|---|---|---|
| (none) | purpose line under header | - |
| GPU Telemetry / MiB VRAM | Graphics Card / "Memory used: X of Y MB" | `title="Graphics card health"` |
| Ticket Progress / Best Pass | Project Progress / Tests Passing | weighted-formula `title` |
| Implementer / Planner & Architect | Coding Helper / Planning Helper | `title="implementer"` / `title="planner_and_triage"` |
| Model Role | Helper (select) | `title="Model Role routing"` (frozen marker) |
| No Cutoff (Run Until Complete) | Run until finished | `title` keeps "no cutoff" (frozen marker) |
| Tries per temperature | How many times to retry | `title` |
| Expansion rounds max / Expansion enabled | Auto-improve rounds (max) / Auto-improve enabled | `title` keeps "expansion" |
| Polish Only | Tidy up only (no new features) | `title` keeps "polish only" (frozen marker) |
| Live Runtime Controls | Run Settings (inside Advanced) | overlay filename noted in Advanced intro |
| Active Configuration (harness_config.json) | Technical configuration (inside Advanced) | filename in Advanced intro |
| GET /api/logs | Recent activity log | fetch URL unchanged |
| Compile Offline Spec / Compile Project | Build Your Project Files / Build Project Files | `worktree_path`, `backup_dir`, "git diff", "cleanup" move into a collapsed Technical details block (frozen markers) |
| Target Workspace Path / Workspace Path | Project Folder | `/home/user/...` placeholders unchanged |
| Enqueue Autonomous Run / Enqueue | Put It to Work / Add to Queue | `run_now` checkbox text: "Start right away" |
| Start queue runner | Start the Run | `title` keeps "start queue runner" (frozen marker) |
| Stop After Current Attempt | Stop After Current Attempt (danger-styled) behind an inline confirm panel | panel text keeps the frozen marker string |
| Recent Commits / Commit / Author / Date | Recent Changes / Ref / By / When | - |

- Frozen-marker rule: every string asserted by the marker suites above must
  remain in `index_html()`. `worktree_path`, `backup_dir`, `git diff`, and
  `cleanup` survive inside the compile output's collapsed Technical details
  block; "no cutoff", "polish only", "model role", and "start queue runner"
  survive in `title` attributes; the "stop after current attempt" marker
  survives in the confirm-panel text; the "status banner" placeholder, the
  "render guard" + "3000" comments, and "draggable" are unchanged.

### 12.2 Information architecture (T27)

- Monitor order: status banner -> KPI cards -> Finished Builds merge card
  (T29) -> Morning Report (`id="report-card"`, promoted directly under the
  KPIs with the sub-line "What happened while you slept") -> Your Tasks ->
  Project Queue -> Recent Changes -> one collapsed `<details id="advanced">`
  disclosure holding Run Settings (runtime controls), the Recent activity
  log, and Technical configuration. Advanced starts collapsed by default.
- Studio keeps the 1-2-3 step cards; each step's action button is the
  dominant element of its card.
- Empty states carry a jump action: an empty queue renders "Nothing queued
  yet" plus a button that calls `switchTab('architect')`.
- Status banner keeps its placeholder text and gains `role="status"` +
  `aria-live="polite"`; status pills pair color with text; icon-only
  controls get `aria-label`s.

### 12.3 Button hierarchy + confirmation guards (T28)

- One primary action per context. Destructive/high-impact actions are
  secondary or danger-styled (`.danger` modifier on the stop button) and
  open an inline confirmation panel stating the consequence before acting:
  `askStopConfirm()`/`doStopAfterCurrent()`/`cancelStopConfirm()` and
  `askClearChatConfirm()`/`doClearChat()`/`cancelClearChat()`. The runtime
  save buttons are no longer primary.
- Feedback is human-readable: a failed compile shows "The build could not
  be completed." with the raw error inside a collapsed Technical details
  block; raw `JSON.stringify` error dumps are never the primary message.
### 12.4 Merge Finished Build + Undo Last Merge (T29)

- The Monitor "Finished Builds" card (`id="merge-card"`, directly after the
  KPI grid) lists queued projects that own an `agent/*` build branch via the
  `find_merge_ready_projects` seam (state field `merge_ready`; failures and
  missing folders are skipped, bounded by `GIT_TIMEOUT_SEC`), each with a
  primary "Merge Finished Build Into Project" button behind an inline
  confirmation panel, plus a secondary "Undo Last Merge" button whenever
  `build_state["last_merge"]` is present.
- `merge_completed_build(payload, run_cmd=None, root=None) -> dict` is the
  seam (module-level; the handler resolves it by global name so tests can
  monkeypatch it):
  - 400 before the seam: missing/non-string/blank `project_path`.
  - Validates the target is a git work tree ("That folder is not a git
    project yet."), refuses a dirty tracked tree (`git status --porcelain
    --untracked-files=no`; untracked artifacts such as the backup folder
    must not block later merges; "unsaved changes"), resolves the branch
    (payload `branch` or the newest `agent/*` by `committerdate` via
    `git for-each-ref`), and refuses when no build branch exists.
  - Optional green gate: `shlex.split(test_cmd)` runs inside an isolated
    `git worktree add --detach` checkout of the branch (removed with
    `git worktree remove --force` afterwards); a non-zero rc blocks the
    merge ("not passing its tests yet").
  - Automatic backup before touching the branch: `.harness_backups/merge-<stamp>/`
    mirrors the §10.2 compile-backup convention (`_MERGE_BACKUP_FILES =
    ("ARCHITECTURE.md", "tasks.json")` plus `tests/**/*.py`).
  - Records `pre_merge_head`/`merge_head` in `MERGE_STATE_FILE =
    ".harness_merge_state.json"` (atomic tmp + `os.replace`), then
    `git merge --no-ff`; a conflicted merge runs `git merge --abort` and
    leaves the project untouched. Returns
    `{"ok": True, "merged": True, "project_path", "branch", "pre_merge_head",
    "merge_head", "backup_dir", "gate", "message"}` or
    `{"ok": False, "error": <plain english>}`.
- `rollback_last_merge(payload=None, run_cmd=None, root=None) -> dict`:
  takes the most recent entry that is not `rolled_back`; refuses when there
  is no such entry ("There is no merge to undo yet."), the tree is dirty, or
  HEAD has moved past the recorded `merge_head` ("Other changes were made
  after that merge..."). On success: `git reset --hard <pre_merge_head>`,
  marks the entry `rolled_back`, returns
  `{"ok": True, "rolled_back": True, "project_path", "restored_to", "message"}`.
- `POST /api/merge` and `POST /api/merge/rollback` return 200 with the seam
  dict (non-dict results are normalized), 502 `{"error", "status": 502}` on
  seam exceptions, and reject GET with 405 JSON (both routes join the
  do_GET method-rejection list). `build_state` embeds `merge_ready` and
  `last_merge`.
- §5 amendment: the merge endpoints are explicit user-directed writes
  (like the §8.1 compile target) restricted to queued project paths; the
  automatic backup and rollback guard them.

### 12.5 Readability + accessibility floor (T27)

- No visible font-size below 0.75rem; `:focus-visible` outlines on every
  interactive element; `aria-label`s on icon-only controls; `role="status"`
  + `aria-live="polite"` on the status banner; status pills pair color with
  text; the confirmation panels use a `.confirm-panel` style with a yellow
  left border and the danger action a `.danger` modifier.

## 13. v3.3 Consensus Prompt Handoff + Layered Architecture Rules (tickets T30-T32)

### 13.1 Consensus prompt handoff (T30)

The Architect Studio brainstorm follows a fixed consensus contract encoded
in `architect_compiler.ARCHITECT_SYSTEM_PROMPT` (the constant stays in
`architect_compiler.py`; `dashboard.architect_chat_send` keeps prepending it
verbatim, and `tests/test_dashboard_architect.py` compares against the
constant, so the rewrite is content-only):

1. **Plain-language first.** The assistant opens by asking what the program
   is supposed to do and clarifies goals/constraints in plain,
   non-technical language before proposing anything.
2. **Consensus output.** Once requirements reach consensus the assistant
   emits a structured, type-safe engineering prompt in the exact
   ARCHITECTURE specification format, wrapped verbatim in the two framing
   lines exported as `CONSENSUS_OPENING` / `CONSENSUS_CLOSING`:
   - Opening: `Here's the prompt that we're going to use at this time. Don't worry if it looks a bit technical, I can break it down for you if you like.`
   - Closing: `Would you like a step by step breakdown and explanation of what this is going to do or would you like to use it as-is?`
3. **Breakdown or as-is.** On request every part of that prompt is explained
   in everyday language; on as-is approval (or **Build Project Files**) the
   agreed transcript passes unchanged into Stage 1 compilation —
   `compileProject()` keeps sending the full `chatHistory` transcript and
   the compiler never rewrites it.

Studio cue: `renderChat()` calls `updateConsensusNotice()` first; when the
latest assistant message contains the opening line, `#consensus-notice`
becomes visible ("Build Project Files to build it, or ask for a
plain-language breakdown first."). The JS `CONSENSUS_OPENING` literal must
stay character-identical to the Python constant (drift guard in
`tests/test_studio_consensus.py`).

### 13.2 Three-tier architecture layering (T31)

Three rule files ship at the repo root and load automatically during Stage
1-3 compilation (`_load_architecture_layers` + `_rules_block`, injected via
the `layers=` keyword of all three prompt builders):

| Layer | File | Applied when | Content |
|---|---|---|---|
| Base | `BASE_ARCHITECTURE.md` | every compiled project | Two-Step TDD (red first), DI test seams (`tmp_path`, no `time.sleep()`, loopback-only), mandatory `git worktree` isolation (never overwrite `main`), zero-skip pytest gates, project-local `LESSONS.md` memory |
| Harness | `HARNESS_ARCHITECTURE.md` | only on self-upgrade targets | 100% stdlib zero-dependency rule, the eight-module layout, `tests/test_invariants.py` scan rules, single-`<script>` UI integrity, per-project LESSONS isolation |
| Custom | `CUSTOM_ARCHITECTURE.md` | when present in the target workspace | project tech stack, third-party libraries/frameworks, naming conventions, domain rules — never the harness stdlib-only restriction |

Custom rules are read from the target (`load_custom_architecture`, resolved
dest-then-source by `resolve_custom_architecture` so worktree compiles still
see the source checkout's file), clipped with `boa.clip(..., 8000, 0)`, and
rendered inside `<custom_project_rules>`; base/harness render inside
`<base_architecture_rules>` / `<harness_architecture_rules>`. The seed
template at the repo root (`load_custom_seed()`) is what Studio `Load
Rules` offers before the project has its own file; creation happens through
`Save Rules`, never silently from the compiler.

### 13.3 Self-upgrade auto-detection (T31)

`detect_harness_self_target(target_dir, project_name=None) -> bool` returns
True when the target folder contains all three sentinels
(`architect_compiler.py`, `boa.py`, `server_ctl.py`) or
`project_name == "beard-harness"`. T64 (§14.17): the gate is `all`, not
`any` - an external project that happens to share one helper module name
is never misclassified as a self-upgrade. True activates the HARNESS
layer alongside BASE; the Studio shows badge `#self-badge` — "Self-upgrade
detected — beard-harness strict rules active" — via `detectSelfTarget()`
on target blur/change.

### 13.4 Per-project rules endpoint (T31)

`POST /api/architect/custom-architecture` (seam `architect_custom_architecture`,
module-level and monkeypatchable): `action` defaults to `read` —
`200 {"ok": true, "exists": bool, "content": str, "seed": bool}` (content is
the project's file or the seed template); `action: "write"` requires a
string `content` and atomically writes (`atomic_write_text`, tmp +
`os.replace`) exactly `<target>/CUSTOM_ARCHITECTURE.md` — the target folder
must exist. 400 on missing/invalid `target_path`, non-existent folder, bad
action, or write without content; 502 on seam exceptions. §5 amendment:
this is an explicit user-directed write (like the §8.1 compile target)
restricted to the single fixed filename inside the user-chosen folder. The
Studio checkbox `#custom-arch-apply` ("Use my project rules when building")
maps to `custom_rules` in the compile payload; `false` routes the compile
through `compile_project_continuation(..., custom_rules=False)` (forced
custom layer off), while the default call keeps the frozen five-positional-
argument shape so existing test fakes never break.

### 13.5 Detect-self endpoint (T31)

`POST /api/architect/detect-self` (seam `architect_detect_self`):
`{"target_path": str}` → `200 {"self_target": bool}`; 400 bad shape; 502
seam exception; GET → 405 (joins the do_GET rejection list). The §11.5
integrity gate's route-literal character class was extended to include
`-` so hyphenated v3.3 routes keep mapping to registered literals.

### 13.6 Per-project LESSONS.md isolation (T32)

Edge cases and programming-language quirks are not universal, so lessons
are strict per-project memory:

- beard-harness's own `LESSONS.md` never leaves this repository: it is not
  tracked by git (the root entry is gitignored), never copied into another
  project, and never injected into another project's compile prompts.
- Every compiled project starts with an empty memory and accumulates only
  its own lessons (`append_lesson` in its own worktree, §3.6); the base
  rules require each project to own its `LESSONS.md`.
- A genuine self-upgrade compile may read the harness's own lessons; a
  foreign target always starts empty. `load_existing_context` stays
  strictly target-relative. The appended guards in `tests/test_invariants.py`
  enforce all three: the backup/merge file lists exclude `LESSONS.md`, the
  root file is untracked (and gitignored when present), and context loading
  never crosses project boundaries.
## 14. v3.4 Architect Studio UX Blockers (tickets T33-T34)

### 14.1 Target auto-creation and tilde expansion (T33)

Users must never need a terminal to start a compile:

- `prepare_target` expands `~` (`os.path.expanduser`) and creates missing
  target directories automatically (`Path.mkdir(parents=True, exist_ok=True)`)
  before the `git init -b main` + initial commit and the
  `agent/compile-<stamp>` worktree bootstrap.
- Rejections (clean `{'ok': False, 'error': ...}`, never a traceback):
  empty/whitespace paths ("target_dir is required"), the filesystem root
  (`/`), and existing regular files. Existing directories keep the v3.3
  behaviour (init-or-worktree).
- The Studio seams (`architect_compile`, `architect_detect_self`,
  `architect_custom_architecture`) apply `os.path.expanduser` to the
  incoming `target_path` before probing or compiling, matching the repo's
  existing path convention; a whitespace-only path still fails as a 400.

### 14.2 Multi-turn discovery prompt (T34)

`ARCHITECT_SYSTEM_PROMPT` must run a genuine discovery dialogue instead of
jumping to a finished specification on turn 1:

- Every discovery turn asks 2-3 concise, plain-English clarifying questions
  about what the software should do, who uses it, its inputs and outputs,
  and the preferred tech stack and constraints, building incrementally
  across as many turns as needed.
- The verbatim handoff (`CONSENSUS_OPENING` -> structured specification ->
  `CONSENSUS_CLOSING`, section 13.1) unlocks only when the core
  requirements are clear or the user signals they are ready to lock the
  plan. All v3.3 token contracts (frozen role phrase, framing constants,
  plain/non-technical/breakdown/as-is vocabulary) stay intact.

### 14.3 Studio chat UI contract (T34)

- `#chat-messages` holds only message bubbles. Every control - the
  consensus notice, the "Thinking..." indicator, the Helper select, and
  the input row - lives outside it, because `renderChat()` replaces the
  container's innerHTML on every turn. (The v3.3 edit accidentally nested
  the controls inside the container, which destroyed the input after the
  first reply; this section and the appended integrity guard prevent any
  recurrence.)
- The chat input is a `<textarea>`: Enter sends, Shift+Enter inserts a
  newline. The input is never disabled; it is refocused after every turn.
- `#chat-thinking` ("Thinking...") is visible while `POST
  /api/architect/chat` is in flight and hidden in `finally`.
- The full multi-turn `chatHistory` (`{role, content}` turns) posts to
  `/api/architect/chat` and is mapped to `role: content` transcript lines
  for `POST /api/architect/compile`; only `clearChat()` (or the T50
  approved-plan handoff, §14.5 - which snapshots the turns first and
  resets via `chatHistory.length = 0` so the frozen two-occurrence
  `chatHistory = []` integrity pin stays exact) resets it.

### 14.4 Context-aware chat (T47)

- `sendChat()` includes the `#compile-target` field in the `POST /api/architect/chat` body as `target_path` (omitted when empty), so the Systems Architect immediately sees the project the user points at instead of asking them to paste files.
- The handler passes the raw value through the signature-checked seam call (§11.4); `architect_chat_send(messages, role=None, target_path=None)` expands `~` (mirroring §14.1) and appends `architect_compiler.studio_context_block(target_dir)` to the system prompt.
- `studio_context_block` is strictly target-relative (T36 isolation): `load_existing_context` artifacts (ARCHITECTURE.md clipped to 3950, a bounded `_tasks_summary` status view, the AST repo map clipped to 3000, LESSONS.md clipped to 2000) plus the active architecture layers via `_rules_block(_load_architecture_layers(...))` and (T53, §14.8) the `<project_vision>`/`<missing_vision>` north-star block — the whole block bounded with `boa.clip(..., STUDIO_CONTEXT_CLIP=9000, 0)`. (T54, §14.9: with a configured planner `context_window` the budget - and every inner section clip - scale above this baseline; the default stays byte-identical.)
- Empty, missing, or non-directory `target_path` values never fail: the reply is 200 and the system message is byte-identical to `ARCHITECT_SYSTEM_PROMPT` (the frozen one-arg seam shape keeps working).

### 14.5 Plan/Act mode toggle + approved-plan handoff (T50)

Cline-style planning discipline for the Studio: plan read-only first, build
only after an explicit approval, and hand a distilled spec - never raw chat
chatter - into the stateless compile/execute loop.

- **Toggle.** `#studio-mode-toggle` (`.secondary`, beside Generate Plan Summary and Clear Chat) flips between **Plan Mode** (default) and **Act Mode** via `toggleStudioMode()`/`setStudioMode(mode)`; the button's `data-i18n` key swaps between `studio_mode_plan`/`studio_mode_act` so language switches relabel it.
- **Plan-Mode gate.** While `studioMode === "plan"` with no approved snapshot, `compileProject()` refuses with plain-English guidance in `#compile-output` (no fetch): Build Project Files never fires mid-brainstorm.
- **Approved Plan Card.** `#studio-plan-card` (hidden until rendered) shows the plain-English goal, the planned files/modules, the planned red-first test suites, and three pre-flight badges - Project Folder (the `#compile-target` value), self-upgrade vs standard build (reusing the `detect-self` probe result via `selfTargetDetected`), and an ~N-task estimate (`estimatePlanTaskCount()`). It renders on consensus (inside `updateConsensusNotice()`, keeping the frozen `renderChat()` preamble) or on demand via `#generate-plan-btn`. Buttons: `#revise-plan-btn` (`.secondary`, back to Plan Mode, history intact) and `#approve-plan-btn` (`.primary`, the card's single CTA).
- **Approval handoff.** `approvePlan()` snapshots `chatHistory` (`approvedPlanMessages = chatHistory.slice()`), resets the buffer via `chatHistory.length = 0` - NOT the frozen two-occurrence `chatHistory = []` literal (the integrity gate pins that count exactly) - switches to Act Mode, shows `#studio-approval-banner`, and resets the message box to a confirmation bubble. `clearChat()` also clears the approved state (full-reset semantics).
- **Distilled compile handoff.** The next `POST /api/architect/compile` posts the snapshot with `approved_plan: true`; `architect_compile` distills via `architect_compiler.distill_approved_plan(messages)` - deterministic, stdlib-only: accepts `{role, content}` turns, plain strings, or the `role: content` transcript string; strips greetings/acks/meta questions and the CONSENSUS framing lines; preserves bullets, file paths, signatures, constraints, and versions; keeps a consensus block verbatim under `## Agreed Specification`; returns `''` when nothing concrete remains (the handler then keeps the raw transcript - never worse). The distilled spec is also written, best-effort, to the expanded target's `.harness_approved_plan.md` (`APPROVED_PLAN_FILE`, git-ignored, §9). Unflagged compiles stay byte-identical (T30 verbatim pin).
- **i18n.** Ten new keys (`studio_mode_plan`, `studio_mode_act`, `generate_plan_summary`, `plan_card_title`, `plan_card_goal`, `plan_card_files`, `plan_card_tests`, `revise_plan`, `approve_plan_reset`, `approval_banner`) exist in en/de/es (catalog-completeness gate stays green); dynamic JS feedback strings stay English-hardcoded like the rest of the frontend.
- **One-click approve -> build (T56, §14.10).** `approvePlan()` records the approval (frozen zero-arg shape, `approvedPlanMessages` state) and chains `approveAndBuild()`: the approval POSTs `/api/architect/approve-plan` (distilled `.harness_approved_plan.md` handoff artifact) and, only on success, sets the live status banner and starts `compileProject()` automatically - a failure returns early and never builds. The `onclick="approvePlan()"` pin, the zero-arg `compileProject()` seam, and the two-occurrence `chatHistory = []` count are untouched.
- **Gates.** No new routes (the handoff reuses `/api/architect/compile` and `detect-self`), no ids outside the HTML, and the frozen marker suites (`test_dashboard_ui_integrity.py`, `test_dashboard_ux.py`, `test_i18n_and_analytics.py`, `test_studio_consensus.py`) stay green.

### 14.6 Sandboxed Studio file-inspection tools (T51)

The Studio brainstormer can inspect the target project's files during chat
without ever leaving the sandbox: read-only, target-bounded, clipped, and
zero-mutation.

- **Sandbox validator (`write_guard.py`).** `safe_workspace_read_path(target_dir, rel_path)` resolves `rel_path` strictly inside `Path(target_dir).resolve()` and raises `WriteGuardError` for empty/absolute paths, any `..` component, `.git`/`.venv` internals, secret-named files (`.env`, `.env.*`, `*.key`, `*.pem`, `harness_config.json`, via `is_sensitive_read_name`), or a symlink-followed location outside the target. Policy-only: it joins no attestation path and guards no disk writes - the §15.1 lock semantics are unchanged.
- **Readers (`architect_compiler.py`).** `read_workspace_slice(target_dir, rel_path, start_line=1, end_line=200)` reads a 1-based inclusive line range (UTF-8, `errors="replace"`), refuses via the validator, and clips the result with `boa.clip(text, *READ_SLICE_CLIP)` = `(4500, 1500)` so even a full default range stays compact. `search_workspace_text(target_dir, pattern, max_hits=20)` is a literal case-sensitive substring search (`os.walk(followlinks=False)`) that prunes dot-directories, skips secret-named files, symlinked files, null-byte binaries, and files above `GREP_MAX_FILE_BYTES` (1 MiB), truncates hit lines to `GREP_LINE_CLIP` (200), and returns `"relpath:lineno: line"` strings. `ValueError` marks a malformed range; `WriteGuardError` marks any policy refusal or missing file.
- **Protocol + loop.** `file_tools_prompt_block()` documents the `<read_request>{"files": ["path:start-end"], "grep": "symbol"}</read_request>` protocol and joins the system prompt only when the target is an existing directory (the `target_path=None` system message stays byte-identical to `ARCHITECT_SYSTEM_PROMPT`, §11.4). `extract_read_request` parses the first block (malformed/empty → `None`, never raises; garbage entries survive so the formatter can note them back); `format_read_result_block` executes the request read-only (per-item failures become inline notes for model self-correction), wraps the excerpts in `<workspace_read_result>` with a continue-instruction, and clips the whole block via `boa.clip(..., READ_RESULT_CLIP=9000, 0)`. Inside `architect_chat_send`, up to `MAX_CHAT_READ_ROUNDS = 3` rounds run (≤ 4 seam calls): each round appends the assistant turn plus the result block as a user turn and re-calls `_planner_chat_completion`; `<read_request>` blocks are always stripped from the returned reply (`strip_read_request` is a no-op on untagged text, so the frozen `out == "reply"` pins hold).
- **Direct-structured-prompt fast path.** `ARCHITECT_SYSTEM_PROMPT` gains one additive clause: a user-pasted complete structured specification (explicit requirements, scope files, or milestones) satisfies discovery - verify signatures via the read tools when a folder is active, then immediately emit the consensus-framed specification block so the Approved Plan Card (§14.5) appears at once. Every frozen prompt pin survives verbatim (substring pins incl. `never jump to a finished specification`, and the `clarifying` < CONSENSUS_OPENING < CONSENSUS_CLOSING ordering).
- **Bounds.** No new routes, ids, HTML, or i18n keys (the loop is pure backend); the route response stays `{"reply": str}`; the frozen one-arg seam shape (§11.4) is untouched; grep prunes dot-directories and skips symlinked files, binaries, and oversized files so the chat window stays fast.
- **T82 (§32) extension - directory enumeration.** `list_project_dir(target_dir, rel_path=".", max_entries=100)` lists one directory level strictly inside the target (total, never raising - every refusal becomes a note string): containment and the protected-name policy reuse `safe_workspace_read_path`, `LIST_DIR_SKIP_NAMES` prunes `.git`/`.venv`/`venv`/`node_modules`/`__pycache__`/`.worktrees`/`.harness_backups`, secret-named entries stay hidden, directories render as `name/` and files as `name (N bytes)` (dangling symlinks render `size unknown`), directories sort first (case-insensitive), and the listing is bounded with a `+ N more entries (capped at M)` truncation note. The `<list_dir path="..."/>` tag rides the same `MAX_CHAT_READ_ROUNDS` loop (`<read_request>` keeps precedence), `file_tools_prompt_block` documents it, `strip_read_request` strips it from visible replies, and `_DISTILL_NOISE_RES` treats its chatter as scaffolding.

### 14.7 Fork blueprint isolation + opt-in local publishing (T52)

Upstream-friendly fork etiquette: harness blueprints stay local-only in
external repos by default, and publishing them is an explicit, local-only,
human opt-in.

- **Local-only isolation (`configure_local_blueprint_exclude`).** For
  external targets the harness appends `BLUEPRINT_FILES`
  (`ARCHITECTURE.md`, `tasks.json`, `LESSONS.md`) to `.git/info/exclude`
  - never the fork's committed `.gitignore`, so upstream PR diffs stay
  clean source while the agentic coders keep reading and updating the
  blueprints on disk. Activation is fork-only: an `[remote "upstream"]`
  in `.git/config` (auto-detected) or `keep_blueprints_local=True`.
  The write is idempotent (pre-existing lines preserved, atomic via
  `atomic_write_text`), creates `.git/info/` when missing, and resolves
  `.git`-as-file `gitdir:` pointers (absolute or relative) for linked
  worktrees. beard-harness itself is never altered - the
  `detect_harness_self_target` sentinel gate short-circuits with a
  `self-target` no-op - and every non-activating case (disabled,
  not-a-fork, no-git, broken layouts) is a status-dict no-op that never
  raises.
- **Opt-in publishing (`publish_blueprints_to_branch`).** The explicit
  counterpart: `write_guard.check_repo_hygiene` scans the target first -
  any finding raises `WriteGuardError` (route: `423
  write_guard_blocked`) before a single git call runs - then `git add -f`
  stages only the existing blueprints, a `git status --porcelain` check
  skips empty commits, and `git commit -m "docs: publish validated
  beard-harness blueprints"` lands on the ACTIVE branch. The no-push
  invariant is absolute: only `add`/`status`/`commit` ever run, no remote
  is touched, and the human worktree-to-main merge gate (§3/§15.1)
  stays intact. Git failures return `commit_workflow_branch`-style
  `{"ok": false, "error"}` dicts; the function never raises for them.
- **Route + Studio surface.** `POST /api/architect/publish-blueprints`
  (seam `architect_publish_blueprints`, out of `__all__` per the
  `architect_expand_scope` precedent): `400` missing/invalid
  `target_path`, `423` hygiene-blocked, `502` general, `200` dict
  passthrough (an `ok=false` no-op reason is a valid 200, §8.1). The
  build card gains `#publish-blueprints-btn` (`.secondary`,
  `data-i18n="publish_blueprints"`) beside `#compile-btn`;
  `publishBlueprints()` reuses `#compile-output`, shows
  `showWriteGuardModal` on 423, and performs no `chatHistory` resets.
  The `publish_blueprints` key lands in all three catalogs (en/de/es),
  keeping the frozen symmetry pin exact.
- **Bounds.** No new DOM ids beyond the button; `write_guard.py` and the
  `GUARDED_*` tuples are untouched; beard-harness's own `.gitignore`
  list (§9) is unchanged; the exclude file is git-local by definition,
  so nothing about the fork's committed tree changes until the user
  publishes.

### 14.8 Living Project Vision north-star (T53)

Every compile target carries a **living project vision**: a git-ignored
`VISION.md` north-star that keeps the build aligned with the project's
purpose and definition of done. T53 adds the full lifecycle - bootstrap,
conversational evolution, a scope-creep guard, and vision-guided
expansion with v1.0 graduation - without touching the frozen prompt,
bound, or UI gates.

- **Artifact & isolation.** `architect_compiler.VISION_FILE = "VISION.md"`
  joins `BLUEPRINT_FILES`, so forks hide it via `.git/info/exclude`
  (§14.7) and publishing stays an explicit opt-in; beard-harness's own
  `.gitignore` (§9) gains the `VISION.md` entry. The file is a living
  workspace artifact: it is never committed by the compile flow (it never
  enters `written`) and is read/written at the **source checkout**, never
  from an isolated worktree (which carries only tracked files).
- **Four canonical sections** (`VISION_SECTIONS`): Core Purpose; Target
  Users & Scale Tier; In-Scope MVP / v1.0 Ship Criteria; Explicit
  Non-Goals (Scope Boundaries). `generate_vision_md(project_description,
  target_dir=None, chat_fn=None)` extrapolates a concise document: with a
  `chat_fn` seam the model drafts it (parsed/normalized into the
  canonical sections; malformed or failing replies fall back), otherwise
  a deterministic template filled from the description (plus README/
  repo-map hints from `target_dir`) always yields three checkable
  `- [ ]` v1.0 criteria. `bootstrap_vision_md` never overwrites an
  existing VISION.md, seeds from README/repo-map, and stays deterministic
  (no chat seam) so the frozen three-reply continuation iterators stay
  intact.
- **Context injection (§8.1).** `studio_context_block` leads an existing
  directory's `<workspace_context>` with the vision: the verbatim
  `<missing_vision>` onboarding cue (which names `<vision_update>`) when
  VISION.md is absent, or the `<project_vision>` north-star (clipped
  3000) plus the `<vision_update>` protocol when it exists. The frozen
  byte-identical system message for `target_path=None/""/nonexistent`
  (§14.4) is untouched - injection lives only inside the block.
  `compile_project_continuation` best-effort-bootstraps VISION.md into
  the source checkout on import (after the guarded backup).
- **Conversational evolution.** `architect_chat_send` extracts a
  `<vision_update>` block from the reply, saves it to the target's
  VISION.md via the guarded atomic write (best effort - a guard refusal
  still strips), and always strips the tag from the visible reply
  (mirroring the T39 `<read_request>` convention); untagged replies stay
  byte-identical.
- **Scope-creep guard.** `evaluate_scope_alignment(request_text,
  vision_md, chat_fn=None)` returns `{"aligned": True}` when the request
  matches the vision (or no vision/request exists to compare), else
  `{"aligned": False, "warning": <plain English, names the delay risk>,
  "lean_alternative": str, "requires_override": True}`. A `chat_fn`
  verdict (`VERDICT: IN_SCOPE|OUT_OF_SCOPE` + a `LEAN:` line) governs
  when well-formed; malformed/failing replies and the no-seam case fall
  back to a deterministic non-goal-collision heuristic.
  `expand_architecture_scope(..., force_override=False)` runs the gate
  BEFORE any side effect (prepare/backup/merge): an out-of-scope proposal
  returns `{ok: False, scope_blocked: True, warning, lean_alternative,
  requires_override: True}` unless the caller passes `force_override=True`
  (the explicit human override).
- **Vision-guided expansion & v1.0 graduation.** The expansion prompt
  carries `<project_vision>` + `<lessons>` + `<completed_tickets>`
  context; when every v1.0 ship criterion is checked (`vision_ship_ready`)
  a ship-now directive is injected and the success dict surfaces
  `v1_ready: True` (recommend shipping v1.0 rather than expanding
  endlessly).
- **Dashboard surface (§8.1).** `architect_vision_read` /
  `architect_vision_write` seams (out of `__all__` per the
  `architect_publish_blueprints` precedent) back `GET`/`POST
  /api/architect/vision` (400 bad shape/target, 423 guard refusal, 502
  general). The Studio gains a `#vision-drawer` (Project Vision details
  drawer: `#vision-text`, `#vision-load-btn`, `#vision-save-btn`,
  `#vision-output` + `loadVision()`/`saveVision()`), a scope-blocked
  "Override Vision & Build Anyway" flow in `expandProjectScope`
  (`force_override` passthrough via `overrideVisionExpand()`), and the
  `project_vision`/`vision_load`/`vision_save` i18n keys in en/de/es.
- **Bounds.** The frozen `test_chat_context_block_is_bounded` math holds
  because the architecture-context clip is 3950 (§8.1/§14.4) and the
  `<vision_update>` protocol rides only the has-vision branch; the
  verbatim `<missing_vision>` cue fires for every existing dir lacking
  VISION.md. `write_guard.py` and the `GUARDED_*` tuples are untouched
  (the compiler/dashboard are already covered); no frozen marker suite is
  edited.

### 14.9 Model-context-scaled Studio context budgets (T54)

The Studio chat context budget grows with the planner model's real context
window so small local models stay fast while large-context models (Qwen4 at
128k) see genuinely richer live workspace previews.

- **Budget function (`architect_compiler.py`).** `compute_studio_context_budget(context_window)` maps the optional per-role `context_window` config onto the block budget: `None`, non-int, or `<= 32768` keeps the frozen `STUDIO_CONTEXT_CLIP` (9000); between the anchors it scales piecewise linearly through `24000 @ 65536` and caps at `48000` for `>= 131072` (e.g. 49152 -> 16500, 98304 -> 36000). Always returns `int`.
- **Proportional section clips.** `studio_context_block(target_dir, max_chars=...)` scales every inner section clip (`_STUDIO_VISION_CLIP` 3000, `_STUDIO_ARCH_CLIP` 3950, `_STUDIO_REPO_MAP_CLIP` 3000, `_STUDIO_LESSONS_CLIP` 2000, `_CHAT_RULES_CLIP` 3000) by `max_chars / STUDIO_CONTEXT_CLIP` when `max_chars > STUDIO_CONTEXT_CLIP`, so ARCHITECTURE.md, the tasks-status summary, VISION.md and the rule layers actually expand; the final `boa.clip(..., max_chars, 0)` still bounds the whole block (`<= max_chars + MIDDLE_SEPARATOR`). At/below the baseline every clip keeps its frozen value - the default output stays byte-identical and the frozen bound test (`tests/test_studio_consensus.py`) stays green. Sub-baseline `max_chars` values never scale sections (upward-only scaling).
- **Dashboard wiring (§8.1).** `dashboard._studio_context_block(target_path, cfg=None)` reads the planner role's optional `roles.planner_and_triage.context_window` through `_planner_context_window` (defensive: missing/garbage -> `None` -> baseline) and `architect_chat_send` passes its loaded cfg through. `config.py` is untouched by design: `_validate_config` tolerates the unknown key and `load_config` deep-merges user overrides, so a non-int value silently falls back to the 9000 baseline (the safe failure mode). The one-arg call shape survives; only `planner_and_triage` is consulted (single-model mode keeps the baseline).
- **Bounds.** No new routes, DOM ids, or i18n keys; compile prompts (`_rules_block`, `_existing_context_block`) keep their current clips - only the Studio chat context scales.

### 14.10 Worktree venv, verify normalization & one-click build (T56)

Three live-workflow blockers resolved together: worktree runs that could
not find a venv (rc=127), Stage-1 replies that dropped canonical section
headings, and the two-click approve-then-build friction.

- **Worktree `.venv` symlink (`link_venv_into_worktree`).** Fresh compile
  (`prepare_target` -> `_prepared_with_venv`) and overnight
  (`harness.setup_worktree`, lazy import) worktrees get a best-effort
  symlink to the source checkout's `.venv`: gated on the source's
  `.venv/bin/python` before touching dest, dangling symlinks replaced,
  real `.venv` directories never clobbered, any `OSError` -> `False`
  (never raises). `.venv` is appended idempotently to the worktree's
  resolved gitdir `info/exclude` (`_resolve_gitdir` reuse; local-only,
  `.gitignore` never touched) so git status stays clean.
- **Broken-symlink-safe verify normalization (`normalize_verify_cmd`).**
  Commands starting with the `VERIFY_PREFIX` venv interpreter
  (`.venv/bin/python`) are rewritten to `sys.executable` only when the
  working directory has no usable `.venv/bin/python` (a dangling symlink
  counts as missing); otherwise byte-identical. Applied at the three
  rc=127 execution sites: compile Stage-3 collect,
  `harness.run_scoped_verify` (gated on a repo cwd - `(wt/.git).exists()`
  - so plain non-repo scaffolds pass through byte-identical) and
  `harness.commit_expansion_red_tests` collect.
- **Stage-1 heading-repair retry.** When the only validator failures are
  missing canonical headings (`_missing_section_only`), `compile_project`
  re-asks once with a REPAIR NOTE naming the exact sections; the retry
  replaces the document only when it validates cleanly, a seam failure
  during the retry degrades to the original stage-1 errors, and empty or
  mixed errors never retry (content issues, not heading drops). The
  extending prompt branch additionally reminds the model to keep every
  canonical heading VERBATIM (BASE_ARCHITECTURE.md §8).
- **One-click approve -> build.** `dashboard.architect_approve_plan`
  (seam) + `POST /api/architect/approve-plan` (200 `{ok, artifact_written,
  plan_chars}` / 400 bad shape / 502 seam failure / 405 GET) record the
  approval server-side; `approveAndBuild()` chains `compileProject()`
  only after the POST succeeds (§14.5).
- **Bounds.** No new DOM ids or i18n keys (approveAndBuild rides the
  existing Approve button); the frozen pins are untouched (zero-arg
  `approvePlan`/`compileProject`, `onclick="approvePlan()"`,
  `chatHistory = []` x2, the six-section prompt substrings, and every
  exact-match FakeRunCmd scaffold).

### 14.11 Adaptive scale tier & backend/database decision clause (T55)

- **Discovery question.** `ARCHITECT_SYSTEM_PROMPT` asks a plain-English
  scale/concurrency question early in discovery when the scale is not
  obvious (rough user counts confirmed before the plan is locked) and
  records the agreed tier plus the backend/database rationale in
  VISION.md §2 (Target Users & Scale Tier), ARCHITECTURE.md §1
  (Overview), and §2 (Directory Layout). Every frozen T30/T34 pin
  survives: the framing lines stay verbatim and `clarifying` still
  precedes `CONSENSUS_OPENING`.
- **SCALE_TIER_RUBRIC.** `architect_compiler.SCALE_TIER_RUBRIC` carries
  the three tiers of BASE_ARCHITECTURE.md §9 (Tier 1 local/single-user
  <= 100 users: SQLite/atomic JSON, single-process server, minimal
  dependencies, no unnecessary distributed infrastructure; Tier 2
  team/early SaaS 100 - 50,000 users: PostgreSQL with migrations and
  indexes, stateless HTTP workers, background job queues, structured
  auth/rate-limiting; Tier 3 high-scale/multi-tenant 50,000+ users or
  high write throughput: stateless horizontal scaling, connection
  pooling, Redis/worker decoupling, idempotent APIs, read/write
  separation readiness, explicit schema/partitioning notes) and is
  injected as a `<scale_tier_rubric>` block into every
  `build_architecture_prompt` call - fresh and extending alike. An
  explicitly stated tier is echoed, never overridden by the default;
  unstated scale defaults to Tier 1 with the assumption noted in the
  Overview section.
- **Recording.** The human-facing scale statement defers to VISION.md
  (BASE_ARCHITECTURE.md §9, HARNESS_ARCHITECTURE.md §16); the
  compiler-side rubric and the Stage-1 document sections carry the
  engineering rationale.
- **Gates.** No new routes, DOM ids, or i18n keys; the frozen suites
  (test_studio_consensus, test_stage1_validation, test_architect_compiler,
  test_architecture_layers, test_vision_scope_guard, test_lessons) stay
  green.

### 14.12 Studio continuation reliability (T57)

- **Section-amendment merge.** `merge_architecture_amendments(existing_arch_md,
  stage1_output)` lets the Stage-1 model emit only the `## ` sections it added
  or updated during a continuation compile. Heading keys are normalized (the
  `## ` marker and `1. `/`2) ` list prefixes are stripped; decimal-style
  numbers such as `14.12 ` survive because the prefix strip requires
  whitespace after the delimiter); matched sections are replaced in place,
  unmatched sections are appended, and the preamble plus untouched sections
  stay verbatim. An empty or six-section-less existing document falls back to
  full replacement. `compile_project` Stage 1 fires the merge **only** on
  missing-sections-only validator failures (content errors and the T56
  heading-repair retry are unchanged); the merged document is adopted only
  when it validates cleanly.
- **Unfenced-tolerant Stage-1 extraction.** `extract_architecture_md` wraps
  the frozen nested-fence-aware `extract_markdown_document` (T48) and adds
  the unfenced fallback: raw markdown carrying at least one top-level `## `
  heading is accepted as the document. Prose without headings still degrades
  to `(None, False)`, so the frozen extractor contract is untouched.
- **Compact approved-plan handoff.** `distill_approved_plan` now caps
  Requirements: lines longer than 400 chars are dropped and the section is
  limited to 40 lines (`_DISTILL_MAX_REQ_LINE_CHARS` /
  `_DISTILL_MAX_REQ_LINES`), and file-inspection protocol artifacts
  (`<read_request>`, `read_workspace_slice`, `<file_inspection_tools>`)
  count as noise. Long reconnaissance conversations no longer bloat the
  Stage-1 prompt with 15k+ chars of chatter; the T50 shape pins are
  unchanged.
- **Honest stage progress.** `compileProject()` renders a live checklist
  (Stage 1 Architecture / Stage 2 Task Plan / Stage 3 Red Tests, built in
  an isolated worktree), marks all stages `[ OK ]` on success, and maps
  `stage N` error prefixes to per-stage recovery guidance. No new routes,
  no streaming - the server still runs the stages synchronously in one
  POST. The frozen JS pins (`chatHistory.map`, `m.role + ": " + m.content`,
  `.join("\n")`, `studioMode === "plan"`, `approvedPlanMessages.map`, and
  the exactly-two `chatHistory = []` occurrences) are preserved.

### 14.13 Vision baseline: BASE_VISION.md guide, format contract & drift-proof saves (T58)

- **Committed baseline guide.** `BASE_VISION.md` joins the repo as the
  human-readable baseline for every project's private, git-ignored
  VISION.md: a plain-language walkthrough of the four canonical
  sections, a deterministic **Format Contract** section that mirrors
  `architect_compiler.VISION_FORMAT_GUIDE` verbatim (test-enforced
  doc↔code sync), and a complete parser-valid worked example.
- **Drift-proof normalization.** `normalize_vision_md(raw_md)` is a
  pure repair pass for small-model output: numbered/deep canonical
  headings (`## 1. Core Purpose`, `### Core Purpose`) normalize to the
  canonical `## <section>` shape, checkbox markers (`* [ ]`, `-[x]`)
  canonicalize, a missing `# Project Vision` title is added, and body
  prose is never rewritten. It returns the rendered canonical document
  only when all four sections validate with at least one ship
  criterion, else `None`. `generate_vision_md` parses the normalized
  reply (template fallback unchanged) and its prompt carries the
  format contract; the dashboard `<vision_update>` save seam writes
  `normalize_vision_md(update) or update` — an unrepairable payload
  falls back to the raw text, preserving every frozen T53 save pin.
- **Full four-section onboarding.** `studio_context_block` keeps the
  verbatim `MISSING_VISION_BLOCK` untouched and appends
  `VISION_ONBOARDING_GUIDE` (plain-language questions for all four
  sections) plus the format contract; the existing-vision branch
  carries the format contract after the protocol clause, so every
  conversational update is parser-valid.
- **Seeded-draft confirmation.** When the vision still carries
  bootstrap placeholders (`_VISION_SEED_MARKERS`, synced with
  `_fallback_vision_sections`/`_render_vision_md`), the
  `<seeded_vision>` cue asks the Architect to confirm or refine each
  section with the user before building. `bootstrap_vision_md` itself
  stays deterministic (frozen three-reply iterators intact).
- **Bounds.** Guidance tails are headroom-aware: they ride only when
  the frozen bounded-test formula leaves room beside the T51 tools
  block (`_CHAT_TOOLS_RESERVE`), and a tight workspace degrades to the
  verbatim T53/T47 shapes; the final `boa.clip` bound and the T54
  proportional scaling are unchanged.

### 14.14 Implicit product needs & universal accessibility expander (T59)

- **Base-layer accessibility rule.** `BASE_ARCHITECTURE.md` §10 makes
  the universal accessibility, screen-reader, and ergonomics baseline a
  default for every generated program (GUI/web/PWA/CLI): semantic
  landmarks and logical headings, natural conversational control labels
  (e.g. "High contrast mode, off" — never raw IDs or snake_case),
  `alt`/`aria-hidden` discipline, `aria-live` status announcements,
  >=16px defaults with a high-contrast toggle, >=44x44px spaced
  targets, full keyboard navigation, reduced-motion respect, and CLI
  `--help`/`NO_COLOR` ergonomics — shipped automatically even when the
  user never mentions accessibility, unless the project's VISION.md
  Explicit Non-Goals exclude it.
- **Implicit needs inference.** `architect_compiler.infer_implicit_product_needs(goal_text, vision_md, chat_fn)` returns the
  table-stakes needs the user never stated across four categories
  (`IMPLICIT_NEED_CATEGORIES`: lifecycle/navigation, end-to-end
  interactive wiring, state persistence/recovery, universal
  accessibility). `chat_fn` is the injectable JSON LLM seam; malformed
  replies and exceptions degrade to a deterministic archetype fallback
  (game/CLI/form goal keywords), and a VISION.md Explicit Non-Goal
  mentioning a category's triggers empties that whole category
  (scope-guard `_vision_section_body` precedent).
- **Stage injection.** `compile_project` computes the needs once
  (transcript goal + target VISION.md) and passes them to every
  builder call; each Stage 1-3 prompt carries an
  `<implicit_product_needs>` block plus its enforcement sentence
  (design-for-every-item, at-least-one-ticket-per-category,
  failing-first-red-tests-before-implementation). Builders
  self-derive when `implicit_needs=None`, so standalone calls stay
  complete. `ARCHITECT_SYSTEM_PROMPT` gains one plain-English cue —
  inserted strictly between the discovery and consensus paragraphs —
  to confirm the inferred behaviors and accessibility defaults with
  the user before locking the plan; every frozen framing/ordering pin
  is untouched.
- **Static UI audit.** `write_guard.audit_ui_accessibility_and_wiring(html_text)` is a pure, never-raising
  regex audit of generated UI text: unlabelled buttons, `<img>` without
  `alt`, code-like `aria-label` values (snake_case/camelCase/SCREAMING),
  dead buttons (no onclick/data-action/form/submit wiring), and
  sub-12px font sizes. It ships as a public API with no runtime call
  site this ticket (dashboard.py intentionally untouched); prompt-level
  enforcement keeps the frozen validators unchanged.

### 14.15 Visual UX/UI Design, Aesthetic Craft, High-FPS Responsiveness & Resilience/Storage Baseline (Ticket T60)

Every compiled project ships visual design, snappy-feel performance, and
bounded-storage resilience defaults even when the user never mentions them.

- **BASE_ARCHITECTURE.md §11-§13 (base layer).** §11 mandates the 60-30-10
  palette (`:root` tokens), layered depth + 8pt spatial rhythm, Jakob's Law
  conventions, Fitts's Law reach/spacing/zero-shift ergonomics, cognitive-load
  safe defaults, unmistakable selection + forgiving controls, and the
  universal domain & operational profile matrix (browser/desktop/TUI,
  mobile, games, server CLI/DevOps, compliance, data entry, research -
  preserving package.json/Cargo.toml/*.csproj/project.godot/pyproject.toml
  stacks). §12 mandates the < 100ms interaction budget, instant shell
  launch, in-memory + async persistence, rAF/deltaTime high-FPS loops, and
  GPU-composited batching/teardown. §13 mandates compact delta/event
  history, retention caps, atomic writes + corrupted-state recovery,
  timeout/offline degradation, and local data ownership with export/reset.
- **synthesize_ui_design_spec (architect_compiler.py).** Deterministic
  UI_DESIGN_PRESETS (game: tactile low-glare board aesthetics; utility: calm
  structured card workspace) plus domain-tailored operational notes;
  headless CLI/DevOps/backend/research goals and VISION.md Explicit
  Non-Goals (visual design / ui design / design system / theme / aesthetic /
  palette / visual style) return None; the chat_fn JSON seam is used
  verbatim when well-formed and degrades to the deterministic preset
  otherwise; implicit_needs tailors accessibility / snappy-feel notes only.
- **infer_implicit_product_needs extension.** IMPLICIT_NEED_CATEGORIES gains
  snappy_responsiveness (§12 items) and domain_operational_defaults (§11
  matrix: stack-preservation + out-of-the-box baselines for every goal, plus
  seven domain-tailored profiles); state_persistence_and_recovery gains the
  §13 bounded-storage/resilience items.
- **Stage 1-3 injection.** compile_project synthesizes the spec once
  (transcript goal + target VISION.md) and passes it to all four builder
  call sites; builders self-derive when ui_design_spec=None. Each stage
  gains an enforcement rule (design for the spec / at least one dedicated
  polish ticket / red-test tokens, focus styling, and §12 patterns).
  ARCHITECT_SYSTEM_PROMPT gains the visual-style/snappy pre-lock
  confirmation cue (frozen framing pins untouched).
- **write_guard audits.** audit_ui_design_coherence (:root tokens, focus
  styling, inline-style sprawl, viewport meta, template leaks),
  audit_runtime_performance_patterns (timer leaks, hardcoded 16ms loops,
  sync XHR, transition:all / top-left-width-height animations, game-engine
  per-frame churn, blocking sleeps inside frame loops), and
  audit_generated_ui_and_perf routing (.html/.htm -> all three audits;
  .css -> coherence + perf; .js/.ts/.cs/.cpp/.h/.gd/.py -> perf; anything
  else -> none). Pure regex, never raises; public APIs with no runtime call
  site this ticket (dashboard.py intentionally untouched).

### 14.16 Stage-3 red-phase collection for brand-new modules (Ticket T63)

A compiled project's Red phase must collect cleanly before any
implementation exists: Stage 3 of `compile_project` pre-checks the
generated `tests/test_*.py` modules with `cfg.verify.sanity_collect_cmd`
(via the `run_cmd` seam), and every compiled ticket's `verify_cmd`
re-runs pytest against them. When a red test imports a module the
manifest declares in `scope_files` but that is not on disk yet (the
normal brand-new-module case), collection dies with
`ModuleNotFoundError` and the whole suite is reverted - even though the
red tests are perfectly valid. T63 adds two complementary layers:

- **Lazy-import prompt rule (`build_tests_prompt`).** A fourth rules
  bullet tells the model: when a module is brand-new (not yet listed in
  `<repo_map>`), import it inside the `test_*()` functions rather than
  at module top level, so `pytest --collect-only` collects cleanly in
  the Red phase before the implementation exists. Additive only - every
  frozen prompt pin stays intact and the builder remains deterministic.
- **Stub guard (`_brand_new_scope_stubs` + try/finally).** Before the
  Stage-3 collect call, a private helper creates temporary empty stub
  files for exactly the brand-new scope paths: `.py` files, not under
  `tests/`, not already on disk, and not escaping the compile target
  (`Path.resolve()` + `is_relative_to`). The `run_cmd` call is wrapped
  in `try`/`finally`: every stub is unlinked (`missing_ok=True`) before
  the compile returns, win or lose. The existing revert-on-`rc != 0`
  logic is untouched, and real failures still fail - an import of a
  module NOT in `scope_files` (or a syntax error in a generated test)
  still breaks collection / Stage-3 validation exactly as before, with
  no stub debris left behind. `compile_project_continuation` delegates
  to `compile_project`, so one change covers both compile paths.
- **Accepted limitation.** A nested brand-new module (e.g. `pkg/mod.py`
  whose `pkg/` does not exist yet) gets its parent directory created;
  the stub file is removed afterwards but an empty parent directory may
  transiently remain in the compile target (git does not track empty
  directories, and removing them would add trace-uncovered lines to the
  §7 coverage gate for negligible benefit).
- **Suite.** `tests/test_stage3_new_module_collect.py` (8 tests): A
  prompt-rule pins (`brand-new` / `<repo_map>` / `inside the test_*()` /
  `--collect-only`), B determinism guard, C fake-run stub lifecycle
  (stub present and empty during collect, gone after), D real-collect
  integration (`sys.executable -m pytest --collect-only -q`), E
  unknown-module import still fails Stage 3 with revert + no stub
  debris, F existing scope file never stubbed or clobbered, G skip
  branches (`tests/`, non-`.py`, target-escaping), H syntax-error path
  leaves no stub debris.

### 14.17 Stage-3 import hardening & the global thermal guard (Ticket T64)

Importing and continuing existing projects exposed three Stage-3 edge
cases plus one invariant gap; T64 closes all of them in
`architect_compiler.py` / `dashboard.py`:

- **Stage-3 one-shot format-repair retry.** Mirroring the T56 §14.10
  heading repair: when `extract_file_blocks(raw)` returns `{}` - a model
  that wrapped the tests in markdown code fences instead of
  `<file path="tests/test_xxx.py">...</file>` XML blocks - Stage 3 runs
  exactly one corrective re-ask carrying the verbatim output contract
  ("Output ONLY `<file path=\"tests/test_xxx.py\">...</file>` XML blocks
  (no markdown fences)."). A seam failure degrades to the original
  errors (the T56 best-effort pattern).
- **Existing-tests continuation fallback.** When `existing_context` is
  present and Stage 3 still produced no `<file>` blocks after the retry,
  `_existing_suite_collect_ok` collects the `tests/test_*.py` paths
  referenced by the manifest's ticket `verify_cmd` commands that already
  exist on disk; when they pass `--collect-only` (via the `run_cmd`
  seam) the suite is preserved untouched and the compile succeeds
  (`written` unchanged - the preserved tests were not written by this
  compile). No referenced test on disk, or a failing collection, falls
  through to the original Stage-3 failure. The fallback deliberately
  skips the T63 stub guard: an existing suite is expected to collect
  as-is.
- **Stage-3 one-shot `validate_test_source` repair retry.** Hygiene or
  safety findings (`hardcoded root path literal`, `sleep()` calls,
  secret tokens) go back to the model verbatim (exact per-file error
  strings + tmp_path/concatenation guidance) in one corrective re-ask;
  retry blocks are accepted only for the offending paths and only when
  they re-validate cleanly. Still-offending files fail exactly as
  before.
- **Clean AST repo map.** `build_repo_map` excludes
  `_REPO_MAP_EXCLUDE_DIRS` (`.git`, `.harness_backups`, `.venv`, `venv`,
  `env`, `__pycache__`, `node_modules`, `.pytest_cache`,
  `.mypy_cache`) at every depth, so an imported project's local `.venv`
  never drowns `<repo_map>` in third-party site-packages symbols.
- **All-sentinel self-target detection.** `detect_harness_self_target`
  requires ALL three sentinel modules (§13.3 amendment) - an external
  project that happens to share a helper module like `boa.py` is never
  misclassified as a self-upgrade.
- **Global thermal guard.** `compile_project` routes all six Stage 1-3
  / retry chat calls through a local `_chat` wrapper that runs
  `_guard_thermal(cfg)` first (module-level injectable `thermal_guard`
  seam, `None` -> lazily resolved `harness.thermal_guard`), and
  `dashboard._planner_chat_completion` - the single chokepoint every
  dashboard LLM call funnels through (Studio brainstorming,
  `<read_request>` rounds, `architect_compile`, scope expansion) - runs
  the module-level `harness.thermal_guard` seam before each call. Every
  LLM call therefore respects the §6.7 soft/hard limits;
  `tests/conftest.py` keeps unit tests strictly zero-sleep via an
  autouse no-op fixture.
- **Suite.** `tests/test_stage3_and_import_hardening.py` (10 tests): A
  format-repair recovery + verbatim-note pin, B fallback preservation +
  B2 no-vacuous-fire guards, C validate-repair rewrite + C2
  seam-failure degradation, D repo-map exclusions, E all-sentinel
  detection, F thermal recorders (compile ×4 calls, lazy harness arm,
  dashboard chokepoint). Sentinel-semantics amendments:
  `test_architecture_layers`, `test_fork_etiquette`,
  `test_prepare_target`, `test_studio_consensus`.

### 14.18 Incremental per-ticket checkpoints, sub-step commits & the seamless compile-to-queue handoff (Ticket T65)

A reboot or thermal stop mid-build used to lose every completed ticket's
progress: `commit_scope` staged only `scope_files`, so the `tasks.json`
done-status was never committed and the next ticket's `git reset --hard`
wiped it; decomposed sub-steps had zero intermediate commits, so a failed
sub-step leaked broken edits forward; and the compile-to-queue handoff
needed a second manual click while a stale `agent/compile-*` blueprint
branch could shadow the green `agent/overnight-*` build. T65 closes all
of them across `harness.py` / `architect_compiler.py` / `dashboard.py`:

- **Per-ticket checkpoint commits.** `harness.run_overnight_pass` (the
  overnight loop extracted from `main()`, behavior-identical) hands the
  live manifest through `execute_ticket` into `commit_scope`, which - on
  every verify-pass commit (pre-check shortcut, main pass, decomposition
  umbrella) - marks the ticket `done` with its clipped result summary,
  rewrites `wt_dir/tasks.json` atomically, and stages tasks.json in the
  SAME `git add` as the scope files. One atomic commit per ticket: an
  interruption can never lose completed ticket progress. The legacy
  frozen shape stays byte-identical when no manifest is handed through.
- **Sub-step checkpoint commits.** `_run_substeps` checkpoint-commits
  every passing sub-step immediately (`checkpoint: <id>_sN`) and rolls
  the worktree back (`git reset --hard HEAD` + `git clean -fd`) after a
  failing sub-step, so a retry never wipes earlier sub-steps' passing
  code (§16.2 amended).
- **Sanitized handoff artifacts.** `architect_compiler.sanitize_machine_facts`
  (write_guard hygiene patterns reused: home, Users and Windows path
  names collapse to the generic `user` token; secrets masked) runs on
  the generated `ARCHITECTURE.md` inside `compile_project` (the
  continuation path delegates) and on the approved-plan artifact at
  write time; `merge_completed_build` additionally sanitizes a legacy
  dirty artifact in place before the §15.4 hygiene gate, so a raw
  machine literal can never block a merge.
- **Branch preference + one-click queueing.** `_pick_build_branch`
  prefers the newest green `agent/overnight-*` branch and falls back to
  `agent/compile-*`/other `agent/*` branches (frozen compatibility);
  the dashboard `compileProject()` ok-branch auto-invokes
  `enqueueProject()`, so an approved compile is queued for
  `queue_runner` with zero extra clicks.

- **Suite.** `tests/test_incremental_checkpoints.py` (21 tests): A the
  overnight pass commits T1 + `tasks.json` (T1: done) before T2 runs and
  T1's commit/status survive T2's failing resets; `commit_scope` atomic
  done-flush + frozen-shape pin; B sub-step checkpoint commits + failure
  rollback; C `sanitize_machine_facts` + sanitized artifact/ARCHITECTURE
  + CLI-tool pin preserved; D branch preference with compile-only
  fallback, legacy artifact sanitized before the hygiene gate, JS
  auto-enqueue pin. Halt paths (stop_requested/cutoff), budget/stall
  decomposition passthrough, `main()` delegation and the sanitizer
  best-effort branches complete the trace-coverage set.
- **Coverage.** Native `_line_coverage_gate` re-run with the real
  runner: 100% of the 149 added executable lines covered, 0 missing.
- **Docs.** ARCHITECTURE.md §3.2 + §16.2 amended + §14.18 added;
  HARNESS_ARCHITECTURE.md §25 (this section); tasks.json T65 flipped
  pending -> done with the result note.

### 14.19 Universal Security/Observability/Migration/Portability Baseline + Periodic Full-Suite Regression Checkpoints (Ticket T67)

Four universal engineering baselines documented for every compiled
project, plus a periodic regression safety net for the overnight
loop - zero extra per-ticket overhead.

- **BASE_ARCHITECTURE.md §13-§16.** §13 extended with versioned
  state & non-destructive migrations (explicit integer
  `schema_version`, forward migration with safe defaults after a
  `.bak` backup, never resetting user progress); new §14
  Security-by-Default & Input/Path Trust Boundaries (DOM escaping /
  `textContent` over `innerHTML`, parameterized SQL only, subprocess
  argument lists - never `shell=True` with user strings, path
  validation against an allowed base (traversal / Zip-Slip), no
  `eval`/`exec`/`pickle.loads` on untrusted input, loopback-only
  binds); new §15 Graceful Observability & Structured Diagnostics
  (two-layer error reporting, bounded `<= 5 MB` secret-redacted log
  rotation, `/health` or `--doctor`/`--check` startup verification);
  new §16 Reproducible & Portable First-Run Packaging (`pathlib`,
  standard dependency manifest, startup external-binary checks with
  plain-English install hints). The compiler prompt section ranges
  are intentionally untouched (test-pinned); the new sections ride
  along in the injected BASE layer.
- **Static security baseline (`write_guard.py`).**
  `audit_security_baseline(source_text)` - pure regex heuristics
  (never raises, never mutates) - flags `shell=True` subprocess
  calls, `eval(` / `exec(` / `pickle.loads(` usage and wildcard
  `"0.0.0.0"` binds; `audit_generated_ui_and_perf` now routes
  `.py` files through the performance patterns **and** the security
  baseline (every other extension keeps its frozen routing).
- **Periodic full-suite checkpoints (`harness.py`).**
  `verify.full_suite_interval` (default `5`; `0`/missing key
  disables - hand-built fixture cfg dicts keep the frozen T65
  shape byte-identical) schedules baseline-diff full-suite
  checkpoints inside `run_overnight_pass` (§3.5.3 sibling): a
  pristine failure-key baseline at pass start, a
  `normalize_verify_cmd`-normalized (`FULL_SUITE_CMD`) full-suite
  re-run every N completed tickets and once at end of pass when
  tickets landed since the last checkpoint. Regressions print as
  `[checkpoint]` summary lines - committed tickets are never
  blocked or rolled back, and pre-existing reds (pending tickets'
  red-first suites) are baselined out.
- **Suite.** `tests/test_security_baseline_and_periodic_suite.py`
  (15 tests): A BASE §13/§14-§16 anchors; B the security audit
  (5 patterns + clean pass + never-raises + `.py`-only router
  wiring); C the config default/validation; D checkpoint timing
  (disabled without the key, every-Nth done ticket with exact
  baseline/checkpoint interleaving, end-of-pass remainder,
  baseline-red tolerance + commit survival, clean message, the
  normalization gate).
- **Coverage.** Native `_line_coverage_gate` with the real runner:
  100% of the 76 added executable lines in config.py/harness.py/
  write_guard.py covered, 0 missing.
- **Docs.** ARCHITECTURE.md §1 table + §2 schema/notes + §3.5.3
  amended + §14.19 added; HARNESS_ARCHITECTURE.md §26 (this
  section); BASE_ARCHITECTURE.md §13 extended + §14-§16 added;
  tasks.json T67 flipped pending -> done with the result note.

## 15. v3.5 Safety Lock + Native Visual QA (tickets T35-T38)

### 15.1 Runtime Overwrite-Protection Safety Lock (`write_guard.py`, T35)

Before **any** function copies, backs up, merges, or overwrites files onto
disk - `architect_compiler.backup_existing_project`,
`dashboard.merge_completed_build`, `dashboard.rollback_last_merge`, the
`architect_custom_architecture` write branch, and
`write_guard.guarded_disk_copy` - the runtime safety lock
`write_guard.assert_write_guard_verified(root=None)` must pass:

1. **Dual runtime verification gate.** Both (a) a live `pytest` run of the
   overwrite-prevention suites (`tests/test_write_guard.py` +
   `tests/test_invariants.py`) finishing with `0` failed and `0` skipped,
   and (b) the in-process meta-test `verify_overwrite_tests(root)` - the
   overwrite suites exist, are non-empty, define real `test_*` functions,
   and every guarded disk-copy function's source still references the
   guard - must pass.
2. **Tamper-evident attestation cache.** A SHA-256 digest over the guarded
   runtime files (`write_guard.py`, `architect_compiler.py`,
   `dashboard.py`, `visual_qa.py`) plus both guard suites keys an
   in-memory attestation cache, so repeated writes inside one tree state
   stay fast. The instant any guarded runtime or test file changes, the
   digest changes and the cached entry becomes unreachable - the next disk
   write re-runs the full live verification automatically.
3. **Hard refusal & pop-up warning.** A failed gate raises
   `WriteGuardError` before a single byte touches disk. The dashboard
   routes `POST /api/merge`, `POST /api/merge/rollback`,
   `POST /api/architect/compile`, and
   `POST /api/architect/custom-architecture` translate `WriteGuardError`
   into HTTP `423` with
   `{"ok": false, "write_guard_blocked": true, "error": <detail>}`, and
   the page shows the prominent dismissible pop-up warning modal
   `#write-guard-modal` (plain language per §12) blocking disk saves until
   the problem is fixed.

The live pytest runner (`_run_pytest_guard_suites` / `_run_subprocess`)
and the attestation cache (`_ATTESTATION_CACHE`) are module-level seams;
`tests/conftest.py` keeps the suite hermetic with an autouse stub so no
test ever spawns a nested pytest.

### 15.2 Native `visual_qa.py` Local-VLM Browser Pilot (T36)

`visual_qa.py` is 100% Python stdlib - no third-party browser libraries
(no Playwright, no Selenium). `run_visual_qa(cfg, root, url,
browser_driver, vision_chat, stop_event, max_steps)` walks every tab and
interactive feature of the target GUI (Monitor KPIs, Finished Builds,
Morning Report, Your Tasks, Project Queue, Advanced settings, Architect
Studio chat, Project Rules, Build controls), capturing a live PNG
screenshot plus the bounding-box `(x, y)` of every clicked/inspected
control.

- **Drivers (dependency-injected).** `CdpBrowserDriver` connects natively
  to a local Chromium/Chrome over the Chrome DevTools Protocol using
  `urllib.request` plus a raw `socket` WebSocket client (masked client
  frames, unmasked server frames, `ws://` handshake); `OsToolsDriver`
  falls back to native OS screenshot/input tools (`scrot`/`grim`/`import`
  + `xdotool`/`ydotool`). Both accept an injected `run_cmd` seam.
- **Local-VLM evaluation.** Each step sends the screenshot as an
  OpenAI-compatible vision content block
  (`data:image/png;base64,...`) plus visible-element metadata to the local
  `visual_qa` VLM (`Qwen3-VL-30B-A3B` by default; `Qwen3-VL-8B` /
  `Qwen2.5-VL-7B` supported); when image blocks are rejected the step
  automatically retries text-only with the DOM metadata. Endpoint
  resolution prefers `roles.visual_qa`, falls back to
  `planner_and_triage`, and honors `single_model_mode`. The role swaps
  cleanly into VRAM via `server_ctl.ensure_server(cfg, "visual_qa")`.
- **Live state + report.** Progress persists atomically into
  `.harness_visual_qa.json` (served by `GET /api/visual-qa/state`) so the
  dashboard streams each step in real time; findings are formatted into a
  copy-pasteable `CLINE_PROMPT`-formatted UX/UI remediation prompt written
  to `VISUAL_QA_REPORT.md` and the state file's `prompt` field.

### 15.3 GUI Tester & UX Advisor tab (`dashboard.py`, T37)

The page gains a third top-level tab **GUI Tester** beside Monitor and
Architect Studio (§12 non-technical UX rules), giving the live screenshot
walkthrough full screen width:

- **"Test GUI Live"** button (`POST /api/visual-qa/run`, daemon-threaded)
  and **"Stop Test"** control (`POST /api/visual-qa/stop`).
- **Live Visual Walkthrough Window (`#visual-qa-viewport`):** the live
  screenshot `<img>` (`#visual-qa-screenshot`, refreshed from
  `GET /api/visual-qa/state`), the animated cursor marker
  (`#visual-qa-cursor`) positioned at the model's current `(x, y)` click
  coordinates, and the live step caption (`#visual-qa-caption`, e.g.
  *"Step 4/9: Clicking 'Architect Studio'..."*).
- **UX Prompt Output Box (`#visual-qa-prompt-box`):** a clean, scrollable
  readonly `<textarea>` showing the generated `CLINE_PROMPT`-formatted
  UX/UI improvement prompt, with one-click **"Copy Prompt"** and
  **"Send to Architect Studio"** buttons (the latter switches to the
  Studio tab and pre-fills `#chat-input`). Since v3.6 (§17.2) the box also
  carries **"Copy Next-Step Prompt"** and **"Send to Expand Scope"**
  handoff buttons shared with `#morning-prompt-box`.

### 15.4 Repository Hygiene Scan (`write_guard.py`, T45)

`write_guard.check_repo_hygiene(root=None)` is the repo-wide raw
machine-fact scanner behind the merge gate and the Monitor hygiene
button:

- **Single source of truth.** `HYGIENE_HOME_RE`, `HYGIENE_USERS_RE`,
  `HYGIENE_WINDOWS_RE` and `HYGIENE_SECRET_RES` (the `sk-` / `ghp_` /
  `AIza` token shapes), plus `HYGIENE_GENERIC_NAMES` (placeholder names
  like `user` or `x` that never identify a real machine) and
  `HYGIENE_PROMPT_KEYWORDS` (instructional phrases whose lines are
  documentation, not fixtures), are defined once in `write_guard.py`.
  The path patterns are assembled from fragments so the scanner source
  itself stays §6.2-clean.
- **Scan semantics.** Every `.py`/`.md` file under the root (venv,
  cache, worktree and backup directories pruned) is line-scanned; a
  finding is `(file, line, kind, masked_text)` with kinds `home` /
  `users` / `windows` / `secret`. `mask_secret()` keeps only the token
  prefix plus two body characters, so a raw secret never appears in a
  report, log, or HTTP response.
- **Merge gate.** `dashboard.merge_completed_build` runs the scan on
  the merge target after the §15.1 lock and raises `WriteGuardError`
  on any finding - `POST /api/merge` therefore answers `423` with
  `{"ok": false, "write_guard_blocked": true, "error": <masked detail>}`
  and the page shows the dismissible warning modal.
- **Monitor surface.** `GET /api/hygiene` returns
  `{"ok": bool, "count": n, "findings": [...]}` (masked, capped at 50)
  and the Finished Builds card gains a **Check repo hygiene** button
  (`#hygiene-output`, `checkRepoHygiene()`, catalog key `check_hygiene`
  in en/de/es).

**Synthetic test fixtures (T46).** `validate_test_source` additionally
rejects raw secret-token literals in generated tests (the error masks
the token and instructs synthetic construction, e.g. `"sk-" + "a" * 20`),
and its root-path message now points at concatenation instead. The
shared `find_hygiene_literals(src)` helper - built on the
`write_guard.HYGIENE_*` patterns, generic-name set and prompt-keyword
exclusion - powers both the compiler gate and the append-only invariant
`test_test_files_do_not_contain_raw_hygiene_fixtures`, which AST-scans
every string literal of every `tests/test_*.py` file, so neither human
commits nor expansion waves can self-trigger `check_repo_hygiene`. The
strict stage-3 root-path rule (any `/home/`, `/Users/`, `~`,
drive-letter literal) remains in force for generated tests on top of
this.

## 16. v3.6 Autonomous Expansion Lifecycle + Context Budget (tickets T39-T40)

### 16.1 The 5-stage expansion lifecycle (`harness.py`, T39)

`maybe_expand_scope` is no longer a deferred stub: it delegates to
`run_expansion_round(cfg, wt_dir, manifest_data, round_num)`, which walks
the explicit lifecycle `EXPANSION_LIFECYCLE = ("plan", "review", "act",
"test", "review_tests")` and returns the list of tickets added to the
runtime manifest (empty on saturation, cutoff, `rounds_max`, or
`polish_only`). The §4 residency/VRAM rules still bind stages 1-3.

- **Stage 1 - Plan (`plan_expansion`):** the planner (single residency
  window) drafts `EXPANSION_ROADMAP.md` in the worktree plus the next
  milestone tickets continuing the `^T\d+$` id sequence; each ticket
  carries explicit acceptance criteria and a `test_count` capped at
  **8-12 tests**. A `{"done_expanding": true}` verdict - or an
  unavailable planner - saturates the round (no scope is ever expanded on
  planner error).
- **Stage 2 - Review (`validate_expansion_plan`):** deterministic gates
  first (unique/non-duplicate `^T\d+$` ids, non-overlapping
  `scope_files`, `verify_cmd` = pytest prefix + `tests/` path + `-q`
  suffix, legal acyclic `depends_on`), then a planner review-critique
  gate (`accept`/`revise`/`split`; a malformed critique falls back to the
  deterministic verdict alone). The **complexity cap** (test_count > 12
  or notes > 1200 chars, or a `split` critique) splits a bloated ticket
  into sequential **runtime-only** sub-steps (`<id>_s1..`, §16.2) attached
  under a `sub_steps` key - the manifest-visible id always stays
  `^T\d+$`, so `TICKET_ID_RE`/`TICKET_ID_SUFFIX_RE` are never relaxed.
- **Stage 3 - Act, red first (`commit_expansion_red_tests`):** complete
  `tests/test_*.py` suites are authored through the planner seam, pass
  `architect_compiler.validate_test_source` (AST hygiene: real `test_*`
  functions, no `time.sleep(`, no hardcoded root paths), pass the
  `verify.sanity_collect_cmd` collect-only gate, and only then commit
  `test(expand-<round>): ...`. A gate failure reverts the files and
  aborts the round.
- **Stage 4 - Test (`run_expansion_ticket`):** every ticket executes in
  **its own isolated `git worktree`** on branch `agent/expand-<round>-<id>`
  through the standard `execute_ticket` flow (zero skips enforced by
  `boa.parse_verify_output` + `verify.zero_skip_patterns`; tickets with
  `sub_steps` run through the §16.2 sub-step runner instead). Green
  tickets merge back with `git merge --no-ff`; a stalled ticket's branch
  and worktree are discarded, so a reset can never dirty earlier green
  commits. The round's `expansion_round_<N>_base` checkpoint (git SHA of
  HEAD at round start) is recorded in `.harness_expansion.json` and
  traced into `MORNING_REPORT.md`.
- **Stage 5 - Review-Tests (`review_expansion_tests`):** AST + pytest
  verification that every new public function in the round's
  `scope_files` is exercised by some test source, that no test carries a
  trivial `assert True`, and that the scoped verifies report **0
  skipped**. Failures trigger exactly **one targeted test-hardening
  retry** (the planner regenerates only the flagged test files); the
  remaining issues are recorded in the ticket result either way.

The full 5-stage trace (plan/review/act/test/review_tests outcomes,
checkpoint SHA, added tickets) is appended live to `MORNING_REPORT.md`
during the round and rendered again by `write_morning_report` (§17.2).
The `main()` loop passes an incrementing round number and breaks on an
empty result (saturation or `rounds_max`).

### 16.2 Glimmer context budget + surgical sub-step decomposition (T40)

- `config.escalation.max_implementer_tokens` (default **16000**, validated
  `int >= 1`) is the per-prompt context budget for the small-context
  implementer role; `boa.estimate_token_count(text)` is the pure
  `ceil(len/4)` estimator and `harness.estimate_prompt_tokens(prompt,
  scope_files=None, root=None)` adds on-disk scope-file sizes.
- **Triggers:** (a) before any implementer token is spent, when the built
  ticket prompt estimate exceeds the budget; (b) when a ticket stalls -
  the first temperature exhausts with zero passing progress.
- **Decomposition (`decompose_ticket`):** the planner (Qwen4, 327K)
  returns strict JSON `{"sub_steps": [{"id": "<T\\d+_s\\d+>",
  "instruction": ..., "files": [...], "line_range": ...}]}`. Ids must
  match `harness.SUBSTEP_ID_RE = ^T\d+_s\d+$` sequentially from `_s1` and
  `files` must be a subset of the ticket `scope_files`; any malformed
  verdict returns `None` and the normal escalation flow continues.
- **Execution (`build_substep_prompt` + `_run_substeps`):** sub-steps run
  **sequentially**, passing the implementer **only** the sub-step's files
  and the exact instruction/line-range slice (never the full scope dump).
  Every passing sub-step is checkpoint-committed immediately
  (`checkpoint: <id>_sN`, T65 §14.18) and a failing sub-step rolls the
  worktree back to the last checkpoint (`git reset --hard HEAD` +
  `git clean -fd`), so a retry never wipes earlier sub-steps' passing
  code. After the last sub-step the ticket's **full `verify_cmd` runs
  once** so the overarching suite stays green; the result flows through
  the normal commit path. Sub-steps are runtime-only units: they never
  enter `tasks.json`, and stage-2 splits (§16.1) reuse the same runner.

## 17. v3.6 Scope-Expansion Handoff + i18n + Telemetry (tickets T41-T43)

### 17.1 Interactive scope expansion (`architect_compiler.py` + `dashboard.py`, T41)

`architect_compiler.expand_architecture_scope(target_dir, feature_ideas,
chat, run_cmd=None, force_override=False)` grows an existing project's scope on demand, under
every §11.5/§12/§15.1 rule:

1. `prepare_target` isolates the target in a `git worktree` (§10.2) - the
   source checkout is never written directly;
2. `backup_existing_project` snapshots `ARCHITECTURE.md`/`tasks.json`/
   `tests/` behind the §15.1 write guard (a failed gate raises
   `WriteGuardError` before any byte moves);
3. the injected `chat` seam proposes the expanded `ARCHITECTURE.md` +
   `tasks.json` (continuing the id sequence) from the existing context +
   repo map + the user's feature ideas;
4. output passes `validate_architecture_md` / `validate_project_manifest`
   / `validate_test_source` (for any `tests/` blocks), is committed on
   the workflow branch (`commit_workflow_branch`) and merged back
   (`merge_workflow_branch --no-ff`), then the worktree is removed.

The dashboard exposes `POST /api/architect/expand-scope` (400 on a
missing `target_path`/`ideas`, **423** `{ok:false, write_guard_blocked:
true}` on a guard refusal, 502 on seam failure) and the Studio tab gains
an **Expand Project Scope** card (`#expand-scope-input`,
`#expand-scope-target`, `#expand-scope-btn`, `#expand-scope-output`).

Since T53 (§14.8), the expansion is vision-guided: when the target
carries a VISION.md, `evaluate_scope_alignment` gates the proposal
BEFORE any side effect (an out-of-scope idea returns `scope_blocked` with
a lean alternative unless `force_override=True`), the prompt carries
`<project_vision>` + lessons + completed tickets, and fully checked v1.0
ship criteria surface as `v1_ready`.

### 17.2 Morning report + next-step prompt handoff (`harness.py` + `dashboard.py`, T41)

`harness.write_morning_report(cfg, wt_dir, manifest_data, branch)` (called
by `main()` after `run_morning_triage`) writes `MORNING_REPORT.md` with:

- **Run Summary** - done/blocked/skipped counts and per-ticket results;
- **Expansion Rounds** - the §16.1 5-stage trace and the
  `expansion_round_<N>_base` checkpoint SHAs from `.harness_expansion.json`;
- **Next-Step Upgrade & Polish Prompt** - a `CLINE_PROMPT`-structured
  handoff generated by `planner_and_triage`, categorized across *Code
  Improvements & Refactoring*, *Intuitively Missed Features*, and *Visual
  & General UX Polish*, capped at **3-5 high-impact items**, skipping
  already-`done` tickets and `LESSONS.md`-rejected approaches. A planner
  outage falls back to a deterministic prompt built from the blocked
  tickets (or one generic polish item).

`GET /api/morning-prompt` serves `extract_next_step_prompt(report)`
(200 `{"prompt": ""}` when no report exists); the Morning Report card
gains `#morning-prompt-box` plus **"Copy Next-Step Prompt"** and **"Send
to Expand Scope"** buttons - the same pair also lives on
`#visual-qa-prompt-box` - and "Send to Expand Scope" switches to the
Studio tab and pre-fills `#expand-scope-input`.

### 17.3 Pure-stdlib localization (`dashboard.py`, T42)

`dashboard.I18N_CATALOG` is a pure-stdlib `{en, de, es}` dictionary
embedded as JSON in the single `<script>` block (no external assets, no
new route). A header `#lang-select` drives `applyLanguage(lang)`, which
swaps the text of every `data-i18n` element (and `data-i18n-ph`
placeholders), keeps `statusLabel`/`roleLabel` catalog-aware with English
fallbacks, and persists the choice in `localStorage`. Every frozen DOM
id, every `onclick`/`getElementById` target, and the full §11.5 UI
integrity gate (one script block, registered route literals, live
loopback probes, no literal newlines in JS strings) are preserved.

### 17.4 Build-telemetry ledger (`harness.py` + `dashboard.py`, T43)

- `harness.record_ticket_telemetry(root, ticket_id, prompt_tokens,
  completion_tokens, elapsed_sec, gpu_temp)` accumulates per ticket and
  run into `.harness_analytics.json` (atomic, gitignored): cumulative
  prompt/completion tokens (pure `boa` estimator), average
  `tokens_per_sec`, wall-clock `elapsed_sec` (`time.monotonic`), and
  **peak GPU temperature** per ticket. `load_analytics(root)` reads it
  back (missing/corrupt file -> `{}`).
- `execute_ticket(cfg, wt_dir, ticket, telemetry=None)` accepts an
  **additive** optional `telemetry` dict - the frozen
  `(ok, detail, attempts)` positional contract is untouched - and
  `main()` records one ledger entry per ticket after each run.
- `GET /api/analytics` serves the ledger to the Monitor tab's **Build
  Telemetry** card (`#analytics-card` / `#analytics-grid`), which renders
  per-ticket and aggregate rows (tokens, tok/s, elapsed, peak °C).

## 18. Engine Quick-Presets, Local Discovery & Doctor Diagnostics (ticket T68)

- **One-click engine presets (`config.ENGINE_PRESETS` / `apply_engine_preset`).** Six named presets - `single_model_quickstart`, `ollama`, `lm_studio`, `llama_cpp`, `basalt_dual`, `strata_rocm` - deep-merge over the seed (or a supplied cfg) into a `load_config`-valid config; unknown names raise `ValueError`; the input cfg is never mutated. `roles_mode` (`"auto"` | `"manual"`, seed default `"manual"`) records how roles were assigned: `load_config` infers `"manual"` for raw payloads carrying hand-built `roles`, `"auto"` for fresh minimal setups, and honors any explicit value (invalid values fail validation). Presence-conditional validation keeps frozen hand-built cfg dicts byte-identical.
- **Local engine discovery (`config.discover_local_models`).** Data-only scan of `DISCOVERY_SEARCH_DIRS` (`~/ai/basalt`, `~/ai/strata`, `~/.basalt`, `~/.strata`; `*.cdx.json` / `CMakePresets.json` / malformed JSON ignored) plus bounded loopback probes of the `DISCOVERY_ENDPOINTS` registry (Ollama 11434, LM Studio 1234, llama.cpp 8080, Basalt/Strata 8080+8081; `/v1/models`, OpenAI `data` + Ollama `models` response shapes). The §1 charter is amended: discovery performs short-timeout loopback GETs through the injectable `probe` seam (default `_default_probe`, stdlib urllib) - the only network access `config.py` may perform. Never raises.
- **Dynamic per-ticket test caps (`config.compute_ticket_test_cap`).** From the active implementer role's `context_window`: ≤32768 → (3, 5), ≤65536 → (5, 8), above → (8, 12); missing/garbage → the conservative (3, 5). `compile_project` computes the cap once per compile (`architect_compiler._ticket_test_cap(cfg)`) and injects "Write N-M tests per new ticket." into the Stage-2 tasks and Stage-3 tests prompts; both builders default to `test_cap=None` (frozen prompt bytes unchanged without it).
- **Doctor diagnostics (`harness.run_doctor` / `harness.py --doctor`).** Seven checks - `python_version` (≥3.10), `venv_pytest`, `config_files`, `git_identity`, `llm_endpoints` (discovery probe), `target_configs` (stale queued-target configs missing `REQUIRED_ROLES`), `gui_tools` (native visual-QA drivers) - each ok/warn/fail with a plain-English detail; injected `run_cmd`/`probe_url`/`which` seams; never raises. `main()` scans argv for `--doctor` before any config load and exits 0/1. Mirrors BASE_ARCHITECTURE.md §15 (startup binary checks with install hints).
- **Dashboard System Setup + model endpoints.** `POST /api/doctor` (via the `_doctor_report` seam → `harness.run_doctor`; 502 on seam failure), `POST /api/models/discover` (optional `search_dirs` list of strings), `POST /api/models/apply-preset` (validates the preset name, falls back to seed defaults on a missing/corrupt config, rewrites the server-root `harness_config.json`). The Monitor Advanced drawer gains a **System Setup** card (`#doctor-btn` / `#doctor-output` / `checkSystemSetup()` + `doctor_*` i18n keys in en/de/es).
- **Root `setup.sh`.** POSIX `sh`, idempotent first-run bootstrap: Python ≥3.10 check, `.venv` + pytest, config seeding from the example, warn-only GPU detection (NVIDIA → `basalt_dual`/`ollama`/quickstart hint; AMD → `strata_rocm` hint), and a final `harness.py --doctor`. No machine facts; registered in §0 and the README quickstart.
- **Suite.** `tests/test_engine_presets_and_doctor.py` (22 tests, sections A-F: discovery registry/scan/probe attribution, preset validation + `roles_mode` inference, cap tiers + prompt injection + end-to-end compile scaling, doctor checks/CLI/routes/UI/`setup.sh`, plus green-phase coverage drivers for `_default_probe`, `_ticket_test_cap`, the `_doctor_report` seam, and the compile-prompt wiring). Grows `tests/test_repo_cleanup.py` with the `setup.sh` registration check.

## 19. Project Adoption, Stale-Config Guard, Bounded Docs Context & Readiness Score (ticket T69)

- **Zero-transcript adoption (`architect_compiler.adopt_existing_project`).** Adopts an existing project folder through the frozen continuation pipeline (prepare_target worktree on `agent/compile-*`, `backup_existing_project`, validators, merge) with an EMPTY transcript, so the target's existing artifacts drive the compile instead of a chat history. `_top_context_role(cfg)` reports the highest-context usable role (largest positive int `context_window`; `None` when none declares one) as `result["role"]`. The injected chat callable is the recording seam: tests capture every stage prompt.
- **Stale target-config guard (`architect_compiler.guard_stale_target_config`).** A target `harness_config.json` whose limits EXCEED the host config's (`backend.max_tickets_per_session`, `context.repo_map.max_chars`, `context.docs_max_chars`, `roles.<r>.context_window` for `REQUIRED_ROLES`) - or one that is not a JSON object / unreadable - is stale: backed up under `.harness_backups/harness_config.<stamp>.bak` and removed so the host config governs. Within-limit configs stay untouched; the guard never raises. `compile_project_continuation` runs it before `prepare_target`, so compile and adopt inherit it.
- **Bounded `<docs>` context.** `config.context.docs_max_chars` (8000, strict positive int, validated like `repo_map.max_chars`; mirrored in the example) caps a `<docs>` section assembled from the target's `docs/*.md` (sorted, joined). It rides `load_existing_context` (`docs_md`), `_existing_context_block` and `studio_context_block` ONLY when the target carries docs - doc-less targets keep byte-identical frozen output.
- **Project Readiness Score (`harness.score_project_health`).** Weighted components over the target checkout: pairing 30 (`tests/test_<name>.py` paired with a `<name>.py` source stem; vacuously full with no tests), `ast_hygiene` 30 (`ast.parse` ratio), `graph_integrity` 20 (bare-local + dotted imports resolve on disk; vacuously full), `gitignore` 20 (non-empty `.gitignore`). `deep=True` folds in a traced coverage signal via `_COVERAGE_SNIPPET`/`_COV_SENTINEL` through the target's own `.venv/bin/python` (`score = round(base * 0.8 + traced * 0.2)` when measurable; the base score stands otherwise). Missing target → `ok=False` with zeros; never raises.
- **Dashboard.** `POST /api/architect/adopt` (module-level `architect_adopt` seam; 400 missing/non-string target, 423 on `WriteGuardError`, 502 on seam failure) and `GET /api/health-score?target=` (server-root default; lazy `harness` import). The Studio tab gains `#adopt-btn`/`#adopt-output`/`adoptProject()`; the Monitor tab gains a **Project Readiness Score** card (`#readiness-score`/`refreshHealthScore()`); `adopt_*`/`readiness_*` i18n keys in en/de/es.
- **Suite.** `tests/test_adopt_and_health_score.py` (25 tests, sections A-G: adopt recording/merge/role reporting, guard limits + malformed/unreadable configs, docs cap config + block gating, scorecard components + deep fold with fake venv pythons, dashboard routes/seams/UI/i18n, continuation guard wiring, plus green-phase coverage drivers for the guard OSError branch, resolving dotted imports, subprocess/payload error folds, skip/zero-executable fold branches, and the `architect_adopt` seam body).

## 20. Studio Guide Sidekick, Strict TDD Prompt Generator & Seamless Blueprint Handoff (ticket T70)

Two-step TDD ticket (red a2c0492 → green). Three surfaces: an optional lightweight chat endpoint for Studio brainstorming, a deterministic strict Two-Step TDD prompt generator with a Studio route, and the seamless compile-to-queue blueprint handoff with an opt-in red-test merge bypass.

- **Studio guide sidekick (`config.py`).** `STUDIO_GUIDE_ROLE = "studio_guide"`, `STUDIO_GUIDE_MAX_CONTEXT = 32768` and the frozen template `STUDIO_GUIDE = {"managed_by_harness": False, "temperature": 0.2, "reasoning_effort": "low"}` (no `url`/`model` keys). `resolve_studio_guide(cfg, models=None)` resolves the guide ONLY in `roles_mode "auto"`: a configured role declaring a positive-int `context_window <= 32768` (the 2-4 GB class; role `url`, or `managed.port` → `http://127.0.0.1:<port>/v1/chat/completions`), else a discovered endpoint-sourced model of the same class (port parsed from `source: "endpoint:<engine>:<port>"`), merges into the template (`source: "role:<name>"` / the discovery source). Idle/missing discovery, `manual` mode or garbage input return `None` so the caller falls back to `planner_and_triage`; it never raises. The guide is an optional key only - `DEFAULT_CONFIG["roles"]` stays the frozen four-role set and `"studio_guide"` is NOT a seed role.
- **Strict TDD prompt generator (`architect_compiler.py`).** `build_strict_tdd_prompt(request, layers=None, read_results=None)` composes `_rules_block(layers)` + the T51 `file_tools_prompt_block()` + an optional bounded `<workspace_read_result>` block + the `<strict_tdd_request>` wrapper and mandates the `## RED Suite Design` / `## GREEN Plan` / `## Gates` sections - the heading shape `distill_approved_plan` renders as the Approved Plan Card, so the output is one-click handoff material. Garbage requests degrade to an empty request wrapper; the frozen `ARCHITECT_SYSTEM_PROMPT` substrings stay untouched.
- **Dashboard routes + JS.** `POST /api/architect/format-prompt` (module-level `architect_format_prompt` seam; 200/400/502/405, 423 on `WriteGuardError`) + the Studio's `#format-prompt-btn`/`#format-prompt-output`/`formatPrompt()` and `format_prompt_*` i18n (en/de/es). `POST /api/architect/handoff` (module-level `handoff_compiled_blueprint` seam; 200/400/502/405, 423 on `WriteGuardError`). `architect_chat_send` gains the T70 guide routing: with no explicit role, `studio_guide_endpoint(cfg)` → `_guide_chat_completion` when a guide resolves; the frozen planner path stays otherwise. The compile ok-branch invokes `handoffCompiledBlueprint()` (POST `/api/architect/handoff` with `project_path`/`branch`/`worktree_path`) BEFORE the dedupe-safe `enqueueProject()` - the approvePlan → approveAndBuild → compileProject one-click chain (T56 pins) stays frozen.
- **Blueprint auto-merge handoff (`dashboard.py`).** `merge_completed_build` grows the strictly opt-in `blueprint_bypass` payload flag: an explicit `True` records `gate: "bypassed"` and skips the Stage-3 test gate (the intentionally red blueprint tests never block); every other value keeps the frozen gate behaviour. `handoff_compiled_blueprint(payload, run_cmd=None, root=None)` sanitizes machine facts in the worktree's `.harness_approved_plan.md` + `ARCHITECTURE.md` (committing on the agent branch), merges with the bypass, removes the compile worktree (`git worktree remove --force`, recorded through `run_cmd`), appends the queue entry (`append_queue_entry`, dedupe-safe) and spawns the runner (`spawn_queue_runner`); the merge backup stays intact. Bad payloads (non-dict, missing/invalid/non-directory `project_path`) return `{"ok": False, ...}` - it never raises.
- **Suite.** `tests/test_studio_guide_and_blueprint_handoff.py` (29 tests, sections A-E: resolver shapes/sources/idle-manual-garbage, prompt generator shape/read-results/plan-card compat, format-prompt route+UI+seam, the re-frozen approve-chain pins + handoff call-order + one-click regression, bypass opt-in + handoff sanitize/merge/worktree/queue/spawn + route + never-raises, plus green-phase coverage drivers for the guide seams, chat routing/read-loop, route 423 branches and the handoff failure folds).

## 21. Cline-Style Chunked File Reading & Surgical Search/Replace Patch Editing (ticket T71)

Two-step TDD ticket (red fa64cd3 → green). Three surfaces: a deterministic `<edit>` search/replace patch format with strict safety invariants, chunked line-window prompts for oversized scope files, and bounded markdown section slicing for Studio chat + Stage-1 continuation on large existing repositories.

- **`<edit>` search/replace patches (`harness.py`).** `EDIT_BLOCK_RE` parses `<edit path="relative/path.py"><search>exact existing lines</search><replace>updated lines</replace></edit>` alongside the frozen `<file path="...">` full-file blocks inside `apply_file_blocks(wt_dir, response_text, allowed_files, problems_out=None)` (the additive kwarg keeps the frozen 3-arg call shape + return type). Per-block invariants: path must be in `allowed_files` and strictly resolve inside `wt_dir` (silent skip, mirroring the frozen file-block guards); search/replace payloads normalize away exactly one leading/trailing newline; the search must then match **uniquely** in the target (0 matches → "search text not found" problem, >1 → "matches N locations (ambiguous)" problem, empty search → "search block is empty" problem - plain-English strings ride `problems_out` and are folded into the retry error by `execute_ticket` / `_run_substeps`). Edits apply sequentially to a per-file in-memory buffer (a later search may match an earlier replace); any rejection discards that file's whole buffer (per-file atomicity - other files still write); `.py` buffers pass `boa.syntax_gate` and `.json` buffers `json.loads` **before** `atomic_write` (a broken patch is reverted, the file on disk is never corrupted); no-op patches (buffer == original) are rejected with a "made no change" problem.
- **Chunked line-window prompts (`harness.py`).** `CHUNK_LINE_THRESHOLD = 400` / `CHUNK_CONTEXT_MARGIN = 60` / `_chunk_threshold(cfg)` (optional positive-int `context.chunk_lines` override, frozen default 400 - no `config.py` edit). When a target file in `scope_files` already exists and exceeds the threshold, `build_ticket_prompt` / `build_substep_prompt` render it as `<file path="x" lines="S-E">` with `N| line` windows (head window `1..threshold`; a sub-step numeric `line_range` refines to `[A-60, B+60]` clamped) plus an `L<n>: def/class` symbol index from stdlib `ast` (`_symbol_index`, top-level only, degrades to no index on broken source) - and the system prompt gains `CHUNKED_EDIT_INSTRUCTION`, mandating compact `<edit>` hunks instead of regenerating unchanged lines. The `lines=` attribute keeps `FILE_BLOCK_RE` (which requires `>` directly after the path value) from ever matching a chunked window, so an echoed window can never be misapplied as a full-file write. New files (`# New file`) and files at/below the threshold keep the byte-frozen full-blob output (small-file `line_range` keeps the frozen `range_hint`), so every existing prompt pin holds.
- **Studio & continuation section slicing (`architect_compiler.py`).** `CHUNK_LINE_THRESHOLD = 400` + `chunked_section_slice(text, threshold=None)`: at/below the threshold the text is returned verbatim (byte-identical, so every small-repo pin holds); above it the doc becomes an `<architecture_index>` heading index (`L<n>: heading`) plus the first 40 lines (`_SECTION_SLICE_LINES`) of each `## ` section (plus any preamble) with an explicit "... [section continues: N more lines omitted ...]" truncation marker. `studio_context_block` feeds the slice through the existing `_section_clip(_STUDIO_ARCH_CLIP)` path (T54 proportional scaling intact), and `compile_project_continuation` copies `existing_ctx` (never mutates the source) and slices an oversized `architecture_md` before `compile_project`, so Stage 1 never exhausts context on large existing repositories.
- **Suite.** `tests/test_chunked_editing.py` (36 tests, sections A-E): A `<edit>` patching (unique apply, zero/ambiguous/empty rejection, traversal + scope guards, sequential multi-edit buffer, per-file atomicity, syntax/JSON pre-write gates, non-.py passthrough, mixed `<file>`+`<edit>` responses, frozen 3-arg shape, whitespace normalization), B chunked windows (head/range windows, threshold override, symbol index, frozen small/new-file output, frozen substep minimal-slice mirror), C studio/continuation slicing (verbatim small, index+marker large, no-headings doc, budget respect, real-git continuation), D backward compatibility (`<file>`-only + fenced-fallback mirror, `execute_ticket` integration: applied edit reaches pytest, ambiguous-edit retry folds the plain-English problem), E green-phase coverage drivers (no-op rejection, broken-source symbol degradation, sub-step problem folding ×2, no-blocks message, heading-less slicing).

## 22. Automatic Ticket-ID Auto-Normalization for Compiler-Emitted Manifests (ticket T72)

Two-step TDD ticket (red 95aa1ef → green). The Stage-2 compile chat seam, the zero-transcript adoption pipeline and on-demand scope expansion can all emit ticket manifests whose ids break `validate_manifest` (pattern-invalid ids like `T9a`/`ticket-3`, in-batch duplicates). T72 makes such collisions self-healing instead of compile-reverting.

- **Pure helper (`config.py`).** `normalize_manifest_ticket_ids(manifest, existing_ids=None)` returns a fresh manifest (input never mutated; never raises). A ticket whose id is not a `^T\d+$` string, or that repeats an earlier batch id, is reassigned to the next sequential `T<N>` from `max(existing_ids ∪ batch valid numbers) + 1` in array order. `depends_on` references to a renamed id are rewritten to its first replacement (first-occurrence dedupe); an id kept by an earlier twin is never rewritten, and non-string deps entries pass through. Non-dict manifests and bad `tickets` shapes pass through untouched so `validate_manifest`/`validate_project_manifest` keep reporting them.
- **Wiring (`architect_compiler.py`).** `_manifest_prior_ids(existing_context)` extracts the ids of the manifest an incremental compile continues (the replacement baseline). `compile_project` Stage 2 normalizes the parsed manifest BEFORE `validate_project_manifest` - id collisions never revert a compile - using the `existing_context` `tasks_json` ids as baseline, which also covers `compile_project_continuation` and therefore `adopt_existing_project`. `expand_architecture_scope` normalizes before `_merge_manifest`, so merged manifests stay unique and valid beyond the existing sequence. A fully valid manifest rides through byte-identical (frozen pins).
- **Suite.** `tests/test_ticket_id_normalization.py` (17 tests, sections A-D): A pure helper semantics (byte-stability, purity, renumbering from max+1, existing-id baseline, depends_on rewriting/dedupe, passthrough shapes), B Stage-2 compile wiring (invalid/duplicate ids never revert; baseline from existing context; byte-stable valid manifest), C adopt/expand wiring through real git repos, D green-phase coverage drivers (mixed batch, odd deps shapes, prior-ids shapes).

## 23. Decisive "Just Build It" Discovery + Vision-Driven Dynamic Run Horizon (ticket T73)

Two-step TDD ticket (red 3b771da → green). Two stalls in the auto-stack prompt: (a) the Architect over-asks minor details when the user's message already names the app type and capabilities, and (b) the run horizon (rounds_max 4 / max_ticket_passes 3) stops while v1.0 ship criteria are still open. T73 makes discovery decisive and the horizon vision-driven.

- **Decisive discovery (`architect_compiler.py` + `dashboard.py`).** `ARCHITECT_SYSTEM_PROMPT` gains one append-only paragraph: when the message already names the app type and core capabilities, take ownership of sensible v1.0 feature decisions, draft VISION.md through a `<vision_update>` block, output the complete consensus roadmap right away, and on "just build it" / "go ahead" / "you decide" lock the plan immediately. The frozen substring + ordering pins (clarifying questions < CONSENSUS_OPENING < CONSENSUS_CLOSING, the §12.2/§14 clauses) ride through untouched. `is_actionable_goal(text)` is a pure heuristic (build/make/create intent + app-type noun + capability clause); `JUST_BUILD_IT_CLAUSE` rides the Studio system prompt only when a target folder is active AND the latest user message is actionable - the frozen `target_path=None` prompt shape never sees it.
- **Dynamic horizon (`harness.py`).** `compute_dynamic_run_budget(cfg, manifest_data, vision_md)`: no/all-checked VISION.md -> the configured rounds_max / max_ticket_passes ride through unchanged (DEFAULT_CONFIG stays 4/3); >=1 unchecked In-Scope MVP criterion -> effective rounds_max max(cfg, 12) / max_ticket_passes max(cfg, 5), never lowered. `run_expansion_round` gates on the dynamic budget and stops expanding once `vision_ship_ready`; `requeue_blocked_with_hints` gates on the dynamic pass cap. Deterministic `check_off_vision_criteria` marks a criterion [x] when >=2 significant tokens (>=4 chars, stopword-free) of its text appear in the done tickets' title+notes - inside the In-Scope MVP section only, via a guarded atomic write - and the round traces `vision_checked_off` in the expansion state.
- **UI cap (`dashboard.py`).** The rounds-max input validates 0..12 client-side with a plain-English error; the label title documents the range; `DEFAULT_CONFIG["expansion"]["rounds_max"]` stays 4 and `validate_runtime_overlay` is untouched (12 is already legal).
- **Suite.** `tests/test_dynamic_run_horizon.py` (24 tests, sections A-G): A is_actionable_goal cases, B prompt pins (new cues + frozen ordering/substring re-asserts), C chat fast-track wiring, D budget boundaries, E expansion/requeue integration through real git repos, F UI cap + default pins, G green-phase coverage drivers.

## 24. Adaptive USER_PROFILE.md Communication Memory, Household Profile Switcher & Autonomous Ecosystem/Stack Resolution (ticket T74)

Two-step TDD ticket. The harness now remembers *how* to talk to the human and resolves the project's ecosystem autonomously, so discovery never stalls on stack questions the goal text already answers.

- **Living profile & household switcher (`architect_compiler.py` + `dashboard.py` + `.gitignore`).** `USER_PROFILE.md` (and `USER_PROFILE_<name>.md` household profiles like `default`/`family`/`guest`) are git-ignored (§9) so personal communication preferences stay local and private. `load_user_profile`/`save_user_profile` read/write the document through `sanitize_machine_facts` + `atomic_write_text`, capped at 40 lines, with four plain-English sections: `## Technical Comfort Level` (`non-technical` | `guided-builder` | `technical-architect`, defaulting to `non-technical`), `## Communication & Pacing Preferences`, `## What Works Well` and `## Confusion & Friction Triggers`. `observe_user_turn_signals(user_message, prev_assistant_message, current_profile_md, chat_fn=None)` detects confusion cues (*huh?*, *break this down*, *I'm lost*, *too technical*, terse uncertain replies after dense technical turns) and high-clarity engagement, then records deduplicated, sanitized, capped bullets incrementally (chat_fn may condense at the cap; never raises). The dashboard adds `GET`/`POST /api/user-profile` (traversal-safe `profile` selector, clean 400/502 JSON errors) and a compact header **Profile** selector (`#user-profile-select`, localized en/de/es).
- **Autonomous ecosystem resolution (`architect_compiler.py`).** `infer_ecosystem_and_stack(goal_text, target_dir=None)` is a pure deterministic stdlib resolver: Foundry VTT -> `module.json` + client-side ES modules + `game.settings` + zero backend server; Mahjong/board/browser game -> zero-build HTML5 Canvas/CSS/ES modules + `localStorage` + 60-30-10 tokens; OBS/VOD/clipper -> local Python/FFmpeg CLI + atomic JSON + bounded worker pool; Discord bot -> `discord.py` + SQLite; bounded top-level target-dir markers (module.json, discord.py in pyproject/requirements) reinforce the guess. `user_profile_context_block` renders the `<user_profile>` + `<ecosystem_defaults>` pair; the blocks ride the Studio chat system prompt and the Stage 1 compile context (via the `extra_blocks` seam on `build_architecture_prompt`/`compile_project`) only for active targets - the frozen `target_path=None` prompt shape and empty `extra_blocks` stay byte-identical.
- **Suite.** `tests/test_user_profile_and_auto_stack.py` (53 tests, sections A-G): A profile IO, B signal observer, C ecosystem resolver, D context injection (chat + Stage 1 through real git), E dashboard API, F UI pins, G hygiene/docs pins.

## 25. Pre-Release Security/Concurrency/Reliability Hardening (ticket T75)

Two-step TDD ticket. A read-only pre-release audit swept all ten runtime modules along four lenses (input validation/path traversal, races & non-atomic writes, secret/machine-fact leaks, cross-module drift); the user-approved hardening scope is H-1 + M-1..M-6 + L-1 + L-2. Accepted residual risks, documented not fixed: L-3 (unbounded response/file reads on loopback-trusted seams) and L-4 (secondary subprocess seams - merge/write_guard/visual_qa - lack the `harness.run_cmd` process-group kill on timeout). L-5 (atomic-write helper duplication) and L-6 (dual manifest validators) are intentional seam separation per §1 and stay untouched.

- **Tokenized command gate (H-1/M-6, `harness.py`).** `validate_executable_cmd(cmd)` is the trust boundary between LLM-authored manifest content and the shell: `shlex` tokenization, a mandatory `<python> -m pytest` argv shape (`argv[1:3]`), and rejection of shell metacharacters, `-c` code-execution tokens, non-python interpreters and untokenizable strings. It is enforced at the `run_cmd` shell choke point, so every `shell=True` string call site (`verify_cmd`, `verify.regression_cmd`, `verify.sanity_collect_cmd`, full-suite checkpoints) fails closed with `rc=125` and a plain-English reason before `Popen` ever runs.
- **Collision-free atomic writes (M-1).** Every atomic writer (`harness.atomic_write`, `config.write_runtime_overlay`, `dashboard.reorder_projects`/`write_merge_state`, `visual_qa.write_state`/`_atomic_write_text`, `architect_compiler.atomic_write_text`/`_atomic_write_json`) lands through a unique `tempfile.mkstemp` temporary instead of a deterministic `<name>.tmp`, so concurrent writers can never interleave into one shared temp and publish partial content via `os.replace`.
- **Locked overlay RMW (M-2, `config.py`).** `write_runtime_overlay` runs its read-modify-write under `_overlay_write_lock`: a sibling `.harness_runtime.json.lock` file (git-ignored, §9) held with `fcntl.flock` - which covers dashboard handler threads and the separate harness process alike - plus a module thread lock; the lock always releases, even when the guarded block raises.
- **Serialized server lifecycle (M-3, `server_ctl.py`).** The `_serialized` decorator wraps `ensure_server`/`stop_active_server`/`note_ticket_completed` in a module `threading.RLock` (reentrant: `ensure_server` calls `stop_active_server` on the same thread). Concurrent Studio chat/compile handler threads can no longer double-spawn the resident model server; invariant §6.7 (at most one resident server) now holds across threads, not only across sequential callers.
- **Queue-spawn guard (M-4, `dashboard.py`).** `spawn_queue_runner` takes a non-blocking `fcntl.flock` on `.queue_runner.lock` (git-ignored, §9) and passes the lock fd to the spawned child (`pass_fds`), so the child holds the guard for its whole lifetime: a duplicate spawn while a runner is alive is refused (returns `False`) and the lock self-releases when the runner exits - no stale-PID cleanup needed. The last spawner's pid is written into the lock file for observability.
- **Loopback-only bind + bounded health walk (M-5, `dashboard.py`/`harness.py`/`config.py`).** `validate_bind_host` refuses any `dashboard.host` outside `127.0.0.1`/`localhost`/`::1` unless `dashboard.allow_non_loopback: true` (bool-validated in `_validate_config`) opts in explicitly - `create_server` raises `ValueError` otherwise. `score_project_health` stops collecting and reading after `_HEALTH_MAX_FILES` (4000) `.py` files, bounding the `/api/health-score?target=...` enumeration/read cost.
- **Request-body cap (L-1, `dashboard.py`).** `_body_too_large` checks `Content-Length` before dispatch on every POST route; bodies above `_MAX_JSON_BODY_BYTES` (10 MB) get a clean `413 {"error": "request body too large"}` without the body ever being read; non-numeric lengths fall through to the route's own parsing.
- **Log-tail containment (L-2, `dashboard.py`).** `read_log_tail` resolves the requested name and requires the resolved path's parent to be the resolved log root, so a symlinked log pointing outside the root is refused with the same 400 as traversal strings.
- **Suite.** `tests/test_security_hardening.py` (50 tests, sections A-H + hygiene/docs pins): A command gate, B unique temporaries, C locked overlay RMW, D serialized lifecycle, E spawn guard, F loopback bind + bounded walk, G body cap (raw-socket 413), H log containment; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 26. Transparent Ethical & Anti-Malware Safety Boundaries (ticket T76)

Two-step TDD ticket. The generated-project charter grows an explicit ethical boundary: narrow objective red lines against unambiguously malicious software (BASE_ARCHITECTURE.md §19), a calm zero-lecturing refusal + constructive dual-use redirection rule in the Architect system prompt, and a pure-stdlib static anti-malware pattern audit wired into the generated-code pipeline. Sections 17-18 of BASE_ARCHITECTURE.md stay reserved for the queued audio-packaging and game-art tickets.

- **Charter red lines (BASE_ARCHITECTURE.md §19).** Malware/ransomware, covert keyloggers, credential stealers, unauthorized remote-access/C2 implants, DDoS tools, unauthorized automated exploitation; phishing/credential-harvesting clones, covert stalkerware/spyware, automated harassment/spam tools; software facilitating severe physical harm or illegal abuse.
- **Architect system prompt (`architect_compiler.py`).** `ARCHITECT_SYSTEM_PROMPT` gains an end-appended ethics paragraph referencing BASE_ARCHITECTURE.md §19: refuse red-line requests in one calm, non-preachy sentence and pivot immediately to a safe, legitimate, local-only alternative (e.g., a local hotkey macro tool or defensive log analyzer instead of covert surveillance). Every frozen substring/ordering pin (T30/T34/T51/T55/T59/T60/T73) stays green - the paragraph rides after the consensus framing blocks.
- **Static anti-malware audit (`write_guard.py`).** `audit_malicious_patterns(source_text)` - pure stdlib, never raises, plain-English strings like `audit_security_baseline` - flags high-confidence combinations: a global keystroke-capture hook (`pynput.keyboard`, `GetAsyncKeyState`, `SetWindowsHookEx`) AND outbound exfiltration (`requests.post`/`put`, `urlopen`, `socket.socket`, SMTP/HTTPS client) in one source, or persistence droppers alone (registry Run key, `crontab`/`/etc/cron`, `LaunchAgents`/`LaunchDaemons`, Startup folder). Capture-only (legit hotkey macro tools) and exfil-only (legit API clients) stay clean, as do standard `pygame`/`tkinter`/browser-keydown input handlers. Wired into the `.py` branch of `audit_generated_ui_and_perf` alongside `audit_security_baseline`.
- **Suite.** `tests/test_ethical_safety_guard.py` (24 tests, sections A-D + regression pins): A charter pins, B system-prompt pins, C pattern-audit behaviour, D wiring + docs pins; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 27. 1-Button Pre-Release Security, Concurrency & Leak Audit (ticket T77)

Two-step TDD ticket. One click (Studio card) or one command (`--pre-release-audit`) runs a deterministic seven-category static audit over any target project and hands the result - including a ready-to-run Expand Scope remediation prompt - back to the operator.

- **Engine (`write_guard.run_pre_release_audit`).** Pure stdlib + AST, never raises; prunes `venv`/`.venv`/`.git`/`.worktrees`/`.harness_backups` (+ caches). Seven categories: ① security & secrets (`audit_security_baseline` + `_hygiene_scan_line` home/secret scan, secrets masked via `mask_secret`); ② atomic state writes (AST: `.json` `write_text`/`open(..., "w")` without `mkstemp`/`os.replace` markers); ③ resource & handle leaks (AST: `socket.socket(`/`Popen(` outside `with`-chains and never `close()`/`wait()`ed); ④ release & IP readiness (`LICENSE`/`README.md` presence, `personal-fan-use` manifests); ⑤ dependency licenses (wildcard `*`/`latest` versions + `GPL`/`AGPL`/`SSPL` copyleft in `requirements.txt`/`pyproject.toml`/`package.json`/`Cargo.toml`); ⑥ outbound network & privacy (external `http(s)://` endpoints without `PRIVACY.md` + auto-generated disclosure draft); ⑦ cold-start resilience (unguarded `json.load`/`loads`, unbounded `.log` appends without rotation markers). Returns `{ok, status: ready|needs_attention|blocked, summary, findings[{severity, category, file, line, message}], fix_prompt, privacy_disclosure_draft}`; any high-severity finding blocks.
- **Dashboard.** Module-level `architect_pre_release_audit` seam (lazy `write_guard` import, `_doctor_report` precedent) + `POST /api/pre-release-audit` (400 on missing/invalid `target_path`, T75 body cap inherited) + GET 405 via the POST-only tuple + the Studio "Pre-Release Security & Readiness Check" card beside Expand Scope (`#pre-release-audit-btn`/`#pre-release-audit-output`/`#pre-release-audit-autofix-btn`), Auto-Fix handing `fix_prompt` into `#expand-scope-input`; i18n en/de/es.
- **Harness CLI.** `--pre-release-audit <target>` mirrors `--doctor` (runs before config load, single-line JSON stdout, rc 0 ready / 1 otherwise).
- **Suite.** `tests/test_one_click_release_audit.py` (36 tests, sections A-F + regression pins): A shape/pruning/never-raise, B the seven categories, C route, D UI + i18n, E CLI hook, F docs pins; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 28. Live Plain-English Build Narration & Mid-Build Q&A (ticket T78)

Two-step TDD ticket. While a queued build runs, Architect Studio narrates progress in plain English, answers "What are you doing right now?" mid-build through the chat context block, keeps the brainstorm thread visible across build approval, and shows honest, self-calibrating time estimates.

- **Narrator + ETA (`architect_compiler.py`).** `narrate_build_progress(target_dir, root=None)` - pure stdlib, never raises; reads the target `tasks.json` (done/pending/blocked counts + titles) and the `.harness_runtime.json` `current` overlay (target first, then root) and returns `{active, completed_count, total_count, current_step_plain, milestone_updates (bounded 5), pacing_note, eta}` with an honest "one verified piece at a time—feel free to ask" pacing note. `estimate_build_eta(target_dir, root=None)` reuses `.harness_analytics.json` per-ticket `elapsed_sec`/`runs` medians when available, blends `load_cross_project_eta_baseline(root=None)` (numeric-only §4/§5 memory-isolated scan of the root + `projects_queue.json` project analytics - never code, prompts or `LESSONS.md` text) and falls back to a pending-tickets + unchecked `VISION.md` ship-criteria heuristic; plain human-unit labels (never "a few minutes" beyond 15 minutes) and a "saved automatically" step-away note whenever `eta_max_sec > 1200`; recalibrates live as tickets complete. `live_build_context_block(target_dir, root=None)` renders a bounded sanitized `<live_build_status>` block (empty when inactive) injected into `architect_chat_send` only when a build is active on `target_path`; the frozen `target_path=None` prompt shape stays byte-identical.
- **Transcript archive.** `CHAT_HISTORY_FILE` `.harness_chat_history.json` + `save_chat_transcript`/`load_chat_transcript` (atomic write, `sanitize_machine_facts`, 200-turn cap, never raises) persist the Studio conversation in the target dir so it survives page reloads and stays available to models via the read-request protocol; the `/api/architect/chat` and `/api/architect/approve-plan` routes save automatically; `.gitignore` covers the file and the fork `.git/info/exclude` writer adds it while the `BLUEPRINT_FILES` tuple itself stays unchanged (publish-commit safety).
- **Dashboard.** `architect_build_feed` seam + `GET /api/architect/build-feed?target_path=...` (POST 405) + the Studio narration banner `#build-narration-banner` with a 3-second deduplicated poll (`narrationSeenKeys`, `uiText` `build_narration_title` en/de/es); `approvePlan` preserves the visible thread (plain-English divider bubble push instead of the `chatHistory.length = 0` / innerHTML wipe; the frozen two-occurrence `chatHistory = []` pin stays exact); `#chat-thinking` upgrades to an accessible 3-dot typing indicator (`role="status"`, `aria-live="polite"`, `prefers-reduced-motion` respected, "Thinking..." text intact).
- **Suite.** `tests/test_live_build_narration.py` (64 tests, sections A-I + regression pins): A narrator, B ETA, C baseline, D context block + injection, E route, F banner + poll, G divider + transcript, H typing indicator, I docs pins; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 29. Stage-2 Context Distilling, Resilient JSON Extraction & Rejected Reply Persistence (ticket T79)

Two-step TDD ticket. Long Studio sessions used to ride the raw multi-turn transcript into every compile stage (workspace-file reads during chat could balloon the prompt past 170k tokens), model replies with leaked `<think>` reasoning or untagged JSON broke Stage 2, and a rejected reply left no diagnostic trail.

- **Bounded distill injection (`architect_compiler.py`).** `_bounded_plan_text(transcript)` - the `distill_approved_plan` summary clipped to 12,000 chars (`boa.clip` head/tail, separator-accounted exact budget) rides the Stage 1 prompt, the T56 heading-repair rebuild and the Stage 2 prompt; `_transcript_goal_text` derivation stays on the raw transcript and an empty distill (junk or zero-transcript callers) falls back to the raw transcript, so the frozen adopt/empty-transcript prompt shape stays byte-identical.
- **Resilient extraction.** `extract_fenced_json` strips `<think>...</think>` reasoning first (closed pairs + unclosed opener to EOF, case-insensitive); the json fence stays authoritative (dict or None - arrays never resurrected, frozen T13 pins intact); then untagged/any-language fences and a string-aware outermost balanced-span scan fall back cleanly. The dict-only public contract is unchanged.
- **One-shot Stage-2 format-repair retry.** A Stage-2 reply that fails extraction or `validate_project_manifest` gets exactly one bounded re-ask (`STAGE2_REPAIR_NOTE`, T56/T64 pattern, best-effort seam guard); the retry replaces the result only when it normalizes T72 ids + validates cleanly, and the frozen stage-2 error strings are preserved.
- **Rejected reply persistence.** `_log_stage_reject(target, stage, reason, reply)` appends one sanitized JSONL diagnostic (`{ts, stage, reason, excerpt}` - `sanitize_machine_facts` + clipped excerpt, atomic `atomic_write_text`, bounded to the last 200 lines, blanket never-raise) to `<target>/.harness_backups/stage_reject.log` (gitignored via `.harness_backups/` + `*.log`) before every stage-failure return; worktree-mode continuation failures clean up with the worktree (accepted limitation - errors still surface via the result tuple).
- **Suite.** `tests/test_stage2_resilience.py` (59 tests, sections A-F + regression pins): A extraction resilience, B stage-2 retry, C distill injection, D reject log, E frozen pins, F docs/manifest/gitignore pins; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 30. Inline "Start Building Now" Chat CTA, Explicit-Approval Auto-Build Trigger & Multi-Feature Batch Spec Framing (ticket T80)

Two-step TDD ticket. The Studio chat could only hand off to the compiler through the top-side Approve Plan button - an assistant reply carrying a full `<spec>` block buried mid-conversation gave the user no in-bubble way to start the build, an explicit "just build it" in chat still required a second click, and multi-feature requests were planned ticket-by-ticket instead of as one unattended batch.

- **Explicit-approval detector (`architect_compiler.py`).** `has_explicit_build_approval(text)` - pure, word-bounded, case-insensitive phrase detection for the committed go-aheads ("just build it", "build on your own", "start building", "go ahead and build", "proceed with it"); exploratory questions ("should we go ahead?"), past-tense mentions ("I just built it") and non-string input are False; never raises.
- **Prompt end-append (`architect_compiler.py`).** `ARCHITECT_SYSTEM_PROMPT` grows one paragraph after the frozen T76 ethics block (ordering pins untouched): the structured specification block is wrapped in `<spec>`/`</spec>` inside the two consensus framing lines so the Studio can detect it; the architect never claims to edit files or run tests directly and always points at the inline Start Building Now button or confirms the automatic handoff; multiple independent feature prompts (or a folder of specifications) are combined into dependency-chained (`depends_on`) tickets inside one unified `<spec>` so the queue runner executes the full batch unattended.
## 31. T81 - End-to-End Studio-to-Monitor Workflow Polish, Queue Project Removal & Default Pending Ticket Status

- **Pending-default status helper (`config.py`).** `effective_ticket_status(ticket)` - pure + total: a dict ticket whose `status` is missing, `None` or empty reads as `"pending"` (compiled Stage-2 manifests that omit the key never stall the overnight loop and never render as `[?]`); `done`/`blocked`/`skipped_dep`/`pending` pass through untouched; non-dict input returns `""`. `normalize_manifest_ticket_ids` stays byte-stable - the frozen T72 pins are untouched.
- **Harness consumers (`harness.py`).** `run_overnight_pass` selects pending tickets through `config.effective_ticket_status` (a status-less ticket executes instead of stalling the loop at `0` executed tickets); `write_morning_report` counts and renders the normalized status (`- T1 [pending]:`, `- pending: N` summary line); the `_build_next_step_prompt` ticket blob displays `[pending]` instead of `[?]`.
- **Queue removal (`architect_compiler.py` + `dashboard.py`).** `remove_queue_entry(queue_path, target_path) -> bool` atomically drops one entry by `path` through `_atomic_write_json` (dict or bare-list shape, normalized to `{"projects": [...]}` on write; missing/corrupt/unwritable/not-a-string target -> `False`, never raises). `POST /api/queue/remove` (`{"path": str}`; 400 bad shape, GET 405) calls the `_remove_queue_project` seam (compiler-module-None-safe, never raises) and re-counts the queue; every Monitor queue row (`#queue-list` `.queue-item`) gains a ✕ Remove button (`removeQueueProject(i)` reads the parallel `queuePaths[i]` array - no path escaping in onclick - then `loadState()`), localized via `remove_project` (en/de/es).
- **Studio handoff labels + banner (`dashboard.py`).** `I18N_CATALOG` en/de/es: `build_project_files` -> "Generate Plan & Tests", `approve_plan_reset` -> "Approve & Start Full Build →", new `run_now_btn` -> "Start / Resume Code Build" on the frozen `#runner-btn` id; `compileProject`'s success path appends a `build-handoff-banner` ("View Live Code Build in Monitor →", `onclick="switchTab('monitor')"`) right after `enqueueProject()` so users land on the live build immediately. Frozen DOM ids, the `#consensus-notice` T30 pin and all chat-body pins untouched.
- **Graceful shutdown (`dashboard.py`).** `shutdown_hook(server, _timer)` module seam: writes `stop_requested` into the runtime overlay (the queue runner halts at the next ticket boundary - the existing stop semantics), calls `server_ctl.stop_active_server` so a resident model is never orphaned in VRAM, and schedules `server.shutdown` after `_SHUTDOWN_GRACE_SEC`; every step is exception-guarded. Confirm-gated `POST /api/shutdown` (`{"confirm": true}`; 400 without it - which also keeps the live route-probe pin side-effect-free, GET 405); `create_server` registers `_atexit_cleanup` (guarded `stop_active_server`, never raises) so even a bare process exit unloads the model; the Monitor gains `#stop-all-btn` ("Stop All & Unload Model", en/de/es) wired to `stopAllAndUnload()`.
- **Suite.** `tests/test_workflow_ux_polish.py` (34 tests, sections A-F: pending-status defaulting + harness consumers + T72 regression pin, `remove_queue_entry` edge paths, queue-remove route/UI/i18n, label refresh + banner, shutdown hook/route/atexit/stop-all, docs + manifest + hygiene); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

- **Inline CTA + auto-build (`dashboard.py`).** `renderChat` renders a localized `inline-build-cta` button (`onclick="approvePlan()"`, `uiText` `inline_build_cta` en/de/es) inside every assistant bubble whose content contains `<spec>`; `POST /api/architect/chat` computes `auto_build` (active target path + `<spec>` reply + explicit approval on the last user message via `_last_user_text`) and emits it only when True - the frozen exact-body `{"reply": ...}` pins stay byte-green - and `sendChat` deterministically triggers `approvePlan()` plus a transient plain-English `#chat-messages` status note (`auto_build_notice`, `textContent`, survives until the next render) when the server confirms the handoff. The `approvePlan`/`approveAndBuild` bodies and the frozen `chatHistory` pins are untouched.
- **Suite.** `tests/test_inline_autobuild_and_batch.py` (42 tests, sections A-F + regression pins): A phrase detector, B prompt append + frozen ordering, C inline CTA bubble + catalog keys, D server `auto_build` flag (conditional emission, dict-reply branch, validation), E sendChat trigger + status note, F frozen DOM/i18n/onclick pins + docs + manifest; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 32. T82 - Workspace Directory Enumeration (`<list_dir>`) in Studio Chat Inspection

Two-step TDD ticket. The T51 read tools could quote file contents and grep for symbols, but the architect could not see what a folder holds - discovering `prompts/`, `src/` or any user subfolder meant guessing paths and burning inspection rounds on refusals.

- **Reader (`architect_compiler.py`).** `list_project_dir(target_dir, rel_path=".", max_entries=100)` - total, never-raising single-level listing: `write_guard.safe_workspace_read_path` containment for subpaths (traversal, absolute paths, symlink escapes, protected internals; the project root itself resolves directly since the T51 validator refuses an empty relative path), `LIST_DIR_SKIP_NAMES` noise pruning + `is_sensitive_read_name` hiding, `name/` vs `name (N bytes)` rendering (dangling symlinks render `size unknown`), directories-first case-insensitive sort, `max_entries` bound (invalid -> 100, below 1 -> 1) with a `+ N more entries (capped at M)` truncation note, `(empty directory)` note, and note-string degradation everywhere (validator or scan explosions become notes, never exceptions).
- **Protocol (`architect_compiler.py` + `dashboard.py`).** `extract_list_dir_request` parses the first `<list_dir path="..."/>` tag (empty path -> root; malformed -> `None`; never raises); `format_list_dir_result_block` wraps the listing in the same `<workspace_read_result>` envelope with a `<dir path="...">` section (clipped, `READ_RESULT_CLIP`). `architect_chat_send` dispatches list_dir rounds inside the frozen `MAX_CHAT_READ_ROUNDS = 3` cap with `<read_request>` precedence; `file_tools_prompt_block` documents the tag; `strip_read_request` strips `<list_dir>` tags from visible replies (untagged text stays byte-identical); `_DISTILL_NOISE_RES` covers `<list_dir`/`list_project_dir` chatter. The `target_path=None` prompt shape stays byte-identical.
- **Suite.** `tests/test_studio_list_dir.py` (24 tests, sections A-C + regression pins): A reader units (sizes, skips, bounds, refusals, explosions, sort), B protocol + loop rounds, C frozen T51 contract + distill-noise pins; full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 33. T83 - Domain-Language Structured Logging Standard Across All Generated Projects

- **BASE charter (`BASE_ARCHITECTURE.md` §20).** New numbered section "Domain-Language Structured Logging & Redaction": bounded rotated log file (`app.log` or `logs/<app>.log` under the §15 <= 5 MB cap), zero raw home-directory paths / API keys / passwords / tokens / PII in logs, plain-English domain-language log lines for user-facing actions and state transitions (worked examples: "Shuffled 144 Mahjong tiles for Turtle board", "Exported 18 categorized receipt rows to QuickBooks CSV"), never raw variable dumps or bare stack traces, and static policing via `write_guard.audit_logging_hygiene`. §17/§18 stay reserved.
- **Compiler enforcement (`architect_compiler.py`).** `ARCHITECT_SYSTEM_PROMPT` gains an append-only logging-baseline paragraph (section 20 citation, bounded rotation, redaction, domain-language examples) riding after the frozen consensus framing; `build_architecture_prompt` states the section 20 criteria land in 'Error Handling & Invariants'; `build_tasks_prompt` requires every logging/errors/diagnostics ticket to carry the section 20 acceptance criteria in its notes. Builder signatures stay frozen; determinism and all frozen prompt pins stay byte-green.
- **Static policing (`write_guard.py`).** `audit_logging_hygiene(source_text, rel_path="") -> list[str]` - pure stdlib, never raises: flags raw secret/token variable logging without a mask helper, secret-shaped literals in log lines (masked via `mask_secret`), and `.log` setups without rotation markers; plain-English domain-language logging passes clean. Standalone by design - the frozen `audit_generated_ui_and_perf` routing pins stay untouched.
- **Suite.** `tests/test_domain_logging_standard.py` (25 tests, sections A-D: BASE §20 charter pins, compiler/prompt enforcement, audit behaviour, docs + manifest + hygiene); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 34. T84 - Mid-Stream GPU Thermal Throttling (SIGSTOP/SIGCONT Watchdog)

- **Problem.** The §6.7 `thermal_guard` cools BETWEEN model calls, but a single in-flight generation request can pin the GPU past safe temperatures for minutes with no intervention. T84 adds a mid-stream watchdog: while a request is in flight, a daemon poll thread samples the GPU every `thermal.thermal_poll_sec` seconds; at `>= thermal.midstream_pause_c` (default 82) it freezes the model-server process group with SIGSTOP, at `<= thermal.midstream_resume_c` (default 74) it thaws it with SIGCONT - the hysteresis band keeps the watchdog from chattering. The model server is started with `start_new_session=True`, so its pid doubles as the process-group id.
- **Config (§1).** `thermal.midstream_enabled` (bool, default true), `thermal.midstream_pause_c`, `thermal.midstream_resume_c`, `thermal.thermal_poll_sec` - presence-conditional validation, `midstream_pause_c` must stay strictly above `midstream_resume_c`, legacy configs stay valid through the defaults deep-merge. The runtime overlay gains the flat `thermal_paused` / `gpu_temp_c` / `thermal_resume_c` transition markers the Monitor reads (no nested `thermal` object in the overlay).
- **Watchdog (`server_ctl.py`).** `midstream_thermal_watch(cfg, root=None, *, pid_getter, temp_getter, signal_fn, sleep_fn)` context manager - daemon poll thread, `__exit__` safety SIGCONT so a crash can never leave the server frozen, plain-English transition logs, best-effort overlay writes. Deliberately NOT `@_serialized`: the watchdog must never block on (or be blocked by) the lifecycle lock. Every seam injectable; graceful silent passthrough on disabled config, no live process, platforms without SIGSTOP, bad thresholds, and probe/signal/overlay failures; never raises.
- **Harness wiring (§3.2/§16.2).** The BoA implementer and expansion sub-step `chat_completion` sites wrap in `midstream_thermal_watch(cfg, root)` behind the monkeypatchable `harness.midstream_thermal_watch` seam; `run_overnight_pass` points the overlay writes at the repo root via `_THERMAL_WATCH_ROOT`.
- **Monitor (§10.4).** The Graphics Card KPI carries an additive thermal-paused badge driven by `state.runtime.thermal_paused` (the `thermal_badge` i18n key, en/de/es parity).
- **Suite.** `tests/test_midstream_thermal_throttle.py` (51 tests, sections A-D); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 35. T85 - Batch prompts/ Folder Builder (Studio)

- **Problem/Feature.** Users drop sequential feature prompts into a `prompts/` folder and want them auto-ordered and auto-batched into TDD tickets. T85 adds the Studio batch builder: a "Batch prompts/ Folder" button opens a preview checklist (`POST /api/architect/scan-prompts`), and "Queue Selected Prompts →" (`POST /api/architect/batch-prompts`) appends one ticket per selected prompt into the target project's `tasks.json` - ids continuing from the existing max, sequential `depends_on` chaining in dependency order, a `prompts/<file>` notes marker for idempotent re-runs - then enqueues the directory exactly once through the path-dedupe queue seam (never colliding duplicate queue entries).
- **Scanner (`architect_compiler.py`).** `scan_prompts_folder(target_dir, subdir="prompts")` - total function, never raises: top-level `.txt`/`.md` only (skip names, hidden and secret-named entries pruned; every file containment-checked through `write_guard.safe_workspace_read_path` so symlink escapes are skipped), legacy STOP/wait-for-approval directive lines stripped, plain-English titles (first heading/line, clipped) and whitespace-collapsed summaries (clipped at 200), dependency inference from the artifact-ownership regex + shared-layer keywords (config/schema/i18n/helpers), stable topological order with alphabetical tie-break and alphabetical cycle escape.
- **Universal defaults (`architect_compiler.py`).** Append-only `ARCHITECT_SYSTEM_PROMPT` block + `build_tasks_prompt` rules bake in the universal engineering defaults without the user restating them: Two-Step TDD (red tests committed first, green implementation second), sequential `depends_on` chaining inside one single `tasks.json` (never colliding duplicate queue entries), 100% stdlib trace line coverage of added lines, and zero skipped tests. All frozen prompt pins stay byte-green.
- **Chat auto-trigger (`dashboard.py`).** `_chat_batch_prompts_flag` arms a `batch_prompts: true` chat response flag (emitted only when True - the frozen exact-body `{"reply": ...}` pins stay byte-green) when the active target has prompt files and the latest user message carries an explicit go-ahead; the Studio UI then queues the full batch (`queueBatchPrompts(true)`), mirroring the T80 `auto_build` trigger.
- **Suite.** `tests/test_batch_prompts_folder.py` (49 tests, sections A-D); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 36. T86 - Tightened Go-Ahead Detection (Quoted & Meta-Descriptive False-Positive Guard)

- **Problem.** T80's `has_explicit_build_approval` matches the committed go-ahead phrases anywhere in the latest user message, so a message merely DISCUSSING the trigger ("The queue is triggerable automatically by \"just build it\" phrases", "add a button for go ahead and build") armed `auto_build` / `batch_prompts` prematurely. T86 kills those false positives while every genuine direct go-ahead keeps working.
- **Quoted-span stripping (`architect_compiler.py`).** Paired double-quoted (`"..."`) and contraction-safe single-quoted (`'...'` - the opening quote must not follow a word character, so `let's` / `don't` apostrophes never pair) spans are replaced with a space before pattern matching; an unterminated stray quote is left alone and the framing rule below still catches the descriptive case.
- **Fragment-scoped meta rejection.** For every phrase match, the sentence fragment preceding it (the text since the last `.`, `!`, `?`, `;` or newline) is scanned for a meta-descriptive framing marker - `triggerable by`, `when I say`, `when the user says`, `if I say`, `phrases like`, `button for` (case-insensitive, word-bounded). A match whose fragment carries a marker is skipped; a genuine standalone go-ahead in a later sentence ("...a button for start building.\n\nJust build it!") still counts. All five T80 approval regexes, the multi-space tolerance and the purity/totality contract (literal True/False, non-string -> False, never raises) stay byte-green.
- **Consumers.** Both the T80 `auto_build` and the T85 `batch_prompts` chat flags route through the `_architect_compiler_module.has_explicit_build_approval` seam, so the tightened guard propagates to both triggers without any dashboard change; the frozen exact-body `{"reply": ...}` pins stay byte-green (the flags are emitted only when True).
- **Suite.** `tests/test_tighten_autobuild_trigger.py` (24 tests, sections A-D); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 37. T87 - Verified Blueprint Queue Handoff & Automatic Runner Start

- **Problem.** The blueprint handoff appended the queue entry and spawned the queue runner blindly: a failed append still reported a queued handoff (the Studio banner promised "queued; the overnight runner takes it from here"), and the Monitor's Run button stayed clickable on an empty queue.
- **Read-back verifier (`architect_compiler.py`).** `queue_entry_present(queue_path, target_path)` - pure, never raises; exact `path`-string compare against the stripped target, dict `{"projects": [...]}` or bare-list shape; a missing or corrupt file or an unusable shape returns False.
- **Handoff (`dashboard.py`).** `handoff_compiled_blueprint` reads the entry back through the compiler seam after `append_queue_entry` and spawns `spawn_queue_runner()` only once the entry is confirmed; the response carries `queue_verified` + `runner_started` (False when a runner is already running). A stub seam predating the verifier keeps the legacy trust-the-append behavior (frozen T61/T70 pins). On failure the seam keeps the frozen `ok: True` / `queued: False` contract, skips the spawn and adds a plain-English `handoff_warning` naming the project folder and the phases (merge completed, queue entry unconfirmed, runner not started); `POST /api/architect/handoff` maps `queue_verified: false` to HTTP 409 with that warning as the error, so the Studio can never show the false-green success banner.
- **Queue-add route.** `architect_enqueue` confirms the entry on disk after the append and raises a plain-English `ValueError` (HTTP 502) when it cannot be confirmed; the frozen exact-body `{"queued": ..., "projects": ..., "duplicate": ...}` success shape is byte-unchanged.
- **UI.** `renderQueue` disables `#runner-btn` while the queue is empty and renders the localized `queue_empty_hint` line (en/de/es) beside the frozen "Nothing queued yet" note; `handoffCompiledBlueprint` renders the 409 warning as an `err-text` line instead of the success banner; `startQueueRunner`'s JS empty guard stays as belt-and-braces.
- **Suite.** `tests/test_verified_handoff_autostart.py` (20 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.
## 38. T88 - Pre-Run Checkpoints, Per-Ticket Budgets, Living USER_GUIDE.md & Auto CHANGELOG.md

- **Problem.** An unattended overnight run could leave a project in a state the user could not roll back, one runaway ticket could stall the whole queue, and generated projects had no plain-English user guide or human-readable change history.
- **Pre-run checkpoint (`harness.py`).** `create_prerun_checkpoint` tags the repo HEAD (`backup/pre-run-<YYYYMMDD-HHMMSS>`) before the first ticket; `restore_prerun_checkpoint` hard-resets to a tag behind a `backup/pre-restore-*` safety tag (never pushes, never raises, dirty trees need confirmation). The pass records `latest_checkpoint` in the runtime overlay, and the Monitor's Finished Builds card offers a confirm-gated one-click restore (`POST /api/checkpoint/restore` 200/409, GET 405, en/de/es parity).
- **Per-ticket budgets (`config.py` + `harness.py`).** `max_ticket_minutes` (15) / `max_ticket_tokens` (0 = unlimited) are presence-conditional keys; `_ticket_budget_hit` guards both the top of the attempt loop and the post-loop boundary through the injected `_monotonic` seam, so a runaway ticket is marked blocked with a plain-English line and the queue advances to the next ticket.
- **Living documents (`harness.py` + `architect_compiler.py`).** `append_changelog_entry` prepends one newest-first `- T<N> — title` entry under `## [Unreleased]` (deduped, skeleton-creating, never raises); the overnight pass appends per completed ticket and lands them in an end-of-pass docs commit; the compiler universal defaults + BASE_ARCHITECTURE.md section 21 require every generated project to maintain `USER_GUIDE.md` (warm plain English) and `CHANGELOG.md` in the same commit as the change; the Studio injects a bounded project-guide excerpt (question-gated in self-mode so the frozen `target_path=None` prompt shape stays byte-green).
- **Suite.** `tests/test_checkpoints_budgets_guides_changelog.py` (46 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 39. T89 - Target-Repo .venv Interpreter Fallback & Persistent Queue Removal (✕)

- **Problem.** Scoped verifies pinned to `.venv/bin/python` (or its Windows twin) died with rc=127 in target projects without a local venv, and the Monitor's queue ✕ button silently reverted whenever the stored entry path did not string-match the removal target.
- **Interpreter fallback (`harness.py`).** `resolve_verify_cmd` rewrites a missing `.venv/bin/python` / `.venv\Scripts\python.exe` leading token - or a bare `python`/`python3` token in a repo without any `.venv` - to the quoted harness interpreter (injectable `fallback_python`, default `sys.executable`; the plain-English line "No local .venv found in target project — running tests with harness Python interpreter" rides the injected `_log` seam); `run_scoped_verify` keeps the T56 `.git` gate, so a non-repo cwd stays byte-identical.
- **Cross-platform manifests (`architect_compiler.py`).** `build_tasks_prompt` adds the portable `python -m pytest ... -q` rule for projects without an existing `.venv`; `_manifest_for_validation` maps those prefixes onto the strict `VERIFY_PREFIX` form in a validation copy, so `config.validate_manifest`'s harness rules stay byte-strict.
- **Persistent queue removal (`architect_compiler.py` + `dashboard.py`).** `remove_queue_entry` matches stored paths through `_queue_path_keys`/`_queue_paths_match` (exact, then expanduser+normpath, then realpath for symlinked folders); `removeQueueProject` re-renders via `loadState()` only on `removed === true` and otherwise surfaces the localized `queue_remove_failed` err-text banner (en/de/es parity). `queue_entry_present` stays exact-match (T87 pin).
- **Suite.** `tests/test_venv_fallback_and_queue_remove.py` (46 tests, sections A-E); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 40. T90 - One-Round Concise Discovery & Automatic Privacy / Anti-Spam Defaults

- **Problem.** Brainstorming could drag non-technical users through open-ended multi-turn interrogation, and compiled projects left privacy (harvestable contact details, unrequested tracking/CDN leakage) and verification rigor to chance or to the user's prompting.
- **One-round discovery pacing (`architect_compiler.py`).** `ARCHITECT_SYSTEM_PROMPT` gains an appended one-round rule: at most one brief round of 2-3 high-impact clarifying questions when key intent is missing, then sensible technical/layout defaults decided on the user's behalf and the `<spec>` build plan presented on the very next turn (immediately on enough context or "just build it"); the frozen T34 multi-turn contract and every ordering pin stay byte-identical (append-only, first occurrences untouched).
- **Privacy & anti-spam defaults (BASE_ARCHITECTURE.md §22).** New BASE section makes contact protection (click-to-reveal / safe contact form, never raw harvestable mailto links or phone numbers) and zero unrequested tracking/analytics/external-font/CDN leakage an automatic default - "Local by default", "Automatic, not opt-in" - baked into blueprints and tickets without asking; the system prompt, `build_architecture_prompt`, and `build_tasks_prompt` all carry the clause.
- **Proportional stack & rigor (BASE_ARCHITECTURE.md §23).** Static sites / simple client-side pages (GitHub Pages, landing page, portfolio) ship as standalone `index.html` / `styles.css` / `script.js` with lightweight plain pytest verification (stdlib `html.parser` DOM structure, click-to-reveal contact safety, zero console/syntax errors) - never an invented Python static-site generator unless the user explicitly asks; the full Two-Step TDD coverage rigor stays reserved for Python applications, CLIs, data pipelines, and backend logic.
- **CHANGELOG currency.** `harness.append_changelog_entry` lands the missing T89 bullet and the T90 bullet under `## [Unreleased]` (newest-first) so beard-harness's own CHANGELOG.md stays completely up to date alongside tasks.json.
- **Suite.** `tests/test_concise_discovery_and_privacy_defaults.py` (38 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.
## 41. T91 - User-Intent End-to-End Outcome Tests in Compiled Blueprints

- **Problem.** Compiled projects could verify wiring instead of outcomes: a feature ticket passed on a bare HTTP 200 or a tautological `assert True` stub while the end user's actual journey - the rendered page, the produced file, the persisted UI state - went unverified.
- **User-intent outcome invariant (BASE_ARCHITECTURE.md §24).** Every feature ticket must verify observable end-user behavior - full input to rendered output, persisted file, or interactive UI state change - never bare endpoint wiring (an HTTP 200 without a state change proves nothing) and never tautological stubs, with user journeys derived from the user's stated goal per project type (websites: rendered content + interactive controls + privacy/anti-spam behavior; CLIs/tools: real sample input producing valid output files; stateful UIs: persistence across reload). Outcome tests pair with - never replace - structural unit tests at the rigor §23 scopes.
- **Prompt clauses (`architect_compiler.py`).** An appended `ARCHITECT_SYSTEM_PROMPT` segment plus rule bullets in `build_architecture_prompt`, `build_tasks_prompt`, and `build_tests_prompt` (first touch of the tests builder since T68) bake the invariant into every compiled blueprint; all additions are append-only string continuations inside existing statements, so every frozen substring, ordering pin, builder signature, determinism guarantee, and layer-injection behavior stays byte-identical.
- **Changelog currency.** `harness.append_changelog_entry` lands the T91 bullet under `## [Unreleased]` (newest-first) so beard-harness's own CHANGELOG.md stays current alongside tasks.json; the T90 manifest pin is normalized to the count-independent T86 pattern so later appends never break it.
- **Suite.** `tests/test_user_intent_outcome_tests.py` (44 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 42. T92 - Live Studio Chat Context Compaction, Repeat-Edit Loop Guard & Bounded Domain Event Log

- **Problem.** Long Studio brainstorming transcripts grew past the local model's VRAM context budget turn by turn (bulky `<workspace_read_result>` inspection dumps dominated), and the BoA retry loop could burn the full temperatures x tries GPU-token budget re-emitting the identical patch against the identical failure signature across temperature boundaries.
- **Context compaction (`architect_compiler.py`).** `compact_studio_history` is a pure, deterministic, never-raising fold: when total message characters (system prompt included) exceed `COMPACT_MAX_CHARS` (14 000), every system message is preserved verbatim, the latest `<spec>` and `<vision_update>` messages survive even when older than the window, the most recent `COMPACT_KEEP_RECENT` (6) non-system messages stay verbatim (minus bulky `<workspace_read_result>` dumps over `COMPACT_BULKY_DUMP_CHARS` (1 500), which fold even inside the window), and everything else folds into one deterministic `[Compacted earlier session recap]` system note. `dashboard.architect_chat_send` runs it once before the first planner dispatch and surfaces the plain-English domain line "Compacted N earlier Studio turns to keep VRAM context fast" on stdout + the bounded event log; the T79 bounded-distill functions stay untouched and every frozen short-chat pin stays byte-identical (no-op below budget / nothing foldable).
- **Repeat-edit loop guard (`harness.py`).** `compute_edit_signature` SHA-256-signs the normalized candidate file contents (CRLF->LF, per-line trailing-whitespace strip, sorted paths) plus the attempt's failure fingerprint; `detect_repeat_edit_loop` breaks the BoA retry loop early - across temperatures, unlike the frozen §3.5.4 consecutive-fingerprint breaker - straight into the existing escalation / stall-decomposition / morning-triage machinery with "Detected repeated identical patch on T9 — escalating early to save GPU time". The AttemptRecord shape, the §3.5.4 breaker, and the budget/cutoff/stall gates stay byte-identical; the guard only tracks the verify-failure retry path (where a candidate patch exists). The stale T6-era attempt-count pin in `tests/test_harness.py` (`test_fingerprint_breaker_escalates_early`) is updated to the new guard behavior (T91 normalization precedent); the §3.5.4 mechanism itself stays byte-identical.
- **Bounded domain event log (`harness.py`).** `log_harness_event` appends plain-English domain lines (BASE_ARCHITECTURE.md §20) to the rotating `logs/beard-harness.log` - `RotatingFileHandler`, 5 000 000-byte cap x 3 backups - masking secret-shaped tokens through the reused `write_guard.HYGIENE_SECRET_RES` + `mask_secret` shapes (fail-closed: a masking problem never writes an unmasked line). Compaction, loop-guard, full-suite-checkpoint, and thermal-pause events ride stdout alongside the file; `logs/` joins `.gitignore` so rotated `.log.1/.2/.3` backups stay completely untracked.
- **Suite.** `tests/test_context_compaction_and_loop_guard.py` (55 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 43. T93 - AST Symbol Subgraph Caching & Cross-Project User Preferences Memory

- **Problem.** The ticket-prompt repo map dumped every module's full signature surface into every context window, and Studio's communication memory stopped at the project boundary - recurring style, privacy and stack defaults had to be re-explained in every new project.
- **Symbol subgraph cache (`repo_map.py`).** `build_symbol_graph` parses every matching `*.py` file once (top-level signature lines, raw + in-repo-resolved imports, called names, top-level symbol names) and caches the per-file mtime + SHA-256 record in `.harness_repo_graph.json` at the mapped repo root (atomic `.tmp` write, corrupt cache silently rebuilt, broken source skipped, never raises); `query_relevant_subgraph` BFS-es over in-repo import edges in both directions + name-matched call edges and renders only the compact deterministic `relpath: signature` neighbor lines relevant to the given scope files (`max_hops` default 1, clipped to `max_chars` 4000 with the T4 `MIDDLE_SEPARATOR` convention) - unrelated modules never leak in. The T4 `build_repo_map` API stays byte-identical (append-only additions); the `harness.py` ticket-prompt wiring is deliberately deferred to a follow-up ticket.
- **Cross-project preferences memory.** `config.user_preferences_file` (default `user_preferences.md` at the harness root, gitignored, presence-conditional validation per the T88 rule) names the opt-in document; `architect_compiler` gains the T74-discipline trio (`load_user_preferences` - `''` when missing/unreadable/whitespace-only, no scaffold fallback; `save_user_preferences` - sanitized + capped at 40 lines + atomic; `remember_user_preference` - normalized clause bullet with case-insensitive dedupe + `# User Preferences` header on create) + `extract_preference_statement` (the "remember that I prefer ..." / "remember: I prefer ..." / "remember I prefer ..." trigger family) + the bounded `[User Preferences]` block (header + hard-sliced body, 2000-char cap, T88 slice precedent). `dashboard.architect_chat_send` stores a triggered preference before the dispatch ("Remembered your preference: <clause>" on stdout + `harness.log_harness_event`) and rides the block on every Studio chat regardless of `target_path` - the frozen `target_path=None` shape stays byte-identical while the document is absent; the My Preferences drawer + `GET/POST /api/user-preferences` routes (400/502 JSON errors, en/de/es parity) mirror the T74 profile seam.
- **Suite.** `tests/test_ast_graph_and_user_memory.py` (75 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 44. T94 - Live Discovered-Models Picker + One-Round Read-Only Implementer Inspection + Colibri Engine Support

- **Problem.** Studio could only chat through the configured role endpoints (or the auto-mode studio sidekick) with no way to reach a discovered-but-unassigned model; a failed implementer attempt had no bounded way to inspect the worktree before retrying; and the Colibri VRAM+RAM+NVMe MoE engine had no first-class discovery/preset/doctor story.
- **Live picker + model_override.** `GET /api/roles` gains additive `discovered_models` (the live `config.discover_local_models()` list through the never-raise `dashboard._discover_local_models` seam, loopback chat-url enrichment from `endpoint:<engine>:<port>` sources, dir-sourced entries keep `url: None`, capped at `DISCOVERED_MODELS_CAP` 24) and `preset_labels` next to the frozen `roles`/`single_model` keys; the frozen `#chat-role` dropdown keeps its options and appends an `<optgroup label="Discovered Models">` whose entries carry `data-url`; `sendChat()` sends `model_override: {url, model}` for a discovered selection and omits `role`. `dashboard.architect_chat_send` gains the trailing `model_override` kwarg - an explicit override wins over the studio_guide sidekick and routes through `_override_chat_completion` (role temperature/timeout preserved, thermal guard rides, no managed server started), malformed shapes raise `ValueError` at the seam and a 400 at `POST /api/architect/chat`; `_chat_send_with_role` passes the override through signature-checked, dropping it for frozen seams that lack the parameter.
- **One-round read-only implementer inspection.** On an `implementer` attempt whose reply carries a `<read_request>`, `harness.execute_ticket` fulfills it exactly once per `(temp, try_no)` attempt through the T51 compiler helpers (`extract_read_request` / `format_read_result_block` - write_guard sandbox enforced inside `read_workspace_slice`; `.env` / `..` traversal refusals become inline notes), appends the assistant reply + grounded `<workspace_read_result>` block and re-calls the chat seam once; zero extra calls without a request, non-implementer roles skip the round, and the lazy-import helper never raises (a broken protocol degrades to the frozen no-blocks path).
- **Cached subgraph ticket-prompt repo context.** `harness._repo_context_blob` prefers the T93 cached 1-hop AST symbol subgraph (`query_relevant_subgraph(max_hops=1, max_chars=4000)`) around the ticket's `scope_files` - unrelated modules never leak into the context - and falls back cleanly to the full T4 `build_repo_map` dump when `scope_files` is empty, the subgraph query yields nothing, or the query fails; the `build_ticket_prompt` signature and the frozen repo-map prompt pins stay byte-identical via the fallback.
- **Colibri first-class.** `config.DISCOVERY_ENDPOINTS["colibri"] = (8000,)` + the `"colibri"` engine preset (all four configured roles + the `studio_guide` sidekick on `http://127.0.0.1:8000/v1/chat/completions`, `roles_mode: "manual"`, `backend.managed_by_harness: False`, `runtime.chat_timeout_sec: 1800`); `run_doctor` probes `:8000` automatically through the endpoints registry; the dashboard label is `"Colibri (VRAM + RAM + NVMe MoE)"` (`dashboard.PRESET_LABELS`, served as the additive `preset_labels` payload key). `COLI_PARK=1` parks idle weights to NVMe between calls - operator-side env, documented here, not a config key.
- **Suite.** `tests/test_model_picker_and_implementer_read.py` (38 tests, sections A-E); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 45. T95 - Static ui/ Asset Extraction & Historical tasks_archive.json Rotation

- **Zero-build static ui/ assets (`dashboard.py` + `ui/`).** The ~2,900-line inline page body (raw-string HTML + `<style>` + `<script>`) now lives as standalone files - `ui/index.html` (page shell + markup with `__UI_STYLES__`/`__UI_SCRIPT__` tokens), `ui/styles.css`, `ui/app.js` (carries `const I18N = __I18N_CATALOG__;`) - and `index_html()` reassembles them byte-identically behind the unchanged `_INDEX_HTML_CACHE` memo: still exactly one inline `<script>` block, no `<link>`/`<script src>` (the frozen §11.5 integrity pins pass untouched). New read-only `/ui/` GET routes serve the allowlisted assets (`/ui/styles.css` text/css, `/ui/app.js` text/javascript, `/ui/i18n/<lang>.json` application/json) through `write_guard.safe_workspace_read_path` containment: 400 on traversal/malformed paths (`..` components, percent-encoding, control chars, symlink escapes), 404 on non-allowlisted or missing files. `dashboard.py` drops from 6,547 to 3,701 pure-Python lines; all `/api/...` route literals stay registered in the Python source for the source-scanning integrity suite.
- **Per-language localization files (`ui/i18n/`).** The ~400-line inline `I18N_CATALOG` literal is replaced by `ui/i18n/{en,de,es}.json` (UTF-8, one table per language) aggregated at import by `load_i18n_catalog(i18n_dir=None)` (sorted scan; malformed/non-object files skipped; missing directory reads empty). `dashboard.I18N_CATALOG` stays the aggregated dict, so every frozen parity/`data-i18n` pin passes unchanged; the embedded page object keeps the default language (`en`) first, keeping the assembled page byte-identical.
- **Opt-in historical rotation (`config.py` + `harness.py`).** `config.archive_completed_tickets(tasks_path, archive_path, keep_recent=10)` moves older `done` tickets (numeric-id ranked) out of `tasks.json` into the `tasks_archive.json` `archived_tickets` list - atomic unique-tmp writes (`_atomic_write_json`), idempotent, accumulating + id-deduped across rotations, never moves pending/blocked or non-`^T\d+$` tickets, writes nothing when nothing moves, and returns `{"ok", "moved", "kept", "error"}` dicts instead of raising. The hook `harness.maybe_archive_manifest(cfg, repo_root, manifest_data)` fires at the top of `run_overnight_pass` only when the presence-conditional `auto_archive_completed` config flag (seed `False`) is true - the repo's own `tasks.json` stays intact for `test_invariants.py` while opt-in external projects rotate cleanly; the refreshed manifest rides the pass.
- **Archive-aware id numbering (`config.py` + `architect_compiler.py` + `dashboard.py`).** `validate_manifest` gains an optional `archived_ids` whitelist (frozen default behavior unchanged) so `depends_on` refs to archived tickets validate; `_manifest_prior_ids`/`load_existing_context` scan `tasks ∪ tasks_archive` so `normalize_manifest_ticket_ids` (compile/expand continuation) numbers above the archived max; `architect_batch_prompts` derives its max ticket number from both files (`_max_ticket_number`).
- **Suite.** `tests/test_ui_split_and_task_archive.py` (27 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 46. T96 - Calm, Modern Dark-Slate Dashboard Redesign & Beginner-Friendly Progressive Disclosure

- **Problem.** The dashboard's flat single-column stack gave beginners no clear "next step" signal, cramped every card, and buried the low-level diagnostics at the same visual weight as the primary actions, while the legacy palette lacked a coherent dark-slate token system.
- **Dark-slate design tokens (`ui/styles.css`).** `:root` now defines the 60-30-10 calm palette - `--bg-canvas` / `--bg-surface` / `--bg-elevated` / `--border-subtle` / `--text-primary` / `--text-secondary` / `--accent-primary` / `--status-ok` / `--status-warn` / `--status-err` + `--on-accent` - and remaps every legacy alias (`--bg`, `--panel`, `--panel-2`, `--border`, `--text`, `--muted`, `--accent`, `--green`, `--red`, `--yellow`, ...) onto the new tokens, so every T24-T95 rule and inline `var()` reference keeps resolving. No pure-black canvas / pure-white text glare; every text/accent/status pair clears WCAG AA 4.5:1 across all three surfaces (enforced by `tests/test_modern_ui_redesign.py` section E).
- **Clear action hierarchy + ergonomics.** Solid high-contrast accent primary CTAs (`button.primary` + the restyled `.inline-build-cta`), subtle bordered secondaries, muted danger styling on `#stop-btn` / `#stop-all-btn` / `#undo-merge-btn` / `#restore-checkpoint-btn` (`class="secondary danger"`); comfortable 38px click targets, `translateY(1px)` `:active` press feedback, `opacity: 0.5` + `not-allowed` `:disabled`, one consistent `2px solid var(--accent-primary)` `:focus-visible` outline (offset 2px) across buttons/inputs/selects/textareas/summaries, an unmistakable active top-nav tab (elevated surface + accent indicator bar), and a `prefers-reduced-motion` block that cleanly suppresses every animation/transition.
- **Structured grid + progressive disclosure (`ui/index.html`).** The Monitor workspace cards now live in a responsive `.monitor-grid` (2 columns >= 1200px, single column < 900px) in unchanged DOM order (the frozen T27 information-architecture order survives), with a 12px card radius, 22px-24px padding, hairline borders and `tabular-nums` numerals for GPU temperature / memory / progress / ETA; Morning Report (`#report-card`), Build Telemetry (`#analytics-card`) and Project Readiness (`#readiness-card`) fold into collapsible `<details class="card drawer">` disclosure drawers (summary headers keep every `data-i18n` key) while the Finished Builds card stays a visible section - beginners see a calm dashboard, power users keep 1-click access to every metric.
- **Zero regression.** Every frozen element id, inline handler, `data-i18n` key, `visual_qa.WALKTHROUGH_STEPS` selector, attribute-adjacency pin (`#runner-btn` / `#compile-btn` / `#approve-plan-btn` / `#stop-all-btn`) and the single-inline-`<script>` assembly survive byte-intact; `ui/app.js` and `dashboard.py` stay untouched (the JS-rendered DOM already carries the styled classes; the `index_html()` assembly + cache memo are unchanged).
- **Suite.** `tests/test_modern_ui_redesign.py` (26 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines (no runtime-module lines added - the change is CSS/markup/docs only).

## 47. T97 - Release Hardening: Apache-2.0 Migration, Public-Repo Hygiene & Pre-Push Audit Fixes

- **Problem.** Before publishing beard-harness to a public GitHub repository, a read-only security/concurrency/reliability audit of all ten runtime modules (~17,200 lines) returned no High findings but 5 Medium + 10 Low, and the repo still carried an MIT license, no SPDX headers, no `.env`/`.clinerules` ignore rules, and a Pre-Alpha status the README did not disclose.
- **License migration (M-2).** `LICENSE` replaced with the official Apache-2.0 text (Copyright 2026 Marcus Eley (TrustyBeard)), a concise `NOTICE` attribution file added, `# SPDX-License-Identifier: Apache-2.0` headers added as line 1 of all ten runtime modules (the module docstring stays the first statement), and the deliberate `test_release.py` MIT pin flipped to `test_license_is_apache_2`. The README gains a Pre-Alpha WIP callout, a POSIX (Linux/macOS) platform note documenting the `fcntl` / `os.killpg` requirement (M-4), and a `## License` section - every frozen literal and `##` section from `tests/test_invariants.py` survives byte-intact.
- **Public-repo hygiene (M-3).** `.gitignore` gains `.env`, `.env.*`, `.clinerules` and `harness_config.json.lock` (the new overlay-lock sibling); `check_repo_hygiene() == []` plus a new tracked-JSON machine-fact scan (the T65 note's descriptive macOS-Users-shaped literal rephrased).
- **Audit fixes (M-1, M-5, L-1..L-6).** M-1: `config.write_config_json` (overlay-flock + unique-tmp atomic writer) replaces the apply-preset route's bare `write_text`. M-5: `architect_compiler.validate_run_cmd` tokenized gate - string commands carrying shell metacharacters are refused with rc 125 before `subprocess.run`, argv lists stay shlex-quoted. L-1: `dashboard._safe_error_text` masks hygiene-shaped literals; `_send_json` masks any `error` string on status >= 500. L-2: `do_GET`/`do_POST` are thin catch-all wrappers around `_dispatch_GET`/`_dispatch_POST` - an unexpected route exception answers with a masked JSON 500 (a response-started guard drops the connection once headers are out). L-3: `repo_map._save_graph_cache` uses a unique mkstemp tmp (str/Path tolerant). L-4: `_register_atexit_cleanup` arms the model-server cleanup guard once per process, with a fake-atexit identity check keeping the frozen T81 registration pin green. L-5: `harness.run_cmd`'s timeout killpg is `OSError`-guarded (pid race). L-6: `sys_version = ""` suppresses Python-version disclosure in the Server header.
- **Suite.** `tests/test_release_readiness_and_license.py` (32 tests, sections A-G); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.
