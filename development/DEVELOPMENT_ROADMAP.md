# Beard-Harness — Development Roadmap

**Version:** 0.2\
**Updated:** 2026-12-31\
**Requirements baseline:** [Design & Direction v0.15](DESIGN_AND_DIRECTION.md) (publication edition)\
**Evidence baseline:** [Implementation Assessment v0.3](IMPLEMENTATION_ASSESSMENT.md) (historical assessment evidence retained)\
**Repository:** [TrustyBeard/Beard-Harness](https://github.com/TrustyBeard/Beard-Harness)\
**Active review branch:** review/architecture-baseline\
**Latest owner-confirmed checkpoint:** [df23534fa177cdf9aacb63f6f817292e6fa994bf](https://github.com/TrustyBeard/Beard-Harness/commit/df23534fa177cdf9aacb63f6f817292e6fa994bf)

## 1. Resume here

**Sprint 1 — 4 of 7 objectives complete (57%). Next: AR-004, dashboard configuration fallbacks.**

Owner-supplied post-fetch Git status confirmed a clean working tree and matching review branch tracking ref at df23534. Last reported local full suite **2,393 passed, 0 failed, 0 skipped, exit 0**. Remote CI green as confirmed by the owner. The latest CI logs and remote state were not independently reviewed by the reviewing assistant. Baseline configuration, handoff and merge corrections stay in the review branch until the owner decides on integration. No assumption that a pull request has already been opened or merged.

Begin AR-004 with one fresh Cline task in Plan mode. Confirm HEAD/status, trace actual dashboard configuration paths and inspect relevant tests. Cline is offline; use its local source and test evidence. Do not infer that an earlier source finding still reproduces on the latest code.

### Current sprint board

| ID | Objective | State | Depends on | Evidence |
|---|---|---|---|---|
| T100 | Linux CI | Complete | T99; T100A | 8180dfd; owner-confirmed both matrix legs green |
| AR-001 | Repair queue-to-harness configuration handoff | Complete | T100 | 5ed9e00; 2,350 pass |
| AR-002 | Consolidate configuration merge and input contracts | Complete | AR-001 | c6418f7; 2,366 pass |
| AR-003 | Validate effective configuration before dispatch | Complete | AR-002 | df23534; 2,393 pass; owner-confirmed CI green |
| AR-004 | Correct dashboard configuration fallback behavior | Next — planning | AR-003 | Assessment C-05 |
| AR-005 | Correct runtime configuration overlay lifecycle | Planned | AR-004 | Assessment C-06 |
| AR-006 | Verify configuration responsibility boundaries | Planned | AR-005 | Assessment C-07 |

T98 and T99 are completed prerequisite work, and T100A is the corrective part of T100, so they are recorded below but excluded from the seven-objective tally. These are roadmap records, not changes to the executable tasks.json. AR-001/002 identities were assigned retrospectively; existing commit messages and hashes are deliberately preserved. The dependency chain for AR-004–006 is the proposed working order, subject to the local findings and owner review.

### Status language

- **Complete:** Owner accepted the implementation and confirmed its commit, with the reported verification recorded. T100 additionally required green CI before completion. CI for a newer checkpoint does not by itself verify every product behavior.
- **Next — planning:** Work may be investigated and a bounded Plan prompt prepared. Act and scope require approval.
- **Planned:** An intended objective accepted for sequencing, awaiting a specific implementation plan.
- **Candidate:** Preserved finding or historical ticket whose scope, priority or design still needs adjudication.
- **Deferred:** Intentionally postponed pending justification, evidence, resources or owner preference.
- **Blocked:** Record the precise unmet prerequisite, observed failure and independent work still eligible.

## 2. Sprint 1 — Configuration integrity

### Completed baseline and corrections

| ID | Commit | Evidence |
|---|---|---|
| T98 | d52291d | Test baseline recorded; local milestone-1 tag observed at bc541f5. Remote tag status unverified. |
| T99 | 8d5681b | 2,327 pass; test independence from local Git identity and engine directory. Does not settle real first-run runtime handling (T124/T125). |
| T100A | 3a5bdfd | Test-only fixture isolates three guide tests from machine-local config; clean and configured full suites both 2,327 pass. |
| T100 | 8180dfd | Linux Python 3.11/3.14 CI with pinned pytest, contents read permission and no configured Git identity; owner-confirmed run #2 success; bookkeeping commit. |
| AR-001 | 5ed9e00 | Explicit private temporary JSON transfer to actual harness child; contrasting downstream behavior, explicit failure and cleanup contracts. 2,350 pass. |
| AR-002 | c6418f7 | Single configuration merge implementation with strict inputs and independent copies. 2,366 pass. |
| AR-003 | df23534fa177cdf9aacb63f6f817292e6fa994bf | Public validation interface, explicit override handling, rejection before dispatch, actionable structured failure and continued independent work. 2,393 pass; final exit 0; owner-confirmed CI green. |

Full configuration validation is the authority of config.py, while queue execution enforces the result. One authoritative merge/validator, explicit handoffs and no silent invalid-input coercion have been established in the reviewed paths. The currently approved AR-003 contract accepts absent, None and empty object overrides, and rejects other types. Malformed queue input still fails before the run; invalid effective project configuration fails the affected project. This is the current bounded contract, not the final scheduling policy for every kind of malformed item.

### AR-004 — Dashboard configuration fallbacks

**Goal:** Establish correct dashboard configuration resolution and visibly distinguish authorized initialization/defaults from configuration failure. Design & Direction §§3–5, 16, 27. Assessment C-05.

**Initial read:** dashboard.py configuration loader and callers, config.py, setup.sh, relevant dashboard/setup/chat tests and example configuration. Identify which paths intend host-wide settings versus project-specific settings, when config is genuinely absent, when invalid input is concealed, and how the error reaches the user. Check first-run setup and role resolution separately. Compare real behavior with deliberate minimal test fixtures.

**Proposed done when:**

- A valid configured path still supplies the expected role/settings to its consumers.
- Missing or invalid required configuration produces an actionable result, with no silent substitute that conceals failure.
- Intentional setup/default behavior remains available and is explicitly distinguished.
- Regression evidence establishes the real relevant sender/receiver behavior and reported error.
- Full suite remains green with no unjustified assertion changes.

Production scope, missing-config behavior, user-visible error handling, and exact tests require Plan review. Do not assume every fallback is wrong or change setup/config schemas broadly.

### AR-005 — Runtime configuration overlay lifecycle

**Goal:** Establish who owns runtime overrides, their precedence and lifetime, including start, pause/resume, stop and recovery. Assessment C-06, Design & Direction §§9, 25, 27.

**Proposed done when:** A controlled reproduction demonstrates any stale/incorrect layering, the approved correction preserves authorized persistent settings while applying only intended run-local overrides, and contrasting tests establish creation/use/termination/recovery behavior and isolation. Do not treat a speculative overlay concern as an established defect. Review user authority to adjust protection settings.

### AR-006 — Configuration responsibility boundary verification

**Goal:** Exercise representative configuration resolution across host, target, dashboard, queue, runner, runtime overlay and child boundaries. Assessment C-07.

**Proposed done when:** Approved precedence and scope are documented and reflected in tests. Actual downstream settings are verified with conflicting valid inputs and relevant invalid inputs. Test isolation, explicit failure, user-authorized overrides and no accidental rule/config bleed between Beard-Harness and target projects. Retain the real integration evidence from AR-001–003. A broader configuration policy redesign requires separate adjudication.

### Sprint exit

All seven objectives reviewed and committed, relevant targeted and full regression suites green, and cumulative branch CI confirmed. Review the cumulative diff from main to the review branch. The owner decides if and when to open/merge the pull request. Keep a description mapping T98, T99, T100, T100A and AR identifiers to commits, including the review snapshot and documentation commit where applicable. The owner-supplied post-fetch log places origin/main at bc541f5; its comparison to the review branch includes T98 and T99. Recheck the comparison at sprint exit. Do not force-push merely to rename older commits.

## 3. Proposed five-sprint sequence

Only the current Sprint 1 objectives have been established in detail. The remaining sprint titles preserve the agreed direction and serve as a provisional plan. Review evidence and owner decisions after each sprint; do not require completion of all five assessment passes again before useful development.

| Sprint | Focus | Proposed exit evidence |
|---|---|---|
| 1 | Architectural foundations and configuration integrity | Scope-correct effective config; explicit errors; boundary tests; green cumulative CI. |
| 2 | Execution lifecycle, truthful state and reliability | Real controlled queue/runner/checkpoint transitions; rejected commits do not become done; dependency failure is accurately reported; required containment work supports the next safe proof. |
| 3 | Knowledge, requirements and continuity | Traceable preserved intent; mandatory context reaches bounded tasks; authority and isolation demonstrated; prepared batches can recover and invalidate selectively. |
| 4 | Engineering assurance | Defect-sensitive and outcome-based checks, consistent enforcement across paths, security and permission boundaries, evidence-based parent completion. |
| 5 | Product alignment and proof | Representative local creation and maintenance outcomes, accessibility, privacy, delivery and credible limitations. |

### Alignment with the refined design baseline

The v0.14 and v0.15 requirements refine review and acceptance across the existing roadmap. Apply the relevant provisions within each authorized scope. In particular, Sprint 2 will use completion integrity and evidence reconciliation for execution lifecycle work, Sprint 3 will review instruction authority and evidence applicability during context and knowledge work, and Sprint 4 will emphasize independent, defect-sensitive verification and selective reverification. Sprint 5 will evaluate representative outcomes and mechanism benefits where practical. Capability-aware execution remains a supporting obligation across these phases. These are emphasis areas for existing objectives, not added tickets or blanket implementation authorization. See Assessment §7.2 for evidence cross-references.

### Sprint 2 — Candidate work

- **E-01 / E-02:** Distinguish durable queue acceptance, runner launch and pickup. Exercise delayed/rejected response, existing runner and late additions.
- **V-01 / E-03:** Reproduce rejected Git commits on both normal and already-passing paths; compare working and committed manifest, returned result, queue counts and restart. Reproduce a mixed two-ticket case. Never infer successful work solely from exit 0.
- **Decision 006/007, E-05:** Validate dependency eligibility and independent work continuation against actual state. Reconcile checkpoint, branch and run status before resumption. Keep independent progress within authorized safe scope.
- **T113, T115, T124, T125:** Interpreter resolution, real controlled fake-model integration and basic first-run prerequisites; see historical register. Demonstrate a real red-to-green ticket in a disposable project without live inference before expanding trials.
- **Safety/containment:** Reconcile T101–T110 early in this sprint (or sooner if a test or next build genuinely requires them). Use safe synthetic fixtures while these boundaries are assessed. The original path/HTTP/sandbox/offline objectives are important; do not launch arbitrary generated code or broader unattended trials before establishing the relevant boundaries. Assess capability and authorization proportionately, retaining owner control over app protection settings.

### Sprint 3 — Candidate work

- **K-02 / K-03:** Resolve specific spec_refs, preserve notes and applicable obligations in decomposition, and verify inheritance with requirements beyond clipping limits. Start with narrow existing data-flow improvements.
- **Decisions 001–004:** Establish stable requirement identity, ancestry, typed relationships and authority. Reuse existing architecture layers, manifests and AST mapping wherever justified. Mandatory context remains intact even if jobs must be decomposed or a different authorized model selected.
- **Decision 005:** Evaluate recoverable batch intermediate JSON (candidate representation), selective invalidation, model residency and actual time/VRAM costs. Keep prepared tasks until executed and durably reconciled. No assumed performance benefit or graph DB requirement.
- **K-01, E-04, E-05:** Preserve parent intent, verify source access and permitted scope on batch/upload/import; distinguish suggested from established relationships and inspection from modification.
- **Privacy/continuity:** Check memory consent, correct profile, local-only retention, deletion, isolation of self and target rules, and anonymous lesson transfer. Preserve human-readable artifacts. Consider larger knowledge-system rework only after evidence and owner review.

### Sprint 4 — Candidate work

- **V-02 / V-03:** Establish actual intended red-first failures and accurate complete-suite status. Preserve meaning of assertions and make test exit evidence explicit.
- **V-04:** Compare verification gates on normal, shortcut, expansion and decomposed paths. Verify adaptive corrective context, bounded retries and no implicit relaxation of mandatory rules.
- **K-01 / V-05:** Require evidence of actual parent outcome, including downstream behavior; words in ticket notes may propose links only. Test visual/interaction states after action and persistence across reopening.
- **V-06 / V-07:** Verify configurable thermal and resource protections, containment and relevant security/privacy/accessibility controls. Remaining platform, interpreter and structural tickets are candidates where justified by findings.
- Consider bounded restructuring (T118–T122) only where responsibilities, duplicated rules or test behavior warrant it. Preserve compatibility and real behavioral checks.

### Sprint 5 — Candidate work

- Prioritize the proposed local portfolio creation, reopening, one narrow modification and recovery exercise (Assessment §5B). Verify delivered pages, exact links, persistence, keyboard accessibility and no unauthorized publishing. Conduct an early controlled version in Sprint 2 if feasible and safe; deepen the proof here.
- Extend to the intended accessibility, import, batch, privacy, creative integration and repository collaboration scenarios using Design & Direction §26.
- Revisit T111, T112 and T123 usefulness/benchmark work when a meaningful comparison is possible and the owner wants it. Earlier owner direction treated model evaluation as out of scope for the current stage. Do not gate basic usefulness on a model competition or expensive hardware.
- Use observed utility, safety and resource limits to decide what enters the first dependable release. The full product direction is larger than that release.

All these objectives are candidate groupings rather than assigned atomic tickets. New permanent identifiers and exact order follow adjudication. Avoid using speculative later tasks to prolong the current sprint.

## 4. Original CSV reconciliation register

The original 28-row sprint sheet is retained as a historical record. The old sprint labels record its historical organization. Preserve every identifier, title, original acceptance criterion, file hint and listed dependency until reconciliation. T98–T100 have current completion evidence. Other historical rows remain candidates unless separately authorized; assessment-based sprint placement below is proposed, not an instruction to execute them or proof of a defect at the latest revision.

T101–T125 numbers may appear out of sequence because the original sheet already has that order. Keep stable IDs for traceability in this revision. If later renumbering is desired, maintain a mapping from the original ID to its replacement instead of obscuring existing references. AR identifiers distinguish the new configuration work without overwriting the existing numbered backlog.

| ID | Original ticket | Original sprint | Original done when | Original file hint | Original Needs | Current disposition / proposed placement |
|---|---|---|---|---|---|---|
| T98 | Tag milestone-1 and record test results | 0 Baseline | Tag exists; pass/fail counts written down | git only | — | Complete — d52291d |
| T99 | Make tests independent of your machine | 0 Baseline | Suite passes with no global git identity, as a normal user | tests/ | T98 | Complete — 8d5681b |
| T100 | Add Linux CI | 0 Baseline | Full suite runs green on every push | .github/workflows/ | T99 | Complete — 8180dfd |
| T101 | Write failing path containment tests | 1 Containment | Tests fail for ../, absolute, sibling-prefix and symlink paths | tests/test_path_containment.py | T98 | Candidate — 2 (early safety work) |
| T102 | One containment check for all writes | 1 Containment | Write tests pass, including fenced-block fallback | harness.py, write_guard.py | T101 | Candidate — 2 (early safety work) |
| T103 | Reject unsafe scope_files | 1 Containment | Manifest validation reports each unsafe path | config.py | T101 | Candidate — 2 (early safety work) |
| T104 | Contain reads in prompt building | 1 Containment | Outside file contents never enter a prompt | harness.py | T102 | Candidate — 2 (early safety work) |
| T105 | Check Host and Origin | 1 Containment | Foreign Host or Origin is refused | dashboard.py | T100 | Candidate — 2 (early safety work) |
| T106 | Require session token and JSON | 1 Containment | State-changing requests without both are refused | dashboard.py, ui/ | T105 | Candidate — 2 (early safety work) |
| T107 | Design the sandbox (plan only) | 1 Containment | Decisions written: mounts, network, environment, macOS | ARCHITECTURE.md | T104 | Candidate — 2 (early safety work) |
| T108 | Run verification inside bubblewrap | 1 Containment | Test code cannot write outside, use network or read secrets | harness.py | T107 | Candidate — 2 (early safety work) |
| T109 | Block unattended runs without sandbox | 1 Containment | Run refuses to start and says why | harness.py, queue_runner.py | T108 | Candidate — 2 (early safety work) |
| T110 | Add offline mode | 1 Containment | Non-local model URLs are refused when on | config.py, harness.py | T106 | Candidate — 2 (early safety work) |
| T111 | Pick 5 to 10 usefulness test tickets | 1b Usefulness | Tickets and pass criteria fixed before any run | benchmark list | T98 | Candidate — 5 / deferred for now |
| T112 | Compare harness with Cline alone | 1b Usefulness | Pass rate, quality, time and tokens recorded; disposable projects | results notes | T111 | Candidate — 5 / deferred for now |
| T113 | Use one Python interpreter resolver | 2 Reliability | Project without .venv gets through coverage gate | harness.py | T100 | Candidate — 2 |
| T114 | Add macOS to CI | 2 Reliability | Suite runs green on macOS | .github/workflows/ | T100 | Candidate — 2 or 4; platform review |
| T115 | End-to-end test with fake model server | 2 Reliability | One ticket goes red to green with real git and pytest | tests/ | T113 | Candidate — 2 |
| T116 | Move default strings into config.py | 2 Reliability | Model names are defined in one place | config.py and callers | T115 | Candidate — 2; reassess after AR-006 |
| T117 | Align minimum Python version | 2 Reliability | README and setup.sh state the same version | README.md, setup.sh | T100 | Candidate — 2 |
| T124 | Handle a missing git identity | 2 Reliability | User without one can proceed, or sees plain instructions | architect_compiler.py, harness.py | T99 | Candidate — 2 |
| T125 | Handle a missing engine folder | 2 Reliability | Plain message says what is missing and how to fix it | server_ctl.py, config.py, dashboard.py, harness.py | T99 | Candidate — 2 |
| T118 | Replace exact-wording tests | 3 Structure | Prompt rewording no longer breaks tests; split per area | tests/ | T115 | Candidate — 4; justify |
| T119 | Extract model client | 3 Structure | Suite green; patches reach moved code | harness.py, llm_client.py | T118 | Candidate — 2 or 4; justify |
| T120 | Extract git operations | 3 Structure | Suite green; patches reach moved code | harness.py, git_ops.py | T119 | Candidate — 2 or 4; justify |
| T121 | Extract verification | 3 Structure | Suite green; patches reach moved code | harness.py, verification.py | T120 | Candidate — 4; justify |
| T122 | Extract dashboard services | 3 Structure | Suite green; routes only handle HTTP | dashboard.py | T121 | Candidate — 2 or 4; justify |
| T123 | Grow the benchmark | 4 Proof | Each advanced feature is kept or cut on data | benchmark list | T122 | Candidate — 5 / deferred for now |

**Reconciliation qualifications:** T100's defined matrix coverage has been demonstrated in owner-confirmed runs, not every possible future push. T101–T110 are preserved security and isolation objectives. For T107–T109, plan the threat model, platform-appropriate sandbox, safe alternatives and unattended authorization behavior before choosing bubblewrap or a refusal policy; the original mechanism and acceptance language remain visible in the table. This preserves the local-first and user-authority direction. T110's offline behavior needs an explicit connectivity-policy test. T114 requires macOS execution evidence and resource availability. T116 and T118–T122 may be satisfied in part through existing or future focused changes; do not extract modules or globally loosen tests merely because the historical ticket suggests it. Revalidate T124/T125 as user-facing runtime scenarios, not just hermetic test fixtures. No historical entry has been discarded.

## 5. Working procedure

For each atomic ticket, use the established owner/Cline/reviewer workflow. The [Development Process](DEVELOPMENT_PROCESS.md) records the detailed review and verification procedure.

1. Confirm ticket identity and clean starting revision. Start one fresh Cline task with a short Plan-only prompt including ticket, read, may change, out of scope, done when, verify and rules.
2. Review the plan. Establish source evidence and any consequential choices. The reviewer distills the technical trade-offs into manageable questions. Adjudicate and explicitly authorize Act.
3. Cline changes only approved scope. Preserve the relevant test baseline; where practical, demonstrate intended failure before correction, then passing outcomes. Report changes to assertions, fixtures, skipped/removed tests and any scope expansion requests. Stop and report a repeated failure after two attempts according to the existing local workflow.
4. Review the full diff (including untracked files) and test/exit results, with real boundaries exercised where required. Fix reviewed deficiencies without widening the ticket.
5. Leave changes uncommitted until the owner's review. The owner commits with the ticket ID in the message and sends the hash. Record test counts and evidence provenance. Push and check CI where required; do not assert external verification never performed.
6. Update this roadmap and the corresponding Implementation Assessment finding. The owner maintains the Engineering Journal with learned concepts. Design & Direction changes only with owner adjudication of lasting obligations.
7. Between sprints, review findings, owner adjudication, recommendations and a second owner review where useful, then runtime verification of significant findings. Use bounded refactoring sprints rather than holding productivity for a long monolithic report. Resume from recorded checkpoints after interruptions.

### PR and release evidence

Keep implementation work recoverable on the review branch. A compare/PR description should identify scope, ticket IDs, commit hashes, local/remote test evidence and unresolved findings. Owner authorizes publication/integration separately. Green CI is a development checkpoint; the actual intended software, permissions, safety and delivery still need representative verification.

## 6. Source and change control

- [Design & Direction v0.15](DESIGN_AND_DIRECTION.md) — intended product and engineering obligations; an earlier v0.13 reference is retained in the historical assessment.
- [Implementation Assessment v0.3](IMPLEMENTATION_ASSESSMENT.md) — original and updated source evidence, independent reproductions, bounded correction evidence, and open findings.
- Private engineering learning records are maintained separately and are not included in this publication.
- Original Beard-Harness sprint sheet - Sprint (1).csv — historical 28-row ticket register, preserved above.
- Owner/Cline reports and review discussion through AR-003; approved owner architecture decisions 001–007 and subsequent refinements through v0.15.

Version 0.1 establishes the active sprint tracker and consolidates the provisional five-sprint structure. It preserves the original backlog rather than modifying the CSV. Version 0.2 prepares the roadmap for publication, reconciles references to v0.15 and assessment v0.3, and records the latest repository inspection without changing ticket IDs, status, order or scope. This roadmap itself does not authorize repository edits, new infrastructure or changed implementation scope.
