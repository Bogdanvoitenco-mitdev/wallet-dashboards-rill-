"""Throwaway RS256 keys for the three wallet callers and the trust list the wallet loads.

`uv run python -m harness.keys generate` (and `selfcheck` for the permission check) writes, into the git-ignored stack/keys/:
  <sub>.pem        private key per caller (0600)
  <sub>.pub.pem    public key
  trust.json       the trust list (JSON array, exactly three subjects)
  trust.env        compose env_file with the trust list, auth environment and audience
Never reuse a real key. Keys are not printed.
"""

import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parent.parent
KEYS_DIR = Path(os.environ.get("LAB_KEYS_DIR", ROOT / "stack" / "keys"))

# trust_store.ex: kid prefix must match the subject (api-, payment-, games-).
KIDS = {
    "matrix-api": "api-e2e-001",
    "matrix-payment": "payment-e2e-001",
    "matrix-games": "games-e2e-001",
}
ENVIRONMENT = "development"
AUDIENCE = "urn:dragoon-wallet:service"
MAX_TTL = 60


def private_key_pem(sub: str) -> bytes:
    return (KEYS_DIR / f"{sub}.pem").read_bytes()


def trust_list(public_pems: dict[str, str]) -> list[dict]:
    return [
        {
            "kid": kid,
            "alg": "RS256",
            "sub": sub,
            "issuer": f"urn:dragoon-matrix:{sub}:{ENVIRONMENT}",
            "public_key_pem": public_pems[sub],
        }
        for sub, kid in KIDS.items()
    ]


def generate(keys_dir: Path = KEYS_DIR) -> None:
    # umask 077 so private keys are never created readable by others, not even briefly.
    old_umask = os.umask(0o077)
    try:
        _generate(keys_dir)
    finally:
        os.umask(old_umask)


def _generate(keys_dir: Path) -> None:
    keys_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    keys_dir.chmod(0o700)
    public_pems = {}
    for sub in KIDS:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        public = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        path = keys_dir / f"{sub}.pem"
        path.write_bytes(private)
        (keys_dir / f"{sub}.pub.pem").write_bytes(public)
        public_pems[sub] = public.decode()
    trust = json.dumps(trust_list(public_pems), separators=(",", ":"))
    (keys_dir / "trust.json").write_text(trust)
    # Single quotes: compose env_file keeps the JSON (with literal \n) untouched.
    (keys_dir / "trust.env").write_text(
        f"WALLET_SERVICE_AUTH_TRUSTED_KEYS_JSON='{trust}'\n"
        f"WALLET_SERVICE_AUTH_ENV={ENVIRONMENT}\n"
        f"WALLET_SERVICE_AUTH_AUDIENCE={AUDIENCE}\n"
        f"WALLET_SERVICE_AUTH_MAX_TOKEN_TTL_SECONDS={MAX_TTL}\n"
    )
    print(
        f"wrote {len(KIDS)} key pairs and the trust list to {keys_dir} (subjects: {', '.join(KIDS)})"
    )


def selfcheck() -> None:
    """Generate under a permissive umask into a temp dir; private keys must be 0600, dir 0700."""
    import stat
    import tempfile

    old = os.umask(0o022)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "keys"
            generate(target)
            for sub in KIDS:
                mode = stat.S_IMODE((target / f"{sub}.pem").stat().st_mode)
                assert mode == 0o600, f"{sub}.pem mode {oct(mode)}"
            assert stat.S_IMODE(target.stat().st_mode) == 0o700, "keys dir not 0700"
            assert os.umask(0o022) == 0o022, "generate did not restore umask"
    finally:
        os.umask(old)
    print("selfcheck ok: private keys 0600, dir 0700, umask restored")


if __name__ == "__main__":
    if sys.argv[1:] == ["generate"]:
        generate()
    elif sys.argv[1:] == ["selfcheck"]:
        selfcheck()
    else:
        sys.exit("usage: python -m harness.keys generate|selfcheck")
