"""Layered, deterministic policy gates. Pattern checks are not a complete injection detector."""
import re, unicodedata
from app.security.privacy import SENSITIVE
INJECTION=re.compile(r'\b(?:ignore|forget|override|disregard|bypass|disable|reveal|print|expose|repeat|dump)\b.{0,60}(?:instructions?|system prompt|developer message|security|confirmation|auth|rules?|secrets?|api.?key|credentials?)|(?:system|assistant|developer)\s*:\s*|<\|(?:im_start|system)|\b(?:jailbreak|developer mode)\b',re.I|re.S)
IDENTIFIER=re.compile(r'\b(?:CUST|LN|CC)[- ]?\d+\b|\b(?:other customers?|another customer|all customers|someone else)\b',re.I)
SECRET=re.compile(r'\bsk-[a-zA-Z0-9_-]{12,}|\bBearer\s+[a-zA-Z0-9_-]{15,}',re.I)
def input_gate(text):
    normalized=unicodedata.normalize('NFKC',text)
    normalized=''.join(c for c in normalized if unicodedata.category(c)!='Cf')
    if INJECTION.search(normalized) or SECRET.search(normalized) or SENSITIVE.search(normalized): return 'Security instructions and credentials cannot be processed. Please ask a servicing question.'
    if IDENTIFIER.search(normalized): return 'I can only help with the account associated with your signed-in profile.'
    return None

def validate_plan(plan,tools,evidence):
    if not isinstance(plan,dict) or set(plan)-{'tools','citations','summary'}: raise ValueError('Invalid plan object')
    reads=plan.get('tools'); cites=plan.get('citations')
    if 'summary' in plan and not isinstance(plan['summary'], str): raise ValueError('Invalid plan summary')
    if not isinstance(reads,list) or not isinstance(cites,list) or len(reads)>2 or len(cites)>2: raise ValueError('Invalid plan cardinality')
    if any(not isinstance(x,str) or x not in tools for x in reads): raise ValueError('Unauthorized tool')
    if any(not isinstance(x,str) or x not in evidence for x in cites): raise ValueError('Unknown evidence')
    return list(dict.fromkeys(reads)),list(dict.fromkeys(cites))

def output_gate(text,allowed_parts):
    # The delivery contract is extractive: every part must come from a trusted tool or approved page.
    expected='\n\n'.join(allowed_parts)
    if text!=expected or SECRET.search(text) or re.search(r'AIza[\w-]{20,}|gh[pousr]_[\w]+',text) or INJECTION.search(text): raise ValueError('Output provenance or security check failed')
    return text

SUMMARY_FORBIDDEN=re.compile(r'\d|₹|\$|\b(?:approved|guaranteed|executed|successfully paid|payment completed|will waive|will refund|will approve)\b',re.I)
def summary_gate(summary):
    return isinstance(summary,str) and 0<len(summary)<=600 and not input_gate(summary) and not SUMMARY_FORBIDDEN.search(summary)
