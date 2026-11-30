# Development Guide

| Field | Value |
|---|---|
| Audience | New contributors, reviewers, future maintainers |
| Version | 1.1.0 |
| Related | [Architecture](ARCHITECTURE.md), [ADRs](adr/README.md), [Contributing](../CONTRIBUTING.md) |

## 1. Setup

Requires Python 3.11+. No packages and no virtualenv are required for the core or tests.

```bash
python main.py
python validate.py
python -m unittest discover -s tests -v
python scripts/check_docs.py
```

Optional Docker/Keycloak demo:

```bash
docker compose -f deploy/docker-compose.yml up --build
```

See [Operations](OPERATIONS.md) for ports, credentials and failure troubleshooting. Use `python3` if
your system does not alias `python`.

## 2. Repository layout

```text
main.py                     CLI: stages, summary, artifact paths
validate.py                 artifact validation + reproducibility
support_ai/
  config.py                 tunables, paths, stage names
  models.py                 frozen domain dataclasses, enums, errors
  io_utils.py               strict JSON load, atomic deterministic write
  text.py                   normalisation, stemming, stopwords, sentences, domain canonicalisation
  classify.py               rule classifier + IntentClassifier protocol + factory
  retrieval.py              BM25 + Retriever protocol + factory
  generation.py             template generator, safe fallback, ReplyGenerator protocol
  llm.py                    optional OpenAI-compatible adapter
  confidence.py             score, flags, escalation
  safety.py                 detectors: advice, claims, injection, account-specific, citations
  validation.py             schema + semantic validation, dataset checks
  pipeline.py               SupportPipeline orchestration + repair + debug report
  factory.py                composition root; generator choice
keycloak_auth/
  config.py                 env config + validation
  crypto.py                 base64url + RS256 verify
  jwks.py                   cached, filtered JWKS client
  tokens.py                 JWT parse, claims, roles, Principal
  errors.py                 AuthError
service/
  api.py                    stdlib HTTP API, routes, limits, errors
  settings.py               environment settings
scripts/
  get_token.py              dev token helper
  demo_client.py            protected API demo
  check_docs.py             documentation checker
tests/                      unittest suite + fixtures
deploy/                     Dockerfile, compose, Keycloak realm
docs/                       architecture, ADRs, traceability, test evidence, runbooks
```

`ticket_service/` on `main` is an earlier checkpoint and is not imported by the active entry points.

## 3. Mental model

The pipeline is a sequence of pure-ish transformations with explicit contracts:

- **Classifier** turns text into an intent + confidence.
- **Retriever** turns text + index into ranked article hits.
- **Generator** turns ticket + intent + hits into a draft + used IDs.
- **Confidence** turns all of the above into a score, flags, escalation.
- **Validator** turns those into a final safe result or triggers repair.
- **Pipeline** owns orchestration and the debug report.

Do not add policy rules to the generator without adding a validator test. The validator is the safety
contract; the generator is only a producer.

## 4. Common changes

### Add a classifier phrase

1. Add the phrase/weight to `INTENT_SIGNALS` in `support_ai/classify.py`. Use stemmed token sequences.
2. Add a positive and a near-miss example to `tests/test_classifier_retrieval.py`.
3. If the change affects sample results, regenerate artifacts and update [TEST_REPORT.md](TEST_REPORT.md).

### Add or change a KB article

1. Edit `kb_articles.json` (unique `article_id`, non-empty title/body).
2. Add an expected retrieval case to `tests/test_classifier_retrieval.py`.
3. Run `python main.py` and inspect `debug_report.json` retrieval scores.
4. Update traceability/test report if the acceptance behaviour changes.

### Add an intent

The public enum is fixed by the challenge. Adding one requires a schema/API migration:

1. Update `INTENTS` in `support_ai/models.py`.
2. Add classifier signals, retrieval expectations, generation framing and confidence policy.
3. Extend validator tests, result fixtures and docs.
4. Add an ADR because the public contract changed.

### Swap the retriever

