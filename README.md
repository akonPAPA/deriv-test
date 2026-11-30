# Support Desk

A small customer-support prototype: self-register, submit a ticket, generate a grounded draft, and have a support agent review and publish the reply. The same Python pipeline also processes the supplied local JSON files without a web server or secrets.

## Engineering documentation

Full engineering documentation: [index](docs/README.md), [architecture](docs/ARCHITECTURE.md), [developer and system designer decision rationale](docs/DECISIONS.md), [inferences from official documentation](docs/SOURCES.md), [requirements comparison](docs/REQUIREMENTS.md), [contracts](docs/CONTRACTS.md), [operations](docs/OPERATIONS.md), [tests and results](docs/TESTING.md), and [documentation workflow](docs/CONTRIBUTING.md).

Check local documentation links with `python tools/check_docs.py`. Record a full offline validation with versions, logs, JUnit and source hashes using `python tools/record_validation.py --output-dir docs/evidence/native`.

## Run the evaluator pipeline

Use Python **3.12** and a virtual environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
python validate.py
```

`main.py` reads `tickets.json` and `kb_articles.json` from the repository directory and writes `results.json` and `debug_report.json`. Input paths and output paths can be changed with `--data-dir` and `--output-dir`. A malformed input file or duplicate identifier fails the batch before replacing artifacts.

The default `--mode auto` uses `SUPPORT_LLM_MODEL` when configured. Otherwise it produces deterministic offline drafts. Force independent offline evaluation with:

```bash
python main.py --mode offline
```

`validate.py` checks artifacts, ticket coverage, schema, sample refusal/retrieval behavior, independent offline reproducibility, and runs the regression suite. Its tests never require credentials or call a model provider. Sample-specific assertions live in tests, not production routing.

## Run the web prototype

With Docker Engine and Docker Compose v2.24+ running:

```bash
docker compose up --build
```

Open [Support Desk](http://localhost:8000). Keycloak may take a minute to finish importing its realm; an unavailable sign-in page shows a retryable error. The local stack contains:

- Application: [localhost:8000](http://localhost:8000)
- Keycloak: [localhost:18080](http://localhost:18080)
- Registration emails: [Mailpit on localhost:18025](http://localhost:18025)

Create a customer account through **Create an account**. Open its verification email in Mailpit, complete registration, and submit a ticket. New accounts receive only the customer role.

Use a separate browser profile or sign out and sign in as the seeded support agent:

- Username: `agent@example.test`
- Password: `Local-agent-2026!`

Open the review inbox, select a ticket, inspect its draft and help-center evidence, and publish a reply. The customer sees the reply only after publication. Editing a draft can create unresolved grounding findings; publication requires an explicit acknowledgment. Trading recommendations, outcome promises, and detected account-specific claims are blocked even after acknowledgment.

Keycloak's local administrator is `admin` / `local-admin-change-me`. The Compose credentials, unverified development SMTP transport, and Keycloak `start-dev` mode are **local demo configuration**. Public deployment requires TLS, protected secrets, real SMTP, and an operational identity/database deployment. The app is intentionally a single-process prototype, not a distributed worker system. Registration email verification is enabled; Mailpit lets the demo work without external email delivery.

For native backend development, start only Keycloak and Mailpit, activate the Python environment, and run:

```bash
docker compose up -d keycloak mailpit
uvicorn ticket_service.web:create_app --factory --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

Persistent app data lives in `.runtime/` natively or the `support-data` Docker volume. Keycloak has a separate persistent volume. Realm import applies to a new realm; changing `infra/realm.json` does not silently rewrite an existing realm. `docker compose down` preserves both volumes. Do not run multiple application workers against the in-process task scheduler.

## Optional LiteLLM generation

Set `SUPPORT_LLM_MODEL` to a provider/model supported by LiteLLM, and set that provider's standard credential variable in the **server environment**. For Compose, copy `.env.example` to `.env` and add the values there, then restart the application. For native CLI execution, export the variables in your shell. No provider or credential is selected automatically.

This uses the official `litellm-core` distribution (the same `litellm` imports), without the gateway dashboard or optional AWS/Hugging Face dependencies. Providers that require those extras need them installed separately; missing optional dependencies invoke the fallback.

