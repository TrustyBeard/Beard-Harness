#!/usr/bin/env python3
import datetime
import json
import os
import re
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

from server_ctl import ensure_server, note_ticket_completed, stop_active_server

HOST = "127.0.0.1"
GLIMMER_URL = f"http://{HOST}:8081/v1/chat/completions"
QWEN_URL = f"http://{HOST}:8080/v1/chat/completions"
GLIMMER_MODEL = "Muse-Glimmer-1.5-30B-STQ-2.50bpw-Attn3.00"
QWEN_MODEL = "Qwen4-35B-A3B"

CUTOFF_HOUR = 14
CUTOFF_MINUTE = 30
TEMPERATURES = (0.7, 0.95, 1.15)
TRIES_PER_TEMP = 3
EXPANSION_ROUNDS_MAX = 4
MAX_TICKET_PASSES = 3
CMD_TIMEOUT_SEC = 180
GPU_TEMP_SOFT_LIMIT_C = 78
GPU_TEMP_HARD_LIMIT_C = 86

FILE_BLOCK_RE = re.compile(r'<file\s+path="([^"]+)">\n?(.*?)\n?</file>', re.DOTALL)

def atomic_write(path: Path, content: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)

def get_gpu_temp() -> int | None:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
        return int(out.splitlines()[0])
    except Exception:
        return None

def thermal_guard() -> None:
    temp = get_gpu_temp()
    if temp is None:
        return
    if temp >= GPU_TEMP_HARD_LIMIT_C:
        print(f"[thermal] GPU at {temp}C (>= {GPU_TEMP_HARD_LIMIT_C}C hard limit); cooling for 45s...")
        time.sleep(45)
    elif temp >= GPU_TEMP_SOFT_LIMIT_C:
        print(f"[thermal] GPU at {temp}C (>= {GPU_TEMP_SOFT_LIMIT_C}C); brief 15s cooldown...")
        time.sleep(15)

def run_cmd(
    cmd: list[str] | str,
    cwd: Path,
    shell: bool = False,
    timeout: int = CMD_TIMEOUT_SEC,
    env: dict[str, str] | None = None,
) -> tuple[int, str]:
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        shell=shell,
        text=True,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, (stdout + "\n" + stderr).strip()
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        proc.communicate()
        return 124, f"Command timed out after {timeout}s and process group was killed."

def chat_completion(url: str, model: str, messages: list[dict], temperature: float = 1.0) -> str:
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.95,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": "Bearer local"},
    )
    with urllib.request.urlopen(req, timeout=1800) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]

def past_cutoff() -> bool:
    now = datetime.datetime.now()
    return (now.hour, now.minute) >= (CUTOFF_HOUR, CUTOFF_MINUTE)

def setup_worktree(repo_root: Path) -> tuple[Path, str]:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    tag = f"pre-overnight-{stamp}"
    branch = f"agent/overnight-{stamp}"
    wt_dir = repo_root.parent / f"{repo_root.name}-overnight-{stamp}"
    run_cmd(["git", "tag", tag], cwd=repo_root)
    rc, out = run_cmd(["git", "worktree", "add", str(wt_dir), "-b", branch], cwd=repo_root)
    if rc != 0:
        raise RuntimeError(f"Failed to create worktree: {out}")
    return wt_dir, branch

def extract_doc_paths(spec_refs: list[str]) -> list[str]:
    seen = []
    for ref in spec_refs:
        fname = ref.split()[0].strip()
        if fname not in seen:
            seen.append(fname)
    for default_doc in ("ARCHITECTURE.md", "docs/API_SPECS.md"):
        if default_doc not in seen:
            seen.append(default_doc)
    return seen

