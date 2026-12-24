import architect_compiler as ac

def fake_factory(results):
    calls=[]
    def run(cmd, cwd, timeout=180):
        cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else cmd
        calls.append((cmd_str, cwd))
        for prefix, res in results:
            if cmd_str.startswith(prefix):
                return res
        return 1, 'unknown'
    run.calls=calls
    return run

def test_non_repo_inits_git_and_worktree():
    # Non-repos must be initialized (git init -b main + initial commit
    # when non-empty) and then isolated into a worktree on a workflow
    # branch - never compiled in place.
    seen = []
    def run(cmd, cwd, timeout=180):
        cmd_str = " ".join(cmd) if isinstance(cmd, (list, tuple)) else cmd
        seen.append(cmd_str)
        if cmd_str.startswith("git rev-parse"):
            # first probe: not a repo; later probes: inside a work tree
            return (128, "not a git repository") if len([c for c in seen if c.startswith("git rev-parse")]) == 1 else (0, "true")
        if cmd_str.startswith("git init"):
            return 0, "initialized"
        if cmd_str.startswith("git add") or cmd_str.startswith("git -c") or cmd_str.startswith("git commit"):
            return 0, "committed"
        if cmd_str.startswith("git worktree"):
            return 0, "added"
        return 1, "unknown"
    out = ac.prepare_target('/tmp/x', run_cmd=run)
    assert out['ok'] and out['mode'] == 'worktree'
    assert out['branch'].startswith('agent/compile-')
    assert out['target'] != '/tmp/x'
    assert out.get('worktree_path') == out['target']
    assert any(c.startswith('git init -b main') or c.startswith('git init') for c in seen)
    assert any('commit' in c for c in seen)

def test_repo_worktree():
    r=fake_factory([('git rev-parse', (0, 'true')), ('git worktree', (0, 'added'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out['ok'] and out['mode']=='worktree'
    assert out['branch'].startswith('agent/compile-')
    assert out['target'] != '/tmp/x'

def test_worktree_failure():
    r=fake_factory([('git rev-parse', (0, 'true')), ('git worktree', (1, 'boom'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out['ok'] is False and 'error' in out

def test_detection_failure():
    r=fake_factory([('git rev-parse', (2, 'err'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out['ok'] is False
