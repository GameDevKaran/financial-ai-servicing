"""Cross-workflow enterprise service-request adapter."""
import time
from app.infrastructure.store import Store, ident, DomainError

def statement_prepare(workflow):
    def prepare(c,ctx,args):
        account=(Store.loan if workflow=='loan' else Store.card)(c,ctx['cid'])
        return {'payload':{'workflow':workflow,'account_id':account['id']},'summary':f'Request a {workflow} statement for {account["id"]}.'}
    return prepare

def statement_execute(c,ctx,payload,pid):
    workflow=payload['workflow']
    account=(Store.loan if workflow=='loan' else Store.card)(c,ctx['cid'])
    if account['id']!=payload['account_id']: raise DomainError('Account changed; request a new confirmation.')
    ref=ident('SR')
    c.execute('INSERT INTO service_requests VALUES(?,?,?,?,?,?,?)',(ref,ctx['cid'],workflow,account['id'],'statement',time.time(),pid))
    return {'text':f'Your {workflow} statement request has been recorded. Reference: {ref}. A statement has not been sent by email.', 'data':{'reference':ref,'status':'recorded','workflow':workflow}}
