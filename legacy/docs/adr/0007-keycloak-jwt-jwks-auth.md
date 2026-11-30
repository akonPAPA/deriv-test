# ADR-0007: Keycloak JWT/JWKS authentication at the API edge

- Status: Accepted
- Date: 2026-11-30
- Deciders: Security reviewer, tech lead, system designer
- Requirements: Keycloak auth (user requirement); no secrets in the repo; role-gated API; bounded failure
- Related: [Security and authentication](../SECURITY_AUTH.md), [Operations](../OPERATIONS.md), [ADR-0008](0008-stdlib-http-api.md)

## Context

The user explicitly requires Keycloak for authentication. The API processes untrusted customer data
and must not be anonymous. The deployment should be demonstrable locally with Docker Compose, while
the core pipeline must remain runnable offline without Keycloak.

Design forces:

- Keycloak is an external identity provider (IdP); the API should verify, not issue, tokens.
- OAuth/OIDC docs require issuer/audience/expiry validation and signature verification.
- A public browser client must use PKCE, but the local demo CLI needs a simple token acquisition path.
- Containers need to reach Keycloak internally while tokens carry the public issuer.
- The repository must not require a client secret for local evaluation.

## Decision

Authenticate at the HTTP edge with a **Keycloak-issued RS256 Bearer access token**:

- Realm `support-tickets`, public OIDC client `ticket-service`, PKCE enabled, direct access grants
  enabled only for local CLI convenience.
- Realm role `support-agent`; the compose API requires it (403 if missing).
- Audience mapper adds `ticket-service` to the access token; the API validates `aud` and `azp`.
- The API validates:

  - JWT structure and header (`alg=RS256`, known `kid`, no `jku`/`x5u`/critical extensions);
  - RSASSA-PKCS1-v1_5 SHA-256 signature against the realm JWKS;
  - `iss` exactly equal to the configured public issuer;
  - `aud` contains the configured audience;
  - `azp` is an authorized client;
  - `exp`, `nbf`, `iat` with configurable leeway and finite numeric values;
  - payload `typ == Bearer`;
  - realm/resource roles include a required role when configured.

- JWKS is fetched over HTTP(S) from a configured URL, cached (300 s default), filtered to RSA/RS256/
  signing keys ≥ 2048 bits, and re-fetched once on an unknown `kid`.
- The public issuer and internal JWKS URL are separate in compose:
  issuer `http://localhost:8080/realms/support-tickets`,
  JWKS `http://keycloak:8080/realms/support-tickets/protocol/openid-connect/certs`.
- The API is stateless aside from the read-only KB index and JWKS cache; no tickets or tokens are
  stored.
- `AUTH_DISABLED=true` exists only for local development and is loudly logged.

## Consequences

Positive:

- Standard, centralized identity and role lifecycle.
- Short-lived tokens, no API secrets to rotate in the service.
- Keycloak remains the source of truth for users/roles.
- Offline CLI remains unauthenticated by design because it is a local operator action.

Negative:

- Availability depends on Keycloak/JWKS for API auth (fail-closed 503 when JWKS is unavailable).
- The dependency-free verifier is hand-rolled; production should use a vetted crypto library.
- Direct access grants and dev credentials are unsafe outside local development.
- The API does not support token introspection/revocation checks beyond short expiry; no DPoP/mTLS.

Mitigations:

- Strict algorithm/claim checks and static signed-fixture tests.
- Documented production path: confidential client/BFF, HTTPS, disable direct grants, real IdP, rate
  limiting, audit.
- `AUTH_DISABLED` is explicit and logged; compose never sets it.

## Alternatives considered

1. **PyJWT/`cryptography`** — preferred production choice, but violates clean-checkout/no-dependency
   goal. The pure-Python verifier is small, verification-only and tested; migration is documented.
2. **API keys** — simpler but no standard expiry/roles and not Keycloak.
3. **Session cookies** — browser-friendly but inappropriate for service-to-service API calls.
4. **Token introspection per request** — stronger revocation semantics but extra latency/availability
   dependency; not needed for short-lived tokens in this scope.
5. **Keycloak policy enforcer (adapter)** — heavy integration and coupling; the API only needs JWT
   verification and role checks.

## Verification

- `tests/test_auth.py`: valid, expired, not-yet-valid, wrong issuer, wrong audience, wrong client,
  missing role, ID token, tampered signature, `alg=none`, HS256, unknown kid, header `jku`, weak JWKS
  key, cache fetch behaviour, JWKS unavailable, clock leeway, env config.
- `tests/test_api.py`: 401/403, protected endpoints, role-gated processing, request limits.
- `tests/fixtures/`: test-only RSA public key and signed tokens (private key discarded).
- Live smoke test against Keycloak 26.3.3 (realm import, password grant, JWKS validation, API 200/401)
  is recorded in [TEST_REPORT.md](../TEST_REPORT.md#live-keycloak-smoke-test).
- Standards: RFC 7519, RFC 7517, RFC 8017, RFC 8725, RFC 9700, OIDC Core; see
  [Security and authentication](../SECURITY_AUTH.md#standards-to-controls).
