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

def test_non_repo_in_place():
    r=fake_factory([('git rev-parse', (128, 'not a git repository'))])
    out=ac.prepare_target('/tmp/x', run_cmd=r)
    assert out=={'ok': True, 'mode': 'in_place', 'target': '/tmp/x'}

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
