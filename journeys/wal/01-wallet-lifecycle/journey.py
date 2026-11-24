#!/usr/bin/env python3
"""WAL journey: WAL-01..WAL-05 wallet creation, tenant scope, lists, idempotency lookup and bet limit.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/wal/01-wallet-lifecycle/journey.py [--force-fail <check_no>]`.
Environment: E2E_DATABASE_URL (required for the database checks, no default; without it they FAIL, rule 6),
E2E_BASE_URL, E2E_RUN_ID, E2E_EVIDENCE_ROOT, E2E_RESULTS_DIR as in the AUT journey.

Test data: users `e2e_wal_<run>_*` created through the API with a fresh run id; no seed wallet.
A wallet answer that differs from an approved card is a FAIL; the card and the check are never adapted.
"""

import os
import sys
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "WALLET_DIR",
    "/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab",
)

from harness import auth, db, ledger, model_totals, settings
from harness.client import Client, dumps_body
from harness.evidence import Evidence

D = Decimal
ZERO_FIELDS = (
    "real_balance",
    "locked_balance",
    "total_deposited",
    "total_withdrawn",
    "total_wagered",
    "total_won",
)
ROW_KEYS = {
    "id",
    "type",
    "currency",
    "amount",
    "balance_before",
    "balance_after",
    "reference",
    "status",
    "metadata",
    "timestamp",
}


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return (
        Path(root) / HERE.parent.name / HERE.name / "evidence"
        if root
        else HERE / "evidence"
    )


