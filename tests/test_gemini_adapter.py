import asyncio
import json
import httpx
import pytest

import base64, io, wave
from app.core.config import Settings
from app.ai.model_provider import Provider


def test_gemini_single_key_and_native_audio(tmp_path,monkeypatch):
    monkeypatch.setenv('AUDIO_API_KEY','unrelated-key')
    monkeypatch.setenv('AI_STT_MODEL','gemini-3.5-flash-lite')
    monkeypatch.setenv('AI_TTS_MODEL','gemini-3.8-flash-lite-tts')
    monkeypatch.setenv('AI_TTS_VOICE','Kore')
    p=Provider(Settings(tmp_path/'db',ai_base_url='https://generativelanguage.googleapis.com/v1beta/openai/',ai_api_key='test-gemini'))
    assert p.audio_key=='test-gemini' and p.speech_media_type=='audio/wav'
    def fake(model,payload):
        if model=='gemini-3.5-flash-lite':
            assert payload['contents'][0]['parts'][1]['inlineData']['mimeType']=='audio/webm'
            return {'candidates':[{'content':{'parts':[{'text':'When is my next EMI?'}]}}]}
        assert payload['generationConfig']['speechConfig']['voiceConfig']['voice']=='Kore'
        return {'candidates':[{'content':{'parts':[{'inlineData':{'mimeType':'audio/L16;rate=24000','data':base64.b64encode(b'\x00\x00'*24000).decode()}}]}}]}
    monkeypatch.setattr(p,'gemini_content',fake)
    assert p.transcribe(b'fixture')=='When is my next EMI?'
    with wave.open(io.BytesIO(p.speak('Your next payment is due.'))) as f:
        assert f.getframerate()==24000 and f.getnframes()==24000 and f.getnchannels()==1


def test_gemini_uses_fixed_api_origin_and_header(tmp_path,monkeypatch):
    import httpx
    p=Provider(Settings(tmp_path/'db',ai_base_url='https://generativelanguage.googleapis.com/v1beta/openai/',ai_api_key='test-key'))
    def handle(request):
        assert request.url.host=='generativelanguage.googleapis.com'
        assert request.headers['x-goog-api-key']=='test-key'
        assert request.url.path.endswith('/models/gemini-3.5-flash-lite:generateContent')
        return httpx.Response(200,json={'candidates':[]})
    original=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **kwargs:original(transport=httpx.MockTransport(handle),**kwargs))
    assert p.gemini_content('gemini-3.5-flash-lite',{})=={'candidates':[]}


def test_gemini_native_embeddings_preserve_input_order(tmp_path, monkeypatch):
    import httpx, json
    monkeypatch.setenv('AI_EMBEDDING_MODEL', 'gemini-embedding-2')
    provider = Provider(Settings(tmp_path/'db', ai_base_url='https://generativelanguage.googleapis.com/v1beta/openai/', ai_api_key='test-key'))
    batches = []
    def handle(request):
        assert request.url.host == 'generativelanguage.googleapis.com'
        assert request.url.path.endswith('/models/gemini-embedding-2:batchEmbedContents')
        assert request.headers['x-goog-api-key'] == 'test-key'
        items = json.loads(request.content)['requests']
        assert all(item['model'] == 'models/gemini-embedding-2' for item in items)
        batch = [int(item['content']['parts'][0]['text']) for item in items]
        batches.append(batch)
        return httpx.Response(200, json={'embeddings': [{'values': [float(i), 1.0]} for i in batch]})
    original = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kw: original(transport=httpx.MockTransport(handle), **kw))
    assert provider.embed([str(i) for i in range(36)]) == [[float(i), 1.0] for i in range(36)]
    assert [len(b) for b in batches] == [32, 4]


