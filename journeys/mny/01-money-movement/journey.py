#!/usr/bin/env python3
"""MNY journey: MNY-01..MNY-08 credit, replay, malformed amounts, debit, reverse, release, USDT decimals, parallel debits.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/mny/01-money-movement/journey.py [--force-fail <check_no>]`.
Environment: E2E_DATABASE_URL (required for the database checks, no default; without it they FAIL, rule 6),
E2E_BASE_URL, E2E_RUN_ID, E2E_EVIDENCE_ROOT, E2E_RESULTS_DIR as in the WAL journey.

Test data: users `e2e_mny_<run>_*` created through the API with a fresh run id; no seed wallet.
Every money step is verified three ways (API read-back, transaction list, database row x 10^18) and every refusal
is followed at once by the same three checks (rule 5). A wallet answer that differs from an approved card is a
FAIL; the card and the check are never adapted (D-W19).
"""

import hashlib
import json
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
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
from harness.client import Client
from harness.evidence import Evidence

D = Decimal
SCALE = 10**18
POLICY = "matrix-payment-e2e-policy-v1"  # lab setting, docker-compose.yml:81 of the wallet


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return (
        Path(root) / HERE.parent.name / HERE.name / "evidence"
        if root
        else HERE / "evidence"
    )


def canonical(v):
    """Canonical JSON of the wallet's wire fingerprint: sorted keys, no spaces, no floats."""
    if isinstance(v, dict):
        return "{" + ",".join(json.dumps(k) + ":" + canonical(v[k]) for k in sorted(v)) + "}"
    if isinstance(v, list):
        return "[" + ",".join(canonical(x) for x in v) + "]"
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, int):
        return str(v)
    raise TypeError(f"unsupported value {v!r}")


def fp(v) -> str:
    return "sha256:" + hashlib.sha256(canonical(v).encode()).hexdigest()


