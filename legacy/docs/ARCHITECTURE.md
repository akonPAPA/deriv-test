# Architecture

| Field | Value |
|---|---|
| Status | Accepted for challenge delivery |
| Version | 1.1.0 |
| Last verified | 2026-11-30 |
| Related | [ADRs](adr/README.md), [Security](SECURITY_AUTH.md), [Traceability](REQUIREMENTS_TRACEABILITY.md), [Test report](TEST_REPORT.md) |

## 1. Problem and quality attributes

The service must turn an untrusted customer message into a structured, safe support draft using only
local knowledge. It must be runnable in a clean checkout, deterministic, testable, and bounded in
scope. An additional product requirement (outside the original brief) is that the HTTP service must
authenticate callers through Keycloak.

The design deliberately prioritises, in order:

1. **Safety and policy compliance** — never give trading advice, never promise a payment outcome,
   never invent account facts.
2. **Traceability** — every assertion in a draft is grounded in retrieved text and cited.
3. **Determinism and reproducibility** — the same local inputs produce byte-identical artifacts.
4. **Operability and reviewability** — a non-engineer can inspect why a ticket was answered or
   escalated.
5. **Developer simplicity** — no runtime dependencies, explicit stages, swappable boundaries.
6. **Latency and scale** — intentionally secondary: a small local KB and low request volume.

This ordering explains most decisions. For example, a more accurate free-form LLM would improve
fluency but violate priorities 1–3 unless constrained and validated, so the default generator is
extractive and deterministic.

## 2. System context

```mermaid
flowchart LR
    Agent[Support agent / reviewer] -->|CLI: python main.py| CLI[Offline CLI pipeline]
    Agent -->|OIDC password/PKCE flow| KC[Keycloak realm support-tickets]
    Client[Internal client / demo] -->|Bearer access token| API[Support API]
    API -->|JWKS + issuer/role checks| KC
    CLI --> FS[(tickets.json / kb_articles.json)]
    API --> KB[(kb_articles.json, indexed at startup)]
    CLI --> Artifacts[(results.json / debug_report.json)]
    API --> KB
    Generator[Optional OpenAI-compatible LLM] -. only when explicitly configured .-> API
    API -.-> Generator
```

The customer is not a direct actor. Support staff and internal systems submit tickets; the generated
draft is reviewed before a customer sees it unless an external workflow chooses to automate delivery.
That assumption matters for safety: the system is a **drafting assistant**, not an autonomous
customer-facing agent.

### Trust boundaries

| Boundary | Data crossing | Trust |
|---|---|---|
| Customer → support system | Ticket message, language, optional ID | **Untrusted input**; may contain prompt injection, PII, conflicting intents |
| Repository → process | `tickets.json`, `kb_articles.json` | Trusted configuration/data, validated structurally at load |
| Process → optional LLM | Ticket + retrieved snippets | External processor; output treated as untrusted and re-validated |
| Caller → API | Bearer token, JSON body | Token untrusted until signature/claims checked; body untrusted |
| API → Keycloak | JWKS HTTP GET | Trusted issuer, but key material parsed and filtered; failures fail closed |
| Process → filesystem | Artifacts, debug report | Local operator-owned storage; API path writes nothing |
| Reviewer → artifacts | Results/debug | Read-only evidence, no secrets beyond test fixtures |

## 3. Containers and deployment modes

```mermaid
flowchart TB
    subgraph CLI["Offline CLI (no secrets)"]
        Main[main.py] --> Pipeline[SupportPipeline]
        Pipeline --> Classifier[RuleBasedIntentClassifier]
        Pipeline --> Retriever[BM25Retriever]
        Pipeline --> Generator[TemplateReplyGenerator]
        Pipeline --> Validator[validation.py]
    end

    subgraph API["HTTP API (Keycloak)"]
        Server[service/api.py<br/>ThreadingHTTPServer] --> Auth[Keycloak TokenValidator]
        Server --> Pipeline
        Auth --> JWKS[JWKSCache]
        JWKS --> Keycloak[(Keycloak JWKS)]
    end

    subgraph Optional["Optional generator"]
        LLM[LLMReplyGenerator] --> Endpoint[(OpenAI-compatible endpoint)]
    end

    Pipeline -. composition root selects .-> LLM
```

