# Running and operating the service

[Quick start and demo credentials](../README.md) · [Contracts](CONTRACTS.md) · [Testing](TESTING.md)

## Minimal evaluation without services

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --mode offline
python validate.py
```

Run commands from the repository root. Once dependencies are installed, the CLI needs no Docker, Keycloak, network connection, or secret. Default paths are relative to the repository, not the current working directory. For an isolated run:

```bash
python main.py --mode offline --data-dir tests/fixtures --output-dir /tmp/support-results --cache /tmp/support-cache.sqlite3
```

Check schema and ID uniqueness before updating input files. Invalid input fails the batch before replacing artifacts. Each JSON replacement is atomic, but the two files do not share a transaction. If a crash occurs between replacements, rerun the CLI and validation.

## Web and identity

```bash
docker compose up --build -d
docker compose ps
docker compose logs --tail=100 app keycloak
```

Addresses: [application](http://localhost:8000), [Keycloak](http://localhost:18080), [Mailpit](http://localhost:18025). Ports are published on loopback only. Wait for Keycloak health before signing in. Mailpit captures local email; messages are not delivered to a real mailbox.

Registration: Create an account → email address → Mailpit message → verification → password setup → sign-in. New users receive only the customer role. An administrator assigns support access; a customer request cannot select that role. Demo support credentials: `agent@example.test` / `Local-agent-2026!`. These are local demonstration credentials; see the limitations in README.

Support workflow: open the ticket → inspect intent, retrieved snippets, and sources → compare the draft with the question → edit if needed → publish. A warning alone establishes neither correctness nor an error: the agent checks the source. Do not add assumed account diagnoses, refund deadlines, or market predictions. Escalation is a signal for the agent; there is no external helpdesk integration.

For native web development, use the README commands. Do not run the native and Docker applications on port 8000 simultaneously. Sessions expire after at most 15 minutes; signing in again is expected because refresh-token flow is not implemented. Removing an IdP role does not immediately revoke an existing application session.

## Configuration

| Setting | Value / behavior |
|---|---|
| `SUPPORT_DATABASE` | Native default: `.runtime/support.sqlite3`; Compose uses the `support-data` volume |
| `APP_BASE_URL` | External application origin; default `http://localhost:8000` |
| `OIDC_ISSUER` | Public issuer; default `http://localhost:18080/realms/support` |
| `OIDC_INTERNAL_ISSUER` | Matches the public address natively; Compose reaches Keycloak through its internal network |
| `OIDC_CLIENT_SECRET` | Must match the IdP's `support-web` client |
| `SUPPORT_LLM_MODEL` | Empty: offline; configured: SDK + fallback |
| Provider credentials | The chosen LiteLLM provider's standard environment variables, server-side only |

Native Python does not load `.env` automatically: export variables in the shell. Compose receives them according to [compose.yaml](../compose.yaml) and [.env.example](../.env.example). The `support-web` client ID is set in code, not a separate environment variable. Keep secrets out of evidence, screenshots, and Git. HTTPS requires consistent base URL, issuer, and redirect URIs; changing the cookie flag alone is insufficient.

The SDK sends ticket text and snippets to the configured provider. Use `--mode offline` when ticket data must remain local. Tests use no credentials. An SDK test does not establish an arbitrary model's compatibility with strict JSON schema.

## Updating the KB and cache

The CLI loads files on every invocation; the web application loads them at startup. Restart the application after KB changes. KB content hashes and actual retrieved context are part of the cache key. Prompt/policy changes require reviewing versions in [pipeline.py](../ticket_service/pipeline.py) and [generation.py](../ticket_service/generation.py), updating tests, and revising ADRs when contracts change.

Fallbacks are cached too. After resolving a provider failure, run `python main.py --refresh-cache` or select Retry in the support UI. Retry bypasses cache reads and stores the new validated candidate under the same key; it does not delete the entry beforehand. One customer's private cache is not reused by another. There is no automatic TTL or size-cleanup policy; long-term use requires designing one.

A realm is imported when created. Editing realm JSON does not migrate an existing realm; apply changes through a verified administrative procedure. Do not delete a volume just to apply settings to existing user data.

## Diagnosis and recovery

| Symptom | Check / action |
|---|---|
| Sign-in unavailable | `docker compose ps`, Keycloak logs; issuer, hostname, redirect, client secret |
| Missing email | Mailpit UI, SMTP address in the realm, Mailpit status; real SMTP delivery is not used |
| 401 after some time | Sign in again; application sessions are limited by token expiry and 15 minutes |
| Ticket generation_failed | Check the application, then explicitly Retry; interrupted jobs are not replayed automatically at startup |
| Model configured but draft is offline | Support debug `generation_mode`/`fallback_reason`; model, credential, schema support, timeout. Provider diagnostics are intentionally withheld from customers |
| 409 on publication | Reload current status/version; do not resubmit the stale version |
| 422 on publication | Check text/policy; acknowledgment cannot bypass the unsafe-claim block |
| SQLite locked / growing queue | Keep one application worker; evaluate load and a move to a durable queue or another database |

`/health` checks basic process availability only. Uvicorn access logging is disabled; ticket content and tokens should not be added to ordinary logs. Queue metrics, tracing, alerts, and retention are not implemented.

For a consistent backup, stop the application, back up SQLite through its backup API (for example, `sqlite3 ... '.backup ...'`), and preserve `.runtime/session.key`; alternatively, snapshot the entire volume while stopped. Do not copy only the main file of a live WAL database while ignoring the WAL. Back up the Keycloak volume separately according to its storage mode. Restrict access to backups: ticket text and replies are not encrypted by the application, and the session key is stored beside the database.

Test restoration on a separate instance, checking schema version, sign-in, and ticket/run/reply integrity. No disaster-recovery drill has yet been performed. `docker compose down -v` deletes data and must not be used for a routine stop; `docker compose down` preserves volumes. Multiple workers, production IdP/SMTP, TLS, secrets, redundancy, rate limiting, and cost controls require separate implementation; this runbook does not establish their readiness.