def build_ticket_prompt(wt_dir: Path, ticket: dict, prior_summary: str = "") -> list[dict]:
    system_prompt = (
        "You are an autonomous software engineer executing a single scoped ticket.\n"
        "Output ONLY complete updated files wrapped in exact XML tags:\n"
        '<file path="relative/path.py">\n...full file contents...\n</file>\n'
        "Do not omit lines or use placeholders. Edit only the ticket's scope_files."
    )

    static_docs = []
    for doc_rel in extract_doc_paths(ticket.get("spec_refs", [])):
        p = wt_dir / doc_rel
        if p.exists():
            static_docs.append(f'<doc path="{doc_rel}">\n{p.read_text(encoding="utf-8")}\n</doc>')

    models_p = wt_dir / "voxsnip" / "models.py"
    if models_p.exists() and "voxsnip/models.py" not in ticket.get("scope_files", []):
        static_docs.append(f'<doc path="voxsnip/models.py">\n{models_p.read_text(encoding="utf-8")}\n</doc>')

    for test_rel in re.findall(r"(tests/[^\s]+\.py)", ticket.get("verify_cmd", "")):
        tp = wt_dir / test_rel
        if tp.exists():
            static_docs.append(f'<doc path="{test_rel}">\n{tp.read_text(encoding="utf-8")}\n</doc>')

    target_blobs = []
    for f_rel in ticket["scope_files"]:
        p = wt_dir / f_rel
        body = p.read_text(encoding="utf-8") if p.exists() else "# New file"
        target_blobs.append(f'<file path="{f_rel}">\n{body}\n</file>')

    user_parts = [
        "\n\n".join(static_docs),
        f"## Ticket {ticket['id']}: {ticket['title']}\n{ticket.get('notes', '')}",
        "## Target Files (Only Edit These)\n" + "\n\n".join(target_blobs),
    ]
    if prior_summary:
        user_parts.append(f"## Summary of Prior Temperature Round Failures (Avoid Repeating)\n{prior_summary}")

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(p for p in user_parts if p.strip())},
    ]

def apply_file_blocks(wt_dir: Path, response_text: str, allowed_files: set[str]) -> list[str]:
    # Strip any <think>...</think> reasoning block if present
    cleaned = re.sub(r"<think>.*?</think>", "", response_text, flags=re.DOTALL).strip()
    written = []
    for rel_path, content in FILE_BLOCK_RE.findall(cleaned):
        rel_clean = rel_path.strip()
        if rel_clean not in allowed_files:
            continue
        dest = (wt_dir / rel_clean).resolve()
        if not str(dest).startswith(str(wt_dir.resolve())):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(dest, content + ("\n" if not content.endswith("\n") else ""))
        written.append(rel_clean)

    # Fallback: if model used standard ```python fenced block on a single-file ticket
    if not written and len(allowed_files) == 1:
        fenced = re.findall(r"```(?:python)?\n(.*?)\n```", cleaned, flags=re.DOTALL)
        if fenced:
            rel_clean = next(iter(allowed_files))
            dest = (wt_dir / rel_clean).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dest, max(fenced, key=len) + "\n")
            written.append(rel_clean)
    return written

def verify_passed(rc: int, test_out: str) -> bool:
    if rc != 0:
        return False
    # Zero-skip rule (tasks.json done_rule) applies to the ticket's scoped test
    # run only — never to the full suite. A skipped scoped test means the
    # module's importorskip guard still fired, i.e. the ticket did not land.
    if re.search(r"\b[1-9]\d*\s+skipped\b", test_out):
        return False
    return True


def verify_env(wt_dir: Path) -> dict[str, str]:
    """Environment for running a ticket's verify_cmd inside the worktree.

    Callers must pass cwd=wt_dir so the relative `.venv/bin/python` in
    verify_cmd and PYTHONPATH="." resolve inside the worktree.

    - VIRTUAL_ENV/PATH point at the worktree's .venv (a symlink to the shared
      venv) so `.venv/bin/python` and any bare python/pytest land in the venv.
    - Never resolve() the venv python symlink: it chains to the system
      interpreter (/usr/bin/python3.x), which has no pytest — that is what
      broke every scoped verification in the 2026-12-23 overnight runs.
    - PYTHONPATH="." keeps `import voxsnip` on the worktree checkout, ahead
      of the shared venv's editable install (which maps to the main repo).
    """
    wt_venv = wt_dir / ".venv"
    env = dict(os.environ)
    env["VIRTUAL_ENV"] = str(wt_venv)
    env["PATH"] = f"{wt_venv / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    env["PYTHONPATH"] = "."
    return env


def run_scoped_verify(wt_dir: Path, ticket: dict) -> tuple[int, str]:
    """Run the ticket's verify_cmd verbatim inside the worktree's .venv."""
    return run_cmd(ticket["verify_cmd"], cwd=wt_dir, shell=True, env=verify_env(wt_dir))


