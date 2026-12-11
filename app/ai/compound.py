"""Conservative, bounded decomposition of explicit multi-question servicing turns.

Not a general natural-language parser. Unknown/ambiguous parts remain visible as
clarifications, and actions must be requested separately.
"""
import re

MAX_PARTS = 3
# Only split conjunctions when the following text starts a recognizable request.
START = (r'(?:what|when|where|why|how|can|could|would|will|is|are|do|does|'
         r'show|check|tell|explain|give|request|pay|repay|settle|lock|unlock|'
         r'freeze|unfreeze|cancel|transfer|change|my|the|loan|card|credit card|'
         r'credit limit|available credit|balance|outstanding|next|emi|repayment|'
         r'schedule|status|due date|foreclosure|hardship|policy|missed|grace|fraud|dispute)\b')
BOUNDARY = re.compile(r'(?:[?;]\s*|(?<=[.!])\s+(?:also,?\s+)?|,\s*(?:and\s+)?|\s+(?:and(?:\s+also)?|also|then)\s+)(?='+START+r')', re.I)
SHARED_BALANCE = re.compile(r"^(?:(?:what is|what's|show(?: me)?|check)\s+)?(?:my\s+)?(?:loan\s+and\s+(?:credit\s+)?card|(?:credit\s+)?card\s+and\s+loan)\s+balances?\s*[?!.]*$", re.I)
ACTION_START = re.compile(r'^(?:(?:please|also|then)\s+)*(?:(?:i\s+(?:want|need)\s+to|can you|could you|would you)\s+)?(?:pay|repay|settle|lock|unlock|freeze|unfreeze|block|request|transfer|cancel|change|delete|send)\b', re.I)


def split_questions(text):
    if re.fullmatch(r"(?:how much (?:do i owe|is outstanding)|what is (?:my |the )?(?:total|combined) balance) (?:on |across |for )?(?:my )?(?:loan and (?:credit )?card|(?:credit )?card and loan)(?: combined| in total)?[?!.]*",text.strip(),re.I):
        return ['What is my loan balance?', 'What is my card balance?']
    # A conditional sentence is one informational question, not separate actions.
    if re.match(r'^\s*(?:if|suppose|assuming|assume|what if)\b',text,re.I):
        return []
    if SHARED_BALANCE.fullmatch(text.strip()):
        return ['What is my loan balance?', 'What is my card balance?']
    from app.ai.dialogue_state import normalize_read
    parts = [p.strip(' ,;') for p in BOUNDARY.split(normalize_read(text)) if p.strip(' ,;')]
    # A background statement followed by one question is one intent. Do not
    # classify narrative clauses as independent servicing tasks.
    if len(parts)==2 and re.match(r'^(?:i (?:took|lost|made|paid|have|had|am|cannot|can.t)|my (?:card|loan|payment))\b',parts[0],re.I) and re.match(r'^(?:what (?:should i do|options do i have)|how much do i (?:still )?owe)\b',parts[1],re.I):
        return []
    # A polite greeting before a single request is not an additional task.
    if len(parts) > 1 and re.fullmatch(r'(?:hi|hello|hey|namaste|good morning|good evening|thanks|thank you)[!.?]*', parts[0], re.I):
        parts.pop(0)
    return parts if len(parts) > 1 else []


def explicit_workflow(text, default):
    loan = bool(re.search(r'\b(?:loan|emi|instal+l?ments?|repayment|mortgage)\b', text, re.I))
    card = bool(re.search(r'\b(?:card|credit limit|available credit)\b', text, re.I))
    return 'loan' if loan and not card else 'card' if card and not loan else default
