"""Authenticated, bounded streaming STT relay. Only transcript events cross this boundary.
The conversational model and financial engine remain completely separate.
"""
import asyncio
import base64
import json
import time
import os
from app.security.privacy import SENSITIVE
from urllib.parse import urlencode
from starlette.concurrency import run_in_threadpool
from websockets.asyncio.client import connect


async def relay(ws, store, token, provider):
    # Never log the upstream URL (the provider requires an API credential).
    endpoint='wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?'+urlencode({'key':provider.audio_key})
    async with asyncio.timeout(180):
        async with connect(endpoint,open_timeout=10,close_timeout=2,max_size=262144,max_queue=8) as upstream:
            await upstream.send(json.dumps({'setup':{'model':'models/'+os.getenv('AI_LIVE_STT_MODEL','gemini-3.5-transcribe-live').removeprefix('models/'),'generationConfig':{'responseModalities':['TEXT']},'inputAudioTranscription':{'languageCodes':[]}}}))
            setup=json.loads(await asyncio.wait_for(upstream.recv(),10))
            if 'setupComplete' not in setup: raise ValueError('Live speech setup rejected')
            await ws.send_json({'type':'ready'})
            async def input_audio():
                started=time.monotonic(); last_check=started; received=0
                while True:
                    msg=await asyncio.wait_for(ws.receive(),15)
                    if msg['type']=='websocket.disconnect': return
                    now=time.monotonic()
                    if now-last_check>=3:
                        if not await run_in_threadpool(store.session,token): return
                        last_check=now
                    raw=msg.get('bytes')
                    if raw is None or not 0<len(raw)<=6400 or len(raw)%2: return
                    received+=len(raw)
                    # 16kHz PCM, allow a small buffered burst but no unlimited upload.
                    if received>32000*(now-started+3): return
                    await upstream.send(json.dumps({'realtimeInput':{'audio':{'data':base64.b64encode(raw).decode('ascii'),'mimeType':'audio/pcm;rate=16000'}}}))
            async def output_text():
                async for raw in upstream:
                    content=json.loads(raw).get('serverContent') or {}
                    for field,kind in [('inputTranscription','final'),('interimInputTranscription','interim')]:
                        text=(content.get(field) or {}).get('text','')
                        if isinstance(text,str) and text.strip():
                            if SENSITIVE.search(text):
                                await ws.send_json({'type':'error','message':'Sensitive speech detected. Use text without personal identifiers.'}); return
                            if not await run_in_threadpool(store.session,token): return
                            if len(text)>1000:
                                await ws.send_json({'type':'error','message':'Speech is too long. Ask a shorter question.'}); return
                            await ws.send_json({'type':kind,'text':text})
                            if kind=='final': break
            tasks=[asyncio.create_task(input_audio()),asyncio.create_task(output_text())]
            try:
                done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in done: task.result()
            finally:
                for task in tasks: task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
