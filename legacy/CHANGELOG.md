# Changelog

All notable changes are documented here. The format follows Keep a Changelog and the project uses
semantic versioning for the pipeline/API contract.

## [1.1.0] — 2026-11-30

### Added

- Full documentation set under `docs/`:
  - architecture rationale from developer and system-designer perspectives, diagrams, alternatives,
    failure modes, standards-derived constraints;
  - eight Architecture Decision Records with context, decision, consequences and verification;
  - requirements traceability/comparison matrix;
  - test report with environment, commands, results and known gaps;
  - security/authentication design and threat model;
  - development guide and operations runbook;
  - documentation hub with workflow and maintenance rules.
- `CONTRIBUTING.md`, `CHANGELOG.md`.
- `scripts/check_docs.py` and `tests/test_docs.py` for documentation-as-code validation (required
  docs, ADR structure/status/index, links/anchors, requirement IDs, test-report sections).
- Keycloak integration (realm, role, audience mapper, protected API, JWT/JWKS verifier, live smoke
  evidence).
- Automation and service supporting files (`service/`, `keycloak_auth/`, `deploy/`, `scripts/`).

### Changed

- Documentation now requires traceability, test-report evidence and a docs check before merge.
- README links the documentation hub and records the final verification commands.

### Known limitations

- Docker image build was not executed in the sandbox; compose syntax was validated and Keycloak/API
  were smoke-tested manually.
- Hosted-LLM path is tested against a fake OpenAI-compatible endpoint, not a live provider.
- Production hardening (ASGI, rate limiting, audit, PII redaction, production Keycloak) is documented
  but out of scope.

## [1.0.0] — 2026-11-30

### Added

- Offline-first ticket pipeline with explicit stages.
- Rule-based classifier, deterministic BM25 retrieval, grounded template generation, optional LLM
  adapter, confidence/safety flags, validation gate, deterministic debug report.
- CLI (`python main.py`), standalone validator (`python validate.py`), unit/integration tests.
- Sample inputs and generated artifacts (`tickets.json`, `kb_articles.json`, `results.json`,
  `debug_report.json`).
- Keycloak-protected HTTP API, realm export, Dockerfile/compose, token helper and demo client.
