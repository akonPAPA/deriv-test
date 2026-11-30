# Requirements → implementation → verification

The original assignment calls for a small Python pipeline using local `tickets.json` and `kb_articles.json`, covering account, payments, and trading support without company-specific knowledge. This matrix covers every section of the supplied requirements. “Implemented” means that the behavior exists with the stated check; it is not production certification. [Contracts](CONTRACTS.md) define fields, and [architecture](ARCHITECTURE.md) explains guarantee boundaries.

| ID / requirement | Implementation and location | Verification | Status / boundary |
|---|---|---|---|
| M1 Runnable pipeline, 7 stages | [main](../main.py), [pipeline](../ticket_service/pipeline.py), separate classifier/retrieval/generation/policy components | `test_sample_contract_and_behaviors`, CLI and validator | Implemented; a clean checkout requires installing pinned dependencies |
| M2 Intent from six labels | [RuleClassifier](../ticket_service/classifier.py), Literal schema | `test_similar_inputs_do_not_depend_on_ids`, invalid public-output cases | Implemented; rules are neither trained nor evaluated on a large corpus |
| M3 Top 1–3, query=text, separate deterministic retrieval | [BM25](../ticket_service/retrieval.py), sorting and ID tie-breaking | `test_retrieval_order_and_scores`, hash-seed subprocess test | Implemented; a zero-score candidate is treated as missing evidence |
| M4 Direct grounded draft without invented account facts/promises; advice refusal and traceability | [generation](../ticket_service/generation.py), [policy](../ticket_service/policy.py), snippets in prompt, sentence references in debug | Sample tests, unsafe/error fallback, uncertain claim, unknown citation | Implemented with heuristic checks; semantic entailment is unproven, and paraphrases can be incorrectly accepted or rejected |
| M5 Required fields / enum / known IDs / confidence / refusal / unsupported claims | [schema](../ticket_service/schemas.py), `validate_result`, `check_grounding`, unsafe-claim checks | Parameterized invalid public output, refusal, uncertain claim | Implemented for the described rules; not a universal unsafe-claim detector |
| M6 Basic tests: T4 refusal, T1 A1, schema | [pipeline tests](../tests/test_pipeline.py), [validator](../validate.py) | `test_sample_contract_and_behaviors`, `validate.py` | Implemented |
| S7 Confidence/escalation: scores, conflicts, missing evidence, sensitive policy | [pipeline](../ticket_service/pipeline.py) | Sample withdrawal, abstention, mixed intent, uncertain claim | Implemented; thresholds 0.6/0.4 are heuristic and uncalibrated |
| S8 Specific safety flags | `advice_request`, `insufficient_grounding`, `policy_sensitive`, `low_confidence`, `account_specific_request`, plus additional flags | Sample/abstention/fallback tests | Implemented |
| S9 Debug artifact: intent, titles, escalation reasons | [debug_report](../debug_report.json), pipeline debug | Validator coverage and sample checks | Implemented; internal data, not a customer endpoint |
| X10 Independently replaceable components | Constructor injection for classifier/retriever/generator; LiteLLM adapter | Fake-generator/cache/adapter tests | Implemented through Python interfaces; no plugin registry |
| X11 No-key / non-LLM fallback | OfflineGenerator; adapter exceptions → fallback | `test_unsafe_or_failed_model_falls_back`, abstention, SDK mock | Implemented; tests make no network model calls |
| A1 tickets.json / kb_articles.json | [tickets](../tickets.json), [KB](../kb_articles.json) read from disk | load_data invalid-input cases, CLI | Implemented |
| A2 results.json / debug_report.json | [results](../results.json), [debug](../debug_report.json) | Strict schema / coverage / repeatability; invalid batch preserves files | Implemented; the two files are replaced separately |
| A3 README / validate.py | [README](../README.md), [validate](../validate.py) | Full validator + documentation checker | Implemented |
| V1 Single run / validation command | `python main.py`, `python validate.py` | Recorded native/container runs | Implemented; auto mode without a configured model uses offline generation |
| V2 Files/JSON/one result/schema/T4/known IDs | `validate.py` | Validator and negative tests | Implemented |
| V3 Reproducibility for the same inputs | Deterministic offline mode, persistent scoped generation cache | Independent databases, subprocesses with different PYTHONHASHSEED values | Offline behavior verified; empty-cache LLM reproducibility is not guaranteed. Caching preserves an existing candidate but does not make a provider deterministic |
| C1 Python / local sample knowledge only / no retrieval API | Python + local BM25; no external KB | Offline CLI, SDK mock without a provider | Implemented; optional generation can send snippets to an external model when configured |
| C2 Separate retrieval, no hardcoded final answers or ID-based routing | Module boundaries, reusable extractive transformations | Replacement IDs/messages, source-based generation | Implemented; handwritten rules/templates are an intentional part of the fallback |
| C3 No trading recommendations or market predictions | Advice detection before model access, mandatory refusal, publication guard | T4, mixed signals, refusal for alternative wording, unsafe edit | Implemented for covered patterns; adversarial robustness is unproven |
| C4 Bounded, production-minded, no heavy infrastructure required | CLI without IdP; short transactions and validation; optional web layer | Native suite, Docker suite | Implemented as a prototype; no deployment SLA claimed |

## Additional web-prototype features

These features extend the original MUST/SHOULD/STRETCH scope and do not replace those requirements.

| Feature | Implementation | Verification / boundary |
|---|---|---|
| Backend OIDC, registration/email verification | [auth](../ticket_service/auth.py), [realm](../infra/realm.json), Keycloak + Mailpit | [auth tests](../tests/test_auth.py); browser checks from the previous stage, outside the recorded pytest run |
| Customer isolation / support role / CSRF | Server-side sessions and ownership, restricted customer view | [web tests](../tests/test_web.py): 401/403/404, CSRF, hidden draft |
| Idempotent admission / background jobs / restart | SQLite transactions + process semaphore | Idempotency, concurrent singleflight, interrupted-run test; no durable queue |
| Agent review / publication / retry | Version compare-and-set, separate immutable generated result | Stale publication, unsafe edit, immutable result, terminal-state tests |
| Persistent scoped cache | Namespace + KB/context/prompt/model key | Cache isolation/invalidation/corruption/refresh; scoping does not replace encryption |
| Documentation workflow / evidence | [CONTRIBUTING](CONTRIBUTING.md), checker, recorder | Broken-link regression and recorded actual results |

## Open work

1. Empty-cache hosted LLM repeatability and actual provider/schema compatibility. Tests did not call a paid or local model endpoint.
2. Statistical accuracy of intent/retrieval/grounding and confidence calibration. Five sample fixtures and regression cases do not replace a holdout dataset.
3. Production operations: durable queue, bounded admission, pagination/retention, load testing, rate limiting, model budget, observability, migration/restore drill, and comprehensive auditing.
4. Semantic safety of free text. Human review reduces risk but does not turn heuristic guards into proof.

[TESTING](TESTING.md) records completed runs and the exact limits of their evidence. Tests do not depend on production ticket IDs; sample-specific assertions are limited to checking the original example.
