#!/usr/bin/env python3
"""AUT journey: AUT-01..AUT-10 hostile and wrong callers are refused, then AUT-09 proves nothing moved.

Cards: journeys/CATALOG.md (approved 2026-11-24). Run alone:
`uv run python journeys/aut/01-hostile-callers/journey.py [--force-fail <check_no>]`.
Environment:
- E2E_DATABASE_URL (required for the AUT-09 database checks, there is no default): set it in your shell with
  `export E2E_DATABASE_URL=<url of the lab database>`. Without it AUT-09 checks 3 to 5 FAIL (rule 6).
- E2E_BASE_URL (default http://127.0.0.1:4001).
- Optional, set by the caller: E2E_RUN_ID (run_all.py sets it so all journeys share one result file),
  E2E_EVIDENCE_ROOT (evidence goes to <root>/aut/01-hostile-callers/evidence instead of the journey folder),
  E2E_RESULTS_DIR (default: results/).

Every refusal is followed by a nothing-moved check (rule 5); the player holds 100 throughout.
"""

import os
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "WALLET_DIR",
    "/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab",
)

from harness import auth, db, keys, ledger, settings
from harness.client import Client, dumps_body
from harness.evidence import Evidence

HUNDRED = Decimal(100)
SCALE = 10**18


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return (
        Path(root) / HERE.parent.name / HERE.name / "evidence"
        if root
        else HERE / "evidence"
    )


