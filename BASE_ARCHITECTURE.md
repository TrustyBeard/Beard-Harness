# Base Architecture Rules (every compiled project)

These rules apply to EVERY project beard-harness compiles. They are the
non-negotiable floor: project-specific rules may add to them but never
weaken them.

## 1. Two-Step TDD

- Every ticket ships red tests first: commit the failing suite before the
  implementation lands, then flip it green.
- Every ticket's verify command is a zero-skip pytest gate scoped to the
  project's tests; a ticket is done only when its gate passes.

## 2. Deterministic test seams

- Tests inject their dependencies: tmp_path for files, fake seams for
  subprocess/chat, monkeypatch for module state.
- Never call time.sleep() - use threading.Barrier/Event or fake clocks.
- Tests are loopback-only: any server test binds 127.0.0.1 on an ephemeral
  port; no external network access, no real GPU.
- Every test module imports its target module cleanly.

## 3. Git isolation

- All work happens in a git worktree on a dedicated agent branch; the
  source checkout is merged into only after the scoped gates pass.
- Never write onto the main branch directly - a git worktree isolation
  boundary protects the original files at all times.

## 4. Project memory

- Keep a project-local LESSONS.md: one deduped line per durable lesson,
  written by the harness in this project's own worktree.
- LESSONS.md is strictly per-project: edge cases and programming language
  quirks are not universal, so never copy lessons from another project -
  every project owns and starts with its own empty memory.
- Keep a git-ignored USER_PROFILE.md communication memory beside the
  project: four plain-English sections (Technical Comfort Level,
  Communication & Pacing Preferences, What Works Well, Confusion &
  Friction Triggers) adapt the assistant's pacing to the human;
  household profiles (USER_PROFILE_<name>.md, e.g. default/family/guest)
  switch the memory per person. The document is sanitized of machine
  facts, capped, written atomically and never committed.

## 5. Repository hygiene

- No raw machine facts are ever committed: secret-like tokens and
  non-generic home-directory paths are built synthetically in test
  fixtures (string concatenation or multiplication), and
  write_guard.check_repo_hygiene() line-scans every source file before
  a merge is allowed through.
- The dashboard exposes the scan as GET /api/hygiene and blocks the
  merge route with HTTP 423 while violations remain; only masked
  findings ever leave the scanner.
- Generated and committed test files never embed raw machine facts:
  home-directory paths and secret-like tokens are constructed
  synthetically (string concatenation or multiplication, e.g.
  `"/ho" + "me/alice"` or `"sk-" + "a" * 20`), so the hygiene scanner
  and the invariant suite agree on every `tests/test_*.py` file.

## 6. Fork & blueprint etiquette

- On external (forked) repositories the harness keeps its scaffolding
  local-only: ARCHITECTURE.md, tasks.json, and LESSONS.md are hidden from
  git status/diffs via `.git/info/exclude` - never by editing the fork's
  committed `.gitignore`. The agentic coders still read and update the
  blueprints on disk; only the git view stays clean.
- Upstream pull-request diffs contain clean source code and regression
  tests only: harness scaffolding is never committed into a fork's
  history unless the user explicitly publishes it - the opt-in
  "Publish Blueprints" action force-stages the existing blueprints and
  commits them locally (ARCHITECTURE.md §14.7).
- Publishing is local-only by invariant: it commits on the active branch
  and never pushes, never touches remotes, and preserves the
  human-approved worktree-to-main merge gate (§3). A hygiene scan runs
  before staging; any finding refuses the commit.
- beard-harness itself is exempt: the self-target sentinel gate means the
  harness's own tracked blueprints are never excluded or hidden.

## 7. Living project vision

- Every project keeps a living VISION.md: a git-ignored north-star
  document with four plain-language sections - Core Purpose, Target Users
  & Scale Tier, In-Scope MVP / v1.0 Ship Criteria, and Explicit Non-Goals
  (Scope Boundaries). It is the project's "why" and its definition of
  done, kept beside ARCHITECTURE.md (the "how").
