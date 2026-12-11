from copy import deepcopy
from pathlib import Path
import shutil
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings, ROOT
from app.main import create_app
from app.retrieval.catalog import CATALOG
from app.retrieval.release import validate_release

KEY = 'local-test-operator-key-long-enough'


def test_operator_boundary_and_customer_response(tmp_path):
    app = create_app(Settings(tmp_path / 'test.db', operator_password=KEY))
    with TestClient(app) as c:
        assert c.get('/ops/').status_code == 401
        assert c.get('/openapi.json').status_code == 404
        assert c.get('/ops/openapi.json').status_code == 401
        assert c.get('/ops/openapi.json', auth=('operator',KEY)).status_code == 200
        assert c.get('/ops/', auth=('operator','wrong')).status_code == 401
        health = c.get('/api/health').json()
        assert set(health) == {'status', 'audio_provider', 'streaming_audio'}
        assert c.post('/api/login', json={'customer_id':'CUST-1001','pin':'2468'}).status_code == 200
        assert c.get('/ops/').status_code == 401
        body = {'request_id':str(uuid4()), 'text':'What is my loan balance?'}
        reply = c.post('/api/chat', json=body).json()
        assert reply['data']['balance'] == 7500000
        assert not {'metrics','tool','tools','source','trace_id'} & set(reply)
        assert 'metrics' not in c.get('/api/activity').json()['events'][0]['detail']
        full = c.post('/api/chat', json=body, headers={'X-Operator-Key':KEY}).json()
        assert 'metrics' in full and 'trace_id' in full
        assert c.get('/api/health', headers={'X-Operator-Key':KEY}).json()['storage'] == 'sqlite'
        with c.websocket_connect('/ws/conversation') as ws:
            ws.send_json({'request_id':str(uuid4()),'text':'When is my next EMI?'})
            assert ws.receive_json()['type'] == 'accepted'
            ws_reply = ws.receive_json()['result']
            assert 'metrics' not in ws_reply and 'tool' not in ws_reply
        dashboard = c.get('/ops/', auth=('operator',KEY))
        assert dashboard.status_code == 200 and 'Published knowledge' in dashboard.text
        assert 'Aarav' not in dashboard.text and '7500000' not in dashboard.text
        assert full['trace_id'] in dashboard.text
        assert dashboard.headers['cache-control'] == 'no-store'
        assert c.get('/api/policy/LOAN-01?version=old-release').status_code == 409
        assert c.get('/api/policy/LOAN-01?version='+app.state.engine.assistant.index.policy_version).status_code == 200


def test_operator_disabled_without_key(tmp_path):
    with TestClient(create_app(Settings(tmp_path/'test.db'))) as c:
        assert c.get('/ops/').status_code == 404
        assert 'model' not in c.get('/api/health', headers={'X-Operator-Key':KEY}).json()


def test_release_validation_and_missing_document(tmp_path):
    folder = tmp_path / 'knowledge'
    shutil.copytree(ROOT/'knowledge', folder)
    assert validate_release(folder) == {'documents':5,'pages':13,'chunks':37}
    (folder/'LOAN-01.pdf').unlink()
    with pytest.raises(ValueError, match='inventory'):
        validate_release(folder)


def test_release_rejects_unapproved_revision_and_stale_metadata(tmp_path):
    folder = tmp_path / 'knowledge'
    shutil.copytree(ROOT/'knowledge', folder)
    catalog = deepcopy(CATALOG)
    catalog['approved_excerpts']['LOAN-01:p3'] = 'An unrelated or outdated paragraph.'
    with pytest.raises(ValueError, match='excerpt'):
        validate_release(folder, catalog)
    catalog = deepcopy(CATALOG)
    catalog['topics']['DELETED:p1'] = 'obsolete policy'
    with pytest.raises(ValueError, match='obsolete topic'):
        validate_release(folder, catalog)
    with (folder/'LOAN-01.pdf').open('ab') as f:
        f.write(b'changed bytes')
    with pytest.raises(ValueError, match='Unapproved document'):
        validate_release(folder)


def test_telemetry_exports_only_safe_metrics(monkeypatch):
    from app.core import telemetry
    observed = {}
    monkeypatch.setattr(telemetry, 'tag', lambda k, v: observed.update({k:v}))
    telemetry.record_turn_metrics({'total_ms':12.5,'answer_cache_hit':True,'model_ms':'invalid',
                                   'prompt':'private','customer_id':'CUST-1001','cached_tokens':None})
    assert observed == {'servicing.total_ms':12.5, 'servicing.answer_cache_hit':True}


def test_javascript_mime(planner_client):
    import mimetypes
    mimetypes.add_type('text/plain','.js')
    assert planner_client.get('/static/app.js').headers['content-type']=='application/javascript'


def test_optional_dependency_outage_keeps_core_servicing_ready(tmp_path, monkeypatch):
    from types import SimpleNamespace
    app = create_app(Settings(tmp_path/'test.db', operator_password=KEY))
    with TestClient(app) as c:
        index = app.state.engine.assistant.index
        def unavailable(*args, **kwargs):
            raise RuntimeError('simulated dependency failure')
        remote = SimpleNamespace(ready=unavailable, client=SimpleNamespace(close=lambda: None))
        shared = SimpleNamespace(client=SimpleNamespace(ping=unavailable, close=lambda: None))
        monkeypatch.setattr(index, 'remote', remote)
        monkeypatch.setattr(index, 'shared', shared)
        assert c.get('/api/live').json() == {'status':'alive'}
        assert c.get('/api/ready').json() == {'status':'ready'}
        h = c.get('/api/health', headers={'X-Operator-Key':KEY}).json()
        assert h['status']=='degraded'
        assert h['dependencies']['vector']==h['dependencies']['cache']=='degraded'
        assert 'dependencies' not in c.get('/api/health').json()
        assert c.post('/api/login', json={'customer_id':'CUST-1001','pin':'2468'}).status_code==200
        r=c.post('/api/chat',json={'request_id':str(uuid4()),'text':'What is my loan balance?'})
        assert r.json()['data']['balance']==7500000
        monkeypatch.setattr(app.state.store, 'db', unavailable)
        assert c.get('/api/live').status_code==200
        assert c.get('/api/ready').status_code==503
        assert c.get('/api/health').status_code==503
