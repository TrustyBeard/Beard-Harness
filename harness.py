#!/usr/bin/env python3
"""harness.py - core isolated-worktree execution engine (tickets T5-T7).

Config-driven: every machine fact comes from harness_config.json via config.py
(ARCHITECTURE.md §6.2 - no hardcoded user paths/models). Frozen contract
(tasks.json T5): execute_ticket(cfg, wt_dir, ticket) -> (ok, detail, attempts)
with AttemptRecord dicts per §3.1. BoA escalation/synthesis/re-scoping
(§3.2-§3.3, T6) and the four stdlib primitives' wiring (§3.5, T7) are
implemented here. The 4-stage expansion loop (§4, T8) and generalized morning
triage (§3.3, T9) are clearly-marked single-point hooks for their tickets.
"""
import datetime
import json
import os
import re
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

import boa
import config
import repo_map
from server_ctl import ensure_server, note_ticket_completed, stop_active_server

FILE_BLOCK_RE = re.compile(r'<file\s+path="([^"]+)">\n?(.*?)\n?</file>', re.DOTALL)
ATTEMPTS_DIR = ".harness_attempts"
_sleep = time.sleep  # test seam for thermal cooldowns


def atomic_write(path, content):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _normalize_lesson(text, max_chars=160):
    """Collapse to one line (<=max_chars), stripping bullets/markdown headers."""
    if not isinstance(text, str):
        return ""
    line = " ".join(text.split())  # collapses newlines + whitespace
    line = re.sub(r"^(?:[-*•]\s*|\d+\.\s*|[-#]+\s*)", "", line).strip()
    return line[:max_chars].strip()


def append_lesson(wt_dir, ticket_id, lesson_text, max_lines=80):
    """Append one deduped, capped LESSONS.md line atomically; return bool."""
    lesson = _normalize_lesson(lesson_text)
    if not lesson:
        return False
    entry = f"- [{ticket_id}] {lesson}"
    path = Path(wt_dir) / "LESSONS.md"
    existing = []
    if path.exists():
        try:
            existing = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError:
            existing = []
    if entry in existing:
        return False
    existing.append(entry)
    if max_lines and len(existing) > max_lines:
        existing = existing[-max_lines:]
    atomic_write(path, "\n".join(existing) + "\n")
    return True


def _extract_lesson(cfg, wt_dir, ticket, attempts):
    """Planner extraction of one <=160-char lesson after multi-attempt failure."""
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
        tail = boa.clip((attempts[-1].get("output", "") if attempts else ""), 0,
                        cfg.get("clipping", {}).get("result_tail", 2000))
        prompt = (f"Ticket {ticket.get('id')} ({ticket.get('title', '')}) failed after "
                  f"{len(attempts)} attempts. Failure tail:\n```\n{tail}\n```\n"
                  "Reply with exactly one LESSONS.md lesson: a single line, at most "
                  "160 characters, stating a durable rule for future attempts. "
                  "No bullets, no explanation.")
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        lesson = _normalize_lesson(re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL))
        return append_lesson(wt_dir, ticket.get("id", ""), lesson) if lesson else False
    except Exception:
        return False


def read_runtime_overlay(root):
    """Re-read .harness_runtime.json at every checkpoint (§10.1); never cached."""
    return config.load_runtime_overlay(Path(root) / config.RUNTIME_FILE)


def apply_runtime_overlay(cfg, root):
    return config.apply_runtime_overlay(cfg, read_runtime_overlay(root))


def runtime_stop_requested(cfg_or_root=None):
    if isinstance(cfg_or_root, dict):
        return bool(cfg_or_root.get("stop_requested"))
    if cfg_or_root is not None:
        return bool(read_runtime_overlay(cfg_or_root).get("stop_requested"))
    return False


def write_current(root, ticket_id, status):
    """Write only 'current' to the overlay, preserving dashboard-owned keys."""
    return config.write_runtime_overlay(
        Path(root) / config.RUNTIME_FILE,
        {"current": {"ticket_id": ticket_id, "status": status}})


def get_gpu_temp(cfg):
    try:
        out = subprocess.check_output(
            cfg["thermal"]["poll_command"], text=True, timeout=5,
        ).strip()
        return int(out.splitlines()[0])
    except Exception:
        return None


def thermal_guard(cfg):
    """§6.7: run before every LLM call; config soft/hard limits + cooldowns."""
    thermal = cfg.get("thermal", {})
    if not thermal.get("enabled", False):
        return
    temp = get_gpu_temp(cfg)
    if temp is None:
        return
    if temp >= thermal["hard_limit_c"]:
        print(f"[thermal] GPU at {temp}C (>={thermal['hard_limit_c']}C hard limit); "
              f"cooling for {thermal['hard_cooldown_sec']}s...")
        _sleep(thermal["hard_cooldown_sec"])
    elif temp >= thermal["soft_limit_c"]:
        print(f"[thermal] GPU at {temp}C (>={thermal['soft_limit_c']}C); "
              f"brief {thermal['soft_cooldown_sec']}s cooldown...")
        _sleep(thermal["soft_cooldown_sec"])


