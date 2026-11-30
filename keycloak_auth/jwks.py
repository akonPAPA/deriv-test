"""Cached Keycloak JWKS client with strict key parsing."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .crypto import b64url_decode
from .errors import AuthError


Fetcher = Callable[[str, float], Mapping[str, Any]]
_MIN_RSA_BITS = 2048
_MAX_JWKS_BYTES = 1024 * 1024


@dataclass(frozen=True)
class RSAKey:
    kid: str
    modulus: int
    exponent: int


class JWKSCache:
    """Thread-safe JWKS cache; re-fetches once on an unknown ``kid``.

    If the JWKS endpoint is unavailable, authentication fails closed with a
    503-style AuthError instead of accepting an unverifiable token.
    """

    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = 5.0,
        cache_seconds: float = 300.0,
        fetcher: Fetcher | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._url = url
        self._timeout = timeout_seconds
        self._cache_seconds = cache_seconds
        self._fetcher = fetcher or _fetch_http
        self._clock = clock or time.monotonic
        self._keys: dict[str, RSAKey] = {}
        self._fetched_at: float | None = None
        self._lock = threading.Lock()

    def get_key(self, kid: str) -> RSAKey:
        if not isinstance(kid, str) or not kid:
            raise AuthError("invalid_token", "token is missing a signing key id")
        with self._lock:
            now = self._clock()
            cache_fresh = (
                self._fetched_at is not None
                and self._cache_seconds > 0
                and now - self._fetched_at < self._cache_seconds
            )
            if cache_fresh and kid in self._keys:
                return self._keys[kid]
            # Unknown kid or expired cache: fetch once while holding the lock so
            # concurrent requests cannot stampede the identity provider.
            self._refresh()
            key = self._keys.get(kid)
            if key is None:
                raise AuthError("invalid_token", "token signing key is not recognised")
            return key

    def _refresh(self) -> None:
        try:
            payload = self._fetcher(self._url, self._timeout)
        except AuthError:
            raise
        except Exception as exc:
            raise AuthError("auth_unavailable", "identity provider keys are unavailable", status=503) from exc
        keys = _parse_jwks(payload)
        self._keys = keys
        self._fetched_at = self._clock()


def _parse_jwks(payload: Any) -> dict[str, RSAKey]:
    if not isinstance(payload, Mapping):
        raise AuthError("auth_unavailable", "identity provider returned an invalid JWKS", status=503)
    raw_keys = payload.get("keys")
    if not isinstance(raw_keys, list):
        raise AuthError("auth_unavailable", "identity provider returned an invalid JWKS", status=503)

    parsed: dict[str, RSAKey] = {}
    for raw in raw_keys:
        if not isinstance(raw, Mapping):
            continue
        if raw.get("kty") != "RSA":
            continue
        if raw.get("use", "sig") != "sig":
            continue
        if raw.get("alg", "RS256") != "RS256":
            continue
        kid = raw.get("kid")
        n_value = raw.get("n")
        e_value = raw.get("e")
        if not isinstance(kid, str) or not kid or not isinstance(n_value, str) or not isinstance(e_value, str):
            continue
        try:
            modulus = int.from_bytes(b64url_decode(n_value), "big")
            exponent = int.from_bytes(b64url_decode(e_value), "big")
        except ValueError:
            continue
        if modulus.bit_length() < _MIN_RSA_BITS or exponent < 3 or exponent % 2 == 0:
            continue
        parsed[kid] = RSAKey(kid=kid, modulus=modulus, exponent=exponent)

    if not parsed:
        raise AuthError("auth_unavailable", "identity provider has no usable RS256 keys", status=503)
    return parsed


def _fetch_http(url: str, timeout: float) -> Mapping[str, Any]:
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "support-ai/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(_MAX_JWKS_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AuthError("auth_unavailable", "could not fetch identity provider keys", status=503) from exc
    if len(body) > _MAX_JWKS_BYTES:
        raise AuthError("auth_unavailable", "identity provider JWKS is too large", status=503)
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthError("auth_unavailable", "identity provider JWKS is not valid JSON", status=503) from exc
