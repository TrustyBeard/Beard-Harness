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
