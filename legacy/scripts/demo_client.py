#!/usr/bin/env python3
"""Live demo: obtain a Keycloak token and call the protected support API."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.get_token import (  # noqa: E402
    DEFAULT_CLIENT,
    DEFAULT_KEYCLOAK_URL,
    DEFAULT_PASSWORD,
    DEFAULT_REALM,
    DEFAULT_USER,
    fetch_token,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Call the Keycloak-protected support API.")
    parser.add_argument("--api-url", default=os.environ.get("API_URL", "http://localhost:8000"))
    parser.add_argument("--keycloak-url", default=DEFAULT_KEYCLOAK_URL)
    parser.add_argument("--realm", default=DEFAULT_REALM)
    parser.add_argument("--client-id", default=DEFAULT_CLIENT)
    parser.add_argument("--username", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--tickets", type=Path, default=ROOT / "tickets.json")
    parser.add_argument("--limit", type=int, default=5)
    return parser.parse_args(argv)


def call_api(base: str, method: str, path: str, *, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        base.rstrip("/") + path,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8")
        finally:
            exc.close()
        raise RuntimeError(f"API returned HTTP {exc.code}: {detail[:500]}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"API is not reachable at {base}") from exc


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        token = fetch_token(
            keycloak_url=args.keycloak_url,
            realm=args.realm,
            client_id=args.client_id,
            username=args.username,
            password=args.password,
        )["access_token"]
        tickets = json.loads(args.tickets.read_text(encoding="utf-8"))[: args.limit]
        me = call_api(args.api_url, "GET", "/v1/me", token=token)
        print(f"Authenticated as: {me['principal']['username']} (roles: {', '.join(me['principal']['roles'])})")
        response = call_api(args.api_url, "POST", "/v1/process", token=token, body={"tickets": tickets})
    except (RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(response["summary"], indent=2))
    for result in response["results"]:
        esc = "ESCALATE" if result["needs_human_escalation"] else "auto"
        print(
            f"\n{result['ticket_id']}  {result['intent']}  "
            f"confidence={result['confidence']:.3f}  {esc}  articles={','.join(result['retrieved_articles'])}"
        )
        print(result["reply_draft"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
