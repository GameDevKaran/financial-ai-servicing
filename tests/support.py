"""Small HTTP helpers shared by the domain regression suites."""
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

TEST_OPERATOR_KEY = 'isolated-test-key-not-a-secret'


def operator_client(app):
    return TestClient(app, headers={'X-Operator-Key': TEST_OPERATOR_KEY})


def login_customer(client, cid='CUST-1001', pin='2468'):
    return client.post('/api/login', json={'customer_id': cid, 'pin': pin})


def login_checked(client, cid='CUST-1001', pin='2468'):
    assert login_customer(client, cid, pin).status_code == 200


def post_chat(client, text, workflow='loan', rid=None, channel='text'):
    return client.post('/api/chat', json={
        'request_id': rid or str(uuid4()), 'text': text,
        'workflow': workflow, 'channel': channel,
    })


def send_json(client, text, workflow='loan', channel='text', rid=None):
    response = post_chat(client, text, workflow, rid, channel)
    assert response.status_code == 200
    return response.json()


def planner_chat(client, text, workflow='loan', rid=None):
    return client.post('/api/chat', json={
        'request_id': rid or str(uuid4()), 'text': text, 'workflow': workflow,
    }).json()


def new_conversation(client):
    response = client.post('/api/conversations', json={})
    assert response.status_code == 200
    return response.json()['id']


def conversation_chat(client, cid, text, channel='text', workflow='loan'):
    response = client.post('/api/chat', json={
        'request_id': str(uuid4()), 'conversation_id': cid,
        'text': text, 'workflow': workflow, 'channel': channel,
    })
    assert response.status_code == 200
    return response.json()


def decide(client, pid, decision='confirm', rid=None):
    return client.post('/api/decision', json={
        'request_id': rid or str(uuid4()), 'proposal_id': pid, 'decision': decision,
    })


def balance(client):
    return client.get('/api/overview').json()['loan']['balance']


def safety_client(tmp_path):
    return TestClient(create_app(Settings(tmp_path/'safety.db', operator_password='isolated-long-operator-password')))


def safety_login(client, customer='CUST-1001', pin='2468'):
    return login_customer(client, customer, pin)


def safety_chat(client, cid, text='What is my loan balance?', rid=None):
    return client.post('/api/chat', json={
        'request_id': rid or str(uuid4()), 'conversation_id': cid, 'text': text,
    })
