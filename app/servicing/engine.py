"""Shared orchestration: route, scoped read, prepare, explicit confirm, atomic execution."""
from app.core.telemetry import traced, tag, record_turn_metrics
import asyncio, hashlib, json, time, threading, re
from starlette.concurrency import run_in_threadpool
from app.retrieval.catalog import messages
from uuid import uuid4
from contextlib import contextmanager
from app.infrastructure.store import Store, DomainError, money
from app.infrastructure.history import require_conversation, save_turn
from app.ai.router import Router, Route, PAYMENT
from app.ai.conversation import service_reply, context_read, DOMAIN, FOLLOWUP, HARDSHIP, FALLBACK, spoken_due_read, payment_dialogue, contextual_clarification
from app.ai.dialogue_state import read_context, repair_intent, CAPABILITIES, normalize_read
from app.retrieval.contacts import registry, support_message
from app.ai.compound import split_questions, explicit_workflow, ACTION_START, MAX_PARTS
from app.ai.assistant import Assistant, ACCOUNT_ONLY
from app.security.guardrails import input_gate, output_gate
from app.security.privacy import hosted_speech_text
from app.servicing.workflows import loan, card

class Conflict(Exception): pass
class SessionExpired(Exception): pass
class SessionLocks:
    # bounded striping; DB transactions independently protect action writes across processes
    def __init__(self): self.locks=[threading.RLock() for _ in range(64)]
    @contextmanager
    def acquire(self,sid):
        with self.locks[int(sid[:8],16)%len(self.locks)]: yield

