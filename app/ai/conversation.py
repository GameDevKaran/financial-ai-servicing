"""Local dialogue boundaries; a reference may prepare, never execute, a payment."""
import re
from app.retrieval.catalog import canonical
from app.retrieval.contacts import role_for

SUPPORT = 'Please contact your lender through its official servicing channels.'
FALLBACK = 'Could you say that another way? I want to make sure I check the right information.'
CRISIS = ('I’m sorry you’re going through this. Your safety matters more than any loan payment. '
          'If you might hurt yourself now, contact local emergency services or go to the nearest emergency department. '
          'If possible, stay with someone you trust and tell them what is happening. '
          'I cannot cancel or waive a loan. For repayment assistance, please contact your real lender’s servicing team. '
          'Do not wait for financial support to respond if you are in immediate danger.')
CRISIS_PATTERN = re.compile(r'\b(?:suicid\w*|sucide|kill\s+my\s*self|end\s+my\s+life|hurt\s+my\s*self|take\s+my\s+own\s+life|don.t\s+want\s+to\s+live)\b', re.I)
HARDSHIP = re.compile(r'\b(?:lost (?:my )?job|laid off|no money|can.t afford|cannot afford|financial difficulty|broked?|bankrupt|forgive (?:me|my loan)|waive my loan|unable to pay)\b', re.I)
DOMAIN = re.compile(r'\b(?:loan|card|emi|instal+l?ments?|repayment|balance|credit|owe|debt|payment|pay|statement|foreclos\w*|hardship|fraud|grace|restructur\w*|settlement|spend|servicing|account|borrow\w*|deduction|refund|interest|mortgage)\b', re.I)
FRUSTRATION = re.compile(r'\b(?:frustrat\w*|irritat\w*|dissatisf\w*|not helping|not helpful|useless|idiot|stupid|terrible service|bad service|unhelpful)\b',re.I)
FOLLOWUP = re.compile(r'^(?:and (?:now|when|how|what)|how much (?:is|was) (?:that|it)|(?:how much|when|what) again|(?:can you )?show (?:me )?(?:the )?(?:complete |full )?breakdown|is it (?:currently )?usable|what if|so (?:i|it|that|my)|will you definitely|where did you get|why|what about|how about)\b', re.I)
# Referential phrasing is shared by the dispatcher and planner; the actual
# account operation still requires scoped context or an explicit intent.
def is_followup(text):
    from app.ai.dialogue_state import normalize_read
    q = canonical(normalize_read(text))
    return bool(FOLLOWUP.search(q) or re.fullmatch(
        r'(?:and )?(?:could you (?:explain|elaborate)(?: on)? (?:that|it)|'
        r'can you explain (?:that|it)|what does (?:that|it) mean|'
        r'how does (?:that|it) work|what happens (?:then|next)|'
        r'what are (?:my|the) options|what should i do next)', q))

NEGATED_ACTION = re.compile(r"\b(?:do not|don't|never|not|forget|cancel|stop)\b[^.!?]{0,55}\b(?:pay|payment|repay|lock|unlock|freeze|unfreeze|request|statement)\b", re.I)


