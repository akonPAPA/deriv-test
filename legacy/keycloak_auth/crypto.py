"""Minimal base64url and RSASSA-PKCS1-v1_5 (SHA-256) primitives.

RS256 verification only needs modular exponentiation with the public exponent,
so this stays dependency-free. The implementation follows RFC 8017 section
8.2.2 and compares the full encoded message in constant time.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re


_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not _B64URL_RE.match(value):
        raise ValueError("invalid base64url value")
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + padding)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64url value") from exc


def b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def rsa_sha256_verify(message: bytes, signature: bytes, modulus: int, exponent: int) -> bool:
    """Verify an RS256 signature (PKCS#1 v1.5 with SHA-256)."""
    if modulus <= 0 or exponent <= 1:
        return False
    key_size = (modulus.bit_length() + 7) // 8
    digest_info = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    if key_size < len(digest_info) + 11:
        return False
    if len(signature) != key_size:
        return False
    signature_int = int.from_bytes(signature, "big")
    if signature_int >= modulus:
        return False
    encoded = pow(signature_int, exponent, modulus).to_bytes(key_size, "big")
    expected = b"\x00\x01" + b"\xff" * (key_size - len(digest_info) - 3) + b"\x00" + digest_info
    return hmac.compare_digest(encoded, expected)