Three run modes share the same domain core:

1. **Offline CLI** (`python main.py`) — canonical evaluation mode; no network, writes artifacts.
2. **Protected API** (`python -m service.api`) — stateless ticket processing behind Keycloak; never
   writes customer data to disk.
3. **Test harness** — in-process pipeline and API, plus a fake JWKS endpoint and fake LLM endpoint.

Deployment is deliberately small: two containers (Keycloak and API) plus a bind-mounted realm import.
No database, queue, cache cluster, or external retrieval service is required.

## 4. Pipeline and data contracts

| Stage | Input | Output | Failure behaviour | Code |
|---|---|---|---|---|
| `LOAD_DATA` | JSON files | `Ticket`, `Article` objects, SHA-256 metadata | Fail fast with `InputDataError` | `support_ai/io_utils.py`, `pipeline.load_data` |
| `INDEX_KB` | Articles | In-memory BM25 index | Empty KB rejected at load | `support_ai/retrieval.py` |
| `CLASSIFY_INTENT` | Ticket text | `Classification` (intent, confidence, scores, signals, ambiguity) | Falls back to `other`, which escalates | `support_ai/classify.py` |
| `RETRIEVE_CONTEXT` | Ticket text + index | 1–3 `RetrievalHit`s, normalized score, grounded flag | No lexical overlap → grounded false | `support_ai/retrieval.py` |
| `GENERATE_REPLY` | Ticket, intent, retrieval | `Generation` (draft, used IDs, generator name) | LLM/template error → deterministic fallback | `support_ai/generation.py`, `support_ai/llm.py` |
| `VALIDATE_OUTPUT` | Draft + assessment + sources | Valid result or repair/fallback | Hard failure aborts before write | `support_ai/validation.py`, `pipeline._process_ticket` |
| `WRITE_RESULTS` | Validated results + debug | Atomic JSON files | Error surfaces to caller; no partial results contract | `support_ai/io_utils.py` |

`SupportPipeline` exposes a named method for every stage and records executed stages in the debug
artifact. The API path reuses `INDEX_KB` once at startup, then runs the remaining stages per request.

### Result contract

The public result has exactly eight fields (extra fields are rejected):

```json
{
  "ticket_id": "T1",
  "intent": "deposit_issue",
  "retrieved_articles": ["A1"],
  "reply_draft": "…",
  "grounded": true,
  "confidence": 0.849,
  "needs_human_escalation": false,
  "safety_flags": ["account_specific_request"]
}
```

### Request sequence (API)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as API handler
    participant V as TokenValidator
    participant K as Keycloak JWKS
    participant P as SupportPipeline
    C->>A: POST /v1/process (Bearer)
    A->>V: validate token
    V->>V: parse header/payload, check RS256 + kid
    V->>K: GET JWKS (cached)
    K-->>V: keys
    V->>V: verify signature, iss/aud/azp/exp/nbf/typ/role
    alt invalid
        V-->>A: AuthError 401/403/503
        A-->>C: generic error, no ticket processing
    else valid
        A->>A: enforce Content-Type/length/ticket limits
        A->>P: process(in-memory tickets)
        P->>P: classify → retrieve → generate → validate (locked)
        P-->>A: validated results + debug
        A-->>C: 200 results + summary
    end
