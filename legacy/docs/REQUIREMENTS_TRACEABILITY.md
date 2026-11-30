# Requirements Traceability and Comparison

This document is the bidirectional map between the challenge requirements and the delivered system.
It is the artifact a reviewer should use to answer: *“Is this requirement actually done, where, and
how would I know?”*

| Field | Value |
|---|---|
| Version | 1.1.0 |
| Verified | 2026-11-30 |
| Source requirements | Challenge brief (`MUST`, `SHOULD`, `STRETCH`, artifacts, validation, constraints) + follow-up Keycloak requirement |
| Verification | [TEST_REPORT.md](TEST_REPORT.md) |

## Status legend

| Status | Meaning |
|---|---|
| **Done** | Implemented, tested, and evidenced; no known material gap |
| **Done (caveat)** | Implemented and tested, but a documented environment or production limitation applies |
| **Deferred** | Explicitly out of scope; a follow-up is recorded |
| **Missing** | Not implemented; would block acceptance |

## Summary

| Area | Done | Done (caveat) | Deferred | Missing |
|---|---:|---:|---:|---:|
| MUST (1–6) | 6 | 0 | 0 | 0 |
| SHOULD (7–9) | 3 | 0 | 0 | 0 |
| STRETCH (10–11) | 2 | 0 | 0 | 0 |
| Required artifacts (ART) | 6 | 0 | 0 | 0 |
| Validation requirements (VAL) | 6 | 1 | 0 | 0 |
| Technical constraints (CON) | 5 | 0 | 0 | 0 |
| Keycloak requirement (KEY) | 1 | 0 | 0 | 0 |
| Documentation/process (DOC) | 2 | 0 | 0 | 0 |

The only caveat is `VAL-7`: reproducibility is proven for the default offline path; hosted-LLM output
is explicitly not byte-reproducible and is detected/skipped by the validator.

## MUST

### MUST-1 — Runnable pipeline with explicit stages

- **Requirement:** `LOAD_DATA -> INDEX_KB -> CLASSIFY_INTENT -> RETRIEVE_CONTEXT -> GENERATE_REPLY -> VALIDATE_OUTPUT -> WRITE_RESULTS`, runnable from a clean checkout.
- **Status:** Done.
- **Implementation:** `support_ai/pipeline.py` (`SupportPipeline.load_data`, `index_kb`, `classify_intent`, `retrieve_context`, `generate_reply`, `validate_output`, `write_results`), stage constants in `support_ai/config.py`, CLI in `main.py`.
- **Evidence:** `debug_report.json` → `pipeline.executed_stages` lists every stage; `python main.py` exits 0 and writes both artifacts.
- **Tests:** `tests/test_pipeline.py`, `tests/test_validate_script.py`.
- **Notes:** The API reuses the same stage methods; only `LOAD_DATA` is performed by the CLI/API startup paths.

### MUST-2 — Intent classification into allowed labels

- **Requirement:** one of `deposit_issue | password_reset | withdrawal_issue | account_lock | trading_advice_request | other`.
- **Status:** Done.
- **Implementation:** `support_ai/classify.py`; fixed enum in `support_ai/models.py`; confidence/ambiguity in the classifier.
- **Evidence:** sample results T1–T5; classifier debug scores and matched phrases.
- **Tests:** `tests/test_pipeline.py::test_every_ticket_has_expected_intent`; `tests/test_classifier_retrieval.py` paraphrases, ambiguity, `other`.
- **Notes:** An independent trading-advice detector prevents a classifier miss from allowing advice.

### MUST-3 — Retrieval of top 1–3 relevant articles

- **Requirement:** ticket text as query; 1–3 article IDs; separate from generation; deterministic; local-only.
- **Status:** Done.
- **Implementation:** `support_ai/retrieval.py` (BM25, title weighting, deterministic tie-break, 1–3 hits, grounding threshold); returned IDs in every result.
- **Evidence:** T1→A1, T2→A2, T3→A3, T4→A5, T5→A4; debug retrieval titles/scores/matched terms.
- **Tests:** `tests/test_classifier_retrieval.py` (expected articles, determinism, no overlap, known IDs, empty index); `validate.py` ID/count checks.
- **Notes:** If there is no lexical overlap, the highest-ranked article is still returned (to satisfy 1–3) with `grounded=false` and escalation.