def run_cmd(cmd, cwd, shell=False, timeout=180, env=None):
    proc = subprocess.Popen(
        cmd, cwd=cwd, shell=shell, text=True, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, (stdout + "\n" + stderr).strip()
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        proc.communicate()
        return 124, f"Command timed out after {timeout}s and process group was killed."


def chat_completion(url, model, messages, temperature=1.0, timeout=1800):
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
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def parse_cutoff(cutoff_str):
    hour, minute = cutoff_str.split(":")
    return int(hour), int(minute)


def past_cutoff(cfg):
    cutoff = cfg.get("schedule", {}).get("cutoff") if isinstance(cfg, dict) else None
    if not cutoff:
        return False  # §11.2: null/empty cutoff = "No Cutoff (Run Until Complete)"
    now = datetime.datetime.now()
    return (now.hour, now.minute) >= parse_cutoff(cutoff)


def setup_worktree(repo_root):
    repo_root = Path(repo_root)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    tag = f"pre-overnight-{stamp}"
    branch = f"agent/overnight-{stamp}"
    wt_dir = repo_root.parent / f"{repo_root.name}-overnight-{stamp}"
    run_cmd(["git", "tag", tag], cwd=repo_root)
    rc, out = run_cmd(["git", "worktree", "add", str(wt_dir), "-b", branch], cwd=repo_root)
    if rc != 0:
        raise RuntimeError(f"Failed to create worktree: {out}")
    return wt_dir, branch


def verify_env(wt_dir):
    """Environment for running a ticket's verify_cmd inside the worktree.

    Callers must pass cwd=wt_dir so the relative `.venv/bin/python` in
    verify_cmd and PYTHONPATH="." resolve inside the worktree. Never
    resolve() the venv python symlink: it chains to the system interpreter
    (which has no pytest) - that broke every scoped verification in the
    seed's overnight runs.
    """
    wt_venv = Path(wt_dir) / ".venv"
    env = dict(os.environ)
    env["VIRTUAL_ENV"] = str(wt_venv)
    env["PATH"] = f"{wt_venv / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    env["PYTHONPATH"] = "."
    return env


def run_scoped_verify(wt_dir, ticket, timeout=180):
    """Run the ticket's verify_cmd verbatim inside the worktree's .venv."""
    return run_cmd(ticket["verify_cmd"], cwd=wt_dir, shell=True,
                   env=verify_env(wt_dir), timeout=timeout)


def commit_scope(wt_dir, ticket, message=None, timeout=180):
    """Stage only the ticket's scope_files and commit them (path-scoped)."""
    add_rc, add_out = run_cmd(["git", "add", "--", *ticket["scope_files"]], cwd=wt_dir, timeout=timeout)
    if add_rc != 0:
        return False, f"git add failed: {add_out}"
    staged_rc, _ = run_cmd(["git", "diff", "--cached", "--quiet"], cwd=wt_dir, timeout=timeout)
    if staged_rc == 0:
        return True, f"already committed on HEAD ({', '.join(ticket['scope_files'])})"
    msg = message or f"agent({ticket['id']}): {ticket['title']}"
    commit_rc, commit_out = run_cmd(["git", "commit", "-m", msg], cwd=wt_dir, timeout=timeout)
    if commit_rc != 0:
        return False, f"git commit failed: {commit_out}"
    return True, f"committed {', '.join(ticket['scope_files'])}"


def extract_doc_paths(spec_refs, cfg):
    seen = []
    for ref in spec_refs or []:
        fname = ref.split()[0].strip()
        if fname and fname not in seen:
            seen.append(fname)
    for default_doc in cfg.get("context", {}).get("default_docs", []):
        if default_doc not in seen:
            seen.append(default_doc)
    return seen


def build_ticket_prompt(cfg, wt_dir, ticket, prior_summary="", repo_map_blob=None, polish_only=False):
    wt_dir = Path(wt_dir)
    doc_head = cfg.get("clipping", {}).get("doc_head", 9000)
    system_prompt = (
        "You are an autonomous software engineer executing a single scoped ticket.\n"
        "Output ONLY complete updated files wrapped in exact XML tags:\n"
        '<file path="relative/path.py">\n...full file contents...\n</file>\n'
        "Do not omit lines or use placeholders. Edit only the ticket's scope_files."
    )
    if polish_only:
        system_prompt += (
            " POLISH ONLY: make only non-functional clarity changes "
            "(comments, docstrings, naming, formatting) inside scope_files. "
            "Do not change behavior, signatures, or control flow."
        )
    static_docs = []
    seen_docs = set()

    def _add_doc(rel, text):
        if rel in seen_docs:
            return
        seen_docs.add(rel)
        static_docs.append(f'<doc path="{rel}">\n{boa.clip(text, doc_head, 0)}\n</doc>')

    for doc_rel in extract_doc_paths(ticket.get("spec_refs", []), cfg):
        p = wt_dir / doc_rel
        if p.exists():
            _add_doc(doc_rel, p.read_text(encoding="utf-8"))
    for glob in cfg.get("context", {}).get("extra_context_globs", []):
        for p in sorted(wt_dir.glob(glob)):
            if p.is_file():
                _add_doc(p.relative_to(wt_dir).as_posix(), p.read_text(encoding="utf-8"))
    for test_rel in re.findall(r"(tests/[^\s]+\.py)", ticket.get("verify_cmd", "")):
        tp = wt_dir / test_rel
        if tp.exists():
            _add_doc(test_rel, tp.read_text(encoding="utf-8"))
    if repo_map_blob:
        static_docs.append(f'<doc path="repo-map">\n{repo_map_blob}\n</doc>')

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
        user_parts.append(
            "## Summary of Prior Temperature Round Failures (Avoid Repeating)\n" + prior_summary
        )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(p for p in user_parts if p.strip())},
    ]


