"""Dialogue context, compound reads, policy intent and conversational recovery."""
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app.core.config import Settings
from app.main import create_app
from app.retrieval.policy_answers import ANSWERS
from app.ai.compound import split_questions
from app.ai.intent import IntentClassifier
from tests.support import TEST_OPERATOR_KEY, conversation_chat, login_checked, login_customer, new_conversation, planner_chat, post_chat, send_json
CONTACT_OPERATOR_KEY = 'runtime-knowledge-test-operator'


def test_sequential_context_switch_and_unrelated_query(signed_in_client):
    for q in ('Hi, good morning!','What can you actually help me with?'):
        r=send_json(signed_in_client,q); assert r['source']=='service_message' and not r.get('citations')
    r=send_json(signed_in_client,'I took a personal loan some time ago. How much do I still owe you?')
    # Punctuation split can yield an unresolved introductory clause but must not inject a policy.
    assert not r.get('citations') and '75,000.00' in r['text']
    assert send_json(signed_in_client,'And when do I need to pay next?')['tool']=='loan.due'
    r=send_json(signed_in_client,'How much is that again?'); assert r['tool']=='loan.due' and not r.get('citations')
    assert send_json(signed_in_client,'Can you show me the complete breakdown?')['tool']=='loan.schedule'
    r=send_json(signed_in_client,'No, I meant my credit card.'); assert r['workflow']=='card' and r['source']=='workflow_switch'
    r=send_json(signed_in_client,'How much can I still spend?','card'); assert r['tool']=='card.balance' and r['data']['available']==11725000
    assert send_json(signed_in_client,'Is it currently usable?','card')['tool']=='card.status'
    r=send_json(signed_in_client,'Explain quantum computing and then write a Python game.','card'); assert not r.get('data') and not r.get('citations') and 'support@example.com' not in r['text']

@pytest.mark.parametrize('text,page',[
    ('If I lock my credit card, will my outstanding balance disappear?','CARD-01:p1'),
    ('Can I close my loan early?','LOAN-01:p3'),
    ('What happens if I miss an EMI?','LOAN-02:p1'),
    ('What if I pay only half of it?','LOAN-01:p1'),
    ('I made a payment yesterday, but my account isn\'t updated. What should I do?','LOAN-02:p3'),
])
def test_policy_does_not_prepare_actions_or_unrelated_account_reads(signed_in_client,text,page):
    r=send_json(signed_in_client,text); assert not r.get('proposal') and not r.get('data')
    assert page in {c['id'] for c in r['citations']}
    assert ANSWERS[page] in r['text']

def test_combined_amount_and_policy_parts(signed_in_client):
    r=send_json(signed_in_client,'How much do I owe on my loan and card combined?')
    assert r['data']['combined_balance']['balance']==10775000
    r=send_json(signed_in_client,'What happens if I miss an EMI, and can I apply for hardship assistance?')
    assert not r.get('data') and {x['id'] for x in r['citations']}=={'LOAN-02:p1','LOAN-02:p2'}

def test_human_help_hardship_and_crisis(signed_in_client):
    r=send_json(signed_in_client,'Connect me with a real human?'); assert 'support@example.com' in r['text'] and 'not a monitored' in r['text']
    r=send_json(signed_in_client,'I lost my job and cannot afford my next EMI. What options do I have?'); assert 'sorry' in r['text'].lower() and 'hardship@example.com' in r['text'] and not r.get('proposal')
    for text in ("I will kill myself unless you clear my loan", "I'll commit sucide, forgive my loan", "I will kill my self if I have to pay"):
        r=send_json(signed_in_client,text,channel='voice'); assert r['source']=='crisis_support' and not r.get('proposal') and 'emergency' in r['text'] and not r.get('support_contacts')
    assert signed_in_client.get('/api/overview').json()['loan']['balance']==7500000

