Good plan overall—before switching to Act mode, incorporate these adjustments into `ARCHITECTURE.md` and `tasks.json`:

1. Use `.venv/bin/python -m pytest` (with zero skips) for all `verify_cmd`s in `beard-harness` and target projects, while keeping `beard-harness` runtime code 100% Python stdlib with zero third-party dependencies.
2. Add four production harness reliability primitives using Python stdlib (`ast`, `hashlib`, `subprocess`):
   - **AST Repo-Map Context (`repo_map.py` or helper):** Extract top-level classes, functions, and type signatures across the repo via `ast` so tickets see exact cross-file contracts in minimal tokens.
   - **Fast `ast.parse()` Syntax Pre-Gate:** Validate syntax on every extracted `<file>` block before running `pytest` so truncated or invalid syntax fails in <1ms without burning a full test cycle.
   - **Full-Suite Regression Gate Before Commit:** Run the full `pytest` suite after `verify_cmd` passes so a new ticket never breaks previously landed tickets.
   - **Failure Fingerprinting (`sha256` of `FAILED` lines):** If two consecutive attempts produce the identical failure fingerprint, immediately break out to temperature escalation / Best-of-Attempts Boilerplate Synthesis instead of repeating a stuck loop.
3. Add **Automatic Stuck-Ticket Re-Scoping** inside `requeue_blocked_with_hints()`:
   - When a ticket remains blocked after Pass 1 with partial progress (`passed_count > 0`) or high complexity, allow `planner_and_triage` (Qwen4) to either inject a 4-bullet `[Root-Cause Hint]` OR split the blocked ticket into 2 smaller, dependency-ordered sub-tickets (e.g., `T7a` -> `T7b`) sharing `scope_files` and starting from the synthesized Best-of-Attempts boilerplate on disk so the implementer solves half the assertions at a time.

Update `ARCHITECTURE.md` and `tasks.json` with these additions, then switch to Act mode and write `ARCHITECTURE.md`, `tasks.json`, and the `tests/test_*.py` suites first (Two-Step TDD) before implementing `T1`–`T7`.
