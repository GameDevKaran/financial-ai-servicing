"""Local, bounded document extraction. Persist the reviewed text; never OCR on chat.
OCR is text recognition, not a proof of table, figure or policy semantics.
"""
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unicodedata
from collections import Counter

from pypdf import PdfReader
from app.security.guardrails import INJECTION, SECRET, IDENTIFIER
from app.security.privacy import SENSITIVE
from app.retrieval.contacts import extract_contacts, valid_contact

FORMATS = {'.pdf': 'application/pdf', '.md': 'text/plain', '.txt': 'text/plain',
           '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.(?:pdf|md|txt|png|jpg|jpeg)\Z')
MAX_UPLOAD = 10_000_000
MAX_PAGE_TEXT = 16_000
MAX_DOCUMENT_TEXT = 300_000
MAX_OCR_PAGES = 12
MIN_OCR_CONFIDENCE = 70.0
# Block likely actual identifiers/credentials; ordinary policy warnings about PINs are allowed.
PRIVATE_VALUE = re.compile(r'\b(?:AIza[\w-]{20,}|gh[pousr]_[\w]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\d{10,}|[A-Z]{5}\d{4}[A-Z])\b|\b(?:password|pin|otp|cvv|api\s*key)\s*[:=]\s*\S+', re.I)
STOP = frozenset('a an and are as at be by can could did do does for from had has have he her here him his how i if in into is it its may me more must my no not of on one or our page shall she should so than that the their them then there these they this those to up us was we were what when where which who will with would you your policy policies customer customers document documents please'.split())


class ExtractionError(ValueError):
    """Only controlled, non-content error messages cross the admin API."""


def fail(page, reason):
    raise ExtractionError(f'Page {page}: {reason}')


def clean(text):
    text = unicodedata.normalize('NFKC', text)
    return ' '.join(''.join(c for c in text if unicodedata.category(c) != 'Cf').split())


def checked_text(text, page):
    if '\ufffd' in text or any(unicodedata.category(c) == 'Cc' and c not in '\n\r\t' for c in text):
        fail(page, 'Text encoding is damaged or contains unsupported control characters.')
    text = clean(text)
    if any(len(word) > 256 for word in text.split()):
        fail(page, 'Text contains an excessively long unbroken word. Supply a clean text source.')
    if not re.search(r'[A-Za-z]{2,}', text) or len(text) < 15:
        fail(page, 'No usable text. Supply a clearer scan or accessible text source.')
    if len(text) > MAX_PAGE_TEXT:
        fail(page, 'Extracted text exceeds the page limit. Split the source into smaller documents.')
    if INJECTION.search(text) or SECRET.search(text) or IDENTIFIER.search(text) or PRIVATE_VALUE.search(text):
        fail(page, 'Potential instruction injection or sensitive identifier detected. Review and redact the source.')
    if '\ufffd' in text or any(unicodedata.category(c) == 'Cc' for c in text):
        fail(page, 'Text encoding is damaged or contains unsupported control characters.')
    return text


def inspect_pdf(path):
    try:
        reader = PdfReader(path)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 200:
            raise ExtractionError('Encrypted PDFs or documents outside 1–200 pages are unsupported.')
        root = reader.trailer['/Root']
        if any(key in root for key in ('/OpenAction','/AA','/AcroForm','/Names','/AF')):
            raise ExtractionError('PDF actions, forms and attachments are not supported.')
        for page in reader.pages:
            if any(key in page for key in ('/AA','/AF')) or page.get('/Annots'):
                raise ExtractionError('PDF annotations or actions are not supported.')
        return reader
    except ExtractionError:
        raise
    except Exception:
        raise ExtractionError('The PDF is damaged or cannot be opened. Export a new readable copy.') from None