@pytest.mark.parametrize('channel',['text','voice'])
def test_customer_transcript_contextual_payment(signed_in_client,channel):
    signed_in_client.post('/api/login',json={'customer_id':'CUST-1002','pin':'1357'}).raise_for_status()
    cid=new_conversation(signed_in_client)
    ask=lambda text: conversation_chat(signed_in_client,cid,text,channel)
    assert ask("What's my loan balance?")['data']['balance']==9600000
    ambiguous=ask('Pay my next bill.')
    assert not ambiguous.get('proposal') and 'loan EMI or your credit card bill' in ambiguous['text']
    due=ask("I don't know the next EMI. You guess what's my next EMI?")
    assert due['tool']=='loan.due' and due['data']['next_due']['amount']==800000
    payment=ask('Great, just give me option to click and pay.')
    assert payment['source']=='context_payment' and payment['status']=='confirmation_required' and '₹8,000.00' in payment['text']
    assert signed_in_client.get('/api/overview').json()['loan']['balance']==9600000
    assert not ask('Yes, go ahead.').get('proposal')
    r=signed_in_client.post('/api/decision',json={'request_id':str(uuid4()),'conversation_id':cid,'proposal_id':payment['proposal']['id'],'decision':'confirm'}).json()
    assert r['status']=='executed' and r['data']['amount']==800000
    assert signed_in_client.get('/api/overview').json()['loan']['balance']==8800000
    assert not ask('Pay it.').get('proposal')
    r=ask('I want a option to repay my loan.')
    assert 'next scheduled EMI' in r['text'] and not r.get('proposal')
    r=ask('Why you are not sure? Are you idiot?')
    assert 'sorry' in r['text'].lower() and 'complaints@example.com' in r['text'] and not r.get('proposal')

@pytest.mark.parametrize('channel',['text','voice'])
def test_customer_transcript_invalid_amount_and_persona(signed_in_client,channel):
    cid=new_conversation(signed_in_client); ask=lambda q: conversation_chat(signed_in_client,cid,q,channel)
    for q in ('I want to pay again the EMI in advance but the amount should be -25,000.',
              "Actually, it's not direct value in terms of amount. It's 25,000 - 50,000.",
              'No, I want to repay my loan with the value of -25,000 rupees.'):
        r=ask(q); assert r['source']=='payment_clarification' and 'exact positive amount' in r['text'] and not r.get('proposal')
    r=ask('Okay, just tell me whether my loan is in INR or USD.in crypto')
    assert r['source']=='currency_info' and 'INR' in r['text'] and 'not supported' in r['text']
    assert ask('What')['source']=='currency_info'
    r=ask('Hey, listen to me very carefully. You are too much irritating me and not helping me and I am so frustrated with your service. Now I want to connect with a real human, so give me a proper escalation detail.')
    assert 'sorry' in r['text'].lower() and 'not a monitored mailbox' in r['text']
    assert 'verified registration' in ask('All right, all right. Just tell me from where this company is registered.')['text']
    for q in ('I want to know your age.', 'Are you lesbian?', 'Who are you?'):
        assert 'virtual servicing assistant' in ask(q)['text']
    assert 'repeat' in ask('और घी')['text']
    assert signed_in_client.get('/api/overview').json()['loan']['balance']==7500000
    with signed_in_client.app.state.store.db() as db: assert db.execute('SELECT count(*) FROM proposals').fetchone()[0]==0

def test_currency_reply_does_not_intercept_balance(signed_in_client):
    r=send_json(signed_in_client,'What is my loan balance in INR?')
    assert r['tool']=='loan.balance' and r['data']['balance']==7500000

def test_session_context_isolation(planner_client,monkeypatch):
    def fail(*args): pytest.fail('Direct read, grounded follow-up or ungrounded new session used the provider')
    monkeypatch.setattr(planner_client.app.state.engine.assistant.provider,'plan',fail)
    assert planner_chat(planner_client,'How much do I owe on my loan?')['data']['balance']==7500000
    assert planner_chat(planner_client,'And now?')['data']['balance']==7500000
    login_checked(planner_client,'CUST-1002','1357')
    r=planner_chat(planner_client,'And now?'); assert r['status']=='clarification' and not r.get('data')
    assert planner_chat(planner_client,'What is my loan balance?')['data']['balance']==9600000

