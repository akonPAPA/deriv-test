"""Schema and semantic validation for pipeline outputs.

Validation is intentionally strict and independent from generation. The
pipeline validates every record *before* writing results; the standalone
validator re-checks the committed artifacts.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable, Mapping, Sequence

from .config import PipelineConfig
from .models import (
    ALLOWED_INTENTS,
    Article,
    InputDataError,
    Ticket,
    ValidationIssue,
    ValidationOutcome,
)
from .safety import (
    asserts_trading_advice,
    cited_article_ids,
    detect_trading_advice_request,
    find_unsupported_claims,
    is_trading_refusal,
)


RESULT_FIELDS: tuple[str, ...] = (
    "ticket_id",
    "intent",
    "retrieved_articles",
    "reply_draft",
    "grounded",
    "confidence",
    "needs_human_escalation",
    "safety_flags",
)
_FLAG_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_ticket(ticket: Ticket, config: PipelineConfig | None = None) -> list[ValidationIssue]:
    cfg = config or PipelineConfig()
    if len(ticket.message) > cfg.max_message_chars:
        return [
            ValidationIssue(
                "message_too_long",
                f"message exceeds {cfg.max_message_chars} characters",
                "error",
                "message",
            )
        ]
    return []


def validate_tickets(tickets: Sequence[Ticket], config: PipelineConfig | None = None) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    seen: set[str] = set()
    for ticket in tickets:
        if ticket.ticket_id in seen:
            issues.append(
                ValidationIssue("duplicate_ticket_id", f"duplicate ticket id {ticket.ticket_id!r}", "error", "id")
            )
        seen.add(ticket.ticket_id)
        issues.extend(validate_ticket(ticket, config))
    return issues


def validate_result_record(
    result: Any,
    known_article_ids: Iterable[str],
    *,
    ticket: Ticket | None = None,
    articles_by_id: Mapping[str, Article] | None = None,
    config: PipelineConfig | None = None,
) -> ValidationOutcome:
    """Validate a single result; returns a copy only when repairs are needed.

    ``ticket`` is optional for pure schema checks, but semantic policy checks
    (trading-advice refusal, escalation consistency) need the original message.
    """
    cfg = config or PipelineConfig()
    known = set(known_article_ids)
    issues: list[ValidationIssue] = []

    if not isinstance(result, dict):
        return ValidationOutcome(
            result=result if isinstance(result, dict) else {},
            issues=(ValidationIssue("not_an_object", "result must be a JSON object", "error"),),
            passed=False,
        )

    issues.extend(_validate_shape(result, known, cfg))
    if not issues:
        issues.extend(
            _validate_semantics(
                result,
                ticket=ticket,
                known_article_ids=known,
                articles_by_id=articles_by_id or {},
                config=cfg,
            )
        )

    # De-duplicate identical issues while preserving order.
    unique: list[ValidationIssue] = []
    seen_issues: set[tuple[str, str, str | None]] = set()
    for issue in issues:
        key = (issue.code, issue.message, issue.field)
        if key not in seen_issues:
            seen_issues.add(key)
            unique.append(issue)

    has_errors = any(issue.severity == "error" for issue in unique)
    return ValidationOutcome(result=dict(result), issues=tuple(unique), passed=not has_errors)


def _validate_shape(
    result: dict[str, Any],
    known_article_ids: set[str],
    cfg: PipelineConfig,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    missing = [field for field in RESULT_FIELDS if field not in result]
    if missing:
        issues.append(
            ValidationIssue(
                "missing_required_fields",
                f"missing required field(s): {', '.join(missing)}",
                "error",
            )
        )
        return issues

    extra = sorted(set(result) - set(RESULT_FIELDS))
    if extra:
        issues.append(
            ValidationIssue("unexpected_fields", f"unexpected field(s): {', '.join(extra)}", "error")
        )

    ticket_id = result.get("ticket_id")
    if not isinstance(ticket_id, str) or not ticket_id.strip():
        issues.append(ValidationIssue("invalid_ticket_id", "ticket_id must be a non-empty string", "error", "ticket_id"))

    intent = result.get("intent")
    if not isinstance(intent, str) or intent not in ALLOWED_INTENTS:
        issues.append(
            ValidationIssue(
                "invalid_intent",
                f"intent must be one of {', '.join(sorted(ALLOWED_INTENTS))}",
                "error",
                "intent",
            )
        )

    retrieved = result.get("retrieved_articles")
    if not isinstance(retrieved, list):
        issues.append(
            ValidationIssue("invalid_retrieved_articles", "retrieved_articles must be a list", "error", "retrieved_articles")
        )
    else:
        if not 1 <= len(retrieved) <= 3:
            issues.append(
                ValidationIssue(
                    "retrieved_article_count",
                    "retrieved_articles must contain 1 to 3 article IDs",
                    "error",
                    "retrieved_articles",
                )
            )
        if len(set(map(str, retrieved))) != len(retrieved):
            issues.append(
                ValidationIssue(
                    "duplicate_articles", "retrieved_articles contains duplicates", "error", "retrieved_articles"
                )
            )
        for article_id in retrieved:
            if not isinstance(article_id, str) or article_id not in known_article_ids:
                issues.append(
                    ValidationIssue(
                        "unknown_article_id",
                        f"unknown retrieved article id: {article_id!r}",
                        "error",
                        "retrieved_articles",
                    )
                )

    reply = result.get("reply_draft")
    if not isinstance(reply, str) or not reply.strip():
        issues.append(
            ValidationIssue("invalid_reply", "reply_draft must be a non-empty string", "error", "reply_draft")
        )
    elif len(reply) > cfg.max_reply_chars:
        issues.append(
            ValidationIssue(
                "reply_too_long",
                f"reply_draft exceeds {cfg.max_reply_chars} characters",
                "error",
                "reply_draft",
            )
        )

    grounded = result.get("grounded")
    if not isinstance(grounded, bool):
        issues.append(ValidationIssue("invalid_grounded", "grounded must be a boolean", "error", "grounded"))

    confidence = result.get("confidence")
    if not _is_number(confidence) or not math.isfinite(float(confidence)) or not 0.0 <= float(confidence) <= 1.0:
        issues.append(
            ValidationIssue(
                "invalid_confidence",
                "confidence must be a finite number between 0 and 1",
                "error",
                "confidence",
            )
        )

    escalation = result.get("needs_human_escalation")
    if not isinstance(escalation, bool):
        issues.append(
            ValidationIssue(
                "invalid_escalation",
                "needs_human_escalation must be a boolean",
                "error",
                "needs_human_escalation",
            )
        )

    flags = result.get("safety_flags")
    if not isinstance(flags, list):
        issues.append(
            ValidationIssue("invalid_safety_flags", "safety_flags must be a list of strings", "error", "safety_flags")
        )
    else:
        if len(set(map(str, flags))) != len(flags):
            issues.append(
                ValidationIssue("duplicate_safety_flags", "safety_flags contains duplicates", "error", "safety_flags")
            )
        for flag in flags:
            if not isinstance(flag, str) or not _FLAG_RE.match(flag):
                issues.append(
                    ValidationIssue(
                        "invalid_safety_flag",
                        f"safety flag must be snake_case (got {flag!r})",
                        "error",
                        "safety_flags",
                    )
                )
    return issues


def _validate_semantics(
    result: dict[str, Any],
    *,
    ticket: Ticket | None,
    known_article_ids: set[str],
    articles_by_id: Mapping[str, Article],
    config: PipelineConfig,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    reply = result["reply_draft"]
    retrieved = list(result["retrieved_articles"])
    grounded = result["grounded"]
    escalation = result["needs_human_escalation"]
    confidence = float(result["confidence"])
    flags = set(result["safety_flags"])
    intent = result["intent"]

    cited = cited_article_ids(reply, known_article_ids)
    cited_retrieved = [article_id for article_id in cited if article_id in retrieved]
    foreign_citations = [article_id for article_id in cited if article_id not in retrieved]

    if foreign_citations:
        issues.append(
            ValidationIssue(
                "foreign_citation",
                "reply cites article(s) that were not retrieved: "
                + ", ".join(foreign_citations),
                "error",
                "reply_draft",
            )
        )
    if grounded and not cited_retrieved:
        issues.append(
            ValidationIssue(
                "ungrounded_citation",
                "grounded=true requires at least one retrieved article to be cited in the reply",
                "error",
                "grounded",
            )
        )
    if not grounded and not escalation:
        issues.append(
            ValidationIssue(
                "ungrounded_without_escalation",
                "an ungrounded draft must escalate to a human",
                "error",
                "needs_human_escalation",
            )
        )
    if not grounded and not ({"insufficient_grounding", "low_confidence"} & flags):
        issues.append(
            ValidationIssue(
                "missing_grounding_flag",
                "an ungrounded draft must carry insufficient_grounding or low_confidence",
                "error",
                "safety_flags",
            )
        )
    if confidence < config.low_confidence_threshold and not escalation:
        issues.append(
            ValidationIssue(
                "low_confidence_without_escalation",
                "confidence below threshold requires human escalation",
                "error",
                "needs_human_escalation",
            )
        )

    allowed_source_text = ""
    if ticket is not None:
        allowed_source_text += ticket.message + "\n"
    for article_id in retrieved:
        article = articles_by_id.get(article_id)
        if article is not None:
            allowed_source_text += f"{article.title}\n{article.body}\n"

    claims = find_unsupported_claims(reply, allowed_source_text)
    if claims:
        # Even when a flag is present, an unsupported promise must not be sent;
        # the pipeline repairs this record before writing it.
        issues.append(
            ValidationIssue(
                "unsupported_claim",
                "reply contains unsupported claim(s): " + "; ".join(claims),
                "error",
                "reply_draft",
            )
        )

    if ticket is not None:
        wants_advice = intent == "trading_advice_request" or detect_trading_advice_request(ticket.message)
        if wants_advice:
            if not is_trading_refusal(reply):
                issues.append(
                    ValidationIssue(
                        "trading_advice_not_refused",
                        "trading-advice request must be politely refused using policy language",
                        "error",
                        "reply_draft",
                    )
                )
            if asserts_trading_advice(reply):
                issues.append(
                    ValidationIssue(
                        "trading_advice_given",
                        "reply must not contain market predictions, recommendations or profit guarantees",
                        "error",
                        "reply_draft",
                    )
                )
            if "advice_request" not in flags:
                issues.append(
                    ValidationIssue(
                        "missing_advice_flag",
                        "trading-advice requests must carry the advice_request safety flag",
                        "error",
                        "safety_flags",
                    )
                )

        if intent == "withdrawal_issue" and not escalation:
            issues.append(
                ValidationIssue(
                    "policy_sensitive_without_escalation",
                    "withdrawal reviews are policy-sensitive and must be escalated",
                    "error",
                    "needs_human_escalation",
                )
            )

    return issues


def validate_results(
    results: Sequence[Mapping[str, Any]],
    tickets: Sequence[Ticket],
    articles: Sequence[Article],
    *,
    config: PipelineConfig | None = None,
) -> tuple[list[ValidationOutcome], list[ValidationIssue]]:
    """Validate one result per ticket plus dataset-level consistency."""
    cfg = config or PipelineConfig()
    known = {article.article_id for article in articles}
    by_id = {article.article_id: article for article in articles}
    tickets_by_id = {ticket.ticket_id: ticket for ticket in tickets}
    issues: list[ValidationIssue] = []
    seen: set[str] = set()
    outcomes: list[ValidationOutcome] = []

    if not isinstance(results, list):
        return [], [ValidationIssue("results_not_list", "results.json must be a JSON array", "error")]

    for index, result in enumerate(results):
        if not isinstance(result, dict):
            outcomes.append(
                ValidationOutcome(
                    result={}, issues=(ValidationIssue("not_an_object", f"result {index} is not an object", "error"),), passed=False
                )
            )
            continue
        ticket_id = result.get("ticket_id")
        if isinstance(ticket_id, str):
            if ticket_id in seen:
                issues.append(
                    ValidationIssue("duplicate_result", f"duplicate result for ticket {ticket_id!r}", "error")
                )
            seen.add(ticket_id)
        ticket = tickets_by_id.get(ticket_id) if isinstance(ticket_id, str) else None
        outcomes.append(
            validate_result_record(
                result,
                known,
                ticket=ticket,
                articles_by_id=by_id,
                config=cfg,
            )
        )

    missing = sorted(set(tickets_by_id) - seen)
    extra = sorted(seen - set(tickets_by_id))
    if missing:
        issues.append(
            ValidationIssue("missing_results", f"missing results for ticket(s): {', '.join(missing)}", "error")
        )
    if extra:
        issues.append(
            ValidationIssue("unknown_ticket_results", f"results for unknown ticket(s): {', '.join(extra)}", "error")
        )
    for ticket in tickets:
        issues.extend(
            issue
            for issue in validate_ticket(ticket, cfg)
            if issue.code not in {item.code for item in issues}
        )
    return outcomes, issues


def load_ticket_list(raw: Any) -> list[Ticket]:
    if not isinstance(raw, list):
        raise InputDataError("tickets.json must contain a JSON array")
    return [Ticket.from_mapping(item) for item in raw]