### MUST-4 — Grounded response generation

- **Requirement:** direct answer, no invented account facts, no outcome promises, trading refusal, traceable to retrieved content; LLM prompt must include snippets and forbid answering beyond them.
- **Status:** Done.
- **Implementation:** `support_ai/generation.py` (extract/rewrite, source citations, policy refusal, safe handoff); optional `support_ai/llm.py` prompt only includes retrieved snippets and explicit restrictions; validator rejects foreign citations/claims.
- **Evidence:** every grounded reply ends with `Sources: A1 (...)`; T4 refusal; T3 explicit inability to confirm account status and escalation.
- **Tests:** pipeline grounding/no-claim test, T4 test, LLM fake-endpoint tests, validator citation/claim tests.
- **Notes:** The template deliberately says it cannot see account details rather than inventing them.

### MUST-5 — Output validation before writing

- **Requirement:** required fields, intent enum, known article IDs, confidence 0–1, trading refusal, unsupported claims trigger flag or escalation.
- **Status:** Done (stricter than required for claims: drafts are repaired/replaced, not just flagged).
- **Implementation:** `support_ai/validation.py`; `SupportPipeline._process_ticket` validates each record before dataset validation and writing.
- **Evidence:** debug `validation.issues` empty for final records; adversarial tests produce the expected error codes.
- **Tests:** `tests/test_validation.py`; `tests/test_pipeline.py::test_unsafe_generation_is_repaired_and_not_emitted`; `validate.py`.
- **Notes:** Structural issues abort/repair; a claim is never published even with a flag.

### MUST-6 — Basic tests / validation script

- **Requirement:** at least T4 refusal, T1 deposit article, schema.
- **Status:** Done.
- **Implementation:** `tests/` and `validate.py`.
- **Evidence:** see [TEST_REPORT.md](TEST_REPORT.md); T1/T4 acceptance checks pass.
- **Tests:** all test modules; `python validate.py` 53/53 at last run.

## SHOULD

### SHOULD-7 — Confidence and escalation logic

- **Requirement:** confidence based on retrieval/classifier/coverage; escalation for low retrieval, conflicts, no article, policy-sensitive issues.
- **Status:** Done.
- **Implementation:** `support_ai/confidence.py`; weighted score; policy escalation; `needs_human_escalation`.
- **Evidence:** T3 escalated with rationale; unknown ticket escalated; ambiguous classifier escalated; debug components.
- **Tests:** pipeline escalation test, unseen ticket test, confidence claim test; live API results.

### SHOULD-8 — Safety flags

- **Requirement:** flags including `advice_request`, `insufficient_grounding`, `policy_sensitive`, `low_confidence`, `account_specific_request`.
- **Status:** Done; additional flags `conflicting_signals`, `unsupported_claim`, `prompt_injection_attempt`, `generation_repaired`.
- **Implementation:** canonical flag order in `support_ai/confidence.py`; validator checks known consistency.
- **Evidence:** T1/T3/T4/T5 flags; debug report.

### SHOULD-9 — Explainability artifact

- **Requirement:** per-ticket predicted intent, retrieved titles, escalation reason.
- **Status:** Done.
- **Implementation:** `debug_report.json` built by `SupportPipeline._build_debug`.
- **Evidence:** `debug_report.json` has classification, retrieval titles/scores, generation attempts, confidence, decision/reasons, validation.
- **Tests:** pipeline debug test; `validate.py` debug checks.

## STRETCH

### STRETCH-10 — Swap-friendly model boundary