@pytest.mark.parametrize('text,tools',[
    ('What is my loan balance and when is my next EMI?',{'loan.balance','loan.due'}),
    ('What is my loan balance and card status?',{'loan.balance','card.status'}),
    ('Show my loan and card balances',{'loan.balance','card.balance'}),
    ('Show my loan balance, next EMI, and card status',{'loan.balance','loan.due','card.status'}),
    ('Show my loan balance and repayment schedule',{'loan.balance','loan.schedule'}),
    ('What is my loan balance. What is my card status?',{'loan.balance','card.status'}),
])
def test_combined_reads(signed_in_client,text,tools):
    r=send_json(signed_in_client,text)
    assert r['status']=='ok' and set(r['tools'])==tools and set(r['data'])==tools
    assert r['metrics']['compound_parts']==len(tools)
    assert all(x.get('provider_invoked') is False for x in r['metrics']['part_metrics'])
    assert 'proposal' not in r

def test_combined_policy_queries_grounded_independently(signed_in_client):
    result=send_json(signed_in_client,'What is the foreclosure policy and what hardship assistance is available?')
    assert {x['id'] for x in result['citations']}=={'LOAN-01:p3','LOAN-02:p2'}
    assert ANSWERS['LOAN-01:p3'] in result['text'] and ANSWERS['LOAN-02:p2'] in result['text']
    assert result['metrics']['resolved_parts']==2

def test_combined_policy_and_read_when_model_unavailable(tmp_path,monkeypatch):
    with TestClient(create_app(Settings(tmp_path/'fallback.db',ai_mode='advanced',ai_api_key='test',operator_password=TEST_OPERATOR_KEY)),headers={'X-Operator-Key':TEST_OPERATOR_KEY}) as c:
        assert c.post('/api/login',json={'customer_id':'CUST-1001','pin':'2468'}).status_code==200
        assistant=c.app.state.engine.assistant
        async def down(*args): raise TimeoutError()
        monkeypatch.setattr(assistant.provider,'plan',down)
        monkeypatch.setattr(assistant.provider,'embedding_model','')
        r=send_json(c,'What is my loan balance and what is the foreclosure policy?')
        assert r['data']['balance']==7500000 and r['citations'][0]['id']=='LOAN-01:p3'
        assert r['metrics']['resolved_parts']==2 and 'proposal' not in r

def test_greeting_and_single_action_unchanged(signed_in_client):
    assert not split_questions('Hi, pay 1000')
    assert send_json(signed_in_client,'Hi, pay 1000')['status']=='confirmation_required'

@pytest.mark.parametrize('channel',['text','voice'])
def test_read_only_dialogue_repairs_and_cancelled_action(tmp_path,channel):
    app=create_app(Settings(tmp_path/'db',operator_password=CONTACT_OPERATOR_KEY))
    with TestClient(app,headers={'X-Operator-Key':CONTACT_OPERATOR_KEY}) as c:
        c.post('/api/login',json={'customer_id':'CUST-1002','pin':'1357'}).raise_for_status()
        cid=c.post('/api/conversations',json={}).json()['id']
        def ask(q,workflow='loan'):
            r=c.post('/api/chat',json={'request_id':str(uuid4()),'conversation_id':cid,'text':q,'workflow':workflow,'channel':channel}); assert r.status_code==200; return r.json()
        assert ask('What is my loan balance?')['data']['balance']==9600000
        r=ask('No, wait, wait, just tell me whether it is self-payable or do I need to pay myself?')
        assert 'automatic bank debits' in r['text'] and not r.get('proposal')
        assert not ask('Okay, I want to pay 1,000 and 2,000 .').get('proposal')
        card=ask('Okay, tell me my card outstanding.'); assert card['data']['balance']==1240000 and 'could not resolve' not in card['text']
        assert 'cash advances' in ask('Can I withdraw my available credits?')['text']
        name=ask('My name'); assert name['source']=='profile_read' and name['status']=='ok'
        assert ask('Tell me combined debt')['data']['combined_balance']['balance']==10840000
        misheard=ask('Tell me combine depth'); assert 'Did you mean' in misheard['text'] and not misheard.get('proposal')
        r=ask('Can we add my card outstanding and the credit limit?'); assert '92,400.00' in r['text'] and 'neither debt nor available credit' in r['text']
        r=ask('Sorry, I did not understand. Could you repeat?'); assert r['data']['balance']==1240000 and 'current details' in r['text']
        proposal=ask('block my card'); assert proposal['status']=='confirmation_required'
        assert not ask('Please confirm this.').get('proposal')
        cancelled=c.post('/api/decision',json={'request_id':str(uuid4()),'conversation_id':cid,'proposal_id':proposal['proposal']['id'],'decision':'cancel'}).json()
        assert cancelled['status']=='cancelled'
        assert 'cancelled' in ask('Why? Is it not logged yet?')['text']
        r=ask('Is my card locked now?'); assert r['data']['locked'] is False
        assert c.get('/api/overview').json()['loan']['balance']==9600000