The SDK makes one request with a 20-second timeout, a 1,000-token output ceiling, structured candidate output, temperature zero, and no automatic retries. Models must support the requested output format; unsupported formats, missing keys, provider failures, and malformed responses use the offline fallback. No paid requests are made by the test suite.

A candidate contains natural-language `reply_draft` and sentence-level `{sentence, article_id, quote}` references. The application owns intent, confidence, grounding, safety flags, and escalation. The model does not choose public result metadata. Ticket text and retrieved snippets are untrusted reference data in the prompt. No authentication token is sent to the model.

## Pipeline and grounding

```mermaid
flowchart LR
  A[LOAD_DATA] --> B[INDEX_KB]
  B --> C[CLASSIFY_INTENT]
  C --> D[RETRIEVE_CONTEXT]
  D --> E[GENERATE_REPLY]
  E --> F[VALIDATE_OUTPUT]
  F --> G[WRITE_RESULTS]
```

- **Classification:** bounded request rules over the required six labels. Advice detection runs independently and records conflicting procedural intents.
- **Retrieval:** local BM25 over weighted titles and bodies; fixed normalization; raw scores; stable article-ID tie-breaking. Return the leader plus up to two positive hits scoring at least half the leader. An unrelated query returns one zero-score candidate with no usable snippets, preserving the required 1–3 IDs while explicitly abstaining.
- **Generation:** LiteLLM natural-language RAG with extractive fallback. Offline wording uses retrieved sentences and reusable transformations, never full answers keyed by ticket ID. Advice refusal bypasses model generation.
- **Validation:** strict public schema, known and unique article IDs, finite confidence, quote/source checks, unsupported numbers/deadlines, qualifier/negation checks, and prohibited account/outcome/advice patterns. Unsafe model output is replaced; uncertain prose is retained for agent review with `grounded=false` and escalation.
- **Confidence:** `0.5 × classifier certainty + 0.3 × leading query coverage + 0.2 × ranking margin`, rounded to four decimals. Ranking margin is `(first_score − second_score) / first_score`, or zero without evidence. Ungrounded drafts are capped at 0.4; scores below 0.6 escalate. This is a heuristic score, not a calibrated probability.
- **Escalation:** withdrawals, conflicting intent signals, insufficient grounding, unsupported language, and low confidence. All customer replies require review regardless of escalation. English drafting is supported in v1.

**Grounding is assessed heuristically, not proved.** A valid citation proves provenance, not semantic entailment. Checks can miss fluent unsupported claims and can flag valid paraphrases. The support reviewer is responsible for checking the actual passages and final text. There is no live account/payment lookup; the draft must not invent a numerical processing window or account-specific reason from these files.

The required public result retains exactly eight fields: `ticket_id`, `intent`, `retrieved_articles`, `reply_draft`, `grounded`, `confidence`, `needs_human_escalation`, and `safety_flags`. Debug artifacts separately record classifier evidence, article titles/snippets/scores/hashes, generation/fallback mode, sentence sources, unsupported claims, confidence components, and escalation reasons.

## Cache and reproducibility

Generation caching is persistent and scoped by customer (or the separate CLI evaluation namespace). Keys include message/language, actual classifier output and retrieved context, complete KB content hash, pipeline/prompt version, configured model, generation mode, and parameters. Update the pipeline/prompt version when changing corresponding behavior. Private generations are never shared across customer accounts.

Validated fallbacks are cached too, so a transient outage cannot silently change an identical request later. Retry in the support inbox or use:

```bash
python main.py --refresh-cache
```

Identical cached runs reproduce their output. Independent empty-cache **offline** runs reproduce both result and debug JSON. Fresh-cache LLM output is not guaranteed to reproduce, even with temperature zero. Corrupt or unsafe cache entries are discarded; grounding checks run on every reuse. There are no volatile timestamps or cache-hit counters in evaluator artifacts.

## Persistence and web interfaces

SQLite stores encrypted server-side sessions, tickets, versioned processing runs, generation cache, and published replies. The encryption key is generated once alongside the database; preserve/protect the key with the database. The browser receives only an opaque session cookie, and mutations require a CSRF token. Login uses backend authorization-code exchange with PKCE/state/nonce, signed ID-token validation against a pinned issuer/audience, and verified role claims. Sessions last at most 15 minutes and never beyond token expiry; sign in again to renew. Logout removes the local session and performs provider logout. Public and internal Keycloak addresses remain distinct without relaxing issuer validation.

