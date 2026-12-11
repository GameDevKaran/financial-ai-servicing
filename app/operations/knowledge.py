"""Operator-only knowledge authoring. All content is escaped; no inline script."""
from html import escape
from datetime import datetime, timezone
from collections import Counter
from urllib.parse import quote
from app.retrieval.extraction import load_extraction, ExtractionError
from app.retrieval.contacts import ROLES
from app.retrieval.release import SOCIAL_WORDS


def render_service_messages(current, active):
    fields = []
    for entry in current['conversation']:
        category = escape(entry['id'], quote=True)
        title = escape(entry['id'].replace('_', ' ').title())
        aliases = escape('\n'.join(entry['phrases']))
        reply = escape(entry['reply'])
        fields.append(f'<details class="panel monitor" data-message="{category}"{" open" if not fields else ""}><summary>{title}</summary><label>Matching phrases (one per line; maximum 20)<textarea data-phrases rows="4" maxlength="1620">{aliases}</textarea></label><label>Customer reply<textarea data-reply rows="3" maxlength="300">{reply}</textarea></label></details>')
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Servicing Studio | Service messages</title><link rel="stylesheet" href="/static/style.css"><script src="/static/knowledge-admin.js" defer></script></head><body><header class="top"><div class="brand"><span class="mark">S</span><div><strong>Servicing Studio</strong><small>Private operations</small></div></div><a class="ghost" href="/ops/knowledge">Back to knowledge library</a></header><main class="ops-workspace" id="knowledge" data-active="{escape(active,quote=True)}"><section class="welcome"><div><p class="eyebrow">CONVERSATION SETTINGS</p><h1>Service messages</h1><p>Manage local greetings and acknowledgements independently of policy documents.</p></div></section><section class="panel monitor" id="service-messages"><p>Use unique phrases of one to eight words from the supported conversational vocabulary. Matching ignores case and trailing punctuation. Replies must be public text, without credentials, amounts, links or financial promises. Empty phrase lists disable that category. Saving creates a reversible settings release without changing the document draft or rebuilding embeddings.</p><details class="panel monitor"><summary>Supported conversational vocabulary</summary><p>{escape(", ".join(sorted(SOCIAL_WORDS)))}</p></details><form id="messages-form">{"".join(fields)}<div class="knowledge-actions"><button id="save-messages" type="submit">Save service messages</button><button type="reset" class="ghost">Reset unsaved changes</button></div><p id="knowledge-status" role="status" aria-live="polite"></p></form></section></main><footer>Restricted operator access</footer></body></html>'''

def render_knowledge(publication, section=None):
    state = publication.state()
    active = state['active']
    revision = state['draft'] or active
    current = publication.catalog(publication.directory(active))
    if section == 'messages':
        return render_service_messages(current, active)
    draft = publication.preview(state)
    catalog = draft['catalog'] if draft else current
    directory = publication.directory(revision, bool(draft))
    duplicate_counts = Counter(catalog['documents'].values())
    documents = ''
    contact_rows=[]
    for name, digest in sorted(catalog['documents'].items()):
        url = f'/ops/knowledge/source/{quote(name)}?revision={quote(revision)}'
        duplicate = ' · Duplicate content' if duplicate_counts[digest] > 1 else ''
        try:
            records = load_extraction(directory, name, catalog)
            methods = sorted({r['method'].replace('_', ' ') for r in records}) if records else ['reviewed PDF text']
            for record in records or []:
                for contact in record.get('contacts',[]):
                    contact_rows.append(f'<tr><td>{escape(ROLES[contact["role"]])}</td><td>{escape(contact["email"])}</td><td>{escape(name)} · source {record["page"]}</td></tr>')
            scores = [r['confidence'] for r in records or [] if r['confidence'] is not None]
            detail = ', '.join(methods) + (f' · minimum OCR score {min(scores):.1f}/100' if scores else '')
            detail += ' · Review required' if draft else ' · Published'
        except ExtractionError:
            detail = 'Extraction integrity error — re-upload required'
        documents += f'<tr><td><a href="{escape(url, quote=True)}">{escape(name)}</a>{duplicate}<details><summary>Technical details</summary><small>SHA-256: {escape(digest)}<br>{escape(detail)}</small></details></td><td>{"Extraction issue — re-upload" if detail.startswith("Extraction integrity") else "Needs review" if draft else "Published"}</td><td><button type="button" class="ghost" data-remove="{escape(name, quote=True)}">Remove from draft</button></td></tr>'
    pages = ''
    if draft:
        for page,text in sorted(draft['pages'].items()):
            topic=escape(catalog['topics'].get(page,''),quote=True)
            excerpt=escape(catalog['approved_excerpts'].get(page,''))
            quality = draft.get('quality', {}).get(page, {})
            method = escape(quality.get('method', 'reviewed PDF text').replace('_', ' '))
            confidence = quality.get('confidence')
            score = f' · OCR score {confidence:.1f}/100' if isinstance(confidence, (int,float)) else ''
            notes = ' '.join(escape(w) for w in quality.get('warnings', []))
            chunk_count = draft.get('chunk_counts', {}).get(page, 0)
            pages += f'<details class="panel monitor"><summary>{escape(page)} {"· Review warning" if notes else ""}</summary><p>{notes}</p><p class="knowledge-text">{escape(text)}</p><details><summary>Advanced: extraction and answer settings</summary><p>{method}{score} · {chunk_count} chunks</p><label>Automatically generated topic (optional override)<input data-topic="{escape(page)}" maxlength="200" value="{topic}"></label><label>Exact reviewed answer (optional; enables answer cache only after review)<textarea data-excerpt="{escape(page)}" maxlength="600" rows="3">{excerpt}</textarea></label></details></details>'
    service_messages = '<section id="service-messages" class="panel monitor"><h2>Service messages</h2><p>Manage greetings and common replies separately from document drafts.</p><a class="ghost" id="edit-messages" href="/ops/knowledge?section=messages">Edit service messages</a></section>'
    history = ''.join(f'<tr><td>{escape(item["id"][:12])}</td><td>{datetime.fromtimestamp(item["created"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}</td><td>{"Active" if item["id"]==active else "<button class=\"ghost\" data-rollback=\""+escape(item["id"],quote=True)+"\">Activate</button>"}</td></tr>' for item in reversed(state['history']))
    baseline = 'Active' if active=='bundled' else '<button class="ghost" data-rollback="bundled">Activate</button>'
    review = f'''<section class="panel monitor"><h2>Review and publish draft</h2><p>Compare extracted text with the original files, especially figures and OCR. Metadata is generated automatically. Only approved public content enters hosted embeddings.</p>{pages}<label class="knowledge-check"><input type="checkbox" id="public-approval"> I reviewed all documents and metadata and approve them for public customer access and external AI processing.</label><div class="knowledge-actions"><button id="publish" type="button">Publish reviewed release</button><button id="discard" type="button" class="ghost">Discard draft</button></div></section>''' if draft else '<p>No unpublished changes.</p><details class="panel monitor"><summary>Advanced policy settings</summary><p>Optional reviewed answer shortcuts and routing overrides.</p><button type="button" id="edit">Edit metadata</button></details>'
    contact_table='<details class="panel monitor"><summary>Public support directory</summary><p>Extracted from approved, explicitly labelled public contact declarations. Review each source and address before publication. No addresses are sent to the language model.</p><table class="schedule"><thead><tr><th>Role</th><th>Email</th><th>Source</th></tr></thead><tbody>'+(''.join(contact_rows) or '<tr><td colspan="3">No published contacts</td></tr>')+'</tbody></table></details>'
    sections = review + contact_table + service_messages
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Servicing Studio | Knowledge</title><link rel="stylesheet" href="/static/style.css"><script src="/static/knowledge-admin.js" defer></script></head><body><header class="top"><div class="brand"><span class="mark">S</span><div><strong>Servicing Studio</strong><small>Private operations</small></div></div><a class="ghost" href="/ops/">System overview</a></header><main class="ops-workspace" id="knowledge" data-revision="{escape(revision,quote=True)}" data-active="{escape(active,quote=True)}"><section class="welcome"><div><p class="eyebrow">KNOWLEDGE MANAGEMENT</p><h1>Knowledge library</h1><p>{len(catalog["documents"])} documents · {"Unpublished changes — review required" if draft else "Published"}</p></div></section><p id="knowledge-status" role="status" aria-live="polite"></p><section class="panel monitor"><h2>{"Draft inventory" if draft else "Published inventory"}</h2><table class="schedule"><thead><tr><th>Document</th><th>Status</th><th>Action</th></tr></thead><tbody>{documents}</tbody></table><form id="upload-form"><label>Upload or replace a document<input type="file" id="pdf" accept=".pdf,.md,.txt,.png,.jpg,.jpeg" required></label><p>PDF, Markdown, UTF-8 text, PNG and JPEG · 10 MB per file. Scanned and image-based pages use local English OCR. Same filename replaces the draft source. Failed extraction leaves the existing draft and published release unchanged.</p><button type="submit">Add to draft</button></form></section>{sections}<details class="panel monitor"><summary>Release history</summary><p>Active: {escape(active[:12])}. Up to 20 published releases remain selectable, plus the bundled baseline. Older releases are archived on disk ({len(state.get("archived", []))}). Discard any draft before switching.</p><table class="schedule"><thead><tr><th>Release</th><th>Published</th><th>Action</th></tr></thead><tbody>{history}<tr><td>Bundled baseline</td><td>Initial deployment</td><td>{baseline}</td></tr></tbody></table></details></main><footer>Restricted operator access · No customer records</footer></body></html>'''
