"""Service tokens exactly as the wallet's jwt_verifier.ex / trust_store.ex verify them, and provider callback signatures.

A token is minted per call and never cached.
"""

import base64
import hashlib
import json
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


GAMEPLAY_OPERATIONS = (  # lib/casino_wallet_web/authentication/service_auth/seamless_gameplay_claims.ex:17
    "launch_session",
    "bind_session",
    "read_session_balance",
    "place_bet",
    "record_win",
    "refund_bet",
    "close_session",
    "close_player_sessions",
)


def gameplay_session_claim(
    player_id: str,
    operations,
    provider_id: str,
    environment: str = keys.ENVIRONMENT,
) -> dict:
    """The signed `wallet_gameplay_session` claim of a matrix-games token, exactly as the wallet selects it
    (seamless_gameplay_claims.ex:15-75): the five fields `version`, `player_id`, `allowed_operations` (non-empty,
    unique, a subset of GAMEPLAY_OPERATIONS), `origin_provider_id` and `origin_environment`, which must equal the
    token `env`. Pass it as `service_token("matrix-games", ..., wallet_gameplay_session=claim)`."""
    ops = list(operations)
    if not ops or len(set(ops)) != len(ops) or not set(ops) <= set(GAMEPLAY_OPERATIONS):
        raise ValueError(f"allowed_operations must be non-empty, unique and within {GAMEPLAY_OPERATIONS}")
    for name, value in (("player_id", player_id), ("origin_provider_id", provider_id), ("origin_environment", environment)):
        if not isinstance(value, str) or value != value.strip() or not 1 <= len(value.encode()) <= 200:
            raise ValueError(f"{name} must be a trimmed string of 1 to 200 bytes")
    return {
        "version": "gameplay-auth-v1",
        "player_id": player_id,
        "allowed_operations": ops,
        "origin_provider_id": provider_id,
        "origin_environment": environment,
    }


def sign_callback(raw_body: bytes, private_pem: bytes) -> str:
    """Base64 RSA-SHA256 (PKCS#1 v1.5) over the exact raw body: value of `x-provider-signature`."""
    key = serialization.load_pem_private_key(private_pem, password=None)
    return base64.b64encode(
        key.sign(raw_body, padding.PKCS1v15(), hashes.SHA256())
    ).decode()


# -- withdrawal commands (POST /api/v1/wallet-commands): the command-bound claims, as the wallet verifies them ----------
WITHDRAWAL_POLICY = "matrix-payment-e2e-policy-v1"  # lab setting WALLET_WITHDRAWAL_AUTHORIZATION_POLICY_VERSION


def canonical_wire(v) -> str:
    """The wallet's canonical JSON for fingerprints: sorted keys, no spaces, integers and strings, never floats."""
    if isinstance(v, dict):
        return "{" + ",".join(json.dumps(k) + ":" + canonical_wire(v[k]) for k in sorted(v)) + "}"
    if isinstance(v, list):
        return "[" + ",".join(canonical_wire(x) for x in v) + "]"
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, int):
        return str(v)
    raise TypeError(f"unsupported fingerprint value {v!r}")


def wire_fingerprint(v) -> str:
    return "sha256:" + hashlib.sha256(canonical_wire(v).encode()).hexdigest()


def withdrawal_command_claims(command: dict, **override) -> dict:
    """The extra token claims of one command: capability, player, command kind, business operation, payload fingerprint,
    authorization context and policy version. `override` replaces single claims (negative probes only)."""
    claims = {
        "capability": "wallet." + command["command_kind"].replace("_", ".", 1),
        "player_id": command["player_id"],
        "command_kind": command["command_kind"],
        "business_operation_id": command["business_operation_id"],
        "payload_fingerprint": command["payload_fingerprint"],
        "authorization_context_id": wire_fingerprint(command["financial_context"]),
        "authorization_policy_version": WITHDRAWAL_POLICY,
    }
    return {**claims, **override}
