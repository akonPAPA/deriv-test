"""Keycloak token verification tests using static, test-only signing material."""

from __future__ import annotations

import base64
import json
import os
import unittest
from unittest import mock

from keycloak_auth import AuthError, KeycloakConfig, TokenValidator, extract_bearer_token
from keycloak_auth.config import ConfigError
from keycloak_auth.jwks import JWKSCache

from tests.helpers import (
    FIXED_CLOCK,
    ISSUER,
    auth_config,
    test_jwks,
    tokens,
    validator_with_static_jwks,
)


class TokenValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tokens = tokens()
        self.validator = validator_with_static_jwks()

    def test_valid_token_returns_principal(self) -> None:
        principal = self.validator.validate_token(self.tokens["valid"])
        self.assertEqual(principal.username, "agent")
        self.assertEqual(principal.client_id, "ticket-service")
        self.assertIn("support-agent", principal.roles)
        self.assertEqual(principal.expires_at, 4102444800)
        self.assertEqual(principal.public()["subject"], principal.subject)

    def test_invalid_tokens_are_rejected(self) -> None:
        expected = {
            "expired": ("invalid_token", 401),
            "wrong_issuer": ("invalid_token", 401),
            "wrong_audience": ("invalid_token", 401),
            "wrong_client": ("invalid_token", 401),
            "not_yet_valid": ("invalid_token", 401),
            "tampered": ("invalid_token", 401),
            "unknown_kid": ("invalid_token", 401),
            "id_token": ("invalid_token", 401),
            "missing_exp": ("invalid_token", 401),
            "alg_none": ("invalid_token", 401),
            "hs256": ("invalid_token", 401),
            "missing_role": ("insufficient_scope", 403),
        }
        for name, token in self.tokens.items():
            if name == "valid":
                continue
            with self.subTest(token=name):
                with self.assertRaises(AuthError) as caught:
                    self.validator.validate_token(token)
                self.assertEqual(caught.exception.code, expected[name][0])
                self.assertEqual(caught.exception.status, expected[name][1])

    def test_cache_avoids_refetching_known_key(self) -> None:
        calls = {"count": 0}

        def fetch(url: str, timeout: float) -> dict:
            calls["count"] += 1
            return test_jwks()

        validator = TokenValidator(auth_config(), fetcher=fetch, clock=lambda: FIXED_CLOCK)
        validator.validate_token(self.tokens["valid"])
        validator.validate_token(self.tokens["valid"])
        self.assertEqual(calls["count"], 1)
        with self.assertRaises(AuthError):
            validator.validate_token(self.tokens["unknown_kid"])
        self.assertEqual(calls["count"], 2)

    def test_jwks_unavailable_fails_closed(self) -> None:
        def failing_fetch(url: str, timeout: float) -> dict:
            raise OSError("connection refused")

        validator = TokenValidator(auth_config(), fetcher=failing_fetch, clock=lambda: FIXED_CLOCK)
        with self.assertRaises(AuthError) as caught:
            validator.validate_token(self.tokens["valid"])
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.code, "auth_unavailable")

    def test_weak_keys_are_rejected(self) -> None:
        weak = {
            "keys": [
                {
                    "kty": "RSA",
                    "kid": "weak",
                    "alg": "RS256",
                    "use": "sig",
                    "n": base64.urlsafe_b64encode(
                        ((1 << 1023) | 1).to_bytes(128, "big")
                    ).decode().rstrip("="),
                    "e": "AQAB",
                }
            ]
        }
        validator = TokenValidator(
            auth_config(), fetcher=lambda url, timeout: weak, clock=lambda: FIXED_CLOCK
        )
        with self.assertRaises(AuthError) as caught:
            validator.validate_token(self.tokens["valid"])
        self.assertEqual(caught.exception.status, 503)

    def test_header_key_urls_are_rejected(self) -> None:
        header = base64.urlsafe_b64encode(
            json.dumps({"alg": "RS256", "typ": "JWT", "kid": "test-key-1", "jku": "https://evil/x"}).encode()
        ).decode().rstrip("=")
        payload = base64.urlsafe_b64encode(b'{"iss":"x"}').decode().rstrip("=")
        token = f"{header}.{payload}.AAAA"
        with self.assertRaises(AuthError) as caught:
            self.validator.validate_token(token)
        self.assertEqual(caught.exception.code, "invalid_token")

    def test_clock_leeway(self) -> None:
        validator = validator_with_static_jwks()
        # valid token expires at 4102444800; fixed clock is far earlier
        principal = validator.validate_token(self.tokens["valid"])
        self.assertTrue(principal.subject)
        future_validator = TokenValidator(
            auth_config(),
            fetcher=lambda url, timeout: test_jwks(),
            clock=lambda: 4102444800 + 20,
        )
        self.assertTrue(future_validator.validate_token(self.tokens["valid"]).subject)
        expired_validator = TokenValidator(
            auth_config(),
            fetcher=lambda url, timeout: test_jwks(),
            clock=lambda: 4102444800 + 31,
        )
        with self.assertRaises(AuthError):
            expired_validator.validate_token(self.tokens["valid"])

    def test_extract_bearer_token(self) -> None:
        self.assertEqual(extract_bearer_token("Bearer abc.def.ghi"), "abc.def.ghi")
        for header in (None, "", "Basic abc", "Bearer", "Bearer a b", "Token abc"):
            with self.subTest(header=header):
                with self.assertRaises(AuthError):
                    extract_bearer_token(header)

    def test_audience_and_azp_can_be_optional(self) -> None:
        validator = TokenValidator(
            KeycloakConfig(
                issuer=ISSUER,
                jwks_uri="http://127.0.0.1:9/certs",
                audience=None,
                authorized_parties=(),
                required_roles=(),
            ),
            fetcher=lambda url, timeout: test_jwks(),
            clock=lambda: FIXED_CLOCK,
        )
        principal = validator.validate_token(self.tokens["valid"])
        self.assertEqual(principal.username, "agent")


