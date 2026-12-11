import time
from app.core.contracts import Tool
from app.infrastructure.store import Store, DomainError, money, ident
from app.servicing.workflows.shared import statement_prepare, statement_execute

def balance(c,ctx,args):
    a=Store.loan(c,ctx['cid'])
    return {'text':f'Your outstanding loan balance is {money(a["balance"])} for {a["id"]}. This is the remaining scheduled amount.', 'data':{'account':a['id'],'balance':a['balance']}}
def due(c,ctx,args):
    a=Store.loan(c,ctx['cid']); rows=Store.schedule(c,a['id']); nxt=next((r for r in rows if r['paid']<r['amount']),None)
    if not nxt: return {'text':'Your loan has no remaining scheduled instalments.','data':{'account':a['id']}}
    return {'text':f'Your next instalment is {money(nxt["amount"]-nxt["paid"])} due on {nxt["due_date"]}.','data':{'account':a['id'],'next_due':nxt}}
def schedule(c,ctx,args):
    a=Store.loan(c,ctx['cid']); rows=Store.schedule(c,a['id']); remaining=[r for r in rows if r['paid']<r['amount']]
    return {'text':f'You have {len(remaining)} remaining instalment(s), totalling {money(a["balance"])}. Here is your repayment schedule.','data':{'schedule':rows,'account':a['id']}}
def pay_prepare(c,ctx,args):
    a=Store.loan(c,ctx['cid']); amount=args.get('amount')
    if args.get('next_due'):
        nxt=next((r for r in Store.schedule(c,a['id']) if r['paid']<r['amount']),None)
        amount=nxt['amount']-nxt['paid'] if nxt else 0
    if type(amount) is not int or amount<=0: raise DomainError('Please specify a positive payment amount in rupees, for example: pay ₹2,000, or pay next EMI.')
    if amount>a['balance']: raise DomainError(f'Payment exceeds your outstanding scheduled balance of {money(a["balance"])}.')
    return {'payload':{'loan_id':a['id'],'amount':amount},'summary':f'Record a payment of {money(amount)} to loan {a["id"]}.'}
def pay_execute(c,ctx,payload,pid):
    a=Store.loan(c,ctx['cid']); amount=payload['amount']
    if a['id']!=payload['loan_id'] or type(amount) is not int or amount<=0 or amount>a['balance']:
        raise DomainError('The loan balance has changed. Please request a new payment.')
    left=amount
    for row in c.execute('SELECT id,amount,paid FROM installments WHERE loan_id=? AND paid<amount ORDER BY due_date,id',(a['id'],)).fetchall():
        applied=min(left,row['amount']-row['paid']); c.execute('UPDATE installments SET paid=paid+? WHERE id=?',(applied,row['id'])); left-=applied
        if left==0: break
    if left: raise DomainError('Loan schedule and balance disagree; payment was not applied.')
    ref=ident('PAY'); c.execute('UPDATE loans SET balance=balance-? WHERE id=?',(amount,a['id']))
    c.execute('INSERT INTO payments VALUES(?,?,?,?,?,?)',(ref,ctx['cid'],a['id'],amount,time.time(),pid))
    return {'text':f'Payment of {money(amount)} recorded. Reference: {ref}. Remaining scheduled balance: {money(a["balance"]-amount)}. No funds were transferred.','data':{'reference':ref,'amount':amount,'balance':a['balance']-amount}}

TOOLS=[Tool('loan.balance','loan','Outstanding loan balance',balance),Tool('loan.due','loan','Next EMI amount or due date',due),Tool('loan.schedule','loan','Repayment schedule or remaining instalments',schedule),Tool('loan.pay','loan','Prepare a loan payment record',pay_prepare,pay_execute),Tool('loan.statement','loan','Request loan statement',statement_prepare('loan'),statement_execute)]
