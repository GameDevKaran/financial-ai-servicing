"""Pre-publication validation. A hash is an integrity check, not an approval decision."""
import hashlib
import re
from pathlib import Path
from app.retrieval.knowledge import PolicyIndex
from app.retrieval.catalog import CATALOG, canonical
from app.security.guardrails import input_gate, output_gate
from app.retrieval.extraction import NAME, load_extraction, inspect_pdf
from app.retrieval.contacts import registry

# Conversational aliases must never shadow account or action routing.
SOCIAL_WORDS = frozenset(
    "hi hello hey yo good morning afternoon evening night namaste thanks thank you "
    "thankyou a lot very much many how are doing is it going welcome well come "
    "no problem bye goodbye see help what can do please okay ok greetings "
    "cheers appreciate fine today there kindly assistance need".split()
)


def validate_messages(entries):
    if not isinstance(entries, list) or len(entries) != len(CATALOG["conversation"]):
        raise ValueError("Keep the existing service message categories.")
    expected = {entry["id"] for entry in CATALOG["conversation"]}
    ids, aliases = set(), set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"id", "phrases", "reply"}:
            raise ValueError("Invalid service message fields.")
        category, phrases, reply = entry["id"], entry["phrases"], entry["reply"]
        if not isinstance(category, str) or category not in expected or category in ids:
            raise ValueError("Invalid or duplicate service message category.")
        ids.add(category)
        if (not isinstance(reply, str) or not 1 <= len(reply.strip()) <= 300
                or len(reply) > 300 or input_gate(reply) or re.search(r"[0-9₹$€]|https?://|[<>]", reply, re.I)
                or re.search(r"\b(?:guaranteed|successfully paid|payment completed|will waive|will refund|will approve|share your|send your)\b", reply, re.I)):
            raise ValueError(f"{category}: replies must be short public text without credentials, amounts, links or financial promises.")
        output_gate(reply, [reply])
        if not isinstance(phrases, list) or len(phrases) > 20:
            raise ValueError(f"{category}: use at most 20 phrases per service message.")
        for phrase in phrases:
            if not isinstance(phrase, str) or len(phrase) > 80:
                raise ValueError(f"{category}: invalid service message phrase.")
            key = canonical(phrase)
            if not re.fullmatch(r"[a-z]+(?: [a-z]+){0,7}", key):
                raise ValueError(f"{category}: each alias must contain one to eight English words.")
            if key in aliases:
                raise ValueError(f"{category}: duplicate alias '{key}' (case and trailing punctuation are ignored).")
            unsupported = sorted(set(key.split()) - SOCIAL_WORDS)
            if unsupported:
                raise ValueError(f"{category}: unsupported conversational word(s): {', '.join(unsupported)}. Use the supported vocabulary; account, policy and action requests cannot be aliases.")
            aliases.add(key)



def validate_release(directory: Path, catalog=None) -> dict:
    catalog = CATALOG if catalog is None else catalog
    documents = catalog['documents']
    if not documents or len(documents) > 200:
        raise ValueError('Release must contain 1–200 approved public documents')
    files = {p.name: p for p in directory.iterdir() if p.is_file() and p.name != 'catalog.json'}
    if set(files) != set(documents):
        raise ValueError('Document inventory does not match the reviewed catalog')
    if len({Path(name).stem.casefold() for name in files}) != len(files):
        raise ValueError('Document identifiers must be unique')
    extracted = directory / 'extracted'
    expected_sidecars = {name + '.json' for name in catalog.get('extractions', {})}
    if (set(p.name for p in extracted.iterdir()) if extracted.exists() else set()) != expected_sidecars or not set(catalog.get('extractions', {})) <= set(files):
        raise ValueError('Extraction inventory does not match the reviewed catalog')
    expected_pages = set()
    for name, expected_hash in documents.items():
        if not NAME.fullmatch(name):
            raise ValueError('Invalid policy document name')
        path = files[name]
        if path.is_symlink() or path.stat().st_size > 20_000_000:
            raise ValueError(f'Invalid or oversized document: {name}')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
            raise ValueError(f'Unapproved document revision: {name}')
        records = load_extraction(directory, name, catalog)
        if path.suffix == '.pdf':
            reader = inspect_pdf(path)
            count = len(reader.pages)
            if records is not None and len(records) != count:
                raise ValueError(f'Extraction page count mismatch: {name}')
        else:
            count = len(records)
        expected_pages.update(f'{path.stem}:p{i}' for i in range(1, count + 1))
    index = PolicyIndex(directory, catalog=catalog)
    registry(index)
    pages = {f'{c.document}:p{c.page}': c.parent for c in index.chunks}
    if index.quarantined or set(pages) != expected_pages:
        raise ValueError('Policy release contains unsafe, unreadable or empty pages')
    for page, excerpt in catalog['approved_excerpts'].items():
        if not isinstance(excerpt, str) or not excerpt.strip() or excerpt not in pages.get(page, ''):
            raise ValueError(f'Approved excerpt does not match source page: {page}')
    for page, topic in catalog['topics'].items():
        if page not in pages or not isinstance(topic, str) or not topic.strip():
            raise ValueError(f'Invalid or obsolete topic: {page}')
    validate_messages(catalog['conversation'])
    return {'documents': len(files), 'pages': len(pages), 'chunks': len(index.chunks)}
