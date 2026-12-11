"""SQLite persistence and mock enterprise adapters. Integer minor units throughout."""
import sqlite3, secrets, hashlib, json, time, hmac
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

SCHEMA = '''
CREATE TABLE IF NOT EXISTS customers(id TEXT PRIMARY KEY, name TEXT NOT NULL, pin_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS loans(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), label TEXT NOT NULL, balance INTEGER NOT NULL CHECK(balance>=0));
CREATE TABLE IF NOT EXISTS installments(id INTEGER PRIMARY KEY, loan_id TEXT NOT NULL REFERENCES loans(id), due_date TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0), paid INTEGER NOT NULL DEFAULT 0 CHECK(paid>=0 AND paid<=amount));
CREATE TABLE IF NOT EXISTS cards(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), label TEXT NOT NULL, credit_limit INTEGER NOT NULL, balance INTEGER NOT NULL, locked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, session_id TEXT NOT NULL, tool TEXT NOT NULL, payload TEXT NOT NULL, summary TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending', result TEXT);
CREATE TABLE IF NOT EXISTS payments(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, loan_id TEXT NOT NULL, amount INTEGER NOT NULL, created REAL NOT NULL, proposal_id TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS service_requests(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, workflow TEXT NOT NULL, account_id TEXT NOT NULL, kind TEXT NOT NULL, created REAL NOT NULL, proposal_id TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, customer_id TEXT NOT NULL, session_id TEXT NOT NULL, trace_id TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS turns(session_id TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(session_id, request_id));
CREATE INDEX IF NOT EXISTS ix_audit_customer ON audit(customer_id, created DESC);
CREATE INDEX IF NOT EXISTS ix_proposals_session ON proposals(session_id, state);
'''