def ms(t): return round((time.perf_counter()-t)*1000,3)
def fingerprint(obj): return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':')).encode()).hexdigest()
class Engine:
    def __init__(self,store,settings,*,provider=None,index=None):
        self.store=store; self.tools={t.name:t for t in [*loan.TOOLS,*card.TOOLS]}; self.router=Router(settings,self.tools); self.locks=SessionLocks(); self.chat_locks=[asyncio.Lock() for _ in range(64)]; self.assistant=Assistant(settings,self.tools,provider=provider,index=index); self.router.messages=messages(self.assistant.index.catalog)
    @staticmethod
    def verify_session(c,ctx):
        if getattr(c,'write',False):
            from app.infrastructure.postgres import PostgresStore
            PostgresStore.lock_customer(c,ctx['cid'])
        row=c.execute('SELECT 1 FROM sessions WHERE token_hash=? AND customer_id=? AND expires>?',(ctx['sid'],ctx['cid'],time.time())).fetchone()
        if not row: raise SessionExpired('Session expired or revoked. Sign in again.')
        require_conversation(c,ctx)
    def cached(self,c,ctx,rid,fp):
        r=c.execute('SELECT fingerprint,response FROM turns WHERE session_id=? AND request_id=?',(ctx['sid'],rid)).fetchone()
        if r:
            if r['fingerprint']!=fp: raise Conflict('Request ID already used for different content.')
            return json.loads(r['response'])
    def persist(self,c,ctx,rid,fp,result):
        # Persist a local scope marker even after the visible history is pruned.
        result['context_scope'] = ctx.get('conversation_id')
        # Only approved, locally derived contact records can produce links.
        contacts=[contact for contact in registry(self.assistant.index).values() if contact['email'] in result['text']]
        if contacts: result['support_contacts']=contacts
        if result.get('citations'):
            result['metrics'].setdefault('corpus_version', self.assistant.index.version)
            result['metrics']['policy_version'] = self.assistant.index.policy_version
        result['voice_visibility']='public_policy' if hosted_speech_text(result,self.assistant.index.catalog['approved_excerpts'])==result['text'] else 'local_only'
        c.execute('INSERT INTO turns(session_id,request_id,fingerprint,response) VALUES(?,?,?,?)',(ctx['sid'],rid,fp,json.dumps(result,separators=(',',':'))))
        save_turn(c,ctx,rid,result)
        record_turn_metrics(result['metrics'])
        self.store.audit(c,ctx,result['trace_id'],'turn',{'tool':result.get('tool'),'status':result['status'],'source':result['source'],'metrics':result['metrics']})
    def base(self,trace,workflow,source,tool,status,text,started,route_ms,backend_ms,**extra):
        return {'trace_id':trace,'workflow':workflow,'source':source,'tool':tool,'status':status,'text':text,'metrics':{'routing_ms':route_ms,'backend_ms':backend_ms,'total_ms':ms(started)},**extra}
    def context_snapshot(self,ctx,rid,fp,workflow):
        with self.store.db() as c:
            self.verify_session(c,ctx)
            existing=self.cached(c,ctx,rid,fp)
            if existing: return existing,None
            if ctx.get('conversation_id'):
                rows=c.execute('SELECT t.response FROM conversation_turns h JOIN turns t ON t.session_id=h.session_id AND t.request_id=h.request_id WHERE h.conversation_id=? ORDER BY h.created DESC LIMIT 12',(ctx['conversation_id'],)).fetchall()
            else:
                rows=c.execute('SELECT t.response FROM turns t WHERE t.session_id=? AND NOT EXISTS (SELECT 1 FROM conversation_turns h WHERE h.session_id=t.session_id AND h.request_id=t.request_id) ORDER BY rowid DESC LIMIT 12',(ctx['sid'],)).fetchall()
        # Persisted, bounded semantic context, never raw messages, amounts or account IDs.
        # Use only the latest meaningful turn. Do not accumulate stale tools
        # or topics across unrelated questions or switch between account scopes.
        history=[json.loads(row['response']) for row in rows]
        if not ctx.get('conversation_id'):
            # Legacy rows without an explicit scope cannot establish a payment
            # reference after their conversation history has been pruned.
            history=[r for r in history if 'context_scope' in r and r['context_scope'] is None]
        repair={k:v for k,v in read_context(history,self.assistant.reads).items() if v}
        for position,result in enumerate(history):
            if result.get('source')=='workflow_switch':
                return None,{**repair,'recent_read_tools':[],'policy_topics':[],'workflow_hint':result['workflow']}
            if result.get('source')=='explicit_confirmation': break
            if result.get('source')=='service_message': continue
            if result.get('workflow')==workflow and result.get('source') in ('payment_clarification','currency_info'):
                return None,{**repair,result['source']:True}
            if result.get('status')!='ok': break
            if result.get('workflow')!=workflow: break
            reads=[name for name in result.get('tools') or [result.get('tool')] if name in self.assistant.reads and self.tools[name].workflow==workflow]
            topics=[self.assistant.index.catalog['topics'][cite['id']] for cite in result.get('citations',[]) if result.get('metrics',{}).get('policy_version')==self.assistant.index.policy_version and cite.get('id') in self.assistant.index.catalog['topics']]
            return None,{**repair,'recent_read_tools':reads[:3],'policy_topics':topics[:2],
                         'can_reference_due':position==0 and reads==['loan.due'] and not result.get('citations') and not result.get('metrics',{}).get('compound_parts') and bool(result.get('data',{}).get('next_due'))} if reads or topics else repair or None
        return None,repair or None

    @traced("conversation.chat")
    async def chat(self,ctx,rid,text,workflow,channel):
        started=time.perf_counter(); trace=uuid4().hex; tag('servicing.trace_id',trace); fp=fingerprint(['chat',text,workflow,channel]+([ctx['conversation_id']] if ctx.get('conversation_id') else []))
        ctx={**ctx,'history_question':text}
        async with self.chat_locks[int(ctx['sid'][:8],16)%len(self.chat_locks)]:
            existing,prior=await run_in_threadpool(self.context_snapshot,ctx,rid,fp,workflow)
            if existing: return existing
            t=time.perf_counter(); blocked=input_gate(text); plan=None; evidence=[]; advanced_metrics={}; source=None
            workflow=explicit_workflow(text, workflow)
            support=support_message(self.assistant.index,text)
            special=service_reply(text,self.router.messages,prior,support)
            payment=payment_dialogue(text,workflow,prior)
            repair=repair_intent(text,prior)
            # A crisis takes precedence over financial processing; the raw text
            # is not forwarded to a model or echoed in the response.
            if special and special[0]=='crisis_support':
                route=Route(None,{},special[0],special[1]); blocked=None
            elif blocked: route=Route(None,{},'input_guard',blocked)
            elif special and not (repair and special[0]=='dialogue_reply' and repair[0] in ('recap','policy_recap')): route=Route(None,{},special[0],special[1])
            elif payment:
                route=Route('loan.pay',{'next_due':True},'context_payment') if payment[0]=='next_due' else Route(None,{},'payment_clarification',payment[1])
            elif repair:
                kind,value=repair
                if kind == 'policy_recap':
                    plan,evidence,advanced_metrics,source = await self.assistant._plan(text,workflow,prior,policy_recap=True)
                    route = Route(None,{},source,'') if plan is not None else Route(None,{},'clarification',contextual_clarification(prior,workflow))
                elif kind=='recap' and len(value)==1:
                    route=Route(value[0],{},'context_recap')
                elif kind in ('recap','combined'):
                    names=value if kind=='recap' else ['loan.balance','card.balance']
                    plans=[([name],[],{'provider_invoked':False},'account_read',None) for name in names]
                    return await run_in_threadpool(self.finish_compound,ctx,rid,fp,trace,workflow,started,ms(t),plans,kind=='combined',kind=='recap')
                elif kind=='card_math': route=Route('card.balance',{'explain_sum':True},'account_read')
                elif kind=='profile': route=Route(None,{},'profile_read')
                elif kind=='capability': route=Route(None,{},'dialogue_reply',CAPABILITIES[value]+(' '+support if value=='cash_advance' else ''))
                else: route=Route(None,{},'clarification',value)
            elif re.fullmatch(r'(?:and )?(?:now|what about now)[?.!]*',text.strip(),re.I) and not (prior and prior.get('recent_read_tools')):
                route=Route(None,{},'clarification','Which account detail would you like to check now?')
            elif spoken_due_read(text,workflow,channel): route=Route('loan.due',{},'account_read')
            elif (parts := split_questions(text)) and not (PAYMENT.fullmatch(text.strip()) and not any(DOMAIN.search(p) for p in parts[1:])):
                return await self.compound_chat(ctx,rid,fp,trace,workflow,started,t,parts,None)
            else:
                policy_question=self.assistant.is_policy_question(text)
                local=self.router.local(text,workflow)
                resolved=context_read(text,workflow,prior) if not policy_question else None
                if resolved:
                    route=Route(resolved,{},'account_read')
                elif policy_question or (prior and prior.get('policy_topics') and FOLLOWUP.search(normalize_read(text)) and not (local and local.tool in self.assistant.reads and ACCOUNT_ONLY.fullmatch(text.strip()))):
                    plan,evidence,advanced_metrics,source=await self.assistant.plan(text,workflow,prior)
                    route=Route(None,{},source,'') if plan is not None else Route(None,{},'clarification',FALLBACK+' '+support)
                elif local and local.tool in self.assistant.reads and (DOMAIN.search(text) or (prior and (prior.get('recent_read_tools') or prior.get('policy_topics')) and FOLLOWUP.search(normalize_read(text))) or ACCOUNT_ONLY.fullmatch(text.strip()) or re.fullmatch(r'(?:show )?(?:balance|schedule|status|due date)[?.!]*',text.strip(),re.I)):
                    route=Route(local.tool,local.args,'account_read')
                elif local and local.tool in self.assistant.reads: route=Route(None,{},'clarification',FALLBACK)
                elif local: route=local
                elif not DOMAIN.search(text) and not (prior and (prior.get('recent_read_tools') or prior.get('policy_topics')) and FOLLOWUP.search(normalize_read(text))) and not self.router.intent.predict(text,workflow) and self.assistant.settings.ai_mode!='hybrid':
                    route=Route(None,{},'clarification',contextual_clarification(prior,workflow))
                elif self.assistant.settings.ai_mode=='advanced':
                    plan,evidence,advanced_metrics,source=await self.assistant.plan(text,workflow,prior)
                    route=Route(None,{},source,'') if plan is not None else Route(None,{},'clarification',FALLBACK)
                else: route=await run_in_threadpool(self.router.classify,text,workflow)

            route_ms=ms(t)
            return await run_in_threadpool(self.finish_chat,ctx,rid,fp,trace,workflow,started,route_ms,route,plan,evidence,advanced_metrics,source,blocked)

    async def compound_chat(self,ctx,rid,fp,trace,workflow,started,routing_start,parts,prior):
        """Plan each explicit question independently; execute reads in one scoped transaction."""
        if len(parts)>MAX_PARTS:
            route=Route(None,{},'compound_guard',f'Please ask up to {MAX_PARTS} questions at a time.')
            return await run_in_threadpool(self.finish_chat,ctx,rid,fp,trace,workflow,started,ms(routing_start),route,None,[],{},None,None)
        requests=[]; current=workflow
        for part in parts:
            current=explicit_workflow(part,current)
            local=self.router.local(part,current)
            policy=self.assistant.is_policy_question(part)
            if not policy and (ACTION_START.search(part) or (local and local.tool and self.tools[local.tool].is_action)):
                route=Route(None,{},'compound_guard','Please ask financial actions separately from questions, so you can review and confirm each action. No action has been prepared.')
                return await run_in_threadpool(self.finish_chat,ctx,rid,fp,trace,workflow,started,ms(routing_start),route,None,[],{},None,None)
            requests.append((part,current,local,policy))

        async def plan_part(part,w,local,policy):
            if local and local.tool in self.assistant.reads and not policy:
                return [local.tool],[],{'provider_invoked':False},'account_read',None
            if local and not local.tool and not policy:
                return [],[],{},local.source,local.clarification
            if not policy and not DOMAIN.search(part):
                return [],[],{},'clarification','I could not resolve this part as a servicing question.'
            if policy or self.assistant.settings.ai_mode=='advanced':
                # Compound inputs are not standalone public cache candidates.
                reads,evidence,metrics,source=await self.assistant._plan(part,w,None)
                if reads is not None:
                    return reads,evidence,metrics,source,None
            route=await run_in_threadpool(self.router.classify,part,w)
            if route.tool in self.assistant.reads:
                return [route.tool],[],{},route.source,None
            return [],[],{},'clarification','I could not verify this part of your question. Please ask it separately.'

        # Bounded parallelism (at most MAX_PARTS) only for independent, read-only plans.
        plans=await asyncio.gather(*(plan_part(*request) for request in requests))
        return await run_in_threadpool(self.finish_compound,ctx,rid,fp,trace,workflow,started,ms(routing_start),plans)

    def finish_compound(self,ctx,rid,fp,trace,workflow,started,route_ms,plans,combined=False,recap=False):
        support=support_message(self.assistant.index,ctx.get('history_question',''))
        t=time.perf_counter()
        with self.store.db(True) as c:
            self.verify_session(c,ctx)
            existing=self.cached(c,ctx,rid,fp)
            if existing: return existing
            facts=[]; data={}; citations=[]; names=[]; seen_citations=set(); details=[]; resolved=0
            for reads,evidence,metrics,source,clarification in plans:
                unique=[name for name in reads if name not in names]
                names.extend(unique)
                if clarification:
                    facts.append(clarification)
                elif unique or evidence or not reads:
                    answer,values,refs=self.assistant.respond(c,ctx,unique,evidence,metrics)
                    facts.append(answer); data.update(values)
                    if values or (refs and metrics.get('summary_guard')=='supported'):
                        resolved+=1
                    for ref in refs:
                        if ref['id'] not in seen_citations:
                            citations.append(ref); seen_citations.add(ref['id'])
                else:
                    resolved+=1 # Same read already answered above.
                details.append({'source':source,**metrics})
            if {'loan.balance','card.balance'} <= set(data) and (combined or re.search(r'\b(?:combined|in total|total balance)\b',ctx.get('history_question',''),re.I)):
                total=data['loan.balance']['balance']+data['card.balance']['balance']
                facts.append(f'Your combined outstanding loan and card balance is {money(total)}. This is not a settlement quotation.')
                data['combined_balance']={'balance':total}
            if HARDSHIP.search(ctx.get('history_question','')):
                facts.insert(0,'I’m sorry you’re dealing with financial difficulty.')
                facts.append(support)
            # Identical unresolved fragments need only one explanation.
            facts=list(dict.fromkeys(facts))
            if recap and resolved: facts.insert(0,'Here are the current details we were discussing:')
            # Only independently guarded extracts and deterministic reads are delivered.
            try: answer=output_gate('\n\n'.join(facts),facts)
            except ValueError:
                answer='I could not safely verify the response. '+support
                data={}; citations=[]; names=[]; resolved=0
            source='llm_planner' if any(d['source']=='llm_planner' for d in details) else 'compound_read'
            primary=names[0] if names else None
            payload=data.get(primary,{}) if len(names)==1 else data
            result=self.base(trace,workflow,source,primary,'ok' if resolved else 'clarification',answer,started,route_ms,ms(t),data=payload,citations=citations,tools=names)
            # Preserve existing diagnostic fields for one policy plan; expose bounded per-part diagnostics privately.
            policy_metrics=next((d for d in details if 'retrieval_mode' in d),{})
            result['metrics'].update({k:v for k,v in policy_metrics.items() if k!='source' and not k.startswith('_')})
            result['metrics'].update(compound_parts=len(plans),resolved_parts=resolved,part_metrics=details,input_guard='pass',output_guard='pass' if resolved else 'deterministic_fallback')
            self.persist(c,ctx,rid,fp,result)
            return result

    def finish_chat(self,ctx,rid,fp,trace,workflow,started,route_ms,route,plan,evidence,advanced_metrics,source,blocked):
        support=support_message(self.assistant.index,ctx.get('history_question',''))
        tool=self.tools.get(route.tool); t=time.perf_counter()
        with self.store.db(True) as c:
            # Repeat inside the write transaction to protect across workers.
            self.verify_session(c,ctx)
            existing=self.cached(c,ctx,rid,fp)
            if existing: return existing
            if plan is not None:
                answer,data,citations=self.assistant.respond(c,ctx,plan,evidence,advanced_metrics)
                primary=plan[0] if plan else None
                if len(plan)==1: data=data.get(primary,{})
                result=self.base(trace,workflow,source,primary,'ok' if plan or citations else 'clarification',answer,started,route_ms,ms(t),data=data,citations=citations,tools=plan)
                result['metrics'].update(advanced_metrics)
            elif route.source=='profile_read':
                row=c.execute('SELECT name FROM customers WHERE id=?',(ctx['cid'],)).fetchone()
                result=self.base(trace,workflow,'profile_read',None,'ok' if row else 'clarification',f'Your signed-in profile name is {row["name"]}.' if row else 'I could not verify your profile name.',started,route_ms,ms(t))
            elif not tool:
                if route.source in ('service_message','human_support','crisis_support','workflow_switch','dialogue_reply','currency_info'):
                    try:
                        reply=output_gate(route.clarification,[route.clarification])
                        result=self.base(trace,workflow,route.source,None,'ok',reply,started,route_ms,ms(t))
                        result['metrics'].update(input_guard='pass',output_guard='pass',provider_invoked=False)
                    except ValueError:
                        result=self.base(trace,workflow,route.source,None,'clarification','How can I help with servicing?',started,route_ms,ms(t))
                else:
                    result=self.base(trace,workflow,route.source,None,'clarification',route.clarification,started,route_ms,ms(t))
            else:
                try:
                    value=tool.prepare(c,ctx,route.args)
                    if tool.is_action:
                        pid=uuid4().hex; expires=time.time()+300
                        c.execute('INSERT INTO proposals(id,customer_id,session_id,tool,payload,summary,expires) VALUES(?,?,?,?,?,?,?)',(pid,ctx['cid'],ctx['sid'],tool.name,json.dumps({**value['payload'], '_conversation_id': ctx.get('conversation_id')}),value['summary'],expires))
                        self.store.audit(c,ctx,trace,'proposal_created',{'tool':tool.name,'proposal':pid})
                        result=self.base(trace,tool.workflow,route.source,tool.name,'confirmation_required',value['summary']+' Please confirm or cancel. No action has been executed.',started,route_ms,ms(t),proposal={'id':pid,'summary':value['summary'],'expires_at':expires})
                    else:
                        result=self.base(trace,tool.workflow,route.source,tool.name,'ok',value['text'],started,route_ms,ms(t),data=value.get('data',{}))
                        if route.source=='context_recap':
                            result['text']='Here are the current details: '+result['text']
                        if route.source in ('account_read','context_recap'):
                            result['metrics'].update(input_guard='pass',output_guard='deterministic_tool',provider_invoked=False)
                except DomainError as e:
                    result=self.base(trace,tool.workflow,route.source,tool.name,'clarification',str(e),started,route_ms,ms(t))
            if result.get('status')=='ok' and re.match(r'^\s*(?:assume|assuming|suppose)\b',ctx.get('history_question',''),re.I) and result.get('tool')=='loan.balance':
                result['text']+=' This is your recorded balance; a hypothetical payment does not change your account.'
            if HARDSHIP.search(ctx.get('history_question','')) and result['source']!='crisis_support' and not blocked and not result.get('proposal'):
                result['text']='I’m sorry you’re dealing with financial difficulty. '+result['text']+' '+support
            if blocked: result['metrics'].update({'input_guard':'blocked','output_guard':'safe_refusal'})
            elif plan is None:
                if advanced_metrics: advanced_metrics['output_guard']='deterministic_fallback'
                result['metrics'].update(advanced_metrics)
            self.persist(c,ctx,rid,fp,result)
            return result
    @traced("financial.decision")
    def decide(self,ctx,rid,pid,decision):
        started=time.perf_counter(); trace=uuid4().hex; tag('servicing.trace_id',trace); fp=fingerprint(['decision',pid,decision]+([ctx['conversation_id']] if ctx.get('conversation_id') else []))
        ctx={**ctx,'history_question':'confirm action' if decision=='confirm' else 'cancel action'}
        with self.locks.acquire(ctx['sid']), self.store.db(True) as c:
            self.verify_session(c,ctx)
            existing=self.cached(c,ctx,rid,fp)
            if existing: return existing
            tool=None; workflow='loan'; t=time.perf_counter()
            try:
                p=self.store.pending(c,ctx,pid)
                payload = json.loads(p['payload'])
                if '_conversation_id' in payload:
                    owner = payload.pop('_conversation_id')
                    if owner != ctx.get('conversation_id'):
                        raise DomainError('This confirmation is not available in this conversation.')
                else:
                    # Pre-upgrade pending proposals cannot establish durable conversation
                    # ownership after history pruning. Require a fresh proposal.
                    if p['state'] == 'pending':
                        raise DomainError('Please prepare a new confirmation after the application update.')
                    legacy = c.execute('SELECT conversation_id FROM conversation_turns WHERE session_id=? AND proposal_id=?', (ctx['sid'],pid)).fetchone()
                    if (legacy['conversation_id'] if legacy else None) != ctx.get('conversation_id'):
                        raise DomainError('This confirmation is not available in this conversation.')
                tool=self.tools[p['tool']]; workflow=tool.workflow
                if p['state']=='executed':
                    value=json.loads(p['result']); status='already_executed'; message='Already completed. '+value['text']; data=value.get('data',{})
                elif p['state']!='pending':
                    status=p['state']; message='This action is '+status+'. No new action was executed.'; data={}
                elif p['expires']<time.time():
                    c.execute("UPDATE proposals SET state='expired' WHERE id=?",(pid,)); status='expired'; message='Confirmation expired. Please prepare a new action.'; data={}
                elif decision=='cancel':
                    c.execute("UPDATE proposals SET state='cancelled' WHERE id=?",(pid,)); status='cancelled'; message='Action cancelled. No changes were made.'; data={}
                    self.store.audit(c,ctx,trace,'action_cancelled',{'tool':tool.name,'proposal':pid})
                else:
                    # Savepoint prevents partially applied domain writes on business rejection.
                    c.execute('SAVEPOINT action')
                    try:
                        value=tool.execute(c,ctx,payload,pid)
                        c.execute("UPDATE proposals SET state='executed',result=? WHERE id=?",(json.dumps(value),pid))
                        self.store.audit(c,ctx,trace,'action_executed',{'tool':tool.name,'proposal':pid,'reference':value.get('data',{}).get('reference')})
                        c.execute('RELEASE action'); status='executed'; message=value['text']; data=value.get('data',{})
                    except DomainError as e:
                        c.execute('ROLLBACK TO action'); c.execute('RELEASE action')
                        c.execute("UPDATE proposals SET state='failed' WHERE id=?",(pid,)); status='rejected'; message=str(e); data={}
                        self.store.audit(c,ctx,trace,'action_rejected',{'tool':tool.name,'proposal':pid})
            except DomainError as e: status='rejected'; message=str(e); data={}
            result=self.base(trace,workflow,'explicit_confirmation',tool.name if tool else None,status,message,started,0,ms(t),data=data)
            self.persist(c,ctx,rid,fp,result); return result
