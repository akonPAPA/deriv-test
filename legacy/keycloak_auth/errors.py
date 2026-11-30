"""Authentication errors returned by the validator and mapped by the API."""

from __future__ import annotations


class AuthError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    @property
    def www_authenticate(self) -> str | None:
        if self.status != 401:
            return None
        return 'Bearer realm="support-tickets", error="invalid_token"'
