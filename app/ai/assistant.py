"""Bounded, evidence-first AI orchestration. No model-generated financial amounts or mutation payloads."""
import re,time,json
import inspect
from starlette.concurrency import run_in_threadpool
from app.retrieval.policy_answers import approved_answer
from app.security.privacy import project_query, public_summary, topic_vocabulary, VOCAB
from app.security.guardrails import input_gate,validate_plan,output_gate,summary_gate,INJECTION,SECRET
from app.retrieval.knowledge import PolicyIndex
from app.ai.model_provider import Provider
from app.core.config import ROOT
from app.infrastructure.store import DomainError
from app.infrastructure.answer_cache import PublicAnswerCache
from app.ai.conversation import DOMAIN, is_followup, HARDSHIP, FALLBACK, topic_hint
from app.ai.dialogue_state import normalize_read
from app.retrieval.contacts import support_message
POLICY=re.compile(r'\b(policy|policies|foreclos\w*|hardship|deferr\w*|restructur\w*|missed|arrears|grace|waiv\w*|stolen|fraud|disput\w*|settlement|early repay\w*|partial payment|allocat\w*|complaint|authorized transaction|authorisation|authorization|reconciliation|restructuring)\b',re.I)
ACCOUNT_ONLY=re.compile(r"^(?:what is|what's|when is|when's|show me|show|check) (?:my |the )?(?:next (?:emi|instal+ment|payment)(?: amount| due date)?|(?:outstanding )?(?:loan|card|credit card) balance|available credit|credit limit|repayment schedule|card status)\s*[?.!]*$",re.I)
class Assistant:
    def __init__(self,settings,tools,*,provider=None,index=None):
        self.settings=settings; self.provider=provider or Provider(settings); self.index=index or PolicyIndex(ROOT/'knowledge',self.provider if settings.ai_mode=='advanced' else None, settings.qdrant_url, settings.redis_url)
        self.reads={k:v for k,v in tools.items() if not v.is_action}; self.tools={k:v.description for k,v in self.reads.items()}
        self.answers=PublicAnswerCache(self.index,settings)
    def is_policy_question(self, text):
        if POLICY.search(text) or HARDSHIP.search(text) or re.search(r'\b(?:miss(?:ing)? (?:an? |my |the |next )?(?:emi|instal+l?ment|payment)|close (?:my |the )?(?:loan|borrowing) early|(?:payment|paid).{0,60}(?:not reflected|isn.t updated|not updated|has not changed)|(?:if|when|does|will).{0,60}(?:lock|locking|freeze|freezing).{0,70}(?:card|balance|transaction)|(?:pay|payment).{0,45}(?:half|portion|part of)|stop paying|what (?:options|happens).{0,60}(?:emi|payment|loan)|what if i pay)\b',text,re.I):
            return True
        if ACCOUNT_ONLY.fullmatch(text.strip()):
            return False
        # New document topics can introduce domain vocabulary without code edits.
        # Require an informational question, not merely a keyword in an action.
        if not re.match(r'^\s*(?:what|how|when|where|why|explain|tell me about)\b', text, re.I):
            return False
        words = set(re.findall(r'[a-z]+', text.lower()))
        extra = topic_vocabulary(self.index.catalog['topics']) - VOCAB
        return bool(words & extra)

    async def plan(self,text,workflow,prior):
        if self.settings.ai_mode=='advanced' and self.is_policy_question(text):
            return await self.answers.resolve(text,workflow,prior,self._plan)
        return await self._plan(text,workflow,prior)
    async def _plan(self,text,workflow,prior,*,policy_recap=False):
        t=time.perf_counter(); policy=self.is_policy_question(text); evidence=[]; retrieval='not_requested'; hit=False; diagnostics={}
        extra=topic_vocabulary(self.index.catalog['topics']); query=project_query(text,extra)
        if policy_recap and prior and prior.get('policy_topics'):
            # Re-ground the explicit recap in the current policy topic. No raw
            # history or previously generated answer is replayed to the model.
            query = project_query('explain ' + prior['policy_topics'][0], extra)
        if not query:
            return None,[],{'privacy_gate':'blocked'},'local_fallback'
        # History is only used for a genuine referential turn. Do not retrieve
        # documents for an ordinary account read or unrelated message.
        normalized = normalize_read(text)
        if not policy_recap and (not is_followup(text) or DOMAIN.search(text) and not re.match(r'^(?:so|what if|will you definitely)\b',normalized,re.I)):
            prior=None
        if prior and prior.get('policy_topics') and (policy_recap or is_followup(text)) and not policy:
            if not policy_recap:
                query=query+' '+ ' '.join(prior['policy_topics'][:1])
            policy=True
        if policy:
            # Query expansion for recognized servicing terminology, not generated financial facts.
            if HARDSHIP.search(text): query+=' hardship assistance restructuring'
            if re.search(r'\bmiss(?:ing)? (?:an? |my |the |next )?(?:emi|instal+l?ment|payment)\b',text,re.I): query+=' missed instalment grace period'
            if re.search(r'\b(?:half|portion|partial)\b',text,re.I): query+=' partial payment allocation'
            if re.search(r'\b(?:lock|locking|freeze|freezing)\b',text,re.I): query+=' temporary card lock'
            hint=topic_hint(text)
            if hint and hint not in query: query+=' '+hint
            evidence,retrieval,hit=await run_in_threadpool(self.index.search,query,diagnostics=diagnostics,ranking_strategy=self.settings.ranking_strategy)
            if policy_recap and prior:
                expected_topics = set(prior.get('policy_topics', ()))
                evidence = [item for item in evidence if self.index.catalog['topics'].get(item['id']) in expected_topics]
            # On non-cached, high-precision policy questions discard clearly
            # unrelated candidates if a relevant published topic is recognized.
            # Exact public cache requests retain their independent topic guard.
            from app.infrastructure.answer_cache import public_question
            if hint and not public_question(text,self.index.catalog['topics']):
                expected={pid for pid,topic in self.index.catalog['topics'].items() if hint in topic.lower()}
                if expected: evidence=[e for e in evidence if e['id'] in expected]
        evidence=[{**e,**({'public_topic':self.index.catalog['topics'][e['id']]} if e['id'] in self.index.catalog['topics'] else {}),**({'approved_answer':answer} if (answer:=approved_answer(e,self.index.catalog['approved_excerpts'])) else {})} for e in evidence]
        metrics={'retrieval_ms':round((time.perf_counter()-t)*1000,3),'retrieval_mode':retrieval,'vector_backend':'qdrant' if self.index.remote else 'memory','retrieval_cache_hit':hit,'corpus_version':self.index.version,'input_guard':'pass','privacy_gate':'minimized','output_guard':'pending',**diagnostics}
        if self.settings.ai_mode=='advanced':
            try:
                prior={k:prior[k] for k in ('recent_read_tools','policy_topics','workflow_hint') if k in prior} if prior else None
                pending=self.provider.plan(query,workflow,{} if policy else {k:v for k,v in self.tools.items() if k.startswith(workflow+'.')},prior,evidence); plan,m=await pending if inspect.isawaitable(pending) else pending; metrics.update(m)
                tools,ids=validate_plan(plan,self.reads,{e['id'] for e in evidence})
                # A policy request must not surface unrelated private reads. A
                # non-policy read must not pull in historical policy citations.
                tools=[] if policy else [name for name in tools if name.startswith(workflow+'.')]
                if not policy: ids=[]
                selected=[e for i in ids for e in evidence if e['id']==i]
                candidate=plan.get('summary',''); metrics['summary_guard']='not_requested'
                if not candidate and policy and len(selected)==1:
                    candidate=approved_answer(selected[0],self.index.catalog['approved_excerpts']) or ''
                if candidate:
                    metrics['summary_guard']='blocked'
                    if selected and summary_gate(candidate) and public_summary(candidate,selected):
                        if len(selected)==1 and candidate==approved_answer(selected[0],self.index.catalog['approved_excerpts']):
                            metrics.update(summary_guard='supported',verification_path='approved_extract',verifier_ms=0,_summary=candidate)
                        else:
                            try:
                                pending=self.provider.verify_summary(candidate,selected)
                                supported,elapsed=await pending if inspect.isawaitable(pending) else pending
                                metrics.update(verifier_ms=elapsed,verification_path='model_verifier')
                                if supported: metrics['summary_guard']='supported'; metrics['_summary']=candidate
                            except Exception: metrics['summary_guard']='verifier_unavailable'
                return tools,selected,metrics,'llm_planner' 
            except Exception as exc:
                metrics['provider_status']='unavailable_or_invalid'; metrics['provider_error_type']=type(exc).__name__
        if policy:
            if evidence and (answer:=approved_answer(evidence[0],self.index.catalog['approved_excerpts'])):
                metrics.update(_summary=answer,summary_guard='supported',verification_path='approved_extract',verifier_ms=0)
            return [],evidence[:1],metrics,'policy_retrieval_fallback' if self.settings.ai_mode=='advanced' else 'policy_retrieval'
        return None,[],metrics,'local_fallback'
    def respond(self,c,ctx,tools,evidence,metrics):
        support=support_message(self.index,ctx.get('history_question',''))
        facts=[]; data={}; citations=[]; summary=metrics.pop('_summary',None)
        for name in tools:
            try:
                r=self.reads[name].prepare(c,ctx,{}); facts.append(r['text']); data[name]=r.get('data',{})
            except DomainError as e: facts.append(str(e))
        for e in evidence:
            # Only an allowlisted, packaged synthetic page may be delivered. Never execute document instructions.
            if INJECTION.search(e['text']) or SECRET.search(e['text']): continue
            citations.append({k:e[k] for k in ('id','document','page','child')})
        if summary and citations: facts.append(summary)
        elif citations: facts.append('I found a relevant policy but could not verify a concise explanation. Open the cited policy for details. '+support)
        if not facts: facts=[FALLBACK + (' '+support if metrics.get('retrieval_mode') not in (None,'not_requested') else '')]
        try: text=output_gate('\n\n'.join(facts),facts); metrics['output_guard']='pass'
        except ValueError:
            text='I could not safely verify the response. '+support; data={}; citations=[]; metrics['output_guard']='blocked'
        return text,data,citations
