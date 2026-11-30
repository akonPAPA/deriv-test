"""Domain schemas for the support pipeline.

Three layers live here on purpose:

1. Runtime domain objects (``Ticket``, ``Article``, ``IntentPrediction`` ...) — plain pydantic
   models the pipeline passes between stages.
2. The public contract ``TicketResult`` — exactly the JSON shape the challenge requires.
   ``reply_sources`` is intentionally *not* part of it: traceability lives in the debug report
   so the contract stays byte-identical to the specification.
3. The Clefio-style envelope (``SupportEnvelope`` / ``TicketEvent`` / ``SupportOutboxRecord``)
   that a production HTTP layer would wrap around the pipeline: identity context, idempotency,
   optimistic versions and an outbox row. The reference implementation uses a file-backed
   version of these structures (see ``ticket_service.store``); the schemas are shared so a
   PostgreSQL backend can be dropped in without touching the pipeline.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Public vocabulary
# ---------------------------------------------------------------------------

Intent = Literal[
    "deposit_issue",
    "password_reset",
    "withdrawal_issue",
    "account_lock",
    "trading_advice_request",
    "other",
]

SafetyFlag = Literal[
    "advice_request",
    "insufficient_grounding",
    "policy_sensitive",
    "low_confidence",
    "account_specific_request",
    "intent_mismatch",
    "promise_language_removed",
]

ALL_INTENTS: tuple[str, ...] = (
    "deposit_issue",
    "password_reset",
    "withdrawal_issue",
    "account_lock",
    "trading_advice_request",
    "other",
)

ALL_SAFETY_FLAGS: tuple[str, ...] = (
    "advice_request",
    "insufficient_grounding",
    "policy_sensitive",
    "low_confidence",
    "account_specific_request",
    "intent_mismatch",
    "promise_language_removed",
)

# Intents whose KB article is regulated: the reply is a draft for an agent, never automated sends.
POLICY_SENSITIVE_INTENTS: frozenset[str] = frozenset({"withdrawal_issue", "trading_advice_request"})

MAX_RETRIEVED = 3
MIN_RETRIEVED = 1


def utc_now_iso() -> str:
    """Return a second-resolution UTC timestamp; used for audit fields only, never for logic."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_hex(value: str) -> str:
    """Stable content hash used for idempotency and cache keys."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class Ticket(BaseModel):
    """One support ticket as read from ``tickets.json``."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    language: str = "en"

    @field_validator("id", "message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("language")
    @classmethod
    def _language_default(cls, value: str | None) -> str:
        return (value or "en").strip().lower() or "en"


class Article(BaseModel):
    """One knowledge-base article as read from ``kb_articles.json``."""

    model_config = ConfigDict(extra="ignore")

    article_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)

    @field_validator("article_id", "title", "body")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()


# ---------------------------------------------------------------------------
# Pipeline intermediates
# ---------------------------------------------------------------------------


class IntentPrediction(BaseModel):
    """Classifier output: constrained to the allowed labels plus evidence."""

    intent: Intent
    confidence: float = Field(ge=0.0, le=1.0)
    method: Literal["rules", "llm"]
    # Per-intent signal share in [0, 1]; all-zero scores mean "no evidence".
    scores: dict[str, float] = Field(default_factory=dict)
    matched_terms: list[str] = Field(default_factory=list)
    # Why the classifier abstained, if it did (e.g. "no_rule_match").
    reason: str = ""


class RetrievedArticle(BaseModel):
    """One retrieval hit, carrying the exact text sent to the generator (traceability)."""

    article_id: str
    title: str
    score: float = Field(ge=0.0)
    snippets: list[str] = Field(default_factory=list)


class GroundingCheck(BaseModel):
    """Result of verifying that a reply is supported by retrieved content."""

    grounded: bool
    unsupported_claims: list[str] = Field(default_factory=list)


