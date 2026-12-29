# Harness Architecture Rules (beard-harness self-upgrade only)

These rules activate ONLY when the compile target is beard-harness itself
(self-upgrade detection: sentinel modules or project name). They encode
the harness's own strict invariants; a foreign project never inherits
them.

## 1. Zero dependencies

- Runtime is 100% Python standard library - no third-party packages in
  the runtime import graph of the ten modules: config.py, boa.py,
  repo_map.py, server_ctl.py, harness.py, queue_runner.py, dashboard.py,
  architect_compiler.py, write_guard.py, visual_qa.py.
- pytest is test-only; it never appears in a runtime import.

## 2. Module layout

- Exactly the ten-module layout above; a new module requires an
  ARCHITECTURE.md amendment first.

## 3. Invariant gates

- tests/test_invariants.py scans every runtime module: stdlib-only
  imports, no real home-directory literals, no drive-letter literals, no
  host:port literals outside config.py, and ticket-manifest shape rules
  (unique ^T\d+$ ids, acyclic depends_on, scoped zero-skip verify
  commands).
- Every runtime change keeps the full suite green with zero skips.

## 4. UI integrity

- The dashboard ships exactly one <script> block; every getElementById
  target, onclick handler, and fetch route literal stays wired, and no
  external CDNs or frameworks appear.

## 5. Per-project memory isolation

- LESSONS.md is strictly per-project: beard-harness's own lessons never
  leave this repository, are never copied into another project, and are
  never injected into another project's compile prompts.
- A self-upgrade compile may read the harness's own LESSONS.md; a
  foreign target always starts from an empty memory and accumulates
  only its own lessons.

## 6. Overwrite-protection safety lock (ARCHITECTURE.md §15.1)

- Every function that copies, backs up, merges, or overwrites files onto
  disk must pass write_guard.assert_write_guard_verified() first and
  must reference write_guard in its source so the runtime meta-test can
  audit the coverage.
- The visual-QA pilot (visual_qa.py) stays 100% stdlib: no Playwright,
  no Selenium, no third-party browser libraries - only urllib.request,
  raw-socket WebSocket framing, and native OS screenshot/input tools.

## 7. Expansion lifecycle, i18n and telemetry (ARCHITECTURE.md §16-§17)

- Expansion rounds run the explicit 5-stage lifecycle Plan -> Review ->
  Act -> Test -> Review-Tests. Every round records its
  expansion_round_<N>_base checkpoint git SHA and its 5-stage trace, and
  a stalled ticket is isolated in its own agent/expand-<round>-<id>
  worktree whose branch is discarded on failure, so it can never dirty
  an earlier green commit.
- Red-first discipline binds the expansion loop: test suites pass
  validate_test_source and the collect-only sanity gate before the
  implementation is attempted, and every expansion ticket obeys the
  zero-skip and verify_cmd-prefix invariants exactly like seed tickets.
- Sub-step ids (^T\d+_s\d+$) are runtime-only decomposition units: they
  never enter tasks.json, so the manifest invariant gates (TICKET_ID_RE
  and test_invariants.py) stay intact and are never relaxed.
- The dashboard localization catalog is pure stdlib data (en/de/es)
  embedded in the single <script> block; translation never renames or
  removes a frozen DOM id, and the UI integrity gate (§4) still covers
  every new endpoint, handler, and data-i18n key.
- The build-telemetry ledger (.harness_analytics.json) is a runtime
  artifact: it is gitignored, written atomically, and read back only by
  the Monitor tab; token accounting stays on the pure boa estimator and
  the execute_ticket (ok, detail, attempts) contract is untouched.

## 8. Repository hygiene scan (ARCHITECTURE.md §15.4)

- write_guard owns the single source of truth for the raw machine-fact
  patterns (HYGIENE_HOME_RE / HYGIENE_USERS_RE / HYGIENE_WINDOWS_RE /
  HYGIENE_SECRET_RES), the generic placeholder-name set, the
  prompt-keyword exclusion, and mask_secret(); every scanner reuses
  them instead of re-deriving patterns.
- merge_completed_build runs check_repo_hygiene() on the merge target
  and raises WriteGuardError on any finding, so POST /api/merge answers
  423 with masked findings; GET /api/hygiene serves the same scan to
  the Monitor tab's hygiene button.
- The patterns are assembled from fragments so the scanner modules
  never contain a contiguous machine-fact literal themselves, keeping
  the §3 invariant gates green.
- Test-fixture hygiene: validate_test_source rejects raw secret-like
  literals in generated tests and guides synthetic construction, and
  the append-only invariant test_test_files_do_not_contain_raw_hygiene_fixtures
  AST-scans every tests/test_*.py literal, so neither human commits nor
  expansion waves can ever self-trigger check_repo_hygiene.

## 9. Context-aware Studio chat (ARCHITECTURE.md §8.1/§14.4)

- The chat context block is read strictly from the workspace folder the
  user pointed `target_path` at; harness memory and other projects'
  artifacts never leak into it (§5 isolation holds for chat as well).
- The block is bounded (`boa.clip`, `STUDIO_CONTEXT_CLIP`) so large repos
  can never overflow the chat window; the harness rule layer joins only
  when the pointed-at target is a self-target (sentinel detection).
- `sendChat()` reads the existing `#compile-target` field — no new DOM
  id, no new fetch route, so the §4 UI-integrity gate stays green — and
  the seam call remains signature-checked so frozen one-arg monkeypatches
  keep working (§11.4).

## 10. Plan/Act mode + approved-plan handoff (ARCHITECTURE.md §14.5)

- The Studio defaults to **Plan Mode**: brainstorming is read-only and
  Build Project Files is gated behind an explicit plan approval, so the
  stateless compile loop never runs on half-formed chatter.
- `distill_approved_plan` is deterministic and stdlib-only: it strips
  greetings, acknowledgements, meta questions, and the CONSENSUS framing
  lines while preserving bullets, file paths, signatures, constraints, and
  versions; the consensus block survives verbatim under `## Agreed
  Specification`, and an empty result falls back to the raw transcript so
  the handoff can never be worse than the unflagged path.
- The handoff artifact `.harness_approved_plan.md` is written best-effort
  into the expanded target and git-ignored (§8 scanner stays clean; the
  §9 hygiene list records the T50 addition).
- The approval handoff resets the buffer via `chatHistory.length = 0`,
  keeping the frozen two-occurrence `chatHistory = []` integrity pin exact;
  ten i18n keys ship in en/de/es, and no new routes or ids bypass the §4
  UI-integrity gate.

## 11. Sandboxed Studio file inspection (ARCHITECTURE.md §14.6)

- Chat-side file access is read-only, target-bounded, and policy-enforced
  by `write_guard.safe_workspace_read_path`: traversal, symlink escape,
  `.git`/`.venv` internals, and secret-named files are refused with
  `WriteGuardError` before any byte is read; the validator joins no
  attestation path, so the §15.1 write-lock semantics are unchanged.
- Readers clip everything (`boa.clip` slice + result budgets) so large
  files stay compact in the chat window; grep is a literal substring match
  that prunes dot-directories and skips symlinked files, null-byte
  binaries, and files over 1 MiB.
- The `<read_request>` loop in `architect_chat_send` is bounded
  (`MAX_CHAT_READ_ROUNDS = 3`, ≤ 4 seam calls), feeds per-item failure
  notes back for self-correction, and always strips protocol blocks from
  the returned reply; `target_path=None` keeps the byte-identical frozen
  system prompt and the single seam call (§11.4).
- The user-pasted-complete-spec fast path is an additive
  `ARCHITECT_SYSTEM_PROMPT` clause that preserves every frozen substring
  and ordering pin; T51 ships no new routes, ids, or HTML.
- T82 (ARCHITECTURE.md §32) extends the same loop with
  `<list_dir path="..."/>` directory listings: `list_project_dir` is a
  total never-raising single-level reader (sandbox-contained, noisy
  internals pruned, byte sizes, bounded entries), the tag rides the same
  round cap with `<read_request>` precedence, and protocol stripping +
  distill-noise coverage keep tags and listings out of user-visible
  replies.

## 12. Fork & publish etiquette (ARCHITECTURE.md §14.7)

- These rules govern the harness's behavior toward EXTERNAL (forked)
  compile targets; the self-upgrade preamble above still applies to
  beard-harness itself, which the self-target sentinel gate exempts.
- `configure_local_blueprint_exclude` never modifies a fork's
  `.gitignore` (committed, PR-visible) and never touches beard-harness:
  blueprints are hidden locally via `.git/info/exclude` (idempotent,
  pre-existing lines preserved, linked-worktree `gitdir:` files
  resolved), so upstream diffs stay clean source and tests.
