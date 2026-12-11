"""Customer-private conversation index. Never shared with Redis or hosted models."""
import json
import time
from uuid import uuid4
from app.security.privacy import project_query, SENSITIVE
from app.security.guardrails import input_gate
from fastapi import HTTPException

MAX_CONVERSATIONS = 10
MAX_TURNS = 50


def require_conversation(c, ctx):
    cid = ctx.get('conversation_id')
    if cid and not c.execute('SELECT id FROM conversations WHERE id=? AND customer_id=?', (cid, ctx['cid'])).fetchone():
        raise HTTPException(404, 'Conversation not found.')


def list_conversations(store, ctx):
    with store.db() as c:
        rows = c.execute('SELECT id,title,updated FROM conversations WHERE customer_id=? ORDER BY updated DESC,id DESC LIMIT 10', (ctx['cid'],)).fetchall()
        return [dict(r) for r in rows]


def create_conversation(store, ctx):
    with store.db(True) as c:
        store.lock_customer(c, ctx['cid'])
        from app.servicing.engine import Engine
        Engine.verify_session(c, ctx)
        cid = uuid4().hex
        c.execute('INSERT INTO conversations VALUES(?,?,?,?)', (cid, ctx['cid'], 'New conversation', time.time()))
        rows = c.execute('SELECT id FROM conversations WHERE customer_id=? ORDER BY updated DESC,id DESC', (ctx['cid'],)).fetchall()
        for row in rows[MAX_CONVERSATIONS:]:
            c.execute('DELETE FROM conversations WHERE id=? AND customer_id=?', (row['id'],ctx['cid']))
    return {'id':cid, 'title':'New conversation'}


def read_conversation(store, ctx, cid):
    with store.db() as c:
        require_conversation(c, {**ctx,'conversation_id':cid})
        rows = c.execute('SELECT h.question,t.response,h.created FROM conversation_turns h JOIN turns t ON t.session_id=h.session_id AND t.request_id=h.request_id WHERE h.conversation_id=? ORDER BY h.created DESC,h.request_id DESC LIMIT 50', (cid,)).fetchall()
    # Historical messages are text snapshots, not live balances or executable proposals.
    return [{'question':r['question'], 'text':json.loads(r['response']).get('text',''), 'created':r['created']} for r in reversed(rows)]


def saved_question(text):
    from app.ai.conversation import CRISIS_PATTERN
    if not text or SENSITIVE.search(text) or input_gate(text) or CRISIS_PATTERN.search(text): return 'Message withheld for privacy'
    # Only approved servicing vocabulary. No raw prompts, personal identifiers or amounts.
    return project_query(text) or 'Conversation message'


def save_turn(c, ctx, rid, result):
    cid = ctx.get('conversation_id')
    if not cid: return
    require_conversation(c, ctx)
    question = saved_question(ctx.get('history_question',''))
    now = time.time()
    c.execute('INSERT INTO conversation_turns VALUES(?,?,?,?,?,?)', (cid,ctx['sid'],rid,question,(result.get('proposal') or {}).get('id'),now))
    title = (question[:56] if question != 'Message withheld for privacy' else 'Servicing conversation')
    c.execute("UPDATE conversations SET updated=?,title=CASE WHEN title='New conversation' THEN ? ELSE title END WHERE id=? AND customer_id=?", (now,title,cid,ctx['cid']))
    rows = c.execute('SELECT session_id,request_id FROM conversation_turns WHERE conversation_id=? ORDER BY created DESC,request_id DESC', (cid,)).fetchall()
    for row in rows[MAX_TURNS:]:
        c.execute('DELETE FROM conversation_turns WHERE session_id=? AND request_id=?', (row['session_id'],row['request_id']))