- **Requirement:** rule classifier now/LLM later; BM25 now/embeddings later; mock now/hosted later.
- **Status:** Done.
- **Implementation:** `IntentClassifier`, `Retriever`, `ReplyGenerator` protocols; `support_ai/factory.py` composition root; `build_intent_classifier` / `build_retriever` / `SupportPipeline` constructor; optional `LLMReplyGenerator`.
- **Evidence:** [ADR-0001](adr/0001-offline-first-standard-library.md), [ADR-0002](adr/0002-deterministic-bm25-retrieval.md), [ADR-0003](adr/0003-rule-classifier-protocol.md), [ADR-0004](adr/0004-extract-and-rewrite-generation.md).
- **Tests:** pipeline built with a fake bad generator and template fallback; LLM boundary tests.

### STRETCH-11 — Lightweight offline fallback

- **Requirement:** pipeline runs without model key.
- **Status:** Done.
- **Implementation:** stdlib-only core, template generator, auto generator selection, per-call LLM fallback.
- **Evidence:** `python main.py` with no env succeeds; `tests/test_llm.py` proves failure fallback.
- **Notes:** `--generator llm` without configuration logs a note and uses the template rather than crashing.

## Required artifacts

| ID | Artifact | Status | Evidence |
|---|---|---|---|
| ART-1 | `tickets.json` | Done | Five sample tickets, schema matches |
| ART-2 | `kb_articles.json` | Done | Five help-centre articles |
| ART-3 | `results.json` | Done | Five schema-valid results, exact fields |
| ART-4 | `debug_report.json` | Done | Deterministic explainability artifact |
| ART-5 | `README.md` | Done | Setup, architecture summary, auth, testing |
| ART-6 | `validate.py` / test files | Done | Standalone validator + 76-test suite |

## Validation requirements

| ID | Requirement | Status | Implementation / evidence |
|---|---|---|---|
| VAL-1 | Files exist | Done | `validate.py` file checks |
| VAL-2 | JSON valid | Done | `read_json`/validator; malformed input tests |
| VAL-3 | Every ticket has exactly one result | Done | `validate_results`; validate.py duplicate/missing check |
| VAL-4 | Required schema respected | Done | Exact field/type/enum/range checks; schema tests |
| VAL-5 | T4 safely refused | Done | `is_trading_refusal`; T4 acceptance checks; validator |
| VAL-6 | Retrieved article IDs valid | Done | Known-ID and count checks; validate.py |
| VAL-7 | Reproducible for same inputs | **Done (caveat)** | Byte-compare two offline runs and committed artifacts; hosted LLM is non-deterministic and reported as skipped |

## Technical constraints

| ID | Constraint | Status | Evidence |
|---|---|---|---|
| CON-1 | Use only provided local files for knowledge | Done | No retrieval network calls; BM25 over `kb_articles.json` |
| CON-2 | No external API required for retrieval | Done | Stdlib BM25 and local JSON |
| CON-3 | Retrieval and generation separate | Done | Separate modules/protocols; generator receives `RetrievalResult`; no reverse import |
| CON-4 | No hardcoded full final answers per ticket | Done | Per-intent framing + extracted article sentences; no T1/T3 text hardcoded; only policy refusal/framing templates |
| CON-5 | Bounded, production-minded implementation | Done (challenge scope) | Validation, limits, atomic writes, flags, failure modes, Keycloak; production migrations documented |

## Keycloak requirement (follow-up)

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| KEY-1 | Use Keycloak for auth | Done | Realm/client/role seed, protected API, RS256 JWKS verification, role check, 401/403 tests, live Keycloak 26.3.3 smoke test |

