import base64
import json

import jwt
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from harness import auth, keys

TENANT, BRAND = "t-1", "b-1"


def decode(sub, token, tmp_keys):
    pub = (tmp_keys / f"{sub}.pub.pem").read_bytes()
    return jwt.decode(token, pub, algorithms=["RS256"], audience=keys.AUDIENCE)


@pytest.mark.parametrize(
    "sub,prefix",
    [
        ("matrix-api", "api-"),
        ("matrix-payment", "payment-"),
        ("matrix-games", "games-"),
    ],
)
def test_token_claims_match_verifier(tmp_keys, sub, prefix):
    tok = auth.service_token(sub, TENANT, BRAND)
    header = jwt.get_unverified_header(tok)
    assert header["alg"] == "RS256" and header["kid"].startswith(prefix)
    c = decode(sub, tok, tmp_keys)
    assert c["sub"] == sub
    assert c["iss"] == f"urn:dragoon-matrix:{sub}:development"
    assert c["aud"] == "urn:dragoon-wallet:service" and c["env"] == "development"
    assert c["tenant_id"] == TENANT and c["brand_id"] == BRAND and c["jti"]
    assert c["iat"] == c["nbf"] and 0 < c["exp"] - c["iat"] <= 60


def test_each_token_has_its_own_jti(tmp_keys):
    a = auth.service_token("matrix-api", TENANT, BRAND)
    b = auth.service_token("matrix-api", TENANT, BRAND)
    assert (
        decode("matrix-api", a, tmp_keys)["jti"]
        != decode("matrix-api", b, tmp_keys)["jti"]
    )


@pytest.mark.parametrize("ttl", [0, 61, -1])
def test_lifetime_over_60s_refused(tmp_keys, ttl):
    with pytest.raises(ValueError):
        auth.service_token("matrix-api", TENANT, BRAND, ttl=ttl)


def test_unknown_subject_refused(tmp_keys):
    with pytest.raises(ValueError):
        auth.service_token("matrix-bonus", TENANT, BRAND)


def test_untrusted_key_token_for_negative_proofs(tmp_keys):
    other = tmp_keys.parent / "other"
    keys.generate(other)
    tok = auth.service_token(
        "matrix-api",
        TENANT,
        BRAND,
        kid="api-untrusted-001",
        private_pem=(other / "matrix-api.pem").read_bytes(),
    )
    assert jwt.get_unverified_header(tok)["kid"] == "api-untrusted-001"


def test_callback_signature_is_base64_rsa_sha256_over_raw_body(tmp_keys):
    raw = b'{"amount":"1.50" ,  "x":1}'  # odd spacing: the signature must cover these exact bytes
    sig = auth.sign_callback(raw, (tmp_keys / "matrix-games.pem").read_bytes())
    pub = serialization.load_pem_public_key(
        (tmp_keys / "matrix-games.pub.pem").read_bytes()
    )
    pub.verify(
        base64.b64decode(sig, validate=True), raw, padding.PKCS1v15(), hashes.SHA256()
    )
    with pytest.raises(InvalidSignature):
        pub.verify(
            base64.b64decode(sig),
            json.dumps(json.loads(raw)).encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