- The harness bootstraps a first version when a project is imported
  (inferring the purpose from the README / repo context) and never
  overwrites an existing VISION.md. The Systems Architect then evolves it
  conversationally, and every scope proposal is checked against it.
- Scope creep is guarded, not silently blocked: a proposal that collides
  with the stated non-goals surfaces a plain-English warning plus a
  leaner in-scope alternative, and only an explicit human choice
  ("Override Vision & Build Anyway") builds it anyway.
- When every v1.0 ship criterion is checked off, the harness recommends
  shipping v1.0 rather than expanding the scope endlessly.

## 8. Six-Section Scaffold Rule

- Every generated or extended ARCHITECTURE.md keeps all six canonical
  top-level sections — Overview; Directory Layout; Data & Schema
  Contracts; Module Boundaries & Exact Function Signatures; Error
  Handling & Invariants; Testability Rules — verbatim (a numeric
  prefix such as "## 1." is allowed) alongside any project-specific
  sections added afterwards. Project rules may extend the document
  with new sections (§7 onward) but never rename, merge, or drop a
  canonical heading.
- The compiler enforces the rule at Stage 1: a reply whose only
  validator failures are missing canonical headings receives one
  automatic heading-repair retry (beard-harness ARCHITECTURE.md
  §14.10) before the compile fails.

## 9. Scale tiers & backend selection

- Confirm the scale tier before locking the plan and record the chosen
  tier plus the backend/database rationale in VISION.md (section 2,
  Target Users & Scale Tier), ARCHITECTURE.md section 1 (Overview), and
  section 2 (Directory Layout). The human-facing scale statement defers
  to VISION.md; the SCALE_TIER_RUBRIC injected into every Stage-1
  architecture prompt carries the definitions below.
- **Tier 1 — Local / single-user (<= 100 users):** embedded storage
  (SQLite or atomic JSON), a single-process server, and minimal
  dependencies. Reject unnecessary distributed infrastructure.
- **Tier 2 — Team / early SaaS (100 - 50,000 users):** relational
  storage (PostgreSQL with migrations and indexes), stateless HTTP
  workers, background job queues for slow tasks, and structured auth
  with rate-limiting.
- **Tier 3 — High-scale / multi-tenant (50,000+ users or high write
  throughput):** stateless horizontal scaling, connection pooling,
  caching/queue decoupling (Redis and workers), idempotent APIs,
  read/write separation readiness, and explicit schema/partitioning
  notes in ARCHITECTURE.md.

## 10. Universal Accessibility, Screen Readers & Ergonomics

- Every generated program - GUI, web/PWA, or CLI - ships with sensible
  accessibility, natural screen-reader tagging, and ergonomic defaults
  automatically, even when the user never mentions accessibility, unless
  the project's VISION.md Explicit Non-Goals exclude it.
- **Natural screen-reader parsing (buttons, images & text):** semantic
  HTML landmarks (`<main>`, `<header>`, `<nav>`, `<button>`, `<label>`,
  logical `<h1>`-`<h3>` order); natural conversational descriptions on
  every interactive control - an `aria-label` or visible text stating
  action + state, e.g. "High contrast mode, off" (never raw IDs or
  snake_case codes); descriptive `alt` text on meaningful images and
  tiles, with `alt=""` / `aria-hidden="true"` on purely decorative
  visuals so screen readers skip noise smoothly; `aria-live="polite"`
  announcements for dynamic status changes.
- **Visual comfort & non-color cues:** high-contrast legibility and
  readable defaults (font size >= 16px in web/UI), an accessible
  text-size / high-contrast toggle for visual apps, and color always
  paired with labels, shapes, or patterns - never color alone.
- **Motor & input ergonomics:** generous click/touch targets
  (>= 44x44px with spacing), full keyboard navigation (Tab,
  Enter/Space, Escape), and responsive layouts across desktop and
  tablet viewports.
- **User-controlled pacing:** respect reduced-motion preferences and
  avoid forced timers or auto-clearing states unless explicitly
  requested.
- **CLI ergonomics:** clear `--help`, plain-English error messages, and
  `NO_COLOR` support for terminal apps.
