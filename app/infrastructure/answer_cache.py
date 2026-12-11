"""Shared cache of approved public source references, never customer replies.

Only standalone, vocabulary-complete questions are eligible. A hit resolves
against the active immutable corpus and repeats the deterministic output gates.
"""
import asyncio
import hashlib
import json
import re
import time
from uuid import uuid4
from starlette.concurrency import run_in_threadpool
from app.retrieval.catalog import canonical, fingerprint
from app.security.privacy import VOCAB, project_query, public_summary, topic_vocabulary
from app.security.guardrails import input_gate, output_gate, summary_gate
from app.retrieval.knowledge import tokens
from app.retrieval.policy_answers import TOPICS, approved_answer
from app.core.telemetry import tag

PERSONAL = frozenset('i my me mine we us our ours you your yours he she they them their his her this that it these those again now here there next last current'.split())
GENERIC = frozenset('policy policies customer customers loan loans card cards payment payments servicing service request requests account accounts'.split())


def public_question(text, topics=None):
    topics = TOPICS if topics is None else topics
    extra = topic_vocabulary(topics)
    q = canonical(text)
    if input_gate(text) or not re.fullmatch(r'[a-z]+(?: [a-z]+)*', q):
        return None
    words = set(q.split())
    if words & (PERSONAL | {'not','no','never','and','or','but'}) or not words <= (VOCAB | extra) or q != project_query(text,extra):
        return None
    if not re.match(r'^(?:what (?:is|are|does|happens)|how (?:does|do)|when (?:does|do)|explain) ', q):
        return None
    # Do not learn multi-topic or ambiguous associations from a model alone.
    terms = set(tokens(q)) - GENERIC
    matches = [page for page, topic in topics.items() if terms & (set(tokens(topic)) - GENERIC)]
    return (q, matches[0]) if len(matches) == 1 else None


def checked_extract(evidence, answers=None):
    answer = approved_answer(evidence, answers)
    if not answer or not summary_gate(answer) or not public_summary(answer, [evidence]):
        return None
    try:
        return output_gate(answer, [answer])
    except ValueError:
        return None


class PublicAnswerCache:
    def __init__(self, index, settings):
        self.index = index
        self.shared = index.shared
        self.version = hashlib.sha256(json.dumps([
            'public-answer-v2', index.version, fingerprint({k:index.catalog[k] for k in ('documents','approved_excerpts','topics')}), index.remote.version if index.remote else '', settings.ai_mode,
            settings.ai_base_url, settings.ai_model, settings.ranking_strategy
        ], separators=(',', ':')).encode()).hexdigest()[:32]
        self.pages = {}
        for c in index.chunks:
            self.pages.setdefault(f'{c.document}:p{c.page}', {
                'id': f'{c.document}:p{c.page}', 'document': c.document,
                'page': c.page, 'text': c.parent, 'child': c.id})

    def key(self, q, workflow):
        return 'answer:' + self.version + ':' + hashlib.sha256((workflow+'|'+q).encode()).hexdigest()

    def read(self, key, expected):
        page = self.shared.get(key)
        if page != expected or page not in self.pages:
            return None
        evidence = self.pages[page]
        answer = checked_extract(evidence,self.index.catalog['approved_excerpts'])
        if not answer:
            return None
        return [], [evidence], {
            'retrieval_mode':'not_requested', 'retrieval_ms':0,
            'vector_backend':'qdrant' if self.index.remote else 'memory',
            'retrieval_cache_hit':False, 'answer_cache_hit':True,
            'corpus_version':self.index.version, 'input_guard':'pass',
            'privacy_gate':'public_question', 'output_guard':'pending',
            'summary_guard':'supported', 'verification_path':'cached_approved_extract',
            'verifier_ms':0, 'model_ms':0, 'provider_invoked':False,
            '_summary':answer}, 'public_answer_cache'

    async def resolve(self, text, workflow, prior, plan):
        # Generated routing keywords are not reviewed answers. Only eligible reviewed pages
        # may enter the stricter public cache classifier.
        eligible = public_question(text,self.index.catalog['topics']) if self.shared else None
        if not eligible or eligible[1] not in self.index.catalog['approved_excerpts']:
            return await plan(text, workflow, prior)
        q, expected = eligible
        key = self.key(q, workflow)
        token = uuid4().hex
        acquired = False
        cache_state = 'miss'
        # Every candidate is independent of session history. No session identifiers
        # are used in keys or values. On cache outage, inference remains available.
        try:
            hit = await run_in_threadpool(self.read, key, expected)
            if not hit:
                acquired = await run_in_threadpool(self.shared.acquire, key, token)
                if acquired:
                    hit = await run_in_threadpool(self.read, key, expected)
                else:
                    deadline = time.monotonic() + 8
                    while not hit and time.monotonic() < deadline:
                        await asyncio.sleep(.2)
                        hit = await run_in_threadpool(self.read, key, expected)
                        if not hit:
                            acquired = await run_in_threadpool(self.shared.acquire, key, token)
                            if acquired:
                                hit = await run_in_threadpool(self.read, key, expected)
                                break
            if hit:
                tag('servicing.answer_cache', 'hit')
                await self.note(expected)
                if acquired:
                    try:
                        await run_in_threadpool(self.shared.release, key, token)
                    except Exception:
                        pass
                return hit
        except Exception:
            cache_state = 'unavailable'
        try:
            result = await plan(text, workflow, None)
            tools, evidence, metrics, source = result
            metrics['answer_cache_hit'] = False
            if tools or (evidence and expected not in {e['id'] for e in evidence}):
                metrics.pop('_summary', None)
                metrics.update(summary_guard='blocked', verification_path='public_topic_mismatch')
                return [], [], metrics, 'public_topic_guard'
            tag('servicing.answer_cache', cache_state)
            if (source == 'llm_planner' and tools == [] and len(evidence) == 1
                    and evidence[0]['id'] == expected
                    and metrics.get('verification_path') == 'approved_extract'
                    and metrics.get('retrieval_mode') in ('hybrid_rrf','bm25')
                    and metrics.get('_summary') == checked_extract(evidence[0],self.index.catalog['approved_excerpts'])
                    and metrics.get('_summary')):
                try:
                    # A cache value is only a public citation ID, not model text.
                    await run_in_threadpool(self.shared.put_answer, key, expected)
                    await self.note(expected)
                except Exception:
                    pass
            return result
        finally:
            if acquired:
                try:
                    await run_in_threadpool(self.shared.release, key, token)
                except Exception:
                    pass

    async def note(self, page):
        try:
            await run_in_threadpool(self.shared.note_topic, page)
        except Exception:
            pass