- `publish_blueprints_to_branch` is the explicit human opt-in: the
  hygiene scan runs first (findings raise `WriteGuardError`, route 423),
  then `git add -f` stages the existing blueprints and a local commit
  ("docs: publish validated beard-harness blueprints") lands on the
  active branch. The no-push invariant is absolute: zero push/remote
  commands, and the worktree-to-main merge gate stays human.
- The Studio surface is additive: `#publish-blueprints-btn` +
  `publishBlueprints()` + the `publish_blueprints` i18n key in en/de/es
  (catalog symmetry intact); no new DOM ids beyond the button, and the
  frozen UI-integrity/i18n/ux gates stay green without edits.

## 13. Living Project Vision lifecycle (ARCHITECTURE.md §14.8)

- VISION.md is a git-ignored, living project artifact: it joins
  BLUEPRINT_FILES so forks hide it via `.git/info/exclude` (publishing
  stays an explicit opt-in), it is never committed by the compile flow
  (it never enters `written`), and a deterministic bootstrap on project
  import infers an initial version from the README / repo map without
  ever overwriting an existing one. It is read/written at the source
  checkout, never from an isolated worktree (which carries only tracked
  files).
- Studio chat injects the verbatim `<missing_vision>` onboarding cue when
  VISION.md is absent and the `<project_vision>` north-star (plus the
  `<vision_update>` protocol) when it exists; `<vision_update>` blocks in
  replies are saved atomically to the target's VISION.md and always
  stripped from the visible reply. The frozen byte-identical system
  message for `target_path=None/""/nonexistent` stays exact - vision
  injection lives only inside `studio_context_block` for existing dirs.
- The scope-creep guard (`evaluate_scope_alignment`) refuses out-of-scope
  expansions BEFORE any side effect (prepare/backup/merge) and honors an
  explicit `force_override`; the expansion prompt carries
  `<project_vision>` + lessons + completed-ticket context, and fully
  checked v1.0 ship criteria surface as `v1_ready` with a ship-now
  directive.
- The Studio surface is additive: a `#vision-drawer` (Project Vision
  details drawer: `#vision-text`, `#vision-load-btn`, `#vision-save-btn`,
  `#vision-output` + `loadVision()`/`saveVision()`), a scope-blocked
  "Override Vision & Build Anyway" flow in `expandProjectScope`, and the
  `project_vision`/`vision_load`/`vision_save` i18n keys in en/de/es
  (catalog symmetry intact); no new DOM ids beyond the drawer controls,
  and the frozen UI-integrity/i18n/ux gates stay green without edits.

## 14. Model-context-scaled Studio budgets (ARCHITECTURE.md §14.9)

- The chat context budget scales with the planner role's optional
  `context_window` config (`compute_studio_context_budget`: 9000 baseline
  at <= 32768, 24000 @ 65536, 48000 @ >= 131072, piecewise linear in
  between) so small local models stay fast while large-context models see
  richer live workspace previews.
- Above the baseline every inner section clip (vision, architecture, repo
  map, lessons, chat rule layers) scales proportionally with the budget;
  at/below it every clip keeps its frozen value, so the default block
  stays byte-identical and the frozen bound test in
  `tests/test_studio_consensus.py` stays green without edits.
- `config.py` stays untouched: the key is read defensively
  (`_planner_context_window`), missing/garbage values fall back to the
  baseline, and the one-arg `_studio_context_block` call shape survives -
  no frozen seam pin (§11.4) is touched. Compile prompts keep their
  current clips; only the Studio chat context scales.
- **T54 carry-over closed (T61).** The stale carry-over note ("add
  `context_window` to the shipped planner config") is obsolete: the
  shipped `harness_config.json` already pins
  `planner_and_triage.context_window: 300000` (and `max_tokens: 32768`),
  so live Studio chats already run at the 48000-token budget and no
  further config work is needed for this section.

## 15. Worktree venv, verify normalization & one-click build (T56)

- Fresh compile/overnight worktrees get a best-effort `.venv` symlink to
  the source checkout's venv (`link_venv_into_worktree`: gated on the
  source, dangling symlinks replaced, real venv directories never
  clobbered) plus an idempotent `.venv` append to the worktree's local
  `.git/info/exclude` — `.gitignore` is never touched.
- Verify/collect commands starting with the `.venv/bin/python`
  interpreter are rewritten to `sys.executable` when the working
  directory (a repo checkout for scoped verifies) has no usable
  `.venv/bin/python` (`normalize_verify_cmd`), so worktree pytest runs
  never die with rc=127; commands with a present venv stay
  byte-identical.
- Stage 1 gets one automatic heading-repair retry when the only
  validator failures are missing canonical sections (six-section
  scaffold rule, BASE_ARCHITECTURE.md §8); a retry seam failure degrades
  to the original stage-1 errors.
- Approving a plan is one click: `approvePlan()` chains
  `approveAndBuild()`, which POSTs `/api/architect/approve-plan`
  (distilled `.harness_approved_plan.md` handoff artifact) and only on
  success sets the live status and starts the build — a failure returns
  early and never builds.

## 16. Adaptive scale tier & backend selection (T55)

- The Systems Architect confirms scale early in discovery: when user
  counts or concurrency are not obvious, `ARCHITECT_SYSTEM_PROMPT` asks
  a plain-English scale question and confirms the rough user count
  before the plan is locked.
- `architect_compiler.SCALE_TIER_RUBRIC` carries the three-tier rubric
  of BASE_ARCHITECTURE.md §9 (Tier 1 local/single-user, Tier 2
  team/early SaaS, Tier 3 high-scale/multi-tenant) and is injected as a
  `<scale_tier_rubric>` block into every Stage-1 architecture prompt,
  fresh and extending alike; an explicitly stated tier is echoed, never
  overridden by the default.
- The chosen tier and the backend/database rationale are recorded in
  VISION.md §2 (Target Users & Scale Tier), ARCHITECTURE.md §1
  (Overview), and ARCHITECTURE.md §2 (Directory Layout)
  (ARCHITECTURE.md §14.11).

## 17. Studio continuation reliability (T57)

(ARCHITECTURE.md §14.12)

- **Continuation without rewrites.** When continuing an existing project,
  the Architect may emit only the `## ` sections it changed; the compiler
  merges those amendments into the existing ARCHITECTURE.md (matched
  headings are replaced in place, new headings are appended, everything
  else is preserved verbatim). Full-document replacement remains the
  fallback, and the merge fires only on missing-section failures, so a
  healthy compile stays byte-identical.
- **Tolerant Stage-1 reading.** Stage-1 replies are accepted fenced or
  unfenced (as long as they carry `## ` headings); prose-only replies
  still fail gracefully with plain-English guidance.
- **Compact handoff.** The approved-plan digest drops over-long chatter
  lines, caps the Requirements list, and strips file-inspection protocol
  artifacts, so Stage 1 sees a compact spec instead of a transcript dump.
- **Visible progress.** The Build panel shows a stage checklist
  (Architecture, Task Plan, Red Tests) while building in an isolated
  worktree, and a failed stage reports exactly which stage failed plus
  concrete recovery advice.

## 18. Vision baseline & drift-proof vision documents (T58)

(ARCHITECTURE.md §14.13)

- **A committed baseline, a private document.** BASE_VISION.md is the
  readable guide + worked example every project's VISION.md is created
  from; your project's VISION.md stays git-ignored and personal.
- **Deterministic format.** The four sections, the '# Project Vision'
  title, the '- [ ]' ship-criteria checkboxes (3-5) and the '- '
  non-goal bullets (2-4) are a single format contract shared by the
  guide, the prompts, and the parser - so small local models produce
  valid documents every time.
- **Drift repair.** Minor formatting drift in a conversational vision
  update (numbered headings, star bullets) is repaired automatically
  before saving; anything unrepairable is saved as-is rather than
  refused.
- **Onboarding.** A brand-new project is walked through all four
  sections in plain language; an imported project's README-seeded
  draft is confirmed or refined with you before building.

## 19. Implicit product needs & the accessibility expander (T59)

- **Table-stakes by default.** Users describe features, not
  fundamentals — so the compiler infers the implicit product needs
  every program must ship anyway: clean launch/exit/reset lifecycle,
  every control wired to input with immediate feedback, safe state
  persistence and recovery, and the universal accessibility,
  screen-reader, and ergonomics baseline of BASE_ARCHITECTURE.md §10.
- **Confirm before locking.** The Architect's discovery dialogue
  ends with a one-or-two-sentence plain-English confirmation of the
  inferred behaviors and built-in accessibility defaults before the
  plan is locked, dropping anything the project's VISION.md Explicit
  Non-Goals exclude.
- **Enforced at every stage.** Stage 1 designs for every inferred
  need, Stage 2 guarantees at least one ticket per category, and
  Stage 3 writes failing-first red tests for each item — all carried
  by an `<implicit_product_needs>` block injected into every prompt.
- **Static audit.** `write_guard.audit_ui_accessibility_and_wiring`
  polices generated UI text for unlabelled buttons, missing `alt`,
  code-like `aria-label`s, dead buttons, and sub-12px fonts.

