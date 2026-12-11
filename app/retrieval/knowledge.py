"""Immutable public-policy index: page parents, overlapping children, BM25 + optional dense RRF."""
from app.core.telemetry import traced
import hashlib, math, re, threading, logging
import httpx
from collections import Counter, OrderedDict
from dataclasses import dataclass
from pathlib import Path
from pypdf import PdfReader
from app.security.guardrails import INJECTION, SECRET
from app.security.privacy import is_public_document, project_query, topic_vocabulary
from app.retrieval.catalog import CATALOG, fingerprint
from app.retrieval.extraction import FORMATS, load_extraction, ExtractionError
from app.retrieval.chunking import VERSION as CHUNK_VERSION, page_spans

logger=logging.getLogger(__name__)

STOP=set('a an the my i me is are what can how do does to of in on and or for with it this that you your be if as at by from not'.split())
def tokens(s): return [t for t in re.findall(r'[a-z0-9]+',s.lower()) if t not in STOP]
@dataclass(frozen=True)
class Chunk:
    id: str
    document: str
    page: int
    text: str
    parent: str
    context: str | None = None
    start: int | None = None
    end: int | None = None

    def evidence(self):
        return {'id':f'{self.document}:p{self.page}','document':self.document,'page':self.page,'text':self.context if self.context is not None else self.parent,'child':self.id}

