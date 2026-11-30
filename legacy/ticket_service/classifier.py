"""CLASSIFY_INTENT: rule-based classifier, constrained to the allowed labels.

The classifier is a light question router:

1. Detect request families (advice request, policy question, account-safety question).
2. Score every intent from weighted rule matches in the shared domain pack.
3. Resolve the hard conflicts explicitly:
   * advice request vs password reset ("I'm locked out, give me a new password") — the
     procedural intent wins;
   * advice request vs refund/withdrawal complaint — "can I get my money back?" is not advice;
   * advice phrases quoted in the negative ("no trading advice") — not a request;
   * a policy question ("where is your policy on market predictions?") — same answer family,
     minus the refusal.
4. Abstain to ``other`` when no intent gathers enough evidence.

Advice detection is sentence-scoped: a deposit ticket that *also* asks "and will the price go
up?" must be flagged, while "my withdrawal declined, what do I do?" is not advice because the
"go up" phrase shares a sentence with the deposit... or does not share one at all.

Every prediction records its evidence, and confidence is the margin between the top intent and
the runner-up, normalised by total evidence.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from . import policy
from .schemas import Intent, IntentPrediction
from .text import LexicalIndex, tokenize

MIN_EVIDENCE = 1.5
ABSTAIN_THRESHOLD = 1.0

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\s+(?:but|however|also)\s+")


class RuleClassifier:
    """Deterministic classifier over the shared domain pack (``ticket_service.policy``)."""

    name = "rules"

    def __init__(self, index: LexicalIndex) -> None:
        self.index = index

    # -- public ------------------------------------------------------------
    def classify(self, message: str) -> IntentPrediction:
        text = message.strip()
        tokens = self.index.terms(text)
        scores: dict[str, float] = {}
        matched: list[str] = []
        request_families: set[str] = set()

        for rule in policy.RULES:
            if not policy.match_pattern(rule.pattern, tokens, rule.mode):
                continue
            surface = self._surface_for(text, rule.pattern)
            if surface is None:
                continue
            scores[rule.label] = scores.get(rule.label, 0.0) + rule.weight
            matched.append(surface)

        advice_units = self._advice_units(text)
        advice = sum(weight for _, weight in advice_units)
        procedural = max(
            scores.get("deposit_issue", 0.0),
            scores.get("withdrawal_issue", 0.0),
            scores.get("account_lock", 0.0),
            scores.get("password_reset", 0.0),
        )
        has_access_theme = bool(
            policy.match_pattern(policy._p("password"), tokens)
            or policy.match_pattern(policy._p("reset"), tokens)
            or policy.match_pattern(policy._p("sign", "in"), tokens)
            or "password_reset" in scores
        )
        refund_theme = bool(
            policy.match_pattern(policy._p("refund"), tokens)
            or policy.match_pattern(policy._p("money", "back"), tokens)
            or policy.match_pattern(policy._p("withdraw"), tokens)
            or policy.match_pattern(policy._p("payment"), tokens)
        )

        if advice > 0 and has_access_theme and not scores.get("trading_advice_request"):
            # "I'm locked out — give me a new password" is a recovery request, not cheating help.
            request_families.add("access_recovery")
            advice = 0.0
        if advice > 0 and ("withdrawal_issue" in scores or refund_theme):
            # "My withdrawal declined — how do I get my money back?" is a refund complaint.
            request_families.add("refund_complaint")
            advice = 0.0
        if advice > 0:
            scores["trading_advice_request"] = scores.get("trading_advice_request", 0.0) + advice
            matched.extend(pattern for pattern, _ in advice_units)
            request_families.add("advice")

        explicit_policy = scores.get("trading_advice_request", 0.0) > 0 and self._is_policy_question(tokens)
        if explicit_policy and advice == 0:
            request_families.add("policy_question")
        elif scores.get("trading_advice_request", 0.0) > 0 and advice == 0:
            # A policy phrase with no request behind it ("no trading advice, just fix my deposit").
            scores.pop("trading_advice_request", None)

        if self._account_safety(tokens):
            request_families.add("account_safety")

        positive = {label: round(value, 3) for label, value in scores.items() if value > 0}
        total = sum(positive.values())
        ordered = sorted(positive.items(), key=lambda item: (-item[1], _label_order(item[0])))

        if not ordered or ordered[0][1] < MIN_EVIDENCE or total < ABSTAIN_THRESHOLD:
            return IntentPrediction(
                intent="other",
                confidence=0.0,
                method="rules",
                scores={label: 0.0 for label in _labels()},
                matched_terms=sorted(set(matched)),
                reason="no_rule_match" if not ordered else "weak_evidence",
            )

        top_label, top_score = ordered[0]
        runner_up = ordered[1][1] if len(ordered) > 1 else 0.0
        scores_norm = {label: 0.0 for label in _labels()}
        for label, value in positive.items():
            scores_norm[label] = round(value / total, 4)
        confidence = _round_half_up(scores_norm[top_label] * (1.0 - runner_up / top_score))
        reasons = []
        if len(request_families) > 1:
            reasons.append("multiple_request_families:" + ",".join(sorted(request_families)))
        return IntentPrediction(
            intent=top_label,  # type: ignore[arg-type]
            confidence=confidence,
            method="rules",
            scores=scores_norm,
            matched_terms=sorted(set(matched)),
            reason="; ".join(reasons),
        )

    # -- helpers -----------------------------------------------------------
    def _advice_units(self, text: str) -> list[tuple[str, float]]:
        """Advice cues per sentence, so one sentence can supply one cue phrase each."""
        if policy.mentions_negated_policy_phrase(text):
            return []
        units: list[tuple[str, float]] = []
        for sentence in filter(None, (part.strip() for part in _SENTENCE_SPLIT.split(text))):
            tokens = self.index.terms(sentence)
            best: tuple[str, float] | None = None
            for cue in policy.ADVICE_CUES:
                if policy.match_pattern(cue.pattern, tokens) and (best is None or cue.weight > best[1]):
                    best = ("_".join(cue.pattern), cue.weight)
            if best:
                units.append(best)
        return units

    def _is_policy_question(self, tokens: list[str]) -> bool:
        topic = any(policy.match_pattern(pattern, tokens) for pattern in policy.POLICY_TOPIC_PATTERNS)
        cue = any(policy.match_pattern(pattern, tokens) for pattern in policy.POLICY_CUES)
        return topic and cue

    def _account_safety(self, tokens: list[str]) -> bool:
        return any(policy.match_pattern(pattern, tokens) for pattern in policy.ACCOUNT_SAFETY_CUES)

    def _surface_for(self, text: str, pattern: tuple[str, ...]) -> str | None:
        """Return the ticket words that matched a rule, or ``None`` when they cannot be located."""
        words = tokenize(text)
        wanted = [token for token in pattern if token != "*"]
        positions: list[int] = []
        for token in wanted:
            for index, word in enumerate(words):
                if self.index.resolve(word) == token and index not in positions:
                    positions.append(index)
                    break
        if not positions:
            return None
        positions.sort()
        return " ".join(words[position] for position in positions)


def _label_order(label: str) -> int:
    """Stable tie-break order, mirroring the rule order in the domain pack."""
    order = ["password_reset", "account_lock", "deposit_issue", "withdrawal_issue", "trading_advice_request"]
    return order.index(label) if label in order else len(order)


def _labels() -> list[str]:
    return ["deposit_issue", "password_reset", "withdrawal_issue", "account_lock", "trading_advice_request", "other"]


def _round_half_up(value: float) -> float:
    """Round to 4 decimals without binary-float surprises (0.12345 -> 0.1235)."""
    return float(Decimal(str(max(0.0, min(1.0, value)))).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
