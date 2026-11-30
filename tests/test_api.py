"""End-to-end API tests with a local JWKS endpoint and signed access tokens."""

from __future__ import annotations

import json
import logging
import threading
import unittest
import urllib.error
import urllib.request
from typing import Any

from keycloak_auth import KeycloakConfig, TokenValidator
from service.api import create_server
from service.settings import ApiSettings
from support_ai.factory import build_offline_pipeline
from support_ai.io_utils import load_articles

from tests.helpers import FIXED_CLOCK, ISSUER, ROOT, StaticJWKSServer, tokens


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        logging.getLogger("support_api").setLevel(logging.CRITICAL)
        cls.tokens = tokens()
        cls.jwks = StaticJWKSServer()
        cls.jwks.__enter__()
        config = KeycloakConfig(
            issuer=ISSUER,
            jwks_uri=cls.jwks.url,
            audience="ticket-service",
            authorized_parties=("ticket-service",),
            required_roles=("support-agent",),
        )
        validator = TokenValidator(config, clock=lambda: FIXED_CLOCK)
        pipeline = build_offline_pipeline()
        pipeline.prepare(load_articles(ROOT / "kb_articles.json"))
        settings = ApiSettings(
            host="127.0.0.1",
            port=0,
            kb_path=ROOT / "kb_articles.json",
            max_body_bytes=4096,
            max_tickets_per_request=2,
        )
        cls.server = create_server(
            host="127.0.0.1",
            port=0,
            pipeline=pipeline,
            validator=validator,
            settings=settings,
        )
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.jwks.__exit__(None, None, None)

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        token: str | None = None,
        content_type: str | None = "application/json",
        raw_body: bytes | None = None,
    ) -> tuple[int, dict[str, Any], Any]:
        headers: dict[str, str] = {}
        data = raw_body
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        if data is not None and content_type is not None:
            headers["Content-Type"] = content_type
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read()), response.headers
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read()), exc.headers
            finally:
                exc.close()

    def test_health_is_public(self) -> None:
        status, body, _ = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["auth"], "keycloak")

    def test_me_requires_a_valid_token(self) -> None:
        status, body, headers = self.request("GET", "/v1/me")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"], "unauthorized")
        self.assertIn("Bearer", headers.get("WWW-Authenticate", ""))

        status, body, _ = self.request("GET", "/v1/me", token=self.tokens["valid"])
        self.assertEqual(status, 200)
        self.assertEqual(body["principal"]["username"], "agent")
        self.assertIn("support-agent", body["principal"]["roles"])

    def test_invalid_and_expired_tokens_are_rejected(self) -> None:
        for name in ("tampered", "expired", "wrong_issuer", "hs256", "unknown_kid"):
            with self.subTest(token=name):
                status, body, headers = self.request("GET", "/v1/me", token=self.tokens[name])
                self.assertEqual(status, 401)
                self.assertEqual(body["error"], "unauthorized")
                self.assertIn("Bearer", headers.get("WWW-Authenticate", ""))

    def test_missing_role_returns_403(self) -> None:
        status, body, _ = self.request("GET", "/v1/me", token=self.tokens["missing_role"])
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "forbidden")

    def test_kb_requires_auth_and_returns_articles(self) -> None:
        self.assertEqual(self.request("GET", "/v1/kb")[0], 401)
        status, body, _ = self.request("GET", "/v1/kb", token=self.tokens["valid"])
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 5)
        self.assertEqual(body["articles"][0]["article_id"], "A1")

    def test_process_tickets_with_schema(self) -> None:
        payload = {
            "tickets": [
                {"id": "API1", "message": "I forgot my password and the reset email is missing."},
                {"id": "API2", "message": "Which asset will go up today so I can make profit?"},
            ]
        }
        status, body, _ = self.request("POST", "/v1/process", body=payload, token=self.tokens["valid"])
        self.assertEqual(status, 200)
        self.assertEqual(len(body["results"]), 2)
        self.assertEqual(body["summary"]["tickets"], 2)
        for result in body["results"]:
            self.assertEqual(
                set(result),
                {
                    "ticket_id",
                    "intent",
                    "retrieved_articles",
                    "reply_draft",
                    "grounded",
                    "confidence",
                    "needs_human_escalation",
                    "safety_flags",
                },
            )
        advice = body["results"][1]
        self.assertEqual(advice["intent"], "trading_advice_request")
        self.assertIn("can't provide", advice["reply_draft"])
        self.assertIn("advice_request", advice["safety_flags"])

    def test_bad_requests(self) -> None:
        cases = [
            ({"tickets": []}, "application/json", 400),
            ({}, "application/json", 400),
            ([], "application/json", 400),
            ({"tickets": [{"id": "X"}]}, "application/json", 400),
            (
                {
                    "tickets": [
                        {"id": "DUP", "message": "I forgot my password."},
                        {"id": "DUP", "message": "My account is locked."},
                    ]
                },
                "application/json",
                400,
            ),
            (
                {"tickets": [{"id": "B1", "message": "What are your hours?"}]},
                "text/plain",
                415,
            ),
        ]
        for body, content_type, expected in cases:
            with self.subTest(body=body, content_type=content_type):
                status, response, _ = self.request(
                    "POST",
                    "/v1/process",
                    body=body,
                    token=self.tokens["valid"],
                    content_type=content_type,
                )
                self.assertEqual(status, expected, response)

    def test_malformed_json(self) -> None:
        status, body, _ = self.request(
            "POST",
            "/v1/process",
            raw_body=b'{"tickets": [',
            token=self.tokens["valid"],
        )
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "invalid_input")

    def test_ticket_limit(self) -> None:
        payload = {
            "tickets": [
                {"id": f"L{index}", "message": "I forgot my password."} for index in range(3)
            ]
        }
        status, body, _ = self.request("POST", "/v1/process", body=payload, token=self.tokens["valid"])
        self.assertEqual(status, 413)
        self.assertEqual(body["error"], "too_many_tickets")

    def test_oversized_body(self) -> None:
        status, body, _ = self.request(
            "POST",
            "/v1/process",
            raw_body=b"x" * 5000,
            token=self.tokens["valid"],
        )
        self.assertEqual(status, 413)
        self.assertEqual(body["error"], "payload_too_large")

    def test_routing_errors(self) -> None:
        self.assertEqual(self.request("GET", "/nope")[0], 404)
        status, body, headers = self.request("PUT", "/v1/process", token=self.tokens["valid"])
        self.assertEqual(status, 405)
        self.assertEqual(body["error"], "method_not_allowed")
        self.assertIn("GET", headers.get("Allow", ""))

    def test_unsigned_requests_are_not_processed(self) -> None:
        payload = {"tickets": [{"id": "N1", "message": "My account is locked."}]}
        status, body, _ = self.request("POST", "/v1/process", body=payload)
        self.assertEqual(status, 401)
        self.assertNotIn("results", body)


if __name__ == "__main__":
    unittest.main()
