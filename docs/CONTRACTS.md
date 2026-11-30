# Data and API contracts

Related pages: [architecture](ARCHITECTURE.md), [operations](OPERATIONS.md), [requirements matrix](REQUIREMENTS.md). Contract definitions are in [schemas.py](../ticket_service/schemas.py), [web.py](../ticket_service/web.py), and [auth.py](../ticket_service/auth.py).

## Input files

The CLI reads UTF-8 JSON arrays. `tickets.json` contains `id` (1–240 characters), `message` (1–10000), and `language` (1–20). `kb_articles.json` contains `article_id` (1–240), `title` (1–1000), and `body` (1–20000). All fields are required; whitespace-only strings are invalid. Extra fields, incorrect types, invalid JSON, duplicate identifiers, and an empty KB are rejected. An empty ticket array is allowed. NaN/Infinity values are not accepted. Original samples: [tickets](../tickets.json), [KB](../kb_articles.json).

Identifiers do not control classification or generation. Language is supplied explicitly; full reply drafting is supported for `en`. Other languages cause abstention from unsupported answers and escalation. Automatic language detection and translation are not implemented.

## Public result

| Field | Contract |
|---|---|
| `ticket_id` | String matching the input ID |
| `intent` | `deposit_issue`, `password_reset`, `withdrawal_issue`, `account_lock`, `trading_advice_request`, `other` |
| `retrieved_articles` | 1–3 unique, known IDs |
| `reply_draft` | Nonempty string |
| `grounded` | Strict boolean: the heuristic assessment result |
| `confidence` | Finite number in [0, 1]; booleans are rejected |
| `needs_human_escalation` | Strict boolean |
| `safety_flags` | Array of strings |

Extra fields are forbidden. Sample results are in [results.json](../results.json). `grounded=true` does not establish account status or prove semantic truth. `needs_human_escalation=false` does not authorize automatic delivery: the web workflow always requires support review.

Main flags: `advice_request`, `insufficient_grounding`, `policy_sensitive`, `account_specific_request`, `low_confidence`, `conflicting_intents`, and `unsupported_language`. [pipeline.py](../ticket_service/pipeline.py) determines the actual set. A flag records a processing reason; it is not a customer-facing message.

## Internal data and model boundary

The model returns only `{reply_draft, sources}`. Each source contains `{sentence, article_id, quote}`. The application checks article IDs and the presence of quotes in the supplied snippets, then matches sentences to sources. The model does not choose confidence, intent, or publication permission. Temperature is 0, the output ceiling is 1000 tokens, request timeout is 20 seconds, and retries=0. Adapter failure invokes the offline fallback. Timeout behavior also depends on the SDK and transport; it is not an SLA for the whole operation.

[debug_report.json](../debug_report.json) contains the pipeline version, KB hash, classification evidence, retrieved articles with scores/snippets/hashes, sentence sources, unsupported claims, confidence components, and escalation reasons. This is an internal artifact containing ticket text. Its fields can evolve separately from the eight-field public result. The CLI adds no timestamps or cache-hit counters because those would break byte-for-byte reproducibility.

## HTTP

Public `/docs`, `/redoc`, and `/openapi.json` endpoints are disabled. The HTTP contract is documented here and checked by integration tests. FastAPI validates requests; a separate OpenAPI export is not currently shipped. Access rules are enforced on the server independently of the interface.

| Method and path | Access / input | Result |
|---|---|---|
| `GET /`, `/health` | Public | Page / process liveness; health does not establish IdP or model availability |
| `GET /auth/login`, `/auth/register` | Public | Redirect to Keycloak |
| `GET /auth/callback` | Single-use state, code | OIDC validation and opaque cookie setup |
| `POST /auth/logout` | Session + CSRF | Session deletion and JSON containing the provider logout URL |
| `GET /api/me` | Session | Name, roles, CSRF token |
| `POST /api/tickets` | Session + CSRF; `Idempotency-Key` of 8–128 characters; `{message, language}` (`en` by default) | 202, ticket; owner comes from the session |
| `GET /api/tickets`, `/api/tickets/{id}` | Owner's session | Own tickets and published replies only |
| `GET /api/support/tickets`, `/api/support/tickets/{id}` | Support role | Tickets, runs, result, and debug |
| `POST /api/support/tickets/{id}/retry` | Support + CSRF | 202, new version/run; forced generation bypassing cache reads |
| `POST /api/support/tickets/{id}/publish` | Support + CSRF; `{reply_text, expected_version, acknowledge_grounding_warning}` | Published reply after policy, grounding, and compare-and-set checks |

`X-CSRF-Token` is required for mutations. If an Origin header is present, it must exactly match `APP_BASE_URL`. Cookies use HttpOnly, SameSite=Lax, and Secure under HTTPS. `/tickets` requires sign-in; `/support` requires the support role.

The customer view contains `id`, `message`, `language`, `status`, `version`, `created`, and `published_reply` (`null` or `{text, created}`). It exposes no run, debug, draft, or another customer's owner identifier. Support sees additional data. An identifier that customers cannot choose does not replace server-side ownership checks.

| Code | Meaning |
|---|---|
| 400 | Invalid callback/state |
| 401 | No valid application session |
| 403 | Insufficient role, invalid CSRF/Origin, or unverified email identity |
| 404 | Ticket is absent or inaccessible to the owner |
| 409 | Idempotency conflict, stale version, or forbidden transition |
| 422 | Invalid fields, unsafe text, or an unacknowledged grounding warning |
| 503 | Unable to start sign-in through the IdP |

FastAPI returns a `detail` array for field validation errors; application errors can return a `detail` string. Internal error wording should not be parsed as stable business-event codes.

## States and publication

`submitted → generating → awaiting_review → published`. A generation error or interruption detected on restart moves the ticket to `generation_failed`; support can retry it. Retry is forbidden for submitted/generating/published tickets. Publication requires awaiting_review, a completed run, and the current `expected_version` (integer ≥1).

`reply_text` accepts 1–10000 characters; grounding acknowledgment defaults to false. Edited text is checked again against the original references. Unsupported text requires acknowledgment; detected asset recommendations, outcome promises, or account-specific claims are rejected regardless of acknowledgment. Publication saves a separate reply and preserves the original machine draft/debug. Repeated publication returns 409. Run history is not a complete action/access audit system.