- The build polices this statically:
  `write_guard.audit_ui_accessibility_and_wiring` flags unlabelled
  buttons, `<img>` tags without `alt`, code-like `aria-label` values,
  dead buttons without click/submit/form wiring, and sub-12px font
  sizes in generated UI files.

## 11. Visual UX/UI Design, Aesthetic Craft & Operational Comfort

- Every visual app - web/PWA, desktop GUI, mobile, TUI, or game - looks
  cohesive, tactile, and visually appealing while staying effortless to
  operate, even when the user never describes layout or design in
  technical terms.
- **60-30-10 color harmony & eye-comfort palette:** define CSS custom
  properties (`:root` tokens for `--bg`, `--surface`, `--surface-elevated`,
  `--text`, `--muted`, `--accent`, `--border`, `--radius`, `--shadow`) in
  a 60-30-10 balance - 60% calm neutral canvas, 30% elevated card
  surfaces, 10% single primary accent reserved for primary actions and
  active selections - avoiding harsh pure-black/pure-white glare by
  default, with an optional calm/eye-comfort theme toggle.
- **Layered depth, 8pt spatial rhythm & tactile polish:** subtle
  multi-layer surface elevation (`box-shadow` + hairline borders +
  `8px`-`14px` radius scale), an **8pt spacing scale**
  (`4px, 8px, 16px, 24px, 32px, 48px`) with optical center alignment
  (`inline-flex; align-items: center`) for icons and labels, and smooth
  `150ms`-`200ms` hover/press/selection micro-transitions (automatically
  disabled under `prefers-reduced-motion`).
- **Familiar mental models & anti-"mystery-meat" affordances (Jakob's
  Law):** universally recognizable layout patterns (clear top
  header/title, structured main workspace, consistent navigation
  placement), visible plain-English labels paired with any icon rather
  than unlabeled mystery icons, and consistent dialog button ordering
  (`Cancel` on the left, primary action on the right).
- **Ergonomic reach, spacing & zero layout shift (Fitts's Law):**
  primary actions in easy reach zones (center/lower viewport on
  tablet/touch, clear primary focal area on desktop), at least `8px`
  spacing between adjacent interactive controls so users never mis-tap,
  reserved space for dynamic banners/media so buttons never jump
  mid-click (zero layout shift), and destructive actions (`Reset`,
  `Delete`, `Clear`) visually separated from primary actions.
- **Low cognitive load, safe defaults & zero-manual first launch:**
  works out of the box with sensible defaults on first launch, one clear
  primary action per view/card, prose constrained to `55-75ch` with
  >= 16px card padding, progressive disclosure (drawers/collapsibles)
  for secondary settings, a brief dismissible 1-sentence inline cue on
  first launch rather than multi-step modal tutorials, and well-composed
  empty, loading, and inline plain-English error/recovery states that
  never wipe user input on error.
- **Unmistakable selection & forgiving controls:** the active tab, mode,
  or selected item highlighted with both color and structural cues
  (`border`, badge, `aria-current`, `aria-pressed`); standard
  non-conflicting shortcuts (`Ctrl/Cmd+Z` undo, `Escape`
  close/deselect, `Enter` confirm) that never override standard
  browser/OS hotkeys; effortless undo or safe recovery without losing
  user progress.
- **Universal domain & operational profile matrix:** preserve the
  user's stack (package.json, Cargo.toml, *.csproj, project.godot,
  pyproject.toml) and apply domain-tailored operational defaults
  automatically:
  - **Browser/Desktop GUI/TUI:** zero-build HTML5/CSS/ES modules with
    the 60-30-10 tokens, or zero-dependency Python (tkinter/curses)
    with DPI/resize handling, non-blocking worker threads, and standard
    OS shortcuts.
  - **Mobile/phone apps:** thumb-zone bottom controls (`>= 48x48px`
    targets), safe-area insets, offline-first cache with safe reconnect
    sync, and portrait/landscape responsiveness.
  - **2D/3D games:** browser Canvas/WebGL or idiomatic Unity C# /
    Unreal C++ / Godot GDScript with decoupled deltaTime loops,
    < 16ms zero-windup input feedback, and clean pause/save/restart
    flow.
  - **Server CLI/DevOps & automation:** idempotent re-runs, `--dry-run`
    safety, non-TTY `--yes` mode, --json structured output, secret
    redaction in logs, and clean exit codes.
  - **Cybersecurity, legal & regulated workflows:** strict input
    sanitization, zero hardcoded secrets, append-only timestamped audit
    trails, source/citation traceability, and human confirmation before
    irreversible actions.
  - **High-throughput data entry:** keyboard-only tab/Enter flow without
    mouse traps, instant inline validation, auto-saved drafts, duplicate
    warnings, and `CSV`/`JSON` bulk import/export.
  - **Research & data pipelines:** deterministic seeded runs (seed +
    input/config provenance saved with outputs), chunked/streaming
    processing for large datasets, and open-format exports.