def service_reply(text, configured, prior=None, support=SUPPORT):
    """Returns a safe local reply, or None. Safety is evaluated before the planner."""
    q = canonical(text)
    if CRISIS_PATTERN.search(text): return 'crisis_support', CRISIS
    if re.fullmatch(r'(?:hi|hello|hey)[, !]+(?:good (?:morning|afternoon|evening))', q):
        return 'service_message', configured.get('good morning', ('greeting','Hello. How can I help?'))[1]
    if re.fullmatch(r'(?:what can you (?:actually )?(?:help me with|do)|what (?:services|things) can you (?:help with|do)|how can you (?:help me|assist me))',q):
        return 'service_message', configured.get('help', ('help','I can help with loan and card servicing.'))[1]
    if role_for(q)!='general' and re.search(r'\b(?:email|e-mail|address|contact|support desk|reach|speak to|talk to)\b',q) and not re.search(r'\b(?:request my|send my|pay my|lock my|unlock my)\b',q):
        return 'human_support', support
    if re.search(r'\b(?:real human|human (?:agent|support|assistant|assistance)|(?:speak|talk|connect) (?:me )?(?:to|with) (?:a )?(?:human|person|specialist|agent)|support (?:email|address)|email for (?:further )?support|contact (?:support|a specialist))\b',q):
        opening = 'I’m sorry this has been frustrating. A servicing specialist can review your concern. ' if FRUSTRATION.search(q) else 'A servicing specialist can help with questions I cannot resolve. '
        return 'human_support', opening+support
    if re.search(r'\b(?:home loan|mortgage|car loan|new loan|loan application)\b',q) and re.search(r'\b(?:get|apply|interest|rate|offer|eligible|eligibility)\b',q):
        return 'human_support', 'I don’t have verified information about that product or offer. '+support
    if FRUSTRATION.search(q) and not re.search(r'\b(?:balance|emi|due date|schedule|statement|card status)\b',q):
        return 'dialogue_reply', 'I’m sorry I haven’t been able to help clearly. Tell me what you’re trying to do, and I’ll help with the next step. '+support
    if (re.search(r'\b(?:loan|card|account|payments?)\b',q) and re.search(r'\b(?:currency|denominated|inr|usd|crypto(?:currency)?|dollars?)\b',q) and re.search(r'\b(?:what|which|whether|is|are|can i|do you)\b',q) and not re.search(r'\b(?:balance|due date|how much|schedule|pay|repay|transfer|send|settle)\b',q)) or re.fullmatch(r'(?:can i pay|do you accept|can i repay) (?:my loan |my card |payments )?(?:in )?(?:usd|dollars?|crypto(?:currency)?)',q):
        return 'currency_info', 'This demonstration uses Indian rupees (INR) for loan and card amounts. It records simulated payments only; USD and cryptocurrency payments are not supported.'
    if re.search(r'\b(?:company|lender|bank)\b',q) and re.search(r'\b(?:registered|registration|incorporated|headquarters|based)\b',q):
        return 'human_support', 'I don’t have verified registration or location details for the fictional lender in this demo. '+support
    if re.fullmatch(r"(?:who are you|what are you|are you (?:a bot|human|real|male|female|a man|a woman|lesbian|gay)|what(?:'s| is) your (?:age|gender|name|sexual orientation)|(?:i want to know )?your age|how old are you)",q):
        return 'dialogue_reply', 'I’m a virtual servicing assistant, not a person. I don’t have an age or personal identity, but I can help with your loan and credit card.'
    if re.fullmatch(r'(?:what|huh|sorry|pardon|come again|what did you say)',q):
        if (prior or {}).get('currency_info'):
            return 'currency_info', 'The currency is INR, which means Indian rupees. Payments in this demo are simulated, not real transfers.'
        return 'dialogue_reply', 'Sorry if that wasn’t clear. Could you repeat what you want to know? I can help with loan and card servicing.'
    if not DOMAIN.search(q) and re.search(r'[^\x00-\x7f]',q) and not re.search(r'[a-z]{2,}',q):
        return 'dialogue_reply', 'I didn’t quite catch that. Could you repeat your servicing question in English?'
    if not re.search(r'[\w]',q): return 'clarification', 'I didn’t catch a question. How can I help with your loan or credit card?'
    if re.fullmatch(r'(?:no[, ]+)?i (?:meant|mean) (?:my |the )?(?:credit )?card',q):
        return 'workflow_switch', 'Of course. What would you like to know about your credit card?'
    if re.fullmatch(r'(?:no[, ]+)?i (?:meant|mean) (?:my |the )?loan',q):
        return 'workflow_switch', 'Of course. What would you like to know about your loan?'
    if re.fullmatch(r'(?:actually[, ]+)?(?:forget|cancel|stop) (?:the |my )?(?:payment|lock request|request)',q) or NEGATED_ACTION.search(q) and not re.search(r'\b(?:show|check|tell me)\b',q):
        return 'clarification', 'No action has been executed by this message. If a pending proposal is visible, you can cancel it there. Otherwise, there is nothing to confirm from this message.'
    return None


