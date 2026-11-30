# ADR-0001: Offline-first standard-library core

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tech lead, AI engineer
- Requirements: runtime without secrets; offline fallback; clean-checkout runnability; SWAP-11
- Related: [ARCHITECTURE](../ARCHITECTURE.md), [ADR-0008](0008-stdlib-http-api.md)

## Context

The evaluator must run the solution from a clean checkout. A hosted LLM may be unavailable, API keys
may be absent, and network access should not be required for the knowledge path. The challenge also
explicitly asks for a non-LLM fallback and a cleanly testable pipeline.

The repository has a very small KB (five articles) and six intents. Installing scikit-learn, a vector
store, or an LLM SDK would introduce dependency resolution, version drift, and offline failure modes
for functionality that can be implemented in a few hundred lines.

## Decision

The core pipeline, classifier, BM25 retrieval, template generation, validation, CLI and tests use
only the Python standard library (3.11+). Optional components are isolated:

- hosted LLM generation is behind `LLMReplyGenerator` and is selected only when configured;
- Keycloak auth and the HTTP API are separate packages with no third-party runtime requirements;
- the Docker image runs the same stdlib code.

## Consequences

Positive:

- `python main.py` and `python validate.py` work with no installation, network or secrets.
- Attack surface and supply-chain risk are low.
- Deterministic behaviour is easier to reason about and reproduce.
- The evaluator can inspect every algorithm locally.

Negative:

- We own BM25/rules/crypto code instead of relying on vetted libraries.
- The API uses a simple HTTP server rather than a production ASGI stack.
- Hosted LLM and embedding integrations are intentionally less convenient.

Mitigations:

- Hand-rolled RS256 verification is limited to verification (no signing), follows RFC 8017 and is
  tested against static signed fixtures; production must still prefer a vetted crypto library.
- [Operations](../OPERATIONS.md#production-migration) documents the migration path.

## Alternatives considered

1. **FastAPI + scikit-learn + PyJWT** — better production ergonomics, but incompatible with a clean,
   dependency-free evaluation.
2. **LLM-first pipeline** — unacceptable nondeterminism and availability dependency.
3. **Vendor a minimal dependency set** — still requires `pip install`; the offline requirement wins.

## Verification

- `python main.py` from a clean checkout.
- `python validate.py` runs the pipeline twice without network and compares artifacts.
- `tests/test_pipeline.py`, `tests/test_validate_script.py`.
- The API/auth tests use only stdlib plus the test suite.