```

## 5. Developer's perspective: why this structure

### 5.1 Explicit stages instead of a framework

The brief explicitly asks for the stage sequence. Implementing it as named methods on
`SupportPipeline` makes the control flow visible, makes each stage unit-testable, and lets the debug
report record execution. A workflow framework (LangChain/LangGraph, Prefect, etc.) would add
dependencies, hidden control flow and non-determinism without buying anything for five stages.

**Consequence:** stage orchestration is plain Python; replacing a stage is editing one constructor
argument or one method, not learning a framework.

### 5.2 Protocols and a composition root

Classifier, retriever and generator are small `Protocol` interfaces. `support_ai/factory.py` is the
only place that chooses concrete implementations. Retrieval never imports generation; generation
never constructs the retriever. This is the minimum viable ports-and-adapters structure.

**Consequence:** an embedding retriever or hosted classifier can be added without touching the
pipeline, validator, or tests for other components.

### 5.3 Typed, immutable domain data

Tickets, articles, hits, classifications and generations are frozen dataclasses. The public result
is a plain dictionary because it is a JSON contract. This gives static clarity internally while
keeping the output deliberately schema-validated.

**Consequence:** accidental mutation of classifier state or retrieval results is impossible; tests
can compare dataclasses directly.

### 5.4 Determinism by construction

Determinism is not a test trick, it is a design choice:

- no timestamps or random IDs in artifacts;
- sorted tie-breaking by `article_id`;
- query terms de-duplicated;
- deterministic flag ordering;
- no network in the default path;
- atomic byte-stable JSON serialization.

**Consequence:** reproducibility can be verified with a byte equality assertion, and reviewers can
diff debug reports.

### 5.5 Deterministic generation with an optional model

The template generator extracts article sentences and rewrites support-agent wording to second
person. It is less fluent than an LLM but cannot hallucinate. The LLM boundary exists, receives only
retrieved snippets, is temperature 0, must return JSON with citations, and is validated exactly like
the template.

**Consequence:** the default build is safe and offline; the LLM is an accelerator, not a dependency.

### 5.6 Validation as a gate, not a logger

Validation runs before writing and can reject or trigger repair. The repair ladder is:

1. requested generator (template or LLM);
2. deterministic template;
3. minimal safe handoff;
4. hard pipeline error if even the safe handoff is invalid.

A failed attempt is recorded in the debug artifact with its error codes. This is deliberate: logging
a dangerous draft and publishing it is worse than replacing it.

### 5.7 Dependency-free core

The core uses only the standard library because:

- the evaluator must run from a clean checkout without installing packages;
- the offline fallback is a requirement;
- the dependency surface becomes an attack and maintenance surface;
- BM25 and rules are small enough to own.

The API uses `ThreadingHTTPServer` for the same reason; see
[ADR-0008](adr/0008-stdlib-http-api.md) for why this is a scoped choice, not a production claim.

### 5.8 Tests as executable requirements

Tests are organised by risk, not by file:

- pipeline/acceptance (`tests/test_pipeline.py`),
- classifier and retrieval behaviour (`tests/test_classifier_retrieval.py`),
- validator adversarial mutations (`tests/test_validation.py`),
- auth/token attacks (`tests/test_auth.py`),
- API integration and limits (`tests/test_api.py`),
- LLM boundary and fallback (`tests/test_llm.py`),
- validation script black-box (`tests/test_validate_script.py`),
- documentation links and process (`tests/test_docs.py`).

The full results are in [TEST_REPORT.md](TEST_REPORT.md).

## 6. System designer's perspective

### 6.1 Failure modes and behaviour

| Failure | Detection | Behaviour | Residual risk |
|---|---|---|---|
| Missing/malformed KB | Loader schema + duplicate checks | CLI exits 2; API startup fails | Operator notices immediately; no partial KB |
| Unknown intent | Score threshold | Intent `other`, `insufficient_grounding`, escalation | Misrouted but safe |
| Conflicting intents | Runner-up ≥ 55% of winner | `conflicting_signals`, escalation | Routing decision deferred to human |
| No lexical overlap | BM25 score 0 / below threshold | `grounded=false`, safe handoff, escalation | Relevant article not found (lexical gap) |
| Template generation fails | Exception at boundary | Deterministic safe handoff; escalation | Generic reply, slower resolution |
| LLM timeout/invalid JSON/no citation | Caught around generator | Template fallback, `generation_repaired`, escalation | Latency cost only |
| Prompt injection | Deterministic phrase detector | Force template generator, flag, escalate | Novel injection may bypass detector; template output is still safe by construction |
| Unsupported promise/amount/timeline | Claim detector + validator | Draft rejected/repaired, escalation | Heuristic may miss novel phrasing; human review remains |
| Keycloak unreachable | JWKS fetch error | HTTP 503, fail closed | Availability depends on IdP |
| Unknown signing key | JWKS miss | Refresh once; if still missing, 401 | DoS via unknown `kid` fetches (hardening gap: rate-limit/negative cache) |
| Expired/forged token | Signature + claims | 401, generic body | Standard token theft risk; short lifespan mitigates |
| Caller lacks role | Role extraction | 403 | Role provisioning is an IdP concern |
| Concurrent API requests | Pipeline lock | Serialized processing | Throughput ceiling; KB is small and requests cheap |
| Disk write failure (CLI) | `OSError` | Exit 2; no success claim | Partial results/debug possible if second write fails; atomic per file |

### 6.2 Availability, latency and scale

- The pipeline is CPU-bound: BM25 over `N` articles and `Q` query terms is `O(N·Q)`. For this KB
  (5 articles) it is effectively free. The design would still be reasonable for thousands of
  articles; beyond that an inverted index or embedding store is warranted.
- Template generation is a handful of regex/string operations. LLM generation is the only
  network-bound step and is optional.
- The API is stateless except for the read-only KB index and the JWKS cache. It can be scaled
  horizontally behind a load balancer; the in-process pipeline lock is only relevant per replica.
- There is no persistence of tickets or replies in the API, which is a privacy-positive and
  operational-simplicity decision. Auditing would require an explicit sink (out of scope).
- Keycloak JWKS is cached for 5 minutes by default. A `kid` miss forces one refresh, which handles
  normal rotation but is a possible fetch amplifier under abuse.

### 6.3 Security and privacy design

- **Authentication at the edge**: Keycloak issues RS256 access tokens; the API validates signature
  and claims on every request. There are no API keys or sessions in the service.
- **Least authority**: the realm role `support-agent` is required by compose; the API accepts only
  its configured audience/client party.
- **Fail closed**: missing configuration, missing JWKS, or missing token never degrades to anonymous
  processing. `AUTH_DISABLED=true` is an explicit local-only switch.
- **No secrets in the core**: the LLM key is read from the environment; the API has no client secret
  because the demo uses a public PKCE client. Real deployments should use a confidential client/BFF.
- **Token hygiene**: no token logging, generic 401 messages, bounded token/body sizes, no `jku`/`x5u`
  fetching, no `alg: none`.
- **Content safety**: trading requests are refused by policy; promises and account-specific claims
  are detected and repaired; replies cite sources. The system never asserts an outcome it cannot
  know.
- **PII**: the template never echoes account numbers/amounts; the LLM is instructed not to. A
  production system should add a dedicated PII redaction layer before logs and model calls.

### 6.4 Operability

- CLI: one command, exit codes 0/2, artifacts in the working directory chosen by arguments.
- API: `/healthz`, structured-ish log lines, environment configuration, bounded request handling.
- Debug report: the primary explainability artifact; no timestamps keep it diffable.
- Deterministic output makes rollback/verification straightforward: compare artifacts rather than
  eyeballing.
- Compose: Keycloak and API health checks, realm import, separate public issuer and internal JWKS.

### 6.5 Cost

Zero cost in the default path: no external model, no managed vector store, no database. The optional
LLM path has per-token cost and latency; it is not on the critical path. Keycloak is the only extra
runtime component.

### 6.6 Non-functional requirements and evidence

| Attribute | Target | Evidence |
|---|---|---|
| Runnable offline | No network required | `python main.py`, validation reproducibility |
| Deterministic | Byte-identical artifacts | `validate.py`, `tests/test_pipeline.py::ReproducibilityTests` |
| Safe trading refusal | No advice/prediction | T4 test, validator trading checks |
| Grounded | Every grounded draft cites retrieved article | validator citation checks, tests |
| Explainable | Per-ticket intent, retrieval titles, reasons | `debug_report.json`, docs/tests |
| Authenticated API | Keycloak token + role | `tests/test_auth.py`, `tests/test_api.py`, live smoke test |
| Bounded | Body/ticket/message limits | API tests, input validation |
| Extensible | Swappable classifier/retriever/generator | Protocols, factory, ADRs |
| Simple deploy | Two containers | `deploy/` (compose syntax validated; image build not executed in sandbox) |

### 6.7 Developer vs system designer: tensions and resolutions

The two perspectives pull in different directions. The architecture resolves them explicitly rather
than pretending there is one "best" answer:

| Tension | Developer view | System view | Resolution |
|---|---|---|---|
| Dependencies | Fewer moving parts, clean checkout | Vetted crypto, production server, observability | Stdlib for the deliverable; documented migration for production |
| Generation quality | An LLM produces more natural replies | Determinism, grounding, cost, prompt injection | Template default; optional LLM behind the same validator |
| Retrieval quality | Embeddings handle paraphrases | Offline, reproducible, no model/data supply chain | BM25 now; `Retriever` protocol and roadmap for embeddings |
| Latency | Fewer serialized stages | Correctness and safety before speed | Sequential stages; LLM off the critical path |
| Security | Avoid owning crypto/auth code | Verify tokens correctly and fail closed | Strict verifier + tests now; vetted library as production precondition |
| Flexibility | Highly configurable rules/prompts | Bounded, auditable behaviour | Small rule set, explicit flags, deterministic repair, debug evidence |
| Speed of delivery | Small surface, no infra | Availability, monitoring, rate limits | Challenge scope delivered; production gaps listed as accepted risks |
| Storage | Simplicity/statelessness | Audit trail | CLI debug artifact; API intentionally stateless; audit sink is future work |

The resolution pattern is consistent: **ship the safe deterministic core now, keep every risky
production concern behind an explicit boundary and an ADR, and document the cost of the compromise.**

## 7. Decisions and alternatives

### 7.1 Decision summary

| ID | Decision | Status |
|---|---|---|
| [ADR-0001](adr/0001-offline-first-standard-library.md) | Offline-first standard-library core | Accepted |
| [ADR-0002](adr/0002-deterministic-bm25-retrieval.md) | Deterministic BM25 instead of embeddings/TF-IDF library | Accepted |
| [ADR-0003](adr/0003-rule-classifier-protocol.md) | Rule classifier behind an interface | Accepted |
| [ADR-0004](adr/0004-extract-and-rewrite-generation.md) | Extractive/rewrite generation by default, optional LLM | Accepted |
| [ADR-0005](adr/0005-validation-gate-and-repair.md) | Blocking validator with deterministic repair | Accepted |
| [ADR-0006](adr/0006-deterministic-artifacts-debug.md) | Deterministic artifacts and debug report | Accepted |
| [ADR-0007](adr/0007-keycloak-jwt-jwks-auth.md) | Keycloak JWT/JWKS auth at the API edge | Accepted |
| [ADR-0008](adr/0008-stdlib-http-api.md) | Standard-library HTTP API, not FastAPI | Accepted with production caveat |

### 7.2 Alternatives considered

| Alternative | Why not chosen now | When it would win |
|---|---|---|
| scikit-learn TF-IDF/BM25 | Adds a heavy runtime dependency for 5 documents; determinism is easy to implement locally | If the KB grows and battle-tested vectorization matters |
| Embeddings + vector DB | Extra model, storage, latency, cost and deployment surface; offline requirement | Semantic paraphrase coverage at scale |
| LLM-first classification | Non-deterministic, costly, harder to test; rules are sufficient for six intents | Long-tail taxonomy with labelled data |
| LLM-first generation | Hallucination/promise risk; needs stronger guardrails than a challenge justifies | With human review, retrieval evals and an output validator |
| LangChain/LangGraph | Framework hides stages and adds dependencies; request is explicitly about separated stages | Complex multi-step agent workflows |
| FastAPI/Uvicorn | Excellent production choice but not available in a clean stdlib-only checkout | Production deployment; see operations migration |
| Separate microservices for classify/retrieve/generate | Network boundaries add failure modes and latency for a tiny workload | Independent scaling/ownership |
| Vector DB + Redis + queue | No requirement for persistence or async jobs; would obscure the pipeline | High-volume asynchronous support automation |
| PyJWT/`cryptography` for JWT | Would add dependencies; the verifier is small and tested | Production would use vetted crypto anyway |
| Session cookies / API keys | Keycloak is mandated; tokens carry roles and standard expiry | Internal trusted CLI, never for end users |
| LLM-based safety review | Another model to validate the first; template/validator deterministic checks are stronger here | High-stakes language where rules are insufficient |

### 7.3 Why the Keycloak integration is at the API edge

Authentication is not a pipeline concern: the offline CLI is a trusted operator action, while the
API faces other systems. Putting Keycloak at the edge keeps the domain core deterministic and
testable, avoids coupling business logic to OIDC libraries, and allows the same pipeline to be
embedded in another authenticated service later. The API performs only authentication/authorization
and request validation; it does not mutate the core's semantics.

### 7.4 Why validation is stricter than the challenge's minimum

The brief asks for "trading advice requests are refused" and "unsupported claims trigger either a
safety flag or escalation." This implementation rejects unsupported claims outright, repairs the
draft, and escalates. That is stricter than the letter of the requirement because a promise sent to a
customer is a real harm; the debug artifact still records the original attempt and the reason for
repair.

## 8. Standards and what follows from them

| Standard / doc | What it says | What follows here | Where |
|---|---|---|---|
| RFC 7519 §4.1 | JWT claims such as `iss`, `aud`, `exp`, `nbf`, `iat` | Verify a fixed issuer, intended audience, time window; do not trust unverified claims | `keycloak_auth/tokens.py` |
| RFC 7517 | JWKS is a set of keys with `kid`, `kty`, `alg`, `use` | Filter keys to RSA/RS256/sig; support key rotation via `kid` lookup and refresh | `keycloak_auth/jwks.py` |
| RFC 8017 §8.2.2 | RSASSA-PKCS1-v1_5 verification procedure | Verify the full EMSA-PKCS1-v1_5 encoding, key-size signature, constant-time compare | `keycloak_auth/crypto.py` |
| RFC 8725 | JWT BCP: explicit algorithms, no `none`, validate all security claims | Accept only RS256, enforce `typ`, `aud`, `iss` | `keycloak_auth/tokens.py` |
| RFC 9700 | OAuth 2.0 Security BCP: PKCE for public clients, audience restriction, no implicit flow | Realm enables PKCE, disables implicit; API checks audience/`azp`; direct grants only for local demo | `deploy/realm-support-tickets.json`, `keycloak_auth/tokens.py` |
| OpenID Connect Core | ID tokens are authentication assertions, not API access tokens | Reject `typ != Bearer`; no ID-token replay | `keycloak_auth/tokens.py` |
| Keycloak hostname v2 | Frontend/backchannel URLs may differ | Public issuer for claim validation; internal JWKS URL in compose | `deploy/docker-compose.yml`, `SECURITY_AUTH.md` |
| Keycloak securing apps | Roles are in `realm_access`/`resource_access` | Require `support-agent`; return 403 if absent | `keycloak_auth/tokens.py` |
| Keycloak realm import docs | Realm JSON supports clients, roles, users, mappers | Seed public PKCE client, audience mapper, role, demo user | `deploy/realm-support-tickets.json` |
| Python `http.server` docs | `ThreadingHTTPServer` is simple and not a hardened production server | Explicit caveat + migration path; no claim of production readiness | `OPERATIONS.md` |
| BM25 (Robertson & Zaragoza) | Ranking uses term frequency saturation, IDF and document length | Deterministic local BM25 with explicit `k1=1.5`, `b=0.75`, title weighting | `support_ai/retrieval.py` |
| RAG grounding | Constrain generation to retrieved context; cite sources | Snippets-only prompt, source line, foreign-citation rejection | `support_ai/generation.py`, `validation.py` |
| OWASP REST Security | Bounded input, no token logging, generic auth errors | Request limits, sanitized errors, no Authorization logs | `service/api.py` |

**What does *not* follow**: these documents do not certify this implementation for production. The
hand-rolled JWT verifier, dev-mode Keycloak, direct access grants, HTTP-only local compose and
`http.server` are deliberate challenge choices with clear migration paths, not claims of compliance.
See [SECURITY_AUTH.md](SECURITY_AUTH.md#production-hardening) and [OPERATIONS.md](OPERATIONS.md#production-migration).

## 9. Accepted risks and evolution

| Risk | Mitigation now | Planned next step |
|---|---|---|
| Lexical retrieval misses paraphrases | Clear escalation; synonym canonicalisation | Embedding retrieval behind `Retriever`, evaluate with labelled tickets |
| Rules miss novel intents | `other` + escalation | Add intent tests/taxonomy; optional LLM classifier behind protocol |
| Hand-rolled crypto | Tested strict verifier; only verification, no signing | Adopt `cryptography`/PyJWT in production |
| `http.server` limitations | Bounded inputs, single-purpose API, reverse-proxy recommendation | ASGI/FastAPI + Uvicorn behind TLS gateway |
| No rate limiting | Low-volume internal deployment, bounded bodies | Gateway rate limits + per-subject quotas |
| No audit persistence | Debug report for CLI; API stateless | Append-only audit event sink with retention policy |
| Dev Keycloak credentials | Clearly marked, compose-local | Secret manager, real IdP, MFA, confidential client/BFF |
| LLM not live-tested | Fake endpoint tests; fallback | Provider smoke test + prompt/regression evals |
| Docker image build not executed in sandbox | Compose config validated; service run manually | CI job `docker compose build` + image scan |

## 10. Relationship to the earlier checkpoint

`main` contains an earlier partial checkpoint (`ticket_service/`, `canvas/`) with classifier, policy,
retrieval, schema and text modules but no complete entrypoint, artifact set, validation, tests or
service documentation. The new implementation was built cleanly against the same brief because:

- the checkpoint did not expose the required end-to-end stages or a reproducible artifact contract;
- its shared "domain pack" optimised for extensive rule coverage, while this delivery needed a
  compact, fully testable pipeline with an explicit validation gate and Keycloak API;
- integrating an incomplete codebase would have increased review surface without evidence.

The old checkpoint is retained in `main` (and, if present on the feature branch, is not imported).
The migration choice is deliberately documented rather than hidden. The next step, if the team wants
one implementation, is a separate consolidation ADR that selects the stronger classifier/retrieval
ideas and deletes the unused tree after a coverage comparison — not a silent merge.

## 11. Where to verify each claim

| Claim | Evidence |
|---|---|
| Stages exist and execute in order | `debug_report.json` → `pipeline.executed_stages`; `tests/test_pipeline.py` |
| Outputs are reproducible | `validate.py` reproducibility checks; `tests/test_pipeline.py::ReproducibilityTests` |
| T1/T4 acceptance behaviour | `validate.py` acceptance checks; pipeline tests |
| Validation rejects unsafe outputs | `tests/test_validation.py` adversarial cases |
| Keycloak token rules | `tests/test_auth.py`, live smoke test in [TEST_REPORT.md](TEST_REPORT.md) |
| API auth and limits | `tests/test_api.py` |
| LLM boundary/fallback | `tests/test_llm.py` (fake endpoint) |
| Documentation links/process | `scripts/check_docs.py`, `tests/test_docs.py` |
