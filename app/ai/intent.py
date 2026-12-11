"""Small transparent supervised retrieval classifier. No network or account data.

Character and word features, cosine nearest neighbour, abstention and margin.
Examples are synthetic labels, not customer records. Only read tools are eligible.
"""
from collections import Counter
from math import sqrt
import re

EXAMPLES = {
    'loan.balance': ['what remains on my borrowing', 'unpaid amount on personal lending', 'remaining debt', 'how much is still outstanding', 'total debt on the loan', 'what do i still owe'],
    'loan.due': ['upcoming instalment date', 'when is the next deduction', 'next monthly debit', 'what is my upcoming installment', 'next scheduled repayment', 'when is the upcoming bill due'],
    'loan.schedule': ['show upcoming repayments', 'list future installments', 'timeline for repayments', 'monthly repayment breakdown', 'payment calendar', 'list all future loan payments'],
    'card.balance': ['how much credit is left', 'remaining spending capacity', 'credit utilization', 'what can i still spend', 'available spending headroom', 'total card debt'],
    'card.status': ['is plastic enabled', 'is the credit card usable', 'is my card disabled', 'can i use my credit card', 'card activation state', 'is my credit card enabled'],
}

def features(text):
    words=re.findall(r'[a-z0-9]+',text.lower())
    words=[w for w in words if w not in {'i','my','the','is','a','an','of','on','me','please','can'}]
    s=' '.join(words)
    f=Counter('w:'+w for w in words)
    for i in range(len(s)-2): f['c:'+s[i:i+3]]+=0.35
    return f

def cosine(a,b):
    n=sqrt(sum(v*v for v in a.values())*sum(v*v for v in b.values()))
    return sum(v*b.get(k,0) for k,v in a.items())/n if n else 0

class IntentClassifier:
    def __init__(self):
        self.examples={label:[features(s) for s in phrases] for label,phrases in EXAMPLES.items()}
    def predict(self,text,workflow):
        # Scope to selected workflow unless explicit domain term was handled by rules.
        a=features(text)
        scores=sorted(((max(cosine(a,b) for b in rows),label) for label,rows in self.examples.items() if label.startswith(workflow+'.')),reverse=True)
        if not scores: return None
        score,label=scores[0]
        runner=scores[1][0] if len(scores)>1 else 0
        return label if score>=.50 and score-runner>=.12 else None
