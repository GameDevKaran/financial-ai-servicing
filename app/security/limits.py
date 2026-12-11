"""Bound request sizes before JSON parsing; shared fixed-window admission counters."""
import asyncio
import hashlib
import time
from fastapi import HTTPException
from starlette.responses import JSONResponse

# Keep these limits explicit and testable, not editable by customer or content admins.
# Counts are fixed windows, not a rolling SLA. IP means the actual ASGI peer.
RULES = {
    'api_ip': (600, 60), 'login_ip': (20, 300), 'login_account': (8, 300),
    'operator_ip': (12, 300), 'operator_write': (20, 60), 'chat': (30, 60), 'decision': (30, 60),
    'voice': (12, 60), 'socket_ip': (60, 60), 'history': (30, 60),
}


def admit(store, rule, subject):
    limit, seconds = RULES[rule]
    now = time.time()
    expires = (int(now // seconds) + 1) * seconds
    key = hashlib.sha256(f'{rule}:{subject}:{expires}'.encode()).hexdigest()
    try:
        # No eviction or process-local reset can silently bypass security limits.
        with store.db(True) as c:
            c.execute('DELETE FROM rate_windows WHERE expires<=?', (now,))
            row = c.execute('INSERT INTO rate_windows(key,hits,expires) VALUES(?,1,?) '
                            'ON CONFLICT(key) DO UPDATE SET hits=rate_windows.hits+1 RETURNING hits',
                            (key, expires)).fetchone()
    except Exception:
        raise HTTPException(503, 'Service temporarily unavailable. Try again later.') from None
    if row['hits'] > limit:
        raise HTTPException(429, 'Too many requests. Please wait before trying again.',
                            headers={'Retry-After': str(max(1, int(expires-now)+1))})


class BoundedBody:
    """ASGI admission before Pydantic parsing, including chunked HTTP requests."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] not in ('POST','PUT','PATCH','DELETE'):
            return await self.app(scope, receive, send)
        path = scope['path']
        limit = 16384
        if path == '/api/voice/transcribe': limit = 8_065_536
        elif path == '/ops/knowledge/upload': limit = 14_000_000
        elif path.startswith('/ops/knowledge/'): limit = 1_000_000
        async def reject(status, detail):
            await JSONResponse({'detail': detail}, status, headers={'Cache-Control':'no-store'})(scope, receive, send)
        lengths = [v for k,v in scope['headers'] if k == b'content-length']
        if lengths:
            try:
                if len(lengths) != 1 or not lengths[0].isdigit(): raise ValueError()
                size = int(lengths[0])
            except ValueError:
                return await reject(400, 'Invalid request length.')
            if size > limit: return await reject(413, 'Request too large.')
        body = bytearray()
        try:
            async with asyncio.timeout(15):
                while True:
                    msg = await receive()
                    if msg['type'] == 'http.disconnect': return
                    chunk = msg.get('body', b'')
                    if len(body) + len(chunk) > limit: return await reject(413, 'Request too large.')
                    body.extend(chunk)
                    if not msg.get('more_body'): break
        except TimeoutError:
            return await reject(408, 'Request upload timed out.')
        delivered = False
        async def replay():
            nonlocal delivered
            if delivered: return await receive()
            delivered = True
            return {'type':'http.request', 'body':bytes(body), 'more_body':False}
        await self.app(scope, replay, send)
