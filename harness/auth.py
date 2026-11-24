"""Service tokens exactly as the wallet's jwt_verifier.ex / trust_store.ex verify them, and provider callback signatures.

A token is minted per call and never cached.
"""

import base64
import time
import uuid

import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from harness import keys

MAX_TTL = keys.MAX_TTL  # jwt_verifier: exp - iat <= max_token_ttl_seconds (60)


def service_token(
    sub: str,
    tenant_id: str,
    brand_id: str,
    *,
    ttl: int = 55,
    kid: str | None = None,
    private_pem: bytes | None = None,
    now: int | None = None,
    **extra_claims,
) -> str:
    if sub not in keys.KIDS:
        raise ValueError(
            f"unknown subject {sub!r}; the wallet knows {sorted(keys.KIDS)}"
        )
    if not 0 < ttl <= MAX_TTL:
        raise ValueError(f"ttl must be 1..{MAX_TTL} seconds")
    iat = int(time.time()) if now is None else now
    claims = {
        "sub": sub,
        "iss": f"urn:dragoon-matrix:{sub}:{keys.ENVIRONMENT}",
        "aud": keys.AUDIENCE,
        "env": keys.ENVIRONMENT,
        "tenant_id": tenant_id,
        "brand_id": brand_id,
        "jti": str(uuid.uuid4()),
        "iat": iat,
        "nbf": iat,
        "exp": iat + ttl,
        **extra_claims,
    }
    return jwt.encode(
        claims,
        private_pem or keys.private_key_pem(sub),
        algorithm="RS256",
        headers={"kid": kid or keys.KIDS[sub]},
    )


def sign_callback(raw_body: bytes, private_pem: bytes) -> str:
    """Base64 RSA-SHA256 (PKCS#1 v1.5) over the exact raw body: value of `x-provider-signature`."""
    key = serialization.load_pem_private_key(private_pem, password=None)
    return base64.b64encode(
        key.sign(raw_body, padding.PKCS1v15(), hashes.SHA256())
    ).decode()
