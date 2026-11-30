# Security and Authentication

| Field | Value |
|---|---|
| Version | 1.1.0 |
| Last verified | 2026-11-30 |
| Scope | Keycloak token validation, API authorization, secrets, threats, hardening |
| Related | [ADR-0007](adr/0007-keycloak-jwt-jwks-auth.md), [ADR-0008](adr/0008-stdlib-http-api.md), [Operations](OPERATIONS.md) |

## 1. Security model in one paragraph

The HTTP API is protected by Keycloak-issued **RS256 Bearer access tokens**. The API verifies the
signature against the realm JWKS, validates issuer/audience/authorized-party/time claims, requires
the `support-agent` realm role, and only then processes untrusted ticket data. Authentication failures
are generic and fail closed. The offline CLI is a trusted local operator action and intentionally
does not require a token. The API is stateless: it retains no tickets, replies or tokens; the only
persistent security-relevant inputs are the local KB and the Keycloak realm.

## 2. Components

| Component | Responsibility | Trust |
|---|---|---|
| Keycloak `support-tickets` realm | Authentication, token issuance, roles, JWKS | Trusted IdP |
| Public client `ticket-service` | Audience/`azp` for API tokens; PKCE for browsers | Configured by deployer |
| `keycloak_auth/` | JWKS cache, JWT parse, RS256 verify, claim/role checks | Security-critical code |
| `service/api.py` | Bearer extraction, request limits, routing, error mapping | Security boundary |
| `SupportPipeline` | Business processing | Trusted once auth passes; still treats ticket text as untrusted |
| Optional LLM | Text generation | **Untrusted output**, re-validated |

## 3. Token validation pipeline

`TokenValidator.validate_token()` performs, in order:

1. **Size/structure** — token is a string under 8192 bytes, exactly three non-empty parts.
2. **Decode** — base64url header/payload, JSON objects only.
3. **Header policy** — `alg` must be RS256; `typ` may be JWT/at+jwt; reject non-empty `crit`,
   `jku`, `x5u`; require `kid`.
4. **Key lookup** — fetch from the configured JWKS (not from token headers), filter to RSA/RS256/sig
   keys of at least 2048 bits, cache 5 minutes, retry once on unknown `kid`.
5. **Signature** — RSASSA-PKCS1-v1_5 with SHA-256; exact key-size signature; constant-time comparison
   of the full encoded digest.
6. **Claims**:
   - `iss` exactly matches configured issuer;
   - `exp` present, finite, now < exp + leeway;
   - `nbf`/`iat` if present, finite, within future leeway;
   - `aud` contains configured audience;
   - `azp` if present must be an authorized party;
   - payload `typ` if present must be `Bearer` (rejects ID tokens);
   - `sub` required; `preferred_username` optional;
   - roles from `realm_access.roles` and `resource_access.*.roles`;
   - at least one configured required role, else 403.
7. Return an immutable `Principal` with subject, username, sorted roles, client ID, expiry.

Errors are `AuthError` values with status 401/403/503; the API strips details for 401 and never logs
the token.

## 4. Keycloak setup

`deploy/realm-support-tickets.json` is an importable realm definition:

| Setting | Value | Rationale |
|---|---|---|
| Realm | `support-tickets` | Isolated demo realm |
| Client | `ticket-service`, public | No client secret in repo; suitable for PKCE |
| Standard flow | Enabled, PKCE `S256` | OAuth BCP for public clients |
| Direct access grants | Enabled | Local CLI token helper only; disable in production |
| Implicit flow | Disabled | Deprecated/unsafe |
| Audience mapper | Adds `ticket-service` | API audience validation |
| Realm roles | `support-agent`, `support-admin` | Least-authority API access |
| Demo user | `agent` / `agent-password` | Dev only, clearly labelled |
| Access token lifespan | 300 s | Short-lived bearer tokens |
| Brute force protection | Enabled | Basic password guessing resistance |

Live verification against Keycloak **26.3.3** produced an access token with:

```text
iss = http://localhost:8080/realms/support-tickets
aud = ticket-service
azp = ticket-service
typ = Bearer
preferred_username = agent
realm_access.roles = [support-agent]
```

The token validated successfully in `TokenValidator` and was accepted by the running API. Missing and
tampered tokens returned 401. See [TEST_REPORT.md](TEST_REPORT.md#live-keycloak-smoke-test).

## 5. Issuer vs JWKS URL

Keycloak's hostname v2 documentation separates the public frontend URL from backchannel access. The
compose stack deliberately uses two URLs:

```text
KEYCLOAK_ISSUER=http://localhost:8080/realms/support-tickets          # what tokens say
KEYCLOAK_JWKS_URI=http://keycloak:8080/realms/support-tickets/...certs # internal fetch
```

Why this is safe and correct:

- The issuer is a **claim comparison**, not a network call. It must be the URL clients used to obtain
  the token.
- JWKS fetch is a **network operation** from the API container; `keycloak` is the compose DNS name.
- Keycloak accepted the internal `Host: keycloak:8080` request for the JWKS endpoint in the smoke
  test, so the split works without redirects.
- In a production deployment, both URLs should normally be HTTPS on stable public hostnames.

## 6. Threat model and controls

| Threat | Vector | Control | Residual risk |
|---|---|---|---|
| Forged token | Fabricated signature/claims | RSA signature verification; fixed issuer/audience | Key compromise (IdP) |
| Algorithm confusion | `alg=none`, HS256 with public key as secret | Only RS256 accepted; alg checked before signature | None known |
| Key confusion / header injection | `jku`, `x5u`, embedded `jwk` | Ignore token key URLs; use configured JWKS only | SSRF avoided |
| ID token replay | ID token used as access token | Payload `typ` must be `Bearer` | None for Keycloak default |
| Token replay | Stolen bearer token | Short expiry (300 s), TLS in production, no logs | No sender constraining (no DPoP/mTLS) |
| Audience confusion | Token for another client/realm | `aud`, `azp`, issuer checks | Misconfiguration |
| Privilege escalation | Valid token without role | Required `support-agent` role; 403 | Role assignment in IdP |
| Unknown key rotation abuse | Random `kid` triggers JWKS fetch | Cache + single retry | Fetch amplification; add rate limit/negative cache |
| IdP outage | JWKS unavailable | Fail closed 503; no cached stale acceptance | API auth unavailable |
| Token leakage in logs | Logging Authorization header | Handler logs request line only; no header logging | Proxy logs must be configured |
| Oversized/malformed request | Memory exhaustion/parser abuse | 256 KiB body limit, ticket/message limits, Content-Length required | Slowloris mitigated only by handler timeout/reverse proxy |
| Prompt injection | Ticket text asks model to ignore rules | Detector forces template; LLM system prompt treats text as data | Novel injection; template path is safe |
| Unsafe advice | Trading/profit request | Intent plus independent detector; refusal validator | Novel phrasing may fall to escalation |
| PII leakage | Echoing ticket account details | No template echo; LLM instruction; claim detector | No dedicated PII redaction yet |
| Dev auth bypass | `AUTH_DISABLED` set in prod | Explicit env only; warning logged; compose does not set | Operator error; deployment policy required |

## 7. Cryptography notes

The verifier is implemented in `keycloak_auth/crypto.py`:

- RSA public operation `pow(s, e, n)` with `s < n`;
- signature length must equal modulus length;
- EMSA-PKCS1-v1_5 encoding with SHA-256 DigestInfo and FF padding;
- `hmac.compare_digest` for the encoded message comparison;
- only verification is implemented — the service never signs tokens.

This is **not** a replacement for a vetted crypto library. It was chosen to satisfy the
dependency-free constraint and is covered by static signed fixtures (valid, tampered, wrong
issuer/audience/client, expired, not-yet-valid, wrong role, ID token, alg none, HS256, unknown kid,
header `jku`, weak JWKS key). Production hardening should use `cryptography` or a maintained OIDC
client library.

## 8. API controls

- Bearer extraction requires exactly one `Bearer` token, no newlines, bounded size.
- Every `/v1/*` route authenticates before parsing ticket data.
- `/healthz` and `/` are public and contain no sensitive data.
- `Content-Type` must be JSON, `Content-Length` is required, body ≤ 256 KiB by default.
- 1–50 tickets per request; ticket IDs/messages/languages bounded; duplicate IDs rejected.
- Errors are JSON with generic messages for auth; `Connection: close` on errors.
- Response headers: `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`.
- The API never writes ticket data to disk and does not log request bodies.
- Pipeline processing is serialized by a lock in a single process; scale horizontally per instance.

## 9. Secrets and configuration

| Secret/config | Where | Handling |
|---|---|---|
| Keycloak admin | compose env (`admin`/`admin`) | Dev only; use bootstrap secret manager in production |
| Demo user password | realm JSON | Dev only; rotate/remove |
| Client secret | None | Public PKCE client; production should use BFF/confidential client |
| LLM API key | `LLM_API_KEY` env | Never logged; optional; process env only |
| JWKS/issuer URLs | env | Non-secret configuration, validated at startup |

`.env.example` contains dev placeholders only. `.env` is ignored. The test fixtures contain a
test-only public key and signed JWTs; the private key was discarded.

## Standards-to-controls

| Standard | Requirement | Control | Verified by |
|---|---|---|---|
| RFC 7519 | Validate issuer, audience, expiry/not-before | `_validate_claims` | `test_auth.py` |
| RFC 7517 | Resolve keys by `kid`; handle key sets | `JWKSCache`, `kid` lookup | cache/unknown-kid tests |
| RFC 8017 | Correct PKCS#1 v1.5 verification | `rsa_sha256_verify` | valid/tampered token tests |
| RFC 8725 | Explicit algorithm; no `none`; typed tokens | RS256 only, `typ` checks | alg-none/HS256/ID-token tests |
| RFC 9700 | Audience restriction, PKCE for public clients, no implicit | aud/azp checks; realm PKCE; implicit off | API/auth tests; realm review |
| OIDC Core | ID tokens are not access tokens | `typ` Bearer requirement | ID-token test |
| Keycloak hostname v2 | Stable frontend URL, possible backchannel difference | issuer/JWKS split | live smoke test |
| Keycloak roles | Realm/resource roles in claims | role extraction + required role | missing-role test |
| OWASP REST | No token logging, bounded input, generic errors | handler/hardening | API tests and code review |

## Production hardening

The following are **required** before processing real customer data:

1. TLS everywhere; Keycloak behind HTTPS; API behind a TLS reverse proxy/ingress.
2. Replace public direct-access grants with authorization code + PKCE for humans and confidential
   client credentials only for trusted services; ideally a backend-for-frontend.
3. Use a real user store, MFA, conditional access, and short session/token lifetimes.
4. Replace the hand-rolled verifier with a maintained library; keep the same claim/role contract.
5. Add gateway/API rate limiting, WAF, request timeouts and connection limits.
6. Add structured audit logging (without tokens/PII) and a retention policy.
7. Add a PII redaction layer before model calls/logs; minimize retention of debug artifacts.
8. Run Keycloak in production mode with a managed database, backups, and monitoring.
9. Rotate dev credentials, remove seeded users, and store admin secrets in a secret manager.
10. Add per-`kid` negative caching/refresh throttling to prevent JWKS fetch amplification.

## 12. Verification summary

Automated: 70+ tests including 16+ auth/security-focused cases and API integration; see
[TEST_REPORT.md](TEST_REPORT.md).

Manual/live: Keycloak 26.3.3 realm import, user token issuance with correct audience/role, live JWKS
verification, API 401 without token, API 200 with token. The Docker image build itself was not run in
the sandbox; see the limitations section of the test report.