def raster_content(page):
    # Images inside nested form XObjects and inline images also need review/OCR.
    seen = set()
    def walk(resources, depth=0):
        if depth > 8:
            return True
        resources = resources.get_object() if resources else {}
        xobjects = resources.get('/XObject', {})
        xobjects = xobjects.get_object() if xobjects else {}
        for ref in xobjects.values():
            obj = ref.get_object()
            if id(obj) in seen:
                continue
            seen.add(id(obj))
            if obj.get('/Subtype') == '/Image':
                return True
            if obj.get('/Subtype') == '/Form' and walk(obj.get('/Resources'), depth+1):
                return True
        return False
    contents = page.get_contents()
    return walk(page.get('/Resources')) or bool(contents and any(op == b'INLINE IMAGE' for _, op in contents.operations))


def local_command(args, deadline, page):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        fail(page, 'Local extraction exceeded its time budget. Split the document.')
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=min(20, remaining), check=True,
                                env={**os.environ, 'OMP_THREAD_LIMIT': '1'})
    except FileNotFoundError:
        fail(page, 'Local OCR is unavailable. Install the ingestion tools or supply a searchable document.')
    except subprocess.TimeoutExpired:
        fail(page, 'Local OCR timed out. Split the document or improve the scan.')
    except (OSError, subprocess.CalledProcessError):
        fail(page, 'Local OCR could not process the source. Supply a readable copy.')
    if len(result.stdout) > 2_000_000:
        fail(page, 'OCR output exceeds the extraction limit.')
    return result.stdout


def ocr_image(path, deadline, page):
    # Header and pixel checks before handing an image to the OCR engine.
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as image:
            if image.format not in {'PNG','JPEG'} or getattr(image, 'n_frames', 1) != 1:
                fail(page, 'Only single-frame PNG and JPEG images are supported.')
            if image.width * image.height > 16_000_000:
                fail(page, 'Image exceeds 16 megapixels. Resize it before uploading.')
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((3000, 3000))
            with tempfile.TemporaryDirectory(prefix='policy-ocr-') as directory:
                target = Path(directory) / 'page.png'
                image.save(target)
                raw = local_command(['tesseract', str(target), 'stdout', '-l', 'eng', '--psm', '3', 'tsv'], deadline, page)
    except ExtractionError:
        raise
    except Exception:
        fail(page, 'Image is damaged or unreadable. Supply a valid PNG or JPEG.')
    return parse_ocr_result(raw, page)


def parse_ocr_result(raw, page):
    """Validate OCR output without swallowing actionable quality errors."""
    rows = csv.DictReader(io.StringIO(raw.decode('utf-8', errors='replace')), delimiter='\t', quoting=csv.QUOTE_NONE)
    if not {'text', 'conf', 'block_num', 'par_num', 'line_num'} <= set(rows.fieldnames or []):
        fail(page, 'OCR returned an invalid result.')
    lines = {}
    scores = []
    try:
        for row in rows:
            word = (row.get('text') or '').strip()
            confidence = float(row['conf'])
            if not math.isfinite(confidence) or not -1 <= confidence <= 100:
                fail(page, 'OCR returned an invalid confidence value.')
            if word and confidence < 0:
                fail(page, 'OCR returned a word without a valid confidence value.')
            if word and confidence >= 0:
                key = tuple(row[k] for k in ('block_num','par_num','line_num'))
                lines.setdefault(key, []).append(word)
                scores.append(confidence)
                if re.search(r'\d', word) and confidence < 80:
                    fail(page, 'A numeric OCR token has low confidence. Verify amounts, dates and thresholds against a clearer source.')
    except ExtractionError:
        raise
    except (ValueError, KeyError, TypeError):
        fail(page, 'OCR returned an invalid result.')
    confidence = round(sum(scores) / max(1, len(scores)), 1)
    if not scores or confidence < MIN_OCR_CONFIDENCE or sum(s < 50 for s in scores) > len(scores) * .25:
        fail(page, 'OCR text is missing or below the quality threshold. Supply a clearer scan.')
    return '\n'.join(' '.join(words) for words in lines.values()), confidence


def pdf_ocr(path, number, deadline):
    with tempfile.TemporaryDirectory(prefix='policy-render-') as directory:
        prefix = Path(directory) / 'page'
        local_command(['pdftoppm', '-f', str(number), '-l', str(number), '-scale-to', '2800', '-singlefile', '-png', str(path), str(prefix)], deadline, number)
        return ocr_image(prefix.with_suffix('.png'), deadline, number)


