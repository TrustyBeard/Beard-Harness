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