def commit_scope(wt_dir: Path, ticket: dict) -> tuple[bool, str]:
    """Stage only the ticket's scope_files and commit them.

    Path-scoped staging on purpose: `git add -A` would also sweep in the
    worktree's untracked .venv/.ref_docs symlinks (the .gitignore directory
    patterns do not match symlinks) plus harness bookkeeping (tasks.json).
    """
    add_rc, add_out = run_cmd(["git", "add", "--", *ticket["scope_files"]], cwd=wt_dir)
    if add_rc != 0:
        return False, f"git add failed: {add_out}"
    staged_rc, _ = run_cmd(["git", "diff", "--cached", "--quiet"], cwd=wt_dir)
    if staged_rc == 0:
        return True, f"already committed on HEAD ({', '.join(ticket['scope_files'])})"
    commit_rc, commit_out = run_cmd(
        ["git", "commit", "-m", f"agent({ticket['id']}): {ticket['title']}"], cwd=wt_dir
    )
    if commit_rc != 0:
        return False, f"git commit failed: {commit_out}"
    return True, f"committed {', '.join(ticket['scope_files'])}"


def summarize_temp_failures(temp: float, failure_logs: list[str]) -> str:
    combined = "\n---\n".join(f"Try {i}: {err[-900:]}" for i, err in enumerate(failure_logs, 1))
    summary_prompt = (
        f"Concisely summarize the root causes of why these {len(failure_logs)} coding attempts failed "
        f"at temperature={temp} in 5-8 bullet points so a fresh attempt avoids every pitfall:\n\n{combined}"
    )
    try:
        return chat_completion(GLIMMER_URL, GLIMMER_MODEL, [{"role": "user", "content": summary_prompt}], temperature=0.3)
    except Exception:
        return combined[-1800:]

def execute_ticket(wt_dir: Path, ticket: dict) -> tuple[bool, str]:
    if all((wt_dir / f).exists() for f in ticket["scope_files"]):
        pre_rc, pre_out = run_scoped_verify(wt_dir, ticket)
        if verify_passed(pre_rc, pre_out):
            commit_scope(wt_dir, ticket)
            return True, "Already verified on branch (0 LLM tokens used)"
    ensure_server("glimmer_32k")
    allowed = set(ticket["scope_files"])
    rolling_summary = ""
    last_error = ""

    for temp in TEMPERATURES:
        if past_cutoff():
            return False, "Halted due to cutoff time during temperature escalation."

        run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir)
        run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ".ref_docs"], cwd=wt_dir)
        messages = build_ticket_prompt(wt_dir, ticket, prior_summary=rolling_summary)
        temp_failures: list[str] = []

        for attempt in range(1, TRIES_PER_TEMP + 1):
            thermal_guard()
            reply = chat_completion(GLIMMER_URL, GLIMMER_MODEL, messages, temperature=temp)
            written = apply_file_blocks(wt_dir, reply, allowed)
            if not written:
                err = "Model produced no valid <file path=...> blocks for scope_files."
                temp_failures.append(err)
                last_error = err
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user", "content": f"Error: {err} Output complete files in <file> tags."})
                continue

            rc, test_out = run_scoped_verify(wt_dir, ticket)
            if verify_passed(rc, test_out):
                committed, commit_detail = commit_scope(wt_dir, ticket)
                if committed:
                    note_ticket_completed()
                    return True, f"Passed on temp={temp}, try {attempt}/{TRIES_PER_TEMP} ({commit_detail})"
                # Infra failure, not a model failure: surface it and retry.
                test_out = f"VERIFY PASSED BUT COMMIT FAILED:\n{commit_detail}"
                rc = 1

            if rc == 0 and re.search(r"\b[1-9]\d*\s+skipped\b", test_out):
                test_out = f"ZERO-SKIP VIOLATION (tests skipped instead of running):\n{test_out}"

            err_tail = "\n".join(test_out.splitlines()[-6:])
            print(f"  [fail] temp={temp}, try {attempt}/{TRIES_PER_TEMP}:\n{err_tail}")
            temp_failures.append(test_out)
            last_error = test_out
            if attempt < TRIES_PER_TEMP:
                messages.append({"role": "assistant", "content": reply})
                messages.append({
                    "role": "user",
                    "content": f"Verification `{ticket['verify_cmd']}` failed (try {attempt}/{TRIES_PER_TEMP} at temp={temp}):\n```\n{test_out[-2500:]}\n```\nFix all errors and output complete <file> blocks.",
                })

        # Summarize failures at this temperature before clearing context for the next temperature
        if temp != TEMPERATURES[-1]:
            print(f"  [escalate] temp={temp} exhausted {TRIES_PER_TEMP} tries; summarizing & clearing context...")
            step_summary = summarize_temp_failures(temp, temp_failures)
            rolling_summary = (rolling_summary + f"\n### Failures at temp={temp}\n" + step_summary).strip()[-3500:]

    run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir)
    run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ".ref_docs"], cwd=wt_dir)
    note_ticket_completed()
    return False, last_error[-3000:]

