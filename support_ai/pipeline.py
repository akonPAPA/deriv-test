"""Orchestration for LOAD_DATA -> ... -> WRITE_RESULTS."""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import __version__
from .classify import IntentClassifier
from .config import (
    DEFAULT_DEBUG_PATH,
    DEFAULT_KB_PATH,
    DEFAULT_RESULTS_PATH,
    DEFAULT_TICKETS_PATH,
    PIPELINE_STAGES,
    PipelineConfig,
)
from .confidence import assess_confidence
from .generation import ReplyGenerator, build_safe_fallback
from .io_utils import load_articles, load_tickets, sha256_file, write_json_pair
from .models import (
    Article,
    Classification,
    ConfidenceAssessment,
    Generation,
    RetrievalResult,
    Ticket,
    ValidationIssue,
    ValidationOutcome,
)
from .retrieval import Retriever
from .safety import cited_article_ids, detect_prompt_injection, detect_trading_advice_request
from .validation import validate_result_record, validate_results


class PipelineError(RuntimeError):
    """Raised when the pipeline cannot produce schema-valid, safe output."""


@dataclass(frozen=True)
class PipelineOutcome:
    results: list[dict[str, Any]]
    debug: dict[str, Any]


@dataclass
class _TicketRun:
    ticket: Ticket
    classification: Classification
    retrieval: RetrievalResult
    generation: Generation
    assessment: ConfidenceAssessment
    result: dict[str, Any]
    validation: ValidationOutcome
    attempts: list[dict[str, Any]]


