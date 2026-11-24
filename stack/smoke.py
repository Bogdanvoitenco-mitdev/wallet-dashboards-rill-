"""Lab smoke: one authenticated read per caller answers 200, an untrusted key answers 401, no money moves (QC-ENV-02).

- `matrix-api` and `matrix-payment` read `user-001`'s wallet: 200.
- `matrix-games` reads the balance of its own smoke session `GET /api/v1/gameplay/sessions/:id/balance`: 200. Smoke
  creates the player `e2e_smoke_games` and its USDT wallet once (balance 0), reads the active policy from
  `gameplay-sources` and launches ONE new pending session per run (no money, no operation row; the launch needs the
  gameplay policy, stack/publish_policy.py). The session is never closed.
- A token signed by an untrusted key is refused: 401 `unknown_jwt_kid`.
- Before and after the reads every wallet of `user-001` and of the smoke player is compared (balance, locked balance,
  transaction count): they must be identical.

Setup is validated: the smoke wallet must answer 201 (or already exist) with balance 0, locked 0 and 0 transactions, and
the session balance must be exactly 0. A wallet listing or transaction count that is not 200 and well formed, or that
is empty, fails the run. `--self-test` runs the smoke against mocked answers (no lab needed, needs stack/keys) and
exits 0 only if every broken variant is detected.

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
from harness import keys, ledger, settings
from harness.client import Client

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


SMOKE_PLAYER = "e2e_smoke_games"
GAME, PROVIDER = "e2e-game-1", "e2e-provider"  # the provider support published by stack/publish_policy.py


class SmokeError(RuntimeError):
    """A setup or snapshot answer that is missing, not 200 or malformed: the run fails with this message."""


def jget(r: httpx.Response, what: str):
    if r.status_code != 200 and not (what.startswith("wallet creation") and r.status_code == 201):
        raise SmokeError(f"{what}: HTTP {r.status_code} {r.text[:120]}")
    try:
        body = r.json()
    except ValueError:
        raise SmokeError(f"{what}: answer is not JSON") from None
    if not isinstance(body, dict):
        raise SmokeError(f"{what}: answer is not an object")
    return body


def money(value, what: str):
    try:
        return ledger.dec(value)
    except (TypeError, ValueError, ArithmeticError):
        raise SmokeError(f"{what}: {value!r} is not a decimal string") from None


def tx_total(c: Client, user: str, cur: str, what: str) -> int:
    meta = jget(c.transactions(user, cur, per_page=1), f"transaction list of {what}").get("meta")
    total = meta.get("total") if isinstance(meta, dict) else None
    if not isinstance(total, int) or isinstance(total, bool):
        raise SmokeError(f"transaction list of {what}: no integer meta.total")
    return total


def wallets_of(c: Client, user: str) -> list[dict]:
    wallets = jget(c.list_currencies(user), f"wallet listing of {user}").get("wallets")
    if not isinstance(wallets, list) or not wallets or not all(isinstance(w, dict) for w in wallets):
        raise SmokeError(f"wallet listing of {user}: no wallets")
    return wallets


def snapshot(c: Client, users: list[str]) -> dict:
    """balance, locked balance and transaction count of every wallet of every user; incomplete means failure."""
    out = {}
    for user in users:
        for w in wallets_of(c, user):
            cur = w.get("currency")
            if not isinstance(cur, str):
                raise SmokeError(f"wallet listing of {user}: a wallet without a currency")
            real, locked = money(w.get("real_balance"), f"{user} {cur} real_balance"), money(w.get("locked_balance"), f"{user} {cur} locked_balance")
            out[f"{user} {cur}"] = (str(real), str(locked), tx_total(c, user, cur, f"{user} {cur}"))
    return out


def ensure_smoke_wallet(c: Client) -> str:
    """The smoke player's own USDT wallet: created once (201) or already there; always empty (balance 0, locked 0, 0 transactions)."""
    cur = c.cfg.currency
    if c.get_wallet(SMOKE_PLAYER).status_code == 404:
        created = jget(c.create_wallet(SMOKE_PLAYER), "wallet creation")
        if money(created.get("real_balance"), "created wallet real_balance") != 0 or money(created.get("locked_balance"), "created wallet locked_balance") != 0:
            raise SmokeError("wallet creation: the new wallet is not empty")
    w = next((x for x in wallets_of(c, SMOKE_PLAYER) if x.get("currency") == cur), None)
    if w is None or not w.get("id"):
        raise SmokeError(f"smoke wallet: no {cur} wallet for {SMOKE_PLAYER}")
    if money(w.get("real_balance"), "smoke wallet real_balance") != 0 or money(w.get("locked_balance"), "smoke wallet locked_balance") != 0:
        raise SmokeError(f"smoke wallet {SMOKE_PLAYER} is not empty: real={w.get('real_balance')} locked={w.get('locked_balance')}")
    n = tx_total(c, SMOKE_PLAYER, cur, SMOKE_PLAYER)
    if n != 0:
        raise SmokeError(f"smoke wallet {SMOKE_PLAYER} has {n} transaction(s), expected 0")
    return w["id"]


