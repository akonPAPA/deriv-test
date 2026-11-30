# Architecture and mechanisms

## Context and boundaries

The prototype prepares support replies. It has no access to balances, bank transactions, the actual reason for a withdrawal decline, or market data. Its only source of domain knowledge is the local `kb_articles.json`. A customer's message is input data; it cannot authorize infrastructure actions or establish verified account status.

Two entry points share one core: the CLI reads files, while the web application adds identity, ticket ownership, persistence, and review. Keycloak manages identity for the portal itself; a ticket about an account lock does not trigger an unlock in Keycloak. Rules and the offline generator let an evaluator run the pipeline without external services.

```mermaid
flowchart TD
    C[Customer browser] --> A[FastAPI: session and ownership]
    A <--> K[Keycloak: OIDC]
    K --> M[Mailpit: verification email]
    CLI[CLI: local JSON files] --> P[Shared Python pipeline]
    A --> P
    KB[Local help center] --> R[BM25 index]
    P --> R
    R --> G[Generator port]
    G --> L[LiteLLM Core SDK]
    G --> O[Offline drafting]
    L --> V[Schema and heuristic safety checks]
    O --> V
    V --> DB[(SQLite candidate cache and runs)]
    DB --> S[Support review]
    S --> PUB[Version-checked publication]
    PUB --> C
```

## Developer view: module responsibilities

| Boundary | Implementation | Reason for separation |
|---|---|---|
| Input / export | [main.py](../main.py), `load_data` in [pipeline](../ticket_service/pipeline.py) | The CLI has no dependency on HTTP, cookies, or an IdP |
| Domain contract | [schemas](../ticket_service/schemas.py) | Strict types, bounded intents, and a public result separate from its trace |
| Intent | [classifier](../ticket_service/classifier.py) | Deterministic routing without another model call |
| Retrieval | [retrieval](../ticket_service/retrieval.py), [text](../ticket_service/text.py) | Retrieval can be replaced independently of generation |
| Prompt / generation | [generation](../ticket_service/generation.py) | One SDK adapter and one offline adapter share a candidate format |
| Safety / grounding | [policy](../ticket_service/policy.py) | Checks do not depend on the model's self-assessment |
| Orchestration / cache key | [pipeline](../ticket_service/pipeline.py) | Shared confidence, escalation, and public-result assembly for CLI and HTTP |
| Persistence | [cache](../ticket_service/cache.py) | Short SQL transactions and separate operational records |
| Identity | [auth](../ticket_service/auth.py) | Verified identity is passed to the HTTP layer; tokens are never passed to the model |
| HTTP / review | [web](../ticket_service/web.py) | Ownership, the support role, and publication are separate from AI drafting |

## Data flow

`LOAD_DATA → INDEX_KB → CLASSIFY_INTENT → RETRIEVE_CONTEXT → GENERATE_REPLY → VALIDATE_OUTPUT → WRITE_RESULTS`.

- LOAD_DATA validates arrays, required values, and unique IDs. An empty KB is a configuration error.
- The index uses titles, weighted through repetition, and bodies; BM25 parameters are k1=1.2 and b=0.75. The query is the ticket text. Article IDs break score ties. Retrieval returns the leader and up to two positive candidates scoring at least half the leader.
- Zero relevance returns one known ID with empty snippets. This accommodates the required 1–3 IDs: the ID is a candidate, not evidence of relevance. The reply abstains, with grounded=false and escalation.
- Advice detection runs independently of the dominant procedural topic. A detected trading-advice request receives a deterministic refusal before any LLM call.
- For an eligible English request with evidence, the model receives the ticket, intent, and retrieved snippets. It returns text and sentence-level quotes; the application determines the final flags and confidence.
- Unsafe output, SDK exceptions, unsupported formats, or missing configuration use the offline path. An uncertain paraphrase can remain in the draft with grounded=false and escalation.
- Confidence = 0.5 classifier + 0.3 query coverage + 0.2 score margin. Unsupported replies are capped at 0.4; scores below 0.6 trigger escalation. This is a chosen heuristic, not a statistically calibrated probability.

## Transactions and state

