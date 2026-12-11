from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID
import asyncio
import logging
from fastapi import FastAPI, Request, Response, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, HTMLResponse
from fastapi.exceptions import RequestValidationError
import sqlite3
import base64, binascii, time, json
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError
from app.core.config import Settings, ROOT
from app.security.privacy import hosted_speech_text, SENSITIVE
from app.infrastructure.store import Store
from app.servicing.engine import Engine, Conflict, SessionExpired
from app.core.telemetry import configure, span
from app.security.operator import valid_key, operator_browser, customer_result, customer_activity
from app.operations.dashboard import render_dashboard
from app.retrieval.publication import KnowledgePublication, PublicationConflict, MAX_UPLOAD
from app.operations.knowledge import render_knowledge
from app.retrieval.extraction import ExtractionError, FORMATS, NAME
from app.security.limits import admit, BoundedBody
from app.infrastructure.history import list_conversations, create_conversation, read_conversation

COOKIE='servicing_session'
class Login(BaseModel):
    customer_id:str=Field(min_length=1,max_length=32)
    pin:str=Field(min_length=1,max_length=32)
class Chat(BaseModel):
    request_id:UUID
    text:str=Field(min_length=1,max_length=1000)
    workflow:Literal['loan','card']='loan'
    channel:Literal['text','voice']='text'
    conversation_id:str|None=Field(default=None,pattern=r'^[a-f0-9]{32}$')
class AudioInput(BaseModel):
    synthetic_audio_consent:bool=False
    audio_base64:str=Field(min_length=1,max_length=8_000_000)
class Decision(BaseModel):
    request_id:UUID
    proposal_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    decision:Literal['confirm','cancel']
    conversation_id:str|None=Field(default=None,pattern=r'^[a-f0-9]{32}$')

