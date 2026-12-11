"""Authenticated servicing journeys and reusable loan/card workflows."""
from tests.support import decide, login_customer, post_chat


def test_login_and_read_isolation(servicing_client):
    assert servicing_client.get('/api/overview').status_code==401
    assert login_customer(servicing_client,pin='bad').status_code==401
    assert login_customer(servicing_client).status_code==200
    a=post_chat(servicing_client,'What is my outstanding loan balance?').json()
    assert a['data']['balance']==7500000
    assert post_chat(servicing_client,'Show CUST-1002 loan balance').json()['status']=='clarification'
    assert login_customer(servicing_client,'CUST-1002','1357').status_code==200
    assert post_chat(servicing_client,'What is my loan balance?').json()['data']['balance']==9600000

def test_card_and_shared_statement(servicing_client):
    login_customer(servicing_client); p=post_chat(servicing_client,'Lock my card','card').json()['proposal']['id']; assert not servicing_client.get('/api/overview').json()['card']['locked']; assert decide(servicing_client,p).json()['status']=='executed'; assert servicing_client.get('/api/overview').json()['card']['locked']
    p=post_chat(servicing_client,'Unlock my card','card').json()['proposal']['id']; assert decide(servicing_client,p).json()['status']=='executed'
    for w in ['loan','card']:
        p=post_chat(servicing_client,'Request '+w+' statement',w).json()['proposal']['id']; assert decide(servicing_client,p).json()['data']['workflow']==w
    with servicing_client.app.state.store.db() as db: assert db.execute('SELECT count(*) FROM service_requests').fetchone()[0]==2
    assert any(e['event']=='action_executed' for e in servicing_client.get('/api/activity').json()['events'])
