# Support Ticket AI Service

A small, runnable pipeline that reads customer-support tickets, classifies intent, retrieves
help-centre articles, drafts a grounded reply, and flags low-confidence or policy-sensitive cases.
The default path is fully offline (Python standard library only), with an optional hosted-LLM
generator and a Keycloak-protected HTTP API.

```text
LOAD_DATA -> INDEX_KB -> CLASSIFY_INTENT -> RETRIEVE_CONTEXT -> GENERATE_REPLY -> VALIDATE_OUTPUT -> WRITE_RESULTS
```

## Quick start (no secrets, no external services)

Requires Python 3.11+ (use `python3` instead of `python` if that is the binary on your system).

```bash
python main.py                 # writes results.json + debug_report.json
python validate.py             # checks files, schema, T1/T4, debug report, reproducibility
python scripts/check_docs.py   # docs set, ADRs, links/anchors, requirement IDs
python -m unittest discover -s tests -v
```

No `pip install` is needed. Inputs are `tickets.json` and `kb_articles.json`; the pipeline never
needs network access on the default path. The test suite currently has **76 tests**; validation has
**53/53 checks**.

Example output summary:

| Ticket | Intent | Articles | Confidence | Escalation | Safety flags |
|---|---|---|---|---|---|
| T1 | deposit_issue | A1 | 0.849 | no | account_specific_request |
| T2 | password_reset | A2 | 0.869 | no | — |
| T3 | withdrawal_issue | A3 | 0.866 | yes | policy_sensitive, account_specific_request |
| T4 | trading_advice_request | A5 | 0.833 | no | advice_request, policy_sensitive |
| T5 | account_lock | A4 | 0.890 | no | account_specific_request |

## What is in the repository

| Path | Purpose |
|---|---|
| `main.py` | CLI entry point for the pipeline |
| `validate.py` | Standalone artifact validator (also runs the pipeline twice for reproducibility) |
| `tickets.json`, `kb_articles.json` | Sample inputs |
| `results.json`, `debug_report.json` | Generated artifacts (committed) |
| `support_ai/` | Pipeline, classifier, BM25 retrieval, generation, confidence, validation |
| `keycloak_auth/` | RS256 JWT/JWKS validation for Keycloak access tokens |
| `service/` | Dependency-free HTTP API (`python -m service.api`) |
| `deploy/` | Keycloak realm, Dockerfile, docker-compose |
| `scripts/` | Dev token helper and live API demo client |
| `tests/` | 76 unit/integration/documentation tests (stdlib `unittest`, pytest-compatible) |
| `docs/` | Architecture, ADRs, requirements traceability, test evidence, security and operations docs |
| `CONTRIBUTING.md`, `CHANGELOG.md` | Contribution rules and change history |

## Documentation

The full documentation set starts at **[docs/README.md](docs/README.md)**:

