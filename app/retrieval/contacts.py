"""Public contact extraction from explicit document declarations, never model output.

Addresses are kept out of searchable text and external inference. An approved
release is the trust boundary; arbitrary emails, OCR contacts and conflicting
role assignments are rejected rather than guessed.
"""
import re

ROLES = {'general':'General servicing','hardship':'Repayment assistance','fraud':'Fraud support',
         'payment':'Payment reconciliation','complaints':'Complaints','statements':'Statements','card':'Card servicing'}
EMAIL = r'[A-Za-z0-9][A-Za-z0-9._+\-]{0,63}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.[A-Za-z]{2,24}'
DECLARATION = re.compile(r'\bSupport email\s*\(([a-z]+)\)\s*:\s*('+EMAIL+r')(?![\w@+\-])', re.I)


def valid_contact(contact):
    return (isinstance(contact,dict) and set(contact)=={'role','email'} and contact['role'] in ROLES
            and isinstance(contact['email'],str) and len(contact['email'])<=254 and bool(re.fullmatch(EMAIL,contact['email'])))


def extract_contacts(text):
    contacts=[]
    def substitute(match):
        contact={'role':match[1].lower(),'email':match[2].lower()}
        if not valid_contact(contact): raise ValueError('Unsupported public support contact role or address.')
        contacts.append(contact)
        return 'Public support contact for '+ROLES[contact['role']]+'.'
    sanitized=DECLARATION.sub(substitute,text)
    return sanitized,contacts


def registry(index):
    result={}
    for contact in index.contacts:
        role=contact['role']; previous=result.get(role)
        if previous and previous['email']!=contact['email']:
            raise ValueError('Conflicting public support contacts for '+role+'. Resolve the policy sources before publication.')
        result[role]=contact
    return result


def role_for(question):
    # Role selection is a bounded business taxonomy, not an email address map.
    for role,pattern in [('fraud',r'\b(?:fraud|stolen|unauthori[sz]ed)\b'),('hardship',r'\b(?:hardship|restructur\w*|unable to pay|cannot afford|can.t afford|lost (?:my )?job|laid off|no money)\b'),('payment',r'\b(?:reconcil\w*|missing payment|payment (?:dispute|not reflected)|payment reference)\b'),('complaints',r'\b(?:complaint|escalat\w*|frustrat\w*|dissatisf\w*|not helping|not helpful|idiot|terrible service|bad service|unhelpful)\b'),('statements',r'\bstatement\b'),('card',r'\b(?:credit card|card servicing|cash advance)\b')]:
        if re.search(pattern,question or '',re.I): return role
    return 'general'


def support_message(index, question=''):
    contacts=registry(index)
    contact=contacts.get(role_for(question)) or contacts.get('general')
    if not contact:
        return 'Please contact your lender through its official servicing channels. No verified support address is published here.'
    address=contact['email']; label=ROLES[contact['role']]
    demo=address.rsplit('@',1)[-1] in {'example.com','example.org','example.net'} or address.endswith('.invalid')
    suffix=' (demonstration address; not a monitored mailbox)' if demo else ' (listed in the approved policy; delivery is not verified here)'
    return f'{label}: {address}{suffix}.'