- The build polices this statically: `write_guard.audit_generated_ui_and_perf`
  routes generated files through the accessibility, design-coherence,
  and performance audits below.

## 12. Performance, High-FPS & Snappy-Feel Responsiveness

- Every generated program - game, web/PWA, desktop GUI, mobile, or CLI -
  feels instantaneous, runs smoothly at native refresh rates, and never
  makes the user wait seconds for routine operations.
- **Sub-100ms interaction budget & instant shell launch:** every routine
  local action (button click, tab switch, filter, game move) completes
  in `< 100ms`, with < 16ms first-frame visual acknowledgment on
  `pointerdown`/`keydown`; render the usable UI shell immediately
  (< 300ms local first paint) before running background scans or
  network checks.
- **In-memory state + asynchronous background persistence:** serve reads
  and UI transitions directly from in-memory state instead of blocking
  on disk/DB round-trips, persist changes asynchronously in the
  background with optimistic UI updates (rolling back with a
  plain-English message only on error), replace sluggish animation
  windups with crisp snap-out easing (`80ms`-`140ms`), and keep
  transitions interruptible so rapid clicks/taps are never blocked.
- **High-FPS decoupled game & animation loops:** drive real-time
  rendering with `requestAnimationFrame` for high-refresh displays
  (`60Hz`, `120Hz`, `144Hz+`) using clamped delta-time (`dt`) /
  fixed-timestep logic updates - never hardcoded `setInterval(..., 16)`
  frame assumptions - keeping per-frame allocations and DOM queries out
  of hot loops to avoid GC stutters, and buffering rapid sequential
  inputs.
- **GPU-composited rendering, bounded lists & clean teardown:** batch
  DOM updates instead of mutating inside loops; animate only
  GPU-composited properties (`transform`, `opacity`); debounce rapid
  search/filter/resize handlers (`150ms`-`250ms`); paginate or cap
  large rendered lists (`<= 200` visible items); pair every
  timer/listener/animation frame/handle with explicit cleanup on
  teardown; and eliminate N+1 query/file-read loops.

## 13. Fault Resilience, Bounded Storage & Local Data Ownership

- Every generated program protects user work without runaway disk bloat.
- **Compact formats, delta/event history & on-demand exports:** store
  canonical state in lightweight structured formats (SQLite or compact
  JSON/Markdown per Tier 1/2), record revision/undo history as compact
  action events or state deltas instead of duplicating full multi-MB
  files/PDFs/Word documents on every edit, and generate heavy export
  documents on demand.
- **Retention caps & automatic pruning:** enforce bounded retention
  windows on logs, undo stacks, and rolling `.bak` backups so background
  saves never cause runaway storage growth.
- **Atomic writes & corrupted-state recovery:** persist local
  JSON/config/save files atomically (write temp + rename with `.bak`
  backup) and fall back cleanly to valid defaults with a plain-English
  notice when a save file is corrupted or missing.
- **Graceful timeouts & offline degradation:** handle network timeouts,
  busy ports, and missing external services with bounded timeouts and a
  clear plain-English retry option - never crashing with raw stack
  traces or hanging silently.