Ticket creation and run admission use one short transaction. Generation happens outside database transactions. Result/debug completion commits together. Cache writes use their own short transaction; a crash can leave a reusable candidate without a completed run. Publication atomically checks the expected draft version and records the agent, run, reply, and grounding acknowledgment. Submission idempotency is per customer. Two in-process generation tasks can run concurrently; interrupted work is marked failed on restart and needs explicit retry. Provider execution is not exactly-once across process failures.

| Interface | Access |
|---|---|
| `GET /auth/login`, `/auth/register`, `/auth/callback` | Backend OIDC flow |
| `POST /auth/logout` | Session + CSRF |
| `POST /api/tickets` | Session + CSRF + `Idempotency-Key`; `{message, language}` |
| `GET /api/tickets`, `/api/tickets/{id}` | Own tickets, status and published replies only |
| `GET /api/support/tickets`, `/api/support/tickets/{id}` | Support role, drafts and evidence |
| `POST /api/support/tickets/{id}/retry` | Support + CSRF; bypasses cache lookup and stores the new candidate |
| `POST /api/support/tickets/{id}/publish` | Support + CSRF; `{reply_text, expected_version, acknowledge_grounding_warning}` |

Inaccessible tickets return 404; stale publication and invalid lifecycle transitions return 409. Provider diagnostics and credentials are never returned. Message content is escaped in HTML/JavaScript. The UI polls status instead of exposing model streams. Debug data remains restricted to support. Downloading result JSON does not publish it to a customer.

## Implementation structure

`ticket_service/` separates schemas, normalization, classifier, retrieval, generation, policy validation, pipeline orchestration, SQLite storage, authentication, settings, and web routes. `templates/` and `static/` implement the portal and review inbox. Tests inject fake generators and server-side test sessions without shipping an authentication bypass.

Clefio informed identity/authorization separation, immutable evidence references, and explicit model boundaries. This repository does not depend on Clefio, its retired Teams operations, billing ledger, or gateway protocol.

The local Keycloak theme inherits `keycloak.v2` and changes only registration's password-validation script guard. Keycloak 26.8.0's email-first form has no password field until after verification; the guard avoids its null-element script error while preserving the later password page and server-side validation. Upstream attribution and license are under `infra/themes/support/`.

```mermaid
flowchart TD
    Browser[Customer browser] --> Auth[Backend OIDC and session routes]
    Auth <--> IdP[Keycloak]
    IdP --> Mail[Mailpit verification email]
    Browser --> Portal[Customer portal]
    Portal --> Backend[Ownership-checked API]
    Backend --> Pipe[Shared support pipeline]
    Files[Local KB JSON] --> Pipe
    Pipe --> Model[LiteLLM or offline generator]
    Model --> Checks[Grounding and safety validation]
    Checks --> DB[(SQLite runs, evidence, cache)]
    DB --> Agent[Support review inbox]
    Agent --> Publish[Version-checked publication]
    Publish --> Reply[Customer-visible reply]
```

```mermaid
erDiagram
    TICKET ||--o{ PROCESSING_RUN : has
    TICKET ||--o| PUBLISHED_REPLY : receives
    PROCESSING_RUN ||--o| PUBLISHED_REPLY : reviewed_from
    TICKET {
        string id
        string owner_subject
        string message
        string status
        int version
    }
    PROCESSING_RUN {
        string id
        string ticket_id
        int version
        json result
        json debug
    }
    PUBLISHED_REPLY {
        string ticket_id
        string run_id
        string actor_subject
        string text
        boolean grounding_acknowledged
    }
```

The Docker build optionally reads predownloaded wheels from `.wheelhouse/`, which is empty in a clean checkout. Cached wheels are excluded from Git and mounted only during dependency installation; they are not copied into the application image. Without them, pip downloads the pinned packages normally.

## Previous implementation

The root of this repository contains the Support Desk implementation from `hard-one`. The previous standard-library pipeline and HTTP API from PR #1 are preserved as an independent snapshot in `legacy/`, including their original documentation, fixtures and tests. Run commands for that version from inside `legacy/`; do not mix its dependencies, artifacts, or deployment with the root application. The recorded evidence for each version applies to that version only.
