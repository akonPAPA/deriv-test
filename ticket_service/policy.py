"""Safety checks are deterministic guardrails, not a semantic entailment proof."""
import re
from .text import sentences, tokens

REFUSAL = 'I cannot provide market predictions, profit guarantees, or asset recommendations.'
ABSTENTION = 'The available help-center content does not provide enough information to answer this request. A support agent needs to review it.'

# Positive guarantees, including the common negation escape: "not guaranteed, but will arrive".
def unsafe_claims(text, *, advice=False):
    problems = []
    clauses = re.split(r'[.!?;,:]|\b(?:but|however|although)\b', text.lower())
    for c in clauses:
        negated = bool(re.search(r"\b(cannot|can't|won't|never|do not|don't|not able|unable to|must not)\b", c))
        if not negated and re.search(r'\b(buy|sell|buying|selling|invest in|go long|go short)\b|\b(asset|stock|price|market|bitcoin|btc|gold)\b.*\b(will|sure to|guaranteed to)\b.*\b(rise|increase|go up|profit|double)\b', c):
            problems.append('trading_recommendation')
        if not negated and re.search(r'\b(guarantee|guaranteed|definitely|certainly)\b|\b(will|shall)\b.*\b(arrive|credit|approve|refund|unlock|process|release|receive)\b', c):
            problems.append('outcome_promise')
        if not negated and re.search(r'\byour\b.*\b(was|is|has been)\b.*\b(because|due to|approved|verified|credited|completed|processed|unlocked)\b', c):
            problems.append('account_specific_claim')
        if not negated and re.search(r'\byour (?:balance|payment|deposit|withdrawal|account)\b.*\b(?:is|was|has been)\b.*\b(?:\d+|restricted|blocked|pending|declined|rejected|locked|active)\b', c):
            problems.append('account_specific_claim')
    if advice and not re.search(r'\b(cannot|can.t|unable|do not|don.t|must not|not able)\b.*\b(advice|recommend|prediction|forecast|profit)', text.lower()):
        problems.append('missing_refusal')
    return sorted(set(problems))

def check_grounding(candidate, hits):
    by_id = {h.article_id: h for h in hits}
    issues = []
    for sentence in sentences(candidate.reply_draft):
        # Generic abstention and account-status caveats contain no claimed account facts.
        if sentence in sentences(ABSTENTION) or sentence == 'I cannot confirm your account status from these articles.':
            continue
        sources = [s for s in candidate.sources if s.sentence == sentence]
        valid = [s for s in sources if s.article_id in by_id and s.quote and any(s.quote in snippet for snippet in by_id[s.article_id].snippets)]
        if not valid:
            issues.append('missing_or_invalid_source: ' + sentence)
            continue
        quotes = ' '.join(s.quote for s in valid)
        if sentence == REFUSAL and re.search(r'predictions|recommendations|trading advice', quotes, re.I):
            continue
        numbers = set(re.findall(r'\b\d+(?:\.\d+)?\b', sentence))
        if numbers - set(re.findall(r'\b\d+(?:\.\d+)?\b', quotes)):
            issues.append('unsupported_number: ' + sentence)
        temporal = r'\b(?:one|two|three|four|five|six|seven|eight|nine|ten|24|48)\s+(?:minute|hour|day|week)s?\b'
        if any(term not in quotes.lower() for term in re.findall(temporal, sentence.lower())):
            issues.append('unsupported_deadline: ' + sentence)
        claim, evidence = set(tokens(sentence)), set(tokens(quotes))
        if len(claim & evidence) / max(1, len(claim)) < .65:
            issues.append('uncertain_paraphrase: ' + sentence)
        if re.search(r'\b(may|might|usually|can)\b', quotes, re.I) and not re.search(r'\b(may|might|usually|can|could|sometimes|possible)\b', sentence, re.I) and sentence != quotes:
            issues.append('lost_qualifier: ' + sentence)
        if re.search(r'\b(not|never|avoid|must not)\b', quotes, re.I) and not re.search(r'\b(not|never|avoid|cannot|can.t|don.t|do not)\b', sentence, re.I):
            issues.append('negation_mismatch: ' + sentence)
    return sorted(set(issues))
