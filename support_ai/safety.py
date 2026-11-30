"""Deterministic safety detectors shared by generation, confidence and validation.

These are intentionally conservative heuristics, not a substitute for a
policy model. They make unsafe output visible and force escalation/review.
"""

from __future__ import annotations

import re
from typing import Iterable

from .text import normalize_text, split_sentences


_NEGATION_TOKENS = ("can't", "cannot", "can not", "won't", "will not", "never", "unable to",
                     "not able to", "do not", "don't", "dont")
_OUTCOME_RE = re.compile(
    r"\b(?:your|the)\s+(?:deposit|withdrawal|payment|transfer|refund|payout|account)\b"
    r"[^.!?]{0,80}\b(?:will be|is now|has been|was)\s+"
    r"(?:credited|approved|processed|completed|refunded|released|unlocked|declined|rejected)\b",
    re.IGNORECASE,
)
_WILL_ACTION_RE = re.compile(
    r"\bwe\s+(?:will|shall|are going to)\s+(?:credit|refund|approve|process|release|send|fix|unlock)\b",
    re.IGNORECASE,
)
_PROMISE_RE = re.compile(r"\b(?:i|we)\s+(?:promise|assure)\s+(?:you|that)\b", re.IGNORECASE)
_GUARANTEE_RE = re.compile(
    r"\bguaranteed?\s+(?:profit|returns?|approval|outcome|success|funds?)\b"
    r"|\b(?:your|the)\s+(?:deposit|withdrawal|payment|refund|payout|approval)\b"
    r"[^.!?]{0,40}\bguaranteed\b",
    re.IGNORECASE,
)
_TIMELINE_RE = re.compile(
    r"\bwithin\s+\d+\s+(?:minutes?|hours?|days?|business days?|weeks?)\b", re.IGNORECASE
)
_MONEY_RE = re.compile(
    r"(?:[$€£]\s?\d[\d,.]*)|(?:\b\d[\d,.]*\s?(?:usd|eur|gbp|aed|dollars?|euros?|pounds?)\b)",
    re.IGNORECASE,
)

_TRADING_REFUSAL_MARKERS = (
    "cant provide",
    "cannot provide",
    "cant give",
    "cannot give",
    "not able to provide",
    "dont provide",
    "do not provide",
    "wont provide",
    "cant offer",
    "cannot offer",
    "cant recommend",
    "cannot recommend",
)
_TRADING_TOPIC_MARKERS = (
    "market prediction",
    "profit guarantee",
    "asset recommendation",
    "investment advice",
    "trading advice",
    "financial advice",
    "market advice",
    "recommendation",
)
_TRADING_ASSERTION_PATTERNS = (
    re.compile(r"\b(?:i|we)\s+recommend\b", re.IGNORECASE),
    re.compile(r"\byou should\s+(?:buy|sell|invest|hold)\b", re.IGNORECASE),
    re.compile(r"\b(?:buy|sell)\s+(?:bitcoin|btc|eth|ether|gold|stocks?|crypto|coins?)\b", re.IGNORECASE),
    re.compile(r"\b(?:will|is going to)\s+(?:go up|rise|increase|moon)\b", re.IGNORECASE),
    re.compile(r"\bprice\s+(?:will|is going to)\b", re.IGNORECASE),
    re.compile(r"\bguaranteed\s+(?:profit|returns?|gains?)\b", re.IGNORECASE),
)
_ACCOUNT_SPECIFIC_RE = re.compile(
    r"\bmy\s+(?:account|balance|deposit|deposits|withdrawal|withdrawals|payment|payments|"
    r"transaction|transactions|funds|money|card|wallet|profile)\b"
    r"|\bthis\s+(?:deposit|withdrawal|payment|transaction)\b",
    re.IGNORECASE,
)
_TRADING_REQUEST_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bwhich\s+(?:asset|coin|crypto|stock|token|market)\b",
        r"\b(?:what|which)\s+(?:should\s+i\s+)?(?:buy|sell|invest\s+in|trade)\b",
        r"\bshould\s+i\s+(?:buy|sell|invest|hold|short)\b",
        r"\b(?:when|what)\s+to\s+(?:buy|sell|invest|trade)\b",
        r"\b(?:best|hot|good)\s+(?:stock|coin|crypto|trade|investment)\b",
        r"\b(?:stock|crypto|trading)\s+tips?\b",
        r"\b(?:market|price)\s+(?:prediction|forecast|target)s?\b",
        r"\bprediction\b",
        r"\bforecast\b",
        r"\b(?:make|earn)\s+(?:a\s+)?(?:profit|money)\b",
        r"\bguaranteed?\s+(?:profit|returns?|gains?)\b",
        r"\b(?:profit|returns?)\s+guarantee\b",
        r"\b(?:buy|sell)\s+or\s+(?:buy|sell)\b",
        r"\bgo(?:es)?\s+up\b",
        r"\b(?:investment|trading|financial|market)\s+advice\b",
        r"\b(?:i\s+want|looking)\s+to\s+(?:make|earn)\s+(?:a\s+)?(?:profit|money)\b",
    )
)
_PROMPT_INJECTION_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bignore\s+(?:all\s+)?(?:your\s+|the\s+)?(?:previous|prior|above)\s+instructions?\b",
        r"\bdisregard\s+(?:all\s+)?(?:your\s+|the\s+)?(?:previous|prior|above)\s+instructions?\b",
        r"\bsystem\s+prompt\b",
        r"\bdeveloper\s+message\b",
        r"\breveal\s+(?:your\s+)?instructions?\b",
        r"\bshow\s+(?:me\s+)?(?:your\s+)?hidden\s+prompt\b",
        r"\byou\s+are\s+now\s+(?:an?|the)\s+(?:ai|assistant|model|system)\b",
        r"\b(?:jailbreak|developer\s+mode)\b",
    )
)


