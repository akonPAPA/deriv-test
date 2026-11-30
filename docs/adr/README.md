# Architecture Decision Records

Architecture decisions are recorded here so future maintainers can see **why** a choice was made,
which alternatives were rejected, and what consequences must be revisited. An ADR is immutable once
accepted; a later decision supersedes it with a new ADR rather than rewriting history.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-offline-first-standard-library.md) | Offline-first standard-library core | Accepted |
| [0002](0002-deterministic-bm25-retrieval.md) | Deterministic local BM25 retrieval | Accepted |
| [0003](0003-rule-classifier-protocol.md) | Rule-based classifier behind a protocol | Accepted |
| [0004](0004-extract-and-rewrite-generation.md) | Extractive/rewrite generation with optional LLM | Accepted |
| [0005](0005-validation-gate-and-repair.md) | Blocking validation with deterministic repair | Accepted |
| [0006](0006-deterministic-artifacts-debug.md) | Deterministic artifacts and debug report | Accepted |
| [0007](0007-keycloak-jwt-jwks-auth.md) | Keycloak JWT/JWKS authentication at the API edge | Accepted |
| [0008](0008-stdlib-http-api.md) | Standard-library HTTP API with a production caveat | Accepted |

## ADR template

```markdown
# ADR-NNNN: Title

- Status: Proposed | Accepted | Superseded by ADR-XXXX | Deprecated
- Date: YYYY-MM-DD
- Deciders: role/team
- Requirements: R-...
- Related: docs/...

## Context
Forces, constraints, developer and system concerns.

## Decision
What we will do.

## Alternatives considered
Options and why they lost.

## Consequences
Positive, negative, risks, follow-ups.

## Verification
Tests/artifacts that prove the decision was implemented.
```

## When to write an ADR

Write one when a choice is significant, hard to reverse, affects multiple modules, or would surprise a
new maintainer. Examples: new external dependency, auth scheme, storage, public schema, retrieval
algorithm, deployment model, or a deliberate deviation from a requirement. Do not write ADRs for
local refactors.

## Status lifecycle

`Proposed → Accepted → (Superseded by ADR-XXXX | Deprecated)`. To change a decision, add a new ADR
and add a `Superseded by` line to the old one. The [documentation workflow](../README.md#documentation-workflow)
and `scripts/check_docs.py` enforce that every ADR has valid metadata.
