"""HTTP service configuration (separate from the offline pipeline config)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from support_ai.config import DEFAULT_KB_PATH, PROJECT_ROOT

from keycloak_auth.config import ConfigError, KeycloakConfig


@dataclass(frozen=True)
class ApiSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    kb_path: Path = DEFAULT_KB_PATH
    max_body_bytes: int = 256 * 1024
    max_tickets_per_request: int = 50
    auth_disabled: bool = False
    generator_kind: str = "auto"

    @classmethod
    def from_env(cls) -> "ApiSettings":
        host = os.environ.get("API_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port = int(os.environ.get("API_PORT", "8000") or "8000")
        if not 1 <= port <= 65535:
            raise ConfigError("API_PORT must be between 1 and 65535")
        kb_path = Path(os.environ.get("KB_PATH", str(DEFAULT_KB_PATH))).expanduser()
        auth_disabled = os.environ.get("AUTH_DISABLED", "false").strip().lower() in {"1", "true", "yes"}
        settings = cls(
            host=host,
            port=port,
            kb_path=kb_path,
            max_body_bytes=int(os.environ.get("MAX_BODY_BYTES", str(256 * 1024))),
            max_tickets_per_request=int(os.environ.get("MAX_TICKETS_PER_REQUEST", "50")),
            auth_disabled=auth_disabled,
            generator_kind=os.environ.get("GENERATOR", "auto").strip() or "auto",
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.max_body_bytes < 1024 or self.max_body_bytes > 10 * 1024 * 1024:
            raise ConfigError("MAX_BODY_BYTES must be between 1024 and 10485760")
        if not 1 <= self.max_tickets_per_request <= 500:
            raise ConfigError("MAX_TICKETS_PER_REQUEST must be between 1 and 500")
        if not self.kb_path.exists():
            raise ConfigError(f"knowledge base file not found: {self.kb_path}")


def load_keycloak_config() -> KeycloakConfig:
    config = KeycloakConfig.from_env()
    config.validate()
    return config


def project_root() -> Path:
    return PROJECT_ROOT
