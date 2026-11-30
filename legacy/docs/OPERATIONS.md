# Operations Runbook

| Field | Value |
|---|---|
| Audience | Operator, on-call engineer, release manager |
| Version | 1.1.0 |
| Scope | Local/compose deployment, configuration, health, troubleshooting, production migration |
| Related | [Security](SECURITY_AUTH.md), [ADR-0008](adr/0008-stdlib-http-api.md), [Test report](TEST_REPORT.md) |

## 1. Topology

```text
Browser/CLI ── OIDC ──> Keycloak :8080 (realm support-tickets)
     │
     └── Bearer ──────> API :8000 (stdlib ThreadingHTTPServer)
                           ├── validates JWKS (internal: keycloak:8080)
                           ├── in-memory KB index (kb_articles.json)
                           └── optional LLM endpoint (only if configured)
```

- **CLI** (`python main.py`) is an offline operator tool and is not exposed on the network.
- **API** is stateless; it does not persist tickets/replies.
- **Keycloak** is the only stateful service. In dev it uses an H2 database inside the container; for
  production use a managed database.
- **Optional LLM** is outbound only; no data is sent unless `LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL`
  are set and the generator is selected.

## 2. Prerequisites

- Python 3.11+ for CLI/tests (no packages).
- Docker + Docker Compose for the auth demo.
- Free ports: `8080` (Keycloak), `8000` (API) by default. Override the API host port with
  `API_PUBLISH_PORT`; keep Keycloak at `8080` because the realm issuer is configured for it.

## 3. Offline operation

```bash
python main.py --tickets tickets.json --kb kb_articles.json \
  --results results.json --debug debug_report.json
python validate.py
```

Exit codes:

| Code | Meaning |
|---|---|
| 0 | Pipeline/validation succeeded |
| 1 | `validate.py` found a problem |
| 2 | Input, config, generator or pipeline failure |

Artifacts are written atomically. `results.json` and `debug_report.json` are deterministic; do not
hand-edit them — regenerate with `python main.py`.

## 4. Compose deployment

```bash
docker compose -f deploy/docker-compose.yml up --build
docker compose -f deploy/docker-compose.yml ps
docker compose -f deploy/docker-compose.yml logs -f api
```

Services:

| Service | Container port | Host port | Health |
|---|---|---|---|
| `keycloak` | 8080 | 8080 | management port 9000 via compose health check |
| `api` | 8000 | 8000 (or `API_PUBLISH_PORT`) | `GET /healthz` |

The Keycloak realm is imported from `deploy/realm-support-tickets.json`. Dev credentials:
`admin`/`admin` (console) and `agent`/`agent-password` (support user). **Never use these outside a
local machine.**

> **Environment limitation:** the compose configuration was syntax-validated and Keycloak/API were
> run and smoke-tested manually, but `docker compose build` itself could not be executed in the
> sandbox because Docker build-cache access outside the workspace was denied. See the test report.

### Configuration

| Variable | Default | Notes |
|---|---|---|
| `API_HOST` | `127.0.0.1` | use `0.0.0.0` inside a container |
| `API_PORT` | `8000` | |
| `API_PUBLISH_PORT` | `8000` | compose host mapping only |
| `KB_PATH` | `./kb_articles.json` | read once at startup |
| `MAX_BODY_BYTES` | `262144` | 256 KiB |
| `MAX_TICKETS_PER_REQUEST` | `50` | 1–500 |
| `KEYCLOAK_ISSUER` | required | public token issuer |
| `KEYCLOAK_JWKS_URI` | issuer + certs | may be internal |
| `KEYCLOAK_AUDIENCE` | `ticket-service` | |
| `KEYCLOAK_AUTHORIZED_PARTIES` | `ticket-service` | `azp` allow-list |
| `KEYCLOAK_REQUIRED_ROLE(S)` | none | comma-separated; any one required |
| `KEYCLOAK_LEEWAY_SECONDS` | `30` | clock skew |
| `KEYCLOAK_JWKS_CACHE_SECONDS` | `300` | key cache |
| `KEYCLOAK_HTTP_TIMEOUT_SECONDS` | `5` | JWKS fetch timeout |
| `GENERATOR` | `auto` | `auto`/`template`/`llm` |
| `AUTH_DISABLED` | `false` | **local-only bypass; never deploy enabled** |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | — | optional generator |

## 5. Health and smoke tests

```bash
curl -fsS http://localhost:8000/healthz

TOKEN=$(python scripts/get_token.py)
curl -fsS -H "Authorization: Bearer $TOKEN" http://localhost:8000/v1/me
curl -fsS -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/v1/kb | head
python scripts/demo_client.py
```

