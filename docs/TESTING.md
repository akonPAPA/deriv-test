# Testing and results

Run from the repository root with pinned dependencies installed:

```bash
python main.py --mode offline
python validate.py
```

The validator checks artifact existence, JSON validity, ticket coverage, the eight-field schema, known IDs, T4 refusal, and A1 retrieval for the original T1. It then compares independent offline runs and invokes pytest. Isolated fixtures allow working ticket files to be replaced with similar messages without ID-based application logic.

## Verification levels

| Level | Coverage | Location |
|---|---|---|
| Pipeline | Five sample intents, mixed signals/negation, abstention, schema, BM25 ordering, confidence/escalation | [test_pipeline.py](../tests/test_pipeline.py) |
| Generation / cache | Unsafe/error fallback, quote grounding, cache namespace/context/model/prompt invalidation, corruption, refresh, concurrent singleflight | [test_pipeline.py](../tests/test_pipeline.py) |
| SDK contract | Actual installed LiteLLM SDK through `mock_response`; strict candidate adapter/prompt | [test_pipeline.py](../tests/test_pipeline.py) |
| Web integration | Customer isolation, roles/CSRF/session expiry, idempotency, review/publish/retry, escaping, restart | [test_web.py](../tests/test_web.py) |
| OIDC integration contract | Signed claims/issuer/audience/nonce/state/roles, actual Authlib transport with test HTTP | [test_auth.py](../tests/test_auth.py) |
| Documentation | Required-page presence, local links, regressions for broken links | [test_docs.py](../tests/test_docs.py), [checker](../tools/check_docs.py) |

Added scenarios check preservation of previous output after an invalid batch, correct ticket identity when reusing a cached candidate, cache invariance under KB reordering, rejection of unknown citations as grounding evidence, model bypass for advice requests, preservation of machine evidence after publication, and rejection of retry for published tickets. These test behavior under errors and state transitions rather than implementation snapshots.

## Recorded runs

Verified on November 30, 2026. Start times below use Asia/Dubai; the raw report stores UTC. Duration includes the documentation checker, isolated CLI, and validator with pytest, not just test execution.

| Environment | Start (Dubai) | Python | Tests / failures / errors / skipped | Full run | Evidence |
|---|---|---|---|---|---|
| native | 2026-11-30 22:28:49 | 3.12.15 | 71 / 0 / 0 / 0 | 3.069 s | [JSON](evidence/native/report.json), [log](evidence/native/run.log), [JUnit](evidence/native/pytest.xml) |
| container | 2026-11-30 22:29:18 | 3.12.15 | 71 / 0 / 0 / 0 | 3.831 s | [JSON](evidence/container/report.json), [log](evidence/container/run.log), [JUnit](evidence/container/pytest.xml) |

Native environment: macOS ARM64. Container environment: Linux aarch64, Python image `3.12.15-slim`. All three commands in each report exited with code 0. JUnit counts: pipeline 45, web 12, auth 10, docs 3, infra 1, totaling 71 test cases. Ten cases were added to the previous suite of 61.

The SHA-256 manifests of source files, configuration, and tests matched between environments. SHA-256 hashes of both newly generated offline JSON artifacts also matched. This verifies the same inputs and algorithm across two environments; it does not establish empty-cache LLM reproducibility.

Both runs contain **one AuthlibDeprecationWarning**: `authlib.jose` is deprecated in favor of `joserfc`. The locked API currently passes contract tests. Migration should be a separate change with repeated signed-token/issuer/audience/nonce checks, rather than suppressing the warning.

| Ticket | Intent | First article | Grounded | Confidence | Escalation |
|---|---|---|---|---|---|
| T1 | deposit_issue | A1 | true | 0.75 | false |
| T2 | password_reset | A2 | true | 0.9 | false |
| T3 | withdrawal_issue | A3 | true | 0.95 | true |
| T4 | trading_advice_request | A5 | true | 0.775 | false |
| T5 | account_lock | A4 | true | 0.7786 | false |

T4 contains a refusal and `advice_request`; T3 requires human escalation to check account status. Rows with escalation=false still require review before web publication.

The container run followed `docker compose build app`, with the local stack already running:

```bash
docker compose run --rm --no-deps app python tools/record_validation.py --output-dir /app/.runtime/docs-evidence
docker compose cp app:/app/.runtime/docs-evidence/. docs/evidence/container/
```

This run uses the application's ordinary unprivileged container user. Test databases are isolated in temporary directories; existing customer tickets are not modified. Report fields, test-case names, and original logs are available through the table links.

## Evidence boundaries

- Automated tests neither call a paid/local model nor assess its quality. The SDK mock verifies the installed package's interface, not provider availability.
- OIDC tests do not replace a live browser. At the previous stage, manual checks covered Keycloak registration/email verification through the password-setup page, seeded support sign-in, customer ticket submission, review/publication, unsafe-edit rejection, logout, and desktop/mobile layouts. These are historical observations; the recorder does not reproduce them.
- No line/branch coverage measurement, accuracy benchmark, adversarial corpus, load/soak test, penetration audit, or restore drill has been completed. The number of passing tests is not a percentage of requirements fulfilled.
- Dependency warnings are recorded in logs rather than hidden to produce a passing report.

Follow [CONTRIBUTING](CONTRIBUTING.md) to refresh results. Do not carry a previous passing count into a new change description without running the checks.