def create_app(settings=None):
    settings=settings or Settings.from_env()
    if settings.database_url:
        from app.infrastructure.postgres import PostgresStore
        store=PostgresStore(settings.database_url)
    else: store=Store(settings.db_path)
    engine=Engine(store,settings)
    publication=KnowledgePublication(settings.knowledge_release_path,engine,settings) if settings.knowledge_release_path else None
    def current_engine(): return publication.current() if publication else engine
    @asynccontextmanager
    async def lifespan(app):
        configure()
        await run_in_threadpool(store.initialize)
        await engine.assistant.provider.start()
        try:
            active=await run_in_threadpool(current_engine)
            # Compose gates initial ingestion. A later vector outage must not
            # prevent a restart from serving the validated local corpus.
            if active.assistant.index.quarantined or not active.assistant.index.chunks:
                raise RuntimeError('Active policy corpus unavailable')
            yield
        finally:
            await engine.assistant.provider.close()
            await run_in_threadpool(store.close)
            if engine.assistant.index.remote: engine.assistant.index.remote.client.close()
            if engine.assistant.index.shared: engine.assistant.index.shared.client.close()
    app=FastAPI(title='Servicing Studio',version='1.4.0',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.state.store=store; app.state.engine=engine
    app.add_middleware(BoundedBody)
    @app.middleware('http')
    async def protect(request,call_next):
        # Same-origin browser mutations. No cross-origin API enabled.
        if request.method in ('POST','PUT','DELETE','PATCH'):
            origin=request.headers.get('origin'); expected=f'{request.url.scheme}://{request.headers.get("host")}'
            if origin and origin!=expected: return JSONResponse({'detail':'Cross-origin request rejected'},403)
            if request.headers.get('sec-fetch-site')=='cross-site': return JSONResponse({'detail':'Cross-site request rejected'},403)
            if request.url.path.startswith('/api/') and request.method=='POST' and 'application/json' not in request.headers.get('content-type',''):
                return JSONResponse({'detail':'JSON required'},415)
        path=request.url.path
        peer=request.client.host if request.client else 'unknown'
        try:
            if path.startswith('/api/') and path not in ('/api/health', '/api/live', '/api/ready'):
                await run_in_threadpool(admit,store,'api_ip',peer)
            if path == '/api/login':
                await run_in_threadpool(admit,store,'login_ip',peer)
            if path == '/api/voice/transcribe' and not await run_in_threadpool(store.session,request.cookies.get(COOKIE)):
                return JSONResponse({'detail':'Please sign in first.'},401,headers={'Cache-Control':'no-store'})
            if path.startswith('/ops/knowledge/') and request.method == 'POST' and len(settings.operator_password)<24:
                return JSONResponse({'detail':'Not found'},404)
            if path.startswith('/ops/') and len(settings.operator_password)>=24 and not operator_browser(settings.operator_password,request.headers.get('authorization','')):
                await run_in_threadpool(admit,store,'operator_ip',peer)
                return JSONResponse({'detail':'Operator access required'},401,headers={'WWW-Authenticate':'Basic realm="Servicing Operations"','Cache-Control':'no-store'})
            if path.startswith('/ops/knowledge/') and request.method == 'POST':
                await run_in_threadpool(admit,store,'operator_write',peer)
        except HTTPException as exc:
            return JSONResponse({'detail':exc.detail},exc.status_code,headers={**(exc.headers or {}),'Cache-Control':'no-store'})
        with span("http.request") as trace:
            if trace: trace.set_attribute("http.request.method",request.method)
            response=await call_next(request)
            if trace:
                trace.set_attribute("http.response.status_code",response.status_code)
                if response.status_code >= 500:
                    from opentelemetry.trace import Status, StatusCode
                    trace.set_status(Status(StatusCode.ERROR))
                route=request.scope.get("route")
                if route: trace.set_attribute("http.route",getattr(route,"path","unknown"))
        response.headers['X-Content-Type-Options']='nosniff'; response.headers['X-Frame-Options']='DENY'; response.headers['Referrer-Policy']='no-referrer'
        response.headers['Permissions-Policy']='microphone=(self), camera=(), geolocation=()'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self' ws: wss:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.url.path.startswith(('/api/', '/ops/')): response.headers['Cache-Control']='no-store'
        return response
    @app.exception_handler(RequestValidationError)
    async def invalid_input(request,exc): return JSONResponse({'detail':'Invalid request fields.'},422)
    @app.exception_handler(sqlite3.Error)
    async def storage_error(request,exc): return JSONResponse({'detail':'Storage temporarily unavailable. Check account status before retrying an action.'},503)
    try:
        from psycopg import Error as PostgresError
        from psycopg_pool import PoolTimeout
        app.add_exception_handler(PostgresError,storage_error)
        app.add_exception_handler(PoolTimeout,storage_error)
    except ImportError: pass
    @app.exception_handler(Conflict)
    async def conflict_handler(request,exc): return JSONResponse({'detail':str(exc)},409)
    @app.exception_handler(SessionExpired)
    async def expired_handler(request,exc): return JSONResponse({'detail':str(exc)},401)
    def auth(request):
        ctx=store.session(request.cookies.get(COOKIE))
        if not ctx: raise HTTPException(401,'Please sign in first.')
        return ctx
    @app.get('/',include_in_schema=False)
    def home(): return FileResponse(ROOT/'app/static/index.html')
    @app.get('/static/pcm-worklet.js',include_in_schema=False)
    def pcm_worklet(): return FileResponse(ROOT/'app/static/pcm-worklet.js',media_type='application/javascript')
    @app.get('/static/app.js',include_in_schema=False)
    def javascript(): return FileResponse(ROOT/'app/static/app.js',media_type='application/javascript',headers={'Cache-Control':'no-cache'})
    app.mount('/static',StaticFiles(directory=ROOT/'app/static'),name='static')
    def diagnostics(headers):
        return valid_key(settings.operator_password, headers.get('x-operator-key', ''))

    def readiness():
        # The customer data store and validated local knowledge are essential.
        # Do not contact optional network dependencies in the readiness probe.
        with store.db() as c:
            c.execute('SELECT 1').fetchone()
        active = current_engine()
        index = active.assistant.index
        if index.quarantined or not index.chunks:
            raise RuntimeError('Active policy corpus unavailable')
        return active

    def health_details():
        active = readiness()
        index = active.assistant.index
        dependencies = {'database': 'available', 'local_knowledge': 'available',
                        'vector': 'local', 'cache': 'local'}
        if index.remote:
            try:
                dependencies['vector'] = 'available' if index.remote.ready() else 'degraded'
            except Exception:
                dependencies['vector'] = 'degraded'
        if index.shared:
            try:
                dependencies['cache'] = 'available' if index.shared.client.ping() else 'degraded'
            except Exception:
                dependencies['cache'] = 'degraded'
        # Configuration is not a live model probe. Avoid inference charges on health checks.
        provider = active.assistant.provider
        dependencies['inference'] = 'configured_not_probed' if settings.ai_api_key else 'not_configured'
        return {
            'storage': 'postgresql' if settings.database_url else 'sqlite',
            'vector_store': 'qdrant' if settings.qdrant_url else 'memory',
            'cache': 'redis' if settings.redis_url else 'memory',
            'status': 'degraded' if 'degraded' in dependencies.values() else 'ok',
            'dependencies': dependencies, 'mode': settings.ai_mode, 'simulation': True,
            'model': settings.ai_model if settings.ai_mode == 'advanced' else None,
            'audio_provider': bool(provider.audio_key),
            'streaming_audio': bool(provider.gemini and provider.audio_key),
            'corpus_pages': len({(c.document, c.page) for c in index.chunks}),
            'corpus_version': index.version, 'policy_version': index.policy_version,
            'corpus_chunks': len(index.chunks), 'quarantined_pages': len(index.quarantined),
        }

    @app.get('/api/live', include_in_schema=False)
    def live():
        return {'status': 'alive'}

    @app.get('/api/ready', include_in_schema=False)
    def ready():
        try:
            readiness()
        except Exception:
            raise HTTPException(503, 'Essential servicing dependencies unavailable') from None
        return {'status': 'ready'}

    @app.get('/api/health')
    def health(request: Request):
        try:
            details = health_details()
        except Exception:
            raise HTTPException(503, 'Service temporarily unavailable') from None
        if diagnostics(request.headers):
            return details
        return {k: details[k] for k in ('status', 'audio_provider', 'streaming_audio')}

    def require_operator(request: Request):
        if len(settings.operator_password) < 24:
            raise HTTPException(404, 'Not found')
        if not operator_browser(settings.operator_password, request.headers.get('authorization', '')):
            raise HTTPException(401, 'Operator access required', headers={'WWW-Authenticate': 'Basic realm="Servicing Operations"'})

    @app.get('/ops/openapi.json', include_in_schema=False)
    def operator_schema(request: Request):
        require_operator(request)
        return app.openapi()

    @app.get('/ops/', include_in_schema=False, response_class=HTMLResponse)
    def operations(request: Request):
        require_operator(request)
        try:
            details = health_details()
        except Exception:
            details = {'status': 'degraded'}
        return HTMLResponse(render_dashboard(details, store, current_engine().assistant.index.catalog, publication))

    @app.get('/ops/knowledge', include_in_schema=False, response_class=HTMLResponse)
    def knowledge_admin(request: Request, section: Literal['messages', 'metadata'] | None = None):
        require_operator(request)
        if not publication: raise HTTPException(503, 'Knowledge publication is not configured')
        try: return HTMLResponse(render_knowledge(publication, section))
        except FileNotFoundError: raise HTTPException(409, 'Draft changed. Refresh.') from None
        except ExtractionError as exc: raise HTTPException(422, str(exc)[:240]) from None

    @app.get('/ops/knowledge/source/{name}', include_in_schema=False)
    def knowledge_source(name: str, request: Request, revision: str):
        require_operator(request)
        if not publication: raise HTTPException(503, 'Knowledge publication is not configured')
        state = publication.state()
        if revision != (state['draft'] or state['active']):
            raise HTTPException(409, 'Knowledge changed. Refresh before reviewing.')
        if not NAME.fullmatch(name): raise HTTPException(404, 'Source not found')
        directory = publication.directory(revision, bool(state['draft']))
        try:
            if name not in publication.catalog(directory)['documents']:
                raise HTTPException(404, 'Source not found')
            # Read bounded bytes while the draft exists; never render unreviewed content inline.
            with (directory / name).open('rb') as stream:
                data = stream.read(MAX_UPLOAD + 1)
        except FileNotFoundError:
            raise HTTPException(409, 'Knowledge changed. Refresh before reviewing.') from None
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, 'Source exceeds the download limit')
        return Response(data, media_type='application/octet-stream', headers={
            'Content-Disposition': f'attachment; filename="{name}"',
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.post('/ops/knowledge/{operation}', include_in_schema=False)
    async def knowledge_change(operation: str, request: Request):
        require_operator(request)
        if not publication: raise HTTPException(503, 'Knowledge publication is not configured')
        # Basic authentication is ambient in browsers: require a same-origin JSON mutation.
        if request.headers.get('origin') != f'{request.url.scheme}://{request.headers.get("host")}' or 'application/json' not in request.headers.get('content-type',''):
            raise HTTPException(403, 'Same-origin JSON request required')
        limit = MAX_UPLOAD*4//3+65536 if operation == 'upload' else 1_000_000
        data = bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>limit: raise HTTPException(413, 'Request too large')
            data.extend(chunk)
        try:
            body=json.loads(data)
            if not isinstance(body,dict): raise ValueError('Invalid request')
            expected=body.get('expected')
            if operation in ('upload','remove','edit'):
                result=await run_in_threadpool(publication.stage,expected,operation,body.get('name'),body.get('data'))
            elif operation=='publish':
                if 'conversation' in body: raise ValueError('Save service messages separately from document publication.')
                result=await run_in_threadpool(publication.publish,expected,body.get('approved'),body.get('topics'),body.get('excerpts'))
            elif operation=='messages':
                if set(body) != {'expected','conversation'}: raise ValueError('Invalid service-message request.')
                result=await run_in_threadpool(publication.save_messages,expected,body.get('conversation'))
            elif operation=='discard':
                await run_in_threadpool(publication.discard,expected); result=None
            elif operation=='rollback':
                await run_in_threadpool(publication.rollback,expected,body.get('revision')); result=None
            else: raise HTTPException(404,'Unknown operation')
            return {'ok':True,'revision':result}
        except PublicationConflict as exc: raise HTTPException(409,str(exc)) from None
        except ExtractionError as exc: raise HTTPException(422,str(exc)[:240]) from None
        except (ValueError,TypeError,KeyError) as exc:
            # Only explicit validation errors are surfaced; never provider URLs or document bodies.
            if isinstance(exc, ValueError) and type(exc) is ValueError and not isinstance(exc,json.JSONDecodeError):
                raise HTTPException(400, str(exc)[:240]) from None
            raise HTTPException(400,'Invalid knowledge change') from None
        except HTTPException: raise
        except Exception:
            logging.getLogger(__name__).warning('Knowledge operation failed: %s',operation)
            raise HTTPException(503,'Knowledge change failed. The published release remains unchanged.') from None

    @app.post('/api/login')
    def login(body:Login,request:Request,response:Response):
        admit(store,'login_account',body.customer_id.strip().casefold())
        token=store.authenticate(body.customer_id,body.pin)
        if not token: raise HTTPException(401,'Invalid account or access PIN.')
        previous=store.session(request.cookies.get(COOKIE))
        if previous: store.logout(previous['sid'])
        response.set_cookie(COOKIE,token,max_age=28800,httponly=True,samesite='strict',secure=settings.cookie_secure,path='/')
        ctx=store.session(token); return {'name':ctx['name'],'customer_id':ctx['cid']}
    @app.post('/api/logout')
    def logout(request:Request,response:Response):
        ctx=store.session(request.cookies.get(COOKIE))
        if ctx: store.logout(ctx['sid'])
        response.delete_cookie(COOKIE,path='/'); return {'ok':True}
    @app.get('/api/me')
    def me(request:Request):
        ctx=auth(request); return {'name':ctx['name'],'customer_id':ctx['cid']}
    @app.get('/api/overview')
    def overview(request:Request): return store.overview(auth(request)['cid'])
    @app.get('/api/activity')
    def activity(request:Request):
        events = store.activity(auth(request))
        return {'events': events if diagnostics(request.headers) else customer_activity(events)}
    @app.get('/api/conversations')
    def conversations(request:Request):
        return {'conversations':list_conversations(store,auth(request))}
    @app.post('/api/conversations')
    def new_conversation(request:Request):
        ctx=auth(request); admit(store,'history',ctx['cid'])
        return create_conversation(store,ctx)
    @app.get('/api/conversations/{cid}')
    def conversation_history(cid:str,request:Request):
        return {'turns':read_conversation(store,auth(request),cid)}
    @app.post('/api/chat')
    async def chat(body:Chat,request:Request):
        ctx=await run_in_threadpool(auth,request)
        await run_in_threadpool(admit,store,'chat',ctx['cid'])
        if body.conversation_id: ctx['conversation_id']=body.conversation_id
        active = await run_in_threadpool(current_engine)
        result = await active.chat(ctx,str(body.request_id),body.text,body.workflow,body.channel)
        return result if diagnostics(request.headers) else customer_result(result)
    @app.get('/api/policy/{document}')
    def policy(document:str,request:Request,version:str | None = None):
        auth(request)
        engine=current_engine()
        if version is not None and version != engine.assistant.index.policy_version:
            raise HTTPException(409, 'This policy reference belongs to a previous release. Ask your question again.')
        if document not in {c.document for c in engine.assistant.index.chunks}: raise HTTPException(404,'Policy not found')
        index=engine.assistant.index
        name=next((n for n in index.catalog['documents'] if Path(n).stem==document), None)
        if not name: raise HTTPException(404,'Policy not found')
        return FileResponse(index.directory/name,media_type=FORMATS[Path(name).suffix],headers={'X-Content-Type-Options':'nosniff','Cache-Control':'private, no-store'})
    @app.post('/api/voice/transcribe')
    def transcribe(body:AudioInput,request:Request):
        ctx=auth(request); admit(store,'voice',ctx['cid']); provider=engine.assistant.provider
        if not body.synthetic_audio_consent: raise HTTPException(403,'Please review and accept the microphone privacy notice first.')
        if not provider.audio_key: raise HTTPException(503,'Audio provider not configured')
        try: audio=base64.b64decode(body.audio_base64,validate=True)
        except (ValueError,binascii.Error): raise HTTPException(400,'Invalid audio')
        if not audio.startswith(b'\x1a\x45\xdf\xa3') or len(audio)>6_000_000: raise HTTPException(400,'Expected bounded WebM recording')
        t=time.perf_counter()
        try: text=provider.transcribe(audio)
        except Exception: raise HTTPException(502,'Speech provider unavailable')
        auth(request)
        if SENSITIVE.search(text): raise HTTPException(400,'Sensitive speech cannot be processed. Do not speak credentials or personal identifiers.')
        if len(text)>1000: raise HTTPException(422,'Speech is too long. Ask a shorter question.')
        result = {'text': text}
        if diagnostics(request.headers): result['stt_ms'] = round((time.perf_counter()-t)*1000,3)
        return result
    @app.get('/api/voice/speech/{request_id}')
    def speech(request_id:UUID,request:Request):
        ctx=auth(request); admit(store,'voice',ctx['cid']); provider=engine.assistant.provider
        if not provider.audio_key: raise HTTPException(503,'Audio provider not configured')
        with store.db() as c: row=c.execute('SELECT response FROM turns WHERE session_id=? AND request_id=?',(ctx['sid'],str(request_id))).fetchone()
        if not row: raise HTTPException(404,'Turn not found')
        t=time.perf_counter()
        try:
            result=json.loads(row['response']); active=current_engine().assistant.index
            answers=active.catalog['approved_excerpts'] if result.get('metrics',{}).get('policy_version')==active.policy_version else {}
            audio=provider.speak(hosted_speech_text(result,answers))
        except Exception: raise HTTPException(502,'Speech provider unavailable')
        auth(request)
        return Response(audio,media_type=provider.speech_media_type,headers={'X-TTS-Ms':str(round((time.perf_counter()-t)*1000,3))} if diagnostics(request.headers) else {})
    @app.get('/api/voice/stream/{request_id}')
    async def stream_speech(request_id:UUID,request:Request):
        ctx=await run_in_threadpool(auth,request); await run_in_threadpool(admit,store,'voice',ctx['cid']); provider=engine.assistant.provider
        if not provider.gemini or not provider.audio_key: raise HTTPException(503,'Streaming audio unavailable')
        def get_turn():
            with store.db() as c:
                row=c.execute('SELECT response FROM turns WHERE session_id=? AND request_id=?',(ctx['sid'],str(request_id))).fetchone()
            if not row: return None
            result=json.loads(row['response']); active=current_engine().assistant.index
            answers=active.catalog['approved_excerpts'] if result.get('metrics',{}).get('policy_version')==active.policy_version else {}
            return hosted_speech_text(result,answers)
        text=await run_in_threadpool(get_turn)
        if not text: raise HTTPException(404,'Turn not found')
        async def pcm():
            # Revalidate before delivery; disconnect cancels the upstream HTTP stream.
            last_check=0
            async for chunk in provider.stream_speech(text):
                if time.monotonic()-last_check>=1:
                    if not await run_in_threadpool(store.session,request.cookies.get(COOKIE)): return
                    last_check=time.monotonic()
                yield chunk
        return StreamingResponse(pcm(),media_type='application/octet-stream',headers={'X-Audio-Format':'pcm_s16le','X-Audio-Rate':'24000','Cache-Control':'no-store'})
    @app.post('/api/decision')
    def decide(body:Decision,request:Request):
        ctx=auth(request); admit(store,'decision',ctx['cid'])
        if body.conversation_id: ctx['conversation_id']=body.conversation_id
        # Decisions are independent of knowledge releases: execute the stored,
        # authorized proposal even if knowledge publication is unavailable.
        result = engine.decide(ctx,str(body.request_id),body.proposal_id,body.decision)
        return result if diagnostics(request.headers) else customer_result(result)
    @app.websocket('/ws/live-transcription')
    async def live_transcription(ws:WebSocket):
        origin=ws.headers.get('origin'); scheme='https' if ws.url.scheme=='wss' else 'http'
        token=ws.cookies.get(COOKIE); provider=engine.assistant.provider
        if ws.query_params.get('synthetic_audio_consent')!='true' or (origin and origin!=f'{scheme}://{ws.headers.get("host")}') or not provider.gemini or not provider.audio_key:
            await ws.close(code=1008); return
        try:
            await run_in_threadpool(admit,store,'socket_ip',ws.client.host if ws.client else 'unknown')
            ctx=await run_in_threadpool(store.session,token)
            if not ctx: raise HTTPException(401)
            await run_in_threadpool(admit,store,'voice',ctx['cid'])
        except HTTPException:
            await ws.close(code=1008); return
        await ws.accept()
        acquired=False
        try:
            await asyncio.wait_for(provider.live_slots.acquire(),2); acquired=True
            from app.voice.live_voice import relay
            await relay(ws,store,token,provider)
        except Exception:
            # Do not expose provider error URLs or raw messages.
            try: await ws.send_json({'type':'error','message':'Live transcription unavailable. Try voice again or use text.'})
            except Exception: pass
        finally:
            if acquired: provider.live_slots.release()
            try: await ws.close()
            except Exception: pass
    @app.websocket('/ws/conversation')
    async def conversation(ws:WebSocket):
        origin=ws.headers.get('origin'); scheme='https' if ws.url.scheme=='wss' else 'http'
        if origin and origin!=f'{scheme}://{ws.headers.get("host")}': await ws.close(code=1008); return
        token=ws.cookies.get(COOKIE)
        try: await run_in_threadpool(admit,store,'socket_ip',ws.client.host if ws.client else 'unknown')
        except HTTPException: await ws.close(code=1008); return
        if not await run_in_threadpool(store.session,token): await ws.close(code=1008); return
        await ws.accept()
        try:
            while True:
                frame=await asyncio.wait_for(ws.receive(),120)
                if frame['type']=='websocket.disconnect': return
                text=frame.get('text')
                if text is None or len(text.encode('utf-8'))>16384:
                    await ws.close(code=1009); return
                ctx=await run_in_threadpool(store.session,token)
                if not ctx: await ws.close(code=1008); return
                try:
                    await run_in_threadpool(admit,store,'chat',ctx['cid'])
                    body=Chat.model_validate_json(text)
                    if body.conversation_id: ctx['conversation_id']=body.conversation_id
                    await ws.send_json({'type':'accepted','request_id':str(body.request_id)})
                    active=await run_in_threadpool(current_engine)
                    result=await active.chat(ctx,str(body.request_id),body.text,body.workflow,body.channel)
                    await ws.send_json({'type':'result','request_id':str(body.request_id),'result':result if diagnostics(ws.headers) else customer_result(result)})
                except SessionExpired: await ws.close(code=1008); return
                except HTTPException as exc:
                    await ws.send_json({'type':'error','message':exc.detail}); await ws.close(code=1008); return
                except (ValidationError,Conflict) as e: await ws.send_json({'type':'error','message':'Invalid or conflicting request.'})
        except WebSocketDisconnect: pass
        except Exception:
            logging.getLogger(__name__).warning('Conversation socket closed unexpectedly')
            try: await ws.close(code=1011)
            except RuntimeError: pass
    return app

app=create_app()
