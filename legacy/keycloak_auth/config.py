"""Authentication configuration, loaded from explicit values or environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse


class ConfigError(ValueError):
    """Raised when Keycloak settings are missing or invalid."""


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass(frozen=True)
class KeycloakConfig:
    issuer: str
    jwks_uri: str
    audience: str | None = "ticket-service"
    authorized_parties: tuple[str, ...] = ("ticket-service",)
    required_roles: tuple[str, ...] = ()
    leeway_seconds: int = 30
    jwks_cache_seconds: float = 300.0
    http_timeout_seconds: float = 5.0
    max_token_bytes: int = 8192

    @classmethod
    def from_env(cls) -> "KeycloakConfig":
        issuer = os.environ.get("KEYCLOAK_ISSUER", "").strip().rstrip("/")
        jwks_uri = os.environ.get("KEYCLOAK_JWKS_URI", "").strip()
        if not issuer:
            raise ConfigError("KEYCLOAK_ISSUER is required")
        if not jwks_uri:
            jwks_uri = f"{issuer}/protocol/openid-connect/certs"
        audience = os.environ.get("KEYCLOAK_AUDIENCE", "ticket-service").strip() or None
        parties = _csv(os.environ.get("KEYCLOAK_AUTHORIZED_PARTIES", "ticket-service"))
        roles = _csv(
            os.environ.get("KEYCLOAK_REQUIRED_ROLES", os.environ.get("KEYCLOAK_REQUIRED_ROLE", "").strip())
        )
        config = cls(
            issuer=issuer,
            jwks_uri=jwks_uri,
            audience=audience,
            authorized_parties=parties,
            required_roles=roles,
            leeway_seconds=int(os.environ.get("KEYCLOAK_LEEWAY_SECONDS", "30") or "30"),
            jwks_cache_seconds=float(os.environ.get("KEYCLOAK_JWKS_CACHE_SECONDS", "300") or "300"),
            http_timeout_seconds=float(os.environ.get("KEYCLOAK_HTTP_TIMEOUT_SECONDS", "5") or "5"),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.issuer.startswith(("http://", "https://")):
            raise ConfigError("KEYCLOAK_ISSUER must be an http(s) URL")
        if not self.jwks_uri.startswith(("http://", "https://")):
            raise ConfigError("KEYCLOAK_JWKS_URI must be an http(s) URL")
        issuer_parsed = urlparse(self.issuer)
        jwks_parsed = urlparse(self.jwks_uri)
        if not issuer_parsed.netloc or not jwks_parsed.netloc:
            raise ConfigError("Keycloak URLs must include a host")
        if self.leeway_seconds < 0 or self.leeway_seconds > 300:
            raise ConfigError("KEYCLOAK_LEEWAY_SECONDS must be between 0 and 300")
        if self.jwks_cache_seconds < 0 or self.jwks_cache_seconds > 86400:
            raise ConfigError("KEYCLOAK_JWKS_CACHE_SECONDS must be between 0 and 86400")
        if self.http_timeout_seconds <= 0 or self.http_timeout_seconds > 30:
            raise ConfigError("KEYCLOAK_HTTP_TIMEOUT_SECONDS must be between 0 and 30")
