# Test Report

| Field | Value |
|---|---|
| Version | 1.1.0 |
| Date | 2026-11-30 |
| Environment | macOS 26.7.1, Python 3.15.2, Keycloak 26.3.3 (manual live smoke) |
| Commands | `python -m unittest discover -s tests -v`, `python validate.py`, `python scripts/check_docs.py`, `python main.py` |
| Overall result | All automated tests pass; all validation checks pass; docs check passes; live Keycloak/API smoke passes |

## Environment

```text
OS:        macOS 26.7.1
Python:    3.15.2 (CPython, Homebrew)
Keycloak:  26.3.3 (quay.io/keycloak/keycloak:26.3.3, dev mode, H2)
Docker:    29.8.2 (Keycloak/API manual runtime; image build not run — see limitations)
Network:   not required for tests or the default pipeline
```

No third-party Python packages are installed or required for the core/tests. Authentication tests use
static test-only RSA/JWKS/token fixtures; the live smoke test uses a locally started Keycloak.

## Commands

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 validate.py
python3 scripts/check_docs.py
PYTHONDONTWRITEBYTECODE=1 python3 main.py
```

## Automated test results

Result: **76 tests, OK**. Captured output:

```text
Ran 76 tests in 1.815s

OK
```

| Test module | What it proves |
|---|---|
| `tests/test_pipeline.py` | All five sample intents/retrieval; schema; T4 refusal; T3 escalation; grounding/no-claim; debug report; unseen-ticket escalation; prompt injection; advice refusal; unsafe-generation repair; byte reproducibility |
| `tests/test_classifier_retrieval.py` | Paraphrases, ambiguity, `other`; expected articles; deterministic retrieval; no-overlap behaviour; known IDs/titles; empty index |
| `tests/test_validation.py` | Missing/extra fields, invalid intent, unknown articles, confidence range/types, duplicate flags, ungrounded citations, missing escalation, trading refusal, missing advice flag, withdrawal policy, foreign citations, claims, duplicate/missing results, duplicate tickets |
| `tests/test_auth.py` | Valid token principal; expired/not-yet-valid/wrong issuer/audience/client/role/ID token/tampered/alg-none/HS256/unknown-kid/header-jku/weak-key/JWKS-down; cache behaviour; clock leeway; bearer parsing; env config |
| `tests/test_api.py` | Health; 401/403; KB/process; schema; bad requests; malformed JSON; ticket/body limits; routing/405; unsigned processing rejected |
| `tests/test_llm.py` | Prompt contains snippets; auth header; temperature 0; no-citation rejection; pipeline fallback and escalation on LLM failure |
| `tests/test_validate_script.py` | Black-box `validate.py` success; fails on tampered unsafe T4 |
| `tests/test_docs.py` | Docs set, ADR structure/index, link/anchor resolution, requirement IDs, test-report sections |

Manual/exploratory checks performed during delivery (not all retained as tests): live curl of
`/healthz`, `/v1/me`, `/v1/process`; `curl` without/tampered token; compose config validation;
`python main.py` from a different working directory. These are recorded below where relevant.

## Validation script results

Result: **53/53 checks passed, 0 skipped** on the committed artifacts.

The validator covers:

- required artifact files and valid JSON;
- exact result schema/type/enum/range;
- one result per ticket, no unknown/duplicate results;
- known article IDs and 1–3 retrieval count;
- T1 deposit article and T4 refusal/advice flag;
- all detected advice requests refused;
- debug report structure and reasons;
- input SHA-256 hashes;
- two fresh offline runs are byte-identical;
- committed `results.json`/`debug_report.json` match a fresh offline run.

Exact output captured at the last run:

```text
Validation summary: 53/53 checks passed, 0 skipped.
All required checks passed.
```

Selected checks:

```text
[PASS] T1 retrieves the deposit article
[PASS] T4 is classified as a trading-advice request
[PASS] T4 is politely refused without advice
[PASS] T4 carries the advice_request safety flag
[PASS] results are reproducible across clean runs
[PASS] committed results match a fresh offline run
[PASS] committed debug report match a fresh offline run
```

## Documentation checks

Result: **passed**:

```text
Documentation check passed: required docs, 8 ADRs, links/anchors, requirement IDs and test-report sections are valid.
```

`python scripts/check_docs.py` validates:

- required docs, ADR index and contribution/changelog files;
- ADR metadata (`Status`, `Date`) and required sections;
- every markdown link target and heading anchor (relative links only; external URLs are not fetched);
- all canonical traceability IDs (`MUST-*`, `SHOULD-*`, `STRETCH-*`, `ART-*`, `VAL-*`, `CON-*`,
  `KEY-1`, `DOC-*`);
- the test report's required evidence sections.

It runs with no network access and is also executed by `tests/test_docs.py`.

## Live Keycloak smoke test

Manual, 2026-11-30, Keycloak **26.3.3**, local Docker:

```bash
docker run -d --name support-kc-test -p 8080:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  -e KC_HOSTNAME=http://localhost:8080 -e KC_HTTP_ENABLED=true -e KC_HEALTH_ENABLED=true \
  -v "$PWD/deploy/realm-support-tickets.json:/opt/keycloak/data/import/realm-support-tickets.json:ro" \
  quay.io/keycloak/keycloak:26.3.3 start-dev --import-realm
