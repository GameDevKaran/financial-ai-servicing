from app.core.config import ROOT

from app.retrieval.chunking import page_spans, MAX_WORDS, MAX_CHARS, MAX_CONTEXT_CHARS
from app.retrieval.extraction import extract_document
from app.retrieval.knowledge import PolicyIndex
from app.retrieval.catalog import CATALOG
import copy
from app.retrieval.extraction import save_extraction


def test_chunk_windows_preserve_source_and_exceptions():
    lead = ' '.join(f'Clause {i} requires customer review before any request can proceed.' for i in range(20))
    exception = 'A payment deferral is not automatic. Only written approval changes the due date.'
    text = lead + ' ' + exception + ' ' + lead
    spans = page_spans(text)
    assert spans == page_spans(text)
    assert spans[0].start == 0 and spans[-1].end == len(text)
    for span in spans:
        assert len(text[span.start:span.end]) <= MAX_CHARS
        assert len(text[span.start:span.end].split()) <= MAX_WORDS
        assert span.context_start <= span.start < span.end <= span.context_end
        assert span.context_end-span.context_start <= MAX_CONTEXT_CHARS
    assert all(a.end >= b.start for a,b in zip(spans,spans[1:]))
    assert any(exception in text[s.context_start:s.context_end] for s in spans)


def test_text_sections_and_index_provenance(tmp_path):
    source = tmp_path/'RULES.md'
    source.write_text('# Eligibility\n\nCustomers must request assistance before approval.\n\n# Exceptions\n\n' + ' '.join('A scheduled repayment is not deferred without written approval.' for _ in range(60)), encoding='utf-8')
    snapshot = extract_document(source)
    assert snapshot['pages'][0]['text'].startswith('# Eligibility')
    assert snapshot['pages'][1]['text'].startswith('# Exceptions')
    catalog = copy.deepcopy(CATALOG)
    catalog['documents'] = {source.name: snapshot['source_sha256']}
    catalog['extractions'] = {source.name: save_extraction(tmp_path, source.name, snapshot)}
    catalog['topics'] = {}; catalog['approved_excerpts'] = {}
    idx = PolicyIndex(tmp_path, catalog=catalog)
    assert not idx.quarantined
    for chunk in idx.chunks:
        original = snapshot['pages'][chunk.page-1]['text']
        assert chunk.text == original[chunk.start:chunk.end]
        assert chunk.evidence()['text'] in original
        assert chunk.text in chunk.evidence()['text']
    results, _, _ = idx.search('scheduled repayment deferred approval')
    assert results[0]['page'] >= 2
    assert 'not deferred' in results[0]['text']
    assert idx.version == PolicyIndex(tmp_path, catalog=catalog).version


def test_actual_parent_child_overlap():
    idx=PolicyIndex(ROOT/'knowledge'); chunks=[c for c in idx.chunks if c.document=='LOAN-01' and c.page==1]; assert len(chunks)>=2; assert chunks[0].text.split()[-10:]==chunks[1].text.split()[:10]; assert chunks[0].parent==chunks[1].parent