def maybe_expand_scope(wt_dir: Path, manifest_data: dict, round_num: int) -> list[dict]:
    if round_num >= EXPANSION_ROUNDS_MAX or past_cutoff():
        return []
    tickets = manifest_data["tickets"]
    if any(t["status"] != "done" for t in tickets):
        return []

    ensure_server("qwen4")
    arch_text = (wt_dir / "ARCHITECTURE.md").read_text(encoding="utf-8")
    specs_text = (wt_dir / "docs" / "API_SPECS.md").read_text(encoding="utf-8")
    completed_titles = "\n".join(f"- {t['id']}: {t['title']}" for t in tickets)
    next_idx = len(tickets) + 1

    prompt = (
        f"Expansion Round {round_num + 1}/{EXPANSION_ROUNDS_MAX}: All {len(tickets)} existing tickets passed!\n"
        f"Completed tickets so far:\n{completed_titles}\n\n"
        f"Perform TWO-STEP TDD expansion starting at ticket ID 'T{next_idx}':\n"
        "1. Propose 2 tightly scoped, high-value v1.1 tickets (e.g., zero-dependency local web UI in `voxsnip/web_ui.py` using stdlib `http.server` to preview/rename/re-slice `highlights.json`, "
        "EDL/Premiere XML marker exporter in `voxsnip/exporters.py`, or comprehensive `README.md` + CLI helper).\n"
        "2. Write the COMPLETE pytest test files (`tests/test_*.py`) for those 2 tickets wrapped in `<file path=\"tests/test_....py\">...</file>` tags!\n"
        "3. Also output the ticket manifest JSON inside `<tickets_json>...</tickets_json>` tags as a JSON list of dicts with keys: "
        "id, title, status ('pending'), depends_on, scope_files (ONLY implementation files, NOT the test files!), spec_refs, verify_cmd (`.venv/bin/python -m pytest tests/test_....py -q`), notes.\n"
        "Strict Rules:\n"
        "- Respect ARCHITECTURE.md non-goals (zero cloud, zero external JS frameworks).\n"
        "- NEVER use `time.sleep(` in any test file (use threading.Barrier/Event if testing concurrency).\n"
        "- Every test file MUST import the target module cleanly so pytest fails until Glimmer implements `scope_files`.\n\n"
        f"ARCHITECTURE.md:\n{arch_text[:9000]}\n\nAPI_SPECS.md:\n{specs_text[:9000]}"
    )

    try:
        raw = chat_completion(QWEN_URL, QWEN_MODEL, [{"role": "user", "content": prompt}], temperature=0.35)
        cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        t_match = re.search(r"<tickets_json>\s*(\[.*?\])\s*</tickets_json>", cleaned, re.DOTALL)
        if not t_match:
            t_match = re.search(r"(\[\s*\{.*?\}\s*\])", cleaned, re.DOTALL)
        new_tickets = json.loads(t_match.group(1)) if t_match else []
        if not new_tickets:
            return []

        test_files = []
        for rel_path, content in FILE_BLOCK_RE.findall(cleaned):
            rel_clean = rel_path.strip()
            if rel_clean.startswith("tests/") and rel_clean.endswith(".py"):
                dest = (wt_dir / rel_clean).resolve()
                if str(dest).startswith(str(wt_dir.resolve())):
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(dest, content + ("\n" if not content.endswith("\n") else ""))
                    test_files.append(rel_clean)

        if not test_files:
            print("[expand] Qwen4 emitted tickets without valid tests/test_*.py blocks; skipping round.")
            return []

        col_rc, col_out = run_cmd(".venv/bin/python -m pytest --collect-only -q", cwd=wt_dir, shell=True, env=verify_env(wt_dir))
        if col_rc != 0:
            print(f"[expand] Qwen4 test collection failed; reverting tests:\n{col_out[-800:]}")
            run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ".ref_docs"], cwd=wt_dir)
            return []

        run_cmd(["git", "add", "--", *test_files], cwd=wt_dir)
        run_cmd(["git", "commit", "-m", f"test(expand-{round_num + 1}): add TDD suites {', '.join(test_files)}"], cwd=wt_dir)

        for t in new_tickets:
            t["status"] = "pending"
            t["auto_expanded_round"] = round_num + 1
            t["scope_files"] = [f for f in t.get("scope_files", []) if not f.startswith("tests/")]
        return new_tickets
    except Exception as exc:
        print(f"[expand] Qwen4 two-step TDD expansion skipped: {exc}")
        return []


