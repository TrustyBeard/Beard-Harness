import json, threading, urllib.request, urllib.error
import dashboard, config

def test_runtime_roundtrip(tmp_path):
    srv=dashboard.create_server(port=0, root=str(tmp_path))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port=srv.server_address[1]
        req=urllib.request.Request(f'http://127.0.0.1:{port}/api/runtime', data=json.dumps({'polish_only': True}).encode(), headers={'Content-Type':'application/json'}, method='POST')
        with urllib.request.urlopen(req) as r:
            data=json.loads(r.read()); assert data['ok'] is True and data['runtime']['polish_only'] is True
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/runtime') as r:
            assert json.loads(r.read())['polish_only'] is True
        req=urllib.request.Request(f'http://127.0.0.1:{port}/api/runtime', data=json.dumps({'schedule': {'cutoff': '99:99'}}).encode(), headers={'Content-Type':'application/json'}, method='POST')
        try:
            urllib.request.urlopen(req); assert False
        except urllib.error.HTTPError as e: assert e.code==400
    finally:
        srv.shutdown()

def test_build_state_embeds_runtime(tmp_path):
        config.write_runtime_overlay(tmp_path/'.harness_runtime.json', {'stop_requested': False})
        state=dashboard.build_state(root=str(tmp_path))
        assert state['runtime']['stop_requested'] is False