class PolicyIndex:
    def __init__(self, directory: Path, provider=None, qdrant_url="", redis_url="", catalog=None):
        self.directory=directory; self.catalog=CATALOG if catalog is None else catalog; self.provider=provider; self.chunks=[]; self.contacts=[]; h=hashlib.sha256(('catalog-v1|'+fingerprint(self.catalog['documents'])+'|'+str(bool(provider))).encode()); self.lock=threading.RLock(); self.build_lock=threading.Lock(); self.cache=OrderedDict(); self.vectors=None; self.quarantined=[]
        # Preserve the bundled version; version newly extracted text with its source.
        if self.catalog.get('extractions'):
            h.update((CHUNK_VERSION+'|'+fingerprint(self.catalog['extractions'])).encode())
        for file in sorted(p for p in directory.iterdir() if p.is_file() and p.suffix in FORMATS):
            h.update(file.name.encode()); h.update(file.read_bytes())
            if provider and not is_public_document(file, self.catalog['documents']):
                self.quarantined.append(file.stem+":unapproved_document"); continue
            try:
                records=load_extraction(directory,file.name,self.catalog)
            except ExtractionError:
                self.quarantined.append(file.stem+':invalid_extraction'); continue
            if records is not None:
                for record in records:
                    self.contacts.extend({**contact,'document':file.stem,'page':record['page']} for contact in record.get('contacts',[]))
                parents=((r['page'],r['text']) for r in records)
            else:
                def legacy_pages():
                    for i,page in enumerate(PdfReader(file).pages,1):
                        lines=(page.extract_text() or '').splitlines()
                        yield i,' '.join(' '.join(lines[3:] if lines and lines[0].startswith('NORTHSTAR FINANCE') else lines).split())
                parents=legacy_pages()
            for i,parent in parents:
                if not parent: continue
                if INJECTION.search(parent) or SECRET.search(parent): self.quarantined.append(f'{file.stem}:p{i}'); continue
                if records is not None:
                    try:
                        spans = page_spans(parent)
                    except ValueError:
                        self.quarantined.append(f'{file.stem}:p{i}:invalid_chunks'); continue
                    for j, span in enumerate(spans):
                        self.chunks.append(Chunk(f'{file.stem}:p{i}:c{j}',file.stem,i,parent[span.start:span.end],parent,parent[span.context_start:span.context_end],span.start,span.end))
                    continue
                # Preserve tested bundled chunk boundaries and existing index identity.
                words=parent.split()
                for j in range(0,len(words),32):
                    part=' '.join(words[j:j+42]); self.chunks.append(Chunk(f'{file.stem}:p{i}:c{j//32}',file.stem,i,part,parent))
                    if j+42>=len(words): break
        self.version=h.hexdigest()[:16]; self.counts=[Counter(tokens(c.text)) for c in self.chunks]
        self.df=Counter(t for count in self.counts for t in count); self.avg=sum(map(lambda x:sum(x.values()),self.counts))/max(1,len(self.counts))
        # Policy identity changes with reviewed metadata, not social messages.
        # Vector identity remains tied to content and embedding configuration.
        self.policy_version = fingerprint({
            'contract': 'policy-reference-v1', 'corpus': self.version,
            'topics': self.catalog['topics'], 'approved_excerpts': self.catalog['approved_excerpts'],
        })
        self.remote=None; self.shared=None
        if qdrant_url:
            from app.infrastructure.services import VectorIndex
            if not provider or not provider.embedding_model: raise ValueError("Qdrant requires configured embeddings")
            self.remote=VectorIndex(qdrant_url,self,provider)
        if redis_url:
            from app.infrastructure.services import SharedPolicyCache
            self.shared=SharedPolicyCache(redis_url,self.remote.version if self.remote else self.version)
    def bm25(self,q):
        scores=[]; n=len(self.chunks)
        for i,c in enumerate(self.counts):
            score=sum(math.log(1+(n-self.df[t]+.5)/(self.df[t]+.5))*c[t]*2.2/(c[t]+1.2*(.25+.75*sum(c.values())/max(1,self.avg))) for t in set(tokens(q)) if c[t])
            if score>0: scores.append((i,score))
        return [i for i,_ in sorted(scores,key=lambda x:(-x[1],x[0]))][:12]
    @staticmethod
    def cosine(a,b):
        if len(a)!=len(b): raise ValueError('Embedding dimensions differ')
        return sum(x*y for x,y in zip(a,b))/max(1e-12,math.sqrt(sum(x*x for x in a)*sum(y*y for y in b)))
    @traced("rag.search")
    def search(self,query,k=3,*,query_vector=None,diagnostics=None,ranking_strategy="adaptive"):
        if ranking_strategy not in {'adaptive','rrf'}: raise ValueError('Unknown ranking strategy')
        if self.provider:
            query=project_query(query, topic_vocabulary(self.catalog['topics']))
            if not query: return [],'privacy_blocked',False
        if diagnostics is not None:
            diagnostics.pop('retrieval_error',None)
        # Only public policy results are cached; never account records. Hash keys, bounded LRU.
        key=hashlib.sha256(((self.remote.version if self.remote else self.version)+'|rank-v2|'+ranking_strategy+'|'+str(k)+'|'+query.casefold().strip()).encode()).hexdigest()
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key); results,mode=self.cache[key]; return results,mode,True
        if self.shared:
            try:
                cached=self.shared.get(key)
                if cached and cached[1] == 'hybrid_rrf':
                    # Cache only stable chunk IDs; reconstruct content from trusted corpus.
                    by_id={c.id:c for c in self.chunks}
                    if len(cached[0])<=k and all(i in by_id for i in cached[0]):
                        results=[c.evidence() for c in (by_id[i] for i in cached[0])]
                        return results,cached[1],True
            except Exception as exc: logger.warning('Shared cache unavailable: %s',type(exc).__name__)
        lexical=self.bm25(query) if not self.remote else []; dense=[]; mode='bm25'
        if self.provider and self.provider.embedding_model and self.chunks:
            try:
                # Single-flight corpus initialization; concurrent requests reuse
                # the completed index instead of duplicating provider batches.
                if self.remote:
                    lexical,dense=self.remote.rankings(query,tokens(query),query_vector); mode='hybrid_rrf'
                else:
                    with self.build_lock:
                        if self.vectors is None:
                            self.vectors=self.provider.embed([c.text for c in self.chunks])
                        vectors=self.vectors
                    q=query_vector if query_vector is not None else self.provider.embed([query])[0]
                    dense=[i for i,s in sorted(enumerate(self.cosine(q,v) for v in vectors),key=lambda x:-x[1]) if s>=.25][:12]; mode='hybrid_rrf'
            except Exception as exc:
                mode='bm25_embedding_unavailable'; lexical=self.bm25(query)
                # Do not log URLs, provider bodies, credentials or customer text.
                reason=f'HTTP {exc.response.status_code}' if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__
                if diagnostics is not None: diagnostics['retrieval_error']=reason
                logger.warning('Dense retrieval unavailable: %s',reason)
        rank=Counter()
        weights=(1.,1.)
        if ranking_strategy=="adaptive" and dense and lexical:
            terms=set(tokens(query)); coverage=len(terms & set(self.counts[lexical[0]]))/max(1,len(terms))
            # Weak literal overlap favours semantics; strong lexical support retains exact terminology.
            weights=(0.8,1.2) if coverage<.35 else (1.15,.85) if coverage>=.65 else (1.,1.)
        for ranking,weight in zip((lexical,dense),weights):
            for r,i in enumerate(ranking,1): rank[i]+=weight/(60+r)
        if ranking_strategy=="adaptive" and dense and lexical:
            # Small bounded lexical coverage rerank on the retrieved candidates only.
            terms=set(tokens(query))
            for i in rank:
                overlap=len(terms & set(self.counts[i]))/max(1,len(terms))
                rank[i]+=0.001*overlap
        seen=set(); results=[]
        for i,_ in rank.most_common():
            c=self.chunks[i]; parent=(c.document,c.page)
            if parent in seen: continue
            seen.add(parent); results.append(c.evidence())
            if len(results)>=k: break
        with self.lock:
            if mode!='bm25_embedding_unavailable':
                self.cache[key]=(results,mode)
                if len(self.cache)>256: self.cache.popitem(last=False)
        if self.shared and mode=='hybrid_rrf':
            try: self.shared.put(key,([x['child'] for x in results],mode))
            except Exception as exc: logger.warning('Shared cache unavailable: %s',type(exc).__name__)
        return results,mode,False
