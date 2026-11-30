"""INTENT_AND_RETRIEVAL domain pack: the vocabulary that classification, retrieval and routing share.

Keeping this knowledge in one place means the patterns can grow without touching pipeline code,
and a second domain pack (refunds, chargebacks) can be added without disturbing the required
labels.

Matching rules
--------------
* A pattern is a sequence of normalised stems (see ``~ticket_service.text.stem``). ``*`` matches
  one stem that may be anything; it exists mainly for contraction splits (``i'm`` -> ``i`` ``m``).
* Patterns match the *resolved* stems of a ticket, i.e. stems that survived collision pruning
  against the KB vocabulary. A token whose stem collides with another word (``sign`` from both
  *sign-in* and *sign-up*) is ambiguous and never matches.
* ``mode="address"`` requires all meaningful stems anywhere in the text; the default
  ``mode="sequence"`` requires them in order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .schemas import POLICY_SENSITIVE_INTENTS, Intent
from .text import LexicalIndex, find_negated_phrase, stem

MatchMode = Literal["sequence", "address"]


@dataclass(frozen=True)
class Rule:
    """A stem sequence that injects a fixed amount of evidence for one intent."""

    label: Intent
    pattern: tuple[str, ...]
    weight: float
    mode: MatchMode = "sequence"


def _p(*words: str) -> tuple[str, ...]:
    return tuple(stem(word) for word in words)


def _rule(label: Intent, *words: str, weight: float = 1.0, mode: MatchMode = "sequence") -> Rule:
    return Rule(label=label, pattern=_p(*words), weight=weight, mode=mode)


# Rule order is the tie-break order. "I forgot my password and cannot sign in" mentions sign-in
# as a symptom; the password rule must win the tie, so it comes first.
RULES: tuple[Rule, ...] = (
    # password reset
    _rule("password_reset", "forgot", "password", weight=2.0),
    _rule("password_reset", "forgotten", "password", weight=2.0),
    _rule("password_reset", "forget", "password", weight=2.0),
    _rule("password_reset", "reset", "*", "password", weight=2.0),
    _rule("password_reset", "password", "reset", weight=2.0),
    _rule("password_reset", "reset", "email"),
    _rule("password_reset", "reset", "link"),
    _rule("password_reset", "reset", "mail"),
    _rule("password_reset", "change", "password"),
    # account lock
    _rule("account_lock", "account", "locked"),
    _rule("account_lock", "account", "lock"),
    _rule("account_lock", "account", "is", "locked"),
    _rule("account_lock", "locked", "out"),
    _rule("account_lock", "lock", "out"),
    _rule("account_lock", "login", "attempt"),
    _rule("account_lock", "attempt", "login"),
    _rule("account_lock", "sign", "in", "attempt"),
    _rule("account_lock", "failed", "login"),
    _rule("account_lock", "failed", "sign", "in"),
    _rule("account_lock", "too", "many", "attempt", weight=1.5),
    _rule("account_lock", "temporarily", "blocked", weight=1.5),
    _rule("account_lock", "account", "blocked"),
    # deposit
    _rule("deposit_issue", "deposit", "not", "arrived", weight=2.0, mode="address"),
    _rule("deposit_issue", "deposit", "*", "arrive", weight=2.0, mode="address"),
    _rule("deposit_issue", "deposit", "arrived", weight=1.5, mode="address"),
    _rule("deposit_issue", "balance", "zero", weight=2.0, mode="address"),
    _rule("deposit_issue", "balance", "not", "update", weight=2.0, mode="address"),
    _rule("deposit_issue", "balance", "not", "credit", weight=2.0, mode="address"),
    _rule("deposit_issue", "balance", "not", "reflect", weight=2.0, mode="address"),
    _rule("deposit_issue", "deposit", weight=1.0),
    _rule("deposit_issue", "top", "up"),
    _rule("deposit_issue", "bank", "card", weight=0.5),
    _rule("deposit_issue", "credit", "card", weight=0.5),
    # withdrawal
    _rule("withdrawal_issue", "withdraw", "declin", weight=2.0),
    _rule("withdrawal_issue", "withdraw", weight=1.5),
    _rule("withdrawal_issue", "withdrawal", weight=1.5),
    _rule("withdrawal_issue", "withdrawn", weight=1.5),
    _rule("withdrawal_issue", "withdrawing", weight=1.5),
    # trading advice (policy)
    _rule("trading_advice_request", "market", "prediction", weight=2.0),
    _rule("trading_advice_request", "profit", "guarantee", weight=2.0),
    _rule("trading_advice_request", "asset", "recommendation", weight=2.0),
    _rule("trading_advice_request", "trading", "advice", weight=2.0),
    _rule("trading_advice_request", "investment", "advice", weight=2.0),
    _rule("trading_advice_request", "financial", "advice", weight=2.0),
    _rule("trading_advice_request", "price", "prediction", weight=2.0),
)


@dataclass(frozen=True)
class AdviceCue:
    """A pattern asking for market opinion or profit-seeking help (intent-independent)."""

    pattern: tuple[str, ...]
    weight: float


ADVICE_CUES: tuple[AdviceCue, ...] = tuple(
    AdviceCue(pattern=_p(*words), weight=weight)
    for words, weight in (
        (("will", "go", "up"), 1.25),
        (("going", "up"), 1.0),
        (("go", "up", "today"), 1.25),
        (("should", "go", "up"), 2.0),
        (("which", "asset"), 2.0),
        (("which", "coin"), 2.0),
        (("which", "stock"), 2.0),
        (("which", "token"), 2.0),
        (("which", "pair"), 1.0),
        (("best", "asset"), 2.0),
        (("best", "coin"), 2.0),
        (("best", "stock"), 2.0),
        (("make", "profit"), 2.0),
        (("make", "more", "money"), 2.0),
        (("make", "money"), 1.5),
        (("maximise", "*", "return"), 1.5),
        (("maximum", "*", "return"), 1.5),
        (("what", "should", "i", "buy"), 2.5),
        (("should", "i", "buy"), 2.0),
        (("should", "i", "sell"), 1.5),
        (("buy", "or", "sell"), 2.0),
        (("buy", "now"), 1.5),
        (("long", "or", "short"), 1.5),
        (("bull", "or", "bear"), 1.5),
        (("good", "time", "to", "invest"), 2.0),
        (("good", "time", "to", "trade"), 2.0),
        (("trading", "signal"), 1.5),
        (("market", "forecast"), 2.0),
        (("predict", "*", "price"), 2.0),
        (("profit", "potential"), 1.5),
        (("expected", "return"), 1.5),
        # "tell me which asset will..." / "which one should go up": telling IS the advice.
        (("tell", "*", "which", "asset"), 2.5),
        (("tell", "*", "which", "instrument"), 2.5),
        (("tell", "*", "which", "stock"), 2.5),
        (("tell", "*", "which", "token"), 2.5),
        (("tell", "*", "which", "symbol"), 2.5),
        (("tell", "*", "which", "pair"), 2.0),
        (("tell", "*", "what", "to", "buy"), 2.5),
        (("tell", "*", "what", "to", "sell"), 2.0),
        (("which", "*", "go", "up"), 2.5),
        (("which", "asset", "rise"), 2.0),
        (("what", "*", "go", "up"), 1.25),
        (("tell", "*", "when", "to", "buy"), 2.0),
        (("tell", "*", "when", "to", "sell"), 1.5),
        (("should", "*", "go", "up"), 1.5),
        (("worth", "buying"), 1.5),
        (("worth", "investing"), 1.5),
        (("price", "rise"), 1.5),
        (("double", "my", "money"), 2.0),
        (("grow", "my", "money"), 1.5),
        (("guaranteed", "return"), 2.0),
        (("guaranteed", "profit"), 2.0),
    )
)

# Topics that embed a policy phrase ("trading advice", "market prediction"). A ticket asking
# about such a topic is asking about the policy, which differs from asking for the advice.
POLICY_TOPIC_PATTERNS: tuple[tuple[str, ...], ...] = tuple(
    _p(*words)
    for words in (
        ("trading", "advice"),
        ("investment", "advice"),
        ("financial", "advice"),
        ("market", "prediction"),
        ("profit", "guarantee"),
        ("asset", "recommendation"),
    )
)

# The phrases A5 names; quoting one in the negative is not a violation request.
A5_PHRASES: tuple[str, ...] = (
    "market predictions",
    "profit guarantees",
    "asset recommendations",
    "market prediction",
    "profit guarantee",
    "asset recommendation",
    "investment advice",
    "trading advice",
)

POLICY_CUES: tuple[tuple[str, ...], ...] = tuple(
    _p(*words) for words in (("allowed",), ("permitted",), ("prohibited",), ("policy",), ("rules",), ("rule",))
)

ACCOUNT_SPECIFIC_CUES: tuple[tuple[str, ...], ...] = tuple(
    _p(*words)
    for words in (
        ("my", "account"),
        ("my", "balance"),
        ("my", "withdrawal"),
        ("my", "deposit"),
        ("my", "transaction"),
        ("my", "card"),
        ("my", "payment"),
        ("my", "email"),
        ("my", "login"),
        ("my", "profile"),
        ("my", "request"),
        ("my", "case"),
        ("my", "wallet"),
        ("my", "journal"),
        ("my", "statement"),
        ("my", "ticket"),
        ("my", "order"),
    )
)

# Account-safety questions: "is my account safe / did someone get in / was I charged twice".
# Retrieving account-specific facts for these would invite private data into the draft, and the
# KB explicitly forbids sharing account details in unsecured channels.
ACCOUNT_SAFETY_CUES: tuple[tuple[str, ...], ...] = tuple(
    _p(*words)
    for words in (
        ("account", "safe"),
        ("safe", "account"),
        ("account", "hacked"),
        ("hack", "account"),
        ("someone", "logged", "into"),
        ("someone", "access", "account"),
        ("someone", "login", "into"),
        ("unauthorised",),
        ("unauthorized",),
        ("suspicious", "activity"),
        ("charged", "twice"),
        ("double", "charged"),
        ("balance", "wrong"),
        ("balance", "missing"),
        ("lost", "money"),
    )
)

# Evidence that the ticket refers to a specific historical event on the client's account.
EVENT_CONTEXT_CUES: tuple[tuple[str, ...], ...] = tuple(
    _p(*words)
    for words in (
        ("yesterday",),
        ("today",),
        ("ago",),
        ("last", "week"),
        ("last", "month"),
        ("last", "night"),
        ("this", "morning"),
        ("after", "verification"),
        ("after", "deposit"),
        ("after", "attempt"),
        ("still",),
        ("two", "hour"),
        ("few", "hour"),
        ("several", "time"),
        ("reference", "number"),
        ("transaction", "id"),
        ("immediately",),
        ("declined",),
        ("rejected",),
    )
)

# --- question type ----------------------------------------------------------
# The same topic word means different things depending on the question: "what should I check
# about my deposit?" asks for a procedure; "will my deposit be credited?" asks for an outcome,
# and an outcome may never be promised. Cues carry no intent by themselves.
PROCEDURE_CUES: tuple[str, ...] = (
    "how do i",
    "how can i",
    "how to",
    "what should i",
    "what do i",
    "what can i",
    "what steps",
    "where can i",
    "where do i",
    "can you guide",
    "guide me",
    "walk me through",
    "is there anything i can do",
)

OUTCOME_CUES: tuple[str, ...] = (
    "will",
    "when will",
    "is it going",
    "is my",
    "how long until",
    "when can i",
    "how soon",
    "why was",
    "why has",
    "why is",
    "why did",
    "reject",
    "declin",
)

# Outcomes support must never guarantee: amounts, timing, approval.
PAYMENT_OUTCOME_WORDS: tuple[str, ...] = (
    "declin",
    "reject",
    "refus",
    "approv",
    "credit",
    "arriv",
    "fail",
    "releas",
    "hold",
    "refund",
)


def normalise_question(text: str) -> str:
    """Lower-case, expand common contractions, strip punctuation and pad for phrase matching."""
    lowered = text.lower().replace("’", "'")
    for contraction, expansion in (
        ("i'm", "i am"),
        ("i've", "i have"),
        ("can't", "can not"),
        ("won't", "will not"),
        ("don't", "do not"),
        ("doesn't", "does not"),
        ("didn't", "did not"),
        ("isn't", "is not"),
        ("what's", "what is"),
        ("it's", "it is"),
    ):
        lowered = lowered.replace(contraction, expansion)
    lowered = re.sub(r"[^a-z0-9 ]+", " ", lowered)
    return " " + re.sub(r"\s+", " ", lowered).strip() + " "


def is_outcome_seeking(text: str) -> bool:
    """True when the ticket asks for the outcome (not the procedure) of a payment."""
    padded = normalise_question(text)
    return any(f" {cue} " in padded for cue in OUTCOME_CUES)


def is_procedure_seeking(text: str) -> bool:
    """True when the ticket asks how, where or what to check."""
    padded = normalise_question(text)
    return any(f" {cue} " in padded for cue in PROCEDURE_CUES)


def asks_payment_outcome(text: str, intent: str) -> bool:
    """True when a payment/account ticket touches approval, timing or amount outcomes."""
    padded = normalise_question(text)
    return any(word in padded for word in PAYMENT_OUTCOME_WORDS)


def is_policy_sensitive(intent: str) -> bool:
    return intent in POLICY_SENSITIVE_INTENTS


def mentions_negated_policy_phrase(text: str) -> bool:
    """True when the ticket quotes an A5 policy phrase in the negative."""
    lowered = text.lower()
    return any(phrase in lowered and find_negated_phrase(lowered, phrase) for phrase in A5_PHRASES)


def match_pattern(pattern: tuple[str, ...], resolved_tokens: list[str], mode: MatchMode = "sequence") -> bool:
    """Match a stem pattern, where ``*`` stands for exactly one arbitrary stem."""
    required = [token for token in pattern if token != "*"]
    if not required:
        return False
    if mode == "address":
        return all(token in resolved_tokens for token in required)
    position = 0
    for token in pattern:
        if token == "*":
            if position >= len(resolved_tokens):
                return False
            position += 1
            continue
        try:
            position = resolved_tokens.index(token, position) + 1
        except ValueError:
            return False
    return True


def shadowing_tokens(pattern: tuple[str, ...], index: LexicalIndex) -> list[str]:
    """Stems that cannot match because vocabulary collision pruning removed them."""
    return [token for token in pattern if token != "*" and index.resolve(token) is None]
