# External documentation: facts and engineering inferences

Sources were checked during documentation on 2026-11-30. Environment versions are recorded in evidence and requirements.txt; latest documentation pages can change. These pages do not provide help-center knowledge for ticket replies. The table paraphrases the sources and separates their statements from project-specific inferences.

| Source | What it describes | Our inference / ADR | Implementation and verification |
|---|---|---|---|
| [LiteLLM SDK](https://docs.litellm.ai/docs/python_sdk) | The SDK is imported into an application and provides a unified model-call interface | A separate proxy is optional for one backend; selecting the SDK is our ADR-04 decision | generation.LiteLLMGenerator; a mock-response test of the actual SDK |
| [Structured outputs](https://docs.litellm.ai/docs/completion/json_mode) | response_format and JSON-schema support depend on the model/provider | Validate responses locally; structural validity does not establish factual correctness | ModelCandidate + policy; malformed/unsafe-output tests |
| [Keycloak OIDC endpoints](https://www.keycloak.org/securing-apps/oidc-layers) | Discovery, token, certificate, introspection, and standard OIDC endpoints | Bind identity to a known issuer and keep access decisions in the application | auth.py; issuer/audience/nonce/expiry/replay tests |
| [Keycloak hostname](https://www.keycloak.org/server/hostname) | Frontchannel and internal backchannel addresses can differ | Docker DNS is no reason to disable issuer validation | compose.yaml + Settings; earlier browser check of container login, outside offline pytest |
| [Keycloak administration](https://www.keycloak.org/docs/latest/server_admin/) | Self-registration, verification, and default roles | Customer registration must not grant support; explicitly configure the default-role composite | infra/realm.json; test_self_registration_has_customer_only_default_role |
| [SQLite WAL](https://sqlite.org/wal.html) | Readers and a writer can operate concurrently; writer/shared-memory restrictions still apply | WAL supports this local store but does not justify replicas without redesign | cache.py; lifecycle/idempotency/compare-and-set tests, without load-test evidence |
| [FastAPI templates](https://fastapi.tiangolo.com/advanced/templates/) | Jinja2Templates and server-rendered responses | A small portal can avoid a separate frontend build: ADR-09 is our choice, not universal guidance from the source | templates + web.py; escaping/headers tests and browser QA from the previous stage |

## Working with sources

When updating a dependency, first read documentation for the installed version and its release notes. Then verify the local adapter rather than copying a complete example. A successful mock of our own wrapper previously missed an incompatible SDK convenience method, which led to adding a transport-level test of the real Authlib client.

A URL, access date, or fresh lockfile alone does not prove successful deployment. Reports should distinguish what was read, implemented, automatically checked, manually checked, and left unverified.