def test_gemini_rejects_aggregated_or_malformed_embeddings(tmp_path, monkeypatch):
    import httpx, pytest
    monkeypatch.setenv('AI_EMBEDDING_MODEL', 'gemini-embedding-2')
    provider = Provider(Settings(tmp_path/'db', ai_base_url='https://generativelanguage.googleapis.com/v1beta/openai/', ai_api_key='test-key'))
    original = httpx.Client
    for items in ([{'values': [1.0]}], [{'values': [1.0]}, {'values': []}], [{'values': [1.0]}, {'values': [1.0, 2.0]}]):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={'embeddings': items}))
        monkeypatch.setattr(httpx, 'Client', lambda **kw: original(transport=transport, **kw))
        with pytest.raises(ValueError):
            provider.embed(['first', 'second'])


def test_embedding_retry_and_long_quota_limit(monkeypatch):
    import httpx, pytest
    from app.ai import model_provider
    waits=[]; monkeypatch.setattr(model_provider.time,'sleep',waits.append)
    statuses=iter([429,503,200]); calls=[]
    def handle(request):
        status=next(statuses); calls.append(status)
        return httpx.Response(status,headers={'Retry-After':'1'} if status==429 else {},json={})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert Provider._embedding_post(client,'https://example.invalid/embed',{},{}).status_code==200
    assert calls==[429,503,200] and waits==[1,1]
    for status,headers in [(429,{'Retry-After':'60'}),(403,{})]:
        waits.clear(); calls.clear()
        def fail(request):
            calls.append(status); return httpx.Response(status,headers=headers)
        with httpx.Client(transport=httpx.MockTransport(fail)) as client:
            with pytest.raises(httpx.HTTPStatusError):
                Provider._embedding_post(client,'https://example.invalid/embed',{}, {})
        assert calls==[status] and waits==[]


def test_async_provider_metrics_and_concurrency(tmp_path):
    async def run():
        p=Provider(Settings(tmp_path/'db',ai_api_key='test'));await p.start();await p.async_client.aclose()
        active=peak=0
        async def mock(req):
            nonlocal active,peak
            active+=1;peak=max(active,peak)
            await asyncio.sleep(.02);active-=1
            return httpx.Response(200,json={'choices':[{'message':{'content':'{"tools":[],"citations":[],"summary":""}'}}],'usage':{'prompt_tokens':100,'prompt_tokens_details':{'cached_tokens':20},'completion_tokens':4}})
        p.async_client=httpx.AsyncClient(transport=httpx.MockTransport(mock))
        try:
            results=await asyncio.gather(*(p.plan('loan balance','loan',{},None,[]) for _ in range(9)))
            assert peak==4 and all(m['provider_cache']=='hit' and m['cached_tokens']==20 for _,m in results)
        finally: await p.close()
    asyncio.run(run())

def test_missing_model_uses_configured_fallback_and_circuit(tmp_path,monkeypatch):
    monkeypatch.setenv('AI_FALLBACK_MODEL','fallback-test')
    async def run():
        p=Provider(Settings(tmp_path/'db',ai_api_key='test',ai_model='primary-test'));await p.start();await p.async_client.aclose()
        seen=[]
        async def mock(req):
            model=json.loads(req.content)['model'];seen.append(model)
            if model=='primary-test': return httpx.Response(404,json={})
            return httpx.Response(200,json={'choices':[{'message':{'content':'{"tools":[],"citations":[],"summary":""}'}}]})
        p.async_client=httpx.AsyncClient(transport=httpx.MockTransport(mock))
        try:
            _,m=await p.plan('loan balance','loan',{},None,[]);assert seen==['primary-test','fallback-test'] and m['model']=='fallback-test'
            await p.async_client.aclose()
            p.async_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(401,json={})))
            for _ in range(3):
                with pytest.raises(httpx.HTTPStatusError): await p.plan('loan balance','loan',{},None,[])
            with pytest.raises(RuntimeError,match='circuit open'): await p.plan('loan balance','loan',{},None,[])
        finally: await p.close()
    asyncio.run(run())
