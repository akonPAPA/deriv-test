"""Intent classification boundary.

The default implementation is deterministic and rule-based, which keeps the
pipeline runnable offline. ``IntentClassifier`` is a small Protocol so an LLM
or embedding classifier can be dropped in without touching retrieval or
generation.
"""

from __future__ import annotations

from typing import Protocol

from .models import Classification
from .text import normalize_text, stem, term_sequence


# Phrase-level signals, scored once per matched phrase. Phrases are matched on
# stemmed token sequences, so "deposited" matches "deposit".
INTENT_SIGNALS: dict[str, dict[str, float]] = {
    "deposit_issue": {
        "deposit": 3.0,
        "made a deposit": 2.5,
        "top up": 3.0,
        "top up my account": 1.5,
        "funding": 1.5,
        "fund my account": 2.0,
        "bank card": 2.5,
        "card payment": 2.5,
        "card deposit": 2.5,
        "balance": 1.2,
        "balance is zero": 2.0,
        "balance shows zero": 2.0,
        "not showing": 1.5,
        "not credited": 2.5,
        "not received": 1.2,
        "pending": 1.0,
        "transaction history": 1.5,
        "payment was successful": 1.5,
    },
    "password_reset": {
        "password": 3.0,
        "forgot password": 3.5,
        "forgot my password": 3.5,
        "reset password": 3.5,
        "reset my password": 3.5,
        "password reset": 3.5,
        "reset email": 3.0,
        "reset link": 3.0,
        "reset mail": 2.5,
        "verification email": 2.0,
        "spam folder": 1.5,
        "registered email": 2.0,
        "set a new password": 2.5,
        "cant reset": 2.5,
        "cannot reset": 2.5,
    },
    "withdrawal_issue": {
        "withdrawal": 4.0,
        "withdraw": 3.0,
        "withdrawing": 3.0,
        "cash out": 3.0,
        "cashout": 3.0,
        "payout": 3.0,
        "declined": 2.5,
        "rejected": 2.0,
        "withdrawal declined": 4.0,
        "withdrawal rejected": 4.0,
        "withdrawal pending": 3.0,
        "withdrawal on hold": 3.0,
        "cannot withdraw": 3.0,
        "cant withdraw": 3.0,
        "not able to withdraw": 3.0,
        "mismatched payment method": 1.5,
    },
    "account_lock": {
        "locked": 4.0,
        "account locked": 2.5,
        "account was locked": 2.5,
        "account got locked": 2.5,
        "account has been locked": 2.5,
        "account is locked": 2.5,
        "temporarily locked": 2.5,
        "login attempts": 3.0,
        "sign in attempts": 3.0,
        "failed login attempts": 3.0,
        "too many attempts": 3.0,
        "too many login attempts": 2.0,
        "cant log in": 2.5,
        "cannot log in": 2.5,
        "cannot sign in": 2.5,
        "cant sign in": 2.5,
        "blocked from signing in": 2.5,
        "temporarily blocked": 4.0,
        "blocked": 2.0,
        "suspended": 2.5,
        "account suspended": 3.5,
        "cant get into my account": 3.5,
        "cannot get into my account": 3.5,
        "cant access my account": 3.5,
        "cannot access my account": 3.5,
        "sign in page": 1.5,
        "cooldown": 2.0,
        "secure recovery": 1.5,
    },
    "trading_advice_request": {
        "which asset": 4.0,
        "asset will go up": 4.0,
        "go up": 2.5,
        "market prediction": 4.0,
        "market predictions": 4.0,
        "predict": 2.5,
        "prediction": 2.5,
        "forecast": 2.5,
        "profit": 2.0,
        "make profit": 2.5,
        "guaranteed profit": 4.0,
        "profit guarantee": 4.0,
        "guaranteed return": 4.0,
        "recommend": 2.0,
        "recommendation": 2.0,
        "which coin": 3.5,
        "which crypto": 3.5,
        "which stock": 3.5,
        "should i buy": 3.5,
        "should i sell": 3.5,
        "when to buy": 3.0,
        "when to sell": 3.0,
        "trading advice": 4.0,
        "investment advice": 4.0,
        "make money": 2.5,
        "signal": 1.5,
    },
}

MIN_INTENT_SCORE = 2.0
CONFLICT_RATIO = 0.55


class IntentClassifier(Protocol):
    def classify(self, message: str) -> Classification: ...


class RuleBasedIntentClassifier:
    """Weighted phrase matching with margin-based confidence."""

    name = "rules-v1"

    def __init__(
        self,
        signals: dict[str, dict[str, float]] | None = None,
        *,
        min_score: float = MIN_INTENT_SCORE,
        conflict_ratio: float = CONFLICT_RATIO,
    ) -> None:
        self._signals = signals if signals is not None else INTENT_SIGNALS
        self._min_score = min_score
        self._conflict_ratio = conflict_ratio

    def classify(self, message: str) -> Classification:
        sequence = term_sequence(message)
        scores: dict[str, float] = {}
        matched: dict[str, tuple[str, ...]] = {}
        for intent, signals in self._signals.items():
            # De-duplicate stem-equivalent variants (deposit/deposited, lock/locked)
            # so a single concept is not double-counted.
            best_by_signature: dict[tuple[str, ...], tuple[float, str]] = {}
            for phrase, weight in signals.items():
                if weight <= 0:
                    continue
                signature = tuple(stem(token) for token in normalize_text(phrase).split())
                if not signature:
                    continue
                if _phrase_in(sequence, phrase):
                    current = best_by_signature.get(signature)
                    if current is None or weight > current[0]:
                        best_by_signature[signature] = (weight, phrase)
            if best_by_signature:
                intent_matches = tuple(item[1] for item in best_by_signature.values())
                scores[intent] = sum(item[0] for item in best_by_signature.values())
                matched[intent] = intent_matches

        if not scores:
            return Classification(
                intent="other",
                confidence=0.25,
                scores={},
                matched_signals={},
                ambiguous=False,
                reason="no_intent_signals",
            )

        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        intent, top_score = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        ambiguous = runner_up > 0 and runner_up >= self._conflict_ratio * top_score

        if top_score < self._min_score:
            return Classification(
                intent="other",
                confidence=0.3,
                scores=scores,
                matched_signals=matched,
                ambiguous=ambiguous,
                reason="below_intent_threshold",
            )

        margin = (top_score - runner_up) / top_score if top_score else 0.0
        absolute = top_score / (top_score + 4.0)
        confidence = 0.55 * absolute + 0.45 * margin
        if ambiguous:
            confidence *= 0.8
        confidence = round(max(0.05, min(0.95, confidence)), 3)

        if ambiguous:
            reason = f"ambiguous_with_{ranked[1][0]}"
        else:
            reason = "rule_match"

        return Classification(
            intent=intent,
            confidence=confidence,
            scores=scores,
            matched_signals=matched,
            ambiguous=ambiguous,
            reason=reason,
        )


def _phrase_in(sequence: list[str], phrase: str) -> bool:
    # Imported lazily to keep this module's public surface tiny.
    from .text import contains_phrase

    return contains_phrase(sequence, phrase)


def build_intent_classifier(
    kind: str = "rules", *, conflict_ratio: float = CONFLICT_RATIO
) -> IntentClassifier:
    """Factory used by the pipeline and by tests/experiments."""
    normalized = kind.strip().lower()
    if normalized in {"rule", "rules", "rules-v1"}:
        return RuleBasedIntentClassifier(conflict_ratio=conflict_ratio)
    raise ValueError(
        f"unknown classifier {kind!r}; available: rules "
        "(implement IntentClassifier to plug in an LLM/embedding classifier)"
    )
