"""One method per wallet endpoint the journeys use. Picks the caller the route requires,
adds Idempotency-Key to every mutation, and asserts nothing: it returns the raw response.
"""

import json
import uuid
from decimal import Decimal, localcontext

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

    # withdrawals: R2 wallet commands, legacy admin and player routes, dispatch claims, fence activations
    def r2_command(self, player, op_id, kind, net, fee, *, key=None, policy=None):
        """One `r2.wallet.commands.v1` body (reserve: net payout and fee in decimal strings or Decimals; release and settle carry
        no amounts). `key` replaces the default command id and idempotency key `payment-r2:<op>:<kind>`."""
        key = key or f"payment-r2:{op_id}:{kind}"
        context = {
            "operationId": op_id,
            "tenantId": self.cfg.tenant_id,
            "brandId": self.cfg.brand_id,
            "playerId": player,
            "liabilityOwnerId": "e2e-operator",
            "policyVersion": policy or auth.WITHDRAWAL_POLICY,
        }

        def units(v):
            # money is a decimal string, Decimal or int, never a float (the same rule as amount_str)
            if isinstance(v, bool) or not isinstance(v, str | Decimal | int):
                raise TypeError(f"money amount must be str, Decimal or int, not {type(v).__name__}: {v!r}")
            with localcontext() as ctx:
                ctx.prec = 100  # the default 28 digits would round 1000000000000.000000000000000001
                u = Decimal(v).scaleb(18)
                if not u.is_finite() or u != u.to_integral_value():
                    raise ValueError(f"money amount {v!r} has more than 18 decimals or is not finite")
                return int(u)

        def amount(u):
            with localcontext() as ctx:
                ctx.prec = 100
                return {"baseUnits18": str(u), "currency": "USDT", "value": format(Decimal(u).scaleb(-18).normalize(), "f")}

        if kind == "withdrawal_reserve":
            n, f = units(net), units(fee)
            payload = {
                "amount": amount(n + f),
                "provider": {"paymentProviderId": "e2e-payment-provider", "providerId": "e2e-provider", "providerAccountId": None, "providerCode": "e2e-provider-code"},
                "wallet": {"reason": "withdrawal_reserve", "reference": f"withdrawal:{op_id}"},
                "withdrawal": {"id": op_id, "grossDebit": amount(n + f), "netPayout": amount(n), "playerFee": amount(f), "payoutCurrency": "USDT",
                               "payoutNetwork": None, "feeMode": "FIXED", "quoteId": f"quote-{op_id}", "quoteExpiresAt": "2099-01-01T00:00:00.000Z",
                               "referenceCurrency": "USD", "roundingRule": "ceil_18dp_base_units"},
            }
        else:
            payload = {
                "amount": None,
                "wallet": {"lockId": f"withdrawal:{op_id}", "reference": f"withdrawal:{op_id}"},
                "withdrawal": {"id": op_id, "grossDebit": None, "netPayout": None, "playerFee": None, "payoutCurrency": "USDT", "payoutNetwork": None,
                               "quoteId": f"quote-{op_id}", "providerReference": f"payout-reference-{op_id}"},
            }
        return {"contract_version": "r2.wallet.commands.v1", "command_id": key, "tenant_id": self.cfg.tenant_id, "brand_id": self.cfg.brand_id,
                "player_id": player, "command_kind": kind, "business_operation_id": op_id, "idempotency_key": key,
                "payload_fingerprint": auth.wire_fingerprint(payload), "financial_context": context, "operation_data": {}, "payload": payload}

    def wallet_command(self, command, *, claims=None, header_key=None):
        """POST /api/v1/wallet-commands by matrix-payment with the command-bound claims; `claims` overrides single claims and
        `header_key` the Idempotency-Key header (negative probes only)."""
        extra = auth.withdrawal_command_claims(command, **(claims or {}))
        token = auth.service_token("matrix-payment", self.cfg.tenant_id, self.cfg.brand_id, **extra)
        return self.http.post("/api/v1/wallet-commands", content=dumps_body(command),
                              headers={"authorization": f"Bearer {token}", "idempotency-key": header_key or command["idempotency_key"],
                                       "content-type": "application/json"})

    def admin_withdrawals(self, sub="matrix-api"):
        return self.request("GET", "/api/v1/admin/withdrawals", sub=sub)

    def admin_withdrawal_action(self, wid, action, body=None, sub="matrix-api"):
        return self.request("POST", f"/api/v1/admin/withdrawals/{wid}/{action}", sub=sub, body=body if body is not None else {})

    def cancel_withdrawal(self, user_id, wid, sub="matrix-payment"):
        return self.request("DELETE", f"/api/v1/wallets/{user_id}/withdrawals/{wid}", sub=sub)

    def withdrawal_debit(self, user_id, body, sub="matrix-payment"):
        return self.request("POST", f"/api/v1/wallets/{user_id}/withdrawal-debit", sub=sub, body=body)

    def dispatch_claim(self, body, idem, sub="matrix-payment"):
        return self.request("POST", "/api/v1/withdrawal-dispatch-claims", sub=sub, body=body, idem=idem)

    def release_outcome(self, op_id, params, sub="matrix-payment"):
        return self.request("GET", f"/api/v1/withdrawal-release-outcomes/by-business-key/{op_id}", sub=sub, params=params)

    def fence_activation_create(self, body, idem, sub="matrix-api"):
        return self.request("POST", "/api/v1/admin/withdrawal-dispatch-fence/activations", sub=sub, body=body, idem=idem)

    def fence_activations(self, params=None, sub="matrix-api"):
        return self.request("GET", "/api/v1/admin/withdrawal-dispatch-fence/activations", sub=sub, params=params)

    def fence_activation_revoke(self, attestation_id, body, idem, sub="matrix-api"):
        return self.request("POST", f"/api/v1/admin/withdrawal-dispatch-fence/activations/{attestation_id}/revoke", sub=sub, body=body, idem=idem)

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