```mermaid
sequenceDiagram
    participant C as Browser
    participant W as Web API
    participant D as SQLite
    participant P as Pipeline
    participant L as Model or fallback
    C->>W: Submit + cookie + CSRF + idempotency key
    W->>D: TX1 ticket + queued run
    D-->>W: Commit
    W-->>C: 202 and ticket ID
    W->>P: In-process task, concurrency <= 2
    P->>D: Candidate cache lookup
    P->>L: Generate outside DB transaction
    L-->>P: Candidate
    P->>P: Candidate schema and safety checks
    P->>D: Separate cache transaction
    P->>P: Grounding, confidence and public validation
    P-->>W: Result + debug
    W->>D: TX2 result + debug + awaiting_review
    C->>W: Support publishes expected_version
    W->>W: Recheck safety and grounding warnings
    W->>D: TX3 compare-and-set + published reply
```

Ticket: `submitted → generating → awaiting_review → published`. Interrupted or failed generation becomes `generation_failed`; an explicit support retry increments the version and creates a new run. Published tickets cannot be regenerated. Previous runs and the original AI result are stored separately from the human-edited reply.

Idempotency uses a unique owner/key pair plus request_hash. Repeating the same payload returns the existing ticket; a different payload with the same key returns 409. This does not guarantee exactly-once provider execution. Cache writes and run completion use different transactions. A crash can leave a cached candidate without a completed run. On startup, interrupted runs are marked failed; paid requests are not automatically repeated.

The CLI first stages both export documents in temporary files, then replaces the destinations one at a time. Each file replacement is atomic; the pair of JSON files has no shared transaction.

## Persistence and trust boundaries

```mermaid
erDiagram
    TICKETS ||--o{ RUNS : processes
    TICKETS ||--o| REPLIES : publishes
    RUNS ||--o| REPLIES : logical_reference
    TICKETS {
        string id PK
        string owner
        string message
        string language
        string status
        int version
        string idempotency
        string request_hash
    }
    RUNS {
        string id PK
        string ticket_id FK
        int version
        string status
        json result
        json debug
    }
    REPLIES {
        string ticket_id PK
        string run_id
        string actor
        string text
        int acknowledged
    }
    SESSIONS {
        string id_hash PK
        string encrypted_value
        float expires
    }
    GENERATION_CACHE {
        string key_hash PK
        json candidate
    }
```

The replies.run_id relationship is logical: SQL defines no FK to runs, although the API uses an existing run. Exact DDL and constraints are in [cache.py](../ticket_service/cache.py). Server-side session values are encrypted; tickets, cache entries, and replies are not. The Fernet key is stored beside the database, so this does not protect against compromise of the entire volume.

Customers cannot choose owners or roles; forms cannot grant support access. The backend checks OIDC state, PKCE, nonce, the RS256 signature, issuer/audience, expiration, boolean email_verified, and the shape of role claims. The cookie contains an opaque ID; mutating API calls require CSRF. Roles remain in the local session until token expiry or the 15-minute limit; API reads do not introspect the IdP each time. A role revoked at the IdP can therefore remain effective until the session ends.

## System designer view: quality attributes and limits

| Attribute | Mechanism | Limit of the guarantee |
|---|---|---|
| Reproducibility | Stable retrieval, cache keys containing actual context, offline mode | Identical LLM replies from independent empty caches are not guaranteed |
| Drafting availability | Offline fallback | Sign-in still depends on Keycloak availability |
| Data isolation | Ownership checks and customer-prefixed cache namespaces | No organizational multitenancy model |
| Review integrity | Atomic publication + expected_version | Human edits are not independently verified as true |
| Recovery | Durable run status + explicit retry | No durable queue, automatic failover, or exactly-once execution |
| Cost control | One SDK attempt, output ceiling, concurrency 2 | No complete cost budget, rate limiting, or strict end-to-end SLA |
| Grounding | Exact quotes plus lexical, qualifier, and numeric heuristics | No semantic entailment proof or measured guardrail recall |

The SDK request timeout does not impose an absolute deadline on the entire operation. There are no load tests, pagination, queue-size limit, distributed worker leases, automatic migrations beyond schema v1, or comprehensive security audit. Moving to multiple processes requires redesigning scheduling and storage before increasing `--workers`.
