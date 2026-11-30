# ADR-0003: Rule-based classifier behind a protocol

- Status: Accepted
- Date: 2026-11-30
- Deciders: AI engineer
- Requirements: classify into six allowed labels; constrained labels; swappable classifier
- Related: [ARCHITECTURE](../ARCHITECTURE.md), [ADR-0004](0004-extract-and-rewrite-generation.md)

## Context

Six intents are specified: deposit, password reset, withdrawal, account lock, trading advice, other.
The sample domain is small and compliance-sensitive. Classification errors matter most for trading
advice (must refuse) and for choosing the response policy. An LLM classifier would add latency,
cost, nondeterminism, and a failure mode where the model emits an invalid label.

## Decision

Use weighted, de-duplicated phrase signals over stemmed tokens. The classifier:

- scores every allowed intent and abstains to `other` below a threshold;
- detects ambiguity when the runner-up reaches 55% of the winner;
- returns per-intent scores and matched signals for explainability;
- is exposed via `IntentClassifier` protocol and selected in the composition root.

A trading-advice **safety detector** runs independently of the classifier (in confidence and
validation) so a misclassification cannot cause advice to be emitted.

## Consequences

Positive:

- Deterministic, fast, testable, explainable.
- Invalid labels are impossible by construction.
- Easy to tune with a new phrase and a regression test.

Negative:

- Paraphrases outside the rules fall to `other` and escalate.
- Rule overlap can produce ambiguity (handled by escalation).

Mitigations:

- `other` is a safe outcome, not a failure to hide.
- Detectors cover advice/prompt injection/account-specific language independently.
- The protocol allows an LLM/embedding classifier later, with the validation contract unchanged.

## Alternatives considered

1. **LLM classification** — label set could be constrained with structured output, but still
   nondeterministic and unavailable offline.
2. **Pure keyword matching** — no confidence or ambiguity signal.
3. **Embedding nearest-intent** — requires a model and labelled examples; overkill here.

## Verification

- `tests/test_classifier_retrieval.py` covers paraphrases, ambiguity and `other`.
- `tests/test_pipeline.py` covers all five sample tickets and unseen cases.
- Debug report exposes scores/signals.

## Note on earlier checkpoint

A prior checkpoint on `main` used a larger shared domain pack with explicit conflict resolution. It
was not integrated here because this delivery needed a compact, fully tested end-to-end contract; the
rule vocabulary can be enriched under this ADR without changing interfaces.
