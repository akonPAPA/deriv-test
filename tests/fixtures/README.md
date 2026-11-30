# Test-only fixtures

`test_jwks.json` contains a public RSA key and `tokens.json` contains JWTs signed by the matching
private key. The private key was discarded after fixture generation.

These fixtures exist only so authentication tests and the in-process fake Keycloak JWKS server can run
without Docker or network access. They are **not** used by the service, the compose stack, or the real
Keycloak realm. The tokens expire in 2100 and are rejected by any validator that does not fetch this
test JWKS.
