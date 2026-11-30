# ADR-0006: Deterministic artifacts and debug report

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tech lead, reviewer
- Requirements: reproducibility validation; explainability artifact; testable pipeline
- Related: [ARCHITECTURE](../ARCHITECTURE.md), [Test report](../TEST_REPORT.md)

## Context

The evaluator must confirm that outputs are reproducible for the same inputs. Support reviewers also
need to understand why a ticket was escalated or which article drove a draft. Debug logs with
timestamps and random IDs are poor evidence because they differ on every run.

## Decision

Artifacts are canonical JSON with a stable key order and no run timestamps/random IDs:

- results follow input ticket order;
- flags use a fixed canonical order;
- article ties break by `article_id`;
- debug report includes input SHA-256 hashes, stages executed, component names, classifier scores,
  retrieval titles/scores/matched terms, generation attempts, confidence components, escalation
  reasons and validation issues;
- files are written atomically (`os.replace`) with `0644` permissions;
- `validate.py` runs the pipeline twice in temp dirs and byte-compares results/debug; when the
  committed artifacts were produced offline, it also byte-compares them to the fresh run.

## Consequences

Positive:

- Reproducibility is a hard, automated assertion, not a claim.
- Debug reports are diffable across commits.
- Reviewers can see why T3 escalates or why T4 is refused.

Negative:

- Any non-deterministic component (hosted LLM) breaks byte equality; the validator records this and
  skips byte comparison for LLM-produced artifacts.
- Debug reports can contain customer text; they are local/operator artifacts, not public logs.

Mitigations:

- LLM output is explicitly documented as non-reproducible and escalated when repaired.
- API path does not write debug reports to disk, reducing accidental PII retention.
- Docs state that debug artifacts must be handled under the same policy as ticket data.

## Alternatives considered

1. **Timestamps/request IDs in artifacts** — useful for ops, incompatible with byte reproducibility.
2. **Log-only explainability** — not durable and not structured.
3. **Separate trace store** — infrastructure without a requirement.

## Verification

- `validate.py` reproducibility checks.
- `tests/test_pipeline.py::ReproducibilityTests`.
- `tests/test_validate_script.py`.
- `debug_report.json` structure checks in `validate.py`.