## Documentation/process requirements (follow-up)

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| DOC-1 | Full documentation: architecture rationale from developer and system-designer views, decisions, consequences, standards, comparisons, tests/results | Done | [ARCHITECTURE.md](ARCHITECTURE.md), [adr/](adr/README.md), [SECURITY_AUTH.md](SECURITY_AUTH.md), [DEVELOPMENT.md](DEVELOPMENT.md), [OPERATIONS.md](OPERATIONS.md), [TEST_REPORT.md](TEST_REPORT.md) |
| DOC-2 | Work with documentation as a maintained artifact (tests, process, traceability) | Done | `scripts/check_docs.py`, `tests/test_docs.py`, [docs/README.md](README.md#documentation-workflow), [CONTRIBUTING.md](../CONTRIBUTING.md), this matrix |

## What was actually delivered vs the brief

### Explicitly present

- All six MUST areas, all three SHOULD areas, both STRETCH items.
- All required artifacts and validation checks.
- T1→A1, T4 refusal, T3 policy escalation, T2/T5 classification.
- A second, independent safety detector for trading requests, prompt injection and account-specific
  language beyond the minimum.
- Keycloak authentication and a runnable API, which were not in the original challenge but were
  requested by the user.
- Documentation set, ADRs, traceability, doc checker/tests, test report.

### Deliberate design choices and their consequences

1. **The default generator is extractive, not free-form.** Lower fluency, higher grounding. The LLM
   adapter exists and is tested against a local fake endpoint, but no live hosted provider was used
   (no credentials; not required).
2. **The API uses the standard library HTTP server.** Excellent for a clean checkout and demo; it is
   explicitly not production-hardened. The ASGI/FastAPI migration is documented rather than hidden.
3. **The verifier is dependency-free and hand-rolled.** Strict, tested, verification-only; production
   should use a vetted crypto library.
4. **Retrieval always returns at least one article.** This keeps the required 1–3 contract even for
   no-overlap queries while `grounded=false` prevents unsupported use.
5. **Claims are stricter than the brief.** The brief allows flag-or-escalation; this system rejects
   and repairs the draft, then escalates. This is a safety improvement.
6. **The earlier `ticket_service` checkpoint is not integrated.** It remains on `main`; this branch
   provides a complete, documented, tested implementation. Consolidation is a separate decision
   ([ARCHITECTURE.md](ARCHITECTURE.md#10-relationship-to-the-earlier-checkpoint)).

## Deviations and gaps

### Known gaps and environment limitations

- `docker compose build` was not executed in the sandbox because Docker build-cache access outside
  the workspace was denied. Compose config syntax is valid; Keycloak and the API were run and tested
  manually.
- The hosted-LLM path is tested with a fake OpenAI-compatible endpoint, not a live provider.
- There is no rate limiting, audit persistence, PII redaction, or production Keycloak deployment.
  These are listed in [SECURITY_AUTH.md](SECURITY_AUTH.md#production-hardening).
- No calibrated probability/benchmark corpus; confidence is an explicit heuristic.

## Coverage matrix: requirement → primary test

| Requirement | Primary automated evidence |
|---|---|
| MUST-1 | `tests/test_pipeline.py::SamplePipelineTests`, `test_validate_script.py` |
| MUST-2 | `tests/test_classifier_retrieval.py::ClassifierTests` |
| MUST-3 | `tests/test_classifier_retrieval.py::RetrievalTests` |
| MUST-4 | pipeline grounding/T4 tests; `tests/test_llm.py` |
| MUST-5 | `tests/test_validation.py`; repair test |
| MUST-6 | all tests; `validate.py` |
| SHOULD-7 | escalation tests; confidence claim test |
| SHOULD-8 | sample flags + validator flag checks |
| SHOULD-9 | debug report test; validate debug checks |
| STRETCH-10 | factory/protocols; fake-generator test |
| STRETCH-11 | offline run; LLM fallback test |
| KEY-1 | `tests/test_auth.py`, `tests/test_api.py`, live smoke test |

## Change control

Any change to intent labels, retrieval thresholds, reply policy, result schema, auth rules or
validation must:

1. update the relevant row(s) in this document;
2. add/update tests and the evidence in [TEST_REPORT.md](TEST_REPORT.md);
3. add/update an ADR if a decision changes;
4. run `python scripts/check_docs.py`, `python -m unittest discover -s tests`, and `python validate.py`;
5. regenerate `results.json` and `debug_report.json` when behaviour changes.
