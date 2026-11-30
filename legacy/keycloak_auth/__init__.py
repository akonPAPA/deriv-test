"""Keycloak / OIDC access-token authentication.

Only RS256 access tokens signed by the realm's JWKS are accepted. The verifier
is dependency-free (PKCS#1 v1.5 RSA verification) so the API can run in a clean
Python environment. Tokens are never logged.
"""

from __future__ import annotations

from .config import KeycloakConfig
from .errors import AuthError
from .tokens import Principal, TokenValidator, extract_bearer_token

__all__ = [
    "AuthError",
    "KeycloakConfig",
    "Principal",
    "TokenValidator",
    "extract_bearer_token",
]