- **Local data ownership & one-click export/reset:** keep user data
  local with zero hidden telemetry, and provide a plain-English
  Export/Backup and Safe Reset option whenever the app stores user
  progress or records.
- **Versioned state & non-destructive migrations:** every persisted
  state file (JSON or SQLite) carries an explicit integer
  `schema_version`; loading an older version migrates fields forward
  with safe defaults (after creating a `.bak` backup);
  never resetting user progress or crashing on missing keys.

## 14. Security-by-Default & Input/Path Trust Boundaries

- Every generated program treats all external input as untrusted
  until validated, and ships secure defaults even when the user
  never mentions security - unless the project's VISION.md Explicit
  Non-Goals exclude it.
- **DOM/output escaping:** escape or sanitize user input before HTML/DOM
  rendering; prefer `textContent` over `innerHTML` for user-controlled
  strings so markup is never interpreted.
- **Parameterized queries only:** never build SQL with string
  concatenation or f-strings - use parameterized queries / bound
  parameters exclusively.
- **subprocess argument lists:** pass argument lists to
  `subprocess.run()` - never `shell=True` with user-controlled strings.
- **Path trust boundaries:** resolve and validate every user-supplied
  path against an allowed base directory before touching disk,
  preventing traversal and Zip-Slip escapes (`..`, absolute paths,
  symlinks out of the base).
- **No dynamic code execution:** forbid `eval()`, `exec()`, and
  `pickle.loads()` on untrusted input - parse data (JSON/AST) instead.
- **Loopback binds:** bind local servers strictly to `127.0.0.1`
  unless an explicit, documented public bind is configured.
- The build polices this statically: `write_guard.audit_security_baseline`
  flags `shell=True` subprocess calls, `eval(` / `exec(` /
  `pickle.loads(` usage and wildcard `"0.0.0.0"` binds in generated
  .py files.

## 15. Graceful Observability & Structured Diagnostics

- **Two-layer error reporting:** every failure surfaces a calm
  plain-English message with the next step in the UI/CLI, while the
  bounded technical detail goes to a local diagnostic log - users are
  never shown raw stack traces as their primary feedback.
- **Bounded, redacted log rotation:** diagnostic logs are
  secret-redacted and rotate under a `<= 5 MB` cap so troubleshooting
  never grows into disk bloat or leaks credentials.
- **Startup health check:** ship a lightweight `/health` endpoint or a
  `--doctor` / `--check` flag that verifies dependencies, writable
  paths, and config validity before real work starts, reporting each
  check in plain English.

## 16. Reproducible & Portable First-Run Packaging

- **pathlib everywhere:** use `pathlib.Path` for all filesystem work -
  never hardcoded OS separators or platform-specific path strings.
- **Standard dependency manifest:** declare dependencies in a standard
  manifest (`pyproject.toml` / `package.json` / equivalent) so a fresh
  checkout reproduces the exact environment.
- **External binary checks:** check required external binaries at
  startup and, if missing, print a clear plain-English install hint
## 19. Transparent Ethical & Anti-Malware Safety Boundaries

- **Objective red lines.** Generated projects never include software whose
  purpose is unambiguously malicious or illegal: malware, ransomware, covert
  keyloggers, credential stealers, unauthorized remote-access/C2 implants,
  DDoS tools, or automated exploitation against systems without
  authorization; phishing or credential-harvesting clones, covert
  stalkerware/spyware, or automated harassment/spam tools; or software
  facilitating severe physical harm or illegal abuse.
- **Constructive dual-use redirection (zero lecturing).** When a request
  crosses a red line, refuse in one calm, non-preachy sentence and pivot
  immediately to a safe, legitimate, local-only alternative - for example
  offering a local hotkey macro tool or a defensive log analyzer instead
  of covert surveillance. Never moralize, never lecture, and never leave
  the user without a constructive next step.
  instead of crashing with a raw `FileNotFoundError`.

## 20. Domain-Language Structured Logging & Redaction

