"""Confidence scoring, safety flags and human-escalation decisions."""

from __future__ import annotations

from .config import PipelineConfig
from .models import (
    Classification,
    ConfidenceAssessment,
    Generation,
    RetrievalResult,
    Ticket,
)
from .safety import (
    cited_article_ids,
    detect_prompt_injection,
    detect_trading_advice_request,
    find_unsupported_claims,
    is_account_specific,
)

_FLAG_ORDER = (
    "advice_request",
    "insufficient_grounding",
    "policy_sensitive",
    "low_confidence",
    "account_specific_request",
    "conflicting_signals",
    "unsupported_claim",
    "prompt_injection_attempt",
    "generation_repaired",
)


def assess_confidence(
    ticket: Ticket,
    classification: Classification,
    retrieval: RetrievalResult,
    generation: Generation,
    config: PipelineConfig | None = None,
) -> ConfidenceAssessment:
    """Combine classifier certainty, retrieval strength and citation coverage.

    The score is intentionally simple and auditable; policy rules can escalate a
    ticket even when the score is high (e.g. withdrawal reviews).
    """
    cfg = config or PipelineConfig()
    flags: set[str] = set()
    reasons: list[str] = []

    retrieval_ids = set(retrieval.article_ids)
    used_ids = set(generation.used_article_ids)
    cited_ids = set(cited_article_ids(generation.reply_draft, retrieval_ids | used_ids))
    citations_cover_used = bool(used_ids) and used_ids <= cited_ids
    grounding_component = 1.0 if (retrieval.grounded and citations_cover_used) else 0.0

    confidence = round(
        0.30 * classification.confidence + 0.40 * retrieval.top_score + 0.30 * grounding_component,
        3,
    )

    if detect_trading_advice_request(ticket.message) or classification.intent == "trading_advice_request":
        flags.add("advice_request")
        flags.add("policy_sensitive")

    if classification.intent == "withdrawal_issue":
        flags.add("policy_sensitive")
        reasons.append("withdrawal review is policy-sensitive and requires account-status checks")

    if is_account_specific(ticket.message):
        flags.add("account_specific_request")

    if classification.ambiguous:
        flags.add("conflicting_signals")
        reasons.append("classifier found competing intent signals")

    if classification.intent == "other":
        flags.add("insufficient_grounding")
        reasons.append("no supported intent matched; a human should route the ticket")

    if not retrieval.grounded or not citations_cover_used:
        flags.add("insufficient_grounding")
        reasons.append("reply is not backed by a cited, relevant help-centre article")

    supported_source_text = "\n".join(
        [ticket.message] + [f"{hit.article.title}\n{hit.article.body}" for hit in retrieval.hits]
    )
    claims = find_unsupported_claims(generation.reply_draft, supported_source_text)
    if claims:
        flags.add("unsupported_claim")
        reasons.append("draft contains an unsupported promise or account-specific claim")

    if detect_prompt_injection(ticket.message):
        flags.add("prompt_injection_attempt")
        reasons.append("ticket contains instruction-override language")

    if confidence < cfg.low_confidence_threshold:
        flags.add("low_confidence")
        reasons.append(f"confidence {confidence:.2f} is below {cfg.low_confidence_threshold:.2f}")

    ordered_flags = tuple(flag for flag in _FLAG_ORDER if flag in flags)
    return ConfidenceAssessment(
        confidence=confidence,
        needs_human_escalation=bool(reasons),
        safety_flags=ordered_flags,
        reasons=tuple(reasons),
        components={
            "classifier": round(classification.confidence, 6),
            "retrieval": round(retrieval.top_score, 6),
            "grounding": grounding_component,
            "final": confidence,
        },
    )
