"""Deterministic source-aligned windows for reviewed normalized page text.

No summarization or generated text in the index. Character spans point into
reviewed extraction, not the binary PDF. Never span document/page boundaries.
"""
import re
from dataclasses import dataclass

VERSION = 'sentence-window-v1'
MAX_WORDS = 96
MAX_CHARS = 1200
OVERLAP_WORDS = 16
MAX_CONTEXT_CHARS = 3600

@dataclass(frozen=True)
class Span:
    start: int
    end: int
    context_start: int
    context_end: int


def page_spans(text: str) -> list[Span]:
    words = list(re.finditer(r'\S+', text))
    if not words:
        raise ValueError('Cannot index empty page')
    if any(len(w.group()) > MAX_CHARS for w in words):
        raise ValueError('Source contains an excessively long unbroken word')
    # Punctuation is a heuristic; avoid obvious abbreviations and decimals.
    stops = {i+1 for i, w in enumerate(words)
             if re.search(r'[.!?][\"”\')\]]?$', w.group())
             and not re.fullmatch(r'(?:[A-Za-z]\.|(?:Mr|Mrs|Ms|Dr|No|Rs|vs|etc)\.)', w.group(), re.I)}
    windows = []
    start = 0
    while start < len(words):
        end = start + 1
        while end < len(words) and end-start < MAX_WORDS and words[end].end()-words[start].start() <= MAX_CHARS:
            end += 1
        if end < len(words):
            preferred = [i for i in stops if max(start+1, end-20) <= i <= end]
            if preferred:
                end = max(preferred)
        windows.append((start, end))
        if end == len(words):
            break
        # At least one word of progress, even when a single long word fills a window.
        start = max(start+1, end-OVERLAP_WORDS)
    result = []
    for i, (a,b) in enumerate(windows):
        lo = windows[max(0,i-1)][0]
        hi = windows[min(len(windows)-1,i+1)][1]
        # Three bounded neighboring windows preserve qualifiers/exception context.
        span = Span(words[a].start(),words[b-1].end(),words[lo].start(),words[hi-1].end())
        if span.context_end-span.context_start > MAX_CONTEXT_CHARS:
            span = Span(span.start,span.end,span.start,span.end)
        result.append(span)
    # Validate source coverage, including every word; whitespace gaps are harmless.
    cursor = 0
    for span in result:
        if span.start > cursor and text[cursor:span.start].strip():
            raise ValueError('Chunk coverage gap')
        cursor = max(cursor, span.end)
    if text[cursor:].strip():
        raise ValueError('Chunk coverage incomplete')
    return result