class Journey:
    def __init__(self, ev: Evidence, c: Client):
        self.ev, self.c = ev, c
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.user = f"e2e_aut_{uuid.uuid4().hex[:10]}"
        self.body = dumps_body(
            {"amount": "1", "currency": "USDT", "reference": "deposit"}
        )
        self.credit_path = f"/api/v1/wallets/{self.user}/credit"

    # -- helpers ---------------------------------------------------------------------------------
    def token(self, sub="matrix-payment", **kw) -> str:
        return auth.service_token(sub, kw.pop("tenant", self.tenant), self.brand, **kw)

    def bearer(self, tok) -> tuple[str, str]:
        return ("authorization", f"Bearer {tok}")

    def send(self, method, path, headers, body=b"{}"):
        h = [*headers, ("content-type", "application/json")]
        return self.c.http.request(
            method, path, headers=h, content=body if method != "GET" else None
        )

    def credit(self, headers, idem=True):
        h = [*headers, ("idempotency-key", f"e2e-{uuid.uuid4()}")] if idem else headers
        return self.send("POST", self.credit_path, h, self.body)

    @staticmethod
    def code(resp) -> str | None:
        try:
            body = resp.json()
        except ValueError:
            return None
        return body.get("error") if isinstance(body, dict) else None

    def unchanged(self, label: str) -> None:
        """Rule 5: after a refusal the balance is still 100 and the ledger still has its one row."""
        w = self.c.get_wallet(self.user)
        t = self.c.transactions(self.user)
        bal = (
            ledger.dec(ledger.loads(w.text).get("real_balance", "-1"))
            if w.status_code == 200
            else None
        )
        rows = len(ledger.loads(t.text)["data"]) if t.status_code == 200 else None
        self.ev.check(
            f"{label} nothing moved",
            w.status_code == 200
            and t.status_code == 200
            and bal == HUNDRED
            and rows == 1,
            f"balance={bal} ledger_rows={rows}",
        )

    def refused(self, label: str, resp, status: int, code: str) -> None:
        self.ev.check(
            f"{label} -> {status} {code}",
            resp.status_code == status and self.code(resp) == code,
            f"HTTP {resp.status_code} error={self.code(resp)!r}",
        )
        self.unchanged(label)

    # -- scenarios -------------------------------------------------------------------------------
    def setup(self):
        ev, c = self.ev, self.c
        ev.scenario_id = "AUT-09"
        r = c.create_wallet(self.user)
        ev.check(
            "AUT-09 setup 1 create wallet answers 201",
            r.status_code == 201,
            f"HTTP {r.status_code}",
        )
        r = c.credit(self.user, "100")
        ev.check(
            "AUT-09 setup 2 credit 100 answers 200",
            r.status_code == 200,
            f"HTTP {r.status_code}",
        )
        w = c.get_wallet(self.user)
        bal = (
            ledger.dec(ledger.loads(w.text).get("real_balance", "-1"))
            if w.status_code == 200
            else None
        )
        ev.check("AUT-09 setup 3 balance is 100", bal == HUNDRED, f"balance={bal}")

    def aut01(self):
        self.ev.scenario_id = "AUT-01"
        self.refused(
            "AUT-01a no Authorization header",
            self.credit([]),
            401,
            "missing_bearer_token",
        )
        self.refused(
            "AUT-01b malformed token value",
            self.credit([("authorization", "Bearer garbage")]),
            401,
            "invalid_bearer_token",
        )
        self.refused(
            "AUT-01c Authorization without scheme prefix",
            self.credit([("authorization", "garbage")]),
            401,
            "invalid_bearer_token",
        )

    def aut02(self):
        self.ev.scenario_id = "AUT-02"
        for label, claim, code in [
            ("AUT-02a wrong audience", {"aud": "urn:other"}, "invalid_jwt_audience"),
            ("AUT-02b wrong env", {"env": "production"}, "invalid_jwt_env"),
            (
                "AUT-02c wrong issuer",
                {"iss": "urn:dragoon-matrix:matrix-payment:other"},
                "invalid_jwt_issuer",
            ),
        ]:
            self.refused(
                label, self.credit([self.bearer(self.token(**claim))]), 401, code
            )

    def aut03(self):
        self.ev.scenario_id = "AUT-03"
        now = int(time.time())
        cases = [
            ("AUT-03a expired", self.token(now=now - 120, ttl=55), "expired_jwt"),
            (
                "AUT-03b lifetime over 60 s",
                self.token(now=now, exp=now + 120),
                "invalid_jwt_iat",
            ),
            ("AUT-03c empty jti", self.token(jti=""), "invalid_jwt_jti"),
        ]
        for label, tok, code in cases:
            self.refused(label, self.credit([self.bearer(tok)]), 401, code)

    def aut04(self):
        self.ev.scenario_id = "AUT-04"
        unknown = self.token(kid="payment-unknown-001")
        self.refused(
            "AUT-04a unknown kid",
            self.credit([self.bearer(unknown)]),
            401,
            "unknown_jwt_kid",
        )
        other = self.token(private_pem=keys.private_key_pem("matrix-api"))
        self.refused(
            "AUT-04b key of another caller",
            self.credit([self.bearer(other)]),
            401,
            "invalid_jwt_signature",
        )

    def aut05(self):
        self.ev.scenario_id = "AUT-05"
        self.refused(
            "AUT-05 games token on credit",
            self.credit([self.bearer(self.token("matrix-games"))]),
            403,
            "service_subject_forbidden",
        )

    def aut06(self):
        self.ev.scenario_id = "AUT-06"
        h = [self.bearer(self.token()), ("x-tenant-id", "e2e-other-tenant")]
        self.refused(
            "AUT-06a header tenant differs from token",
            self.credit(h),
            400,
            "tenant_id_mismatch",
        )
        self.refused(
            "AUT-06b token without tenant",
            self.credit([self.bearer(self.token(tenant=""))]),
            400,
            "missing_tenant_id",
        )

    def aut07(self):
        self.ev.scenario_id = "AUT-07"
        two_auth = [self.bearer(self.token()), self.bearer(self.token())]
        self.refused(
            "AUT-07a duplicate authorization",
            self.credit(two_auth),
            400,
            "duplicate_authorization_header",
        )
        two_tenant = [
            self.bearer(self.token()),
            ("x-tenant-id", self.tenant),
            ("x-tenant-id", self.tenant),
        ]
        self.refused(
            "AUT-07b duplicate x-tenant-id",
            self.credit(two_tenant),
            400,
            "duplicate_tenant_id_header",
        )

    def aut08(self):
        # plain httpx + a harness token (card assumption); harness/client.py always adds the key
        self.ev.scenario_id = "AUT-08"
        h = [self.bearer(self.token())]
        self.refused(
            "AUT-08a no Idempotency-Key",
            self.credit(h, idem=False),
            400,
            "missing_idempotency_key",
        )
        two = [*h, ("idempotency-key", "e2e-a"), ("idempotency-key", "e2e-b")]
        self.refused(
            "AUT-08b duplicate Idempotency-Key",
            self.credit(two, idem=False),
            400,
            "duplicate_idempotency_key_header",
        )

    def aut10(self):
        self.ev.scenario_id = "AUT-10"
        u = self.user
        groups = [  # (group, method, path, callers that must be refused)
            (
                "1 shared read",
                "GET",
                f"/api/v1/wallets/{u}?currency=USDT",
                ["matrix-games"],
            ),
            (
                "2 api-only read",
                "GET",
                f"/api/v1/wallets/{u}/gameplay-sources",
                ["matrix-payment", "matrix-games"],
            ),
            (
                "3a api-only write",
                "POST",
                "/api/v1/wallets",
                ["matrix-payment", "matrix-games"],
            ),
            (
                "3b api-only write",
                "POST",
                "/api/v1/reconciliation/run",
                ["matrix-payment", "matrix-games"],
            ),
            (
                "4 payment+api read",
                "GET",
                "/api/v1/admin/currencies/stablecoin-status",
                ["matrix-games"],
            ),
            ("5 payment+api write", "POST", self.credit_path, ["matrix-games"]),
            (
                "6 payment-only write",
                "POST",
                f"/api/v1/wallets/{u}/withdrawal-debit",
                ["matrix-api", "matrix-games"],
            ),
            (
                "7 games gameplay",
                "GET",
                "/api/v1/gameplay/sessions/s1/balance",
                ["matrix-api", "matrix-payment"],
            ),
            (
                "8 igameforge",
                "POST",
                "/api/v1/provider/igameforge/balance",
                ["matrix-api", "matrix-payment"],
            ),
        ]
        for group, method, path, subs in groups:
            for sub in subs:
                h = [self.bearer(self.token(sub))]
                if method == "POST":
                    h.append(("idempotency-key", f"e2e-{uuid.uuid4()}"))
                label = f"AUT-10 group {group} {sub} {method} {path.split('?')[0]}"
                self.refused(
                    label, self.send(method, path, h), 403, "service_subject_forbidden"
                )

    def aut09(self):
        """Last: balance, ledger and database row are exactly as after setup."""
        ev, c = self.ev, self.c
        ev.scenario_id = "AUT-09"
        w = c.get_wallet(self.user)
        bal = (
            ledger.dec(ledger.loads(w.text).get("real_balance", "-1"))
            if w.status_code == 200
            else None
        )
        ev.check(
            "AUT-09 1 API balance read is 200 and equals 100",
            w.status_code == 200 and bal == HUNDRED,
            f"balance={bal}",
        )
        rows = ledger.fetch_all(c, self.user)
        one = rows[0] if len(rows) == 1 else {}
        ev.check(
            "AUT-09 2 ledger has exactly one credit 100, before 0, after 100",
            len(rows) == 1
            and one["type"] == "credit"
            and one["amount"] == HUNDRED
            and one["before"] == 0
            and one["after"] == HUNDRED
            and not ledger.chain_breaks(rows),
            f"rows={[(r['type'], str(r['amount']), str(r['before']), str(r['after'])) for r in rows]}",
        )
        url = settings.load().database_url
        if url is None:
            msg = "E2E_DATABASE_URL is not set: export E2E_DATABASE_URL=<url of the lab database>"
            ev.check("AUT-09 3 database session is read-only", False, msg)
            ev.check("AUT-09 4 wallets.real_balance is 100 x 10^18", False, msg)
            ev.check(
                "AUT-09 5 database has exactly one credit event 100 x 10^18, before 0, after 100 x 10^18",
                False,
                msg,
            )
            return
        with db.connect(url) as conn:
            ro = conn.execute("show default_transaction_read_only").fetchone()[0]
            ev.check(
                "AUT-09 3 database session is read-only",
                ro == "on",
                f"default_transaction_read_only={ro}",
            )
            wal = conn.execute(
                "select real_balance from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency='USDT'",
                (self.user, self.tenant, self.brand),
            ).fetchall()
            ev.check(
                "AUT-09 4 wallets.real_balance is 100 x 10^18",
                len(wal) == 1
                and wal[0][0] == 100 * SCALE
                and db.from_storage(wal[0][0]) == HUNDRED,
                f"rows={len(wal)} real_balance={wal[0][0] if wal else None}",
            )
            ev_rows = conn.execute(
                "select e.type, e.amount, e.balance_before, e.balance_after from transaction_events e "
                "join wallets w on w.id = e.wallet_id "
                "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT'",
                (self.user, self.tenant, self.brand),
            ).fetchall()
            ok = (
                len(ev_rows) == 1
                and str(ev_rows[0][0]) == "credit"
                and ev_rows[0][1] == 100 * SCALE
                and ev_rows[0][2] == 0
                and ev_rows[0][3] == 100 * SCALE
            )
            ev.check(
                "AUT-09 5 database has exactly one credit event 100 x 10^18, before 0, after 100 x 10^18",
                ok,
                f"rows={[(str(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in ev_rows]}",
            )


def main() -> int:
    ev = Evidence.from_argv(
        "AUT",
        "01-hostile-callers",
        "AUT-09",
        evidence_dir=evidence_dir(),
        run_id=os.environ.get("E2E_RUN_ID"),
        results_dir=os.environ.get("E2E_RESULTS_DIR"),
    )
    try:
        j = Journey(ev, Client())
        j.setup()
        for step in (
            j.aut01,
            j.aut02,
            j.aut03,
            j.aut04,
            j.aut05,
            j.aut06,
            j.aut07,
            j.aut08,
            j.aut10,
            j.aut09,
        ):
            step()
    except Exception as exc:  # noqa: BLE001  rule 8: a crash is a FAIL, never a silent exit
        ev.crash(exc)
    return ev.finish()


if __name__ == "__main__":
    sys.exit(main())
