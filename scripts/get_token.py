#!/usr/bin/env python3
"""Obtain a Keycloak access token for local API testing (development only).

Prints the access token to stdout so it can be captured by a shell:

    TOKEN=$(python scripts/get_token.py)

Credentials default to the seeded development realm user. Never use the
default account or direct-access grants in production; prefer browser PKCE or
a confidential client with short-lived tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_KEYCLOAK_URL = os.environ.get("KEYCLOAK_URL", "http://localhost:8080")
DEFAULT_REALM = os.environ.get("KEYCLOAK_REALM", "support-tickets")
DEFAULT_CLIENT = os.environ.get("KEYCLOAK_CLIENT_ID", "ticket-service")
DEFAULT_USER = os.environ.get("KEYCLOAK_USERNAME", "agent")
DEFAULT_PASSWORD = os.environ.get("KEYCLOAK_PASSWORD", "agent-password")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch a Keycloak access token (dev only).")
    parser.add_argument("--keycloak-url", default=DEFAULT_KEYCLOAK_URL)
    parser.add_argument("--realm", default=DEFAULT_REALM)
    parser.add_argument("--client-id", default=DEFAULT_CLIENT)
    parser.add_argument("--username", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--json", action="store_true", help="print token metadata instead of the raw token")
    return parser.parse_args(argv)


def fetch_token(
    *,
    keycloak_url: str,
    realm: str,
    client_id: str,
    username: str,
    password: str,
    timeout: float = 15.0,
) -> dict:
    token_url = f"{keycloak_url.rstrip('/')}/realms/{urllib.parse.quote(realm)}/protocol/openid-connect/token"
    body = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": client_id,
            "username": username,
            "password": password,
            "scope": "openid profile email",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        token_url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            error_payload = json.loads(exc.read().decode("utf-8"))
            detail = error_payload.get("error_description") or error_payload.get("error") or ""
        except Exception:
            pass
        finally:
            exc.close()
        raise RuntimeError(f"Keycloak token request failed (HTTP {exc.code}){': ' + detail if detail else ''}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Keycloak is not reachable at {keycloak_url}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Keycloak returned a non-JSON token response") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("access_token"), str):
        raise RuntimeError("Keycloak returned an unexpected token response")
    return payload


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        payload = fetch_token(
            keycloak_url=args.keycloak_url,
            realm=args.realm,
            client_id=args.client_id,
            username=args.username,
            password=args.password,
        )
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(
            json.dumps(
                {
                    "token_type": payload.get("token_type"),
                    "expires_in": payload.get("expires_in"),
                    "refresh_expires_in": payload.get("refresh_expires_in"),
                    "scope": payload.get("scope"),
                    "access_token_preview": payload["access_token"][:24] + "...",
                },
                indent=2,
            )
        )
    else:
        print(payload["access_token"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