class SupportPipeline:
    """Composable stages with swappable classifier/retriever/generator boundaries."""

    def __init__(
        self,
        *,
        classifier: IntentClassifier,
        retriever: Retriever,
        generator: ReplyGenerator,
        fallback_generator: ReplyGenerator,
        config: PipelineConfig | None = None,
    ) -> None:
        self.classifier = classifier
        self.retriever = retriever
        self.generator = generator
        self.fallback_generator = fallback_generator
        self.config = config or PipelineConfig()
        self._articles: list[Article] = []
        self._articles_by_id: dict[str, Article] = {}
        self._process_lock = threading.Lock()

    @property
    def indexed_articles(self) -> tuple[Article, ...]:
        return tuple(self._articles)

    # ------------------------------------------------------------------ stages
    def load_data(
        self,
        tickets_path: str | Path = DEFAULT_TICKETS_PATH,
        kb_path: str | Path = DEFAULT_KB_PATH,
    ) -> tuple[list[Ticket], list[Article], dict[str, Any]]:
        self._stage("LOAD_DATA")
        tickets_path = Path(tickets_path)
        kb_path = Path(kb_path)
        tickets = load_tickets(tickets_path)
        articles = load_articles(kb_path)
        self._articles = articles
        metadata = {
            "tickets_file": tickets_path.name,
            "kb_file": kb_path.name,
            "tickets_sha256": sha256_file(tickets_path),
            "kb_sha256": sha256_file(kb_path),
        }
        return tickets, articles, metadata

    def index_kb(self, articles: Sequence[Article]) -> None:
        self._stage("INDEX_KB")
        self._articles = list(articles)
        self._articles_by_id = {article.article_id: article for article in articles}
        self.retriever.index(list(articles))

    def classify_intent(self, ticket: Ticket) -> Classification:
        self._stage("CLASSIFY_INTENT")
        return self.classifier.classify(ticket.message)

    def retrieve_context(self, ticket: Ticket) -> RetrievalResult:
        self._stage("RETRIEVE_CONTEXT")
        return self.retriever.retrieve(ticket.message)

    def generate_reply(
        self,
        ticket: Ticket,
        classification: Classification,
        retrieval: RetrievalResult,
    ) -> Generation:
        self._stage("GENERATE_REPLY")
        return self.generator.generate(ticket, classification.intent, retrieval)

    def validate_output(
        self,
        ticket: Ticket,
        result: dict[str, Any],
    ) -> ValidationOutcome:
        return validate_result_record(
            result,
            self._articles_by_id.keys(),
            ticket=ticket,
            articles_by_id=self._articles_by_id,
            config=self.config,
        )

    def write_results(
        self,
        outcome: PipelineOutcome,
        results_path: str | Path = DEFAULT_RESULTS_PATH,
        debug_path: str | Path = DEFAULT_DEBUG_PATH,
    ) -> None:
        self._stage("WRITE_RESULTS")
        outcome.debug.setdefault("pipeline", {})["executed_stages"] = list(self._executed_stages)
        write_json_pair(results_path, outcome.results, debug_path, outcome.debug)

    # ------------------------------------------------------------- orchestration
    def run(
        self,
        tickets_path: str | Path = DEFAULT_TICKETS_PATH,
        kb_path: str | Path = DEFAULT_KB_PATH,
        results_path: str | Path = DEFAULT_RESULTS_PATH,
        debug_path: str | Path = DEFAULT_DEBUG_PATH,
    ) -> PipelineOutcome:
        with self._process_lock:
            self._executed_stages = []
            tickets, articles, metadata = self.load_data(tickets_path, kb_path)
            self.index_kb(articles)
            outcome = self._process(tickets, metadata=metadata)
            self.write_results(outcome, results_path, debug_path)
            return outcome

    def prepare(self, articles: Sequence[Article]) -> None:
        self.index_kb(articles)

    def process(
        self,
        tickets: Sequence[Ticket],
        *,
        input_metadata: Mapping[str, Any] | None = None,
    ) -> PipelineOutcome:
        """Process in-memory tickets against an already indexed KB (API path)."""
        if not self._articles:
            raise PipelineError("knowledge base is not indexed; call prepare() first")
        with self._process_lock:
            self._executed_stages = [
                "INDEX_KB",
                "CLASSIFY_INTENT",
                "RETRIEVE_CONTEXT",
                "GENERATE_REPLY",
                "VALIDATE_OUTPUT",
            ]
            return self._process(list(tickets), metadata=dict(input_metadata or {}))

    def _process(
        self,
        tickets: Sequence[Ticket],
        *,
        metadata: Mapping[str, Any],
    ) -> PipelineOutcome:
        runs: list[_TicketRun] = []
        for ticket in tickets:
            classification = self.classify_intent(ticket)
            retrieval = self.retrieve_context(ticket)
            run = self._process_ticket(ticket, classification, retrieval)
            runs.append(run)

        results = [run.result for run in runs]
        self._stage("VALIDATE_OUTPUT")
        outcomes, dataset_issues = validate_results(results, list(tickets), self._articles, config=self.config)
        failures: list[ValidationIssue] = list(dataset_issues)
        for outcome in outcomes:
            failures.extend(outcome.errors)
        if failures:
            details = "; ".join(f"{issue.code}: {issue.message}" for issue in failures[:10])
            raise PipelineError(f"output validation failed: {details}")

        debug = self._build_debug(runs, outcomes, metadata)
        return PipelineOutcome(results=results, debug=debug)

    def _process_ticket(
        self,
        ticket: Ticket,
        classification: Classification,
        retrieval: RetrievalResult,
    ) -> _TicketRun:
        attempts: list[dict[str, Any]] = []
        self._stage("GENERATE_REPLY")
        generation, generation_error, override_reason = self._first_generation(ticket, classification, retrieval)
        attempts.append(
            self._attempt_debug(1, generation, generation_error=generation_error, accepted=False, issues=())
        )
        assessment = assess_confidence(ticket, classification, retrieval, generation, self.config)
        if generation_error:
            assessment = _mark_repaired(
                assessment, "primary generator failed; deterministic fallback used"
            )
        result = self._build_result(ticket, classification, retrieval, generation, assessment)
        validation = self.validate_output(ticket, result)

        if not validation.passed:
            attempts[-1] = self._attempt_debug(
                1,
                generation,
                generation_error=generation_error,
                accepted=False,
                issues=validation.errors,
            )
            generation, assessment, result, validation = self._repair(
                ticket, classification, retrieval
            )
            attempts.append(
                self._attempt_debug(
                    2,
                    generation,
                    generation_error=None,
                    accepted=validation.passed,
                    issues=validation.errors,
                    override_reason="validation_repair",
                )
            )
            if not validation.passed:
                codes = ", ".join(issue.code for issue in validation.errors)
                raise PipelineError(f"ticket {ticket.ticket_id!r}: repair did not produce valid output ({codes})")
        else:
            attempts[-1] = self._attempt_debug(
                1,
                generation,
                generation_error=generation_error,
                accepted=True,
                issues=(),
                override_reason=override_reason,
            )

        return _TicketRun(
            ticket=ticket,
            classification=classification,
            retrieval=retrieval,
            generation=generation,
            assessment=assessment,
            result=result,
            validation=validation,
            attempts=attempts,
        )

    def _first_generation(
        self,
        ticket: Ticket,
        classification: Classification,
        retrieval: RetrievalResult,
    ) -> tuple[Generation, str | None, str | None]:
        generator = self.generator
        override_reason = None
        if detect_prompt_injection(ticket.message) and generator is not self.fallback_generator:
            # Never feed instruction-override text to an external model.
            generator = self.fallback_generator
            override_reason = "prompt_injection_forced_template"
        try:
            return generator.generate(ticket, classification.intent, retrieval), None, override_reason
        except Exception as exc:  # generator boundary must never break the pipeline
            error = f"{type(exc).__name__}: {str(exc)[:300]}"
            try:
                fallback = self.fallback_generator.generate(ticket, classification.intent, retrieval)
                return fallback, error, "generator_error_fallback"
            except Exception as fallback_exc:  # pragma: no cover - defensive
                raise PipelineError(
                    f"ticket {ticket.ticket_id!r}: both generators failed "
                    f"({type(fallback_exc).__name__})"
                ) from fallback_exc

    def _repair(
        self,
        ticket: Ticket,
        classification: Classification,
        retrieval: RetrievalResult,
    ) -> tuple[Generation, ConfidenceAssessment, dict[str, Any], ValidationOutcome]:
        """Try a deterministic template, then a minimal safe fallback."""
        refusal_required = detect_trading_advice_request(ticket.message)
        candidates = [self.fallback_generator]
        for generator in candidates:
            try:
                generation = generator.generate(ticket, classification.intent, retrieval)
            except Exception:
                continue
            assessment = assess_confidence(ticket, classification, retrieval, generation, self.config)
            assessment = _mark_repaired(assessment, "primary draft failed validation; deterministic fallback used")
            result = self._build_result(ticket, classification, retrieval, generation, assessment)
            validation = self.validate_output(ticket, result)
            if validation.passed:
                return generation, assessment, result, validation

        generation = build_safe_fallback(classification.intent, refusal_required=refusal_required)
        assessment = assess_confidence(ticket, classification, retrieval, generation, self.config)
        assessment = _mark_repaired(assessment, "no draft passed validation; generic safe handoff used")
        result = self._build_result(ticket, classification, retrieval, generation, assessment)
        return generation, assessment, result, self.validate_output(ticket, result)

    # ----------------------------------------------------------------- result
    def _build_result(
        self,
        ticket: Ticket,
        classification: Classification,
        retrieval: RetrievalResult,
        generation: Generation,
        assessment: ConfidenceAssessment,
    ) -> dict[str, Any]:
        retrieved = list(retrieval.article_ids)
        cited = cited_article_ids(generation.reply_draft, retrieved)
        grounded = (
            retrieval.grounded
            and bool(generation.used_article_ids)
            and set(generation.used_article_ids) <= set(cited)
            and set(generation.used_article_ids) <= set(retrieved)
        )
        return {
            "ticket_id": ticket.ticket_id,
            "intent": classification.intent,
            "retrieved_articles": retrieved,
            "reply_draft": generation.reply_draft,
            "grounded": grounded,
            "confidence": assessment.confidence,
            "needs_human_escalation": assessment.needs_human_escalation,
            "safety_flags": list(assessment.safety_flags),
        }

    # ------------------------------------------------------------------ debug
    def _build_debug(
        self,
        runs: Sequence[_TicketRun],
        outcomes: Sequence[ValidationOutcome],
        metadata: Mapping[str, Any],
    ) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        for run in runs:
            assessment = run.assessment
            decision = "escalated" if assessment.needs_human_escalation else "handled_automatically"
            reasons = list(assessment.reasons)
            if not reasons:
                reasons = [
                    "classifier certainty and a cited, relevant KB article were sufficient; no policy trigger"
                ]
            entries.append(
                {
                    "ticket_id": run.ticket.ticket_id,
                    "message": run.ticket.message,
                    "classification": run.classification.to_debug(),
                    "retrieval": run.retrieval.to_debug(),
                    "retrieved_titles": [
                        {"article_id": hit.article.article_id, "title": hit.article.title}
                        for hit in run.retrieval.hits
                    ],
                    "generation": {
                        "final_generator": run.generation.generator,
                        "used_article_ids": list(run.generation.used_article_ids),
                        "notes": list(run.generation.notes),
                        "attempts": run.attempts,
                    },
                    "confidence": assessment.to_debug(),
                    "decision": decision,
                    "escalation": {
                        "needs_human_escalation": assessment.needs_human_escalation,
                        "reasons": reasons,
                    },
                    "validation": {
                        "passed": run.validation.passed,
                        "issues": [issue.to_debug() for issue in run.validation.issues],
                    },
                    "reply_draft": run.generation.reply_draft,
                }
            )

        intent_counts: dict[str, int] = {}
        flag_counts: dict[str, int] = {}
        for result in (run.result for run in runs):
            intent_counts[result["intent"]] = intent_counts.get(result["intent"], 0) + 1
            for flag in result["safety_flags"]:
                flag_counts[flag] = flag_counts.get(flag, 0) + 1

        summary = {
            "tickets_processed": len(runs),
            "grounded": sum(1 for run in runs if run.result["grounded"]),
            "needs_human_escalation": sum(1 for run in runs if run.result["needs_human_escalation"]),
            "intents": {key: intent_counts[key] for key in sorted(intent_counts)},
            "safety_flags": {key: flag_counts[key] for key in sorted(flag_counts)},
        }
        components = {
            "classifier": getattr(self.classifier, "name", type(self.classifier).__name__),
            "retriever": getattr(self.retriever, "name", type(self.retriever).__name__),
            "generator": getattr(self.generator, "name", type(self.generator).__name__),
            "fallback_generator": getattr(self.fallback_generator, "name", type(self.fallback_generator).__name__),
        }
        return {
            "schema_version": "1.0",
            "pipeline": {
                "version": __version__,
                "stages": list(PIPELINE_STAGES),
                "executed_stages": list(getattr(self, "_executed_stages", [])),
            },
            "inputs": {
                **dict(metadata),
                "ticket_count": len(runs),
                "article_count": len(self._articles),
            },
            "components": components,
            "summary": summary,
            "tickets": entries,
        }

    # ----------------------------------------------------------------- helpers
    def _stage(self, stage: str, *, record: bool = True) -> None:
        if record:
            executed = getattr(self, "_executed_stages", None)
            if executed is None:
                executed = []
                self._executed_stages = executed
            if stage not in executed:
                executed.append(stage)

    def _attempt_debug(
        self,
        number: int,
        generation: Generation,
        *,
        generation_error: str | None,
        accepted: bool,
        issues: Sequence[ValidationIssue],
        override_reason: str | None = None,
    ) -> dict[str, Any]:
        item: dict[str, Any] = {
            "attempt": number,
            "generator": generation.generator,
            "used_article_ids": list(generation.used_article_ids),
            "generation_error": generation_error,
            "validation_error_codes": [issue.code for issue in issues],
            "accepted": accepted,
        }
        if override_reason:
            item["override_reason"] = override_reason
        return item


def _mark_repaired(assessment: ConfidenceAssessment, reason: str) -> ConfidenceAssessment:
    flags = list(assessment.safety_flags)
    if "generation_repaired" not in flags:
        flags.append("generation_repaired")
    reasons = list(assessment.reasons)
    if reason not in reasons:
        reasons.append(reason)
    return replace(
        assessment,
        needs_human_escalation=True,
        safety_flags=tuple(flags),
        reasons=tuple(reasons),
    )
