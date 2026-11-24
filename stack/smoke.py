"""Lab smoke, read-only: matrix-api and matrix-payment read a wallet (200); matrix-payment and matrix-games
look up an unused idempotency key (404 transaction_not_found: authenticated, nothing written); a token
signed by an untrusted key is refused (401 unknown_jwt_kid). It never moves money.

Exit 0 only if everything matches. Tokens and keys are never printed.
"""

import sys
import time
import uuid
from pathlib import Path

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from harness import keys

BASE = "http://127.0.0.1:4001"
TENANT = "115ae229-4868-4726-8fbc-94c0b551750f"  # wallet dev seed scope
BRAND = "dev-brand"


def token(sub: str, kid: str, private_pem: bytes) -> str:
    now = int(time.time())
    claims = {
        "sub": sub,
        "iss": f"urn:dragoon-matrix:{sub}:{keys.ENVIRONMENT}",
        "aud": keys.AUDIENCE,
        "env": keys.ENVIRONMENT,
        "tenant_id": TENANT,
        "brand_id": BRAND,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "nbf": now,
        "exp": now + 55,
    }
    return jwt.encode(claims, private_pem, algorithm="RS256", headers={"kid": kid})


def get(client: httpx.Client, path: str, tok: str) -> httpx.Response:
    return client.get(BASE + path, headers={"Authorization": f"Bearer {tok}"})


def main() -> int:
    results = []
    with httpx.Client(timeout=10) as c:
        read = "/api/v1/wallets/user-001?currency=USDT"
        for sub in ("matrix-api", "matrix-payment"):
            r = get(c, read, token(sub, keys.KIDS[sub], keys.private_key_pem(sub)))
            results.append(
                (f"{sub} GET wallet", r.status_code == 200, r.status_code, "")
            )
        # The recovery lookup by idempotency key is the only read open to matrix-payment and matrix-games
        # besides the wallet read. A key that was never used cannot match a row: 404 transaction_not_found
        # proves authentication passed and nothing was written (decision BR-01 = B, no money moves).
        for sub in ("matrix-payment", "matrix-games"):
            key = f"e2e_smoke_{uuid.uuid4().hex}"
            tok = token(sub, keys.KIDS[sub], keys.private_key_pem(sub))
            r = get(
                c,
                f"/api/v1/transactions/by-idempotency-key/{key}?player_id=user-001",
                tok,
            )
            code = (
                r.json().get("error")
                if r.headers.get("content-type", "").startswith("application/json")
                else None
            )
            results.append(
                (
                    f"{sub} GET lookup of an unused key",
                    r.status_code == 404 and code == "transaction_not_found",
                    r.status_code,
                    code,
                )
            )

        rogue = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        ).private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        r = get(c, read, token("matrix-api", "api-untrusted-001", rogue))
        body = (
            r.json()
            if r.headers.get("content-type", "").startswith("application/json")
            else {}
        )
        code = body.get("error") if isinstance(body, dict) else None
        results.append(
            (
                "untrusted key",
                r.status_code == 401 and code == "unknown_jwt_kid",
                r.status_code,
                code,
            )
        )

    for name, ok, status, extra in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}: HTTP {status} {extra}".rstrip())
    return 0 if all(ok for _, ok, _, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
