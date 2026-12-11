"""Read-only planning, evidence verification and safe provider fallback."""
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.main import create_app
from app.retrieval.policy_answers import ANSWERS
from tests.support import TEST_OPERATOR_KEY, balance, login_customer, operator_client, planner_chat, post_chat, send_json


def test_policy_planner_cannot_add_unrequested_reads(tmp_path,monkeypatch):
    app=create_app(Settings(tmp_path/'advanced.db',ai_mode='advanced',ai_api_key='test',operator_password=TEST_OPERATOR_KEY))
    a=app.state.engine.assistant
    monkeypatch.setattr(a.provider,'embedding_model','')
    async def plan(q,w,tools,prior,evidence):
        assert tools=={} and prior is None
        return {'tools':['loan.balance'],'citations':['CARD-01:p1'],'summary':ANSWERS['CARD-01:p1']},{}
    monkeypatch.setattr(a.provider,'plan',plan)
    with TestClient(app,headers={'X-Operator-Key':TEST_OPERATOR_KEY}) as c:
        c.post('/api/login',json={'customer_id':'CUST-1001','pin':'2468'}).raise_for_status()
        send_json(c,'What is my loan balance?')
        r=send_json(c,'If I lock my credit card, will my outstanding balance disappear?')
        assert not r.get('data') and not r.get('proposal') and r['citations'][0]['id']=='CARD-01:p1'

def test_model_combined_read_and_policy(planner_client,monkeypatch):
    provider=planner_client.app.state.engine.assistant.provider
    def fake(text,w,tools,prior,evidence):
        assert 'loan.pay' not in tools
        assert any(e['id']=='LOAN-01:p3' for e in evidence)
        return {'tools':['loan.balance'],'citations':['LOAN-01:p3']},{'model':'test-model','model_ms':42,'cached_tokens':0,'prompt_tokens':300}
    monkeypatch.setattr(provider,'plan',fake)
    r=planner_chat(planner_client,'What is my balance and foreclosure policy?'); assert r['source']=='llm_planner'; assert r['data']['balance']==7500000; assert r['citations'][0]['id']=='LOAN-01:p3'; assert r['metrics']['output_guard']=='pass'; assert r['metrics']['cached_tokens']==0
    assert planner_client.get('/api/policy/LOAN-01').headers['content-type']=='application/pdf'

def test_unauthorized_model_plan(planner_client,monkeypatch):
    monkeypatch.setattr(planner_client.app.state.engine.assistant.provider,'plan',lambda *a:({'tools':['loan.pay'],'citations':['fake']},{}))
    r=planner_chat(planner_client,'What is the foreclosure policy?'); assert not r.get('proposal'); assert r['metrics']['provider_status']=='unavailable_or_invalid'; assert planner_client.get('/api/overview').json()['loan']['balance']==7500000

def test_provider_outage_policy_and_read_fallback(planner_client,monkeypatch):
    def fail(*a): raise TimeoutError()
    monkeypatch.setattr(planner_client.app.state.engine.assistant.provider,'plan',fail)
    r=planner_chat(planner_client,'What is the foreclosure policy?'); assert r['source']=='policy_retrieval_fallback' and r['citations']
    r=planner_chat(planner_client,'How much do I owe on my loan?'); assert r['data']['balance']==7500000 and r['metrics']['provider_invoked'] is False

def test_summary_guard_verifier(planner_client,monkeypatch):
    provider=planner_client.app.state.engine.assistant.provider
    candidate='A specialist can review a hardship request, but an agreement does not change automatically.'
    monkeypatch.setattr(provider,'plan',lambda *a:({'tools':[],'citations':['LOAN-02:p2'],'summary':candidate},{}))
    monkeypatch.setattr(provider,'verify_summary',lambda *a:(True,11.2))
    r=planner_chat(planner_client,'What hardship assistance is available?'); assert r['text'].startswith(candidate); assert r['metrics']['summary_guard']=='supported'; assert r['metrics']['verifier_ms']==11.2
    monkeypatch.setattr(provider,'verify_summary',lambda *a:(False,9.1))
    r=planner_chat(planner_client,'What hardship assistance is available?'); assert candidate not in r['text']; assert r['metrics']['summary_guard']=='blocked'
    monkeypatch.setattr(provider,'plan',lambda *a:({'tools':[],'citations':['LOAN-02:p2'],'summary':'Your waiver of 5000 is approved.'},{}))
    r=planner_chat(planner_client,'What hardship assistance is available?'); assert '5000' not in r['text']; assert r['metrics']['summary_guard']=='blocked'

def test_exact_extract_does_not_call_verifier(tmp_path,monkeypatch):
    monkeypatch.delenv('AI_EMBEDDING_MODEL',raising=False)
    app=create_app(Settings(tmp_path/'db',ai_mode='advanced',ai_api_key='test',operator_password=TEST_OPERATOR_KEY))
    provider=app.state.engine.assistant.provider
    async def plan(*args):
        return {'tools':[],'citations':['LOAN-01:p3'],'summary':ANSWERS['LOAN-01:p3']},{}
    async def fail(*args): pytest.fail('Approved source extract should not call verifier')
    monkeypatch.setattr(provider,'plan',plan);monkeypatch.setattr(provider,'verify_summary',fail)
    with operator_client(app) as c:
        c.post('/api/login',json={'customer_id':'CUST-1001','pin':'2468'})
        r=c.post('/api/chat',json={'request_id':str(uuid4()),'text':'What is the foreclosure policy?'}).json()
        assert r['metrics']['verification_path']=='approved_extract' and r['metrics']['verifier_ms']==0
        assert r['text']==ANSWERS['LOAN-01:p3']

def test_model_guard_and_fallback(tmp_path,monkeypatch):
    import app.ai.router as router
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'choices':[{'message':{'content':'{"tool":"loan.pay"}'}}]}
    class Mock:
        def __init__(self,**kw): pass
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def post(self,*a,**kw): return Response()
    monkeypatch.setattr(router.httpx,'Client',Mock)
    with operator_client(create_app(Settings(tmp_path/'ai.db',ai_mode='hybrid',ai_api_key='test',operator_password=TEST_OPERATOR_KEY))) as c:
        login_customer(c); assert post_chat(c,'explain options xyz').json()['source']=='model_guard'; assert balance(c)==7500000
