from app.core.contracts import Tool
from app.infrastructure.store import Store, DomainError, money, ident
from app.servicing.workflows.shared import statement_prepare, statement_execute

def balance(c,ctx,args):
    a=Store.card(c,ctx['cid']); available=a['credit_limit']-a['balance']
    text=f'Your card outstanding balance is {money(a["balance"])}. Your credit limit is {money(a["credit_limit"])} and available credit is {money(available)}.'
    if args.get('explain_sum') is True:
        text+=f' Adding those two figures gives {money(a["balance"]+a["credit_limit"])} mathematically, but it is neither debt nor available credit. Available credit is the limit minus the outstanding balance.'
    return {'text':text,'data':{'account':a['id'],'balance':a['balance'],'available':available,'limit':a['credit_limit']}}
def status(c,ctx,args):
    a=Store.card(c,ctx['cid']); return {'text':f'Your card {a["id"]} is currently {"locked" if a["locked"] else "active"}.','data':{'locked':bool(a['locked'])}}
def prepare(locked):
    def f(c,ctx,args):
        a=Store.card(c,ctx['cid'])
        if bool(a['locked'])==locked: raise DomainError(f'Your card is already {"locked" if locked else "active"}.')
        return {'payload':{'card_id':a['id'],'locked':locked},'summary':f'{"Lock" if locked else "Unlock"} credit card {a["id"]}.'}
    return f
def execute(c,ctx,payload,pid):
    a=Store.card(c,ctx['cid'])
    if a['id']!=payload['card_id']: raise DomainError('Card changed; request a new confirmation.')
    c.execute('UPDATE cards SET locked=? WHERE id=?',(int(payload['locked']),a['id']))
    return {'text':f'Your card {a["id"]} is now {"locked" if payload["locked"] else "active"} in this workspace. Reference: {pid}.','data':{'locked':payload['locked'],'reference':pid}}
TOOLS=[Tool('card.balance','card','Credit card balance, limit or available credit',balance),Tool('card.status','card','Current card lock status',status),Tool('card.lock','card','Lock or freeze a credit card',prepare(True),execute),Tool('card.unlock','card','Unlock or unfreeze a credit card',prepare(False),execute),Tool('card.statement','card','Request credit card statement',statement_prepare('card'),statement_execute)]
