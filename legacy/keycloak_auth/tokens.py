"""JWT access-token validation against Keycloak's published JWKS."""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .config import KeycloakConfig
from .crypto import b64url_decode, rsa_sha256_verify
from .errors import AuthError
from .jwks import Fetcher, JWKSCache


Clock = Callable[[], float]
_MAX_TOKEN_BYTES = 8192
_SUPPORTED_ALGS = {"RS256"}


@dataclass(frozen=True)
class Principal:
    subject: str
    username: str
    roles: tuple[str, ...]
    client_id: str | None
    expires_at: int

    def public(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "username": self.username,
            "roles": list(self.roles),
            "client_id": self.client_id,
        }


def extract_bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.strip():
        raise AuthError("missing_token", "authorization header is required")
    if "\n" in authorization or "\r" in authorization:
        raise AuthError("invalid_token", "malformed authorization header")
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise AuthError("invalid_token", "expected a single Bearer token")
    token = parts[1]
    if not token or len(token.encode("utf-8")) > _MAX_TOKEN_BYTES:
        raise AuthError("invalid_token", "bearer token is empty or too large")
    return token


class TokenValidator:
    def __init__(
        self,
        config: KeycloakConfig,
        *,
        jwks: JWKSCache | None = None,
        fetcher: Fetcher | None = None,
        clock: Clock | None = None,
    ) -> None:
        config.validate()
        self.config = config
        self._clock = clock or time.time
        self._jwks = jwks or JWKSCache(
            config.jwks_uri,
            timeout_seconds=config.http_timeout_seconds,
            cache_seconds=config.jwks_cache_seconds,
            fetcher=fetcher,
        )

    def authenticate(self, authorization_header: str | None) -> Principal:
        return self.validate_token(extract_bearer_token(authorization_header))

    def validate_token(self, token: str) -> Principal:
        if not isinstance(token, str):
            raise AuthError("invalid_token", "token must be a string")
        if len(token.encode("utf-8")) > min(self.config.max_token_bytes, _MAX_TOKEN_BYTES):
            raise AuthError("invalid_token", "token is too large")
        header, payload, signing_input, signature = self._decode(token)
        key = self._jwks.get_key(self._header_kid(header))
        if not rsa_sha256_verify(signing_input, signature, key.modulus, key.exponent):
            raise AuthError("invalid_token", "token signature is invalid")
        return self._validate_claims(payload)

    def _decode(self, token: str) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
        parts = token.split(".")
        if len(parts) != 3 or not all(parts):
            raise AuthError("invalid_token", "token must have three parts")
        try:
            header = json.loads(b64url_decode(parts[0]).decode("utf-8"))
            payload = json.loads(b64url_decode(parts[1]).decode("utf-8"))
            signature = b64url_decode(parts[2])
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AuthError("invalid_token", "token is not valid base64url JSON") from exc
        if not isinstance(header, dict) or not isinstance(payload, dict):
            raise AuthError("invalid_token", "token header and payload must be JSON objects")
        if header.get("alg") not in _SUPPORTED_ALGS:
            raise AuthError("invalid_token", "only RS256 tokens are accepted")
        if header.get("crit") not in (None, []):
            raise AuthError("invalid_token", "token uses unsupported critical extensions")
        if "jku" in header or "x5u" in header:
            # Never follow attacker-controlled key URLs.
            raise AuthError("invalid_token", "token uses unsupported key references")
        header_typ = header.get("typ")
        if header_typ is not None and header_typ not in {"JWT", "at+jwt"}:
            raise AuthError("invalid_token", "unsupported token header type")
        signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
        return header, payload, signing_input, signature

    def _header_kid(self, header: Mapping[str, Any]) -> str:
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthError("invalid_token", "token is missing a signing key id")
        return kid

    def _validate_claims(self, claims: Mapping[str, Any]) -> Principal:
        now = self._clock()
        leeway = self.config.leeway_seconds

        if claims.get("iss") != self.config.issuer:
            raise AuthError("invalid_token", "token issuer is not trusted")

        exp = _numeric_claim(claims, "exp", required=True)
        if exp is None or now - leeway >= exp:
            raise AuthError("invalid_token", "token has expired")
        nbf = _numeric_claim(claims, "nbf", required=False)
        if nbf is not None and now + leeway < nbf:
            raise AuthError("invalid_token", "token is not valid yet")
        iat = _numeric_claim(claims, "iat", required=False)
        if iat is not None and iat > now + leeway:
            raise AuthError("invalid_token", "token issue time is in the future")

        if self.config.audience is not None:
            audiences = _audiences(claims.get("aud"))
            if self.config.audience not in audiences:
                raise AuthError("invalid_token", "token audience is not intended for this service")

        azp = claims.get("azp")
        if azp is not None:
            if not isinstance(azp, str):
                raise AuthError("invalid_token", "token azp claim is invalid")
            if self.config.authorized_parties and azp not in self.config.authorized_parties:
                raise AuthError("invalid_token", "token was issued to an unauthorized client")

        token_type = claims.get("typ")
        if token_type is not None and token_type != "Bearer":
            raise AuthError("invalid_token", "only Bearer access tokens are accepted")

        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise AuthError("invalid_token", "token subject is missing")
        username = claims.get("preferred_username")
        if not isinstance(username, str) or not username:
            username = subject

        roles = _extract_roles(claims)
        if self.config.required_roles and not set(self.config.required_roles).intersection(roles):
            raise AuthError("insufficient_scope", "token lacks the required role", status=403)

        return Principal(
            subject=subject,
            username=username,
            roles=tuple(sorted(roles)),
            client_id=azp if isinstance(azp, str) else None,
            expires_at=int(exp),
        )


def _numeric_claim(claims: Mapping[str, Any], name: str, *, required: bool) -> float | None:
    value = claims.get(name)
    if value is None:
        if required:
            raise AuthError("invalid_token", f"token is missing the {name} claim")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AuthError("invalid_token", f"token {name} claim must be numeric")
    if not math.isfinite(float(value)):
        raise AuthError("invalid_token", f"token {name} claim must be finite")
    return float(value)


def _audiences(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    return set()


def _extract_roles(claims: Mapping[str, Any]) -> set[str]:
    roles: set[str] = set()
    realm_access = claims.get("realm_access")
    if isinstance(realm_access, Mapping):
        realm_roles = realm_access.get("roles")
        if isinstance(realm_roles, list):
            roles.update(role for role in realm_roles if isinstance(role, str))
    resource_access = claims.get("resource_access")
    if isinstance(resource_access, Mapping):
        for client in resource_access.values():
            if isinstance(client, Mapping):
                client_roles = client.get("roles")
                if isinstance(client_roles, list):
                    roles.update(role for role in client_roles if isinstance(role, str))
    return roles
