# Beard-Harness — Development Process

**Version:** 0.1\
**Updated:** 2026-12-31\
**Status:** Working development procedure for Beard-Harness itself.

## 1. Purpose and authority

Beard-Harness is pre-alpha and under incremental architectural remediation. The aim is to demonstrate reliable intended behavior on consumer hardware, with engineering rigor proportional to the project and its risks. A passing test suite is necessary evidence for the applicable checks, but does not establish that the whole application is ready for use.

| Record | Responsibility |
| --- | --- |
| [Design & Direction](DESIGN_AND_DIRECTION.md) | Intended product, engineering obligations, approved architectural decisions, and open proposals. |
| [Implementation Assessment](IMPLEMENTATION_ASSESSMENT.md) | Observed implementation, evidence, limitations and findings at identified revisions. |
| [Development Roadmap](DEVELOPMENT_ROADMAP.md) | Active ticket tracker, dependencies, candidate work, and completion evidence. |
| This document | The procedure used to authorize, implement, review and integrate changes to Beard-Harness. |

These documents are human-facing governance records in `development/`. In the inspected implementation, top-level Markdown in a target project's `docs/` directory is automatically collected for compiler and Studio context. The dedicated governance directory avoids that specific ingestion path. These records do not replace `ARCHITECTURE.md`, `BASE_ARCHITECTURE.md`, `BASE_VISION.md`, `HARNESS_ARCHITECTURE.md`, `CUSTOM_ARCHITECTURE.md`, or the runtime ticket manifest. They are not automatically instructions or acceptance criteria for unrelated projects. Explicit retrieval and other context paths still require proper scope and authority.

Development priorities come from the assessment and roadmap, with project-owner approval of consequential scope and design decisions. Historical proposals, a generated plan, and an AI model's suggested improvements do not independently authorize implementation.

## 2. Roles and review

The project owner determines product intent, scope, and consequential choices; an implementation agent performs bounded, authorized local development; a reviewing assistant assists in interpreting evidence, evaluating design choices and reviewing results. These are responsibility boundaries. They do not require multiple models, paid services or dedicated orchestration infrastructure.

The current workflow uses one fresh Cline task per ticket with a local model. Adapt the detail of plans and review explanations to the owner's needs. Preserve useful explanations in separate learning records without publishing private conversations or personal notes.

## 3. Ticket lifecycle

### A. Establish the scope

Start from the roadmap and current repository state. Confirm the ticket identifier, starting revision, working tree, dependencies, related design obligations, and relevant assessment evidence. Recheck historical source findings when they could have changed. Keep work atomic when practical.

Ask Cline to plan before editing. The usual prompt format is:

```text
STOP. Plan only; change nothing until I approve.

Ticket: <ID and objective>
Read: <specific source, tests and documentation>
May change: <explicit permitted scope>
Out of scope: <boundaries and prohibited actions>

Done when:
1. <observable outcome>
2. <relevant failure, integrity and regression obligations>

Verify: <targeted checks, meaningful integration and full suite as applicable>
Rules: If a command or fix fails twice, stop and report.
Leave changes uncommitted. No push.

Reply with a concise plan, open questions and risks.
```

Cline currently works offline. The user or reviewer supplies any independently obtained evidence needed for the ticket, and its provenance is recorded.

### B. Adjudicate the plan

Trace actual behavior and identify the responsibility boundary where the issue occurs. Agree on the intended outcome and acceptance criteria, settle consequential questions, and approve the narrow implementation scope before Act mode. Respect the single responsibility principle and centralized shared rule authority. Use a direct adequate solution.

A plan may identify new defects or needed scope. Record unrelated work separately. Obtain approval for necessary scope changes before making them. Mere existence of a historical ticket or a newly approved design principle is insufficient authorization.

### C. Implement and verify

Use defect-sensitive regression evidence where practical: establish that the intended assertion fails on the defective implementation, then passes after correction. Demonstrate valid fixtures and distinguish setup or collection errors from the intended failure.

- Exercise real responsibility handoffs and observable downstream effects where the ticket requires them. Use test doubles only within their evidential limits.
- Use contrasting inputs, negative cases, and cross-field invariants when a default or incidental result could otherwise pass.
- Preserve existing meaningful assertions, regression coverage, and accepted behavior. Explain each change to expectations, mocks, fixtures, test selection, skipped or removed assertions, and verification gates. Legitimate acceptance changes require applicable authority.
- Preserve relevant evidence and record the actual command, exit result, test counts, tested revision or working state, and any limitation. Report failures and incomplete checks explicitly.
- Run the full local regression suite when required by the ticket, and retain the prior passing baseline for comparison.

Leave changes uncommitted. The report should state files changed, the complete diff including new files, red-first and green evidence, counts and exit results, assertion changes, unexpected behavior and blockers.

### D. Review and record

Review both the implementation and the verification evidence. The owner and reviewer check the actual diff and test outcomes, not solely the implementation agent's report. Address identified issues within the approved scope and reverify affected behavior. Investigate potential regressions or false-positive tests before acceptance.

The owner commits the reviewed changes using a message containing the ticket identifier. Retain the resulting commit hash and report verification evidence against it. Push only when authorized. Confirm required remote CI outcomes without treating locally reported or remote success as independently observed when it was not. If a required milestone fails, retain the actual incomplete state.

The roadmap records ticket completion after its agreed gates and owner acceptance. Update the relevant assessment findings with evidence and limitations. Do not rewrite history solely to retroactively insert identifiers. AR-001 and AR-002 were assigned identifiers after their original commits; the roadmap records the mapping.

## 4. Sprint review and integration

Use bounded remediation sprints following the architecture review. Review findings with the owner; assess recommendations and give the owner a further opportunity to adjudicate them before runtime verification of significant findings. Proceed incrementally and preserve recoverable checkpoints. Revisit design decisions when evidence warrants changes rather than repeatedly pausing development for broad speculative redesign.

At sprint exit:

- Reconcile completed and remaining objectives, verified behavior, and current requirements.
- Review the cumulative diff from the freshly fetched target branch to the review branch, including earlier prerequisite commits that will enter the proposed integration.
- Confirm the required CI matrix and inspect any changed assertions or gaps in behavioral evidence.
- Update assessment and roadmap records. The PR description records ticket-to-commit associations, supporting evidence, known limitations, and pending work.
- The owner approves the pull request and merge when ready. Do not force-push merely for message naming consistency.

Current Sprint 1 work is on `review/architecture-baseline`. The historical Linux CI baseline is 2,327 passing tests, and the reported AR-003 checkpoint is 2,393 passing tests. Those counts describe specific revisions. They are not permanent acceptance quotas or proof of the intended product. The current tracker identifies the next ticket.

## 5. Publishing governance changes

Keep public governance records under `development/`. Retain the version and provenance in each document, preserve earlier evidence, and keep the README links current. Review publication for private context, personal notes, credentials, machine-local paths, inaccessible private links and unnecessary sensitive detail. Keep private engineering learning records outside the public repository.

A documentation-only commit is a separate, reviewable change. Check the staged diff and file list, confirm no unintended runtime or operational instruction changes, and run the applicable verification before claiming success. If documentation becomes an operational input, assess its effect on model context and user intent. Public documentation must describe known limitations faithfully, including the lack of dependable product-level proof and incomplete containment.
