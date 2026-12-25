# BASE_VISION.md — the project vision baseline

This committed file is the human-readable baseline for every project's
private VISION.md. Your project's own VISION.md is created from this
guide, stays git-ignored, and is never shipped with the code. (This
baseline is committed on purpose; the vision document itself is
personal.)

## What VISION.md is

VISION.md is the project's north star: the "why" and the definition of
done, kept beside ARCHITECTURE.md (the "how"). The harness reads it
before every build, checks scope proposals against it, and recommends
shipping v1.0 when every ship criterion is checked off.

## How your project gets a VISION.md

- **New project:** the Systems Architect asks you about all four
  sections in plain language and drafts the document with you.
- **Imported project:** the harness seeds a first draft from the
  README / repo map, then asks you to confirm or refine it before
  building.
- **Any time:** you can view and edit it in Studio's Project Vision
  drawer.

## The four sections, in plain language

### Core Purpose

One or two sentences a stranger would understand: who you are and what
this software does for them. Example: "A booking book for local
barbers."

### Target Users & Scale Tier

Who will use it, roughly how many at once, and any comfort or
accessibility needs the software should honor — eye-friendly visuals,
custom workflows, your own pace. Also record the scale tier (Tier 1
local / Tier 2 team / Tier 3 high-scale; see BASE_ARCHITECTURE.md
section 9).

### In-Scope MVP / v1.0 Ship Criteria

Three to five concrete, checkable outcomes in your own words — lines
like "- [ ] I can create an account and save a note". When every box
is checked, the harness recommends shipping v1.0 instead of expanding
forever.

### Explicit Non-Goals (Scope Boundaries)

Two to four promises about what the project will deliberately NOT do,
phrased as user-visible promises ("no mobile app in v1"). The
scope-creep guard enforces these: a proposal that collides with one
draws a plain-English warning plus a leaner alternative, and only an
explicit override builds it anyway.

## Format contract (deterministic)

Every VISION.md must match this contract exactly, so any model's
output is parser-valid every time. The block below is the machine
contract itself — kept verbatim in sync with
`architect_compiler.VISION_FORMAT_GUIDE` by
`tests/test_vision_baseline.py`:

```text
VISION.md format contract:
- Start with the title line '# Project Vision'.
- Exactly these four level-2 headings, verbatim, in order:
  1. ## Core Purpose
  2. ## Target Users & Scale Tier
  3. ## In-Scope MVP / v1.0 Ship Criteria
  4. ## Explicit Non-Goals (Scope Boundaries)
- Ship criteria: 3-5 concrete '- [ ] ...' checkbox lines.
- Non-goals: 2-4 '- ...' bullet lines.
- Everything else is plain prose; never emit prompt tags.
```

## Worked example (a complete, parser-valid VISION.md)

```markdown
# Project Vision

## Core Purpose
The Community Garden Planner helps neighbors share a garden plot,
track what is planted where, and agree on watering days — so food
grows without group chats falling apart.

## Target Users & Scale Tier
Neighbors, garden volunteers, and community organizers; roughly 20–200
users per garden. Tier 1 — local/community scale: one shared instance
per neighborhood, no distributed infrastructure.

## In-Scope MVP / v1.0 Ship Criteria
- [ ] I can claim a plot and see it on the shared map
- [ ] I can add what I planted and when to harvest it
- [ ] I can see who is watering this week and sign up for a shift

## Explicit Non-Goals (Scope Boundaries)
- No payments or membership fees in v1
- No mobile app in v1 — the web layout works on phones
- No social feed or group chat
```

## Direction (not yet scope)

The harness is heading toward multilingual and voice-input
accessibility: describing software should work in your own language,
and eventually by voice, so anyone can create software without
typing. This is recorded here as direction, not as a v1.0 ship
criterion.