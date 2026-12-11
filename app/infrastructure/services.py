"""Persistent policy index and bounded shared cache; no customer data is indexed."""
import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from uuid import NAMESPACE_URL, uuid5
import httpx


class VectorIndex:
    def __init__(self, url, index, provider):
        self.url = url.rstrip('/')
        self.index = index
        self.provider = provider
        self.model = provider.embedding_model
        self.version = hashlib.sha256((index.version + '|' + self.model + '|' + getattr(getattr(provider,'settings',None),'ai_base_url','') + '|sparse-bm25-v1').encode()).hexdigest()[:24]
        self.collection = 'policy_' + self.version
        self.positions = {c.id: i for i, c in enumerate(index.chunks)}
        self.vocabulary = {term: i for i, term in enumerate(sorted(index.df))}
        self.client = httpx.Client(timeout=15, follow_redirects=False)

    def call(self, method, path, payload=None):
        response = self.client.request(method, self.url + path, json=payload)
        response.raise_for_status()
        return response.json()['result']

    @property
    def path(self):
        return '/collections/' + self.collection

    def ready(self):
        try:
            self.call('GET', self.path)
            return self.call('POST', self.path + '/points/count', {'exact': True})['count'] == len(self.positions)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404: return False
            raise

    def sparse(self, terms, document=False):
        n = len(self.index.chunks)
        values = []
        for term in sorted(terms, key=lambda t: self.vocabulary.get(t, -1)):
            if term not in self.vocabulary: continue
            value = 1.0
            if document:
                tf = terms[term]
                value = math.log(1 + (n-self.index.df[term]+.5)/(self.index.df[term]+.5))*tf*2.2/(tf+1.2*(.25+.75*sum(terms.values())/max(1,self.index.avg)))
            values.append((self.vocabulary[term], value))
        return {'indices': [i for i, _ in values], 'values': [v for _, v in values]}

    def ingest(self):
        """Single deployment job. Immutable versioned collection; retry incomplete upserts."""
        if self.ready(): return {'collection': self.collection, 'reused': True, 'points': len(self.positions)}
        if not self.positions: raise ValueError('Empty policy corpus')
        vectors = self.provider.embed([c.text for c in self.index.chunks])
        if len(vectors) != len(self.positions) or not vectors or not vectors[0]: raise ValueError('Invalid corpus vectors')
        try:
            self.call('PUT', self.path, {'vectors': {'dense': {'size': len(vectors[0]), 'distance': 'Cosine'}}, 'sparse_vectors': {'lexical': {}}, 'hnsw_config': {'m': 16, 'ef_construct': 100}})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 409: raise
        for field in ('document', 'visibility'):
            self.call('PUT', self.path + '/index?wait=true', {'field_name': field, 'field_schema': 'keyword'})
        points = [{'id': str(uuid5(NAMESPACE_URL, self.version + ':' + c.id)), 'vector': {'dense': v, 'lexical': self.sparse(self.index.counts[i], True)}, 'payload': {'chunk': c.id, 'document': c.document, 'page': c.page, 'visibility': 'public'}} for i,(c,v) in enumerate(zip(self.index.chunks,vectors))]
        for start in range(0,len(points),32):
            self.call('PUT', self.path + '/points?wait=true', {'points': points[start:start+32]})
        if not self.ready(): raise RuntimeError('Incomplete vector index')
        return {'collection': self.collection, 'reused': False, 'points': len(points)}

    def query(self, vector, name):
        if name == 'lexical' and not vector['indices']: return []
        result = self.call('POST', self.path + '/points/query', {'query': vector, 'using': name, 'limit': 12, 'with_payload': True, 'filter': {'must': [{'key':'visibility','match':{'value':'public'}}]}})
        return [self.positions[p['payload']['chunk']] for p in result['points'] if p['payload']['chunk'] in self.positions and (p['score'] >= .25 if name == 'dense' else p['score'] > 0)]

    def rankings(self, query, terms, query_vector=None):
        sparse = self.sparse(set(terms))
        # Embedding and lexical lookup are independent. Bounded per-request workers.
        with ThreadPoolExecutor(max_workers=2) as pool:
            lexical = pool.submit(copy_context().run,self.query,sparse,'lexical')
            dense = self.query(query_vector if query_vector is not None else self.provider.embed([query])[0], 'dense')
            return lexical.result(), dense


class SharedPolicyCache:
    def __init__(self, url, namespace):
        import redis
        self.client = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1, decode_responses=True)
        self.prefix = 'servicing:policy:' + namespace + ':'

    def get(self, key):
        raw = self.client.get(self.prefix + key)
        return json.loads(raw) if raw else None

    def put(self, key, value):
        self.client.set(self.prefix + key, json.dumps(value, separators=(',', ':')), ex=300)

    def put_answer(self, key, page):
        self.client.set(self.prefix + key, json.dumps(page), ex=3600)

    def acquire(self, key, token):
        return bool(self.client.set(self.prefix + 'lease:' + key, token, nx=True, ex=90))

    def release(self, key, token):
        # Compare-and-delete prevents releasing a successor's lease.
        self.client.eval("if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end", 1, self.prefix + 'lease:' + key, token)

    def note_topic(self, page):
        from datetime import datetime, timezone
        day = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        key = self.prefix + 'faq-count:' + day
        with self.client.pipeline(transaction=True) as pipe:
            pipe.hincrby(key, page, 1).expire(key, 172800).execute()
