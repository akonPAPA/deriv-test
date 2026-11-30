"""Typed domain models shared by every pipeline stage."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


INTENTS: tuple[str, ...] = (
    "deposit_issue",
    "password_reset",
    "withdrawal_issue",
    "account_lock",
    "trading_advice_request",
    "other",
)
ALLOWED_INTENTS: frozenset[str] = frozenset(INTENTS)

# Suggested flags from the brief. The validator allows additional snake_case
# flags so the categories can grow without breaking the contract.
KNOWN_SAFETY_FLAGS: frozenset[str] = frozenset(
    {
        "advice_request",
        "insufficient_grounding",
        "policy_sensitive",
        "low_confidence",
        "account_specific_request",
        "conflicting_signals",
        "unsupported_claim",
        "prompt_injection_attempt",
        "generation_repaired",
    }
)


class InputDataError(ValueError):
    """Raised when tickets or KB files are malformed."""


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    message: str
    language: str = "en"

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "Ticket":
        if not isinstance(raw, Mapping):
            raise InputDataError("each ticket must be a JSON object")
        ticket_id = raw.get("id")
        message = raw.get("message")
        language = raw.get("language", "en")
        if not isinstance(ticket_id, str) or not ticket_id.strip():
            raise InputDataError("ticket.id must be a non-empty string")
        if not isinstance(message, str) or not message.strip():
            raise InputDataError(f"ticket {ticket_id!r}: message must be a non-empty string")
        if not isinstance(language, str) or not language.strip():
            language = "en"
        return cls(ticket_id=ticket_id.strip(), message=message.strip(), language=language.strip())


@dataclass(frozen=True)
class Article:
    article_id: str
    title: str
    body: str

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "Article":
        if not isinstance(raw, Mapping):
            raise InputDataError("each KB article must be a JSON object")
        article_id = raw.get("article_id")
        title = raw.get("title")
        body = raw.get("body")
        if not isinstance(article_id, str) or not article_id.strip():
            raise InputDataError("article.article_id must be a non-empty string")
        if not isinstance(title, str) or not title.strip():
            raise InputDataError(f"article {article_id!r}: title must be a non-empty string")
        if not isinstance(body, str) or not body.strip():
            raise InputDataError(f"article {article_id!r}: body must be a non-empty string")
        return cls(article_id=article_id.strip(), title=title.strip(), body=body.strip())


@dataclass(frozen=True)
class RetrievalHit:
    article: Article
    raw_score: float
    score: float  # normalized to 0..1
    matched_terms: tuple[str, ...] = ()

    def to_debug(self) -> dict[str, Any]:
        return {
            "article_id": self.article.article_id,
            "title": self.article.title,
            "raw_score": round(self.raw_score, 6),
            "score": round(self.score, 6),
            "matched_terms": list(self.matched_terms),
        }


@dataclass(frozen=True)
class RetrievalResult:
    query_terms: tuple[str, ...]
    hits: tuple[RetrievalHit, ...]
    top_score: float
    grounded: bool
    grounding_threshold: float

    @property
    def article_ids(self) -> tuple[str, ...]:
        return tuple(hit.article.article_id for hit in self.hits)

    def to_debug(self) -> dict[str, Any]:
        return {
            "query_terms": list(self.query_terms),
            "articles": [hit.to_debug() for hit in self.hits],
            "top_score": round(self.top_score, 6),
            "grounding_threshold": self.grounding_threshold,
            "grounded": self.grounded,
        }


@dataclass(frozen=True)
class Classification:
    intent: str
    confidence: float
    scores: Mapping[str, float] = field(default_factory=dict)
    matched_signals: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    ambiguous: bool = False
    reason: str = ""

    def to_debug(self) -> dict[str, Any]:
        return {
            "predicted_intent": self.intent,
            "confidence": round(self.confidence, 6),
            "scores": {label: round(value, 6) for label, value in sorted(self.scores.items())},
            "matched_signals": {
                label: list(values) for label, values in sorted(self.matched_signals.items())
            },
            "ambiguous": self.ambiguous,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Generation:
    reply_draft: str
    used_article_ids: tuple[str, ...]
    generator: str
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConfidenceAssessment:
    confidence: float
    needs_human_escalation: bool
    safety_flags: tuple[str, ...]
    reasons: tuple[str, ...]
    components: Mapping[str, float] = field(default_factory=dict)

    def to_debug(self) -> dict[str, Any]:
        return {
            "confidence": self.confidence,
            "needs_human_escalation": self.needs_human_escalation,
            "safety_flags": list(self.safety_flags),
            "reasons": list(self.reasons),
            "components": dict(sorted(self.components.items())),
        }


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    severity: str = "error"  # "error" (hard) or "repair" (self-correctable)
    field: str | None = None

    def to_debug(self) -> dict[str, Any]:
        item: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
        }
        if self.field:
            item["field"] = self.field
        return item


@dataclass(frozen=True)
class ValidationOutcome:
    result: dict[str, Any]
    issues: tuple[ValidationIssue, ...]
    passed: bool

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def repairs(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "repair")
