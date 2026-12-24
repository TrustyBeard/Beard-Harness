import dashboard

def test_weighted_progress():
    tasks=[{'status':'done'},{'status':'blocked'},{'status':'skipped_dep'},{'status':'pending'}]
    assert dashboard.weighted_progress(tasks) == 1.75/4
    assert dashboard.weighted_progress([]) == 0.0

def test_html_markers():
    html=dashboard.index_html()
    for marker in ('Show Completed', 'progress', 'draggable', 'status banner', 'render guard'):
        assert marker.lower() in html.lower()

def test_logs_endpoint_bounds(tmp_path):
    import threading, urllib.request, json
    (tmp_path/'app.log').write_text('a\nb\nc\n')
    srv=dashboard.create_server(port=0, root=str(tmp_path))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port=srv.server_address[1]
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/logs?name=app.log&lines=2') as r:
            data=json.loads(r.read()); assert data['lines']==['b','c']
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/api/logs?name=../etc/passwd')
            assert False
        except urllib.error.HTTPError as e: assert e.code==400
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/api/logs?name=missing.log')
            assert False
        except urllib.error.HTTPError as e: assert e.code==404
    finally:
        srv.shutdown()
