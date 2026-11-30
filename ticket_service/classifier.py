"""CLASSIFY_INTENT: bounded rules, independent of ticket IDs or retrieval."""
import re
from typing import Protocol
from .schemas import IntentPrediction

class Classifier(Protocol):
    def classify(self, message: str) -> IntentPrediction: ...

RULES = {
    'password_reset': [r'\bpassword\b', r'\breset\b', r'\bforgot(?:ten)?\b'],
    'account_lock': [r'\block(?:ed|out)?\b', r'\blogin attempts?\b', r'failed sign.in', r'too many .*attempt'],
    'deposit_issue': [r'\bdeposit\w*\b', r'\btop.up\b', r'\bbalance\b', r'\bbank card\b'],
    'withdrawal_issue': [r'\bwithdraw\w*\b', r'\bdeclin\w*\b'],
}

def advice_requested(message):
    # Negation is clause-scoped: a negated policy mention cannot conceal a later request.
    clauses = re.split(r'[.!?;]|\b(?:but|however|also|and)\b', message.lower())
    for clause in clauses:
        clause = re.sub(r"\b(?:no|without) (?:investment|trading|financial) advice\b", '', clause)
        clause = re.sub(r"\b(?:do not|don't) (?:want|need|give me) (?:investment|trading|financial) advice\b", '', clause)
        if re.search(r'\b(policy|prohibit|allowed)\b', clause) and not re.search(r'\b(should i|tell me|recommend)\b', clause):
            continue
        if re.search(r'\b(which|best|recommend)\b.*\b(asset|stock|coin|token|investment)\b|\b(make|guaranteed?)\b.*\b(profit|money|return)\b|\b(should i|when to)\s+(buy|sell|invest)|\b(price|market|asset)\b.*\b(go up|rise|predict|forecast)\b|\b(trading|investment|financial) advice\b', clause):
            return True
    return False

class RuleClassifier:
    name = 'rules-v2'
    def classify(self, message):
        text = message.lower()
        matches = {label: [p for p in patterns if re.search(p, text)] for label, patterns in RULES.items()}
        active = [label for label, hits in matches.items() if hits]
        advice = advice_requested(message)
        if advice:
            return IntentPrediction(intent='trading_advice_request', confidence=0.95,
                matched_terms=['trading_advice_request'], conflicting_intents=active, advice_requested=True)
        if not active:
            return IntentPrediction(intent='other', confidence=0.0)
        ranked = sorted(active, key=lambda label: (-len(matches[label]), list(RULES).index(label)))
        best = ranked[0]
        # Login failure is commonly a symptom of a password-reset problem.
        conflicts = [x for x in ranked[1:] if not (best == 'password_reset' and x == 'account_lock')]
        return IntentPrediction(intent=best, confidence=0.9 if not conflicts else 0.55,
            matched_terms=matches[best], conflicting_intents=conflicts)
