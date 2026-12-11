"""Retrieval relevance, source provenance, ranking and cache isolation."""
import pytest
from app.core.config import ROOT
from app.retrieval.knowledge import PolicyIndex
import httpx
from app.retrieval.policy_answers import ANSWERS
from app.retrieval.policy_answers import approved_answer


def test_page_citations_and_cache():
    index=PolicyIndex(ROOT/'knowledge'); assert len({(c.document,c.page) for c in index.chunks})==13
    first,mode,hit=index.search('early settlement foreclosure'); assert first[0]['id']=='LOAN-01:p3' and not hit
    assert index.search('early settlement foreclosure')[2]
    assert index.search('hardship assistance')[0][0]['id']=='LOAN-02:p2'
    assert index.search('lost or stolen cards')[0][0]['id']=='CARD-01:p2'

def test_hybrid_rrf():
    class Embeddings:
        embedding_model='test'
        def embed(self,texts): return [[1.,0.] if 'hardship' in s.lower() else [0.,1.] for s in texts]
    index=PolicyIndex(ROOT/'knowledge',Embeddings()); rows,mode,_=index.search('hardship assistance'); assert mode=='hybrid_rrf' and rows[0]['id']=='LOAN-02:p2'

def test_retrieval_error_visible_and_fallback_not_cached():
    import httpx
    class Embeddings:
        embedding_model='test'
        calls=0
        def embed(self,texts):
            self.calls+=1
            if self.calls==2:
                raise httpx.HTTPStatusError('secret body',request=httpx.Request('POST','https://example.invalid/?key=secret'),response=httpx.Response(429))
            return [[1.,0.] for _ in texts]
    provider=Embeddings(); index=PolicyIndex(ROOT/'knowledge',provider); info={}
    _,mode,hit=index.search('hardship assistance',diagnostics=info)
    assert (mode,hit,info)==('bm25_embedding_unavailable',False,{'retrieval_error':'HTTP 429'})
    _,mode,hit=index.search('hardship assistance',diagnostics=info)
    assert (mode,hit,info)==('hybrid_rrf',False,{})
    assert index.search('hardship assistance')[2] and provider.calls==3
    index.search('new query',query_vector=[1.,0.]); assert provider.calls==3

def test_reviewed_excerpts_are_source_bound():
    index=PolicyIndex(ROOT/'knowledge')
    for pid,answer in ANSWERS.items():
        parent=next(c.parent for c in index.chunks if f'{c.document}:p{c.page}'==pid)
        assert approved_answer({'id':pid,'text':parent})==answer
        assert approved_answer({'id':pid,'text':'different policy'}) is None

def test_unknown_document_never_embedded(tmp_path):
    (tmp_path/'customer-record.pdf').write_bytes(b'private unapproved content')
    class ProviderStub:
        embedding_model='test'
        def embed(self,*args): pytest.fail('Unapproved document reached embedding service')
    index=PolicyIndex(tmp_path,ProviderStub())
    assert not index.chunks and index.quarantined==['customer-record:unapproved_document']

def test_ranking_strategy_cache_isolation():
    from app.core.config import ROOT
    from app.retrieval.knowledge import PolicyIndex
    class Embeddings:
        embedding_model='test'
        def embed(self,texts): return [[1.,0.] for _ in texts]
    index=PolicyIndex(ROOT/'knowledge',Embeddings())
    q='early settlement foreclosure'
    assert not index.search(q,ranking_strategy='rrf')[2]
    assert not index.search(q,ranking_strategy='adaptive')[2]
    assert index.search(q,ranking_strategy='rrf')[2]
    assert index.search(q,ranking_strategy='adaptive')[2]
    with pytest.raises(ValueError): index.search(q,ranking_strategy='invalid')