def apply_file_blocks(wt_dir, response_text, allowed_files):
    wt_dir = Path(wt_dir)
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
    # Fallback: standard fenced block on a single-file ticket.
    if not written and len(allowed_files) == 1:
        fenced = re.findall(r"```(?:python)?\n(.*?)\n```", cleaned, flags=re.DOTALL)
        if fenced:
            rel_clean = next(iter(allowed_files))
            dest = (wt_dir / rel_clean).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dest, max(fenced, key=len) + "\n")
            written.append(rel_clean)
    return written


def snapshot_attempt(wt_dir, ticket, temp, try_no):
    """Save this attempt's scope-file contents under .harness_attempts/ (§3.2).

    Returns the worktree-relative snapshot dir path (recorded as
    AttemptRecord["files"]); the dir is excluded from commits and from
    per-temp `git clean`.
    """
    wt_dir = Path(wt_dir)
    rel_dir = Path(ATTEMPTS_DIR) / ticket["id"] / f"{temp}-{try_no}"
    snap_dir = wt_dir / rel_dir
    snap_dir.mkdir(parents=True, exist_ok=True)
    for rel in ticket["scope_files"]:
        p = wt_dir / rel
        if p.exists():
            dest = snap_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dest, p.read_text(encoding="utf-8"))
    return rel_dir.as_posix()


def parse_failure_keys(out):
    """Test node ids from FAILED/ERROR lines (regression-gate keys, §3.5.3)."""
    keys = set()
    for ln in out.splitlines():
        m = re.match(r"^(?:FAILED|ERROR)\s+(\S+)", ln.strip())
        if m:
            keys.add(m.group(1))
    return keys


def capture_regression_baseline(cfg, wt_dir, ticket, timeout=180):
    """Baseline failure keys from verify.regression_cmd in the pristine worktree.

    Returns None when the gate is disabled (regression_cmd null) - then the
    scoped gate alone decides (§3.5.3).
    """
    reg_cmd = cfg.get("verify", {}).get("regression_cmd")
    if not reg_cmd:
        return None
    _, out = run_cmd(reg_cmd, cwd=wt_dir, shell=True, env=verify_env(wt_dir), timeout=timeout)
    return parse_failure_keys(out)


def select_top(attempts):
    """Most passed_count; ties broken by latest attempt (§3.2.4)."""
    best = None
    for rec in attempts:
        if best is None or rec.get("passed_count", 0) >= best.get("passed_count", 0):
            best = rec
    return best


def select_complement(attempts, top):
    """Highest-passing draft complementary to the top snapshot.

    pytest -q never lists passed test ids, so "passes tests the top draft
    missed" is operationalized as a different failure fingerprint (a
    different assertion surface) with passed_count > 0; ties -> latest.
    """
    if top is None:
        return None
    best = None
    for rec in attempts:
        if rec is top:
            continue
        if rec.get("passed_count", 0) <= 0:
            continue
        if rec.get("fingerprint") == top.get("fingerprint"):
            continue
        if best is None or rec.get("passed_count", 0) >= best.get("passed_count", 0):
            best = rec
    return best


def summarize_temp_failures(cfg, temp, failure_logs):
    """§3.2.3: planner reflection - 3-bullet root cause + 3 alternate strategies.

    Printed live with a [reflect] prefix and injected into the fresh context;
    never per-test micromanagement. Falls back to the clipped raw tail when
    the planner call fails.
    """
    combined = "\n---\n".join(f"Try {i}: {err[-900:]}" for i, err in enumerate(failure_logs, 1))
    prompt = (
        f"Concisely diagnose why these {len(failure_logs)} coding attempts failed "
        f"at temperature={temp}. Return: (1) a 3-bullet structural root-cause "
        "diagnosis, then (2) 3 distinct high-level alternate strategies "
        "(architectural alternatives, not per-test micromanagement) for the next round:\n\n"
        + combined
    )
    ensure_server(cfg, "planner_and_triage")
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    try:
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        summary = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        print(f"[reflect] temp={temp} root-cause diagnosis + alternate strategies:\n{summary}")
        return summary
    except Exception as exc:
        print(f"[reflect] temp={temp}: planner summary unavailable ({exc}); using raw failure tail")
        return boa.clip(combined, 0, cfg["clipping"]["result_tail"])