class JWKSCacheTests(unittest.TestCase):
    def test_expired_cache_refreshes(self) -> None:
        now = {"value": 0.0}
        calls = {"count": 0}

        def fetch(url: str, timeout: float) -> dict:
            calls["count"] += 1
            return test_jwks()

        cache = JWKSCache(
            "http://127.0.0.1:9/certs",
            cache_seconds=10,
            fetcher=fetch,
            clock=lambda: now["value"],
        )
        cache.get_key("test-key-1")
        cache.get_key("test-key-1")
        self.assertEqual(calls["count"], 1)
        now["value"] = 20.0
        cache.get_key("test-key-1")
        self.assertEqual(calls["count"], 2)

    def test_invalid_jwks_shape_is_rejected(self) -> None:
        cache = JWKSCache("http://127.0.0.1:9/certs", fetcher=lambda url, timeout: {"keys": []})
        with self.assertRaises(AuthError) as caught:
            cache.get_key("anything")
        self.assertEqual(caught.exception.status, 503)


class AuthConfigTests(unittest.TestCase):
    def test_env_configuration(self) -> None:
        env = {
            "KEYCLOAK_ISSUER": ISSUER + "/",
            "KEYCLOAK_AUDIENCE": "ticket-service",
            "KEYCLOAK_REQUIRED_ROLES": "support-agent, support-admin",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            config = KeycloakConfig.from_env()
        self.assertEqual(config.issuer, ISSUER)
        self.assertEqual(
            config.jwks_uri, ISSUER + "/protocol/openid-connect/certs"
        )
        self.assertEqual(config.required_roles, ("support-agent", "support-admin"))

    def test_missing_issuer_rejected(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConfigError):
                KeycloakConfig.from_env()

    def test_invalid_url_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            KeycloakConfig(issuer="not-a-url", jwks_uri="http://localhost/certs").validate()


if __name__ == "__main__":
    unittest.main()
