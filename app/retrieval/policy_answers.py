"""Reviewed, complete excerpts for the packaged public policy corpus.
The shortcut is allowed only on an exact match to source text and a single citation.
Unknown, modified or paraphrased text must pass the independent verifier.
"""
from app.retrieval.catalog import CATALOG

ANSWERS=CATALOG['approved_excerpts']
TOPICS=CATALOG['topics']
def approved_answer(evidence, answers=None):
    answer=(ANSWERS if answers is None else answers).get(evidence.get('id'))
    # Exact contiguous source match; no arbitrary LLM output is accepted here.
    return answer if answer and answer in evidence.get('text','') else None
