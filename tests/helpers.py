"""Shared test fixtures (no external services or secrets required)."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from keycloak_auth import KeycloakConfig, TokenValidator
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ISSUER = "http://localhost:8080/realms/support-tickets"
FIXED_CLOCK = 1_700_000_100.0  # tokens in tests are long-lived; keep checks stable


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_jwks() -> dict[str, Any]:
    return load_fixture("test_jwks.json")


def tokens() -> dict[str, str]:
    return load_fixture("tokens.json")


def auth_config(**overrides: Any) -> KeycloakConfig:
    values: dict[str, Any] = {
        "issuer": ISSUER,
        "jwks_uri": "http://127.0.0.1:9/protocol/openid-connect/certs",
        "audience": "ticket-service",
        "authorized_parties": ("ticket-service",),
        "required_roles": ("support-agent",),
    }
    values.update(overrides)
    return KeycloakConfig(**values)


def validator_with_static_jwks(**overrides: Any) -> TokenValidator:
    return TokenValidator(
        auth_config(**overrides),
        fetcher=lambda url, timeout: test_jwks(),
        clock=lambda: FIXED_CLOCK,
    )


class _JWKSHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps(self.server.payload).encode("utf-8")  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class StaticJWKSServer:
    """Tiny in-process JWKS endpoint for end-to-end API tests."""

    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _JWKSHandler)
        self.server.payload = test_jwks()  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/certs"

    def __enter__(self) -> "StaticJWKSServer":
        self.thread.start()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
