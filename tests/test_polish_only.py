import harness

def _cfg():
    return {'clipping': {'doc_head': 9000}, 'context': {}, 'polish_only': True}

def _ticket():
    return {'id': 'T1', 'title': 'x', 'notes': '', 'scope_files': ['a.py'], 'spec_refs': [], 'verify_cmd': ''}

def test_prompt_polish_only(tmp_path):
    msgs = harness.build_ticket_prompt(_cfg(), tmp_path, _ticket(), polish_only=True)
    assert 'POLISH ONLY' in msgs[0]['content']
    assert 'non-functional' in msgs[0]['content']

def test_prompt_default_no_polish(tmp_path):
    msgs = harness.build_ticket_prompt(_cfg(), tmp_path, _ticket())
    assert 'POLISH ONLY' not in msgs[0]['content']

def test_expand_refused():
    assert harness.maybe_expand_scope({'polish_only': True}, '/tmp', {'tickets': []}, 0) == []

def test_requeue_no_split(monkeypatch):
    cfg = {'schedule': {'max_ticket_passes': 3}, 'clipping': {'result_tail': 100}, 'runtime': {'chat_timeout_sec': 1}, 'polish_only': True, 'roles': {'planner_and_triage': {'temperature': 0.3, 'url': 'http://x', 'model': 'm'}}}
    monkeypatch.setattr(harness, 'past_cutoff', lambda cfg: False)
    monkeypatch.setattr(harness, 'ensure_server', lambda *a, **k: None)
    monkeypatch.setattr(harness, 'chat_completion', lambda *a, **k: '{"action": "split", "sub_a": "x", "sub_b": "y"}')
    manifest = {'tickets': [{'id': 'T1', 'title': 'x', 'status': 'blocked', 'scope_files': ['a.py', 'b.py', 'c.py'], 'spec_refs': [], 'verify_cmd': 'x', 'result': 'err', 'notes': 'n'*900, 'best_passed_count': 1}]}
    assert harness.requeue_blocked_with_hints(cfg, '/tmp', manifest, 1) is True
    assert manifest['tickets'][0]['status'] == 'pending'
    assert manifest['tickets'][0]['id'] == 'T1'  # no split
