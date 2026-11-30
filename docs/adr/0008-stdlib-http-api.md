# ADR-0008: Standard-library HTTP API with a production caveat

- Status: Accepted
- Date: 2026-11-30
- Deciders: Tech lead, operations
- Requirements: runnable clean checkout; Keycloak-protected API; no external APIs required
- Related: [Operations](../OPERATIONS.md#production-migration), [Security](../SECURITY_AUTH.md), [ADR-0001](0001-offline-first-standard-library.md)

## Context

The brief requires a runnable service and a single validation command, and the user requires Keycloak
auth. A conventional choice is FastAPI + Uvicorn, which offers routing, validation, OpenAPI and a
production server. However, installing it in a clean checkout adds a dependency and contradicts the
offline-first, no-pip constraint used for the core.

The API surface is tiny:

- health,
- current principal,
- read KB,
- process a bounded ticket batch.

## Decision

Implement the API with `http.server.ThreadingHTTPServer`, a small router, strict request parsing, a
body size/Content-Length limit, generic auth errors, and a Keycloak token validator. Bind to
`127.0.0.1` by default; compose binds `0.0.0.0` inside the container.

This is deliberately a **challenge delivery server**, not a claim of production readiness. The
Python documentation warns that `http.server` is not recommended for production; that caveat is
accepted and mitigated for local/internal demonstration only. Production migration is to an ASGI
framework/server behind a TLS reverse proxy, keeping the same handler-level authorization and
pipeline calls.

## Consequences

Positive:

- No dependency installation.
- Full control over request limits/error bodies for the demo.
- The same code runs in the Docker image without pip.
- Easy to audit end-to-end.

Negative:

- No HTTP/2, OpenAPI, automatic request validation, graceful worker management, or battle-tested
  edge-case handling.
- Manual routing/parsing is a small attack surface.
- Thread-per-request and an in-process lock limit throughput.
- TLS termination must be provided externally.

Mitigations:

- Bounded body/ticket/message sizes, required Content-Length, `Connection: close` on errors, generic
  401s, no token logging, security headers.
- Health endpoint; explicit start-up configuration validation; signal handling.
- [Operations](../OPERATIONS.md) documents the ASGI migration and reverse proxy requirements.

## Alternatives considered

1. **FastAPI/Uvicorn** — better production choice, rejected for clean-checkout dependency constraint.
2. **Flask** — same dependency issue plus no async.
3. **AWS Lambda/API Gateway** — external infrastructure not needed.
4. **No API, CLI only** — fails the Keycloak-auth request and service usability.

## Verification

- `tests/test_api.py`: routing, auth, 401/403/413/415/400, body limits, ticket limits, schema.
- `tests/test_llm.py` and pipeline tests cover the processing path.
- Live smoke test with Keycloak: `GET /v1/me` 401 without token, 200 with token.
- Compose configuration syntax validated; image build not executed in this sandbox (recorded in the
  test report).
