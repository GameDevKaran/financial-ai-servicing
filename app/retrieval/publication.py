"""Single-host immutable knowledge releases, shared by every Compose worker.
The atomic state pointer is the publication boundary. Drafts never enter inference.
"""
import base64
import binascii
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4
import weakref

from app.core.config import ROOT
from app.retrieval.catalog import fingerprint
from app.retrieval.extraction import (NAME, MAX_UPLOAD, ExtractionError, extract_document,
                                      save_extraction, load_extraction, sidecar, auto_topics)
from app.retrieval.knowledge import PolicyIndex
from app.retrieval.release import validate_release, validate_messages
from app.security.guardrails import INJECTION, SECRET
from app.security.privacy import SENSITIVE
from app.servicing.engine import Engine

MAX_RELEASES = 20  # Online rollback window; archived bytes are retained for offline maintenance.
REVISION = re.compile(r'[a-f0-9]{32}\Z')


class PublicationConflict(ValueError):
    pass


class KnowledgePublication:
    def __init__(self, root, engine, settings):
        self.root = Path(root)
        self.base = engine
        self.settings = settings
        self._lock = threading.RLock()
        self._loaded = ('bundled', engine)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / 'releases').mkdir(exist_ok=True)
        (self.root / 'drafts').mkdir(exist_ok=True)

    @contextmanager
    def writer(self):
        # Compose uses Linux and a single Docker volume. No distributed FS guarantee.
        import fcntl
        with (self.root / '.publish.lock').open('a+b') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PublicationConflict('Another knowledge change is in progress.') from None
            yield

    def state(self):
        path = self.root / 'state.json'
        if not path.exists():
            return {'active':'bundled', 'draft':None, 'history':[]}
        return json.loads(path.read_text(encoding='utf-8'))

    def save(self, state):
        temporary = self.root / ('.state-' + uuid4().hex)
        try:
            with temporary.open('w', encoding='utf-8') as stream:
                json.dump(state, stream, ensure_ascii=False)
                stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary, self.root / 'state.json')
            # Once replaced, never report a failed publication and delete its target.
            try:
                fd = os.open(self.root, os.O_RDONLY)
                try: os.fsync(fd)
                finally: os.close(fd)
            except OSError:
                pass
        finally:
            temporary.unlink(missing_ok=True)

    def directory(self, revision, draft=False):
        if revision == 'bundled' and not draft:
            return ROOT / 'knowledge'
        if not isinstance(revision, str) or not REVISION.fullmatch(revision):
            raise ValueError('Invalid release identifier.')
        return self.root / ('drafts' if draft else 'releases') / revision

    @staticmethod
    def catalog(directory):
        return json.loads((directory / 'catalog.json').read_text(encoding='utf-8'))

    def make_index(self, directory):
        provider = self.base.assistant.provider if self.settings.ai_mode == 'advanced' else None
        return PolicyIndex(directory, provider, self.settings.qdrant_url, self.settings.redis_url,
                           catalog=self.catalog(directory))

    def current(self):
        with self._lock:
            revision = self.state()['active']
            if self._loaded[0] == revision:
                return self._loaded[1]
            if revision == 'bundled':
                self._loaded = (revision, self.base)
                return self.base
            directory = self.directory(revision)
            index = self.make_index(directory)
            # Never substitute a different corpus if the pointer is invalid.
            if index.quarantined or not index.chunks:
                raise RuntimeError('Published knowledge is unavailable')
            engine = Engine(self.base.store, self.settings, provider=self.base.assistant.provider, index=index)
            engine.locks = self.base.locks
            engine.chat_locks = self.base.chat_locks
            # Existing requests hold their engine; retire clients only after release.
            for client in (index.remote, index.shared):
                if client: weakref.finalize(engine, client.client.close)
            self._loaded = (revision, engine)
            return engine

    @staticmethod
    def check_upload(raw):
        if not isinstance(raw, str) or len(raw) > (MAX_UPLOAD * 4 // 3 + 8):
            raise ExtractionError('Document exceeds the 10 MB upload limit.')
        try:
            data = base64.b64decode(raw, validate=True)
        except (ValueError, binascii.Error):
            raise ExtractionError('Invalid file upload.') from None
        if not data or len(data) > MAX_UPLOAD:
            raise ExtractionError('A non-empty document up to 10 MB is required.')
        return data

    def stage(self, expected, operation, name, raw=None):
        if operation != 'edit' and (not isinstance(name,str) or not NAME.fullmatch(name)):
            raise ExtractionError('Use letters, digits, hyphens or underscores and a supported extension: pdf, md, txt, png, jpg, jpeg.')
        with self.writer():
            state = self.state()
            if expected != (state['draft'] or state['active']):
                raise PublicationConflict('Knowledge changed. Refresh before editing.')
            source = self.directory(state['draft'], True) if state['draft'] else self.directory(state['active'])
            revision = uuid4().hex
            target = self.directory(revision, True)
            shutil.copytree(source, target)
            try:
                catalog = self.catalog(target)
                path = target / name if operation != 'edit' else None
                if operation == 'upload':
                    data = self.check_upload(raw)
                    path.write_bytes(data)
                    if any(Path(other).stem.casefold() == path.stem.casefold() and other != name for other in catalog['documents']):
                        raise ExtractionError('Another document uses this identifier. Choose a unique filename stem.')
                    try:
                        snapshot = extract_document(path)
                    except ExtractionError as exc:
                        raise ExtractionError(f'{name}: {exc}') from None
                    catalog['documents'][name] = snapshot['source_sha256']
                    catalog.setdefault('extractions', {})[name] = save_extraction(target, name, snapshot)
                elif operation == 'remove':
                    if name not in catalog['documents']: raise ValueError('Document not found.')
                    path.unlink(); del catalog['documents'][name]
                    catalog.get('extractions', {}).pop(name, None)
                    sidecar(target, name).unlink(missing_ok=True)
                elif operation != 'edit': raise ValueError('Unsupported change.')
                # Never carry a reviewed excerpt or topic onto different source bytes.
                if path is not None:
                    for key in ('approved_excerpts','topics'):
                        catalog[key] = {k:v for k,v in catalog[key].items() if not k.startswith(path.stem+':p')}
                if operation == 'upload':
                    catalog['topics'].update(auto_topics(name, snapshot['pages']))
                (target / 'catalog.json').write_text(json.dumps(catalog, indent=2), encoding='utf-8')
                if sum((target / name).stat().st_size for name in catalog['documents']) > 100_000_000:
                    raise ValueError('Combined policy files exceed 100 MB.')
                validation = validate_release(target, catalog)
                if validation['pages'] > 400 or validation['chunks'] > 4000:
                    raise ValueError('Release exceeds the local 400-page or 4000-chunk limit.')
                previous = state['draft']; state['draft'] = revision; self.save(state)
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                raise
            if previous: shutil.rmtree(self.directory(previous, True), ignore_errors=True)
            return revision

    def preview(self, state):
        if not state['draft']: return None
        # Writers serialize pointer updates, so a disappearing old draft is retried by the view.
        directory = self.directory(state['draft'], True)
        catalog = self.catalog(directory)
        index = PolicyIndex(directory, catalog=catalog)
        pages = {f'{c.document}:p{c.page}':c.parent for c in index.chunks}
        quality = {}
        from collections import Counter
        chunk_counts = Counter(f'{c.document}:p{c.page}' for c in index.chunks)
        for name in catalog['documents']:
            records = load_extraction(directory, name, catalog)
            if records:
                quality.update({f'{Path(name).stem}:p{r["page"]}': {k:v for k,v in r.items() if k != 'text'} for r in records})
        return {'catalog':catalog, 'pages':pages, 'quality':quality, 'chunk_counts':dict(chunk_counts)}

    def activate(self, state, revision, catalog, event, *, clear_draft):
        """Commit one immutable release while retaining the previous rollback target."""
        state['history'].append({'id':revision,'created':time.time(),'event':event,'actor':'operator','catalog':fingerprint(catalog)})
        previous_active = state['active']
        history = state['history']
        while len(history) > MAX_RELEASES:
            oldest = next(i for i, item in enumerate(history) if item['id'] not in {previous_active, revision})
            retired = history.pop(oldest)
            state.setdefault('archived', []).append({**retired, 'archived':time.time()})
        state['active'] = revision
        if clear_draft: state['draft'] = None
        self.save(state)

    def save_messages(self, expected, conversation):
        """Publish only public service replies; never read or mutate a document draft.

        The active corpus and policy cache identity are unchanged. No embedding
        or candidate-index build is needed for this configuration-only release.
        """
        validate_messages(conversation)
        with self.writer():
            state = self.state()
            if expected != state['active']:
                raise PublicationConflict('Active settings changed. Reload before saving service messages.')
            source = self.directory(state['active'])
            catalog = self.catalog(source)
            if catalog['conversation'] == conversation:
                return state['active']
            revision = uuid4().hex
            target = self.directory(revision)
            try:
                shutil.copytree(source, target)
                catalog['conversation'] = conversation
                (target / 'catalog.json').write_text(json.dumps(catalog, indent=2), encoding='utf-8')
                self.activate(state, revision, catalog, 'service_messages', clear_draft=False)
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                raise
            return revision

    def publish(self, expected, approved, topics, excerpts):
        if approved is not True: raise ValueError('Review and explicit public-content approval are required.')
        if (topics is not None and not isinstance(topics, dict)) or (excerpts is not None and not isinstance(excerpts, dict)):
            raise ValueError('Invalid page metadata.')
        if any(not isinstance(v,str) or len(v)>200 or not v.strip() or SENSITIVE.search(v) or INJECTION.search(v) for v in (topics or {}).values()):
            raise ValueError('Topics must be short, non-sensitive public phrases.')
        if any(not isinstance(v,str) or len(v)>600 or not v.strip() or SENSITIVE.search(v) or INJECTION.search(v) or SECRET.search(v) for v in (excerpts or {}).values()):
            raise ValueError('Excerpts must be short public source text.')
        with self.writer():
            state = self.state()
            if not state['draft'] or expected != state['draft']:
                raise PublicationConflict('Draft changed. Refresh before publishing.')
            source = self.directory(expected, True)
            revision = uuid4().hex
            target = self.directory(revision)
            shutil.copytree(source, target)
            index = None
            try:
                catalog = self.catalog(target)
                if topics is not None: catalog['topics'] = topics
                if excerpts is not None: catalog['approved_excerpts'] = excerpts
                # A document draft may predate independently saved service messages.
                catalog['conversation'] = self.catalog(self.directory(state['active']))['conversation']
                (target / 'catalog.json').write_text(json.dumps(catalog, indent=2), encoding='utf-8')
                validate_release(target, catalog)
                index = self.make_index(target)
                if index.remote:
                    index.remote.ingest()
                    if not index.remote.ready(): raise RuntimeError('Candidate index incomplete.')
                self.activate(state, revision, catalog, 'publish', clear_draft=True)
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                raise
            finally:
                if index:
                    if index.remote: index.remote.client.close()
                    if index.shared: index.shared.client.close()
            shutil.rmtree(source, ignore_errors=True)
            return revision

    def discard(self, expected):
        with self.writer():
            state = self.state()
            if not state['draft'] or expected != state['draft']:
                raise PublicationConflict('Draft changed. Refresh.')
            state['draft'] = None; self.save(state)
            shutil.rmtree(self.directory(expected, True), ignore_errors=True)

    def rollback(self, expected, revision):
        with self.writer():
            state = self.state()
            if expected != state['active'] or state['draft']:
                raise PublicationConflict('Refresh and discard any draft before switching releases.')
            if revision == expected or revision not in {'bundled',*(r['id'] for r in state['history'])}:
                raise ValueError('Unknown or already active release.')
            directory = self.directory(revision)
            validate_release(directory, self.catalog(directory))
            index = self.make_index(directory)
            try:
                if index.remote and not index.remote.ready(): raise ValueError('Target index unavailable.')
                state['active'] = revision
                # Audit rollback in the same atomic state update; bounded history.
                state['last_rollback'] = {'from':expected,'to':revision,'created':time.time(),'actor':'operator'}
                self.save(state)
            finally:
                if index.remote: index.remote.client.close()
                if index.shared: index.shared.client.close()