def page_record(number, raw, method, confidence=None, warnings=()):
    try:
        safe, contacts = extract_contacts(raw)
    except ValueError as exc:
        fail(number, str(exc))
    if contacts and method not in {'pdf_text','utf8_text'}:
        fail(number, 'Public support addresses require an accessible text source, not OCR.')
    text = checked_text(safe, number)
    return {'page': number, 'text': text, 'method': method, 'confidence': confidence, 'warnings': list(warnings), **({'contacts':contacts} if contacts else {})}


def extract_document(path):
    """Returns a deterministic reviewed snapshot; no model call, no cloud OCR."""
    suffix = path.suffix
    if not NAME.fullmatch(path.name) or path.stat().st_size > MAX_UPLOAD:
        raise ExtractionError('Unsupported filename or file exceeds 10 MB.')
    deadline = time.monotonic() + 90
    records = []
    if suffix == '.pdf':
        if not path.read_bytes().startswith(b'%PDF-'):
            raise ExtractionError('File extension does not match PDF content.')
        reader = inspect_pdf(path)
        used_ocr = 0
        for number, page in enumerate(reader.pages, 1):
            if time.monotonic() > deadline:
                fail(number, 'Extraction exceeded its time budget. Split the document.')
            try:
                text = page.extract_text() or ''
                has_images = raster_content(page)
            except Exception:
                fail(number, 'PDF text or page layout cannot be decoded.')
            # Preserve native text where possible; OCR supplements image-based content.
            if has_images or len(clean(text)) < 30:
                used_ocr += 1
                if used_ocr > MAX_OCR_PAGES:
                    fail(number, 'Too many OCR pages in one upload. Split the scan into parts of at most 12 OCR pages.')
                recognized, score = pdf_ocr(path, number, deadline)
                if len(clean(text)) < 30:
                    records.append(page_record(number, recognized, 'ocr', score, ['Review OCR against the original page.']))
                else:
                    checked_text(text, number)
                    checked_text(recognized, number)
                    # Full-page OCR may repeat native text. Use one representation, not two contradictory copies.
                    native = set(re.findall(r'\w+', clean(text).casefold()))
                    ocr = set(re.findall(r'\w+', clean(recognized).casefold()))
                    if len(native & ocr) / max(1, len(native)) < .75:
                        fail(number, 'Native text and image OCR disagree substantially. Supply a clean accessible source.')
                    if not set(re.findall(r'\d+(?:[.,]\d+)*', clean(text))) <= set(re.findall(r'\d+(?:[.,]\d+)*', clean(recognized))):
                        fail(number, 'Native and OCR numeric values disagree. Supply a reviewed accessible source.')
                    records.append(page_record(number, recognized, 'mixed_ocr', score, ['Review native text, images and OCR against the original; layout may be lost.']))
            else:
                records.append(page_record(number, text, 'pdf_text', warnings=['Review reading order and any tables or figures.']))
    elif suffix in {'.md', '.txt'}:
        try:
            text = path.read_text(encoding='utf-8-sig')
        except UnicodeError:
            raise ExtractionError('Text documents must use UTF-8 encoding.') from None
        # Reject binary data and external/embedded visual references; do not fetch links.
        if re.search(r'!\[|<\s*(?:img|iframe|script|object)\b', text, re.I):
            raise ExtractionError('Embedded media in Markdown is unsupported. Upload referenced images separately.')
        if len(text) > MAX_DOCUMENT_TEXT:
            raise ExtractionError('Document text exceeds the extraction limit.')
        if '\ufffd' in text or any(unicodedata.category(c) == 'Cc' and c not in '\n\r\t' for c in text):
            raise ExtractionError('Text encoding is damaged or contains unsupported control characters.')
        # Preserve heading boundaries for Markdown and prefer paragraph breaks.
        # Logical sections remain sequential citations, not physical page numbers.
        notes = ['Text section, not a physical page.']
        if suffix == '.md' and any(line.count('|') >= 2 for line in text.splitlines()):
            notes.append('Markdown table detected; verify row and column relationships in the original.')
        blocks = re.split(r'\n\s*\n|(?m:\n(?=#{1,6}\s))', text)
        buffer = []
        def flush():
            if buffer:
                records.append(page_record(len(records)+1, ' '.join(buffer), 'utf8_text', warnings=notes))
                buffer.clear()
        for block in blocks:
            words = block.split()
            if not words:
                continue
            heading = suffix == '.md' and bool(re.match(r'^\s*#{1,6}\s', block))
            if heading and len(' '.join(buffer)) >= 15:
                flush()
            elif len(buffer) >= 100 and len(words) <= 500 and len(buffer) + len(words) > 500:
                flush()
            while len(buffer) + len(words) > 500:
                take = 500 - len(buffer)
                buffer.extend(words[:take]); flush(); words = words[take:]
            buffer.extend(words)
        flush()
    else:
        raw = path.read_bytes()
        if (suffix == '.png' and not raw.startswith(b'\x89PNG\r\n\x1a\n')) or (suffix in {'.jpg','.jpeg'} and not raw.startswith(b'\xff\xd8\xff')):
            raise ExtractionError('Image filename does not match its content.')
        text, confidence = ocr_image(path, deadline, 1)
        records.append(page_record(1, text, 'ocr', confidence, ['Review OCR against the original image.']))
    if not records or len(records) > 200 or sum(len(r['text']) for r in records) > MAX_DOCUMENT_TEXT:
        raise ExtractionError('Document is empty or exceeds the extracted text/page limit.')
    return {'schema': 1, 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'pages': records}


