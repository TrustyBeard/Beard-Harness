# Beard-Harness — Implementation Assessment

**Version:** 0.3\
**Updated:** 2026-12-31\
**Status:** Consolidated assessment and correction checkpoint\
**Historical assessment reference:** Design & Direction v0.13 (owner-approved decisions 001–007 and four subsequent engineering refinements)\
**Current intended baseline:** [Design & Direction v0.15](DESIGN_AND_DIRECTION.md) (publication edition; subsequent obligations are identified below as review targets)\
**Repository:** TrustyBeard/Beard-Harness\
**Working branch:** review/architecture-baseline\
**Original assessment baseline:** [c9861d1ac29e50c0b932131fe40838d4f5569f44](https://github.com/TrustyBeard/Beard-Harness/tree/c9861d1ac29e50c0b932131fe40838d4f5569f44)\
**Contextual capability mapping baseline:** [c6418f7](https://github.com/TrustyBeard/Beard-Harness/tree/c6418f7)\
**Latest owner-confirmed development checkpoint:** [df23534fa177cdf9aacb63f6f817292e6fa994bf](https://github.com/TrustyBeard/Beard-Harness/commit/df23534fa177cdf9aacb63f6f817292e6fa994bf)

## Assessment purpose

Establish an evidence-based understanding of the existing Beard-Harness implementation, evaluate its alignment with the intended product direction, and identify justified engineering improvements.

## Assessment constraints

- Read-only investigation.
- Findings shall reference identifiable source-code evidence.
- Observed implementation shall remain distinct from inferred intent.
- Unverified runtime behavior shall be identified explicitly.
- Architectural recommendations do not constitute authorization to modify the repository.
- Development priorities shall be established separately in the Development Roadmap.

This revision preserves the original assessment purpose and constraints. It replaces the pending investigation placeholder with a consolidated account of the five review passes, independent checks, the contextual capability mapping and the subsequent configuration corrections. The original five-pass report retains its detailed line links and study exercises. This document is the assessment index and current disposition record, not a new runtime audit.

### Evidence and status conventions

| Evidence | Meaning |
|---|---|
| Source review | Behavior visible in a named source revision. A plausible failure path is not necessarily a reproduced failure. |
| Independent reproduction | A controlled observation reported in the independent review companion at the original baseline. |
| Cline report / owner confirmation | Local execution and diffs reported by Qwen/Cline or supplied by the owner. The reviewing assistant inspected supplied diffs where indicated. |
| Open / unverified | A question, source finding needing runtime verification, or capability without sufficient evidence. |
| Corrected in reviewed scope | A specific defect addressed in a committed change with reported verification. Broader capabilities may remain incomplete. |

Source line ranges below refer to the revision explicitly named, not automatically to the latest checkout. No repository fetch, new code inspection, full-suite rerun or independent remote CI review was performed for the v0.2 consolidation. The v0.3 publication update includes the owner-supplied local Git and documentation-loader excerpts described in §7.1. No new runtime audit or CI rerun was performed.

## Executive assessment

Beard-Harness is a collection of useful engineering capabilities under active integration and refinement. The compiler, queue, worktrees, configuration, model routing, context selection, verification, and checkpoints provide substantial foundations. Their existence does not establish a dependable product lifecycle.

The highest-value corrections concern the meaning of information across component boundaries. Earlier reviews found that configuration, user requirements and reported success could be lost or changed between the components that produced and consumed them. Several configuration-specific failures have now been corrected with real boundary tests. The next configuration questions concern dashboard resolution and runtime overlay ownership.

The latest reported suite is 2,393 passing tests, with exit code 0 and no failures or skips. The owner confirmed green remote CI for the latest checkpoint. This supports the reviewed development work. It does not demonstrate a successful live build, a complete sandbox, all target-platform behavior, or safe unattended development.

**Recommended disposition:** Preserve useful foundations, connect incomplete paths, correct demonstrated defects and consolidate duplicated responsibilities incrementally. Reconsider larger structural changes only where evidence and owner adjudication justify them. The first proposed product-level proof is a small local portfolio built, reopened, modified and recovered after an interruption.

## 1. Repository structure and architectural overview

### 1.1 Main responsibilities (Pass 1)

| Component | Observed role at the assessed revisions |
|---|---|
| setup.sh | Prepares the host environment, seeds missing host configuration and runs diagnostics. |
| ui/index.html, ui/app.js, ui/styles.css | Presents Studio, setup, queue and monitoring controls. |
| dashboard.py | Handles HTTP requests, chat, blueprint coordination, queue entry/start, integration and recovery operations. |
| architect_compiler.py | Builds planning prompts, architecture, ticket manifests and tests, with adoption and knowledge-related helpers. |
| config.py | Loads, merges and validates configuration, resolves roles and validates manifests and queues. |
| queue_runner.py | Loads the multi-project queue, applies overrides, orders projects and invokes the runner. |
| harness.py | Executes tickets in Git worktrees, manages attempts, verification, checkpoints, triage and reporting. |
| server_ctl.py | Manages model-server residency and selected thermal-control mechanisms. |
| repo_map.py, boa.py | Map repository symbols and relationships, select compact context, clip text, estimate tokens and parse verification evidence. |
| write_guard.py, visual_qa.py | Provide selected write/accessibility/audit checks and visual inspection mechanisms. |

Primary flow: Studio conversation → approved plan/blueprint → durable queue entry → runner pickup → isolated worktree execution → verification and commit → integration into intended target → demonstrated usable product.

Each transition needs its own evidence. A plan, queue entry, process ID, test result, worktree commit and delivered product support different claims.

**Preserve:** Human-readable project records, architecture layers, meaningful scope controls, worktrees, independent verification, recovery mechanisms and configurable resource protection. Large files are a prompt to inspect cohesion and independent change drivers; size alone does not establish an SRP violation.

**Source map:** Original five-pass report, Pass 1 §§1.2–1.4. [Compiler continuation](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/architect_compiler.py#L4149-L4260), [dashboard handoff](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/dashboard.py#L2180-L2297), [harness entry](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L3226-L3260).

### 1.2 Configuration responsibility findings

| Finding | Historical evidence | Current disposition |
|---|---|---|
| C-01 — Tests depended on ignored local config | Three guide tests failed in a clean checkout with missing roles; independent run at c9861d1 additionally reported 2,324 passed / 3 failed. | Corrected in T100A. Runtime startup behavior remains open. |
| C-02 — Queue lost merged settings at child boundary | Original default runner accepted merged config but passed only the project path; independent reproduction observed parent interval 0 and child interval 1. | Corrected in AR-001 with explicit child config transfer and real subprocess tests. |
| C-03 — Duplicate deep merge algorithms | Separate configuration and queue merge implementations could diverge. | Corrected in AR-002 with one authoritative implementation, compatible delegation and isolation tests. |
| C-04 — Effective configuration could reach dispatch invalid | Cline reproduced falsey coercion and invalid effective config accepted by injected runner. The real child rejected late without a structured parent diagnostic. | Corrected in AR-003, including public validator and explicit pre-dispatch rejection. |
| C-05 — Dashboard config can mask missing/invalid settings | Original dashboard default object can contain dashboard/state settings but no roles. | Open. AR-004 investigates actual resolution and first-use error paths. |
| C-06 — Runtime configuration overlay lifecycle | Prior architecture review identified potential stale layering and unclear scope/lifetime. | Open. AR-005 must establish concrete current behavior before correction. |
| C-07 — System-wide configuration precedence and responsibility boundaries | Target, host, queue, runtime and dashboard paths need reconciliation. | Open. AR-006 verifies representative handoffs, effective values and failure behavior after preceding corrections. |

**Source evidence:** [Original dashboard loader](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/dashboard.py#L225-L240), [original queue merge/dispatch](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/queue_runner.py#L263-L281), [original subprocess](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/queue_runner.py#L75-L94), [original child config selection](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L3239-L3245). See §6 for correction evidence. Design & Direction §§3, 4, 11, 16, 27.

**Important distinction:** The repaired queue-to-child path does not establish the correct configuration path for every dashboard or direct invocation. Deliberate defaults and authorized absence are legitimate. Silently ignoring invalid supplied data is not.

## 2. From a request to a working product (Pass 2)

| Finding | Evidence / consequence | Status |
|---|---|---|
| E-01 — Premature queue feedback | At c9861d1, ui/app.js displays a queued message before handoff/enqueue return. The server can reject an unverified entry with HTTP 409. | Source finding; actual delayed/rejected UI sequence unverified. |
| E-02 — Startup and pickup ambiguity | Dashboard startup helper can return false for an occupied lock or launch failure. A runner with an older queue snapshot may not pick up a later addition. | Source finding; reproduce late addition/retry and distinguish accepted, started and picked up. |
| E-03 — Mixed ticket accounting | Queue can infer passed counts from successful exit when detailed counts are absent; harness records blocked tickets internally. | Source prediction. The exact mixed two-ticket experiment has not been run in available evidence. |
| E-04 — Import authority | Adoption invokes write-capable continuation with an empty transcript; project metadata can change. | Source finding; user authorization and preservation of human work need representative tests. |
| E-05 — External batch preparation | Summary-and-file-reference notes, empty spec_refs, test-only scope and predecessor dependencies can lose requirements or unnecessarily block independent work. | Source finding; demonstrate full specification access, authorized production scope and genuine dependency handling. |

Sources at c9861d1: [UI enqueue](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/ui/app.js#L1430-L1515), [runner start](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/dashboard.py#L1732-L1755), [queue summary](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/queue_runner.py#L267-L295), [ticket loop](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L3176-L3189), [adoption](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/architect_compiler.py#L4283-L4297), [batch creation](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/dashboard.py#L1575-L1618). Design & Direction §§4–5, 7–8, 11, 22–23, 25.

Preserve the server's verified-handoff guard while investigating feedback, idempotent enqueue, actual pickup and durable completion. Treat read-only import and authorized modification as distinct activities. Corrected configuration diagnostics help E-03 but do not establish comprehensive truthful ticket accounting.

## 3. What survives the next session? (Pass 3 and contextual mapping)

### 3.1 Requirement lineage and completion

**K-01 — False readiness:** At c9861d1, vision checkoff matched at least two significant tokens across completed ticket text. The independent companion reproduced a criterion changing from unchecked to checked and readiness from false to true even though the requested manual tile-clearing behavior had no implementation. Neither a release nor a working game was demonstrated. At c6418f7 the same token-overlap mechanism was observed in source. This remains open at the latest checkpoint.

Sources: [vision checker at c6418f7](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L2741-L2788), [readiness at c9861d1](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/architect_compiler.py#L2489-L2502). Words can suggest a relationship. Parent satisfaction requires independent verification of intended outcomes.

**K-02 — Specification reference loss:** At c6418f7 the compiler asks for section-level spec_refs; [extract_doc_paths and prompt builder](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L612-L738) select the filename, discard the section and head-clip documents (default 9,000 characters). A referenced obligation near the end may not reach the model. Open source finding. Test a unique required rule beyond the clipping boundary.

**K-03 — Decomposition drift:** [decompose_ticket](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L1963-L2018) gives the planner the ID, title and scope files but omits detailed notes, spec_refs and test obligations. [build_substep_prompt](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L2019-L2066) supplies the resulting instruction and file slice without explicit inheritance of mandatory parent obligations. Open source finding. A task fitting a smaller context cannot be allowed to lose mandatory constraints.

### 3.2 Existing knowledge mechanisms

| Capability | Evidence and limits |
|---|---|
| Architecture layers | BASE always, HARNESS for self targets, CUSTOM for target projects in the reviewed compiler path. Preserve provisionally. Test precedence/conflicts and cross-project leakage elsewhere. |
| Context and AST mapping | repo_map.py builds cached Python symbol/import/name-matched call graphs. Harness selects bounded neighboring context around scope files. These relationships are useful source evidence but do not establish requirement meaning or exact dynamic call graphs. |
| Document slicing | Section indexes and bounded headings in architect_compiler.py help manage context. They do not guarantee delivery of every applicable obligation. |
| Project continuity | Context loader, vision, tasks, archives and architecture amendments exist. Verify worktree consistency and preservation of unfamiliar documents and corrected owner intent. |
| Conversation persistence | Archived/compacted chat with bounded storage is useful, but folded or clipped context may omit decisions. Prove preservation after restart and failed save. |
| Profiles and preferences | Local storage and prompt injection exist. Consent, deletion including retained copies, correct profile selection and off-machine exclusion have not been demonstrated. |
| Lessons and skills | Project-local lessons and extraction exist. A vetted, anonymized, reusable engineering lesson lifecycle and downloadable skill handling remain insufficiently established. |

Sources: [architecture layers](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/architect_compiler.py#L410-L438), [symbol graph](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/repo_map.py#L326-L458), [repo context](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L1387-L1416), [section slicing](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/architect_compiler.py#L2608-L2648), [context loader](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/architect_compiler.py#L2052-L2083), [document amendment](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/architect_compiler.py#L4689-L4720), [preferences](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/dashboard.py#L1082-L1105), [lessons](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L144-L165). Design & Direction §§6–7, 16, 21–24.

### 3.3 Approved architecture and remaining evidence needs

| Decision | Implementation relationship |
|---|---|
| 001 — Preserve parent requirements | Existing vision, architecture and task manifests provide inputs. Independent parent verification and stable requirement lineage need evidence and refinement. |
| 002 — Explicit requirements graph | Existing AST graph supplies implementation relationships. Requirement semantics and traceability require a distinct logical representation. |
| 003 — Evidence-based relationship authority | Separate observed facts, derivations, inferences and authorized decisions. Establish provenance and conflict handling. |
| 004 — Hybrid context assembly | Existing refs, rule layers, context budgets and graph selection provide a foundation. Resolve mandatory obligations deterministically and preserve them through decomposition and dispatch. |
| 005 — Recoverable batch contextualization | Existing batch paths, manifests and model residency windows are candidates for reuse. Confirm durable per-task artifacts, selective invalidation and recovery. |
| 006 — Evidence-reconciled recovery | Existing worktrees/checkpoints are useful but a failed commit may leave recorded state ahead of durable state. Verify reconciliation and safe repetition. |
| 007 — Dependency-aware scheduling | Existing depends_on and priority ordering are promising. Establish actual eligibility, independence and workspace/resource safety. |

These are owner-approved desired behaviors, not seven additional implemented subsystems. Graph schema/storage, JSON batch representation, checkpoint granularity, model selection and simultaneous residency remain decisions for later investigation. Smaller models should receive explicit relationship mappings. Do not introduce graph infrastructure merely to satisfy a diagram.

## 4. What does a passing result establish? (Pass 4)

| Finding | Evidence / consequence | Disposition |
|---|---|---|
| V-01 — False completion after rejected commit | At c9861d1, commit_scope writes done before commit. Already-passing shortcut returns success despite a failed commit. Independent reproduction showed queue success, working manifest done, committed manifest pending and unchanged HEAD. Source still showed the shortcut at c6418f7. | Reproduce both ordinary and shortcut paths, then reconcile persisted status and restart behavior. |
| V-02 — Red-first false evidence | Nonzero test exit can represent setup/collection failure instead of intended assertion failure. | Open source finding; test intended defect-sensitive failure separately. |
| V-03 — Regression comparison vs clean suite | Recognized failure-key subtraction and ignored exit status may produce a clean claim despite existing failures or unparseable output. | Open source finding. Preserve detection of new regressions, report existing failures and actual exit precisely. |
| V-04 — Gate parity across decomposition | At c6418f7 normal attempts include line coverage while the substep path checkpoints syntax-valid edits and ends with scoped verification; equivalent coverage gate invocation was not identified on that path. | Open source finding. Verify all applicable gates on each path, including failed intermediate checkpoints. |
| V-05 — Outcome and visual verification | Prompt-text tests establish delivered instructions. Visual walkthrough targets the dashboard and may inspect pre-click captures or continue on click errors; text fallback cannot prove contrast. | Open product assurance gap; exercise actual produced software and its outcomes. |
| V-06 — Thermal controls | Between-call checks and a midstream pause/resume watcher exist. Owner reports Linux-only midstream function. Sensor availability, physical cooling, platform coverage and safe resumption are unverified. | Preserve legitimate protections and user authority. Verify through controlled fixtures and appropriate hardware checks without assuming physical results. |
| V-07 — Containment and trust boundaries | Existing scope/write checks and audit helpers cover selected paths, not proof of all reads/writes or process isolation. Original roadmap identifies path traversal, dashboard request authority, sandbox and offline gates. | Open; reconcile preserved CSV tickets before arbitrary generated code or unattended use. |

Sources: [commit helper](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L591-L609), [shortcut at c6418f7](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L1456-L1478), [red-first](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L1194-L1227), [periodic full-suite comparison](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/harness.py#L3197-L3213), [decomposed execution](https://github.com/TrustyBeard/Beard-Harness/blob/c6418f7/harness.py#L2091-L2190), [visual loop](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/visual_qa.py#L615-L637), [thermal watcher](https://github.com/TrustyBeard/Beard-Harness/blob/c9861d1/server_ctl.py#L196-L295). Design & Direction §§3, 9, 16–19, 25, 27.

## 5. Alignment with intended product (Pass 5)

These are reference acceptance scenarios from Design & Direction §26. No complete product trial was performed.

| Scenario | Current evidence and proposed decisive check |
|---|---|
| A. Accessible iPad Mahjong | Planning guidance exists; actual native delivery and gameplay unverified. Win, wait, clear a single tile manually and verify remaining tiles, contrast, touch, privacy and absence of timer. Disclose platform/toolchain limitations. |
| B. Delegated portfolio | Promising first proof. Supply synthetic owner-approved content, delegate layout, verify actual responsive pages, links, keyboard navigation and local preview. Reopen, remove/change one link, preserve unrelated links and recover after interruption. No publication. |
| C. Import and maintain | Write-capable adoption exists. Use disposable existing software with manual work and an unconventional architecture document. Inspect without writes, correct inferred intent, approve one change, check preservation and reversal. |
| D. Collaborative creative development | Local workspace helpers exist. Named app integrations, live round trip, asset provenance and pair programming remain unverified. Confirm authorized edit to an actual asset and preserve original on disconnect/conflict. |
| E. Resilient unattended batch | Existing batch/queue/model mechanisms are partial. Test full requirements, dependency preflight choice, independent vs dependent work, durable prepared artifacts, restart, actual committed outcomes and safety boundaries. |
| F. Repository collaboration | Local Git operations exist. Shared assignment, conflict handling and distribution are not established. Test two disposable clones and a shared tracker. Keep private information local and publication separately authorized. Peer-to-peer compute remains out of scope. |
| G. Private accumulated competence | Preferences and project lessons persist. Test informed local-memory consent, decline, deletion, project separation and simulated cloud-request exclusion; transfer only an appropriately anonymous supported lesson. |

## 6. Subsequent corrections and evidence

All local verification counts in this section are reported by Cline/owner. Remote CI is owner-confirmed, not independently inspected for this consolidation. The table preserves the distinct checkpoints.

| Work | Commit | Reported evidence and limits |
|---|---|---|
| T98 — Baseline | d52291d | Baseline recorded; owner-supplied Git log identifies local milestone-1 at bc541f5. Remote tag publication unverified. |
| T99 — Test independence | 8d5681b | 2,327 passed. Tests independent of local Git identity/engine folder. Runtime missing-identity and missing-engine handling still open. |
| T100 snapshot | c9861d1 | Workflow added, pending CI. 2,324 pass / 3 fail in clean copy; configured 2,327 pass. |
| T100A — Guide fixture | 3a5bdfd | Three tests isolated using existing _cfg helper at configuration seam. Targeted 3 pass in both environments. Full configured and clean-copy suites 2,327 pass. No assertion changes. |
| T100 — Completion bookkeeping | 8180dfd | Owner-confirmed Actions run #2 green for Linux Python 3.11 and 3.14. T100 marked done; changelog updated; local 2,327 pass. |
| AR-001 — Handoff | 5ed9e00 | Effective config transferred explicitly in private temporary JSON; child CLI receives it; invalid explicit path/type errors, cleanup behavior, None vs empty dict contract verified. 2,350 pass. Supplied report and review corrections checked. |
| AR-002 — Merge | c6418f7 | Single authoritative deep merge implementation, strict input contracts, nested copy isolation, compatibility preserved. 2,366 pass. Supplied diffs and isolation assertions reviewed. |
| AR-003 — Validation | df23534fa177cdf9aacb63f6f817292e6fa994bf | 2,393 pass, zero failures/skips, full exit 0. Baseline red-first 15 failed / 96 passed; final targeted 111 passed and final review corrections 4 passed. Owner reported green CI and clean working tree. |

**AR-001 evidence detail:** Real run_queue → default subprocess → harness CLI → load_config → checkpoint behavior. Contrasting base-vs-disk interval settings established the effective value's downstream effect; invalid overrides produced explicit failure. A second correction enforced unsupported config types and blank CLI paths and cleaned the deliberate cleanup-failure fixture. This resolved C-02 within the tested handoff path. Temporary-file cleanup after a hard process interruption and complete configuration normalization/precedence are broader recovery questions.

**AR-002 evidence detail:** Merge authority resides in config.py. Queue delegates while preserving compatibility; base must be a dictionary, override a dictionary or None. Nested dict merges and replacement behavior remain explicit; successive project fixture verifies independent copies and preserved base. This resolved C-03 within the reviewed scope.

**AR-003 evidence detail:** config.validate_config is a public alias-compatible interface to one authoritative validator. Queue explicitly handles absent/None/empty overrides and rejects other types there and at the file loader; it validates merged config before runner invocation. A per-project invalid effective config is reported in structured errors and independent valid work continues. The existing malformed-queue fail-fast contract is preserved. Child-side validation remains. The test changes upgraded partial fixtures to valid bases while preserving strict equality and isolation; A3 was updated for parent-side rejection. Review corrections made absent/None/empty genuinely distinct and narrowed claims from stderr/output markers. Separate invocation-recording regression tests prove runner non-invocation on invalid input. Cross-field thermal hysteresis tests demonstrate semantic validation of the merged state. The production path still needs wider configuration responsibility verification; direct low-level default runner calls retain their own narrower contract.

**Correction boundaries:** No changes to dashboard fallback, overlay lifecycle, global requirements graph, broader queue scheduling, or security containment were authorized in AR-001–003. No claim is made that the whole application is functional.

## 7. Open investigation and change control

- Resume with C-05 / AR-004. Trace dashboard config use and error handling before choosing a correction. Establish real first-use behavior and preserve authorized setup semantics.
- C-06 and C-07 follow; verify current code and runtime evidence before scope approval.
- E-01–05, K-01–03 and V-01–07 are retained as findings. Recheck against the latest committed revision before calling them current defects.
- Verify safety boundaries and truthful status before wider product trials. Use controlled local fixtures and disposable projects; no actual private data or unauthorized cloud calls required.
- Later owner decisions concern graph representation, privacy-aware knowledge reuse, scheduling/recovery details, platform support and proportional verification. Existing code may satisfy some of these obligations.
- Implementation priorities, ticket status and acceptance gates live in the accompanying Development Roadmap. This assessment is evidence, not a work authorization. See the [Development Roadmap](DEVELOPMENT_ROADMAP.md) and [Development Process](DEVELOPMENT_PROCESS.md).

### 7.1 Documentation placement and context ingestion (publication investigation)

The owner supplied a fresh local fetch/status/log report and source excerpts on branch `review/architecture-baseline` at `df23534`. The worktree was clean, the local tracking ref for the review branch matched HEAD, and remote-main comparison included the earlier T98/T99 commits.

- `architect_compiler.py::load_existing_context` reads top-level Markdown under the selected target's `docs/` directory. Compiler and Studio context assembly use the resulting `docs_md` field, subject to clipping.
- `scan_prompts_folder` defaults to `prompts/` and supports explicitly selected directories; blueprint selection uses named files. The repository-map default is Python source, with configurable inclusion.
- The owner-supplied search found no special automatic `development/` reference in the tracked Python and JSON files searched. Use `development/` for human-facing governance to avoid the identified automatic `docs/*.md` ingestion. This is source-level evidence limited to the inspected mechanisms, not a guarantee against explicit reads, custom configuration or other context paths. No runtime behavior was changed or retested by this investigation.
- This placement decision does not authorize these documents to become project requirements, nor does it replace the existing architecture layers.

### 7.2 Alignment review targets added by Design & Direction v0.14–0.15

The design document was reviewed and refined after the original assessment. The following are cross-references and prospective verification obligations. They do not establish new observed defects or demonstrate implementation compliance. Assess them within existing approved work where applicable, and review later work scopes separately.

| Direction | Related evidence and review target |
|---|---|
| Verification-first engineering and inference allocation (§§3, 8, 9, 16, 27) | V-02–V-05, K-01–K-03. Establish defect-sensitive outcomes, preserve mandatory context, and assess where mechanical work can replace unnecessary inference. |
| Verification independence and evidence integrity (§16) | V-02–V-05. Establish whether the implementation can weaken or bypass its acceptance obligations. Legitimate test corrections remain reviewable. |
| Verification evidence validity and selective reverification (§16) | K-01, V-01, V-03–V-05. Determine applicability after relevant change and recovery. Evidence from a passing historical run has limited scope. |
| Instruction authority (§19) | E-04–E-05, K-02–K-03, V-07 and §7.1 above. Verify authority and resource boundaries across import, context assembly and execution. |
| Transactional completion (§25) | E-01–E-03, V-01, decision 006. Verify actual state transitions and reconcile incomplete effects. |
| Empirical effectiveness and requirement/decision/hypothesis distinctions (document governance, §27) | Decisions 001–007 and product scenarios (§5). Preserve approved requirements while testing proposed mechanism benefits proportionately. |
| Capability-aware execution (§9) | Model, context and resource controls. Supporting safeguard; distinguish harness deficiencies from model limitations, without assuming a model-capability defect. |

## Source register and revision history

1. Implementation Assessment v0.1 (original purpose, constraints and c9861d1 baseline; first section pending).
2. Beard-Harness-Assessment-Passes-1-5.md (internal review record) (complete original five-pass source review and study exercises, c9861d1).
3. Beard-Harness_Review-Companion_c9861d1.md (internal review record) (independent reproductions, E1–E2; original runs retained).
4. Contextual capability mapping at c6418f7 and owner adjudication of decisions 001–007 in the development conversation.
5. Cline Plan/Act reports, incremental diff reviews and owner-reported Git and CI checkpoint evidence through df23534. Results were reviewed in the development conversation; complete reports are retained there.
6. Design & Direction v0.13 (historical assessment reference); [v0.15](DESIGN_AND_DIRECTION.md) (current intended baseline, publication edition).
7. Original sprint CSV (historical ticket IDs, acceptance criteria and dependencies; preserved in the roadmap).
8. Owner-supplied local Git status/fetch/log and source search/excerpts at df23534 (documentation-placement investigation).

Private source records are retained by the maintainer. Public source links above are the reproducible starting points for independent inspection; this document does not claim publication of all original transcripts or independent test logs.

| Version | Change |
|---|---|
| 0.1 | Original assessment framework and c9861d1 baseline. |
| 0.2 | Consolidated Passes 1–5, independent evidence, contextual mapping and verified correction reports; updated requirements reference to v0.13 while retaining original evidence revisions. |
| 0.3 | Publication preparation: preserve historical evidence, align review targets with v0.15, record documentation-placement source investigation, and remove private storage links. No new runtime audit. |