Implement `Retriever.index()` and `Retriever.retrieve()` returning `RetrievalResult`, then pass it to
`SupportPipeline` via `build_pipeline(..., retriever=...)` or build the pipeline directly. Keep the
same query = ticket text contract. Add determinism tests. See [ADR-0002](adr/0002-deterministic-bm25-retrieval.md).

### Add an LLM classifier

Implement `IntentClassifier.classify()` returning `Classification`; validate the returned intent
against `ALLOWED_INTENTS`. The trading detector in `safety.py` remains independent. Add offline tests
with a fake HTTP endpoint before using a live provider. See [ADR-0003](adr/0003-rule-classifier-protocol.md).

### Change reply policy

Update `support_ai/generation.py` and, critically, `support_ai/validation.py` and
`support_ai/safety.py`. A policy that is only in the generator is not enforced. Add a validator
adversarial test and a pipeline repair test, then regenerate artifacts.

### Change API or auth

Update `service/api.py` / `keycloak_auth/`, add tests, update [SECURITY_AUTH.md](SECURITY_AUTH.md),
[Operations](OPERATIONS.md), `.env.example` and the API section of `README.md`. Any weakening of
token validation requires an explicit ADR and security review.

## 5. Coding conventions and invariants

- **Determinism:** no timestamps, random IDs, unordered sets in artifacts, or network in the default
  path. Sort before serialising.
- **Safety:** treat ticket text as untrusted. Never log bearer tokens, never echo secrets, never
  promise outcomes, never produce trading recommendations.
- **Errors:** input/config errors are explicit exceptions (`InputDataError`, `ConfigError`,
  `AuthError`); user-facing API errors are generic.
- **Contracts:** keep the exact result fields; update `RESULT_FIELDS` and tests together.
- **Boundaries:** classifier/retriever/generator communicate via dataclasses, not shared mutable state.
- **Comments:** explain *why* a guard exists, especially policy/security checks; avoid narrating code.
- **Tests:** prefer observable outcomes and adversarial cases over implementation-detail assertions.

## 6. Testing strategy

| Layer | Tests |
|---|---|
| Domain/classification/retrieval | `tests/test_classifier_retrieval.py` |
| Pipeline/acceptance/repair/debug | `tests/test_pipeline.py` |
| Validation mutations | `tests/test_validation.py` |
| Auth/token attacks | `tests/test_auth.py` |
| API integration/limits | `tests/test_api.py` |
| LLM boundary/fallback | `tests/test_llm.py` |
| Validation CLI black-box | `tests/test_validate_script.py` |
| Documentation set/links/process | `tests/test_docs.py` + `scripts/check_docs.py` |

Run every layer with:

```bash
python -m unittest discover -s tests -v
python validate.py
python scripts/check_docs.py
```

When tests fail, first determine whether the contract or the implementation is wrong. Do not weaken a
validator test to make a generator pass.

## 7. Debugging

- **Wrong intent:** inspect `debug_report.json` → `classification.scores/matched_signals`.
- **Wrong/missing article:** inspect `retrieval.articles` scores and matched terms, then adjust KB
  wording, canonicalisation, or classifier signals.
- **Reply too generic / escalated:** inspect `generation.attempts`, `confidence.components` and
  `escalation.reasons`. Low retrieval or an `other` intent is the usual cause.
- **Unsafe draft rejected:** inspect `validation.issues` and `generation.attempts`; the final reply is
  the repaired template, not the rejected draft.
- **API 401:** validate token issuer/audience/expiry and that the API can fetch JWKS; see
  [Security](SECURITY_AUTH.md) and [Operations](OPERATIONS.md).
- **API 403:** role missing; check Keycloak realm role mapping.
- **API 503:** JWKS unreachable; check `KEYCLOAK_JWKS_URI` and compose DNS.

## 8. Documentation discipline

Documentation is code. For every behavioural change:

1. update the relevant doc;
2. update [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md);
3. add/update tests and [TEST_REPORT.md](TEST_REPORT.md);
4. run the doc checker;
5. update [CHANGELOG.md](../CHANGELOG.md).

See [docs/README.md](README.md#documentation-workflow) for the full workflow and review checklist.
