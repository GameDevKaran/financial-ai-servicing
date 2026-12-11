"""Exercise the running Compose deployment, not a substitute in-memory stack."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import statistics
import time
from uuid import uuid4
import httpx


def require(condition, reason):
    if not condition: raise AssertionError(reason)


def send(client, text, workflow='loan'):
    r = client.post('/api/chat', json={'request_id':str(uuid4()),'text':text,'workflow':workflow,'channel':'text'})
    r.raise_for_status()
    return r.json()


def login(client, cid, pin):
    client.post('/api/login',json={'customer_id':cid,'pin':pin}).raise_for_status()


def percentiles(samples):
    ordered = sorted(samples)
    return {'samples':len(ordered),'p50_ms':round(statistics.median(ordered),3),'p95_ms':round(ordered[math.ceil(.95*len(ordered))-1],3),'p99_ms':round(ordered[math.ceil(.99*len(ordered))-1],3)}


def verify(args):
    report = {'kind':'running Compose infrastructure, live HTTP','recorded_utc':datetime.now(timezone.utc).isoformat(),'checks':{},'limitations':['Only two synthetic customers. No distributed cluster or production SLA.','Default load experiment exercises account reads; optional --ai-requests adds a small live AI experiment.']}
    def check(name, fn, accept=None):
        t=time.perf_counter()
        try:
            result = fn()
            status = 'pass' if accept is None or accept(result) else 'fail'
            report['checks'][name] = {'status': status, 'result': result}
        except Exception as exc:
            report['checks'][name]={'status':'fail','error':type(exc).__name__,'reason':str(exc) if isinstance(exc,AssertionError) else None}
        report['checks'][name]['elapsed_ms']=round((time.perf_counter()-t)*1000,3)
        print(name,report['checks'][name]['status'],flush=True)
    key = os.getenv('OPS_PASSWORD', '')
    if len(key) < 24: raise SystemExit('Configure OPS_PASSWORD before running operator verification')
    headers = {'X-Operator-Key': key}
    with httpx.Client(base_url=args.url,timeout=120,headers=headers) as a, httpx.Client(base_url=args.url,timeout=120,headers=headers) as b:
        def health():
            r=a.get('/api/health'); r.raise_for_status(); h=r.json()
            require((h['storage'],h['vector_store'],h['cache'])==('postgresql','qdrant','redis'),'Compose infrastructure not active')
            require(h['status']=='ok' and h['dependencies']['vector']=='available' and h['dependencies']['cache']=='available','Compose infrastructure degraded')
            require(a.get('/api/live').status_code==200 and a.get('/api/ready').status_code==200,'Health probes failed')
            return h
        check('infrastructure',health)
        def isolation():
            login(a,'CUST-1001','2468');login(b,'CUST-1002','1357')
            x=a.get('/api/overview');y=b.get('/api/overview');x.raise_for_status();y.raise_for_status()
            require(x.json()['loan']['id']!=y.json()['loan']['id'],'Customer isolation failed')
            return {'customer_isolation':True}
        check('postgres_customer_isolation',isolation)
        def compound():
            r=send(a,'Show my loan balance, next EMI, and card status')
            require(set(r.get('tools',[]))=={'loan.balance','loan.due','card.status'},'Compound read missing a workflow')
            require(r['metrics'].get('resolved_parts')==3 and not r.get('proposal'),'Compound read incomplete or unsafe')
            require(all(x.get('provider_invoked') is False for x in r['metrics']['part_metrics']),'Deterministic read invoked provider')
            blocked=send(a,'Show my balance and lock my card')
            require(blocked['status']=='clarification' and not blocked.get('proposal'),'Mixed action prepared a proposal')
            return {'read_tools':r['tools'],'resolved_parts':3,'roundtrip_backend_ms':r['metrics']['total_ms'],'compound_mutation_guard':True}
        check('compound_servicing',compound)
        def grounded():
            q='What is my outstanding loan balance and what is the foreclosure policy?'
            r=send(a,q);m=r['metrics']
            require(r['source']=='llm_planner','Model planner unavailable')
            require(m.get('retrieval_mode')=='hybrid_rrf' and m.get('vector_backend')=='qdrant','Qdrant hybrid retrieval unavailable')
            require('loan.balance' in r.get('tools',[]),'Account read missing')
            require(any(c['id']=='LOAN-01:p3' for c in r.get('citations',[])),'Policy citation missing')
            require(m.get('output_guard')=='pass','Output guard failed')
            s=send(b,q); require(s['source']=='llm_planner' and s['metrics'].get('output_guard')=='pass' and 'loan.balance' in s.get('tools',[]),'Second customer grounded turn failed')
            require(s['metrics'].get('retrieval_cache_hit'),'Repeated policy query did not hit cache')
            require(s.get('data',{}).get('account')!=r.get('data',{}).get('account'),'Customer data leaked across cache')
            return {'first_metrics':m,'second_metrics':s['metrics'],'account_isolation':True}
        check('live_qdrant_grounded_turn',grounded)
        if args.public_cache:
            def public_cache():
                q='What is the foreclosure policy?'
                first=send(a,q); second=send(b,q)
                require(first['text']==second['text'],'Public answer changed across sessions')
                require(second['source']=='public_answer_cache' and second['metrics'].get('answer_cache_hit') is True and second['metrics'].get('provider_invoked') is False,'Public answer cache not exercised (first answer must be an approved extract)')
                require(not second.get('tools') and not second.get('data') and second['metrics'].get('output_guard')=='pass','Cached response was not public or guarded')
                require(any(c['id']=='LOAN-01:p3' for c in second['citations']),'Public answer source mismatch')
                for text in ('Hello','Thank you','How are you?'):
                    reply=send(a,text)
                    require(reply['source']=='service_message' and reply['metrics'].get('provider_invoked') is False,'Service message invoked inference')
                private_a=send(a,'What is my loan balance?'); private_b=send(b,'What is my loan balance?')
                require(private_a['source']==private_b['source']=='account_read' and private_a['metrics'].get('provider_invoked') is False and private_b['metrics'].get('provider_invoked') is False,'Explicit account read invoked inference')
                require(private_a['data']['account']!=private_b['data']['account'],'Account scope mismatch')
                return {'first_metrics':first['metrics'],'second_metrics':second['metrics'],'cross_customer_public_only':True,'service_messages_without_inference':3,'direct_private_read_metrics':private_b['metrics']}
            check('public_answer_cache',public_cache)
        def load():
            def request(i):
                t=time.perf_counter(); r=(a if i%2==0 else b).get('/api/overview'); r.raise_for_status(); require('loan' in r.json(),'Missing account data');return (time.perf_counter()-t)*1000
            t=time.perf_counter()
            with ThreadPoolExecutor(max_workers=args.concurrency) as pool: values=list(pool.map(request,range(args.requests)))
            return {**percentiles(values),'concurrency':args.concurrency,'requests_per_second':round(len(values)/(time.perf_counter()-t),2),'endpoint':'GET /api/overview'}
        check('concurrent_account_reads',load)
        if args.ai_requests:
            def ai_load():
                # Distinct authenticated sessions avoid serializing all tests on one session.
                # Use read-only questions; actual provider quota applies.
                def run(i):
                    cid,pin=('CUST-1001','2468') if i%2==0 else ('CUST-1002','1357')
                    with httpx.Client(base_url=args.url,timeout=120,headers=headers) as c:
                        login(c,cid,pin); t=time.perf_counter(); result=send(c,'What is my outstanding loan balance and what is the foreclosure policy?'); elapsed=(time.perf_counter()-t)*1000
                        m=result['metrics']; return elapsed,result['source']=='llm_planner' and m.get('output_guard')=='pass' and 'loan.balance' in result.get('tools',[]) and any(c['id']=='LOAN-01:p3' for c in result.get('citations',[])) and m.get('summary_guard')=='supported',m.get('provider_status'),m.get('verification_path')
                t=time.perf_counter()
                with ThreadPoolExecutor(max_workers=min(args.concurrency,args.ai_requests,8)) as pool: rows=list(pool.map(run,range(args.ai_requests)))
                ok=sum(x[1] for x in rows)
                return {**percentiles([x[0] for x in rows]),'concurrency':min(args.concurrency,args.ai_requests,8),'successful_grounded_turns':ok,'fallback_or_invalid_turns':len(rows)-ok,'requests_per_second':round(len(rows)/(time.perf_counter()-t),2),'verification_paths':[x[3] for x in rows],'provider_statuses':[x[2] for x in rows]}
            check('concurrent_ai_turns', ai_load,
                  accept=lambda result: result['successful_grounded_turns'] == args.ai_requests)
            report['limitations'].append('Optional AI load is a small read-only live experiment; it is not a provider capacity benchmark.')
        if args.mutations:
            def confirm():
                before=a.get('/api/overview').json()['loan']['balance']
                require(before>=100,'Need at least one rupee of synthetic balance')
                r=send(a,'Pay 1');require(r['status']=='confirmation_required','Payment proposal not available');pid=r['proposal']['id']
                def decision(_):
                    r=a.post('/api/decision',json={'request_id':str(uuid4()),'proposal_id':pid,'decision':'confirm'});r.raise_for_status();return r.json()['status']
                with ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(decision,range(8)))
                require(results.count('executed')==1 and results.count('already_executed')==7,'Concurrent confirmation not idempotent')
                require(a.get('/api/overview').json()['loan']['balance']==before-100,'Financial ledger mismatch')
                return {'confirmed_once':True,'simulated_minor_units':100,'statuses':results}
            check('concurrent_confirmation',confirm)
    path=Path(args.out);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(report,indent=2),encoding='utf-8')
    return 0 if all(x['status']=='pass' for x in report['checks'].values()) else 1

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--url',default='http://127.0.0.1:8000');p.add_argument('--requests',type=int,default=100);p.add_argument('--concurrency',type=int,default=8);p.add_argument('--out',default='evidence/stack-verification.json');p.add_argument('--ai-requests',type=int,default=0,help='Optional 1–16 live AI turns, consumes provider quota');p.add_argument('--public-cache',action='store_true',help='Verify guarded cross-session public cache and service messages');p.add_argument('--mutations',action='store_true',help='Apply one simulated rupee payment to verify concurrent confirmations');args=p.parse_args()
    if not 0<=args.ai_requests<=16: p.error('Use 0–16 AI requests')
    if not 1<=args.concurrency<=32 or not 10<=args.requests<=10000: p.error('Use concurrency 1–32 and requests 10–10000')
    raise SystemExit(verify(args))