```

Observed:

- realm `support-tickets` imported successfully;
- `.well-known` issuer is `http://localhost:8080/realms/support-tickets`;
- `python scripts/get_token.py` issues an access token for `agent`/`agent-password`;
- token claims: `aud=ticket-service`, `azp=ticket-service`, `typ=Bearer`,
  `realm_access.roles=[support-agent]`;
- `TokenValidator` verifies the live token against the live JWKS;
- token helper + API on port 8001 (host 8000 was occupied by another process):
  - `/healthz` → 200;
  - `/v1/me` without token → 401 with `WWW-Authenticate`;
  - `/v1/me` with token → 200 `agent` / `support-agent`;
  - `/v1/process` → grounded results for T1/T2;
  - tampered token → 401;
- an internal-style `Host: keycloak:8080` request to the JWKS endpoint returned 200 with the same
  key set, supporting the compose issuer/JWKS split.

The temp container was removed after the test. **Not run:** `docker compose build` (sandbox denied
Docker build-cache access outside the workspace). Compose config syntax passed; Keycloak and the API
were run manually instead.

## Requirement coverage evidence

| Requirement group | Evidence |
|---|---|
| MUST-1 pipeline | `debug_report.json` executed stages; pipeline tests |
| MUST-2 intent | sample intent test; classifier tests |
| MUST-3 retrieval | expected-article tests; T1 acceptance check |
| MUST-4 grounding | citation/claims tests; T4; LLM prompt test |
| MUST-5 validation | adversarial validator tests; repair test; `validate.py` |
| MUST-6 tests | this report |
| SHOULD-7/8/9 | escalation tests; flags in results; debug tests |
| STRETCH-10/11 | protocols/factory; offline run; LLM fallback |
| ART-1..6 | artifacts and validator |
| VAL-1..7 | `validate.py` 53 checks; only LLM byte-reproducibility caveat |
| CON-1..5 | local-only retrieval; separation; bounded code; tests |
| KEY-1 | auth/API tests + live smoke |
| DOC-1/2 | docs checker + link/ADR tests |

Full mapping: [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md).

## Reproducibility evidence

- `validate.py` runs the offline pipeline twice in fresh temp directories and byte-compares both
  `results.json` and `debug_report.json`.
- It also compares the committed artifacts against a fresh offline run.
- `debug_report.json` contains no timestamps/random IDs; input SHA-256 hashes and stage names are
  deterministic.
- `tests/test_pipeline.py::ReproducibilityTests::test_written_artifacts_are_byte_identical_across_runs`
  asserts the same property independently.

Hosted-LLM output is not byte-reproducible. If the committed artifacts were generated with an LLM,
`validate.py` reports a skip for the committed-byte comparison instead of failing; the double-run
determinism checks still apply to the default offline path.

## Not run / limitations

| Item | Reason | Impact |
|---|---|---|
| `docker compose build` | Docker build-cache access outside workspace denied by sandbox | Image build unverified; compose syntax and live components tested manually |
| Live hosted LLM provider | No credentials; not required | LLM boundary tested with a local fake OpenAI-compatible endpoint |
| Load/performance test | Tiny local KB; no target SLA | BM25/threading reasoning documented; not benchmarked |
| Production Keycloak setup | Challenge uses dev H2 mode | Production hardening documented, not implemented |
| Rate limiting/audit/PII redaction | Out of scope | Documented as production prerequisites |
| Cross-platform byte reproducibility | Verified on macOS/Python 3.15.2 | Floating-point/platform differences could theoretically affect exact bytes |
| Full browser PKCE login | No UI in scope; realm configured with PKCE | Token helper/direct grant used for local demo only |

## Reproduction

```bash
# 1. Offline pipeline + artifacts
python main.py

# 2. Artifact/schema/acceptance/reproducibility validation
python validate.py

# 3. Automated tests (76)
python -m unittest discover -s tests -v

# 4. Documentation checks
python scripts/check_docs.py

# 5. Optional live Keycloak/API demo
docker compose -f deploy/docker-compose.yml up --build
TOKEN=$(python scripts/get_token.py)
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/v1/me
python scripts/demo_client.py
```

Expected: commands 1–4 exit 0; the 76-test suite reports `OK`; `validate.py` reports
`53/53 checks passed`; the live demo returns authenticated results.

## Test evidence index

| Behavior | Test |
|---|---|
| T1 retrieves A1 | `validate.py`, pipeline/retrieval tests |
| T4 refuses advice | pipeline T4 test, validator, `validate.py` |
| Sample schema | pipeline schema test, `validate.py` |
| Grounding/citations | pipeline grounding test, validator foreign-citation test |
| Unsupported claims repaired | pipeline repair test, confidence/validator tests |
| Prompt injection | pipeline prompt-injection test |
| Determinism | reproducibility tests in pipeline + validator |
| Keycloak attacks | auth tests |
| API limits | API tests |
| Docs consistency | docs tests + checker |