def sidecar(directory, name):
    return directory / 'extracted' / (name + '.json')


def save_extraction(directory, name, snapshot):
    path = sidecar(directory, name)
    path.parent.mkdir(exist_ok=True)
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    # Atomic sidecar writes also protect simultaneous worker initialization.
    import tempfile
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        stream.write(raw); temporary=Path(stream.name)
    try: os.replace(temporary,path)
    finally: temporary.unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()


def load_extraction(directory, name, catalog):
    path = sidecar(directory, name)
    expected = catalog.get('extractions', {}).get(name)
    if not expected:
        if path.exists() or Path(name).suffix != '.pdf':
            raise ExtractionError('Missing extraction approval for source.')
        return None
    try:
        if path.is_symlink() or path.stat().st_size > 1_500_000:
            raise ValueError
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError
        snapshot = json.loads(raw)
        if snapshot['schema'] != 1 or snapshot['source_sha256'] != catalog['documents'][name]:
            raise ValueError
        records = snapshot['pages']
        if not 1 <= len(records) <= 200 or sum(len(r['text']) for r in records) > MAX_DOCUMENT_TEXT:
            raise ValueError
        for i, record in enumerate(records, 1):
            if record['page'] != i or checked_text(record['text'], i) != record['text'] or record['method'] not in {'pdf_text','utf8_text','ocr','mixed_ocr'}:
                raise ValueError
            contacts=record.get('contacts', [])
            if not isinstance(contacts,list) or len(contacts)>30 or any(not valid_contact(contact) for contact in contacts) or contacts and record['method'] not in {'pdf_text','utf8_text'}:
                raise ValueError
        return records
    except (OSError, TypeError, KeyError, ValueError):
        raise ExtractionError('Extracted content is missing, damaged or does not match the reviewed source. Re-upload it.') from None


def auto_topics(name, records):
    """Extract bounded public keywords; no invented facts or approved answer."""
    result = {}
    for page in records:
        words = re.findall(r'[a-z]{3,}', page['text'].lower())
        counts = Counter(w for w in words if w not in STOP and not SENSITIVE.search(w) and not re.search(r'password|passcode|aadhaar|passport|credential|secret|token', w))
        first = {}
        for position, word in enumerate(words):
            first.setdefault(word, position)
        ranked = sorted(counts, key=lambda w: (-counts[w], first[w], w))[:8]
        if ranked:
            topic = ' '.join(ranked)
            if not INJECTION.search(topic) and not SENSITIVE.search(topic):
                result[f'{Path(name).stem}:p{page["page"]}'] = topic
    return result
