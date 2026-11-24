import json

import httpx
import jwt
import pytest

from harness.client import Client, dumps_body


def make(seen, tmp_keys=None):
    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={})

    return Client(transport=httpx.MockTransport(handler))


def sub_of(req):
    return jwt.decode(
        req.headers["authorization"].split()[1], options={"verify_signature": False}
    )["sub"]


def test_callers_per_route(tmp_keys):
    seen = []
    c = make(seen)
    c.get_wallet("u")
    c.credit("u", "1")
    c.debit("u", "1")
    c.create_wallet("u")
    c.lookup_by_idempotency_key("k", "u")
    c.transactions("u")
    assert [sub_of(r) for r in seen] == [
        "matrix-api",
        "matrix-payment",
        "matrix-payment",
        "matrix-api",
        "matrix-games",
        "matrix-api",
    ]


def test_mutations_always_carry_idempotency_key_reads_do_not(tmp_keys):
    seen = []
    c = make(seen)
    c.credit("u", "1")
    c.credit("u", "1", idem="K")
    c.get_wallet("u")
    assert seen[0].headers["idempotency-key"].startswith("e2e-")
    assert seen[0].headers["idempotency-key"] != seen[1].headers["idempotency-key"]
    assert seen[1].headers["idempotency-key"] == "K"
    assert "idempotency-key" not in seen[2].headers


def test_client_asserts_nothing_returns_error_response():
    c = Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(401, json={"error": "x"})
        )
    )
    assert c.health().status_code == 401


def test_amount_is_sent_as_decimal_string(tmp_keys):
    from decimal import Decimal

    seen = []
    make(seen).credit("u", Decimal("0.10"))
    assert json.loads(seen[0].content)["amount"] == "0.10"


def test_float_in_body_refused():
    import pytest

    with pytest.raises(TypeError):
        dumps_body({"amount": 0.1})


def test_provider_callback_signs_exact_sent_bytes(tmp_keys):
    import base64

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    seen = []
    pem = (tmp_keys / "matrix-games.pem").read_bytes()
    make(seen).provider_callback(
        "bet", {"amount": "1"}, provider_id="p", private_pem=pem
    )
    req = seen[0]
    pub = serialization.load_pem_public_key(
        (tmp_keys / "matrix-games.pub.pem").read_bytes()
    )
    pub.verify(
        base64.b64decode(req.headers["x-provider-signature"]),
        req.content,
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    assert req.url.path == "/api/wallet/bet" and "authorization" not in req.headers
    assert req.headers["idempotency-key"] and req.headers["x-provider-id"] == "p"


@pytest.mark.parametrize("method", ["credit", "debit"])
def test_public_money_methods_refuse_float_amounts(tmp_keys, method):
    seen = []
    c = make(seen)
    with pytest.raises(TypeError):
        getattr(c, method)("u", 0.1 + 0.2)
    assert seen == []  # nothing was sent
    getattr(c, method)("u", 3)
    assert json.loads(seen[0].content)["amount"] == "3"
