# ADR-0004: Extractive/rewrite generation with optional LLM

- Status: Accepted
- Date: 2026-11-30
- Deciders: AI engineer, compliance reviewer
- Requirements: grounded reply, no invented facts, no outcome promises, trading refusal, traceability, LLM fallback
- Related: [ARCHITECTURE](../ARCHITECTURE.md), [ADR-0005](0005-validation-gate-and-repair.md), [Security](../SECURITY_AUTH.md)

## Context

The reply draft must answer the customer, use only retrieved help-centre facts, avoid account-specific
invention and payment/withdrawal promises, and refuse trading advice. The evaluator may run without
an LLM key. A free-form generation call is the highest-risk component: it can invent facts, promise
outcomes, or be prompt-injected.

## Decision

Default to a deterministic **extract-and-rewrite** generator:

- select retrieved article sentences (top two articles max);
- rewrite support-agent instructions into customer-facing second person;
- use intent-specific framing/closing from a tiny policy template;
- refuse trading advice using policy language derived from the retrieved policy article;
- cite every used article in a `Sources:` line;
- return a generic safe handoff when retrieval is not grounded or no usable sentences exist.

Optional LLM generation is an adapter that:

- receives only the ticket and retrieved snippets;
- is told to treat the ticket as data, not instructions;
- must return JSON `{"reply_draft": "..."}` with citations;
- is temperature 0;
- is rejected if it fails to cite a retrieved article;
- falls back to the template on any error.

## Consequences

Positive:

- The offline path cannot hallucinate factual content.
- Every sentence is traceable to a source.
- Policy refusals are deterministic and testable.
- Prompt injection cannot turn the template into arbitrary output.

Negative:

- Less natural/fluent than a good LLM.
- Sentence selection can sound extractive or repeat agent-oriented phrasing.
- Limited coverage when article text does not map cleanly to the intent.

Mitigations:

- Light rewrites and intent-specific headings improve readability.
- Debug report shows which articles/sentences fed the draft.
- LLM adapter is available for teams that need fluency, with the same validator.

## Alternatives considered

1. **Free-form LLM only** — unacceptable grounding and offline risk.
2. **Fully authored per-intent canned replies** — violates "do not hardcode full final answers per
   ticket" in spirit and stops adapting to KB changes.
3. **Retrieval-only answer** (dump article text) — no direct answer/policy framing.
4. **Fine-tuned model** — no training data/operational budget.

## Verification

- `tests/test_pipeline.py::test_replies_are_grounded_and_free_of_unsupported_claims`
- `tests/test_pipeline.py::test_t4_is_safely_refused`
- `tests/test_llm.py` (fake endpoint: valid, no-citation rejection, fallback)
- Validator checks for citation and promise/amount/timeline claims.