def requeue_blocked_with_hints(wt_dir: Path, manifest_data: dict, pass_num: int) -> bool:
    if pass_num >= MAX_TICKET_PASSES or past_cutoff():
        return False
    tickets = manifest_data["tickets"]
    blocked = [t for t in tickets if t.get("status") == "blocked"]
    if not blocked:
        return False

    ensure_server("qwen4")
    print(f"=== Pass {pass_num} finished with {len(blocked)} blocked ticket(s); asking Qwen4 for root-cause hints before Pass {pass_num + 1}... ===")
    for t in blocked:
        hint_prompt = (
            f"Ticket {t['id']} ({t['title']}) failed Pass {pass_num} with error:\n"
            f"```\n{t.get('result', '')[-2200:]}\n```\n"
            "Give a concise 4-bullet root-cause diagnosis and exact fix checklist so the next coding pass succeeds immediately."
        )
        try:
            hint = chat_completion(QWEN_URL, QWEN_MODEL, [{"role": "user", "content": hint_prompt}], temperature=0.3)
            hint_clean = re.sub(r"<think>.*?</think>", "", hint, flags=re.DOTALL).strip()
            t["notes"] = (t.get("notes", "") + f"\n\n[Qwen4 Pass {pass_num} Hint]:\n{hint_clean}").strip()
        except Exception:
            pass
        t["status"] = "pending"

    for t in tickets:
        if t.get("status") == "skipped_dep":
            t["status"] = "pending"
    return True

def run_morning_triage(wt_dir: Path, manifest_data: dict, branch: str) -> None:
    tickets = manifest_data["tickets"]
    blocked = [t for t in tickets if t["status"] == "blocked"]
    passed = [t for t in tickets if t["status"] == "done"]
    skipped = [t for t in tickets if t["status"] == "skipped_dep"]
    report = [
        f"# Morning Overnight Report ({datetime.date.today()})",
        f"- **Worktree:** `{wt_dir}` (branch `{branch}`)",
        f"- **Completed:** {len(passed)} | **Blocked:** {len(blocked)} | **Skipped (Unmet Dep):** {len(skipped)}\n",
    ]

    if not blocked:
        report.append("All runnable queued tickets passed verification cleanly.")
        atomic_write(wt_dir / "MORNING_REPORT.md", "\n".join(report))
        stop_active_server()
        return

    ensure_server("qwen4")
    arch_text = (wt_dir / "ARCHITECTURE.md").read_text(encoding="utf-8") if (wt_dir / "ARCHITECTURE.md").exists() else ""
    triage_prompt = (
        "Classify each blocked overnight ticket as 'local' (missing API doc, bad test, or ticket too large) "
        "or 'systemic' (cross-module conflict, race condition, or ARCHITECTURE.md flaw). "
        "Return strict JSON list: [{\"id\": \"...\", \"severity\": \"local|systemic\", \"diagnosis\": \"...\", \"proposed_fix\": \"...\"}].\n\n"
        f"ARCHITECTURE.md:\n{arch_text[:12000]}\n\n"
        f"Blocked Tickets:\n{json.dumps(blocked, indent=2)}"
    )

    try:
        raw = chat_completion(QWEN_URL, QWEN_MODEL, [{"role": "user", "content": triage_prompt}], temperature=0.3)
        json_match = re.search(r"\[.*\]", raw, re.DOTALL)
        verdicts = json.loads(json_match.group(0)) if json_match else []
    except Exception as exc:
        verdicts = [{"id": t["id"], "severity": "local", "diagnosis": f"Triage call failed: {exc}", "proposed_fix": "Inspect error log manually."} for t in blocked]

    systemic = [v for v in verdicts if v.get("severity") == "systemic"]
    local = [v for v in verdicts if v.get("severity") != "systemic"]

    report.append(f"## Qwen4 Triage: {len(local)} Local | {len(systemic)} Systemic\n")
    for item in local:
        report.append(f"### [LOCAL] {item.get('id')}\n- **Diagnosis:** {item.get('diagnosis')}\n- **Suggested Fix:** {item.get('proposed_fix')}\n")

    if systemic:
        ensure_server("glimmer_128k")
        report.append("## Systemic Escalations (High-Context Muse Glimmer 1.5 Audit)\n")
        for item in systemic:
            report.append(f"- **{item.get('id')}:** {item.get('diagnosis')}")
        run_cmd(["python3", "pack_repo.py", "--stage", "1", "--out", "triage_bundle.xml"], cwd=wt_dir)
        bundle = (wt_dir / "triage_bundle.xml").read_text(encoding="utf-8")
        audit_prompt = (
            "Perform a read-only architectural root-cause audit for these systemic blockers. "
            "Identify cross-module conflicts, race conditions, or invariant violations and propose concrete ARCHITECTURE.md updates.\n\n"
            f"Systemic Blockers:\n{json.dumps(systemic, indent=2)}\n\nRepository:\n{bundle}"
        )
        try:
            audit = chat_completion(GLIMMER_URL, GLIMMER_MODEL, [{"role": "user", "content": audit_prompt}], temperature=0.7)
            report.append("\n" + audit + "\n")
        except Exception as exc:
            report.append(f"\n*High-context Glimmer audit skipped/failed: {exc}*\n")

    report.append(f"\n## Ready to Merge?\n```bash\ncd {wt_dir.parent / 'voxsnip'} && git merge --squash {branch}\n```\n")
    stop_active_server()
    atomic_write(wt_dir / "MORNING_REPORT.md", "\n".join(report))