Expected:

- `/healthz` → 200 `{"status":"ok","auth":"keycloak"}`
- `/v1/me` without token → 401 with `WWW-Authenticate`
- `/v1/me` with a `support-agent` token → 200 principal
- process endpoint → validated results

Record the Keycloak version and issuer in any incident ticket.

## 6. Failure runbook

| Symptom | Likely cause | Checks | Action |
|---|---|---|---|
| API startup exits 2 | missing/invalid env or KB | logs; `KB_PATH`; `KEYCLOAK_ISSUER` | fix config; ensure KB readable |
| API 401 on every request | wrong issuer/audience, expired token, JWKS mismatch | `TOKEN`, issuer, `KEYCLOAK_JWKS_URI`, Keycloak logs | align config; obtain fresh token |
| API 403 | token lacks `support-agent` | `/v1/me` roles? Keycloak user roles | grant role; re-login |
| API 503 auth unavailable | Keycloak down or JWKS URL wrong/unreachable | `curl $KEYCLOAK_JWKS_URI` from API container | restore Keycloak/DNS; fail closed is intentional |
| 401 after key rotation | JWKS cache/key mismatch | token `kid`, Keycloak keys | cache refresh is automatic once; retry; restart API if stale |
| `Address already in use` | port 8000 occupied | `lsof -i :8000` | `API_PUBLISH_PORT=18000` or free port |
| All tickets escalate | KB not indexed or no lexical overlap | `debug_report` retrieval scores | check KB path/content, retrieval rules |
| Reply says “couldn't find…” | ungrounded / generator failed | debug attempts | inspect LLM health or add KB/rule coverage |
| Validation fails before write | unsafe/unsupported draft escaped repair | logs; debug attempt | treat as incident; inspect validator gaps |
| Keycloak unhealthy | startup/import/health port | `docker logs`, port 9000, realm JSON | wait for full startup; fix realm/DB |

## 7. Logging and data handling

- API logs: request line, status, auth failure code; **never** Authorization headers or bodies.
- CLI writes artifacts; `debug_report.json` contains ticket text and reply drafts. Treat it as
  confidential customer data, restrict access and delete per retention policy.
- The API does not persist ticket data. If audit retention is required, add an explicit sink; do not
  silently enable filesystem debug writes.
- Logs from a reverse proxy must be configured not to capture Authorization headers.

## 8. Scaling and capacity

- One process serializes pipeline execution with a lock; it is ample for low-volume support drafting.
- Scale by running multiple API replicas behind a load balancer. Each replica builds the KB index at
  startup and caches JWKS; no shared state is required.
- Keycloak should be clustered/managed for production; the dev H2 setup is single-node.
- For a large KB, replace BM25 with an external index/search service; keep the `Retriever` contract.
- For sustained LLM traffic, add a queue/timeout budget; the current request path is synchronous.

## 9. Backup and recovery

- API: stateless; redeploy from image/config. No backup needed.
- Keycloak: back up the production database and realm export; retain client secrets/keys separately.
- KB: version-controlled in Git (`kb_articles.json`); roll back with the deployment.
- Artifacts: generated and reproducible; do not treat as source of truth.

## Production migration

`http.server` is not a production web server (see Python docs and [ADR-0008](adr/0008-stdlib-http-api.md)).
Migrate before handling real customer traffic:

1. Wrap the same handler logic in FastAPI/Uvicorn (or another ASGI server) behind TLS ingress.
2. Add gateway rate limits, request timeouts, and per-subject quotas.
3. Replace the hand-rolled token verifier with a maintained OIDC/JWT library while preserving claim
   and role checks.
4. Replace the public direct-access-grant client with browser PKCE + confidential BFF/service clients.
5. Add structured audit logging, PII redaction, retention/deletion, and monitoring.
6. Use a managed Keycloak database, backups, MFA, and secret management.
7. Add negative caching/refresh throttling for unknown `kid` values.
8. Run `docker compose build`/image scanning in CI; add deployment smoke tests.

## 11. Verification checklist for a release

- [ ] `python main.py` and `python validate.py` pass.
- [ ] `python -m unittest discover -s tests` passes.
- [ ] `python scripts/check_docs.py` passes.
- [ ] Artifacts regenerated and committed if behaviour changed.
- [ ] Keycloak realm/version and issuer match the deployment config.
- [ ] `/healthz` and `/v1/me` smoke tests pass.
- [ ] Secret scan confirms no `.env`, tokens, or production credentials in the diff.
- [ ] [TEST_REPORT.md](TEST_REPORT.md) updated with the release result.