def _restore_top_snapshot(cfg, wt_dir, ticket, top):
    wt_dir = Path(wt_dir)
    snap = wt_dir / top.get("files", "")
    for rel in ticket["scope_files"]:
        p = snap / rel
        if p.exists():
            atomic_write(wt_dir / rel, p.read_text(encoding="utf-8"))
    committed, detail = commit_scope(
        wt_dir, ticket,
        message=f"boa(synthesis): {ticket['id']} top snapshot restored",
    )
    return True, (f"restored top snapshot (temp={top['temp']}, try={top['try']}, "
                  f"passed={top['passed_count']}) ({detail})")


def synthesize_best_boilerplate(cfg, wt_dir, ticket, attempts):
    """§3.2.4 / spec §3A.2: merge complementary drafts or restore the top snapshot.

    The result is path-scoped committed (`boa(synthesis): ...`) so it survives
    per-temp worktree resets and becomes the on-disk starting point for the
    next attempt and any re-scoped sub-tickets (§3.3).
    """
    wt_dir = Path(wt_dir)
    top = select_top(attempts)
    if top is None or top.get("passed_count", 0) <= 0:
        return False, "no partial progress; nothing to synthesize"
    comp = select_complement(attempts, top)
    if comp is None:
        return _restore_top_snapshot(cfg, wt_dir, ticket, top)

    def _draft_text(rec):
        snap = wt_dir / rec.get("files", "")
        parts = []
        for rel in ticket["scope_files"]:
            p = snap / rel
            if p.exists():
                parts.append(f'<file path="{rel}">\n{p.read_text(encoding="utf-8")}\n</file>')
        return "\n\n".join(parts)

    prompt = (
        f"Two coding attempts for ticket {ticket['id']} each pass a different subset "
        "of the tests (complementary drafts). Merge their passing logic into ONE "
        "valid, syntax-checked Python starting boilerplate for the scope files "
        "below. Output the complete merged files as <file path=...> blocks.\n\n"
        f"=== Top draft (temp={top['temp']}, try={top['try']}, passed={top['passed_count']}) ===\n"
        f"{_draft_text(top)}\n\n"
        f"=== Complementary draft (temp={comp['temp']}, try={comp['try']}, passed={comp['passed_count']}) ===\n"
        f"{_draft_text(comp)}"
    )
    ensure_server(cfg, "planner_and_triage")
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    try:
        raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                              temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        written = apply_file_blocks(wt_dir, raw, set(ticket["scope_files"]))
        broken = []
        for rel in written:
            ok, serr = boa.syntax_gate((wt_dir / rel).read_text(encoding="utf-8"))
            if not ok:
                broken.append(f"{rel}: {serr}")
        if written and not broken:
            committed, detail = commit_scope(
                wt_dir, ticket, message=f"boa(synthesis): {ticket['id']} merged draft",
            )
            return True, f"merged complementary drafts into boilerplate ({detail})"
    except Exception:
        pass
    return _restore_top_snapshot(cfg, wt_dir, ticket, top)


def attach_scorecard(ticket, attempts):
    """Persist the §3.1 scorecard summaries + high-water mark onto the ticket dict."""
    ticket["_attempts"] = [
        {"temp": a.get("temp"), "try": a.get("try"), "passed": a.get("passed"),
         "passed_count": a.get("passed_count", 0),
         "failed_count": a.get("failed_count", 0),
         "error_count": a.get("error_count", 0),
         "fingerprint": a.get("fingerprint", ""),
         "files": a.get("files", "")}
        for a in attempts
    ]
    best = None
    for a in attempts:
        if best is None or a.get("passed_count", 0) >= best.get("passed_count", 0):
            best = a
    if best is not None:
        ticket["best_passed_count"] = best.get("passed_count", 0)
        ticket["high_water"] = {"temp": best.get("temp"), "try": best.get("try")}
    return ticket