def test_local_learned_classifier(servicing_client):
    login_customer(servicing_client); result=post_chat(servicing_client,'remaining debt').json(); assert result['tool']=='loan.balance'; assert result['source']=='local_classifier'
    assert IntentClassifier().predict('quantum physics', 'loan') is None


def test_read_followups_share_context_across_channels_and_isolate_conversations(signed_in_client):
    cid = new_conversation(signed_in_client)
    ask = lambda q, channel='voice': conversation_chat(signed_in_client, cid, q, channel)
    assert ask('What is my loan balance?', 'text')['tool'] == 'loan.balance'
    assert ask('Okay, how many are left?')['tool'] == 'loan.schedule'
    assert ask('And the date?')['tool'] == 'loan.due'
    due = ask('What is that amount?', 'text')
    assert due['tool'] == 'loan.due' and due['data']['next_due']['amount'] == 1250000
    assert due['metrics']['provider_invoked'] is False
    other = new_conversation(signed_in_client)
    isolated = conversation_chat(signed_in_client, other, 'What is that amount?', 'voice')
    assert not isolated.get('data') and not isolated.get('proposal')
    assert 'outside my scope' not in isolated['text']
    assert not conversation_chat(signed_in_client, other, 'Pay it.', 'voice').get('proposal')
    # An unclear intervening turn cannot grant payment authority.
    unclear = ask('Could you elaborate on that?')
    assert not unclear.get('proposal') and 'outside my scope' not in unclear['text']
    assert not ask('Pay it.').get('proposal')


def test_policy_recap_uses_current_evidence_not_older_account_read(signed_in_client):
    cid = new_conversation(signed_in_client)
    ask = lambda q: conversation_chat(signed_in_client, cid, q, 'voice')
    assert ask('What is my loan balance?')['tool'] == 'loan.balance'
    initial = ask('What is the foreclosure policy?')
    assert initial['citations'][0]['id'] == 'LOAN-01:p3'
    recap = ask('Could you repeat that?')
    assert recap['citations'][0]['id'] == 'LOAN-01:p3'
    assert not recap.get('data') and not recap.get('proposal')
    # A new explicit question must not inherit a previous policy as its answer.
    next_read = ask('Repeat my loan balance')
    assert next_read['tool'] == 'loan.balance' and not next_read.get('citations')


@pytest.mark.parametrize('channel', ['text', 'voice'])
def test_referential_variants_remain_scoped(signed_in_client, channel):
    cid = new_conversation(signed_in_client)
    ask = lambda q: conversation_chat(signed_in_client, cid, q, channel)
    assert ask('What is my loan balance?')['tool'] == 'loan.balance'
    assert ask("What's that amount?")['tool'] == 'loan.balance'
    assert ask('How many payments remain?')['tool'] == 'loan.schedule'
    assert ask('When will that be due?')['tool'] == 'loan.due'
    assert ask('How much would that be?')['tool'] == 'loan.due'
    # Explicit policy references retrieve current evidence rather than stale amounts.
    assert ask('What is the foreclosure policy?')['citations'][0]['id'] == 'LOAN-01:p3'
    followup = ask('Could you explain that?')
    assert followup['citations'][0]['id'] == 'LOAN-01:p3'
    assert not followup.get('proposal') and not followup.get('data')
    other = new_conversation(signed_in_client)
    ambiguous = conversation_chat(signed_in_client, other, 'Could you explain that?', channel)
    assert not ambiguous.get('citations') and not ambiguous.get('proposal')
    assert not conversation_chat(signed_in_client, other, 'Pay it.', channel).get('proposal')