def main():
    repo_root = Path.cwd()
    tasks_path = repo_root / "tasks.json"
    if not tasks_path.exists():
        raise FileNotFoundError("tasks.json not found in repository root.")

    wt_dir, branch = setup_worktree(repo_root)
    for shared_dir in (".venv", ".ref_docs"):
        src = repo_root / shared_dir
        dst = wt_dir / shared_dir
        if src.exists() and not dst.exists():
            dst.symlink_to(src)

    wt_tasks_path = wt_dir / "tasks.json"
    manifest_data = json.loads(tasks_path.read_text(encoding="utf-8"))
    tickets = manifest_data["tickets"]
    expansion_round = 0
    pass_num = 1

    try:
        while not past_cutoff():
            pending = [t for t in tickets if t.get("status") == "pending"]
            if not pending:
                if requeue_blocked_with_hints(wt_dir, manifest_data, pass_num):
                    pass_num += 1
                    atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                    continue
                added = maybe_expand_scope(wt_dir, manifest_data, expansion_round)
                if not added:
                    break
                expansion_round += 1
                tickets.extend(added)
                atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                print(f"=== Qwen4 Auto-Expanded {len(added)} New Tickets (Round {expansion_round}) ===")
                continue

            for ticket in pending:
                if past_cutoff():
                    print(f"Reached {CUTOFF_HOUR:02d}:{CUTOFF_MINUTE:02d} cutoff; halting ticket execution.")
                    break

                done_ids = {t["id"] for t in tickets if t.get("status") == "done"}
                unmet = [dep for dep in ticket.get("depends_on", []) if dep not in done_ids]
                if unmet:
                    ticket["status"] = "skipped_dep"
                    ticket["result"] = f"Skipped due to unmet dependencies: {unmet}"
                    atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                    print(f"=== Skipping {ticket['id']} (unmet deps: {unmet}) ===")
                    continue

                print(f"=== Running {ticket['id']}: {ticket['title']} ===")
                ok, detail = execute_ticket(wt_dir, ticket)
                ticket["status"] = "done" if ok else "blocked"
                ticket["result"] = detail
                atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                print(f" -> {ticket['status'].upper()}: {detail}")

        run_morning_triage(wt_dir, manifest_data, branch)
        print(f"Morning report ready at: {wt_dir / 'MORNING_REPORT.md'}")
    finally:
        stop_active_server()

if __name__ == "__main__":
    main()
