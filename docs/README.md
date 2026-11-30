# Support AI — Documentation Hub

| Field | Value |
|---|---|
| Documentation version | 1.1.0 |
| Product version | 1.1.0 |
| Last verified | 2026-11-30 |
| Verification environment | macOS 26.7.1, Python 3.15.2, Keycloak 26.3.3 |
| Status | Complete for the challenge scope; production hardening and a live hosted-LLM run are explicitly out of scope |

This directory is the entry point for everyone who needs to understand, review, operate, or extend
the support-ticket service. It is written as **documentation-as-code**: every architectural claim
should point to code, a generated artifact, a test, or a standard.

## What this system is

A deterministic, offline-first support-ticket pipeline:

```text
LOAD_DATA -> INDEX_KB -> CLASSIFY_INTENT -> RETRIEVE_CONTEXT
          -> GENERATE_REPLY -> VALIDATE_OUTPUT -> WRITE_RESULTS
```

It classifies a ticket into one of six fixed intents, retrieves one to three local help-centre
articles, drafts a reply grounded in those articles, assigns confidence and safety flags, and
escalates unsafe or uncertain cases. A Keycloak-protected HTTP API exposes the same pipeline.

## Read this first

| Audience | Reading path |
|---|---|
| Reviewer / evaluator | [Requirements traceability](REQUIREMENTS_TRACEABILITY.md) → [Test report](TEST_REPORT.md) → [Architecture](ARCHITECTURE.md) |
| New developer | [Development guide](DEVELOPMENT.md) → [Architecture](ARCHITECTURE.md) → [ADRs](adr/README.md) |
| System designer / security reviewer | [Architecture](ARCHITECTURE.md) → [Security and authentication](SECURITY_AUTH.md) → [ADRs](adr/README.md) |
| Operator / on-call | [Operations runbook](OPERATIONS.md) → [Security and authentication](SECURITY_AUTH.md) → [Test report](TEST_REPORT.md) |
| Documentation maintainer | This page → [Documentation workflow](#documentation-workflow) |

## Document map

| Document | Answers | Owner |
|---|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Why this architecture? What are the boundaries, trade-offs, failure modes and alternatives? | Tech lead / system designer |
| [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) | Which requirement is met, where in code, by which test, and what is missing? | Tech lead |
| [TEST_REPORT.md](TEST_REPORT.md) | What was tested, what passed, what was not run, and how to reproduce it? | QA / author |
| [SECURITY_AUTH.md](SECURITY_AUTH.md) | How Keycloak authentication works, what threats are covered, and how to harden it? | Security reviewer |
| [DEVELOPMENT.md](DEVELOPMENT.md) | How do I run, extend, test and debug this code without breaking its contracts? | Author |
| [OPERATIONS.md](OPERATIONS.md) | How do I deploy, observe, and troubleshoot the API and Keycloak? | Operations |
| [ADR index](adr/README.md) | Why was each significant decision made, and what were the alternatives? | Decision owner |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | How do I propose a change and keep docs, tests and requirements in sync? | Contributors |
| [../CHANGELOG.md](../CHANGELOG.md) | What changed and when? | Release owner |

## Source of truth

When documents disagree, use this precedence:

1. **Executable behaviour and tests** — `python main.py`, `python validate.py`, `python -m unittest`.
2. **Generated artifacts** — `results.json`, `debug_report.json` (the actual output).
3. **Code contracts** — `support_ai/models.py`, `support_ai/pipeline.py`, `support_ai/validation.py`,
   `keycloak_auth/`, `service/api.py`.
4. **ADRs** — binding rationale for decisions unless superseded.
5. **Narrative docs** — explanations that must be corrected when they drift.

The reverse is also true: a change that alters behaviour without updating the traceability matrix,
test report and relevant ADR is incomplete.

## Documentation workflow

Documentation is part of the definition of done, not a release afterthought.

### Change triggers

| Change | Required documentation |
|---|---|
| New/changed intent, article, reply policy | Update `docs/REQUIREMENTS_TRACEABILITY.md`; add/extend tests; regenerate `results.json`/`debug_report.json`; update `docs/TEST_REPORT.md` evidence |
| New component, boundary or dependency | New/updated ADR in `docs/adr/`; update architecture diagrams; update `README.md` file map |
| API/auth change | Update `docs/SECURITY_AUTH.md`, `README.md` API section and OpenAPI-like examples; add auth tests |
| Validation rule change | Update traceability matrix and the validation test table in `docs/TEST_REPORT.md` |
| Deployment/config change | Update `docs/OPERATIONS.md`, `.env.example` and compose file |
| Documentation-only change | Run `python scripts/check_docs.py` and `python -m unittest discover -s tests` |

### Definition of done checklist

- [ ] Behaviour is covered by an automated test or a documented manual smoke test.
- [ ] Requirements traceability row status is still correct; new gaps are recorded, not hidden.
- [ ] If a decision changed, an ADR is added or the old one is marked `Superseded by ADR-XXXX`.
- [ ] `README.md`, this index and the relevant doc are updated (no dangling links).
- [ ] `python scripts/check_docs.py` passes.
- [ ] `python -m unittest discover -s tests` passes; results are copied to [TEST_REPORT.md](TEST_REPORT.md).
- [ ] `python validate.py` passes and committed artifacts match a fresh run.
- [ ] `CHANGELOG.md` has an entry for externally visible changes.

### Review checklist for docs

1. Does each non-obvious claim link to code or a standard?
2. Are developer concerns (interfaces, testability, determinism) and system concerns (security,
   availability, operations, cost) both represented?
3. Are rejected alternatives and their consequences explicit?
4. Are known limitations stated without marketing language?
5. Is the document's date/version updated after verification?

### Documentation tests

`scripts/check_docs.py` validates the docs set, ADR front matter/statuses, requirement IDs, internal
links and referenced paths. `tests/test_docs.py` runs the same checks in CI. A doc change that breaks
a link therefore fails the normal test command — see [TEST_REPORT.md](TEST_REPORT.md#documentation-checks).

## What follows from the documentation

These are the concrete engineering consequences of the standards and vendor docs this project
relies on. Full reasoning is in [ARCHITECTURE.md](ARCHITECTURE.md#8-standards-and-what-follows-from-them)
and [SECURITY_AUTH.md](SECURITY_AUTH.md#standards-to-controls).

| Source | Consequence in this repository |
|---|---|
| RFC 7519 (JWT) — `iss`, `aud`, `exp`, `nbf`, `iat` are security claims | Validate all of them; never decode-and-trust; use a fixed issuer/audience |
| RFC 7517 (JWK) — key sets can rotate and contain keys for different algorithms | Fetch JWKS by `kid`, filter to RSA/RS256/sig, cache, re-fetch once for an unknown `kid` |
| RFC 8017 / RFC 8725 — verify RSASSA-PKCS1-v1_5 correctly; use explicit algorithms | Only RS256; reject `none` and HMAC; verify the full encoded digest info; recommend a vetted crypto library in production |
| RFC 9700 / OAuth 2.0 Security BCP — audience restriction, PKCE for public clients, no implicit flow | Audience/`azp` checks; PKCE enabled on the realm client; direct grants are a local-dev-only exception |
| OpenID Connect Core — ID tokens are not access tokens | Reject tokens whose payload `typ` is not `Bearer` |
| Keycloak hostname v2 docs — frontend and backchannel can differ | Validate `iss` as the public URL while fetching JWKS over the internal service URL in compose |
| Keycloak securing-apps docs — roles appear under `realm_access`/`resource_access` | Extract and enforce the `support-agent` realm role, returning 403 when absent |
| Python `http.server` docs — not recommended for production without hardening | Dependency-free API is deliberate for this challenge; [Operations](OPERATIONS.md#production-migration) defines the reverse-proxy/ASGI migration |
| BM25/IR literature — term frequency saturation, IDF, document-length normalisation | Deterministic local retrieval with explicit k1/b, title weighting, and stable tie-breaking |
| OWASP API/REST security guidance — no token logging, bounded input, generic auth errors | Generic 401 bodies, no bearer tokens in logs, body/ticket/message size limits |
| RAG grounding guidance — answer only from retrieved context and cite it | Generation receives only retrieved snippets; replies cite `Sources: A1 (...)`; validator rejects foreign citations |

## Branch context

The `main` branch contains an earlier partial checkpoint under `ticket_service/`. This branch adds a
complete, independently tested implementation under `support_ai/`, `keycloak_auth/` and `service/`,
plus this documentation set. The old checkpoint is not imported by the new entry points; the
comparison and migration boundary are recorded in
[ARCHITECTURE.md](ARCHITECTURE.md#10-relationship-to-the-earlier-checkpoint).

## External references

- RFC 7519 — JSON Web Token: <https://www.rfc-editor.org/rfc/rfc7519>
- RFC 7517 — JSON Web Key: <https://www.rfc-editor.org/rfc/rfc7517>
- RFC 8017 — PKCS #1 v2.2 (RSASSA-PKCS1-v1_5): <https://www.rfc-editor.org/rfc/rfc8017>
- RFC 8725 — JWT Best Current Practices: <https://www.rfc-editor.org/rfc/rfc8725>
- RFC 9700 — OAuth 2.0 Security Best Current Practice: <https://www.rfc-editor.org/rfc/rfc9700>
- OpenID Connect Core 1.0: <https://openid.net/specs/openid-connect-core-1_0.html>
- Keycloak hostname v2: <https://www.keycloak.org/server/hostname>
- Keycloak securing applications: <https://www.keycloak.org/docs/latest/securing_apps/>
- Python `http.server` caveat: <https://docs.python.org/3/library/http.server.html>
- OWASP REST Security Cheat Sheet: <https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html>