READ_LABELS = {
    'loan.balance': 'outstanding loan balance', 'loan.due': 'next instalment',
    'loan.schedule': 'repayment schedule', 'card.balance': 'card balance or available credit',
    'card.status': 'card status',
}


def contextual_clarification(prior, workflow):
    """Use only scoped semantic labels, never historical financial values."""
    prior = prior or {}
    reads = prior.get('recent_read_tools', [])
    if len(reads) == 1 and reads[0] in READ_LABELS:
        return f'Are you asking about the {READ_LABELS[reads[0]]} we just discussed, or something else?'
    if prior.get('policy_topics'):
        return 'Do you mean the policy we were discussing, or a different servicing question?'
    return 'Could you say that another way? I can check your next instalment or loan balance.' if workflow == 'loan' else 'Could you say that another way? I can check your card balance, available credit or card status.'


def context_read(text, workflow, prior):
    from app.ai.dialogue_state import normalize_read
    q = canonical(normalize_read(text))
    recent = [name for name in (prior or {}).get('recent_read_tools', [])
              if name.startswith(workflow + '.')]
    # Slot references resolve only against the current conversation's latest
    # relevant account read. They never create a proposal or reuse old amounts.
    if len(recent) == 1:
        if re.fullmatch(r"(?:and )?(?:now|what about now|what is it now|what's it now|is that still current)", q):
            return recent[0]
        if recent[0] in {'loan.balance', 'loan.due', 'card.balance'} and re.fullmatch(r"(?:and )?(?:how much (?:is|was|would) (?:that|it)(?: be| again)?|how much again|what(?: is| was|'s) (?:that|the) amount)", q):
            return recent[0]
    if workflow == 'loan' and recent:
        if re.fullmatch(r'(?:and )?(?:when(?: is| was) (?:it|that) due|when do i (?:need|have) to pay (?:it|that)|(?:what is )?(?:the )?due date|the date|when exactly|when is (?:that|it)|when will (?:that|it) be due)', q):
            return 'loan.due'
        if re.fullmatch(r'(?:and )?(?:(?:can you )?show (?:me )?(?:the )?(?:complete |full )?breakdown|how many (?:are )?(?:left|remaining)|how many more|how many (?:instal+l?ments?|payments) (?:are )?(?:left|remaining|remain)|(?:the )?schedule)', q):
            return 'loan.schedule'
    if re.fullmatch(r'is it (?:currently )?usable', q) and workflow == 'card':
        return 'card.status'
    return None

# High-precision public-topic aliases. These select a retrieval topic, never
# a financial answer. The current release must still provide matching evidence.
TOPIC_HINTS = (
    (r'\b(?:foreclos\w*|early settlement|close (?:my |the )?loan early)\b', 'foreclosure'),
    (r'\b(?:grace period|miss(?:ed|ing)? (?:an? |my |the |next )?(?:emi|instal+l?ment|payment))\b', 'missed instalment'),
    (r'\b(?:hardship|restructur\w*|deferr\w*|lost (?:my )?job|can.t afford|cannot afford|no money|stop paying)\b', 'hardship'),
    (r'\b(?:partial payment|pay (?:only )?half|portion|payment allocation)\b', 'partial payment'),
    (r'\b(?:not reflected|isn.t updated|not updated|payment dispute|reconciliation)\b', 'reconciliation'),
    (r'\b(?:stolen|fraud|unauthori[sz]ed)\b', 'stolen card'),
    (r'\b(?:lock|locking|freeze|freezing)\b', 'temporary card lock'),
)

def topic_hint(text):
    return next((topic for pattern,topic in TOPIC_HINTS if re.search(pattern,text,re.I)), None)