def execute_ticket(cfg, wt_dir, ticket):
    """Frozen contract (T5): (ok, detail, attempts) for one ticket.

    attempts is a list of AttemptRecord dicts (§3.1): temp, try, passed,
    passed_count, failed_count, skipped_count, error_count, fingerprint,
    output (clipped), files (snapshot dir). Escalation (§3.2), synthesis
    (§3.2.4), the primitives' wiring (§3.5) and cutoff halting are all here.
    """
    wt_dir = Path(wt_dir)
    if runtime_stop_requested(cfg):
        return False, "Halted: stop_requested in runtime overlay.", []
    clipping = cfg["clipping"]
    zero_skip = cfg["verify"]["zero_skip_patterns"]
    temps = cfg["escalation"]["temperatures"]
    tries = cfg["escalation"]["tries_per_temp"]
    cto = cfg["runtime"]["cmd_timeout_sec"]
    attempts = []

    # 1. Pre-check shortcut: scope files already present and scoped verify passes.
    if all((wt_dir / f).exists() for f in ticket["scope_files"]):
        pre_rc, pre_out = run_scoped_verify(wt_dir, ticket, timeout=cto)
        pre = boa.parse_verify_output(pre_rc, pre_out, zero_skip)
        if pre["passed"]:
            committed, detail = commit_scope(wt_dir, ticket, timeout=cto)
            return True, f"Already verified on branch (0 LLM tokens used) ({detail})", []

    role = ticket.get("role") or "implementer"
    if role not in config.REQUIRED_ROLES:
        print(f"[warn] ticket {ticket.get('id')}: unknown role {role!r}; "
              "falling back to implementer")
        role = "implementer"
    impl_url, impl_model = config.resolve_endpoint(cfg, role)
    ensure_server(cfg, role)
    baseline = capture_regression_baseline(cfg, wt_dir, ticket, timeout=cto)

    repo_blob = None
    rm_cfg = cfg.get("context", {}).get("repo_map", {})
    if rm_cfg.get("enabled", False):
        repo_blob = repo_map.build_repo_map(
            wt_dir,
            include_globs=rm_cfg.get("include_globs", ["*.py"]),
            exclude_dirs=rm_cfg.get("exclude_dirs", []),
            max_chars=rm_cfg.get("max_chars", 12000),
        )

    rolling_summary = ""
    last_error = ""
    best = None  # {temp, try, passed_count} high-water mark (§3.2.5)
    temp_failures = []

    for temp in temps:
        if past_cutoff(cfg):
            return False, "Halted due to cutoff time during temperature escalation.", attempts
        run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir, timeout=cto)
        run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ATTEMPTS_DIR], cwd=wt_dir, timeout=cto)
        messages = build_ticket_prompt(cfg, wt_dir, ticket,
                                       prior_summary=rolling_summary, repo_map_blob=repo_blob,
                                       polish_only=bool(cfg.get("polish_only")))
        temp_failures = []
        prev_fp = ""

        for try_no in range(1, tries + 1):
            if runtime_stop_requested(cfg):
                return False, "Halted: stop_requested in runtime overlay.", attempts
            if past_cutoff(cfg):
                return False, "Halted due to cutoff time during temperature escalation.", attempts
            thermal_guard(cfg)
            reply = chat_completion(impl_url, impl_model, messages, temperature=temp,
                                    timeout=cfg["runtime"]["chat_timeout_sec"])
            written = apply_file_blocks(wt_dir, reply, set(ticket["scope_files"]))
            if not written:
                err = "Model produced no valid <file path=...> blocks for scope_files."
                attempts.append({"temp": temp, "try": try_no, "passed": False,
                                 "passed_count": 0, "failed_count": 0, "skipped_count": 0,
                                 "error_count": 0, "fingerprint": "", "output": err, "files": ""})
                temp_failures.append(err)
                last_error = err
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": f"Error: {err} Output complete files in <file> tags."})
                continue

            # §3.5.2 syntax pre-gate: broken source never reaches pytest (<1ms).
            broken = []
            for rel in written:
                if rel.endswith(".py"):
                    ok, serr = boa.syntax_gate((wt_dir / rel).read_text(encoding="utf-8"))
                    if not ok:
                        broken.append(f"{rel}: {serr}")
                elif rel.endswith(".json"):
                    try:
                        json.loads((wt_dir / rel).read_text(encoding="utf-8"))
                    except Exception as jexc:
                        broken.append(f"{rel}: JSON error: {jexc}")
            if broken:
                err = "SyntaxError: " + "; ".join(broken)
                attempts.append({"temp": temp, "try": try_no, "passed": False,
                                 "passed_count": 0, "failed_count": 0, "skipped_count": 0,
                                 "error_count": 0, "fingerprint": "", "output": err,
                                 "files": snapshot_attempt(wt_dir, ticket, temp, try_no)})
                temp_failures.append(err)
                last_error = err
                print(f"  [fail] temp={temp}, try {try_no}/{tries}: {err}")
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": f"Error: {err}\nFix the syntax and output complete <file> blocks."})
                continue

            snap = snapshot_attempt(wt_dir, ticket, temp, try_no)
            rc, out = run_scoped_verify(wt_dir, ticket, timeout=cto)
            parsed = boa.parse_verify_output(rc, out, zero_skip)
            eff_out = out
            if parsed["violation"]:
                eff_out = parsed["violation"] + " (tests skipped instead of running):\n" + out
            rec = {"temp": temp, "try": try_no, "passed": parsed["passed"],
                   "passed_count": parsed["passed_count"], "failed_count": parsed["failed_count"],
                   "skipped_count": parsed["skipped_count"], "error_count": parsed["error_count"],
                   "fingerprint": "", "files": snap,
                   "output": boa.clip_pytest_output(eff_out, clipping["pytest_head"],
                                                    clipping["pytest_tail"])}
            if not parsed["passed"]:
                rec["fingerprint"] = boa.failure_fingerprint(eff_out)
            attempts.append(rec)
            if best is None or rec["passed_count"] > best["passed_count"]:
                best = {"temp": temp, "try": try_no, "passed_count": rec["passed_count"]}

            if parsed["passed"]:
                # §3.5.3 regression gate: only NEW failures vs baseline block the commit.
                if baseline is not None:
                    _, reg_out = run_cmd(cfg["verify"]["regression_cmd"], cwd=wt_dir, shell=True,
                                         env=verify_env(wt_dir), timeout=cto)
                    regressions = parse_failure_keys(reg_out) - baseline
                    if regressions:
                        rec["passed"] = False
                        rec["fingerprint"] = boa.failure_fingerprint(eff_out + reg_out)
                        reg_msg = ("REGRESSION: newly failing tests vs baseline: "
                                   + ", ".join(sorted(regressions)))
                        rec["output"] = boa.clip_pytest_output(
                            reg_msg + "\n" + rec["output"],
                            clipping["pytest_head"], clipping["pytest_tail"])
                        temp_failures.append(reg_msg)
                        last_error = reg_msg
                        print(f"  [fail] temp={temp}, try {try_no}/{tries}: {reg_msg}")
                        messages.append({"role": "assistant", "content": reply})
                        messages.append({"role": "user",
                                         "content": f"{reg_msg}\nFix the regressed tests and output complete <file> blocks."})
                        continue
                committed, commit_detail = commit_scope(wt_dir, ticket, timeout=cto)
                if committed:
                    note_ticket_completed()
                    hw = (f" [high-water temp={best['temp']}, try={best['try']}, "
                          f"passed={best['passed_count']}]")
                    return True, (f"Passed on temp={temp}, try {try_no}/{tries} "
                                  f"({commit_detail}){hw}"), attempts
                eff_out = f"VERIFY PASSED BUT COMMIT FAILED:\n{commit_detail}"
                rec["passed"] = False
                rec["fingerprint"] = boa.failure_fingerprint(eff_out)
                rec["output"] = boa.clip_pytest_output(eff_out, clipping["pytest_head"],
                                                       clipping["pytest_tail"])
                temp_failures.append(rec["output"])
                last_error = rec["output"]
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": f"Verification passed but commit failed:\n{commit_detail}\nRetry."})
                continue

            temp_failures.append(rec["output"])
            last_error = rec["output"]
            print(f"  [fail] temp={temp}, try {try_no}/{tries}:")
            print("\n".join(rec["output"].splitlines()[-6:]))
            if try_no < tries:
                messages.append({"role": "assistant", "content": reply})
                messages.append({"role": "user",
                                 "content": (f"Verification `{ticket['verify_cmd']}` failed "
                                             f"(try {try_no}/{tries} at temp={temp}):\n```\n{rec['output']}\n```\n"
                                             "Fix all errors and output complete <file> blocks.")})
            # §3.5.4 stuck-loop breaker: identical fingerprint twice at this temp.
            fp = rec["fingerprint"]
            if fp and fp == prev_fp:
                print(f"  [fingerprint] temp={temp}: identical failure signature on consecutive "
                      "attempts; breaking early to escalate.")
                break
            prev_fp = fp

        # §3.2.3/§3.2.4 escalation boundary: reflect, then synthesize when partial.
        if temp != temps[-1]:
            print(f"  [escalate] temp={temp} exhausted; reflecting before the next temp...")
            summary = summarize_temp_failures(cfg, temp, temp_failures)
            rolling_summary = (rolling_summary + f"\n### Failures at temp={temp}\n" + summary).strip()[-3500:]
            if best is not None and best["passed_count"] > 0:
                synthesize_best_boilerplate(cfg, wt_dir, ticket, attempts)
            ensure_server(cfg, role)

    # Final failure: reflect + synthesize when partial progress exists (§3.2.3-4).
    if best is not None and best["passed_count"] > 0:
        summarize_temp_failures(cfg, temps[-1], temp_failures)
        synthesize_best_boilerplate(cfg, wt_dir, ticket, attempts)
    run_cmd(["git", "reset", "--hard", "HEAD"], cwd=wt_dir, timeout=cto)
    run_cmd(["git", "clean", "-fd", "-e", ".venv", "-e", ATTEMPTS_DIR], cwd=wt_dir, timeout=cto)
    if attempts:
        _extract_lesson(cfg, wt_dir, ticket, attempts)
    note_ticket_completed()
    detail = last_error[-3000:]
    if best is not None:
        detail += (f"\n[high-water temp={best['temp']}, try={best['try']}, "
                   f"passed={best['passed_count']}]")
    return False, detail, attempts