# Version 2: private customer conversations and durable, shared abuse counters.
SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), title TEXT NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_conversations_customer ON conversations(customer_id, updated DESC);
CREATE TABLE IF NOT EXISTS conversation_turns(conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, session_id TEXT NOT NULL, request_id TEXT NOT NULL, question TEXT NOT NULL, proposal_id TEXT, created REAL NOT NULL, PRIMARY KEY(session_id, request_id));
CREATE INDEX IF NOT EXISTS ix_conversation_turns ON conversation_turns(conversation_id, created);
CREATE TABLE IF NOT EXISTS rate_windows(key TEXT PRIMARY KEY, hits INTEGER NOT NULL, expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_rate_expiry ON rate_windows(expires);
"""

def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def pin_hash(customer_id, pin):
    # Synthetic demo credentials only. Production delegates to an IdP.
    return hashlib.pbkdf2_hmac('sha256', pin.encode(), ('bitfia-demo:'+customer_id).encode(), 120_000).hex()
def money(n):
    sign='-' if n<0 else ''; whole,minor=divmod(abs(n),100)
    return f'{sign}₹{whole:,}.{minor:02d}'
def ident(prefix): return f'{prefix}-{uuid4().hex[:12].upper()}'

class DomainError(Exception): pass

class Store:
    def __init__(self, path: Path): self.path = path
    def connect(self):
        c = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=5000')
        return c
    @contextmanager
    def db(self, write=False):
        c = self.connect()
        try:
            if write: c.execute('BEGIN IMMEDIATE')
            yield c
            if write: c.commit()
        except Exception:
            if write: c.rollback()
            raise
        finally: c.close()
    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.execute('PRAGMA journal_mode=WAL'); c.executescript(SCHEMA + SCHEMA_V2)
        with self.db(True) as c:
            self.seed(c)
    @staticmethod
    def seed(c):
        if c.execute('SELECT 1 FROM customers LIMIT 1').fetchone(): return
        for cid,name,pin,emi,count,limit,balance in [
            ('CUST-1001','Aarav Sharma','2468',1250000,6,15000000,3275000),
            ('CUST-1002','Meera Iyer','1357',800000,12,8000000,1240000)]:
            c.execute('INSERT INTO customers VALUES(?,?,?)',(cid,name,pin_hash(cid,pin)))
            lid='LN-'+cid[-4:]; card='CC-'+cid[-4:]
            c.execute('INSERT INTO loans VALUES(?,?,?,?)',(lid,cid,'Personal loan',emi*count))
            # Synthetic due dates, stable after initialization. Not an interest calculator.
            for i in range(count):
                c.execute('INSERT INTO installments(loan_id,due_date,amount) VALUES(?,?,?)',(lid,(date.today()+timedelta(days=7+30*i)).isoformat(),emi))
            c.execute('INSERT INTO cards VALUES(?,?,?,?,?,0)',(card,cid,'Platinum credit card',limit,balance))
    def close(self): pass
    @staticmethod
    def lock_customer(c,cid): pass
    def authenticate(self,cid,pin):
        with self.db() as c: row=c.execute('SELECT * FROM customers WHERE id=?',(cid,)).fetchone()
        candidate=pin_hash(cid,pin)
        if not row or not hmac.compare_digest(row['pin_hash'],candidate): return None
        token=secrets.token_urlsafe(32); sid=digest(token)
        with self.db(True) as c:
            self.lock_customer(c,cid)
            c.execute('DELETE FROM sessions WHERE expires<? AND customer_id=?',(time.time(),cid))
            c.execute('INSERT INTO sessions VALUES(?,?,?)',(sid,cid,time.time()+8*3600))
        return token
    def session(self,token):
        if not token: return None
        with self.db() as c:
            r=c.execute('SELECT s.token_hash AS sid, s.customer_id AS cid, c.name FROM sessions s JOIN customers c ON c.id=s.customer_id WHERE token_hash=? AND expires>?',(digest(token),time.time())).fetchone()
            return dict(r) if r else None
    def logout(self,sid):
        with self.db(True) as c:
            c.execute('DELETE FROM sessions WHERE token_hash=?',(sid,))
            c.execute("UPDATE proposals SET state='cancelled' WHERE session_id=? AND state='pending'",(sid,))
    @staticmethod
    def loan(c,cid):
        r=c.execute('SELECT * FROM loans WHERE customer_id=?',(cid,)).fetchone()
        if not r: raise DomainError('No loan is available for this customer.')
        return dict(r)
    @staticmethod
    def card(c,cid):
        r=c.execute('SELECT * FROM cards WHERE customer_id=?',(cid,)).fetchone()
        if not r: raise DomainError('No card is available for this customer.')
        return dict(r)
    @staticmethod
    def schedule(c,lid):
        return [dict(r) for r in c.execute('SELECT due_date,amount,paid FROM installments WHERE loan_id=? ORDER BY due_date,id',(lid,))]
    def overview(self,cid):
        with self.db() as c:
            loan=self.loan(c,cid); card=self.card(c,cid); schedule=self.schedule(c,loan['id'])
            nxt=next((r for r in schedule if r['paid']<r['amount']),None)
            return {'loan':{'id':loan['id'],'label':loan['label'],'balance':loan['balance'],'next_due':nxt},
                    'card':{'id':card['id'],'label':card['label'],'balance':card['balance'],'credit_limit':card['credit_limit'],'locked':bool(card['locked'])}}
    @staticmethod
    def audit(c,ctx,trace,event,detail):
        c.execute('INSERT INTO audit(customer_id,session_id,trace_id,event,detail,created) VALUES(?,?,?,?,?,?)',
                  (ctx['cid'],ctx['sid'],trace,event,json.dumps(detail,separators=(',',':')),time.time()))
    def activity(self,ctx):
        with self.db() as c:
            rows=c.execute('SELECT trace_id,event,detail,created FROM audit WHERE customer_id=? AND session_id=? ORDER BY id DESC LIMIT 50',(ctx['cid'],ctx['sid'])).fetchall()
            return [{**dict(r),'detail':json.loads(r['detail'])} for r in rows]
    def pending(self,c,ctx,pid):
        r=c.execute('SELECT * FROM proposals WHERE id=? AND customer_id=? AND session_id=?',(pid,ctx['cid'],ctx['sid'])).fetchone()
        if not r: raise DomainError('This confirmation is not available in your session.')
        return dict(r)
