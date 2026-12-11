"""Fail-closed outbound policy for this synthetic, English-language servicing domain.
Only a fixed vocabulary and explicitly approved public documents may enter hosted text inference.
Raw microphone audio cannot be inspected before hosted STT: require explicit demo consent.
"""
import hashlib,re,unicodedata
from pathlib import Path

# No arbitrary proper nouns, numeric values, identifiers, or free-form history.
VOCAB=frozenset('''a about after again all also am an and any are as assistance at available balance before being bill billing block blocked borrow borrower borrowing but by can cannot card cards case change charge charges check clearing closed close complaint complaints confirm confirmation contact could credit current customer customers date day days debit debt defer deferral deferred deferring delay delayed delinquency due dues early emi emis end enough escalation exist existing fee fees financial first for foreclosure foreclose foreclosing fraud freeze frozen from full fully get give grace had hardship has have help how however i if in income information instalment instalments installment installments interest into is it last late left limit loan loans lock locked locking lost make may me minimum missed missing money month months much must my need next no not now of off on one only open or outstanding overdue owe owed paid partial pay payable payment payments penalty pending period plan policy policies posted prevent prior process protect quotation quote rate reach reason receipt reconcile reconciliation reduced remaining repayment repayments repay repaid report request requested requires resolve review refund refunds rules safe schedule scheduled security service servicing settlement settle should show since specialist statement statements status stolen stop support temporary than that the their them then there these they this time to transaction transactions unauthorised unauthorized under unlock unlocked unpaid until up update us use want was waived waiver waivers were what when where whether which while who why will with without would you your zero restructure restructuring restructured authorisation authorization authorizations authorisations allocation allocated allocate approval approved automatically automatic agreement amended balance due missed grace assistance foreclosure prepayment payoff delinquent dispute disputed reflected reference replacement suspension suspended activate active reactivation reactivate eligible eligibility obligation obligations chargeback cancellation cancel account accounts tell explain difference happens happened happen means mean possible options quotation outstanding number amount amounts actually afford half portion job income spend spending breakdown usable hypothetical assume assuming forget forgive assistance difficulty money missed miss combined total source again now morning'''.split())
SENSITIVE=re.compile(r'\b(?:AIza[\w-]{20,}|sk-[\w-]{12,}|gh[pousr]_[\w]+|Bearer\s+[\w.-]{12,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\d{5}[- ]\d{5}|\d{10,}|[A-Z]{5}\d{4}[A-Z]|[A-Z]{4}0[A-Z0-9]{6})\b|\b(?:password|passcode|pin|otp|cvv|cvc|aadhaar|aadhar|passport|api\s*key|private\s*key|social\s*security)\b',re.I)

def topic_vocabulary(topics):
    return frozenset(word for topic in topics.values() for word in re.findall(r'[a-z]+', topic.lower()))

def project_query(text, extra=()):
    normalized=unicodedata.normalize('NFKC',str(text)).lower().replace("n't",' not')
    # Drop the entire sensitive query rather than risk retaining pieces of credentials.
    if SENSITIVE.search(normalized): return ''
    return ' '.join(t for t in re.findall(r'[a-z]+',normalized) if t in VOCAB or t in extra)[:1000]

def is_public_document(path, documents=None):
    if documents is None:
        from app.retrieval.catalog import CATALOG
        documents=CATALOG['documents']
    return documents.get(path.name)==hashlib.sha256(path.read_bytes()).hexdigest()

def hosted_speech_text(result, answers=None):
    # Never send rendered account amounts, names, dates, references, proposals, or action outcomes.
    from app.retrieval.policy_answers import ANSWERS
    text=result.get('text','')
    if result.get('status')=='ok' and not result.get('tools') and not result.get('tool') and text in (ANSWERS if answers is None else answers).values(): return text
    return 'Your secure servicing response is available on screen.'

def public_summary(candidate,evidence):
    """No novel identifiers or arbitrary strings in generated policy prose.
    This is a lexical privacy constraint, not a semantic entailment proof.
    """
    words=lambda text: set(re.findall(r'[a-z]+',text.lower()))
    allowed=set(VOCAB)
    for item in evidence: allowed.update(words(item.get('text','')))
    return not SENSITIVE.search(candidate) and words(candidate)<=allowed
