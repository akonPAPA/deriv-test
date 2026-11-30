# ADR-0005: Blocking validation with deterministic repair

- Status: Accepted
- Date: 2026-11-30
- Deciders: AI engineer, compliance reviewer
- Requirements: validate before write; trading refusal; unsupported claims need flag/escalation; schema; confidence
- Related: [ARCHITECTURE](../ARCHITECTURE.md), [ADR-0004](0004-extract-and-rewrite-generation.md)

## Context

Generation can be wrong even with grounding. The brief requires validation before writing and
specific checks (schema, allowed intents, known article IDs, confidence range, trading refusal,
unsupported claims). Logging a warning while publishing an unsafe draft would not protect the
customer.

The pipeline also needs to remain available when a generator fails. A hard crash on every bad model
response is not production-minded, but silently sending it is worse.

## Decision

Validation is a **gate**:

1. Structural checks: exact fields/types, intent enum, 1–3 known unique articles, finite confidence
   in `[0,1]`, boolean flags, no duplicates.
2. Semantic checks: grounded citations, escalation consistency, trading refusal (including
   ticket-derived advice detection), withdrawal policy escalation, unsupported promises/amounts/
   timelines, foreign citations, advice-flag presence.
3. Failed validation triggers the repair ladder: requested generator → deterministic template →
   minimal safe handoff.
4. If the safe handoff still fails, the pipeline raises; nothing invalid is written.
5. The original attempt, issue codes and final generator are recorded in the debug artifact.

A claim detector runs both during confidence assessment (to flag/escalate) and validation (to block).
The final reply therefore never contains an unsupported promise, even if the attempt was flagged.

## Consequences

Positive:

- Invalid or unsafe output cannot become a published artifact.
- Repair is observable and attributable.
- Schema errors are caught at the boundary, not by downstream consumers.

Negative:

- A repaired reply may be generic and less helpful.
- Strict validation can reject otherwise plausible output (e.g., an uncited but correct answer).
- Extra CPU cost is negligible.

Mitigations:

- Escalation ensures a human handles repaired low-quality cases.
- Debug report preserves context for review.
- Template fallback usually still answers the intent.

## Alternatives considered

1. **Warn-only validation** — violates the safety intent.
2. **Schema-only validation** — misses policy/grounding failures.
3. **Auto-sanitize silently** — hides quality regressions from operators.
4. **Retry LLM until valid** — unbounded cost/latency and still no guarantee.

## Verification

- `tests/test_validation.py` (schema/intent/confidence/citations/trading/claims/policy).
- `tests/test_pipeline.py::test_unsafe_generation_is_repaired_and_not_emitted`.
- `validate.py` revalidates committed artifacts.
- `results.json` and debug attempt records.
