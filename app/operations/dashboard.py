"""Read-only operator view. Render only explicitly selected operational metadata."""
from html import escape
from datetime import datetime, timezone
import json
from app.retrieval.catalog import fingerprint


def render_dashboard(health: dict, store, catalog, publication=None) -> str:
    def cell(value):
        return '<td>' + escape(str(value)) + '</td>'

    def row(*values):
        return '<tr>' + ''.join(cell(v) for v in values) + '</tr>'

    def duration(value):
        return f'{value:.2f} ms' if isinstance(value, (float, int)) else '—'

    def safe_label(value, allowed):
        return value if isinstance(value, str) and value in allowed else '—'

    labels = ('storage', 'vector_store', 'cache', 'status', 'mode', 'model',
              'corpus_version', 'policy_version', 'corpus_pages', 'corpus_chunks', 'quarantined_pages')
    systems = ''.join(row(k.replace('_', ' ').title(), health.get(k, 'Unavailable')) for k in labels)
    systems += ''.join(row('Dependency: ' + name, status) for name, status in health.get('dependencies', {}).items())
    documents = ''.join(row(name, digest[:16], 'Approved in release')
                        for name, digest in sorted(catalog['documents'].items()))
    recent = []
    try:
        with store.db() as connection:
            recent = connection.execute("SELECT created,trace_id,detail FROM audit WHERE event='turn' ORDER BY id DESC LIMIT 20").fetchall()
    except Exception:
        pass
    traces = []
    for entry in recent:
        detail = json.loads(entry['detail'])
        metrics = detail.get('metrics', {})
        cache = 'Answer hit' if metrics.get('answer_cache_hit') else 'Retrieval hit' if metrics.get('retrieval_cache_hit') else '—'
        traces.append(row(datetime.fromtimestamp(entry['created'], timezone.utc).strftime('%H:%M:%S UTC'),
                          str(entry['trace_id'])[:32], duration(metrics.get('total_ms')),
                          duration(metrics.get('model_ms')), cache,
                          safe_label(metrics.get('verification_path'), {'approved_extract', 'cached_approved_extract', 'model_verifier'}),
                          safe_label(detail.get('status'), {'ok', 'clarification', 'confirmation_required', 'executed', 'cancelled', 'rejected', 'already_executed', 'expired'})))
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Servicing Studio | Operations</title><link rel="stylesheet" href="/static/style.css"></head><body>
<header class="top"><div class="brand"><span class="mark">S</span><div><strong>Servicing Studio</strong><small>Private operations</small></div></div><a class="ghost" href="/ops/">Refresh</a></header>
<main class="ops-workspace"><section class="welcome"><div><p class="eyebrow">SERVICE OPERATIONS</p><h1>System overview</h1><p>Read-only diagnostics · No customer records or prompt bodies</p></div><div><a href="/ops/openapi.json">API schema</a> · <a href="http://127.0.0.1:16686/" target="_blank" rel="noopener noreferrer">Open Jaeger</a></div></section>
<div class="ops-grid"><section class="panel monitor"><h2>Runtime status</h2><table class="schedule"><tbody>{systems}</tbody></table></section>
<section class="panel monitor"><h2>Published knowledge</h2><p>Policy revision: {escape(fingerprint(catalog)[:16])}</p><table class="schedule"><thead><tr><th>Document</th><th>SHA-256 prefix</th><th>Release state</th></tr></thead><tbody>{documents}</tbody></table><p><a href="/ops/knowledge">Manage knowledge releases</a></p></section></div>
<section class="panel monitor ops-turns"><h2>Recent turn diagnostics</h2><p>Latest 20 recorded turns, across workers. Search the trace ID as servicing.trace_id in Jaeger.</p><div class="ops-table"><table class="schedule"><thead><tr><th>Time</th><th>Correlation ID</th><th>Total</th><th>Model</th><th>Cache</th><th>Verification</th><th>Status</th></tr></thead><tbody>{''.join(traces) or '<tr><td colspan="7">No recorded diagnostics available.</td></tr>'}</tbody></table></div></section></main><footer>Restricted local operator access · Financial records are not displayed.</footer></body></html>'''