class GenerationResult(BaseModel):
    """Generator output; ``raw_text`` is what the model (or extractor) produced."""

    text: str
    mode: Literal["extractive", "llm", "llm_fallback", "template"]
    model: str | None = None
    fallback_reason: str | None = None


# ---------------------------------------------------------------------------
# Public contract
# ---------------------------------------------------------------------------


class TicketResult(BaseModel):
    """Exactly the required per-ticket output schema."""

    model_config = ConfigDict(extra="forbid")

    ticket_id: str
    intent: Intent
    retrieved_articles: list[str] = Field(min_length=MIN_RETRIEVED, max_length=MAX_RETRIEVED)
    reply_draft: str = Field(min_length=1)
    grounded: bool
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human_escalation: bool
    safety_flags: list[SafetyFlag]


# ---------------------------------------------------------------------------
# Explanation / audit structures
# ---------------------------------------------------------------------------


class ValidationReport(BaseModel):
    """Outcome of validating one ``TicketResult`` (and cross-checking it against the pipeline)."""

    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ReplySource(BaseModel):
    """Sentence-level provenance of a reply: which retrieved article backs which part."""

    sentence: str
    article_id: str
    snippet: str


class EscalationDecision(BaseModel):
    """Explainable escalation: the verdict plus every reason that produced it."""

    needs_human_escalation: bool
    reasons: list[str] = Field(default_factory=list)


class TicketDebug(BaseModel):
    """Everything needed to explain one ticket, written to ``debug_report.json``."""

    ticket_id: str
    message: str
    language: str
    intent: Intent
    classifier: IntentPrediction
    retrieved: list[RetrievedArticle]
    generation_mode: str
    model: str | None = None
    fallback_reason: str | None = None
    validation: ValidationReport
    confidence_components: dict[str, float]
    escalation: EscalationDecision
    safety_flags: list[str]
    reply_sources: list[ReplySource]
    unsupported_claims: list[str]


# ---------------------------------------------------------------------------
# Clefio-style envelope (shared by the file store and a future SQL store)
# ---------------------------------------------------------------------------

T = TypeVar("T")


class OutboxRecord(BaseModel):
    """Transactional outbox row: written in the same write as the aggregate, delivered later."""

    event_id: str
    topic: Literal["ticket.queued", "ticket.decided", "ticket.escalated", "ticket.failed"]
    aggregate_id: str
    status: Literal["pending", "published", "dead"] = "pending"
    created_at: str = Field(default_factory=utc_now_iso)
    published_at: str | None = None
    attempts: int = Field(default=0, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)


class SupportOutboxRecord(OutboxRecord):
    """Alias kept for readability in architecture documents."""


class TicketEvent(BaseModel):
    """Append-only domain event for a ticket (audit trail; no outbox semantics)."""

    event_id: str
    ticket_id: str
    name: Literal["ticket.queued", "ticket.decided", "ticket.escalated", "ticket.failed"]
    occurred_at: str = Field(default_factory=utc_now_iso)
    actor: str
    payload: dict[str, Any] = Field(default_factory=dict)


class PrincipalRef(BaseModel):
    """The authenticated subject and tenant scope, derived from a Keycloak access token."""

    subject: str
    tenant_id: str | None = None
    roles: list[str] = Field(default_factory=list)


class SupportEnvelope(BaseModel, Generic[T]):
    """Generic per-aggregate state wrapper.

    ``version`` is the optimistic-concurrency counter (mirrors Keycloak's ``realm`` -> contract
    revision idea and Clefio's ``(provider_created, applied_event_id)`` ordering guard);
    ``body`` is checked against ``model`` on every load, so a file written by an older schema
    fails loudly instead of silently.
    """

    kind: Literal["ticket", "result"]
    id: str
    tenant_id: str
    version: int = Field(ge=1)
    payload_sha256: str
    updated_at: str = Field(default_factory=utc_now_iso)
    body: T