def fmt(units: int) -> str:
    s = format(D(units).scaleb(-18), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def amt(units: int) -> dict:
    return {"baseUnits18": str(units), "currency": "USDT", "value": fmt(units)}


class Journey:
    def __init__(self, ev: Evidence, c: Client, conn):
        self.ev, self.c, self.conn = ev, c, conn
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.rid = uuid.uuid4().hex[:8]
        self.sc, self.n = None, 0
        self.known_ref = None  # set while the checks of a confirmed wallet defect run (D-W19)
        self.group = []  # held rows of that defect: (name, meets the card, exactly the defect, observed)

    # -- helpers ---------------------------------------------------------------------------------
    def u(self, tag):
        return f"e2e_mny_{self.rid}_{tag}"

    def key(self, tag):
        return f"e2e-mny-{self.rid}-{tag}"

    def chk(self, sc, text, cond, obs="", defect=False):
        if sc != self.sc:
            self.sc, self.n = sc, 0
        self.ev.scenario_id = sc
        self.n += 1
        if self.known_ref:
            # confirmed defect (D-W19, JS-01): the rows are held and classified ONCE by flush_known()
            self.group.append((f"{sc} {self.n} {text}", bool(cond), bool(defect), obs))
            return bool(cond)
        return self.ev.check(f"{sc} {self.n} {text}", cond, obs)

    def flush_known(self):
        """One outcome for every held observation of the confirmed defect: KNOWN only if all are the exact signature, FIXED only if all meet the card, else FAIL."""
        out = self.ev.known_group(self.group, self.known_ref, self.ev.scenario_clean(self.sc))
        self.group, self.known_ref = [], None
        return out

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

    def answer(self, sc, text, r, status, body=None, replayed=False, alt=None):
        """Exact status and, when given, the exact body; the replay header only when replayed.
        alt = (status, body): the exact answer of a confirmed wallet defect (used only while a KNOWN reference is set)."""
        got = self.body(r)
        ok = r.status_code == status and r.headers.get("x-idempotent-replayed") == ("true" if replayed else None)
        if body is not None:
            ok = ok and got == body
        defect = alt is not None and r.status_code == alt[0] and r.headers.get("x-idempotent-replayed") is None and got == alt[1]
        return self.chk(
            sc,
            f"{text} -> {status}" + (" replayed" if replayed else ""),
            ok,
            f"HTTP {r.status_code} replayed={r.headers.get('x-idempotent-replayed')} body={r.text[:240]}",
            defect=defect,
        )

    def rawrows(self, user, cur="USDT"):
        """All transaction rows of a wallet as the API returns them, oldest first."""
        out, page = [], 1
        while True:
            r = self.c.transactions(user, cur, page=page, per_page=100)
            if r.status_code != 200:
                raise RuntimeError(f"transactions answered {r.status_code}")
            b = ledger.loads(r.text)
            out = b["data"][::-1] + out
            if page >= b["meta"]["pages"]:
                return out
            page += 1

    def dbrows(self, sql, params):
        return self.conn.execute(sql, params).fetchall() if self.conn is not None else None

    def three(self, sc, text, user, bal, rows, locked=0, cur="USDT", counters=None, ordered=True, alt=None):
        """API read-back, transaction list and database row (x 10^18) after a step or a refusal.

        rows: expected ledger rows oldest first as (type, amount, before, after, reference).
        counters: expected extra API wallet fields, e.g. {"total_deposited": 200}.
        alt = (balance, rows): the exact state of a confirmed wallet defect (used only while a KNOWN reference is set).
        """
        bal, locked = D(bal), D(locked)
        r = self.c.get_wallet(user, cur)
        w = self.body(r) if r.status_code == 200 else None
        ok = (
            w is not None
            and self.num(w, "real_balance") == bal
            and self.num(w, "locked_balance") == locked
            and all(self.num(w, k) == D(v) for k, v in (counters or {}).items())
        )
        dok = alt is not None and w is not None and self.num(w, "real_balance") == D(alt[0]) and self.num(w, "locked_balance") == locked
        self.chk(sc, f"{text}: API balance {bal} locked {locked}" + (f" {counters}" if counters else ""), ok,
                 f"HTTP {r.status_code} real={self.num(w, 'real_balance') if w else None} locked={self.num(w, 'locked_balance') if w else None}", defect=dok)
        exp = [(t, D(a), D(b), D(c), ref) for t, a, b, c, ref in rows]
        raw = self.rawrows(user, cur)  # fetched ONCE: the amounts and the status/currency come from the same rows
        got = [(x["type"], ledger.dec(x["amount"]), ledger.dec(x["balance_before"]), ledger.dec(x["balance_after"]), x["reference"]) for x in raw]
        full = all(x["status"] == "completed" and x["currency"] == cur for x in raw)
        aexp = [(t, D(a), D(b), D(c), ref) for t, a, b, c, ref in alt[1]] if alt is not None else None
        if not ordered:
            exp, got = sorted(exp, key=lambda t: (t[2], t[3])), sorted(got, key=lambda t: (t[2], t[3]))
        self.chk(sc, f"{text}: ledger holds exactly {len(exp)} row(s) as expected", got == exp and full,
                 str([(t, str(a), str(b), str(c), ref) for t, a, b, c, ref in got]), defect=aexp is not None and got == aexp and full)
        if self.conn is None:
            return self.chk(sc, f"{text}: database row x 10^18", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        wrow = self.dbrows(
            "select real_balance, locked_balance from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency=%s",
            (user, self.tenant, self.brand, cur))
        erows = self.dbrows(
            "select e.type, e.amount, e.balance_before, e.balance_after, e.reference, e.status from transaction_events e "
            "join wallets w on w.id = e.wallet_id where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency=%s "
            "order by e.inserted_at, e.id", (user, self.tenant, self.brand, cur))
        dgot = [(str(t), db.from_storage(a), db.from_storage(b), db.from_storage(c), ref) for t, a, b, c, ref, st in erows]
        if not ordered:
            dgot = sorted(dgot, key=lambda t: (t[2], t[3]))
        okdb = (
            len(wrow) == 1
            and wrow[0][0] == int(bal * SCALE)
            and wrow[0][1] == int(locked * SCALE)
            and wrow[0][0] >= 0
            and dgot == exp
            and all(e[5] == "completed" for e in erows)
        )
        dokdb = (
            alt is not None and len(wrow) == 1 and wrow[0][0] == int(D(alt[0]) * SCALE) and wrow[0][1] == int(locked * SCALE)
            and dgot == aexp and all(e[5] == "completed" for e in erows)
        )
        return self.chk(sc, f"{text}: database real_balance {bal} x 10^18 and {len(exp)} event row(s)", okdb,
                        f"wallet={[(str(a), str(b)) for a, b in wrow]} events={[(t, str(a), str(b), str(c), r_) for t, a, b, c, r_ in dgot]}", defect=dokdb)

    def journals(self, sc, text, user, expected, cur="USDT"):
        """expected: [(journal_type, source_event_id, amount)]; each journal has equal debit and credit totals."""
        rows = self.dbrows(
            "select j.journal_type, j.source_event_id::text, coalesce(sum(p.amount) filter (where p.side='debit'),0), "
            "coalesce(sum(p.amount) filter (where p.side='credit'),0) from ledger_journals j "
            "join wallets w on w.id = j.wallet_id left join ledger_postings p on p.journal_id = j.id "
            "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency=%s "
            "group by j.id, j.journal_type, j.source_event_id order by min(j.inserted_at)", (user, self.tenant, self.brand, cur))
        if rows is None:
            return self.chk(sc, text, False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        want = [(t, e, int(D(a) * SCALE), int(D(a) * SCALE)) for t, e, a in expected]
        return self.chk(sc, text + " (journals without postings are counted, none may exist)",
                        [(t, e, int(d), int(c)) for t, e, d, c in rows] == want and len(rows) == len(want),
                        f"journals={[(t, e, str(d), str(c)) for t, e, d, c in rows]}")

    def credit_ok(self, sc, user, amount, balance, key=None, cur="USDT"):
        """A credit whose answer is asserted: 200, the user, the currency and the balance after it."""
        r = self.c.credit(user, amount, currency=cur, idem=key or self.key(f"cr-{user}-{amount}-{uuid.uuid4().hex[:6]}"))
        b = self.body(r) or {}
        return self.chk(sc, f"credit {amount} {cur} answers 200 with balance {balance}",
                        r.status_code == 200 and b.get("user_id") == user and b.get("currency") == cur and self.num(b, "balance") == D(balance),
                        f"HTTP {r.status_code} body={r.text[:200]}")

    def fund(self, sc, user, amount, cur="USDT"):
        r = self.c.create_wallet(user, cur)
        b = self.body(r) or {}
        self.chk(sc, f"setup create {cur} wallet {user} answers 201 with the user, currency and balance 0",
                 r.status_code == 201 and b.get("user_id") == user and b.get("currency") == cur and self.num(b, "real_balance") == 0,
                 f"HTTP {r.status_code} error={self.err(r)!r}")
        self.three(sc, "after the wallet creation", user, 0, [], cur=cur)
        if amount is not None:
            self.credit_ok(sc, user, amount, amount, key=self.key(f"fund-{user}-{amount}"), cur=cur)
            self.three(sc, f"after the setup credit {amount}", user, amount, [("credit", amount, 0, amount, "deposit")], cur=cur)

    def post(self, user, action, body, sub="matrix-payment", idem=None):
        return self.c.request("POST", f"/api/v1/wallets/{user}/{action}", sub=sub, body=body, idem=idem)

    # -- MNY-01 ----------------------------------------------------------------------------------
    def mny01(self):
        sc, user = "MNY-01", self.u("1")
        self.fund(sc, user, None)
        r = self.c.credit(user, "200.00", reference="deposit")
        self.answer(sc, "credit 200.00", r, 200, {"status": "ok", "balance": "200", "currency": "USDT", "user_id": user, "balance_type": "auto"})
        rows = [("credit", 200, 0, 200, "deposit")]
        self.three(sc, "after the credit", user, 200, rows, counters={"total_deposited": 200, "daily_deposited": 200})
        eid = self.rawrows(user)[0]["id"]
        self.journals(sc, "exactly one source_allocation journal for the credit, debit and credit totals 200 x 10^18", user, [("source_allocation", eid, 200)])

        model_totals.record(self.ev, user, "USDT", D=200)

    # -- MNY-02 ----------------------------------------------------------------------------------
    def mny02(self):
        sc, user, k = "MNY-02", self.u("2"), self.key("replay")
        self.fund(sc, user, None)
        rows = [("credit", 200, 0, 200, "deposit")]
        body = {"status": "ok", "balance": "200", "currency": "USDT", "user_id": user, "balance_type": "auto"}
        self.answer(sc, "credit 200.00 with key K", self.c.credit(user, "200.00", idem=k), 200, body)
        self.three(sc, "after the first call", user, 200, rows)
        self.answer(sc, "the same request again", self.c.credit(user, "200.00", idem=k), 200, body, replayed=True)
        self.three(sc, "after the replay", user, 200, rows)
        r = self.c.credit(user, "999.00", idem=k)
        self.answer(sc, "key K with amount 999.00", r, 409, {"error": "idempotency_replay_conflict"})
        self.three(sc, "after the conflict", user, 200, rows)
        eid = self.rawrows(user)[0]["id"]
        self.journals(sc, "one journal for the one credit", user, [("source_allocation", eid, 200)])
        lk = self.c.lookup_by_idempotency_key(k, player_id=user)
        e = (self.body(lk) or {}).get("event") or {}
        self.chk(sc, "lookup of key K still returns the one credit 200", lk.status_code == 200 and e.get("id") == eid and self.num(e, "amount") == 200, f"HTTP {lk.status_code}")

        model_totals.record(self.ev, user, "USDT", D=200)

    # -- MNY-03 ----------------------------------------------------------------------------------
    def mny03(self):
        sc, user = "MNY-03", self.u("3")
        self.fund(sc, user, "100")
        rows = [("credit", 100, 0, 100, "deposit")]
        for label, amount in (("a amount \"0\"", "0"), ("b amount \"-5\"", "-5"), ("c JSON number 5", 5),
                              ("d 19 fractional digits", "0.0000000000000000001"), ("e amount \"1e2\"", "1e2")):
            r = self.post(user, "credit", {"amount": amount, "currency": "USDT"})
            self.answer(sc, f"credit {label}", r, 422, {"error": "invalid_amount"})
            self.three(sc, f"after {label}", user, 100, rows)

        model_totals.record(self.ev, user, "USDT", D=100)

    # -- MNY-04 ----------------------------------------------------------------------------------
    def mny04(self):
        sc, user = "MNY-04", self.u("4")
        self.fund(sc, user, "200")
        rows = [("credit", 200, 0, 200, "deposit")]
        r = self.c.debit(user, "200.01")
        self.answer(sc, "debit 200.01 on a balance of 200", r, 422, {"error": "insufficient_funds", "balance_type": "real"})
        self.three(sc, "after the refused debit", user, 200, rows, counters={"total_wagered": 0})
        r = self.c.debit(user, "200")
        self.answer(sc, "debit 200", r, 200, {"status": "ok", "balance": "0", "currency": "USDT", "user_id": user, "balance_type": "auto", "deducted": "200"})
        rows2 = [*rows, ("debit", 200, 200, 0, "bet")]
        self.three(sc, "after the debit of 200", user, 0, rows2, counters={"total_wagered": 200})
        ids = [x["id"] for x in self.rawrows(user)]
        self.journals(sc, "journals: source_allocation for the credit, gameplay_debit for the debit, each balanced 200",
                      user, [("source_allocation", ids[0], 200), ("gameplay_debit", ids[1], 200)])
        w = self.dbrows("select total_wagered from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency='USDT'", (user, self.tenant, self.brand))
        self.chk(sc, "database total_wagered is 200 x 10^18", w is not None and len(w) == 1 and w[0][0] == 200 * SCALE, f"rows={w}")

        model_totals.record(self.ev, user, "USDT", D=200, S=200)

    # -- MNY-05 ----------------------------------------------------------------------------------
    def mny05(self):
        sc, user = "MNY-05", self.u("5")
        kc, kc2, kc3, kr1 = self.key("c"), self.key("c2"), self.key("c3"), self.key("r1")
        self.fund(sc, user, None)
        self.credit_ok(sc, user, "200", "200", key=kc)
        rows = [("credit", 200, 0, 200, "deposit")]
        self.three(sc, "setup credit 200", user, 200, rows)
        e1 = self.rawrows(user)[0]["id"]
        ok = {"status": "ok", "balance": "0", "currency": "USDT", "user_id": user}
        self.answer(sc, "reverse the credit by event id", self.c.reverse(user, e1, idem=kr1), 200, ok)
        rows = [*rows, ("reverse", 200, 200, 0, "reverse")]
        self.three(sc, "after the reversal", user, 0, rows)
        raw = self.rawrows(user)
        e2, meta = raw[1]["id"], raw[1]["metadata"]
        self.chk(sc, "reverse row metadata names E1 and original_type credit; the original keeps its status and amount",
                 meta.get("original_event_id") == e1 and meta.get("original_type") == "credit"
                 and raw[0]["status"] == "completed" and ledger.dec(raw[0]["amount"]) == 200, f"metadata={meta}")
        self.answer(sc, "the same reversal again with key K-r1", self.c.reverse(user, e1, idem=kr1), 200, ok, replayed=True)
        self.three(sc, "after the replayed reversal", user, 0, rows)
        r = self.c.reverse(user, e1)
        self.answer(sc, "reverse E1 again with a new key", r, 409, {"error": "already_reversed"})
        self.three(sc, "after the second reversal", user, 0, rows)
        self.answer(sc, "reverse the reverse row E2", self.c.reverse(user, e2), 409, {"error": "reverse_of_reverse_not_allowed"})
        self.three(sc, "after reversing the reversal", user, 0, rows)
        self.answer(sc, "reverse a random UUID", self.c.reverse(user, str(uuid.uuid4())), 404, {"error": "original_transaction_not_found"})
        self.three(sc, "after the unknown original", user, 0, rows)
        self.answer(sc, "reverse without a reference", self.post(user, "reverse", {"currency": "USDT"}), 422,
                    {"error": "missing_required_fields", "required": ["original_event_id"]})
        self.three(sc, "after the missing reference", user, 0, rows)
        self.credit_ok(sc, user, "20", "20", key=kc2)
        rows = [*rows, ("credit", 20, 0, 20, "deposit")]
        self.three(sc, "setup credit 20", user, 20, rows)
        r = self.post(user, "reverse", {"currency": "USDT", "original_idempotency_key": kc2})
        self.answer(sc, "reverse by original_idempotency_key K-c2", r, 200, ok)
        rows = [*rows, ("reverse", 20, 20, 0, "reverse")]
        self.three(sc, "after the reversal by key", user, 0, rows)
        self.credit_ok(sc, user, "30", "30", key=kc3)
        rows = [*rows, ("credit", 30, 0, 30, "deposit")]
        self.three(sc, "setup credit 30", user, 30, rows)
        r = self.c.debit(user, "30")
        self.answer(sc, "setup debit 30", r, 200, {"status": "ok", "balance": "0", "currency": "USDT", "user_id": user, "balance_type": "auto", "deducted": "30"})
        rows = [*rows, ("debit", 30, 30, 0, "bet")]
        self.three(sc, "setup debit 30", user, 0, rows)
        e3 = next(x["id"] for x in self.rawrows(user) if x["type"] == "credit" and ledger.dec(x["amount"]) == 30)
        self.answer(sc, "reverse the credit of 30 whose funds are spent", self.c.reverse(user, e3), 422, {"error": "insufficient_funds"})
        self.three(sc, "after the refused reversal", user, 0, rows)
        lk = self.c.lookup_by_idempotency_key(kc, player_id=user)
        self.answer(sc, "lookup of key K-c after its reversal", lk, 409, {"error": "transaction_reversed"})
        self.three(sc, "at the end", user, 0, rows)

        model_totals.record(self.ev, user, "USDT", D=250, S=30, X=220)

    # -- MNY-06 ----------------------------------------------------------------------------------
    def r2_reserve(self, user, op, net, fee):
        gross = net + fee
        payload = {
            "amount": amt(gross),
            "provider": {"paymentProviderId": "e2e-payment-provider", "providerId": "e2e-provider", "providerAccountId": None, "providerCode": "e2e-provider-code"},
            "wallet": {"reason": "withdrawal_reserve", "reference": f"withdrawal:{op}"},
            "withdrawal": {"id": op, "grossDebit": amt(gross), "netPayout": amt(net), "playerFee": amt(fee), "payoutCurrency": "USDT",
                           "payoutNetwork": None, "feeMode": "FIXED", "quoteId": f"quote-{op}", "quoteExpiresAt": "2099-01-01T00:00:00.000Z",
                           "referenceCurrency": "USD", "roundingRule": "ceil_18dp_base_units"},
        }
        ctx = {"operationId": op, "tenantId": self.tenant, "brandId": self.brand, "playerId": user, "liabilityOwnerId": "e2e-operator", "policyVersion": POLICY}
        key = f"payment-r2:{op}:withdrawal_reserve"
        cmd = {"contract_version": "r2.wallet.commands.v1", "command_id": key, "tenant_id": self.tenant, "brand_id": self.brand, "player_id": user,
               "command_kind": "withdrawal_reserve", "business_operation_id": op, "idempotency_key": key, "payload_fingerprint": fp(payload),
               "financial_context": ctx, "operation_data": {}, "payload": payload}
        claims = {"capability": "wallet.withdrawal.reserve", "player_id": user, "command_kind": "withdrawal_reserve", "business_operation_id": op,
                  "payload_fingerprint": cmd["payload_fingerprint"], "authorization_context_id": fp(ctx), "authorization_policy_version": POLICY}
        tok = auth.service_token("matrix-payment", self.tenant, self.brand, **claims)
        return self.c.http.post("/api/v1/wallet-commands", content=json.dumps(cmd, separators=(",", ":")).encode(),
                                headers={"authorization": f"Bearer {tok}", "idempotency-key": key, "content-type": "application/json"})

    def mny06(self):
        sc, user, hold = "MNY-06", self.u("6"), self.u("6h")
        op = self.key("op6")
        self.fund(sc, user, "100")
        self.fund(sc, hold, "300")
        r = self.r2_reserve(hold, op, 100 * SCALE, 25 * SCALE // 100)
        b = self.body(r) or {}
        self.chk(sc, "setup R2 reserve of 100.25 answers 200 committed", r.status_code == 200 and b.get("status") == "committed", f"HTTP {r.status_code} status={b.get('status')}")
        rows, hrows = [("credit", 100, 0, 100, "deposit")], [("credit", 300, 0, 300, "deposit")]

        def lock_state(text):
            q = self.dbrows("select l.status, l.amount, l.reference_id from balance_locks l join wallets w on w.id = l.wallet_id "
                            "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s", (hold, self.tenant, self.brand))
            self.chk(sc, f"{text}: database holds one active lock of 100.25 x 10^18 for operation OP",
                     q is not None and [(s, a, ref) for s, a, ref in q] == [("active", 10025 * 10**16, op)], f"locks={q}")

        self.three(sc, "after setup, wallet _6", user, 100, rows)
        self.three(sc, "after setup, wallet _6h", hold, 300, hrows, locked="100.25")
        lock_state("after setup")
        for label, body in (("a no reference", {"amount": "1", "currency": "USDT"}),
                            ("b reference nolock", {"amount": "1", "currency": "USDT", "reference": "nolock"})):
            self.answer(sc, f"release {label} on wallet _6", self.post(user, "release", body), 404, {"error": "lock_not_found"})
            self.three(sc, f"after release {label}", user, 100, rows)
        r = self.post(hold, "release", {"amount": "100.25", "currency": "USDT", "reference": op})
        self.answer(sc, "release the R2 hold by its operation id through the legacy route", r, 404, {"error": "lock_not_found"})
        self.three(sc, "after release of the R2 hold", hold, 300, hrows, locked="100.25")
        lock_state("after release of the R2 hold")
        self.answer(sc, "release amount 0 on wallet _6", self.post(user, "release", {"amount": "0", "currency": "USDT"}), 422, {"error": "invalid_amount"})
        self.three(sc, "after release amount 0", user, 100, rows)

        model_totals.record(self.ev, user, "USDT", D=100)
        model_totals.record(self.ev, hold, "USDT", D=300)  # the R2 hold locks funds, real_balance is unchanged

    # -- MNY-07 ----------------------------------------------------------------------------------
    def mny07(self):
        sc, user = "MNY-07", self.u("7")
        self.fund(sc, user, None)
        # confirmed wallet defect (D-W19): the checks that fail because of it are KNOWN, FIXED once the wallet refuses 7 decimals
        self.known_ref = "confirmed by Bogdan Voitenco, 2026-11-24, control/s2/ANSWER-2.md"
        # JS-01: KNOWN only for the exact confirmed signature (the 7-decimal credit answers 200 and is stored as exactly 1.1234567); anything else FAILs
        ok7 = {"status": "ok", "balance": "1.1234567", "currency": "USDT", "user_id": user, "balance_type": "auto"}
        state7 = [("credit", "1.1234567", 0, "1.1234567", "deposit")]
        self.answer(sc, "credit 1.1234567 (7 decimals) on USDT", self.c.credit(user, "1.1234567"), 422, {"error": "invalid_amount"}, alt=(200, ok7))
        self.three(sc, "after the 7-decimal credit", user, 0, [], alt=("1.1234567", state7))
        r = self.c.credit(user, "1.123456")
        self.answer(sc, "credit 1.123456 (6 decimals)", r, 200,
                    {"status": "ok", "balance": "1.123456", "currency": "USDT", "user_id": user, "balance_type": "auto"}, alt=(200, {**ok7, "balance": "2.2469127"}))
        self.three(sc, "after the 6-decimal credit", user, "1.123456", [("credit", "1.123456", 0, "1.123456", "deposit")],
                   alt=("2.2469127", [*state7, ("credit", "1.123456", "1.1234567", "2.2469127", "deposit")]))
        q = self.dbrows("select e.amount, e.balance_after, w.real_balance from transaction_events e join wallets w on w.id = e.wallet_id "
                        "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT'", (user, self.tenant, self.brand))
        stored = sorted([(11234567 * 10**11, 11234567 * 10**11, 22469127 * 10**11), (1123456 * 10**12, 22469127 * 10**11, 22469127 * 10**11)])
        self.chk(sc, "database: every stored amount and balance of the wallet is a multiple of 10^12 (at most 6 decimals)",
                 q is not None and len(q) >= 1 and all(v % 10**12 == 0 for row in q for v in row) and q[0][0] == 1123456 * 10**12,
                 f"rows={q}", defect=q is not None and sorted(tuple(int(v) for v in row) for row in q) == stored)
        self.flush_known()

        model_totals.record(self.ev, user, "USDT", D="1.123456")  # the card: the 7-decimal credit is refused

    # -- MNY-08 ----------------------------------------------------------------------------------
    def mny08(self):
        for tag in ("8a", "8b", "8c", "8d", "8e"):
            self.mny08_run(tag)

    def mny08_run(self, tag):
        sc, user, p = "MNY-08", self.u(tag), f"run {tag}: "
        self.fund(sc, user, "10")
        with ThreadPoolExecutor(16) as ex:
            rs = list(ex.map(lambda i: self.c.debit(user, "1", idem=self.key(f"par-{tag}-{i}")), range(16)))
        ok = [r for r in rs if r.status_code == 200]
        bad = [r for r in rs if r.status_code != 200]
        got_b = [self.num(self.body(r) or {}, "balance") for r in ok]
        balances = sorted(b if b is not None else D(-1) for b in got_b)
        self.chk(sc, p + "exactly 10 of 16 parallel debits answer 200, with the distinct balances 0..9", len(ok) == 10 and balances == [D(i) for i in range(10)],
                 f"ok={len(ok)} balances={[str(b) for b in balances]}")
        full = all((self.body(r) or {}).get("deducted") == "1" and (self.body(r) or {}).get("user_id") == user and (self.body(r) or {}).get("currency") == "USDT" for r in ok)
        self.chk(sc, p + "every successful answer has deducted 1, the user and USDT", full, "")
        self.chk(sc, p + "exactly 6 answer 422 {error insufficient_funds, balance_type real} and no other status",
                 len(bad) == 6 and all(r.status_code == 422 and self.body(r) == {"error": "insufficient_funds", "balance_type": "real"} for r in bad),
                 f"statuses={sorted(r.status_code for r in rs)} bad_bodies={[r.text for r in bad][:2]}")
        rows = [("credit", 10, 0, 10, "deposit"), *[("debit", 1, 10 - i, 9 - i, "bet") for i in range(10)]]
        self.three(sc, p + "after the 16 parallel debits", user, 0, rows, counters={"total_wagered": 10}, ordered=False)
        led = ledger.fetch_all(self.c, user)
        self.chk(sc, p + "ledger chain 10 -> 0 has no break", not ledger.chain_breaks(led) and led[-1]["after"] == 0, f"breaks={ledger.chain_breaks(led)}")
        q = self.dbrows("select min(balance_after) from transaction_events e join wallets w on w.id = e.wallet_id "
                        "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s", (user, self.tenant, self.brand))
        self.chk(sc, p + "database: no balance_after below 0", q is not None and q[0][0] >= 0, f"min={q}")

        model_totals.record(self.ev, user, "USDT", D=10, S=10)

    def run(self):
        if self.conn is None:
            self.chk("MNY-01", "database session is read-only", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        else:
            ro = self.conn.execute("show default_transaction_read_only").fetchone()[0]
            self.chk("MNY-01", "database session is read-only", ro == "on", f"default_transaction_read_only={ro}")
        for step in (self.mny01, self.mny02, self.mny03, self.mny04, self.mny05, self.mny06, self.mny07, self.mny08):
            step()


class _Resp:
    def __init__(self, status, body):
        self.status_code, self.headers, self.text = status, {}, json.dumps(body)


def selftest() -> None:
    """Regression probes for MNY-07 (JS-01), no lab: the REAL mny07 runs against a fake wallet whose answer, API read-back and database
    state are set independently. Exact defect -> KNOWN; exact card -> FIXED; every mix, and a non-200 read -> FAIL."""
    import itertools
    import tempfile
    from types import SimpleNamespace

    states = {  # per stage (credits sent so far): balance and ledger rows (type, amount, before, after)
        "defect": [(D(0), []), (D("1.1234567"), [("credit", "1.1234567", "0", "1.1234567")]),
                   (D("2.2469127"), [("credit", "1.1234567", "0", "1.1234567"), ("credit", "1.123456", "1.1234567", "2.2469127")])],
        "fixed": [(D(0), []), (D(0), []), (D("1.123456"), [("credit", "1.123456", "0", "1.123456")])],
    }

    class Wallet:
        cfg = SimpleNamespace(tenant_id="t", brand_id="b")

        def __init__(self, resp, api, dbs, read=200, create=201):
            self.resp, self.api, self.dbs, self.read, self.stage, self.user, self.create = resp, api, dbs, read, 0, None, create

        def create_wallet(self, user, cur="USDT"):
            self.user = user
            return _Resp(self.create, {"user_id": user, "currency": cur, "real_balance": "0"})

        def credit(self, user, amount, **_):
            self.stage += 1
            if self.stage == 1:
                return _Resp(200, {"status": "ok", "balance": "1.1234567", "currency": "USDT", "user_id": user, "balance_type": "auto"}) if self.resp == "defect" \
                    else _Resp(422, {"error": "invalid_amount"})
            bal = "2.2469127" if self.resp == "defect" else "1.123456"
            return _Resp(200, {"status": "ok", "balance": bal, "currency": "USDT", "user_id": user, "balance_type": "auto"})

        def get_wallet(self, user, cur="USDT"):
            if self.read != 200:
                return _Resp(self.read, {"error": "boom"})
            return _Resp(200, {"user_id": user, "currency": cur, "real_balance": str(states[self.api][self.stage][0]), "locked_balance": "0"})

        def transactions(self, user, cur="USDT", page=1, per_page=100):
            self.tx_calls = getattr(self, "tx_calls", 0) + 1
            data = [{"type": t, "amount": a, "balance_before": b, "balance_after": c, "reference": "deposit", "status": "completed", "currency": cur}
                    for t, a, b, c in states[self.api][self.stage][1]]
            return _Resp(200, {"data": data[::-1], "meta": {"pages": 1}})

    class Conn:
        def __init__(self, w):
            self.w = w

        def execute(self, sql, params=()):
            bal, rows = states[self.w.dbs][self.w.stage]
            u = lambda x: int(D(x) * SCALE)
            if sql.startswith("select real_balance"):
                out = [(u(bal), 0)]
            elif sql.startswith("select e.type"):
                out = [(t, u(a), u(b), u(c), "deposit", "completed") for t, a, b, c in rows]
            else:  # the stored amounts and balances of the wallet
                out = [(u(a), u(c), u(bal)) for _t, a, _b, c in rows]
            return SimpleNamespace(fetchall=lambda: out)

    def run(resp, api, dbs, read=200, create=201):
        with tempfile.TemporaryDirectory() as d:
            ev = Evidence("MNY", "01-money-movement", "MNY-07", evidence_dir=Path(d) / "e", results_dir=Path(d) / "r", run_id="selftest", wallet_commit="x", quiet=True)
            w = Wallet(resp, api, dbs, read, create)
            model_totals.record = lambda *a, **k: None
            j = Journey(ev, w, Conn(w))
            j.mny07()
            ev.tx_calls = w.tx_calls
            return ev

    for combo in itertools.product(("defect", "fixed"), repeat=3):
        want = "KNOWN" if set(combo) == {"defect"} else "FIXED" if set(combo) == {"fixed"} else "FAIL"
        ev = run(*combo)
        defect_rows = [r["status"] for r in ev.rows if r["status"] in ("KNOWN", "FIXED", "FAIL") and r["check_no"] > 4]
        assert set(defect_rows) == {want}, (combo, want, defect_rows)
        assert len(defect_rows) == 9, (combo, len(defect_rows))
    for combo in (("defect", "defect", "defect"), ("fixed", "fixed", "fixed")):
        ev = run(*combo, read=500)
        assert ev.failures and "KNOWN" not in {r["status"] for r in ev.rows} and "FIXED" not in {r["status"] for r in ev.rows}, combo
    # CR-3: exactly one ledger read per three() (1 in fund + 2 in mny07), reused for the amounts and the status/currency
    assert run("defect", "defect", "defect").tx_calls == 3
    # a failed ordinary check of the scenario (here: the wallet creation answers 500) forbids FIXED as well as KNOWN
    for combo in (("defect",) * 3, ("fixed",) * 3):
        ev = run(*combo, create=500)
        assert "FAIL" in {r["status"] for r in ev.rows} and not {"KNOWN", "FIXED"} & {r["status"] for r in ev.rows}, combo
    print("selftest ok: MNY-07 one outcome (defect -> KNOWN, card -> FIXED, every response/API/database mix -> FAIL, non-200 read -> FAIL)")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    ev = Evidence.from_argv(
        "MNY",
        "01-money-movement",
        "MNY-01",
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
