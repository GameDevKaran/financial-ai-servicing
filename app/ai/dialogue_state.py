"""Read-only dialogue repair. Action authorization remains in the financial router."""
import re
from app.retrieval.catalog import canonical
from app.ai.conversation import DOMAIN

FILLER = re.compile(r'^(?:(?:okay|ok|all right|alright|well|sorry|great|thanks|wait)[, ]+)+', re.I)
REPEAT = re.compile(r"\b(?:repeat|rephrase|say (?:it|that) again|didn.t (?:get|understand)|what (?:were|was) you (?:telling|saying)|what did you say|(?:previous|last) (?:answer|response))\b", re.I)


def normalize_read(text):
    return FILLER.sub('', text.strip()).strip(' ,') or text.strip()


def read_context(history, read_tools):
    """Bounded typed markers, never amounts, raw prompts or proposal payloads."""
    state={'recap_reads':[], 'last_decision':None}
    for result in history:
        if result.get('source')=='explicit_confirmation':
            state['last_decision']={'tool':result.get('tool'),'status':result.get('status')}; break
        if result.get('proposal') or result.get('status')=='ok' and result.get('tool'): break
    for result in history:
        if result.get('source')=='workflow_switch': break
        if result.get('status')!='ok': continue
        reads=[n for n in (result.get('tools') or [result.get('tool')]) if n in read_tools]
        if reads:
            state['recap_reads']=list(dict.fromkeys(reads))[:3]; break
    return state


CAPABILITIES={
    'payment_method':'I can prepare a simulated loan payment for you to review and confirm. This workspace does not perform automatic bank debits or transfer money. I cannot verify an autopay mandate here.',
    'cash_advance':'Available credit is not necessarily available cash. This workspace does not provide cash advances or verify cash withdrawal eligibility.',
}


def repair_intent(text, prior):
    """Select deterministic read-only operations; no mutation may be returned."""
    q=canonical(normalize_read(text)); prior=prior or {}
    if re.search(r'\b(?:pay|repay|transfer|lock|unlock|freeze|block|confirm|approve|request)\b',q) and not re.search(r'\b(?:why|whether|is|are|what|how|can i|do i)\b',q): return None
    if re.search(r'\b(?:auto(?:matic(?:ally)?)?[- ]?(?:pay|debit|deduct)|self[- ]?pay(?:able)?|pay (?:it )?myself|manual(?:ly)? pay)\b',q): return 'capability','payment_method'
    if re.search(r'\b(?:withdraw|cash advance|cash withdrawal|cash out)\b',q) and re.search(r'\b(?:credits?|card|limit|cash advance)\b',q): return 'capability','cash_advance'
    if re.fullmatch(r"(?:my name|(?:what(?:'s| is)|tell me) my name|who am i)",q): return 'profile',None
    if re.fullmatch(r"(?:(?:tell|show) (?:me )?|(?:what is|what's) (?:my )?)?(?:my )?(?:combined|combine|total|overall) (?:debt|depth|outstanding(?: balance)?|amount owed)",q):
        if 'depth' in q: return 'clarify','Did you mean your combined outstanding loan and credit card debt?'
        return 'combined',None
    if re.search(r'\b(?:add|sum|total)\b',q) and re.search(r'\boutstanding\b',q) and re.search(r'\bcredit limit\b',q): return 'card_math',None
    if REPEAT.search(q) or re.fullmatch(r'(?:what|huh|pardon|come again)',q):
        # A new explicit domain question must not be replaced with a stale recap.
        if DOMAIN.search(q):
            return None
        if prior.get('policy_topics') and not prior.get('recent_read_tools'):
            if len(prior['policy_topics']) == 1:
                return 'policy_recap', None
            return 'clarify', 'Which of the policies we discussed would you like me to explain again?'
        reads=prior.get('recent_read_tools') or prior.get('recap_reads') or []
        if reads: return 'recap',reads
        return 'clarify','Sorry, I wasn’t clear. Which loan or credit card detail would you like me to repeat?'
    decision=prior.get('last_decision') or {}
    if decision.get('status') in ('cancelled','expired','rejected') and re.search(r'\b(?:why|not (?:logged|locked)|what happened)\b',q): return 'clarify','The previous action was '+decision['status']+'. No change was made by that action. You can check your current account or card status.'
    return None
