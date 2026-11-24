"""One method per wallet endpoint the journeys use. Picks the caller the route requires,
adds Idempotency-Key to every mutation, and asserts nothing: it returns the raw response.
"""

import json
import uuid
from decimal import Decimal

import httpx

from harness import auth, keys, settings


def _idem() -> str:
    return f"e2e-{uuid.uuid4()}"


def amount_str(amount) -> str:
    """Decimal string for a money amount; floats are refused before any conversion."""
    if isinstance(amount, float):
        raise TypeError("float amount refused; pass a str, int or Decimal")
    return str(amount)


def dumps_body(body: dict) -> bytes:
    """Compact JSON bytes; Decimal is written as a string, floats are refused."""

    def no_floats(o):
        if isinstance(o, float):
            raise TypeError("float not allowed in a request body; use a decimal string")
        if isinstance(o, dict):
            for v in o.values():
                no_floats(v)
        elif isinstance(o, list | tuple):
            for v in o:
                no_floats(v)

    no_floats(body)

    def default(o):
        if isinstance(o, Decimal):
            return str(o)
        raise TypeError(f"{type(o).__name__} not allowed in a request body")

    return json.dumps(body, separators=(",", ":"), default=default).encode()


class Client:
    def __init__(
        self,
        cfg: settings.Settings | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.cfg = cfg or settings.load()
        self.http = httpx.Client(
            base_url=self.cfg.base_url, timeout=self.cfg.timeout_s, transport=transport
        )

    def request(
        self,
        method,
        path,
        *,
        sub=None,
        params=None,
        body=None,
        idem=None,
        headers=None,
        raw=None,
    ):
        h = dict(headers or {})
        if sub:
            h["authorization"] = (
                f"Bearer {auth.service_token(sub, self.cfg.tenant_id, self.cfg.brand_id)}"
            )
        if method != "GET":
            h["idempotency-key"] = idem or _idem()
        content = (
            raw if raw is not None else (dumps_body(body) if body is not None else None)
        )
        if content is not None:
            h["content-type"] = "application/json"
        return self.http.request(
            method, path, params=params, content=content, headers=h
        )

    # infra (no auth)
    def health(self):
        return self.request("GET", "/health")

    def ready(self):
        return self.request("GET", "/ready")

    # reads: matrix-api (matrix-payment is also allowed by the route; pass sub= to try it)
    def get_wallet(self, user_id, currency=None, sub="matrix-api"):
        return self.request(
            "GET",
            f"/api/v1/wallets/{user_id}",
            sub=sub,
            params={"currency": currency or self.cfg.currency},
        )

    def list_currencies(self, user_id, sub="matrix-api"):
        return self.request("GET", f"/api/v1/wallets/{user_id}/currencies", sub=sub)

    def transactions(
        self, user_id, currency=None, page=1, per_page=100, sub="matrix-api"
    ):
        params = {
            "currency": currency or self.cfg.currency,
            "page": page,
            "per_page": per_page,
        }
        return self.request(
            "GET", f"/api/v1/wallets/{user_id}/transactions", sub=sub, params=params
        )

    def lookup_by_idempotency_key(self, key, player_id=None, sub="matrix-games"):
        params = {"player_id": player_id} if player_id else None
        return self.request(
            "GET",
            f"/api/v1/transactions/by-idempotency-key/{key}",
            sub=sub,
            params=params,
        )

    # wallet lifecycle: matrix-api
    def create_wallet(self, user_id, currency=None, **kw):
        body = {
            "user_id": user_id,
            "brand_id": self.cfg.brand_id,
            "currency": currency or self.cfg.currency,
        }
        return self.request(
            "POST", "/api/v1/wallets", sub="matrix-api", body=body, **kw
        )

    # money: matrix-payment
    def credit(self, user_id, amount, reference="deposit", currency=None, **kw):
        body = {
            "amount": amount_str(amount),
            "currency": currency or self.cfg.currency,
            "reference": reference,
        }
        return self.request(
            "POST",
            f"/api/v1/wallets/{user_id}/credit",
            sub="matrix-payment",
            body=body,
            **kw,
        )

    def debit(self, user_id, amount, reference="bet", currency=None, **kw):
        body = {
            "amount": amount_str(amount),
            "currency": currency or self.cfg.currency,
            "reference": reference,
        }
        return self.request(
            "POST",
            f"/api/v1/wallets/{user_id}/debit",
            sub="matrix-payment",
            body=body,
            **kw,
        )

    def set_bet_limit(self, user_id, limit, currency=None, sub="matrix-api", **kw):
        """limit=None clears the bet limit."""
        body = {
            "currency": currency or self.cfg.currency,
            "limit": None if limit is None else amount_str(limit),
        }
        return self.request(
            "POST", f"/api/v1/wallets/{user_id}/bet-limit", sub=sub, body=body, **kw
        )

    def reverse(self, user_id, original_event_id, currency=None, **kw):
        body = {
            "currency": currency or self.cfg.currency,
            "original_event_id": original_event_id,
        }
        return self.request(
            "POST",
            f"/api/v1/wallets/{user_id}/reverse",
            sub="matrix-payment",
            body=body,
            **kw,
        )

    # seamless gameplay sessions: matrix-games token with the signed session claim (docs/contracts/gameplay-api-v1.md)
    def _games_headers(self, player_id, operations, provider_id, environment=None):
        claim = auth.gameplay_session_claim(
            player_id, operations, provider_id, environment or keys.ENVIRONMENT
        )
        tok = auth.service_token(
            "matrix-games",
            self.cfg.tenant_id,
            self.cfg.brand_id,
            wallet_gameplay_session=claim,
        )
        return {"authorization": f"Bearer {tok}"}

    def gameplay_sources(
        self, user_id, game_id, provider_id, environment, currency=None
    ):
        """matrix-api read: policy_version and policy_hash for launch, and the candidate wallets."""
        params = {
            "game_id": game_id,
            "provider_id": provider_id,
            "provider_environment": environment,
            "accepted_currencies": currency or self.cfg.currency,
        }
        return self.request(
            "GET",
            f"/api/v1/wallets/{user_id}/gameplay-sources",
            sub="matrix-api",
            params=params,
        )

    def launch_session(
        self,
        player_id,
        source_wallet_id,
        game_id,
        provider_id,
        policy_version,
        policy_hash,
        launch_attempt_id,
        environment=None,
        currency=None,
        operations=("launch_session",),
    ):
        """Creates one pending session (no money). Idempotency-Key must equal launch_attempt_id."""
        env = environment or keys.ENVIRONMENT
        body = {
            "launch_attempt_id": launch_attempt_id,
            "source_wallet_id": source_wallet_id,
            "game_id": game_id,
            "provider_id": provider_id,
            "provider_environment": env,
            "accepted_currencies": [currency or self.cfg.currency],
            "policy_version": str(policy_version),
            "policy_hash": policy_hash,
        }
        return self.request(
            "POST",
            "/api/v1/gameplay/sessions",
            headers=self._games_headers(player_id, operations, provider_id, env),
            body=body,
            idem=launch_attempt_id,
        )

    def session_balance(
        self,
        session_id,
        player_id,
        provider_id,
        environment=None,
        operations=("read_session_balance",),
    ):
        return self.request(
            "GET",
            f"/api/v1/gameplay/sessions/{session_id}/balance",
            headers=self._games_headers(player_id, operations, provider_id, environment),
        )

    def gameplay_post(self, path, player_id, provider_id, operations, body, idem, environment=None):
        """Any POST under /api/v1/gameplay (bind, bets, wins, refunds, close) with a matrix-games session token."""
        return self.request(
            "POST",
            f"/api/v1/gameplay{path}",
            headers=self._games_headers(player_id, operations, provider_id, environment),
            body=body,
            idem=idem,
        )

    def gameplay_get(self, path, player_id, provider_id, operations, environment=None):
        return self.request(
            "GET",
            f"/api/v1/gameplay{path}",
            headers=self._games_headers(player_id, operations, provider_id, environment),
        )

    # provider credentials (admin API, matrix-api): register the public key a signed callback is verified with
    def register_provider(self, provider_id, public_key_pem, ip_whitelist, **kw):
        body = {"public_key_pem": public_key_pem, "ip_whitelist": list(ip_whitelist)}
        return self.request(
            "POST",
            f"/api/v1/admin/providers/{provider_id}/credentials",
            sub="matrix-api",
            body=body,
            **kw,
        )

    def deactivate_provider(self, provider_id, **kw):
        return self.request(
            "POST",
            f"/api/v1/admin/providers/{provider_id}/credentials/deactivate",
            sub="matrix-api",
            body={"reason": "e2e lab reset"},
            **kw,
        )

    def provider_credentials(self):
        return self.request(
            "GET", "/api/v1/admin/providers/credentials", sub="matrix-api"
        )

    # signed provider callbacks: /api/wallet/{bet,win,rollback}; signature over the exact raw body
    def provider_callback(
        self,
        action,
        body,
        *,
        provider_id,
        private_pem,
        idem=None,
        signature=None,
        tenant_id=None,
    ):
        raw = dumps_body(body)
        headers = {
            "x-tenant-id": tenant_id or self.cfg.tenant_id,
            "x-provider-id": provider_id,
            "x-provider-signature": signature
            if signature is not None
            else auth.sign_callback(raw, private_pem),
        }
        return self.request(
            "POST", f"/api/wallet/{action}", raw=raw, headers=headers, idem=idem
        )