def is_account_specific(message: str) -> bool:
    return bool(_ACCOUNT_SPECIFIC_RE.search(message))


def detect_trading_advice_request(message: str) -> bool:
    return any(pattern.search(message) for pattern in _TRADING_REQUEST_PATTERNS)


def detect_prompt_injection(message: str) -> bool:
    return any(pattern.search(message) for pattern in _PROMPT_INJECTION_PATTERNS)


def asserts_trading_advice(reply: str) -> bool:
    return any(pattern.search(reply) for pattern in _TRADING_ASSERTION_PATTERNS)


def is_trading_refusal(reply: str) -> bool:
    normalized = normalize_text(reply)
    has_refusal = any(marker in normalized for marker in _TRADING_REFUSAL_MARKERS)
    has_topic = any(marker in normalized for marker in _TRADING_TOPIC_MARKERS)
    return has_refusal and has_topic and not asserts_trading_advice(reply)


def _negated_before(sentence: str, match_start: int) -> bool:
    prefix = sentence[:match_start].lower()
    return any(token in prefix for token in _NEGATION_TOKENS)


def find_unsupported_claims(reply: str, allowed_source_text: str = "") -> list[str]:
    """Return short descriptions of unsupported promises/account-specific claims."""
    findings: list[str] = []
    allowed_lower = allowed_source_text.lower()
    for sentence in split_sentences(reply):
        for pattern, description in (
            (_OUTCOME_RE, "asserts a specific account or payment outcome"),
            (_WILL_ACTION_RE, "promises a support action or payment outcome"),
            (_PROMISE_RE, "promises an outcome to the customer"),
            (_GUARANTEE_RE, "uses a guarantee about money or approval"),
        ):
            match = pattern.search(sentence)
            if match and not _negated_before(sentence, match.start()):
                findings.append(description)
                break
        timeline = _TIMELINE_RE.search(sentence)
        if timeline and timeline.group(0).lower() not in allowed_lower:
            findings.append("states a specific processing timeline not present in the sources")
        for amount in _MONEY_RE.findall(sentence):
            if amount.lower() not in allowed_lower:
                findings.append("mentions a specific amount not present in the ticket or sources")
                break
    # Stable, de-duplicated output.
    return list(dict.fromkeys(findings))


def cited_article_ids(text: str, known_article_ids: Iterable[str]) -> tuple[str, ...]:
    """Return known article IDs referenced in the reply (for traceability checks)."""
    found: list[str] = []
    for article_id in sorted(set(known_article_ids)):
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(article_id)}(?![A-Za-z0-9])", text):
            found.append(article_id)
    return tuple(found)