def _nonempty_str(v):
    return isinstance(v, str) and bool(v.strip())


def requeue_blocked_with_hints(cfg, wt_dir, manifest_data, pass_num):
    """§3.3: hints + AUTOMATIC STUCK-TICKET RE-SCOPING between passes.

    For every blocked ticket the planner_and_triage role returns strict JSON
    choosing EITHER a 4-bullet [Root-Cause Hint] OR a split into two smaller
    dependency-ordered sub-tickets (<parent>a -> <parent>b) sharing scope_files
    and starting from the synthesized Best-of-Attempts boilerplate on disk.
    Split-eligible: still blocked after Pass 1 with partial progress
    (best_passed_count > 0) or high complexity. Malformed verdicts fall back
    to hint-only; a split that fails revalidation is reverted.
    """
    if pass_num >= cfg["schedule"]["max_ticket_passes"] or past_cutoff(cfg):
        return False
    tickets = manifest_data["tickets"]
    blocked = [t for t in tickets if t.get("status") == "blocked"]
    if not blocked:
        return False
    ensure_server(cfg, "planner_and_triage")
    url, model = config.resolve_endpoint(cfg, "planner_and_triage")
    role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    clipping = cfg["clipping"]
    print(f"=== Pass {pass_num} finished with {len(blocked)} blocked ticket(s); "
          f"planner hints/re-scoping before Pass {pass_num + 1}... ===")

    for t in blocked:
        atts = t.get("_attempts", [])
        best_passed = t.get("best_passed_count", 0) or 0
        if not best_passed:
            best_passed = max((a.get("passed_count", 0) for a in atts), default=0)
        worst_failed = max((a.get("failed_count", 0) for a in atts), default=0)
        worst_total = max((a.get("passed_count", 0) + a.get("failed_count", 0)
                           + a.get("error_count", 0) for a in atts), default=0)
        force_split = worst_failed >= 8 or worst_total > 10  # §11.3 broad-failure threshold
        if best_passed > 0:
            # §3.3: synthesis before the requeue so the next pass starts from
            # the merged/top boilerplate already on disk.
            synthesize_best_boilerplate(cfg, wt_dir, t, t.get("_attempts", []))
        eligible = (pass_num >= 1 and not cfg.get("polish_only")
                    and (best_passed > 0 or force_split
                         or len(t.get("scope_files", [])) > 2
                         or len(t.get("notes", "")) > 800))
        err_tail = boa.clip(t.get("result", ""), 0, clipping["result_tail"])
        if eligible:
            prompt = (
                f"Ticket {t['id']} ({t['title']}) is still blocked after Pass {pass_num}.\n"
                f"Best attempt passed {best_passed} test(s); recent failure tail:\n```\n{err_tail}\n```\n"
                "Reply with strict JSON choosing ONE action:\n"
                '{"action": "hint", "hint": "4-bullet root-cause diagnosis + exact fix checklist"}\n'
                '{"action": "split", "reason": "...", "sub_a": "instructions to solve the first half '
                'of the assertions", "sub_b": "instructions to solve the second half"}\n'
                "A split replaces the ticket with two smaller dependency-ordered sub-tickets "
                "(<id>a then <id>b) sharing its scope_files, each starting from the "
                "best-of-attempts boilerplate already on disk."
            )
        else:
            prompt = (
                f"Ticket {t['id']} ({t['title']}) failed Pass {pass_num} with error:\n"
                f"```\n{err_tail}\n```\n"
                "Give a concise 4-bullet root-cause diagnosis and exact fix checklist so the "
                "next coding pass succeeds immediately."
            )
        try:
            raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                                  temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
            cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        except Exception:
            cleaned = ""
        hint_text = cleaned or err_tail
        verdict = None
        if eligible and cleaned:
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if m:
                try:
                    verdict = json.loads(m.group(0))
                except Exception:
                    verdict = None
        split = None
        if eligible and isinstance(verdict, dict):
            if verdict.get("action") == "split" \
                    and _nonempty_str(verdict.get("sub_a")) and _nonempty_str(verdict.get("sub_b")):
                split = verdict
            elif verdict.get("action") == "hint" and _nonempty_str(verdict.get("hint")):
                hint_text = verdict["hint"].strip()
        if eligible and force_split and split is None:
            # §11.3: broad failures must split - a hint-only, malformed, or
            # failed planner verdict is replaced by a synthesized fallback.
            split = {
                "action": "split",
                "reason": ("forced broad failure (%d failed / %d total tests)"
                           % (worst_failed, worst_total)),
                "sub_a": ("Forced split of %s (broad failure: %d failed, %d total). "
                          "Implement the first half of the failing assertions in the "
                          "scope files; keep everything else unchanged."
                          % (t["id"], worst_failed, worst_total)),
                "sub_b": ("Forced split part b of %s: implement the remaining failing "
                          "assertions from the parent failure tail, starting from the "
                          "Best-of-Attempts boilerplate on disk." % t["id"]),
            }

        if split is not None:
            idx = tickets.index(t)
            parent_id = t["id"]
            sa_id, sb_id = parent_id + "a", parent_id + "b"
            common = {
                "status": "pending",
                "scope_files": list(t.get("scope_files", [])),
                "spec_refs": list(t.get("spec_refs", [])),
                "verify_cmd": t.get("verify_cmd", ""),
            }
            sub_a = {"id": sa_id, "title": f"{t.get('title', '')} (part a)",
                     "depends_on": list(t.get("depends_on", [])),
                     "notes": (t.get("notes", "") + f"\n\n[Split part a of {parent_id}]: "
                               + split["sub_a"].strip()).strip(), **common}
            sub_b = {"id": sb_id, "title": f"{t.get('title', '')} (part b)",
                     "depends_on": [sa_id],
                     "notes": (t.get("notes", "") + f"\n\n[Split part b of {parent_id}]: "
                               + split["sub_b"].strip()).strip(), **common}
            original = list(tickets)
            tickets[idx:idx + 1] = [sub_a, sub_b]
            errs = config.validate_manifest(manifest_data, allow_subticket_suffix=True)
            if errs:
                tickets[:] = original  # revert; fall back to hint
                split = None
                print(f"[rescope] {parent_id} split reverted (manifest invalid: {'; '.join(errs)}); using hint")
            else:
                print(f"[rescope] {parent_id} split into {sa_id} -> {sb_id}: {split.get('reason', '')}")
                continue

        t["notes"] = (t.get("notes", "") + f"\n\n[hint] Root-Cause Hint (Pass {pass_num}):\n{hint_text}").strip()
        t["status"] = "pending"

    for t in tickets:
        if t.get("status") == "skipped_dep":
            t["status"] = "pending"
    return True