def games_read(c: Client, wallet_id: str, results: list) -> None:
    """Launch one pending session and read its balance with a matrix-games token."""
    pol = jget(c.gameplay_sources(SMOKE_PLAYER, GAME, PROVIDER, keys.ENVIRONMENT), "gameplay-sources (is the policy published?)")
    if not pol.get("policy_hash") or pol.get("policy_version") in (None, ""):
        raise SmokeError("gameplay-sources: no active policy_version and policy_hash")
    attempt = f"e2e_smoke_{uuid.uuid4().hex}"
    launch = c.launch_session(SMOKE_PLAYER, wallet_id, GAME, PROVIDER, pol["policy_version"], pol["policy_hash"], attempt)
    session = launch.json().get("session_id") if launch.status_code == 201 else None
    results.append(("matrix-games POST launch (own smoke session)", launch.status_code == 201 and bool(session), launch.status_code, launch.text[:120] if not session else ""))
    if not session:
        return
    r = c.session_balance(session, SMOKE_PLAYER, PROVIDER)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    try:
        zero = ledger.dec(body.get("balance")) == 0
    except (TypeError, ValueError, ArithmeticError):
        zero = False
    ok = r.status_code == 200 and zero and body.get("currency") == c.cfg.currency and body.get("rate_source") == "identity"
    results.append(("matrix-games GET session balance (exactly 200, balance 0)", ok, r.status_code, f"balance={body.get('balance')}"))


def run(c: Client, raw: httpx.Client) -> int:
    results = []
    try:
        wallet_id = ensure_smoke_wallet(c)
        users = ["user-001", SMOKE_PLAYER]
        before = snapshot(c, users)
        read = "/api/v1/wallets/user-001?currency=USDT"
        for sub in ("matrix-api", "matrix-payment"):
            r = get(raw, read, token(sub, keys.KIDS[sub], keys.private_key_pem(sub)))
            results.append((f"{sub} GET wallet", r.status_code == 200, r.status_code, ""))
        games_read(c, wallet_id, results)
        rogue = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        r = get(raw, read, token("matrix-api", "api-untrusted-001", rogue))
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        code = body.get("error") if isinstance(body, dict) else None
        results.append(("untrusted key", r.status_code == 401 and code == "unknown_jwt_kid", r.status_code, code))
        after = snapshot(c, users)
    except SmokeError as e:
        print(f"FAIL smoke: {e}")
        return 1
    for name, ok, status, extra in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}: HTTP {status} {extra}".rstrip())
    same = before == after
    print(f"{'PASS' if same else 'FAIL'} nothing moved: {len(before)} wallets compared (balance, locked, transactions)")
    for k in sorted(before):
        print(f"  {k}: before={before[k]} after={after.get(k)}")
    return 0 if same and all(ok for _, ok, _, _ in results) else 1