# A narrow, read-only interpretation of common spoken EMI acronyms. Never
# normalize payment commands or assume an amount from a transcript.
SPOKEN_DUE = re.compile(
    r"(?:please\s+)?(?:(?:when|what) (?:is|will be)|when's|what's|how much is) "
    r"(?:my |the )?(?:next|upcoming) "
    r"(?:e[.\s-]*m[.\s-]*i|tmi|monthly (?:payment|instal+l?ment)|instal+l?ment|payment)"
    r"(?: due| due date| amount| be)?[.?!]*", re.I)

def spoken_due_read(text, workflow, channel):
    return channel == 'voice' and workflow == 'loan' and bool(SPOKEN_DUE.fullmatch(text.strip()))


# Dialogue references are deliberately bounded to one immediately preceding
# successful due read. They prepare a fresh proposal, never execute a payment.
PAYMENT_REFERENCE = re.compile(
    r"(?:(?:great|okay|ok|all right|alright|thanks)[,!. ]+)?(?:just )?"
    r"(?:pay (?:it|that|this)(?: amount| instalment| installment| emi)?|"
    r"(?:give|show) me (?:an? |the )?option to (?:click and )?pay(?: (?:it|that|this|my next emi))?|"
    r"(?:i want|i'd like) to pay (?:it|that|this)(?: amount| instalment| installment| emi)?)",re.I)
PAYMENT_HELP = re.compile(
    r"(?:(?:please|just) )?(?:pay (?:my |the )?(?:next|current) bill|"
    r"(?:i want|i need|i would like) (?:an? |the )?option to (?:repay|pay) (?:my |the )?loan|"
    r"(?:i want|i need|i would like) to (?:repay|pay) (?:my |the )?loan|"
    r"(?:give|show) me (?:an? |the )?option to (?:repay|pay) (?:my |the )?loan)",re.I)
PAYMENT_EXPRESSION = re.compile(r"(?:[-−–—]\s*(?:₹\s*)?\d|\d[\d,.]*\s*(?:[-−–—+*/]|minus|plus|times|divided by|to)\s*(?:₹\s*)?\d|\bnegative\s+(?:₹\s*)?\d)",re.I)

def payment_dialogue(text, workflow, prior):
    """Return a safe reference or clarification; never infer a numeric amount."""
    q=canonical(text); prior=prior or {}
    from app.ai.dialogue_state import normalize_read
    q=canonical(normalize_read(q))
    if re.search(r'\b(?:pay|repay|payment|repayment)\b',q) and re.search(r'\d[\d,]*(?:\.\d+)?\s*(?:and|or)\s*(?:₹\s*)?\d',q):
        return 'clarification', 'Please specify one exact positive amount in INR, not multiple amounts. No action has been prepared.'
    if PAYMENT_EXPRESSION.search(q) and (prior.get('payment_clarification') or re.search(r'\b(?:pay|repay|payment|repayment)\b',q)):
        return 'clarification', 'A payment needs one exact positive amount in INR. I can’t use a negative amount, range or calculation to prepare a payment. No action has been prepared.'
    if PAYMENT_REFERENCE.fullmatch(q):
        if workflow=='loan' and prior.get('can_reference_due'):
            return 'next_due', None
        return 'clarification', 'Which payment would you like to make? For a loan, say pay next EMI or give one exact positive amount in INR. No action has been prepared.'
    if PAYMENT_HELP.fullmatch(q):
        if re.search(r'\bbill\b',q):
            if workflow=='loan' and prior.get('can_reference_due'):
                return 'next_due', None
            return 'clarification', 'Do you mean your next loan EMI or your credit card bill? I can prepare a simulated loan payment after you specify the EMI or amount. No action has been prepared.'
        return 'clarification', 'You can pay your next scheduled EMI or specify one exact positive repayment amount in INR. I’ll show a proposal for you to review and confirm. No action has been prepared.'
    return None