## 20. T60 - Visual UX/UI Design, Aesthetic Craft, High-FPS Responsiveness & Resilience/Storage Baseline

- **BASE_ARCHITECTURE.md §11-§13.** §11: 60-30-10 palette tokens, layered
  depth + 8pt rhythm, Jakob's Law conventions, Fitts's Law ergonomics,
  cognitive-load safe defaults, forgiving controls, and the universal
  domain & operational profile matrix (web/desktop/TUI, mobile, games,
  CLI/DevOps, compliance, data entry, research). §12: < 100ms budgets,
  instant shell, in-memory + async persistence, rAF/deltaTime loops,
  GPU-composited batching/teardown. §13: compact delta/event history,
  retention caps, atomic writes + recovery, timeout degradation, local
  ownership + export/reset.
- **synthesize_ui_design_spec.** game/utility presets + domain-tailored
  notes; headless and non-goal projects get None; the JSON LLM seam is
  verbatim when well-formed, the deterministic preset fallback otherwise.
- **infer_implicit_product_needs.** New snappy_responsiveness +
  domain_operational_defaults categories; the persistence category gains
  §13 items; domain profiles are keyed by goal-text keywords.
- **Stage prompts.** `<ui_design_spec>` blocks ride Stage 1-3 with
  enforcement rules; compile_project synthesizes once against the target
  VISION.md; the system prompt confirms visual style + snappy defaults
  before locking the plan.
- **Static audits.** `write_guard.audit_ui_design_coherence`,
  `audit_runtime_performance_patterns` (incl. engine churn + frame-loop
  sleeps), and the `audit_generated_ui_and_perf` multi-stack aggregator
  ship as public APIs (no runtime call site this ticket).

## 21. T61 - Native coverage gate, red-first precheck, dashboard caching & manifest sync

- **Native trace coverage gate (§7).** `harness._line_coverage_gate`
  re-runs a ticket's scoped pytest suite in-process under
  `sys.settrace`/`threading.settrace` and blocks the commit unless 100%
  of the ticket's added/changed executable runtime lines are covered
  (added lines from `git diff -U0 HEAD` + untracked files;
  blank/comment/multi-line-string lines skipped; statement-fragment
  attribution via the proven t55/t56 mechanism). Enforced only under the
  real runner (`_REAL_RUN_CMD` identity guard) and only when the
  top-level `enforce_line_coverage` config flag is true; `coverage_runner`
  is the injectable unit-test seam.
- **Mechanical red-first precheck (§7).** `harness._red_first_precheck`
  blocks ticket execution - before any implementer token is spent - when
  the ticket's `verify_cmd` test files are missing from the worktree or
  already pass; real-runner only, `polish_only` exempt.
- **Dashboard caching.** `index_html()` is memoized at module level
  (byte-identical output; no more ~200 KB rebuild per 3 s auto-refresh)
  and `get_gpu_info()`'s default `runner=None` path is cached for 5 s
  (`_GPU_CACHE_TTL_SEC`); injected runners are never cached, so the
  frozen test seams stay live.
- **Import consolidation & builder de-dup.** The thirteen lazy
  `import architect_compiler as _ac` sites in `dashboard.py` fold into
  the top-level `_architect_compiler_module` binding (27 references);
  the T59/T60 derivation duplicated across the three stage builders in
  `architect_compiler.py` moves into `_compile_context_blocks` with zero
  public-signature change and byte-identical prompt output.
- **Worktree venv dedup.** `harness.main()` no longer re-symlinks the
  shared `.venv` after `setup_worktree()` - `link_venv_into_worktree`
  (§15) already owns the link and the `.git/info/exclude` append.
- **Manifest sync.** The eleven historical `pending` tickets (T8-T12,
  T14, T16-T20) shipped long ago; each was verified against its own
  `verify_cmd` suite and flipped to `done` with an evidence note.

## 22. T62 - Reload Studio: one-click in-place process restart

- **Endpoint.** `POST /api/server/restart` (ARCHITECTURE.md §5 table) answers
  `200 {"ok": true, "restarting": true}` and then replaces the process
  in-place via `os.execv(sys.executable, [sys.executable, *sys.argv])` so a
  self-upgraded beard-harness instance reloads its Python process with one
  click on the same port; `threading.Timer` holds the exec for
  `_RESTART_DELAY_SEC = 0.25` s so the JSON response flushes cleanly to the
  browser first.
- **Root-guard latch.** The timer arms only when `server.root_dir` resolves
  to the harness repo root (`_restart_target_ok`); foreign fixture/test
  roots get `403 {"ok": false, "restarting": false}`. This keeps the frozen
  loopback probe (tests/test_dashboard_ui_integrity.py) from ever exec-ing
  the pytest process - the probe serves tmp_path roots and only tolerates
  non-404/405 answers, so the refusal branch is probe-safe by construction.
- **Test seams.** The module-level `_restart_server_fn` (default `None`)
  replaces the timer path with a synchronous call when injected;
  `_exec_self` is exercised with `os.execv` patched, and a recording
  `_FakeTimer` asserts the 0.25 s / daemon / started arming - the suite
  (tests/test_studio_reload.py) never spawns a real exec.
- **Frontend.** The header carries `#reload-studio-btn` (localized via the
  `reload_studio` key in all three I18N_CATALOG languages; the key sets
  stay identical per the fork-etiquette pin); `reloadStudio()` disables the
  button, writes "Reloading Studio..." to `#status-banner`, posts the
  route, then polls `GET /api/state` every 300 ms (capped at 100 tries)
  and calls `window.location.reload()` once the restarted server answers.
- **Docs.** ARCHITECTURE.md §5 gains the route-table row, the read-only
  exception bullet, and the header-action note.

## 23. T63 - Stage-3 red-phase collection for brand-new modules

A compiled project's Red phase must pass `pytest --collect-only` before
any implementation exists, but Stage 3 of `architect_compiler.compile_project`
generates tests that import modules the manifest only declares - those
modules are not on disk yet. T63 (ARCHITECTURE.md §8.2 item 3 + §14.16)
fixes this with two layers in `architect_compiler.py`:

- **Prompt rule.** `build_tests_prompt` gains a fourth rules bullet: a
  brand-new module (not yet listed in `<repo_map>`) must be imported
  inside the `test_*()` functions rather than at module top level, so
  `--collect-only` collects cleanly in the Red phase. Additive - frozen
  prompt pins and determinism intact.
- **Stub guard.** `_brand_new_scope_stubs(manifest, target)` creates
  temporary empty stub files for exactly the brand-new scope paths:
  `.py` files, not under `tests/`, not already on disk, not escaping
  the compile target. `compile_project` Stage 3 wraps the `run_cmd`
  collect call in `try`/`finally` and unlinks every stub
  (`missing_ok=True`) before returning, regardless of pass/fail. The
  revert-on-failure logic is untouched; unknown-module imports and
  syntax errors still fail Stage 3 as before, with no stub debris.
- **Coverage-gate shape (T61 §7).** The guard avoids constructs that
  would leave trace-uncovered lines: no `except OSError` around the
  unlink (`missing_ok=True` instead), and the `finally:` keyword line
  rides the gate's statement-fragment attribution. Native
  `_line_coverage_gate` re-run with the real runner: 100% of the 27
  added executable lines covered, 0 missing.
- **Docs.** ARCHITECTURE.md §8.2 item 3 amended + §14.16 added;
  HARNESS_ARCHITECTURE.md §23 (this section); tasks.json T63 flipped
  pending -> done with the result note.

## 24. T64 - Stage-3 import hardening & the global thermal guard

Importing and continuing existing projects exposed Stage-3 edge cases
(markdown-fenced test replies, continuation compiles whose suite already
exists on disk) plus an invariant gap (the §6.7 thermal guard ran only
in the queue runner). T64 (ARCHITECTURE.md §6 item 7 + §8.2 item 3 +
§13.3 + §14.17) fixes all of them:

