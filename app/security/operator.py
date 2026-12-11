"""Local operator authentication and explicit customer response projections."""
import base64
import binascii
import hmac


def valid_key(configured: str, supplied: str) -> bool:
    return bool(len(configured) >= 24 and supplied and hmac.compare_digest(
        configured.encode('utf-8'), supplied.encode('utf-8')))


def operator_browser(configured: str, authorization: str) -> bool:
    if not authorization.startswith('Basic '):
        return False
    try:
        raw = base64.b64decode(authorization[6:], validate=True).decode('utf-8')
        username, password = raw.split(':', 1)
    except (ValueError, UnicodeError, binascii.Error):
        return False
    return username == 'operator' and valid_key(configured, password)


def customer_result(result: dict) -> dict:
    """Never return internal planning, tracing or provider diagnostics to customers."""
    keys = ('workflow', 'status', 'text', 'data', 'proposal', 'citations', 'voice_visibility', 'support_contacts')
    public = {k: result[k] for k in keys if k in result}
    if public.get('citations'):
        # Never label an older persisted response as belonging to a new policy release.
        public['policy_version'] = result.get('metrics', {}).get('policy_version') or 'previous-policy'
        public['citations'] = [{k: item[k] for k in ('id', 'document', 'page') if k in item}
                               for item in public['citations']]
    return public


def customer_activity(events: list) -> list:
    return [{'event': e['event'], 'created': e['created'],
             'detail': {k: e['detail'][k] for k in ('status', 'reference') if e['detail'].get(k)}}
            for e in events]