def self_test() -> int:
    """Run `run` against mocked wallets: the healthy one must pass, every broken variant must fail."""
    def make(**flag):
        st = {"exists": False, "seed_tx": 3, **flag}

        def wallet(user, cur, real, tx):
            return {"id": f"id-{user}-{cur}", "currency": cur, "real_balance": real, "locked_balance": "0", "_tx": tx}

        def listing(user):
            if user == "user-001":
                if flag.get("seed_listing") == 500:
                    return httpx.Response(500, json={"error": "boom"})
                if flag.get("seed_listing") == "malformed":
                    return httpx.Response(200, json={"wallets": "x"})
                return httpx.Response(200, json={"wallets": [wallet(user, "USDT", "100.03", st["seed_tx"])]})
            credited = flag.get("create_credits") or flag.get("create_hidden")
            real = "5" if credited else "0"
            tx = 1 if credited else 0
            return httpx.Response(200, json={"wallets": [wallet(user, "USDT", real, tx)]})

        def handler(req):
            path, method = req.url.path, req.method
            if path.endswith("/currencies"):
                return listing(path.split("/")[4])
            if path == "/api/v1/wallets" and method == "POST":
                st["exists"] = True
                return httpx.Response(201, json={"id": "id-new", "real_balance": "5" if flag.get("create_credits") else "0", "locked_balance": "0"})
            if path.endswith("/transactions"):
                user = path.split("/")[4]
                w = listing(user).json()["wallets"][0] if listing(user).status_code == 200 else {"_tx": 0}
                return httpx.Response(200, json={"data": [], "meta": {"total": w["_tx"]}})
            if path.startswith("/api/v1/wallets/") and method == "GET" and not path.endswith("/gameplay-sources"):
                if "e2e_smoke_games" in path and not st["exists"]:
                    return httpx.Response(404, json={"error": "wallet_not_found"})
                kid = jwt.get_unverified_header(req.headers["authorization"].split()[1])["kid"] if "authorization" in req.headers else ""
                if kid == "api-untrusted-001":
                    return httpx.Response(401, json={"error": "unknown_jwt_kid"})
                return httpx.Response(200, json={"real_balance": "100.03"})
            if path.endswith("/gameplay-sources"):
                return httpx.Response(200, json={"policy_version": "2", "policy_hash": "a" * 64, "candidates": []})
            if path == "/api/v1/gameplay/sessions":
                if flag.get("drift"):
                    st["seed_tx"] += 1
                return httpx.Response(201, json={"session_id": "s-1"})
            if path.endswith("/balance"):
                return httpx.Response(200, json={"balance": "5" if flag.get("session_balance") else "0", "currency": "USDT", "rate_source": "identity"})
            return httpx.Response(404, json={"error": "unexpected " + path})

        return Client(settings.load(), transport=httpx.MockTransport(handler)), httpx.Client(transport=httpx.MockTransport(handler))

    cases = [("healthy", {}, 0), ("seed wallet listing answers 500", {"seed_listing": 500}, 1),
             ("seed wallet listing malformed", {"seed_listing": "malformed"}, 1), ("creation credited 5 and added a transaction", {"create_credits": True}, 1),
             ("creation answers 0 but the wallet holds 5 with 1 transaction", {"create_hidden": True}, 1),
             ("session balance 5", {"session_balance": True}, 1), ("a transaction appeared during the run", {"drift": True}, 1)]
    bad = 0
    for name, flag, want in cases:
        c, raw = make(**flag)
        print(f"--- {name} (expected exit {want})")
        got = run(c, raw)
        print(f"    exit {got}")
        bad += got != want
    print("self-test " + ("FAILED" if bad else f"ok: {len(cases)} cases"))
    return 1 if bad else 0


def main() -> int:
    if "--self-test" in sys.argv[1:]:
        return self_test()
    with httpx.Client(timeout=10) as raw:
        return run(Client(settings.load()), raw)


if __name__ == "__main__":
    sys.exit(main())