def maybe_expand_scope(cfg, wt_dir, manifest_data, round_num):
    """Single-point hook: the 4-stage VRAM-batched expansion loop lands in T8
    (ARCHITECTURE.md §4). Until then no scope is ever auto-expanded."""
    if cfg.get("polish_only"):
        return []
    print("[expand] deferred: the 4-stage expansion loop lands in T8 (ARCHITECTURE.md §4)")
    return []


def run_morning_triage(cfg, wt_dir, manifest_data, branch):
    """Triage: for blocked LOCAL/SYSTEMIC tickets, extract 1-2 planner lessons."""
    tickets = manifest_data.get("tickets", [])
    done = sum(1 for t in tickets if t.get("status") == "done")
    blocked = sum(1 for t in tickets if t.get("status") == "blocked")
    skipped = sum(1 for t in tickets if t.get("status") == "skipped_dep")
    print(f"[triage] done={done} blocked={blocked} skipped={skipped} branch={branch}")
    candidates = [t for t in tickets if t.get("status") == "blocked" and
                  re.search(r"LOCAL|SYSTEMIC", " ".join(
                      str(t.get(k, "")) for k in ("result", "notes", "title")), re.I)]
    if not candidates:
        return
    try:
        ensure_server(cfg, "planner_and_triage")
        url, model = config.resolve_endpoint(cfg, "planner_and_triage")
        role_temp = config.get_role(cfg, "planner_and_triage").get("temperature", 0.3)
    except Exception:
        return
    for t in candidates:
        prompt = (f"Ticket {t.get('id')} ({t.get('title', '')}) is blocked: "
                  f"{t.get('result', '')} {t.get('notes', '')}\n"
                  "Reply with 1-2 LESSONS.md lessons, one per line, each at most "
                  "160 characters, stating durable rules for future attempts.")
        try:
            raw = chat_completion(url, model, [{"role": "user", "content": prompt}],
                                  temperature=role_temp, timeout=cfg["runtime"]["chat_timeout_sec"])
        except Exception:
            continue
        cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL)
        for line in cleaned.splitlines()[:2]:
            append_lesson(wt_dir, t.get("id", ""), line)