class Journey:
    def __init__(self, ev: Evidence, c: Client, conn):
        self.ev, self.c, self.conn = ev, c, conn
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.rid = uuid.uuid4().hex[:8]
        self.sc, self.n = None, 0

    # -- helpers ---------------------------------------------------------------------------------
    def u(self, tag):
        return f"e2e_wal_{self.rid}_{tag}"

    def key(self, tag):
        return f"e2e-wal-{self.rid}-{tag}"

    def chk(self, sc, text, cond, obs=""):
        if sc != self.sc:
            self.sc, self.n = sc, 0
        self.ev.scenario_id = sc
        self.n += 1
        return self.ev.check(f"{sc} {self.n} {text}", cond, obs)

    @staticmethod
    def body(r):
        try:
            return ledger.loads(r.text)
        except ValueError:
            return None

    def err(self, r):
        b = self.body(r)
        return b.get("error") if isinstance(b, dict) else None

    @staticmethod
    def num(b, k):
        try:
            return ledger.dec(b[k])
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return None

    def refused(self, sc, text, r, status, code):
        return self.chk(
            sc,
            f"{text} -> {status} {code}",
            r.status_code == status and self.err(r) == code,
            f"HTTP {r.status_code} error={self.err(r)!r}",
        )

    def foreign(self, method, path, sub, *, tenant=None, brand=None, params=None, body=None):
        tok = auth.service_token(sub, tenant or self.tenant, brand or self.brand)
        h = {"authorization": f"Bearer {tok}"}
        content = None
        if method != "GET":
            h["idempotency-key"] = f"e2e-{uuid.uuid4()}"
            h["content-type"] = "application/json"
            content = dumps_body(body or {})
        return self.c.http.request(method, path, params=params, content=content, headers=h)

    def wallet(self, user, cur="USDT"):
        r = self.c.get_wallet(user, cur)
        return r, (self.body(r) if r.status_code == 200 else None)

    def total(self, user, cur="USDT"):
        r = self.c.transactions(user, cur)
        b = self.body(r) if r.status_code == 200 else None
        return b["meta"]["total"] if b else None

    def still(self, sc, text, user, bal, rows, cur="USDT", content=None):
        """Rule 5: after a refusal the balance and the number of ledger rows are unchanged.

        content: optional exact ledger rows (type, amount, before, after), oldest first.
        """
        r, w = self.wallet(user, cur)
        got = self.num(w, "real_balance") if w else None
        n = self.total(user, cur)
        ok = r.status_code == 200 and got == D(bal) and n == rows
        obs = f"balance={got} ledger_rows={n}"
        if content is not None:
            seen = [(x["type"], x["amount"], x["before"], x["after"]) for x in ledger.fetch_all(self.c, user, cur)]
            ok = ok and seen == [(t, D(a), D(b), D(c)) for t, a, b, c in content]
            obs += f" rows={[(t, str(a), str(b), str(c)) for t, a, b, c in seen]}"
        self.chk(sc, f"{text} nothing moved", ok, obs)

    def no_wallet(self, sc, user, currencies):
        for cur in currencies:
            r, _ = self.wallet(user, cur)
            self.chk(sc, f"no wallet was created for {user} {cur} (read answers 404 wallet_not_found)", r.status_code == 404 and self.err(r) == "wallet_not_found", f"HTTP {r.status_code}")

    def limit_is(self, sc, text, user, expected):
        """The changed-state field of WAL-05: wallets.bet_limit (database) after a refused update."""
        self.dbq(sc, text, self.db_wallet_sql(), (user, self.tenant, self.brand, "USDT"),
                 lambda rows: len(rows) == 1 and rows[0][4] == expected)

    @staticmethod
    def row_ok(x, cur, amount=None):
        """Every approved field and value of one transaction row (WAL-03)."""
        return (
            ROW_KEYS <= set(x)
            and x["type"] == "credit"
            and x["reference"] == "deposit"
            and x["status"] == "completed"
            and x["currency"] == cur
            and x["metadata"] == {"balance_type": "real"}
            and isinstance(x["id"], str)
            and x["timestamp"] is not None
            and (amount is None or ledger.dec(x["amount"]) == amount)
        )

    def dbq(self, sc, text, sql, params, pred):
        if self.conn is None:
            return self.chk(sc, text, False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        rows = self.conn.execute(sql, params).fetchall()
        return self.chk(sc, text, pred(rows), f"rows={[tuple(str(x) for x in r) for r in rows]}")

    def fund(self, sc, user, amount, cur="USDT", tag="fund"):
        r = self.c.create_wallet(user, cur)
        ok = self.chk(sc, f"setup create {cur} wallet {user} answers 201", r.status_code == 201, f"HTTP {r.status_code}")
        if amount is not None:
            r = self.c.credit(user, amount, currency=cur, idem=self.key(f"{tag}-{user}-{cur}-{amount}"))
            ok &= self.chk(sc, f"setup credit {amount} {cur} answers 200", r.status_code == 200, f"HTTP {r.status_code}")
        return ok

    def db_wallet_sql(self):
        return (
            "select real_balance, locked_balance, status, deposit_limit, bet_limit from wallets "
            "where user_id=%s and tenant_id=%s and brand_id=%s and currency=%s"
        )

    # -- WAL-01 ----------------------------------------------------------------------------------
    def wal01(self):
        sc = "WAL-01"
        a, b, c = self.u("a"), self.u("b"), self.u("c")
        k1 = self.key("create-a")
        r1 = self.c.create_wallet(a, idem=k1)
        w = self.body(r1) or {}
        self.chk(sc, "create wallet answers 201", r1.status_code == 201, f"HTTP {r1.status_code} error={self.err(r1)!r}")
        try:
            uuid.UUID(w["id"])
            datetime.fromisoformat(w["inserted_at"])
            fmt = True
        except (KeyError, ValueError, TypeError):
            fmt = False
        fields = (
            w.get("user_id") == a
            and w.get("tenant_id") == self.tenant
            and w.get("currency") == "USDT"
            and w.get("status") == "active"
            and all(self.num(w, k) == 0 for k in ZERO_FIELDS)
            and self.num(w, "deposit_limit") == 5000
            and fmt
        )
        self.chk(sc, "create body has the card's fields (balances 0, deposit_limit 5000, id, inserted_at)", fields, str({k: v for k, v in w.items()}))
        r2 = self.c.create_wallet(a)
        self.refused(sc, "create again with a new key", r2, 409, "wallet_already_exists")
        self.still(sc, "create again", a, 0, 0)
        r3 = self.c.create_wallet(a, idem=k1)
        self.chk(
            sc,
            "same key replays 201 with x-idempotent-replayed true and the same body",
            r3.status_code == 201 and r3.headers.get("x-idempotent-replayed") == "true" and self.body(r3) == w,
            f"HTTP {r3.status_code} replayed={r3.headers.get('x-idempotent-replayed')} same_body={self.body(r3) == w}",
        )
        r = self.c.create_wallet(b, "BTC")
        self.refused(sc, "create BTC (inactive)", r, 422, "currency_disabled")
        self.no_wallet(sc, b, ("USDT", "BTC"))
        r = self.c.create_wallet(c, "XXX")
        self.refused(sc, "create XXX (not in the catalogue)", r, 422, "currency_not_supported")
        self.no_wallet(sc, c, ("USDT", "XXX"))
        r, got = self.wallet(a)
        self.chk(
            sc,
            "read-back: 200, real 0, locked 0, status active",
            r.status_code == 200 and self.num(got, "real_balance") == 0 and self.num(got, "locked_balance") == 0 and got.get("status") == "active",
            f"HTTP {r.status_code}",
        )
        self.chk(sc, "transaction list is empty (creation writes no row)", self.total(a) == 0, f"total={self.total(a)}")
        lc = self.c.list_currencies(a)
        lb = self.body(lc) or {}
        self.chk(sc, "currency list holds exactly the one USDT wallet", lc.status_code == 200 and [x.get("currency") for x in lb.get("wallets", [])] == ["USDT"], f"HTTP {lc.status_code}")
        self.dbq(
            sc,
            "database: one wallet row for the user, real 0, deposit_limit 5000 x 10^18",
            self.db_wallet_sql(),
            (a, self.tenant, self.brand, "USDT"),
            lambda rows: len(rows) == 1 and rows[0][0] == 0 and rows[0][3] == 5000 * 10**18,
        )
        self.dbq(
            sc,
            "database: no wallet for users _b and _c in any currency, no event for _a",
            "select (select count(*) from wallets where user_id in (%s, %s)), "
            "(select count(*) from transaction_events where user_id = %s)",
            (b, c, a),
            lambda rows: rows[0][0] == 0 and rows[0][1] == 0,
        )

        model_totals.record(self.ev, a, "USDT")  # INV-05 model: created, never funded

    # -- WAL-02 ----------------------------------------------------------------------------------
    def wal02(self):
        sc = "WAL-02"
        user = self.u("t")
        self.fund(sc, user, "50")
        path = f"/api/v1/wallets/{user}"
        r = self.foreign("GET", path, "matrix-api", tenant="e2e-other-tenant", params={"currency": "USDT"})
        self.refused(sc, "other tenant reads the wallet", r, 404, "wallet_not_found")
        self.still(sc, "other tenant read", user, 50, 1, content=[("credit", 50, 0, 50)])
        r = self.foreign("GET", path + "/transactions", "matrix-api", tenant="e2e-other-tenant", params={"currency": "USDT"})
        b = self.body(r) or {}
        self.chk(
            sc,
            "other tenant lists transactions -> 200, empty data, meta total 0 page 1 per_page 20 pages 0",
            r.status_code == 200 and b.get("data") == [] and b.get("meta") == {"total": 0, "page": 1, "per_page": 20, "pages": 0},
            f"HTTP {r.status_code} body={r.text[:200]}",
        )
        self.still(sc, "other tenant list", user, 50, 1, content=[("credit", 50, 0, 50)])
        r = self.foreign("POST", path + "/credit", "matrix-payment", tenant="e2e-other-tenant", body={"amount": "1", "currency": "USDT"})
        self.refused(sc, "other tenant credits the wallet", r, 404, "wallet_not_found")
        self.still(sc, "other tenant credit", user, 50, 1, content=[("credit", 50, 0, 50)])
        r = self.foreign("GET", path, "matrix-api", brand="e2e-other-brand", params={"currency": "USDT"})
        self.refused(sc, "other brand reads the wallet", r, 404, "wallet_not_found")
        self.still(sc, "other brand read", user, 50, 1, content=[("credit", 50, 0, 50)])
        self.dbq(
            sc,
            "database: nothing for the user under another tenant or brand; real wallet holds 50 x 10^18",
            "select (select count(*) from wallets where user_id = %s and (tenant_id <> %s or brand_id <> %s)), "
            "(select count(*) from transaction_events where user_id = %s and (tenant_id <> %s or brand_id <> %s)), "
            "(select real_balance from wallets where user_id = %s and tenant_id = %s and brand_id = %s and currency = 'USDT')",
            (user, self.tenant, self.brand) * 3,
            lambda rows: rows[0][0] == 0 and rows[0][1] == 0 and rows[0][2] == 50 * 10**18,
        )

        model_totals.record(self.ev, user, "USDT", D=50)

    # -- WAL-03 ----------------------------------------------------------------------------------
    def wal03(self):
        sc = "WAL-03"
        user = self.u("p")
        self.fund(sc, user, "1", tag="c1")
        for amt in ("2", "3"):
            r = self.c.credit(user, amt, idem=self.key(f"c{amt}-{user}"))
            self.chk(sc, f"setup credit {amt} answers 200", r.status_code == 200, f"HTTP {r.status_code}")
        self.fund(sc, user, "5", cur="USDC")
        for sub in ("matrix-api", "matrix-payment"):
            r = self.c.list_currencies(user, sub=sub)
            b = self.body(r) or {}
            ws = {w.get("currency"): w for w in b.get("wallets", [])}
            ok = r.status_code == 200 and b.get("user_id") == user and set(ws) == {"USDC", "USDT"} and len(b["wallets"]) == 2
            for cur, bal in (("USDT", 6), ("USDC", 5)):
                w = ws.get(cur, {})
                ok = ok and (
                    w.get("status") == "active"
                    and w.get("id")
                    and self.num(w, "real_balance") == bal
                    and self.num(w, "locked_balance") == 0
                    and self.num(w, "available_for_play") == bal
                    and self.num(w, "available_for_withdrawal") == bal
                    and all(self.num(w, k) is not None for k in ZERO_FIELDS[2:])
                    and self.num(w, "total_deposited") == bal
                )
            self.chk(sc, f"list currencies by {sub} -> 200 with USDC 5 and USDT 6", bool(ok), f"HTTP {r.status_code} currencies={sorted(ws)}")

        def page(cur, **q):
            r = self.c.request("GET", f"/api/v1/wallets/{user}/transactions", sub="matrix-api", params={"currency": cur, **q})
            return r, (self.body(r) if r.status_code == 200 else None) or {}

        def amounts(b):
            return [self.num(x, "amount") for x in b.get("data", [])]

        r, b = page("USDT", page=1, per_page=2)
        def rows_ok(b, cur, want):
            d = b.get("data", [])
            return len(d) == len(want) and all(self.row_ok(x, cur, a) for x, a in zip(d, want, strict=True))

        self.chk(sc, "page 1 per_page 2 -> rows 3 then 2, meta total 3 page 1 per_page 2 pages 2",
                 r.status_code == 200 and amounts(b) == [3, 2] and b["meta"] == {"total": 3, "page": 1, "per_page": 2, "pages": 2} and rows_ok(b, "USDT", [3, 2]), r.text[:300])
        r, b = page("USDT", page=2, per_page=2)
        self.chk(sc, "page 2 -> one row 1, meta page 2 total 3 pages 2",
                 r.status_code == 200 and amounts(b) == [1] and b["meta"] == {"total": 3, "page": 2, "per_page": 2, "pages": 2} and rows_ok(b, "USDT", [1]), r.text[:300])
        r, b = page("USDT", page=3, per_page=2)
        self.chk(sc, "page 3 -> empty data, meta page 3 total 3 pages 2",
                 r.status_code == 200 and b.get("data") == [] and b["meta"] == {"total": 3, "page": 3, "per_page": 2, "pages": 2}, r.text[:300])
        r, b = page("USDC")
        self.chk(sc, "currency=USDC -> one row 5, meta total 1",
                 r.status_code == 200 and amounts(b) == [5] and b["meta"]["total"] == 1 and rows_ok(b, "USDC", [5]), r.text[:300])
        r, b = page("USDT", type="credit")
        self.chk(sc, "type=credit -> 3 rows", r.status_code == 200 and rows_ok(b, "USDT", [3, 2, 1]), r.text[:200])
        r, _ = page("USDT", page=0)
        self.refused(sc, "page=0", r, 400, "invalid_pagination")
        self.still(sc, "page=0", user, 6, 3)
        r, b = page("USDT", per_page=1000)
        self.chk(sc, "per_page=1000 -> 200 with meta per_page 100 and the three rows", r.status_code == 200 and b["meta"]["per_page"] == 100 and rows_ok(b, "USDT", [3, 2, 1]), r.text[:200])
        self.still(sc, "after the reads", user, 6, 3)
        rows = ledger.fetch_all(self.c, user, "USDT")
        self.chk(sc, "USDT chain is 0->1, 1->3, 3->6 with no break",
                 [(r["amount"], r["before"], r["after"]) for r in rows] == [(1, 0, 1), (2, 1, 3), (3, 3, 6)] and not ledger.chain_breaks(rows),
                 str([(str(r["amount"]), str(r["before"]), str(r["after"])) for r in rows]))
        self.dbq(
            sc,
            "database: three credit rows 1, 2, 3; newest balance_after equals wallets.real_balance 6",
            "select e.type, e.amount, e.balance_before, e.balance_after, w.real_balance from transaction_events e "
            "join wallets w on w.id = e.wallet_id where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT' "
            "order by e.inserted_at, e.id",
            (user, self.tenant, self.brand),
            lambda rows: [(str(x[0]), db.from_storage(x[1]), db.from_storage(x[2]), db.from_storage(x[3])) for x in rows]
            == [("credit", 1, 0, 1), ("credit", 2, 1, 3), ("credit", 3, 3, 6)]
            and all(x[4] == 6 * 10**18 for x in rows),
        )

        model_totals.record(self.ev, user, "USDT", D=6)
        model_totals.record(self.ev, user, "USDC", D=5)

    # -- WAL-04 ----------------------------------------------------------------------------------
    def wal04(self):
        sc = "WAL-04"
        k1, k2 = self.u("k1"), self.u("k2")
        look, rev, shared = self.key("look"), self.key("rev"), self.key("shared")
        self.fund(sc, k1, None)
        self.fund(sc, k2, None)
        for amt, key, user in (("100", look, k1), ("7", rev, k1)):
            r = self.c.credit(user, amt, idem=key)
            self.chk(sc, f"setup credit {amt} with key {key[-8:]} answers 200", r.status_code == 200, f"HTTP {r.status_code}")
        rows = ledger.fetch_all(self.c, k1)
        by_amt = {r["amount"]: r["id"] for r in rows}
        r = self.c.reverse(k1, by_amt.get(D(7)), idem=self.key("rev-op"))
        self.chk(sc, "setup reverse of the 7 credit answers 200", r.status_code == 200, f"HTTP {r.status_code} error={self.err(r)!r}")
        for amt, user in (("3", k1), ("4", k2)):
            r = self.c.credit(user, amt, idem=shared)
            self.chk(sc, f"setup credit {amt} for {user[-2:]} with the shared key answers 200", r.status_code == 200, f"HTTP {r.status_code}")
        eid = by_amt.get(D(100))
        want = {
            "type": "credit",
            "status": "completed",
            "currency": "USDT",
            "user_id": k1,
            "tenant_id": self.tenant,
            "brand_id": self.brand,
            "idempotency_key": look,
            "reference": "deposit",
            "balance_type": "real",
        }

        def lookup_ok(r):
            b = self.body(r) or {}
            e = b.get("event") or {}
            return (r.status_code == 200 and b.get("contract_version") == 1 and b.get("status") == "ok"
                    and e.get("id") == eid and self.num(e, "amount") == 100
                    and all(e.get(k) == v for k, v in want.items()) and "metadata" in e and "timestamp" in e)

        for sub in ("matrix-api", "matrix-payment", "matrix-games"):
            r = self.c.lookup_by_idempotency_key(look, player_id=k1, sub=sub)
            self.chk(sc, f"lookup of the 100 credit by {sub} with player_id -> 200 and the original event", lookup_ok(r), f"HTTP {r.status_code} {r.text[:200]}")
        r = self.c.lookup_by_idempotency_key(look)
        self.chk(sc, "lookup without player_id -> 200 and the same event", lookup_ok(r), f"HTTP {r.status_code}")
        def both(text):
            self.still(sc, f"{text}, user _k1", k1, 103, 4)
            self.still(sc, f"{text}, user _k2", k2, 4, 1)

        r = self.c.lookup_by_idempotency_key(self.key("unused"), player_id=k1)
        self.refused(sc, "lookup of an unused key", r, 404, "transaction_not_found")
        both("unused key")
        r = self.c.lookup_by_idempotency_key(rev, player_id=k1)
        self.refused(sc, "lookup of the reversed credit's key", r, 409, "transaction_reversed")
        both("reversed key")
        r = self.foreign("GET", f"/api/v1/transactions/by-idempotency-key/{look}", "matrix-api", tenant="e2e-other-tenant", params={"player_id": k1})
        self.refused(sc, "lookup with a token of another tenant", r, 404, "transaction_not_found")
        both("other tenant")
        r = self.c.lookup_by_idempotency_key(shared)
        self.refused(sc, "shared key without player_id", r, 409, "ambiguous_idempotency_key")
        both("shared key without player_id")
        for user, amt in ((k1, 3), (k2, 4)):
            r = self.c.lookup_by_idempotency_key(shared, player_id=user)
            e = (self.body(r) or {}).get("event") or {}
            self.chk(sc, f"shared key with player_id {user[-2:]} -> 200 amount {amt}", r.status_code == 200 and self.num(e, "amount") == amt and e.get("user_id") == user, f"HTTP {r.status_code}")
        self.still(sc, "after the lookups, user _k1", k1, 103, 4)
        self.still(sc, "after the lookups, user _k2", k2, 4, 1)
        self.dbq(
            sc,
            "database: the shared key has exactly one event per player; the original credit row is untouched",
            "select (select array_agg(user_id order by user_id) from transaction_events where idempotency_key = %s and tenant_id = %s), "
            "(select status from transaction_events where idempotency_key = %s and tenant_id = %s and user_id = %s)",
            (shared, self.tenant, look, self.tenant, k1),
            lambda rows: sorted(rows[0][0] or []) == sorted([k1, k2]) and rows[0][1] == "completed",
        )

        model_totals.record(self.ev, k1, "USDT", D=110, X=7)
        model_totals.record(self.ev, k2, "USDT", D=4)

    # -- WAL-05 ----------------------------------------------------------------------------------
    def wal05(self):
        sc = "WAL-05"
        user = self.u("b")
        self.fund(sc, user, "100")

        def limit_db(text, expected):
            self.dbq(sc, text, self.db_wallet_sql(), (user, self.tenant, self.brand, "USDT"),
                     lambda rows: len(rows) == 1 and rows[0][4] == expected)

        def debit_ok(amount, balance):
            r = self.c.debit(user, amount)
            b = self.body(r) or {}
            self.chk(sc, f"debit {amount} -> 200 balance {balance} deducted {amount}",
                     r.status_code == 200 and self.num(b, "balance") == D(balance) and self.num(b, "deducted") == D(amount), f"HTTP {r.status_code} {r.text[:160]}")

        r = self.c.set_bet_limit(user, "10")
        self.chk(sc, "set limit 10 -> 200 with bet_limit 10", r.status_code == 200 and (self.body(r) or {}).get("bet_limit") == "10" and (self.body(r) or {}).get("user_id") == user, f"HTTP {r.status_code} {r.text[:120]}")
        limit_db("database: wallets.bet_limit is 10 x 10^18", 10 * 10**18)
        r = self.c.debit(user, "10.01")
        self.refused(sc, "debit 10.01 above the limit", r, 422, "bet_limit_exceeded")
        self.still(sc, "debit above the limit", user, 100, 2)
        self.limit_is(sc, "database: wallets.bet_limit still 10 x 10^18 after the refused debit", user, 10 * 10**18)
        debit_ok("10", "90")
        debit_ok("9.99", "80.01")
        r = self.c.set_bet_limit(user, None)
        b = self.body(r) or {}
        self.chk(sc, "clear limit -> 200 with user_id and bet_limit null", r.status_code == 200 and b.get("user_id") == user and "bet_limit" in b and b["bet_limit"] is None, f"HTTP {r.status_code} {r.text[:120]}")
        limit_db("database: wallets.bet_limit is NULL", None)
        debit_ok("50", "30.01")
        r = self.c.set_bet_limit(user, "0")
        self.refused(sc, "set limit 0", r, 422, "invalid_amount")
        self.still(sc, "limit 0", user, "30.01", 6)
        self.limit_is(sc, "database: wallets.bet_limit still NULL after the refused limit 0", user, None)
        r = self.c.set_bet_limit(user, "10", sub="matrix-payment")
        self.refused(sc, "set limit by matrix-payment", r, 403, "service_subject_forbidden")
        self.still(sc, "limit by the wrong caller", user, "30.01", 6)
        self.limit_is(sc, "database: wallets.bet_limit still NULL after the refused caller", user, None)
        nobody = self.u("nobody")
        r = self.c.set_bet_limit(nobody, "10")
        self.refused(sc, "set limit for a user without a wallet", r, 404, "wallet_not_found")
        r, _ = self.wallet(nobody)
        self.chk(sc, "no wallet was created for the user without a wallet", r.status_code == 404, f"HTTP {r.status_code}")
        rows = ledger.fetch_all(self.c, user)
        got = [(x["type"], x["amount"], x["before"], x["after"]) for x in rows]
        tiny = D("0.000000000000000001")
        exp = [("credit", 100, 0, 100), ("bet_limit_change", 10, 0, 10), ("debit", 10, 100, 90), ("debit", D("9.99"), 90, D("80.01")),
               ("bet_limit_change", tiny, 10, 0), ("debit", 50, D("80.01"), D("30.01"))]
        self.chk(sc, "ledger rows in order: credit, limit set, 2 debits, limit cleared, debit", got == exp, str([(a, str(b), str(c), str(d)) for a, b, c, d in got]))
        r, w = self.wallet(user)
        self.chk(sc, "read-back: balance 30.01 and total_wagered 69.99", r.status_code == 200 and self.num(w, "real_balance") == D("30.01") and self.num(w, "total_wagered") == D("69.99"), f"HTTP {r.status_code}")
        self.dbq(sc, "database: real_balance 30.01 x 10^18 and four debit/credit rows plus two limit rows",
                 "select w.real_balance, count(e.id) from wallets w join transaction_events e on e.wallet_id = w.id "
                 "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT' group by w.real_balance",
                 (user, self.tenant, self.brand), lambda rows: len(rows) == 1 and rows[0][0] == D("30.01") * SCALE and rows[0][1] == 6)

        model_totals.record(self.ev, user, "USDT", D=100, S="69.99")

    def run(self):
        self.sc = "WAL-01"
        if self.conn is None:
            self.chk("WAL-01", "database session is read-only", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        else:
            ro = self.conn.execute("show default_transaction_read_only").fetchone()[0]
            self.chk("WAL-01", "database session is read-only", ro == "on", f"default_transaction_read_only={ro}")
        for step in (self.wal01, self.wal02, self.wal03, self.wal04, self.wal05):
            step()


SCALE = 10**18


def main() -> int:
    ev = Evidence.from_argv(
        "WAL",
        "01-wallet-lifecycle",
        "WAL-01",
        evidence_dir=evidence_dir(),
        run_id=os.environ.get("E2E_RUN_ID"),
        results_dir=os.environ.get("E2E_RESULTS_DIR"),
    )
    conn = None
    try:
        url = settings.load().database_url
        conn = db.connect(url) if url else None
        Journey(ev, Client(), conn).run()
    except Exception as exc:  # noqa: BLE001  rule 8: a crash is a FAIL, never a silent exit
        ev.crash(exc)
    finally:
        if conn is not None:
            conn.close()
    return ev.finish()


if __name__ == "__main__":
    sys.exit(main())