- **Stage-3 retries + fallback (`compile_project`).** A one-shot
  format-repair retry (T56 §14.10 pattern; verbatim "Output ONLY
  `<file path=\"tests/test_xxx.py\">...</file>` XML blocks (no markdown
  fences)." note) recovers markdown-fenced replies; the existing-tests
  continuation fallback (`_existing_suite_collect_ok`) preserves
  `verify_cmd`-referenced `tests/test_*.py` already on disk when they
  pass `--collect-only`; a one-shot `validate_test_source` repair retry
  returns the exact findings to the model for a
  `tmp_path`/concatenation rewrite. All six chat call sites (Stages 1-3
  + the three retries) route through a local `_chat` wrapper.
- **Thermal guard everywhere.** `_guard_thermal(cfg)` (module-level
  injectable `thermal_guard` seam, `None` -> lazy `harness.thermal_guard`)
  runs before every compile LLM call; `dashboard._planner_chat_completion`
  - the chokepoint every dashboard LLM call funnels through (Studio
  brainstorming, `<read_request>` rounds, `architect_compile`, scope
  expansion) - runs the module-level `harness.thermal_guard` seam before
  each call. `tests/conftest.py` gains an autouse no-op fixture keeping
  unit tests strictly zero-sleep even on a hot GPU.
- **Clean repo map + accurate self-target.** `build_repo_map` excludes
  `_REPO_MAP_EXCLUDE_DIRS` (`.venv`/`venv`/`env`/`__pycache__`/
  `node_modules`/`.pytest_cache`/`.mypy_cache`/`.git`/`.harness_backups`)
  at every depth; `detect_harness_self_target` requires ALL three
  sentinels (§13.3 amendment).
- **Coverage-gate shape (T61 §7).** The fallback's collect result rides
  a one-line ternary (`sorted(rels) if rc == 0 else None`) and every
  added branch is exercised by `tests/test_stage3_and_import_hardening.py`
  alone. Native `_line_coverage_gate` re-run with the real runner: 100%
  of the 89 added executable lines covered, 0 missing.
- **Docs.** ARCHITECTURE.md §6 item 7, §8.2 item 3 and §13.3 amended +
  §14.17 added; HARNESS_ARCHITECTURE.md §24 (this section); tasks.json
  T64 flipped pending -> done with the result note.

## 25. T65 - Incremental checkpoints & the seamless compile-to-queue handoff

Mid-build interruptions used to lose completed ticket progress and the
compile-to-queue handoff needed manual steps. T65 (ARCHITECTURE.md
§14.18) closes the gaps:

- **Per-ticket checkpoint commits.** `run_overnight_pass` (extracted
  from `main()`, behavior-identical) hands the live manifest through
  `execute_ticket` into `commit_scope`; every verify-pass commit marks
  the ticket `done`, flushes `tasks.json` atomically and stages it in
  the same `git add` as the scope files. Frozen callers keep the
  byte-identical legacy shape.
- **Sub-step checkpoints.** `_run_substeps` commits each passing
  sub-step (`checkpoint: <id>_sN`) and resets to the last checkpoint
  after a failure, so retries never wipe earlier passing code.
- **Sanitized handoff.** `sanitize_machine_facts` (write_guard
  patterns) cleans the generated `ARCHITECTURE.md` and the approved-plan
  artifact; `merge_completed_build` sanitizes a legacy dirty artifact
  in place before the §15.4 hygiene gate.
- **Branch preference + auto-queue.** `_pick_build_branch` prefers
  `agent/overnight-*` over `agent/compile-*` (frozen fallback intact);
  `compileProject()` auto-invokes `enqueueProject()` for `queue_runner`.
- **Suite.** `tests/test_incremental_checkpoints.py` (21 tests) covers
  checkpoint ordering + survival, the atomic done-flush, sub-step
  rollback, sanitization, branch preference and the one-click handoff;
  native trace coverage: 100% of the 149 added executable lines.

## 26. T67 - Universal security/observability/migration/portability baseline & periodic full-suite regression checkpoints

Generated projects needed a documented security/observability/
migration/portability floor, and the overnight loop needed a periodic
regression safety net without per-ticket full-suite overhead. T67
(ARCHITECTURE.md §14.19) closes both:

- **BASE rules §13-§16.** §13 extended with versioned state &
  non-destructive migrations (`schema_version`, forward migration
  with safe defaults after a `.bak` backup); new §14
  Security-by-Default & Input/Path Trust Boundaries, §15 Graceful
  Observability & Structured Diagnostics (`--doctor`/`/health`,
  bounded redacted log rotation), §16 Reproducible & Portable
  First-Run Packaging (`pathlib`, standard manifests, startup
  binary checks).
- **Static security audit.** `write_guard.audit_security_baseline`
  (pure regex, never raises) flags `shell=True`, `eval(`/`exec(`/
  `pickle.loads(` and wildcard `0.0.0.0` binds; the generated-file
  router runs it for `.py` alongside the performance patterns.
- **Periodic checkpoints.** `verify.full_suite_interval` (default 5,
  0/missing key disables) schedules baseline-diff full-suite
  checkpoints in `run_overnight_pass`: pristine baseline at pass
  start, a normalized full-suite re-run every N completed tickets +
  once at end of pass when tickets landed since the last
  checkpoint; regressions print as `[checkpoint]` lines and never
  block or roll back committed tickets. Hand-built cfg dicts
  without the key keep the frozen T65 shape byte-identical.
- **Suite.** `tests/test_security_baseline_and_periodic_suite.py`
  (15 tests) covers the BASE anchors, the audit patterns + router,
  the config default/validation and the checkpoint
  timing/survival; native trace coverage: 100% of the 76 added
  executable lines.

## 27. T68 - Engine quick-presets, local discovery, dynamic test caps, doctor

- **Scope.** `config.py` (discovery registry + `discover_local_models` +
  `_default_probe` probe seam, `ENGINE_PRESETS`/`apply_engine_preset`,
  `roles_mode` seed/inference/validation, `compute_ticket_test_cap`),
  `harness.py` (`DOCTOR_GUI_TOOLS`, `_safe_json_load`, `run_doctor`,
  `main()` `--doctor` argv branch), `dashboard.py` (`_doctor_report`
  seam, `POST /api/doctor` + `/api/models/discover` +
  `/api/models/apply-preset`, Monitor System Setup card, `doctor_*`
  i18n keys), `architect_compiler.py` (`_ticket_test_cap` + `test_cap`
  stage-prompt injection), root `setup.sh`, `README.md`/`ARCHITECTURE.md`
  docs, `harness_config.example.json` `roles_mode` mirror.
- **Charter amendment.** config.py's "no network" rule now permits
  bounded loopback engine probes (injectable seam, loopback-only URLs,
  short timeout); ARCHITECTURE §1 config row + §18 record it.
- **Suite.** `tests/test_engine_presets_and_doctor.py` (22 tests across
  sections A-F) + the `setup.sh` registration check grown into
  `tests/test_repo_cleanup.py`; native trace coverage: 100% of added
  executable lines.

## 28. T69 - Project adoption, stale-config guard, bounded docs context, readiness score

- **Scope.** `architect_compiler.py` (`adopt_existing_project` +
  `_top_context_role`, `guard_stale_target_config` + `_stale_get` +
  `STALE_LIMIT_PATHS`, continuation wiring before `prepare_target`,
  `_docs_context_cap` + `docs_md` in `load_existing_context` +
  `<docs>` blocks in `_existing_context_block`/`studio_context_block`,
  `import time`), `harness.py` (`score_project_health` +
  `_deep_traced_coverage` + `_health_read`/`_HEALTH_*` constants),
  `dashboard.py` (`architect_adopt` seam, `POST /api/architect/adopt` +
  `GET /api/health-score`, Studio adopt button + Monitor readiness card +
  `adopt_*`/`readiness_*` i18n), `config.py` (`context.docs_max_chars`
  seed + validation), `harness_config.example.json` mirror,
  `ARCHITECTURE.md` §19 + `HARNESS_ARCHITECTURE.md` §28 docs.
- **Guard semantics.** A target config exceeding host limits (or
  malformed/unreadable) is backed up to `.harness_backups/` and removed;
  within-limit configs are untouched; the guard never raises.
- **Suite.** `tests/test_adopt_and_health_score.py` (25 tests across
  sections A-G); native trace coverage: 100% of 294 added executable
  lines; full suite 1234 passed / 0 failed / 0 skipped.

## 29. T70 - Studio guide sidekick, strict TDD prompt generator, blueprint auto-merge handoff

- **Studio guide sidekick (`config.py`).** `STUDIO_GUIDE_ROLE`/`STUDIO_GUIDE_MAX_CONTEXT` (32768)/`STUDIO_GUIDE` template + `resolve_studio_guide(cfg, models=None)`: auto mode + a small model (configured role with `context_window <= 32768`, or discovered endpoint-sourced model) → guide endpoint dict; idle/missing/manual/garbage → `None` (planner fallback); never raises; the seed roles stay the frozen four-role set.
- **Strict TDD prompt (`architect_compiler.py`).** `build_strict_tdd_prompt(request, layers=None, read_results=None)`: rules block + file-inspection protocol + optional `<workspace_read_result>` + `## RED Suite Design` / `## GREEN Plan` / `## Gates` sections; `distill_approved_plan`-compatible; frozen system-prompt substrings untouched.
- **Dashboard.** Guide routing in `architect_chat_send` (`studio_guide_endpoint`/`_guide_chat_completion`; manual mode keeps the frozen planner path); `POST /api/architect/format-prompt` + `architect_format_prompt` seam + `formatPrompt()` UI + `format_prompt_*` i18n (en/de/es); `POST /api/architect/handoff` + `handoff_compiled_blueprint` (sanitize → bypass merge → worktree remove → queue + spawn; never raises on bad payloads); opt-in `blueprint_bypass` merge flag (`gate: "bypassed"`); `handoffCompiledBlueprint()` hooks the compile ok-branch before `enqueueProject()`; T56 one-click pins stay frozen.
- **Suite.** `tests/test_studio_guide_and_blueprint_handoff.py` (29 tests across sections A-E); native trace coverage: 100% of 279 added executable lines; full suite 1263 passed / 0 failed / 0 skipped.

## 30. T71 - Cline-style chunked file reading & surgical search/replace patch editing

- **`<edit>` patches (`harness.py`).** `EDIT_BLOCK_RE` + `_apply_edit_blocks` inside `apply_file_blocks(..., problems_out=None)`: allowed-files + strict worktree-resolve guards (silent, frozen shape); exactly-one-newline payload normalization; **unique** exact-match requirement (0 → "not found", >1 → "ambiguous" with count, empty → "empty" plain-English problems on `problems_out`); sequential per-file buffer with whole-buffer discard on any rejection; `boa.syntax_gate` (.py) / `json.loads` (.json) **before** `atomic_write` (broken patch reverted, file never corrupted); no-op patches rejected; `execute_ticket` / `_run_substeps` fold the problems into the retry error.
- **Chunked windows (`harness.py`).** `CHUNK_LINE_THRESHOLD=400` / `CHUNK_CONTEXT_MARGIN=60` / `_chunk_threshold` (optional `context.chunk_lines`, no config.py edit): oversized existing scope files render as `<file path lines="S-E">` line-numbered windows (head `1..threshold`; sub-step `line_range` → `[A-60, B+60]` clamped) + `L<n>:` symbol index (ast, broken source degrades to none) + conditional `CHUNKED_EDIT_INSTRUCTION` system sentence; the `lines=` attribute keeps `FILE_BLOCK_RE` from matching windows; new/small files stay byte-frozen.
- **Section slicing (`architect_compiler.py`).** `chunked_section_slice`: ≤400 lines verbatim; >400 → `<architecture_index>` + first 40 lines per `## ` section + truncation marker; wired into `studio_context_block` (via `_section_clip`, T54 scaling intact) and `compile_project_continuation` (copies `existing_ctx`, slices `architecture_md` before Stage 1).
- **Suite.** `tests/test_chunked_editing.py` (36 tests, sections A-E); native trace coverage: 100% of 221 added executable lines; full suite 1299 passed / 0 failed / 0 skipped.

## 31. T72 - Automatic ticket-id auto-normalization for compiler-emitted manifests

- **Helper (`config.py`).** `normalize_manifest_ticket_ids(manifest, existing_ids=None)`: pure renumbering of pattern-invalid/in-batch-duplicate ids to sequential `T<N>` from `max(existing ∪ batch valid) + 1` in array order; `depends_on` rewritten to first replacements (deduped); kept-twin ids and non-string entries untouched; non-dict shapes pass through; never raises.
- **Wiring (`architect_compiler.py`).** `_manifest_prior_ids` baseline helper; Stage-2 compile normalizes before validation (covers continuation/adopt); `expand_architecture_scope` normalizes before `_merge_manifest`; valid manifests stay byte-identical.
- **Suite.** `tests/test_ticket_id_normalization.py` (17 tests, sections A-D); native trace coverage: 100% of 67 added executable lines; full suite 1316 passed / 0 failed / 0 skipped.

## 32. T73 - Decisive "just build it" discovery + vision-driven dynamic run horizon

- **Prompt (`architect_compiler.py`).** Append-only decisive-discovery paragraph in `ARCHITECT_SYSTEM_PROMPT` (frozen pins intact); `is_actionable_goal` heuristic + `JUST_BUILD_IT_CLAUSE` constant.
- **Wiring (`dashboard.py`).** Fast-track clause only with an active target folder + actionable latest user message (`_last_user_text`); rounds-max input validated 0..12 with a plain-English error; DEFAULT_CONFIG rounds_max stays 4.
- **Horizon (`harness.py`).** `compute_dynamic_run_budget`: open v1.0 criteria -> effective rounds_max max(cfg, 12) / max_ticket_passes max(cfg, 5), never lowered; `run_expansion_round` dynamic gate + ship-ready stop + `check_off_vision_criteria` (>=2 significant tokens in done tickets' title+notes -> [x], guarded atomic write, `vision_checked_off` state trace); `requeue_blocked_with_hints` dynamic pass cap.
- **Suite.** `tests/test_dynamic_run_horizon.py` (24 tests, sections A-G); native trace coverage: 100% of 143 added executable lines; full suite 1340 passed / 0 failed / 0 skipped.

## 33. T74 - Adaptive USER_PROFILE.md communication memory, household switcher & autonomous ecosystem/stack resolution

- **Profile IO (`architect_compiler.py`).** `USER_PROFILE.md` + `USER_PROFILE_<name>.md` household profiles (git-ignored, §9 of ARCHITECTURE.md); `normalize_profile_name`/`user_profile_path` are traversal-safe; `load_user_profile`/`save_user_profile` sanitize via `sanitize_machine_facts`, cap at 40 lines (`_cap_profile_lines` drops the oldest bullets first), write through `atomic_write_text` and never raise; the scaffold carries the four plain-English sections with `non-technical` as the default comfort level.
- **Signal observer (`architect_compiler.py`).** `observe_user_turn_signals(user_message, prev_assistant_message, current_profile_md, chat_fn=None)`: confusion cues (huh? / break this down / i'm lost / too technical / terse uncertain reply after a >=200-char jargon-dense turn) and clarity engagement produce deduplicated section bullets; chat_fn condenses at the cap (failure falls back to the deterministic trim); pure, never raises.
- **Ecosystem resolver (`architect_compiler.py`).** `infer_ecosystem_and_stack(goal_text, target_dir=None)` -> `{ecosystem, stack, signals, known}` for foundry-vtt / browser-game / stream-tools / discord-bot (word-boundary cues, ECOSYSTEM_SPECS order breaks ties) plus bounded top-level markers (module.json, discord.py in pyproject.toml/requirements.txt); `_ecosystem_defaults_block` renders `<ecosystem_defaults>`; `user_profile_context_block` renders the `<user_profile>` + `<ecosystem_defaults>` pair for existing directories, '' otherwise.
- **Injection seams.** `build_architecture_prompt`/`compile_project` gain an `extra_blocks=""` keyword (`_extra_blocks_tail`; empty stays byte-identical); `compile_project_continuation` computes the blocks from the SOURCE checkout (the git-ignored profile never rides a fresh worktree); `dashboard._user_profile_context` appends the pair to the Studio system prompt only when a target folder is active (the frozen target_path=None shape never sees it).
- **Dashboard.** `GET`/`POST /api/user-profile` with the traversal-safe `profile` selector (400 invalid, 502 save failure, clean JSON); header `#user-profile-select` (default/family/guest) + `#user-profile-view` textarea + save button; `user_profile_label`/`user_profile_save` i18n keys in en/de/es; `loadUserProfile`/`saveUserProfile` JS.
- **Suite.** `tests/test_user_profile_and_auto_stack.py` (53 tests, sections A-G); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 34. T75 - Pre-release security/concurrency/reliability hardening

- **Command gate (`harness.py`).** `validate_executable_cmd` tokenizes every shell-executed verify/regression/collect command (`shlex.split`), demands the `<python> -m pytest` argv shape and rejects shell metacharacters, `-c` code execution, non-python interpreters and untokenizable strings; `run_cmd` enforces it at the single `shell=True` choke point with a fail-closed `rc=125` + reason before `Popen`.
- **State-write hardening.** Unique `tempfile.mkstemp` temporaries across all seven atomic writers (M-1); `config._overlay_write_lock` (sibling `.lock` + `fcntl.flock` + thread lock, always released) around the runtime-overlay read-modify-write (M-2); `server_ctl._serialized` RLock around `ensure_server`/`stop_active_server`/`note_ticket_completed` (M-3); `dashboard.spawn_queue_runner` flock duplicate-spawn guard - the child holds the lock via `pass_fds`, self-releasing on exit (M-4).
- **Exposure bounds.** Loopback-only dashboard bind via `validate_bind_host` + the bool-validated `dashboard.allow_non_loopback` opt-in (M-5); `_HEALTH_MAX_FILES`-bounded readiness walk (M-5); 10 MB `_MAX_JSON_BODY_BYTES` POST cap with a clean 413 (L-1); `read_log_tail` realpath containment against symlink escape (L-2). Accepted residual risks (L-3 unbounded reads, L-4 secondary-seam timeout kill) and the intentional L-5/L-6 seam separation are documented in ARCHITECTURE.md §25.
- **Suite.** `tests/test_security_hardening.py` (50 tests, sections A-H + hygiene/docs pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 35. T76 - Transparent ethical & anti-malware safety boundaries

- **Charter + prompt.** `BASE_ARCHITECTURE.md` §19 defines the objective red lines (malware/ransomware/keyloggers/credential stealers/C2 implants/DDoS/unauthorized exploitation, phishing clones/stalkerware/spam tools, severe physical harm) and the zero-lecturing constructive dual-use redirection rule; `ARCHITECT_SYSTEM_PROMPT` carries an end-appended calm-refusal paragraph ("one calm, non-preachy sentence" + local-only pivot to a hotkey macro tool or defensive log analyzer) with every frozen prompt pin intact.
- **Pattern audit (`write_guard.py`).** `audit_malicious_patterns` (pure stdlib, never raises) flags keystroke-capture + outbound-exfil combinations and registry/cron/LaunchAgents/Startup persistence droppers; capture-only macro tools, exfil-only API clients and pygame/tkinter/browser-keydown handlers stay clean; wired into the `.py` branch of `audit_generated_ui_and_perf`.
- **Suite.** `tests/test_ethical_safety_guard.py` (24 tests, sections A-D + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 36. T77 - 1-Button pre-release security/concurrency/leak audit

- **Engine (`write_guard.run_pre_release_audit`).** Pure stdlib + AST, never raises, prunes venv/.git/.worktrees/.harness_backups; seven categories - security & secrets (baseline + hygiene scan, masked secrets), atomic .json writes, socket/Popen handle leaks, LICENSE/README + personal-fan-use IP readiness, dependency wildcards + copyleft licenses, external-endpoint privacy disclosure with auto-generated draft, corrupt-save/log-growth resilience; `{ok, status, summary, findings, fix_prompt, privacy_disclosure_draft}` with high-severity blocking.
- **Dashboard + CLI.** `architect_pre_release_audit` seam + `POST /api/pre-release-audit` (400/405 clean) + Studio Pre-Release Audit card with Auto-Fix handoff into `#expand-scope-input` (en/de/es); `harness --pre-release-audit <target>` mirrors `--doctor` (JSON stdout, rc 0/1).
- **Suite.** `tests/test_one_click_release_audit.py` (36 tests, sections A-F + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 37. T78 - Live plain-English build narration & mid-build Q&A

- **Narrator + ETA (`architect_compiler.py`).** `narrate_build_progress` (jargon-free current step, bounded milestone updates, honest "one verified piece at a time—feel free to ask" pacing note) + `estimate_build_eta` (analytics-calibrated per-ticket medians, cross-project baseline blend, human-unit ETA labels that never say "a few minutes" for long builds, "saved automatically" step-away note over 20 minutes, live recalibration) + `load_cross_project_eta_baseline` (numeric-only §4/§5 memory-isolated scan: elapsed_sec/runs + scope_files counts, never code/prompts/LESSONS text) + bounded `<live_build_status>` context block injected into Studio chat only while a build is active (frozen `target_path=None` prompt shape byte-identical).
- **Transcript + Studio.** `.harness_chat_history.json` archive (atomic, `sanitize_machine_facts`, 200-turn cap, gitignored, fork `.git/info/exclude`-covered while `BLUEPRINT_FILES` stays publish-safe) saved by the chat/approve-plan routes; `architect_build_feed` seam + `GET /api/architect/build-feed` (POST 405) + `#build-narration-banner` 3 s dedup poll (`uiText` `build_narration_title` en/de/es); preserved-chat approve divider bubble; accessible 3-dot `#chat-thinking` typing indicator with `prefers-reduced-motion` support.
- **Suite.** `tests/test_live_build_narration.py` (64 tests, sections A-I + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 38. T79 - Stage-2 Context Distilling, Resilient JSON Extraction & Rejected Reply Persistence

- **Compiler (`architect_compiler.py`).** `_bounded_plan_text` - the distilled build spec (clipped to 12,000 chars, raw fallback on empty distill) rides the Stage 1/2 prompts instead of the raw multi-turn transcript; `extract_fenced_json` strips `<think>` reasoning first, keeps the json fence authoritative and falls back to untagged fences + outermost balanced spans (dict-only contract, frozen T13 pins intact); Stage 2 gains exactly one format-repair retry (T56/T64 pattern, adopt-only-when-clean, frozen error strings preserved).
- **Reject diagnostics.** `_log_stage_reject` appends sanitized JSONL entries ({ts, stage, reason, clipped excerpt}) to `<target>/.harness_backups/stage_reject.log` (gitignored, 200-line bound, atomic, never raises) before every stage-failure return.
- **Suite.** `tests/test_stage2_resilience.py` (59 tests, sections A-F + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 39. T80 - Inline "Start Building Now" Chat CTA, Explicit-Approval Auto-Build Trigger & Multi-Feature Batch Spec Framing

- **Compiler (`architect_compiler.py`).** `has_explicit_build_approval` - word-bounded case-insensitive detector for the committed go-ahead phrases (just build it / build on your own / start building / go ahead and build / proceed with it; exploratory questions and past-tense mentions False, never raises); `ARCHITECT_SYSTEM_PROMPT` end-append after the T76 ethics block: `<spec>` wrapper convention for the structured specification block + honest-handoff rule (never claim direct execution; point at the inline button or confirm the automatic handoff) + multi-feature batch framing (chained `depends_on` tickets in one unified `<spec>` for unattended queue-runner execution); frozen ordering/discovery/fast-track pins byte-intact.
- **Studio (`dashboard.py`).** `renderChat` inline Start Building Now CTA (`onclick="approvePlan()"`, localized en/de/es) inside every assistant bubble containing `<spec>`; `POST /api/architect/chat` computes and conditionally emits `auto_build` (True only - the 8 frozen exact-body chat pins stay byte-green); `sendChat` auto-triggers `approvePlan()` + transient `#chat-messages` status note on the server flag; `approvePlan`/`approveAndBuild` bodies + frozen `chatHistory` pins untouched.
- **Suite.** `tests/test_inline_autobuild_and_batch.py` (42 tests, sections A-F + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 40. T81 - End-to-End Studio-to-Monitor Workflow Polish, Queue Project Removal & Default Pending Ticket Status

- **Config (`config.py`).** `effective_ticket_status` pure pending-default status helper; `normalize_manifest_ticket_ids` byte-stability (T72 frozen pins) untouched.
- **Harness (`harness.py`).** overnight pending filter + morning-report/next-step `[pending]` display via the helper; `T1 [?]:` stalls and `0`-ticket execution are gone for compiled Stage-2 manifests without a status key.
- **Compiler + dashboard.** `remove_queue_entry` atomic by-path removal; `POST /api/queue/remove` + per-row ✕ Remove button (`queuePaths` seam, `remove_project` en/de/es); Studio labels clarified (`Generate Plan & Tests` / `Approve & Start Full Build →` / `Start / Resume Code Build` on the frozen ids) + `build-handoff-banner` (`switchTab('monitor')`) after `enqueueProject()`.
- **Shutdown.** `shutdown_hook(server, _timer)` seam (overlay `stop_requested` + `server_ctl.stop_active_server` + scheduled `server.shutdown`, exception-guarded), confirm-gated `POST /api/shutdown`, `create_server` atexit cleanup, Monitor `#stop-all-btn` (`stop_all_unload` en/de/es).
- **Suite.** `tests/test_workflow_ux_polish.py` (34 tests, sections A-F + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 41. T82 - Workspace Directory Enumeration (`<list_dir>`) for Studio Chat Inspection

- **Compiler (`architect_compiler.py`).** `list_project_dir` total never-raising single-level workspace enumeration (sandbox containment via `safe_workspace_read_path`, `LIST_DIR_SKIP_NAMES` noise pruning, `name/` vs `name (N bytes)` rendering with dangling-symlink `size unknown`, dirs-first case-insensitive sort, bounded entries with truncation note); `extract_list_dir_request` + `format_list_dir_result_block` for the `<list_dir path="..."/>` tag; `file_tools_prompt_block` documentation; `strip_read_request` tag stripping; `_DISTILL_NOISE_RES` chatter coverage.
- **Dashboard (`dashboard.py`).** The T51 inspection loop dispatches `<list_dir>` rounds inside the frozen `MAX_CHAT_READ_ROUNDS = 3` cap with `<read_request>` precedence; the `target_path=None` prompt shape and the frozen T51 pins stay byte-identical.
- **Suite.** `tests/test_studio_list_dir.py` (24 tests, sections A-C + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.


## 42. T83 - Domain-Language Structured Logging Standard

- **BASE charter (`BASE_ARCHITECTURE.md` §20).** Bounded rotated logs (`app.log` / `logs/<app>.log`, §15 <= 5 MB cap), secret + PII redaction, plain-English domain-language log lines with worked examples; `write_guard.audit_logging_hygiene` static policing; §17/§18 stay reserved.
- **Compiler + guard (`architect_compiler.py`, `write_guard.py`).** Append-only `ARCHITECT_SYSTEM_PROMPT` logging baseline (section 20); Stage 1/2 builder Rules enforcement (section 20 criteria in ARCHITECTURE + ticket notes); standalone never-raise `audit_logging_hygiene` (raw secret logging, secret-shaped literals masked via `mask_secret`/`HYGIENE_SECRET_RES`, unrotated `.log` setups, `rel_path` prefix, non-string degradation) - frozen routing pins untouched.
- **Suite.** `tests/test_domain_logging_standard.py` (25 tests, sections A-D + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 43. T84 - Mid-Stream GPU Thermal Throttling

- **Watchdog (`server_ctl.py`).** `midstream_thermal_watch` SIGSTOP/SIGCONT process-group freeze around in-flight model requests (pause 82C / resume 74C hysteresis, `thermal_poll_sec` sampling); `__exit__` safety resume; default pid/temp/signal/sleep seams (`_default_midstream_pid` reads `ACTIVE_PROC`, `_default_midstream_temp` rides `poll_command`, `_default_midstream_signal` uses `os.killpg`); graceful degradation everywhere, never raises.
- **Harness + Monitor.** BoA implementer + sub-step chat sites wrapped behind the `harness.midstream_thermal_watch` seam with `_THERMAL_WATCH_ROOT` overlay targeting; overlay `thermal_paused`/`gpu_temp_c`/`thermal_resume_c` keys feed the Monitor's thermal-paused badge (`thermal_badge` i18n, en/de/es parity).
- **Suite.** `tests/test_midstream_thermal_throttle.py` (51 tests, sections A-D + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 44. T85 - Batch prompts/ Folder Builder

- **Scanner + defaults.** `architect_compiler.scan_prompts_folder` turns a target `prompts/` folder into dependency-ordered batch prompt records (total function: extension filter, STOP/wait-for-approval directive stripping, containment-checked reads, artifact/layer dependency inference, alphabetical topological order with cycle escape); the `ARCHITECT_SYSTEM_PROMPT` + `build_tasks_prompt` append-only blocks bake in the universal defaults (Two-Step TDD, sequential `depends_on` chaining in one `tasks.json`, no colliding duplicate queue entries, 100% stdlib trace coverage, zero skipped tests).
- **Studio.** `dashboard.architect_scan_prompts` / `architect_batch_prompts` seams + `POST /api/architect/scan-prompts` / `POST /api/architect/batch-prompts` routes (GET 405 JSON), the Batch prompts/ button + preview checklist + Queue Selected Prompts panel (sequential `depends_on`-chained tickets appended to the target `tasks.json`, path-deduped single queue entry, en/de/es parity) and the `batch_prompts` chat auto-trigger flag (emitted only when True; frozen exact-body pins stay byte-green).
- **Suite.** `tests/test_batch_prompts_folder.py` (49 tests, sections A-D + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 45. T86 - Tightened Go-Ahead Detection (Quoted & Meta False Positives)

- **Compiler guard.** `has_explicit_build_approval` strips paired quoted spans before matching (double-quoted `"..."` plus contraction-safe single-quoted `'...'` via a non-word lookbehind so `let's` / `don't` apostrophes never pair) and skips any go-ahead match whose preceding sentence fragment (split on `. ! ? ;` newline) carries a meta framing marker (`triggerable by`, `when I say`, `when the user says`, `if I say`, `phrases like`, `button for`); a genuine standalone go-ahead - including a bare "Just build it!" closing a multi-sentence spec - stays True. Purity/totality contract and all five T80 phrase regexes unchanged.
- **Studio.** Both chat auto-triggers (T80 `auto_build`, T85 `batch_prompts`) ride the same compiler seam, so quoted/meta mentions no longer arm a build or a batch; the frozen exact-body `{"reply": ...}` pins stay byte-green.
- **Suite.** `tests/test_tighten_autobuild_trigger.py` (24 tests, sections A-D + regression pins); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 46. T87 - Verified Blueprint Queue Handoff & Automatic Runner Start

- **Handoff.** `handoff_compiled_blueprint` verifies the queue entry on disk (`queue_entry_present`) before spawning the queue runner; `queue_verified` + `runner_started` ride the response, and a failed verification answers HTTP 409 with a plain-English warning (project folder + phases) instead of the false-green success banner.
- **Queue-add.** `architect_enqueue` reads the entry back after the append (HTTP 502 when unconfirmed); the frozen exact-body success shape is unchanged; stub seams predating the verifier keep the legacy trust-the-append behavior.
- **Monitor.** `renderQueue` disables the Run button on an empty queue and shows the localized `queue_empty_hint` (en/de/es parity); the 409 handoff warning renders as `err-text` beside the frozen success banner path.
- **Suite.** `tests/test_verified_handoff_autostart.py` (20 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.
## 47. T88 - Pre-Run Checkpoints, Per-Ticket Budgets, Living Guides & Auto CHANGELOG

- **Pre-run checkpoint.** `run_overnight_pass` tags the repo HEAD (`backup/pre-run-<YYYYMMDD-HHMMSS>`) before the first ticket and records `latest_checkpoint` in the runtime overlay; a dirty tree simply skips the tag. The Monitor's Finished Builds card gains a confirm-gated Restore button (`POST /api/checkpoint/restore`, GET 405) that hard-resets to the tag behind a `backup/pre-restore-*` safety tag - never a push.
- **Per-ticket budgets.** `max_ticket_minutes` (default 15) / `max_ticket_tokens` (default 0 = unlimited) are presence-conditional top-level config keys; a runaway ticket is marked blocked mid-flight with a plain-English line and the queue advances to the next ticket.
- **Living documents.** Every project carries a root `USER_GUIDE.md` (warm plain English) and a `CHANGELOG.md` (Keep a Changelog); the overnight pass appends one `- T<N> — title` entry per completed ticket (deduped) and lands them in an end-of-pass docs commit; the compiler prompts + BASE_ARCHITECTURE.md section 21 require generated projects to maintain both in the same commit as the change.
- **Suite.** `tests/test_checkpoints_budgets_guides_changelog.py` (46 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 48. T89 - Target-Repo Interpreter Fallback & Persistent Queue Removal

- **Fallback.** `harness.resolve_verify_cmd` resolves missing local venv interpreters (POSIX + Windows forms) and bare `python`/`python3` tokens onto the harness interpreter, logging the plain-English fallback line; `run_scoped_verify` keeps the non-repo byte-identical passthrough gate.
- **Manifests.** The tasks prompt allows the portable `python -m pytest ... -q` form for projects without `.venv`; project-manifest validation maps it onto the strict prefix in a copy - the harness's own config rules stay untouched.
- **Queue ✕.** Removal now matches normalized paths (`~`, trailing slashes, symlinked folders); the Monitor row only disappears after the server confirms `removed === true`, and a failed removal shows a localized err-text warning instead of silently reverting.
- **Suite.** `tests/test_venv_fallback_and_queue_remove.py` (46 tests, sections A-E); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 49. T90 - One-Round Discovery Pacing & Automatic Privacy / Anti-Spam Defaults

- **One-round pacing.** The architect system prompt appends the one-round rule: at most one brief round of 2-3 high-impact clarifying questions when key intent is missing, then sensible self-decided technical/layout defaults and the `<spec>` build plan on the very next turn (immediately on enough context or "just build it"); every frozen discovery/consensus/ethics substring and ordering pin stays byte-identical (append-only).
- **Privacy defaults.** BASE §22 + all three prompt builders bake in protected contact details (click-to-reveal / safe contact form) and zero unrequested tracking/analytics/external-font/CDN leakage automatically, without asking the non-technical user.
- **Proportional rigor.** BASE §23 scopes static sites / simple client-side pages to standalone `index.html` / `styles.css` / `script.js` with lightweight plain pytest verification (stdlib `html.parser` DOM structure, click-to-reveal contact safety, zero console/syntax errors) and reserves the full Two-Step TDD coverage rigor for Python applications, CLIs, data pipelines, and backend logic.
- **Changelog currency.** The missing T89 bullet + the T90 bullet land under `## [Unreleased]` newest-first via `harness.append_changelog_entry`.
- **Suite.** `tests/test_concise_discovery_and_privacy_defaults.py` (38 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.
## 50. T91 - User-Intent End-to-End Outcome Tests in Compiled Blueprints

- **Outcome invariant.** BASE §24 requires every feature ticket to prove observable end-user behavior - full input to rendered output, persisted file, or interactive UI state change - never bare endpoint wiring (an HTTP 200 without a state change) and never tautological assert True stubs, with user journeys derived from the user's stated goal per project type; outcome tests pair with - never replace - structural unit tests at the §23-scoped rigor.
- **Prompt clauses.** The architect system prompt + all three builder prompts (architecture, tasks, tests) carry the appended end-to-end outcome clauses; every frozen substring, ordering pin, builder signature, determinism guarantee, and layer-injection behavior stays byte-identical (append-only string continuations).
- **Changelog currency.** The T91 bullet lands under `## [Unreleased]` newest-first via `harness.append_changelog_entry`; the T90 manifest pin is normalized to the count-independent T86 pattern.
- **Suite.** `tests/test_user_intent_outcome_tests.py` (44 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 51. T92 - Studio Chat Compaction, Repeat-Edit Loop Guard & Domain Event Log

- **Compaction.** `architect_compiler.compact_studio_history` folds older Studio turns + bulky `<workspace_read_result>` dumps into a deterministic `[Compacted earlier session recap]` note (system prompt, latest `<spec>` / `<vision_update>`, and the recent window stay verbatim); `dashboard.architect_chat_send` compacts once before the first planner dispatch and surfaces "Compacted N earlier Studio turns to keep VRAM context fast" on stdout + the bounded event log.
- **Loop guard.** `harness.compute_edit_signature` + `detect_repeat_edit_loop` SHA-256 signatures over normalized candidate contents + failure fingerprint end the retry loop early across temperatures - straight into the existing escalation/triage flow - when the identical patch+failure recurs ("Detected repeated identical patch on T9 — escalating early to save GPU time"). The stale T6-era attempt-count pin in `tests/test_harness.py` is updated to the new behavior; the §3.5.4 mechanism itself stays byte-identical.
- **Event log.** `harness.log_harness_event` writes masked plain-English domain lines (BASE §20) to the rotating `logs/beard-harness.log` (5 MB x 3 backups, `RotatingFileHandler`) for compaction / loop-guard / checkpoint / thermal-pause events; `logs/` is gitignored including rotated backups.
- **Suite.** `tests/test_context_compaction_and_loop_guard.py` (55 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 52. T93 - AST Symbol Subgraph Caching & Cross-Project User Preferences Memory

- **Subgraph cache.** `repo_map.build_symbol_graph` + `query_relevant_subgraph` cache the per-file mtime + SHA-256 AST symbol records in `.harness_repo_graph.json` at the mapped repo root and render only the compact 1-hop neighbor signatures relevant to the ticket's scope files (in-repo import edges both directions + name-matched call edges, `max_chars` 4000 clip with the T4 separator convention) - the T4 `build_repo_map` API stays byte-identical; the ticket-prompt wiring is deferred to a follow-up ticket.
- **Preferences memory.** The opt-in `user_preferences.md` at the harness root (`config.user_preferences_file`, gitignored) rides every Studio chat as a bounded `[User Preferences]` block regardless of the target folder; "remember that I prefer ..." statements are stored with dedupe + cap ("Remembered your preference: <clause>" on stdout + the bounded domain event log) and are editable through the My Preferences drawer + `GET/POST /api/user-preferences` (en/de/es). The frozen `target_path=None` prompt shape stays byte-identical while the document is absent.
- **Suite.** `tests/test_ast_graph_and_user_memory.py` (75 tests, sections A-H); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 53. T94 - Live Discovered-Models Picker + One-Round Read-Only Implementer Inspection + Colibri Engine Support

- **Picker + override.** `GET /api/roles` serves the additive `discovered_models` + `preset_labels` keys; the Studio chat-role dropdown appends a Discovered Models optgroup and `sendChat()` routes a selection through `model_override` (explicit endpoint wins over the sidekick; malformed = 400 at the route / `ValueError` at the seam; omitted = the frozen planner path).
- **Implementer inspection.** A failed implementer attempt carrying `<read_request>` gets exactly one grounded read-only round per `(temp, try_no)` through the T51 sandboxed compiler helpers (refusals become inline notes); zero extra calls without a request; the never-raise helper degrades a broken protocol to the frozen path.
- **Subgraph context + Colibri.** Ticket prompts prefer the cached 1-hop AST subgraph around `scope_files` (clean `build_repo_map` fallback); Colibri is first-class via `DISCOVERY_ENDPOINTS` port 8000, the `colibri` preset (four roles + studio_guide, manual mode, 1800 s chat timeout), the automatic doctor probe and the "Colibri (VRAM + RAM + NVMe MoE)" label; `COLI_PARK=1` is operator-side env, not a config key.
- **Suite.** `tests/test_model_picker_and_implementer_read.py` (38 tests, sections A-E); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 54. T95 - Static ui/ Asset Extraction + Historical tasks_archive.json Rotation

- **ui/ extraction.** `dashboard.py`'s inline page (HTML/CSS/JS) and `I18N_CATALOG` literal moved to `ui/index.html` + `ui/styles.css` + `ui/app.js` + `ui/i18n/{en,de,es}.json`; `index_html()` reassembles byte-identically (token substitution + en-first catalog JSON) behind the unchanged `_INDEX_HTML_CACHE` memo; `load_i18n_catalog()` aggregates the language files at import; new allowlisted `/ui/` GET routes serve the assets (400 traversal/malformed/symlink, 404 unknown/missing) through write-guard containment.
- **Rotation.** `config.archive_completed_tickets` rotates older done tickets into `tasks_archive.json` (`{"archived_tickets": [...]}`, atomic unique-tmp writes, idempotent, accumulating dedup, error dicts, never raises); `harness.maybe_archive_manifest` fires from `run_overnight_pass` only under the presence-conditional `auto_archive_completed` flag (seed `False`), so the repo's own manifest stays invariant-tested while opt-in projects rotate.
- **Numbering.** `validate_manifest(archived_ids=...)`, `_manifest_prior_ids`/`load_existing_context` (tasks ∪ archive) and the batch-prompts `_max_ticket_number` scan keep replacement ticket ids collision-free with archived tickets.
- **Suite.** `tests/test_ui_split_and_task_archive.py` (27 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 55. T96 - Calm, Modern Dark-Slate Dashboard Redesign & Beginner-Friendly Progressive Disclosure

- **Dark-slate tokens.** `ui/styles.css` `:root` gains the 60-30-10 calm palette (`--bg-canvas`/`--bg-surface`/`--bg-elevated`/`--border-subtle`/`--text-primary`/`--text-secondary`/`--accent-primary`/`--status-ok`/`--status-warn`/`--status-err` + `--on-accent`) with every legacy alias remapped onto the new tokens; WCAG AA >= 4.5:1 verified for all text/accent/status pairs across the three surfaces.
- **Action hierarchy + ergonomics.** Primary/secondary/danger button hierarchy (38px click targets, `:active` press feedback, clear `:disabled`, one consistent `:focus-visible` outline), an unmistakable elevated + accent-indicator active tab, and clean `prefers-reduced-motion` suppression.
- **Grid + drawers.** The responsive `.monitor-grid` (2 columns >= 1200px / single column < 900px) keeps the frozen T27 DOM order with a 12px-radius / 20-24px-padding card rhythm and `tabular-nums` numerals; Morning Report / Build Telemetry / Project Readiness become collapsible `<details>` disclosure drawers with their ids + i18n keys intact.
- **Zero regression.** Every frozen id/handler/i18n key/GUI-Tester selector survives; `ui/app.js` + `dashboard.py` stay byte-identical.
- **Suite.** `tests/test_modern_ui_redesign.py` (26 tests, sections A-F); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.

## 56. T97 - Release Hardening: Apache-2.0 Migration, Public-Repo Hygiene & Pre-Push Audit Fixes

- **License & attribution.** Official Apache-2.0 `LICENSE` (Copyright 2026 Marcus Eley (TrustyBeard)) + concise `NOTICE`; `# SPDX-License-Identifier: Apache-2.0` line 1 on all ten runtime modules (the docstring stays the first statement); README Pre-Alpha WIP callout + POSIX (Linux/macOS) platform note + `## License` section, every frozen literal intact.
- **Hygiene.** `.gitignore` covers `.env`, `.env.*`, `.clinerules` and `harness_config.json.lock`; the tracked-JSON machine-fact scan joins `check_repo_hygiene() == []` (T65 note literal rephrased).
- **Audit fixes.** M-1 atomic+locked preset write (`config.write_config_json`); M-5 `validate_run_cmd` metacharacter gate on `default_run_cmd` strings (rc 125 refusal, argv lists shlex-quoted); L-1 masked 5xx error text (`_safe_error_text` + `_send_json` status>=500 hook); L-2 catch-all masked JSON-500 route wrappers with a response-started guard; L-3 unique-mkstemp graph-cache writer; L-4 once-per-process atexit guard (frozen T81 pin green via the fake-atexit identity check); L-5 `OSError`-guarded timeout killpg; L-6 suppressed `sys_version`.
- **Suite.** `tests/test_release_readiness_and_license.py` (32 tests, sections A-G); full suite 0 failed / 0 skipped; native trace coverage: 100% of added executable lines.