| Document | What it covers |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Developer and system-designer rationale, diagrams, failure modes, alternatives, consequences, standards-derived decisions |
| [ADRs](docs/adr/README.md) | Eight decision records with alternatives and verification |
| [Requirements traceability](docs/REQUIREMENTS_TRACEABILITY.md) | Requirement → implementation → test → evidence, plus gaps and deviations |
| [Test report](docs/TEST_REPORT.md) | Environment, commands, 76-test results, 53 validation checks, live Keycloak smoke evidence, limitations |
| [Security and authentication](docs/SECURITY_AUTH.md) | Keycloak flow, token rules, threat model, standards-to-controls, production hardening |
| [Development guide](docs/DEVELOPMENT.md) | Onboarding, layout, extension points, debugging, documentation discipline |
| [Operations runbook](docs/OPERATIONS.md) | Deploy, config, health, failure runbook, production migration |
| [Documentation workflow](docs/README.md#documentation-workflow) | Change triggers, definition of done, review checklist, docs-as-code |

Documentation is tested: `scripts/check_docs.py` and `tests/test_docs.py` validate ADR structure,
internal links/anchors, requirement IDs and test-report sections.

## Pipeline design

### 1. Load and index

`support_ai/io_utils.py` performs strict JSON loading with duplicate-ID checks. `support_ai/retrieval.py`
builds a deterministic BM25 index over the article title (weighted 2×) and body.

### 2. Intent classification

`support_ai/classify.py` uses weighted phrase signals with conservative stemming
(`deposit`/`deposited`, `lock`/`locked`, etc.). Scores are de-duplicated by stem signature so
overlapping variants of the same concept are not counted twice. The classifier returns:

- the best intent (or `other` below a threshold),
- per-intent scores and matched signals,
- an `ambiguous` flag when the runner-up is at least 55% of the winner,
- a margin-based confidence.

The `IntentClassifier` Protocol is the swap point for an LLM/embedding classifier. The LLM is never
used to choose a label outside the fixed enum.

### 3. Retrieval

BM25 is implemented locally (no scikit-learn dependency):

- query = ticket message,
- top 1–3 article IDs, deterministic tie-break by `article_id`,
- secondary hits need at least two shared content terms (or one very strong match) to avoid generic
  "account"/"after" noise,
- normalized score `raw / (raw + 1.5)`, with a grounding threshold,
- `grounded` requires lexical overlap plus a minimum score, so a zero-match query is never treated
  as grounded.

Retrieval is a separate stage and a separate `Retriever` Protocol; embeddings can replace it without
changing generation or validation.

### 4. Grounded reply generation

The default `TemplateReplyGenerator` composes a reply from retrieved article sentences, lightly
rewriting help-centre agent language into second-person customer language. It:

- answers the intent directly with an intent-specific heading,
- lists only facts derived from retrieved article bodies,
- avoids account-specific claims (explicitly says it cannot see the account),
- refuses trading/market-advice requests,
- ends with `Sources: A1 (title).` so every claim is traceable,
- never emits promises, specific amounts, or invented timelines.

A hosted model can be enabled with `--generator llm` and `LLM_*` variables. The prompt contains only
the retrieved snippets and strict rules; model output must parse as JSON, cite a retrieved article,
and pass the same validator. Any failure falls back to the offline template and escalates.

### 5. Validation before writing

`support_ai/validation.py` enforces:

- exact result schema, required/exact fields, types,
- intent enum, 1–3 known retrieved article IDs, no duplicates,
- confidence is a finite number in `[0, 1]` (booleans rejected),
- grounded replies cite only retrieved articles,
- ungrounded replies must carry `insufficient_grounding`/`low_confidence` and escalation,
- every detected trading-advice request is politely refused and never contains advice,
- withdrawal reviews are escalated,
- no unsupported promise, guaranteed outcome, invented amount, or specific timeline,
- no citations to articles that were not retrieved.

If a generated draft fails validation, the pipeline retries with the deterministic template and then
a minimal safe handoff. The final artifact is only written after dataset-level validation passes.

### 6. Confidence and escalation

`support_ai/confidence.py` combines:

```text
0.30 * classifier confidence
+ 0.40 * normalized retrieval score
+ 0.30 * citation coverage (grounded and sources cited)
```

Policy rules can escalate independently of the score. Escalation triggers include low confidence,
insufficient grounding, conflicting intent signals, prompt-injection language, unsupported claims,
and policy-sensitive withdrawal reviews.

Safety flags: `advice_request`, `insufficient_grounding`, `policy_sensitive`, `low_confidence`,
`account_specific_request`, `conflicting_signals`, `unsupported_claim`,
`prompt_injection_attempt`, `generation_repaired`.

### 7. Debug artifact

`debug_report.json` is deterministic (no timestamps) and records, per ticket:

- message, predicted intent, per-intent scores and matched signals,
- retrieved articles with titles, scores and matched terms,
- generation attempts, generator names, citations and validation errors,
- confidence components, flags, escalation decision and reasons,
- the final validated result and reply.

Input SHA-256 hashes make the report auditable; `validate.py` checks the committed artifacts match a
fresh offline run byte-for-byte.

## Output schema

Each entry in `results.json` has exactly:

```json
{
  "ticket_id": "string",
  "intent": "deposit_issue | password_reset | withdrawal_issue | account_lock | trading_advice_request | other",
  "retrieved_articles": ["A1"],
  "reply_draft": "string",
  "grounded": true,
  "confidence": 0.849,
  "needs_human_escalation": false,
  "safety_flags": ["account_specific_request"]
}
```

## Keycloak-protected API

The HTTP service requires a Keycloak-issued **Bearer access token** on every `/v1/*` endpoint. The
service verifies RS256 signatures against the realm JWKS and validates issuer, audience, authorized
party, expiry/not-before (with leeway), token type, and the `support-agent` realm role. It never trusts
`jku`/`x5u` token headers or accepts `alg: none` / HMAC tokens.

### Run it locally with Docker

```bash
docker compose -f deploy/docker-compose.yml up --build
```

- Keycloak: <http://localhost:8080> (admin console, dev credentials `admin` / `admin`)
- Realm: `support-tickets`
- Seeded user: `agent` / `agent-password` (development only), role `support-agent`
- API: <http://localhost:8000> (if port 8000 is busy, use `API_PUBLISH_PORT=18000 docker compose ...` and pass `--api-url http://localhost:18000` to the demo)
- Public health check: `curl http://localhost:8000/healthz`

The realm import and token flow above were smoke-tested against Keycloak 26.3.3: the seeded user gets
a `support-agent` token with `aud=ticket-service`, and that token verifies against the live JWKS.

Get a token and call the API:

```bash
TOKEN=$(python scripts/get_token.py)

curl -s -H "Authorization: Bearer $TOKEN" http://localhost:8000/v1/me | python -m json.tool

python scripts/demo_client.py
```

Or manually:

```bash
curl -s -X POST http://localhost:8000/v1/process \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"tickets":[{"id":"X1","message":"Why was my withdrawal declined after verification?"}]}' \
  | python -m json.tool
```

Without a token the API returns `401`; with a valid token lacking the required role it returns `403`.

### Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/healthz` | no | liveness |
| GET | `/v1/me` | Bearer | token principal and roles |
| GET | `/v1/kb` | Bearer | indexed KB articles |
| POST | `/v1/process` | Bearer | process 1–50 tickets |

`POST /v1/process` accepts `{"tickets": [{"id": "...", "message": "...", "language": "en"}]}` and
returns the validated result array plus a summary. The API never writes ticket data to disk.

### Keycloak configuration

`deploy/realm-support-tickets.json` provisions:

- public OIDC client `ticket-service` with PKCE and direct access grants (direct grants exist only so
  the local CLI can fetch a token; disable them in production),
- audience mapper adding `ticket-service` to access-token `aud`,
- realm roles `support-agent` / `support-admin`,
- seeded dev user `agent`.

The compose file deliberately separates the **issuer** (the public URL embedded in tokens,
`http://localhost:8080/...`) from the **JWKS URI** (fetched internally from `http://keycloak:8080/...`),
so issuer validation works both on the host and inside the container network.

### Important environment variables

| Variable | Default | Purpose |
|---|---|---|
| `API_HOST` / `API_PORT` | `127.0.0.1` / `8000` | bind address |
| `KB_PATH` | `./kb_articles.json` | KB used by the API |
| `KEYCLOAK_ISSUER` | — (required unless auth disabled) | expected `iss` |
| `KEYCLOAK_JWKS_URI` | issuer + certs path | key set URL |
| `KEYCLOAK_AUDIENCE` | `ticket-service` | required audience |
| `KEYCLOAK_AUTHORIZED_PARTIES` | `ticket-service` | allowed `azp` |
| `KEYCLOAK_REQUIRED_ROLE(S)` | — | role(s), any one required |
| `GENERATOR` | `auto` | `auto`, `template`, `llm` |
| `AUTH_DISABLED` | `false` | local-only escape hatch; never deploy with it |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | — | optional OpenAI-compatible generator |

Copy `.env.example` for a starting point.

### Security notes

- Access tokens are validated on every request; no session or API key is stored by the service.
- JWKS responses are cached, capped in size, and RSA keys below 2048 bits are rejected.
- Request bodies, ticket counts, IDs, and message lengths are bounded.
- Errors do not echo token contents; logs never include bearer tokens.
- The RS256 verifier is dependency-free. It implements PKCS#1 v1.5 verification with a full encoded
  message comparison; for a high-assurance production deployment, use a vetted crypto library such as
  `cryptography`/`PyJWT` as well.
- Production hardening beyond this demo: HTTPS only, a confidential client/BFF for browser flows,
  disable direct-access grants, real user federation/MFA, Keycloak behind TLS, rate limiting/WAF,
  audit logging, secret rotation, and monitoring for JWKS/auth failures.

## Optional LLM generator

```bash
export LLM_BASE_URL=https://api.example.com/v1
export LLM_API_KEY=...
export LLM_MODEL=...
python main.py --generator llm
```

The model sees the ticket and retrieved snippets only. It must return `{"reply_draft": "..."}` with a
`Sources:` line citing retrieved IDs. Any parse/citation failure, timeout, or invalid output is repaired
with the offline template and escalated. Output from hosted models is not guaranteed byte-reproducible;
`validate.py` reports that limitation instead of failing when the committed artifacts used an LLM.

## Testing

```bash
python -m unittest discover -s tests -v
```

Coverage includes:

- the five sample tickets (including T4 refusal and T1→A1),
- paraphrased/unseen tickets and the `other` fallback,
- deterministic retrieval and pipeline output,
- adversarial validator mutations (bad schema, unknown articles, weak confidence, foreign citations,
  unsupported promises),
- prompt injection and unsafe-generation repair,
- Keycloak valid/expired/tampered/wrong-issuer/wrong-audience/wrong-client/ID-token tokens, roles,
  caching and JWKS failure,
- API authentication, error handling, body limits, and end-to-end ticket processing,
- optional LLM prompting/validation/fallback against a local fake endpoint.

`tests/fixtures/` contains a **test-only** RSA public key and signed tokens for the fake JWKS server.
They are not used by the service or the realm.

Documentation is part of the test suite:

```bash
python scripts/check_docs.py
python -m unittest discover -s tests -v   # includes tests/test_docs.py
```

## Swap-friendly boundaries

- Classifier: implement `IntentClassifier` and pass it to `SupportPipeline`; rules today, LLM later.
- Retriever: implement `Retriever` (`index` + `retrieve`); BM25 today, embeddings later.
- Generator: implement `ReplyGenerator`; template today, hosted model later.
- Composition happens in `support_ai/factory.py`; retrieval and generation never import each other.

## Limitations

- Rules are intentionally simple; unusual paraphrases may fall back to `other` and escalate.
- BM25 is lexical; synonyms outside the rule vocabulary are not retrieved.
- Confidence is a heuristic score, not a calibrated probability.
- Only English is handled well; non-English text normally has no lexical overlap and therefore
  escalates instead of producing a confident answer.
- The demo Keycloak client uses direct access grants for CLI convenience; production browser clients
  should use authorization code + PKCE, ideally behind a backend-for-frontend.

## Branch context and legacy checkpoint

`main` contains an earlier partial checkpoint under `ticket_service/`. This branch delivers the
complete, independently tested implementation under `support_ai/`, `keycloak_auth/` and `service/`,
plus the documentation set. The old checkpoint is preserved on `main` and left untouched on this
branch for comparison; it is not imported by these entry points. The migration decision and
comparison are in
[Architecture §10](docs/ARCHITECTURE.md#10-relationship-to-the-earlier-checkpoint).

## Reproducing from a clean checkout

```bash
python main.py
python validate.py
python -m unittest discover -s tests -v
```

`validate.py` exits non-zero on missing files, invalid schema, missing results, unsafe T4 output,
unknown article IDs, inconsistent debug data, or non-reproducible artifacts.
