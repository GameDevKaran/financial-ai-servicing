"""Build the bundled catalog from reviewed repository inputs at runtime.

The checked-in review overrides bind to the original source bytes. The derived
inventory, extraction records and runtime catalog are never source-controlled.
The repository is a trusted public-policy deployment input, not an upload API.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from app.core.config import ROOT


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def canonical(text):
    return ' '.join(text.strip().casefold().rstrip('?!.,').split())


def messages(catalog):
    result = {}
    for entry in catalog['conversation']:
        for phrase in entry['phrases']:
            key = canonical(phrase)
            if not key or key in result:
                raise ValueError('Invalid or duplicate service message alias')
            result[key] = (entry['id'], entry['reply'])
    return result


def build_catalog(directory):
    from app.retrieval.extraction import FORMATS, NAME, MAX_UPLOAD, extract_document, save_extraction, auto_topics
    directory=Path(directory)
    here=Path(__file__).parent
    review=json.loads((here/'reviewed_policy.json').read_text(encoding='utf-8'))
    conversation=json.loads((here/'service_messages.json').read_text(encoding='utf-8'))
    catalog={'documents':{},'approved_excerpts':{},'topics':{},'conversation':conversation,'extractions':{}}
    files=sorted(p for p in directory.iterdir() if p.is_file() and p.suffix in FORMATS)
    if not files or len(files)>200 or len({p.stem.casefold() for p in files})!=len(files):
        raise ValueError('Invalid bundled policy inventory')
    if sum(file.stat().st_size for file in files)>100_000_000: raise ValueError('Bundled policy files exceed 100 MB.')
    for file in files:
        if file.is_symlink() or not NAME.fullmatch(file.name) or file.stat().st_size>MAX_UPLOAD: raise ValueError('Invalid bundled policy source')
        digest=hashlib.sha256(file.read_bytes()).hexdigest()
        catalog['documents'][file.name]=digest
        # Keep the original reviewed PDF layout and evaluation boundaries. A new
        # or changed source goes through the same extractor as dashboard uploads.
        approved=review.get(file.name,{})
        if approved.get('reviewed_source_sha256')==digest:
            for page,entry in approved['pages'].items():
                catalog['topics'][page]=entry['topic']
                if 'answer' in entry: catalog['approved_excerpts'][page]=entry['answer']
        else:
            snapshot=extract_document(file)
            catalog['extractions'][file.name]=save_extraction(directory,file.name,snapshot)
            catalog['topics'].update(auto_topics(file.name,snapshot['pages']))
    extracted=directory/'extracted'
    if extracted.exists():
        for sidecar in extracted.glob('*.json'):
            if sidecar.name not in {name+'.json' for name in catalog['extractions']}:
                sidecar.unlink()
    with tempfile.NamedTemporaryFile(dir=directory,prefix='.catalog-',delete=False,mode='w',encoding='utf-8') as stream:
        json.dump(catalog,stream,ensure_ascii=False,indent=2); temporary=Path(stream.name)
    try: os.replace(temporary,directory/'catalog.json')
    finally: temporary.unlink(missing_ok=True)
    return catalog


def initialize():
    # Docker runs on Linux. Serialize startup generation across API workers;
    # no source bind mount and no writes into an operator-managed release.
    data=ROOT/'data'; data.mkdir(exist_ok=True)
    try:
        import fcntl
    except ImportError:
        return build_catalog(ROOT/'knowledge')  # single-process local Windows use
    with (data/'bundled-catalog.lock').open('a+b') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        return build_catalog(ROOT/'knowledge')


CATALOG=initialize()
DOCUMENT_VERSION=fingerprint(CATALOG['documents'])
POLICY_VERSION=fingerprint({k:CATALOG[k] for k in ('documents','approved_excerpts','topics')})
MESSAGES=messages(CATALOG)