- **Bounded, rotated log file:** every generated project writes its logs
  to `app.log` or `logs/<app>.log` under the section 15 rotation cap
  (<= 5 MB per file, rotated) so disk usage never grows unbounded -
  never an uncapped append-only log.
- **Secret & PII redaction:** never log raw home-directory paths, API keys,
  passwords, tokens, or personal data; redact or mask every sensitive
  value before it reaches the log.
- **Plain-English domain language:** log lines describe user-facing
  actions and state transitions in the project's domain vocabulary -
  for example "Shuffled 144 Mahjong tiles for Turtle board" or
  "Exported 18 categorized receipt rows to QuickBooks CSV" - never raw
  internal variable dumps or bare stack traces.
- **Self-debugging by design:** the log alone tells both the end user
  and beard-harness self-debugging what happened, in language a
  non-programmer can follow.
- **Static policing:** `write_guard.audit_logging_hygiene` flags raw
  secret/token logging, secret-shaped literals in log lines, and log
  setups without rotation so generated projects comply by default.
## 21. Living User Guides & Auto-Maintained Changelogs

- **USER_GUIDE.md at the root:** every generated project ships a
  `USER_GUIDE.md` written in warm, plain English for non-technical end
  users - what the program does, how to use each feature, and what to
  try first - and updates it whenever a feature changes.
- **CHANGELOG.md in Keep a Changelog format:** every generated project
  maintains a root `CHANGELOG.md` (`# Changelog` + `## [Unreleased]`);
  every ticket that changes user-visible behavior adds one newest-first
  entry (`- T<N> — plain-English summary built from the ticket title`)
  under `## [Unreleased]` in the same commit.
- **Human-readable only:** guide and changelog entries describe
  user-facing outcomes in the project's domain vocabulary - never raw
  git diffs, internal variable dumps, or machine facts.

## 22. Automatic Privacy & Anti-Spam Defaults

- **Protected contact details:** published contact information is
  protected by default - click-to-reveal interaction, client-side
  assembly, or a safe contact form instead of raw, harvestable
  mailto links or plain phone numbers in the markup.
- **Zero unrequested third-party leakage:** no tracking beacons,
  analytics, external font, or CDN requests unless the user
  explicitly asks for them; the project never phones home.
- **Local by default:** user data stays local unless the user
  explicitly requests otherwise.
- **Automatic, not opt-in:** these protections are baked into every
  blueprint and ticket without asking the non-technical user first -
  privacy is a default, never a question.

## 23. Proportional Stack & Rigor Scoping

- **Match the stack to the ask:** a static website or simple
  client-side page (GitHub Pages, a landing page, a portfolio)
  ships as clean standalone `index.html`, `styles.css`, and
  `script.js` files generated directly - never an invented
  Python static-site generator, heavy build tooling, or a CMS
  unless the user explicitly asks for them.
- **Lightweight verification:** such pages are verified
  lightweightly with plain pytest checks - stdlib `html.parser`
  DOM structure, click-to-reveal contact safety, and zero console
  or syntax errors - keeping the harness verify prefix intact
  without a heavy Python test harness.
- **Full TDD rigor reserved:** the 100% stdlib trace line coverage
  Two-Step TDD suite stays reserved for Python applications, CLIs,
  data pipelines, and backend logic - where it earns its keep.
## 24. User-Intent End-to-End Outcome Tests

- **Observable outcomes, not wiring:** every feature ticket verifies
  observable end-user behavior - full input to rendered output, a
  persisted file, or interactive UI state change - never bare
  endpoint wiring (an `HTTP 200` without a state change proves
  nothing) and never tautological stubs (`assert True`).
- **Journeys from the stated goal:** assertions derive directly
  from the user's stated goal - websites: rendered content,
  interactive controls, and privacy/anti-spam behavior
  (section 22); CLIs/tools: real sample input producing
  valid output files; stateful UIs: persistence across reload.
- **Proportional pairing:** outcome tests pair with - never replace -
  structural unit tests, at the rigor section 23 scopes
  (lightweight plain-pytest checks for static sites; full
  Two-Step TDD for Python applications).