def main(repo_root=None, config_path=None):
    repo_root = Path(repo_root) if repo_root else Path.cwd()
    if config_path:
        cfg_path = Path(config_path)
    elif (repo_root / "harness_config.json").exists():
        cfg_path = repo_root / "harness_config.json"
    else:
        cfg_path = Path(__file__).resolve().parent / "harness_config.json"
    cfg = config.load_config(str(cfg_path))
    tasks_path = repo_root / "tasks.json"
    if not tasks_path.exists():
        raise FileNotFoundError("tasks.json not found in repository root.")
    manifest_data = json.loads(tasks_path.read_text(encoding="utf-8"))
    wt_dir, branch = setup_worktree(repo_root)
    shared_venv = repo_root / ".venv"
    dst_venv = wt_dir / ".venv"
    if shared_venv.exists() and not dst_venv.exists():
        dst_venv.symlink_to(shared_venv)
    wt_tasks_path = wt_dir / "tasks.json"
    tickets = manifest_data["tickets"]
    pass_num = 1
    try:
        while not past_cutoff(cfg):
            pending = [t for t in tickets if t.get("status") == "pending"]
            if not pending:
                if requeue_blocked_with_hints(cfg, wt_dir, manifest_data, pass_num):
                    pass_num += 1
                    atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                    continue
                added = maybe_expand_scope(cfg, wt_dir, manifest_data, 0)
                if not added:
                    break
                tickets.extend(added)
                atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                continue
            for ticket in pending:
                cfg = apply_runtime_overlay(cfg, repo_root)
                if runtime_stop_requested(repo_root):
                    print("stop_requested in runtime overlay; halting.")
                    break
                if past_cutoff(cfg):
                    print(f"Reached {cfg['schedule']['cutoff']} cutoff; halting ticket execution.")
                    break
                done_ids = {t["id"] for t in tickets if t.get("status") == "done"}
                unmet = [d for d in ticket.get("depends_on", []) if d not in done_ids]
                if unmet:
                    ticket["status"] = "skipped_dep"
                    ticket["result"] = f"Skipped due to unmet dependencies: {unmet}"
                    atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                    print(f"=== Skipping {ticket['id']} (unmet deps: {unmet}) ===")
                    continue
                print(f"=== Running {ticket['id']}: {ticket['title']} ===")
                ok, detail, attempts = execute_ticket(cfg, wt_dir, ticket)
                ticket["status"] = "done" if ok else "blocked"
                ticket["result"] = detail
                attach_scorecard(ticket, attempts)
                atomic_write(wt_tasks_path, json.dumps(manifest_data, indent=2))
                print(f" -> {ticket['status'].upper()}: {detail}")
        run_morning_triage(cfg, wt_dir, manifest_data, branch)
        print(f"Worktree: {wt_dir} (branch {branch})")
    finally:
        stop_active_server(cfg)


if __name__ == "__main__":
    main()
