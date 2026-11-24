#!/usr/bin/env python3
"""WDR journey 01: WDR-01..WDR-04, the R2 withdrawal commands (reserve, replay, release, settle) and their refusals.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/wdr/01-r2-commands/journey.py [--force-fail <check_no>]`; needs E2E_DATABASE_URL (docs/LAB.md).
Commands go through `POST /api/v1/wallet-commands` by matrix-payment with the command-bound claims (harness/auth.py,
`harness.client.Client.wallet_command`). Every step is verified through the API wallet, the ledger and the database (wallets,
balance_locks, dispatch fences, wallet_operations, ledger journals); every refusal is followed at once by the same checks.
A wallet answer that differs from an approved card is a FAIL, never a card or check change (D-W19).
Model totals of every wallet (harness/model_totals.py): D deposits, T settled withdrawal gross.
"""

import os
import sys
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

from harness import db, ledger, model_totals, settings
from harness.client import Client
from harness.evidence import Evidence

D = Decimal
SCALE = 10**18
UUID_RE = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return Path(root) / HERE.parent.name / HERE.name / "evidence" if root else HERE / "evidence"


def is_uuid(v) -> bool:
    try:
        return isinstance(v, str) and str(uuid.UUID(v)) == v
    except ValueError:
        return False


class Base:
    def __init__(self, ev: Evidence, c: Client, conn):
        self.ev, self.c, self.conn = ev, c, conn
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.rid = uuid.uuid4().hex[:8]
        self.sc, self.n = None, 0

    # -- helpers ---------------------------------------------------------------------------------
    def u(self, tag):
        return f"e2e_wdr_{self.rid}_{tag}"

    def label(self, sc, text):
        if sc != self.sc:
            self.sc, self.n = sc, 0
        self.ev.scenario_id = sc
        self.n += 1
        return f"{sc} {self.n} {text}"

    def chk(self, sc, text, cond, obs=""):
        return self.ev.check(self.label(sc, text), cond, obs)

    @staticmethod
    def body(r):
        try:
            return ledger.loads(r.text)
        except ValueError:
            return None

    @staticmethod
    def num(b, k):
        try:
            return ledger.dec(b[k])
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return None

    def dbrows(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall() if self.conn is not None else None

    def answer(self, sc, text, r, status, exact=None, fields=None, replayed=False, absent=()):
        """Exact HTTP status and replay header; `exact` is the whole body, `fields` must all match, `absent` keys must not exist."""
        b = self.body(r)
        ok = r.status_code == status and r.headers.get("x-idempotent-replayed") == ("true" if replayed else None)
        ok = ok and (exact is None or b == exact)
        ok = ok and all(isinstance(b, dict) and b.get(k) == v for k, v in (fields or {}).items())
        ok = ok and all(isinstance(b, dict) and k not in b for k in absent)
        return self.chk(sc, f"{text} -> {status}" + (" replayed" if replayed else ""), ok,
                        f"HTTP {r.status_code} replayed={r.headers.get('x-idempotent-replayed')} body={r.text[:300]}")

    # -- the money state of one wallet: API, ledger, database ------------------------------------------
    def rawrows(self, user):
        out, page = [], 1
        while True:
            r = self.c.transactions(user, "USDT", page=page, per_page=100)
            if r.status_code != 200:
                raise RuntimeError(f"transactions answered {r.status_code}")
            b = ledger.loads(r.text)
            out = b["data"][::-1] + out
            if page >= b["meta"]["pages"]:
                return out
            page += 1

    def fund(self, sc, user, amount):
        """Create the wallet (201) and credit it once (200); both asserted and verified. Returns the expectation dict."""
        r = self.c.create_wallet(user)
        wb = self.body(r) or {}
        self.chk(sc, f"setup create wallet {user} answers 201 with the user, USDT and balance 0",
                 r.status_code == 201 and wb.get("user_id") == user and wb.get("currency") == "USDT" and self.num(wb, "real_balance") == 0, f"HTTP {r.status_code}")
        r = self.c.credit(user, amount, idem=f"e2e-wdr-{self.rid}-{user[-3:]}-fund-{uuid.uuid4().hex[:6]}")
        self.chk(sc, f"setup credit {amount} answers 200 with balance {amount}", r.status_code == 200 and self.num(self.body(r) or {}, "balance") == D(amount), f"HTTP {r.status_code}")
        e = {"events": [("credit", amount, 0, amount, "deposit")], "locks": [], "fences": [], "ops": [], "journals": [("source_allocation", amount)]}
        self.verify(sc, "after the setup credit", user, amount, 0, e, counters={"total_deposited": amount, "daily_deposited": amount})
        return e

    def verify(self, sc, text, user, real, locked, e, counters=None):
        """API wallet, ledger and database against the expectation `e`:
        events (type, amount, before, after, reference), locks (status, amount, reference_id), fences (state, gross, id, closed_reason, claim_idempotency_key),
        ops (operation_type, state, command_id), journals (type, total with equal debit and credit)."""
        real, locked = D(real), D(locked)
        r = self.c.get_wallet(user, "USDT")
        w = self.body(r) if r.status_code == 200 else None
        ok = (w is not None and self.num(w, "real_balance") == real and self.num(w, "locked_balance") == locked
              and self.num(w, "available_for_play") == real - locked and self.num(w, "available_for_withdrawal") == real - locked
              and all(self.num(w, k) == D(v) for k, v in (counters or {}).items()))
        self.chk(sc, f"{text}: API wallet real {real}, locked {locked}, available {real - locked}" + (f", {counters}" if counters else ""), ok,
                 f"HTTP {r.status_code} wallet={ {k: (w or {}).get(k) for k in ('real_balance', 'locked_balance', 'available_for_play', 'available_for_withdrawal', 'total_deposited', 'total_withdrawn', 'daily_deposited')} }")
        exp = [(t, D(a), D(x), D(y), ref) for t, a, x, y, ref in e["events"]]
        raw = self.rawrows(user)
        got = [(x["type"], ledger.dec(x["amount"]), ledger.dec(x["balance_before"]), ledger.dec(x["balance_after"]), x["reference"]) for x in raw]
        self.chk(sc, f"{text}: ledger holds exactly {len(exp)} row(s) as expected", got == exp and all(x["status"] == "completed" and x["currency"] == "USDT" for x in raw),
                 str([(t, str(a), str(x), str(y), ref) for t, a, x, y, ref in got]))
        if self.conn is None:
            return self.chk(sc, f"{text}: database state", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        wrow = self.dbrows("select real_balance, locked_balance, id from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency='USDT'", (user, self.tenant, self.brand))
        locks = self.dbrows("select status, amount, reference_id, lock_type from balance_locks where user_id=%s and tenant_id=%s and brand_id=%s order by inserted_at", (user, self.tenant, self.brand))
        fences = self.dbrows("select state, gross_units, id::text, closed_reason, claim_idempotency_key from wallet_withdrawal_dispatch_fences where player_id=%s and tenant_id=%s and brand_id=%s order by inserted_at", (user, self.tenant, self.brand))
        ops = self.dbrows("select operation_type, state, command_id from wallet_operations where player_id=%s and tenant_id=%s and brand_id=%s order by inserted_at, id", (user, self.tenant, self.brand))
        jr = self.dbrows("select j.journal_type, coalesce(sum(p.amount) filter (where p.side='debit'), 0), coalesce(sum(p.amount) filter (where p.side='credit'), 0) "
                         "from ledger_journals j left join ledger_postings p on p.journal_id = j.id where j.player_id=%s and j.tenant_id=%s and j.brand_id=%s "
                         "group by j.id, j.journal_type, j.inserted_at order by j.inserted_at, j.id", (user, self.tenant, self.brand))
        ev = self.dbrows("select e.type, e.amount, e.balance_before, e.balance_after, e.reference from transaction_events e join wallets w on w.id = e.wallet_id "
                         "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT' order by e.inserted_at, e.id", (user, self.tenant, self.brand))
        active = sum((x[1] for x in locks if x[0] == "active"), D(0))
        ok = (len(wrow) == 1 and wrow[0][0] == int(real * SCALE) and wrow[0][1] == int(locked * SCALE) and wrow[0][1] == active
              and [(str(t), db.from_storage(a), db.from_storage(x), db.from_storage(y), ref) for t, a, x, y, ref in ev] == exp)
        self.chk(sc, f"{text}: database real_balance {real} x 10^18, locked_balance {locked} equal to the active locks, the event rows", ok,
                 f"wallet={[(str(a), str(b)) for a, b, _ in wrow]} active_locks={active} events={len(ev)}")
        self.chk(sc, f"{text}: database balance_locks {[(s, a, ref) for s, a, ref in e['locks']]}", [(s, db.from_storage(a), ref, t) for s, a, ref, t in locks] == [(s, D(a), ref, "withdrawal") for s, a, ref in e["locks"]],
                 f"locks={[(s, str(db.from_storage(a)), ref, t) for s, a, ref, t in locks]}")
        fexp = [(s, D(g), i, cr, ck) for s, g, i, cr, ck in e["fences"]]
        self.chk(sc, f"{text}: database dispatch fences {[(s, str(g), cr, ck) for s, g, _i, cr, ck in fexp]}", [(s, db.from_storage(g), i, cr, ck) for s, g, i, cr, ck in fences] == fexp,
                 f"fences={[(s, str(db.from_storage(g)), i, cr, ck) for s, g, i, cr, ck in fences]}")
        self.chk(sc, f"{text}: database wallet_operations {[(t, s) for t, s, _c in e['ops']]}", [tuple(x) for x in ops] == [tuple(x) for x in e["ops"]], f"ops={ops}")
        jgot = [(t, db.from_storage(d), db.from_storage(c)) for t, d, c in jr]
        self.chk(sc, f"{text}: database ledger journals {[(t, str(a)) for t, a in e['journals']]}, each with equal debit and credit totals", jgot == [(t, D(a), D(a)) for t, a in e["journals"]],
                 f"journals={[(t, str(d), str(c)) for t, d, c in jgot]}")

    def r2(self, sc, text, r, status, cmd, *, error=None, net=None, fee=None, avail=None, orig=None):
        """A wallet-commands answer: HTTP 200 and every contract field of the receipt (status, kind, identity, legs, balances).
        net and fee are the decimal amounts of the legs (gross = net + fee); a replay must be the complete original body."""
        b = self.body(r)
        kind = cmd["command_kind"]
        ok = r.status_code == 200 and r.headers.get("x-idempotent-replayed") is None and isinstance(b, dict)
        ok = ok and b.get("status") == status and b.get("command_kind") == kind and b.get("player_id") == cmd["player_id"]
        ok = ok and b.get("business_operation_id") == cmd["business_operation_id"] and b.get("tenant_id") == self.tenant and b.get("brand_id") == self.brand
        ok = ok and b.get("idempotency_key") == cmd["idempotency_key"] and b.get("payload_fingerprint") == cmd["payload_fingerprint"] and is_uuid(b.get("receipt_id"))
        ok = ok and b.get("financial_context") == cmd["financial_context"]
        if ok and status == "rejected":
            ok = b.get("error_code") == error and b.get("contract_version") == "r2.wallet.receipts.v1" and "recovery_id" not in b and "posted_legs" not in b
        elif ok:
            gross = D(net) + D(fee)
            legs = {"withdrawal_reserve": [("player_available_liability", "debit", gross), ("player_held_liability", "credit", gross)],
                    "withdrawal_release": [("player_held_liability", "debit", gross), ("player_available_liability", "credit", gross)],
                    "withdrawal_settle": [("player_held_liability", "debit", gross), ("provider_or_treasury_clearing", "credit", D(net)), ("fee_revenue", "credit", D(fee))]}[kind]
            want = [(role, side, str(int(a * SCALE)), i) for i, (role, side, a) in enumerate(legs, 1)]
            got = [(x.get("account_role"), x.get("side"), x.get("amount_units"), x.get("sequence")) for x in b.get("posted_legs") or []]
            ok = (got == want and all(is_uuid(x.get("account_id")) for x in b["posted_legs"]) and (kind != "withdrawal_reserve" or b.get("currency") == "USDT")
                  and b.get("resulting_balances") == [{"available_units": str(int(D(avail) * SCALE)), "currency": "USDT"}]
                  and is_uuid(b.get("journal_batch_id")) and isinstance(b.get("committed_at"), str))
            if kind == "withdrawal_reserve":
                ok = ok and b.get("contract_version") == "r2.wallet.receipts.v2" and is_uuid(b.get("recovery_id")) and b.get("recovery_state") == "reserve_committed_unclaimed"
            else:
                ok = ok and b.get("contract_version") == "r2.wallet.receipts.v1" and "recovery_id" not in b
            if status == "replayed":
                ok = ok and orig is not None and b == {**orig, "status": "replayed"}
        extra = f" error_code {error}" if error else ""
        return self.chk(sc, f"{text} -> 200 {status} {kind}{extra}", bool(ok), f"HTTP {r.status_code} body={r.text[:420]}")

    def blocked(self, sc, what, blocker):
        self.ev.scenario_id = sc
        self.ev.note(f"BLOCKED {sc}: {what} not run; blocker: {blocker}")

    def readonly(self, sc):
        if self.conn is None:
            self.chk(sc, "database session is read-only", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        else:
            ro = self.conn.execute("show default_transaction_read_only").fetchone()[0]
            self.chk(sc, "database session is read-only", ro == "on", f"default_transaction_read_only={ro}")


def run_journey(category, name, first_sc, journey_cls):
    ev = Evidence.from_argv(category, name, first_sc, evidence_dir=evidence_dir(), run_id=os.environ.get("E2E_RUN_ID"), results_dir=os.environ.get("E2E_RESULTS_DIR"))
    conn = None
    try:
        url = settings.load().database_url
        conn = db.connect(url) if url else None
        journey_cls(ev, Client(), conn).run()
    except Exception as exc:  # noqa: BLE001  rule 8: a crash is a FAIL, never a silent exit
        ev.crash(exc)
    finally:
        if conn is not None:
            conn.close()
    return ev.finish()



class Journey(Base):
    def reserve(self, sc, user, op, e, net="100", fee="0.25", key=None, text=None):
        cmd = self.c.r2_command(user, op, "withdrawal_reserve", net, fee, key=key)
        r = self.c.wallet_command(cmd)
        return cmd, r

    def hold(self, sc, user, op, net, fee, text="setup reserve"):
        """A reserve asserted as a main step; returns (command, receipt, expectation updates)."""
        cmd, r = self.reserve(sc, user, op, None, net, fee)
        gross = D(net) + D(fee)
        self.r2(sc, f"{text} {op}", r, "committed", cmd, net=net, fee=fee, avail=D(300) - gross)
        return cmd, self.body(r) or {}

    def fence(self, rec, state, gross, closed=None, claim=None):
        return (state, gross, rec.get("recovery_id"), closed, claim)

    # -- WDR-01 ----------------------------------------------------------------------------------
    def wdr01(self):
        sc, user, op = "WDR-01", self.u("1"), "op1-" + self.rid
        e = self.fund(sc, user, "300")
        cmd = self.c.r2_command(user, op, "withdrawal_reserve", "100", "0.25")
        r = self.c.wallet_command(cmd)
        self.r2(sc, "(a) reserve op1 net 100 fee 0.25", r, "committed", cmd, net="100", fee="0.25", avail="199.75")
        rec = self.body(r) or {}
        e = {**e, "locks": [("active", "100.25", op)], "fences": [self.fence(rec, "reserve_committed_unclaimed", "100.25")],
             "ops": [("withdrawal_reserve", "committed", cmd["idempotency_key"])], "journals": [*e["journals"], ("reserve_create", "100.25")]}
        self.verify(sc, "after (a)", user, 300, "100.25", e)
        r = self.c.wallet_command(cmd)
        self.r2(sc, "(b) the identical command again", r, "replayed", cmd, net="100", fee="0.25", avail="199.75", orig=rec)
        self.chk(sc, "(b) the replay carries the receipt_id and recovery_id of (a)", (self.body(r) or {}).get("receipt_id") == rec.get("receipt_id") and (self.body(r) or {}).get("recovery_id") == rec.get("recovery_id"), "")
        self.verify(sc, "after (b)", user, 300, "100.25", e)
        k2 = self.c.r2_command(user, op, "withdrawal_reserve", "100", "0.25", key=f"payment-r2:{op}:k2")
        r = self.c.wallet_command(k2)
        self.r2(sc, "(c) reserve op1 with the new command id k2", r, "rejected", k2, error="operation_already_reserved")
        e = {**e, "ops": [*e["ops"], ("withdrawal_reserve", "rejected", k2["idempotency_key"])]}
        self.verify(sc, "after (c)", user, 300, "100.25", e)
        r = self.c.debit(user, "200", idem=f"e2e-wdr-{self.rid}-1-debit")
        self.answer(sc, "(d) plain debit 200 while the hold exists", r, 422, exact={"error": "insufficient_funds", "balance_type": "real"})
        self.verify(sc, "after (d)", user, 300, "100.25", e)
        model_totals.record(self.ev, user, "USDT", D=300)  # the hold moves no real balance

    # -- WDR-02 ----------------------------------------------------------------------------------
    def wdr02(self):
        sc, user, nobody = "WDR-02", self.u("2"), self.u("nobody")
        e = self.fund(sc, user, "300")
        ca = self.c.r2_command(user, "op2a-" + self.rid, "withdrawal_reserve", "1000", "0.25")
        self.r2(sc, "(a) reserve net 1000 fee 0.25 on a balance of 300", self.c.wallet_command(ca), "rejected", ca, error="insufficient_funds")
        e = {**e, "ops": [("withdrawal_reserve", "rejected", ca["idempotency_key"])]}
        self.verify(sc, "after (a)", user, 300, 0, e)
        cb = self.c.r2_command(nobody, "op2b-" + self.rid, "withdrawal_reserve", "100", "0.25")
        self.r2(sc, "(b) reserve for a player without a wallet", self.c.wallet_command(cb), "rejected", cb, error="wallet_not_found")
        r = self.c.get_wallet(nobody)
        self.answer(sc, "(b) no wallet was created for the player", r, 404, fields={"error": "wallet_not_found"})
        self.verify(sc, "after (b), wallet _2", user, 300, 0, e)
        cc = self.c.r2_command(user, "op2c-" + self.rid, "withdrawal_reserve", "100", "0.25", policy="other-policy")
        r = self.c.wallet_command(cc, claims={"authorization_policy_version": "other-policy"})
        self.answer(sc, "(c) policyVersion and claim both other-policy", r, 403, exact={"error": "authorization_policy_untrusted"})
        self.verify(sc, "after (c)", user, 300, 0, e)
        cd = self.c.r2_command(user, "op2d-" + self.rid, "withdrawal_reserve", "100", "0.25")
        r = self.c.wallet_command(cd, claims={"capability": "wallet.withdrawal.settle"})
        self.answer(sc, "(d) the claim capability is wallet.withdrawal.settle", r, 403, exact={"error": "capability_mismatch"})
        self.verify(sc, "after (d)", user, 300, 0, e)
        ce = self.c.r2_command(user, "op2e-" + self.rid, "withdrawal_reserve", "100", "0.25")
        r = self.c.wallet_command(ce, header_key="payment-r2:other:withdrawal_reserve")
        self.answer(sc, "(e) Idempotency-Key header different from the body idempotency_key", r, 400, exact={"error": "idempotency_key_mismatch"})
        self.verify(sc, "after (e)", user, 300, 0, e)
        model_totals.record(self.ev, user, "USDT", D=300)

    # -- WDR-03 ----------------------------------------------------------------------------------
    def wdr03(self):
        sc, user, op = "WDR-03", self.u("3"), "op3-" + self.rid
        e = self.fund(sc, user, "300")
        cmd, r = self.reserve(sc, user, op, e, "50", "0.25")
        self.r2(sc, "setup reserve op3 net 50 fee 0.25", r, "committed", cmd, net="50", fee="0.25", avail="249.75")
        rec = self.body(r) or {}
        e = {**e, "locks": [("active", "50.25", op)], "fences": [self.fence(rec, "reserve_committed_unclaimed", "50.25")],
             "ops": [("withdrawal_reserve", "committed", cmd["idempotency_key"])], "journals": [*e["journals"], ("reserve_create", "50.25")]}
        self.verify(sc, "after the setup reserve", user, 300, "50.25", e)
        rel = self.c.r2_command(user, op, "withdrawal_release", 0, 0)
        r = self.c.wallet_command(rel)
        self.r2(sc, "(a) release op3", r, "committed", rel, net="0", fee="50.25", avail="300")
        e = {**e, "locks": [("released", "50.25", op)], "fences": [self.fence(rec, "closed_by_command", "50.25", "release")],
             "ops": [*e["ops"], ("withdrawal_release", "committed", rel["idempotency_key"])], "journals": [*e["journals"], ("reserve_release", "50.25")]}
        self.verify(sc, "after (a)", user, 300, 0, e)
        relx = self.c.r2_command(user, "op3x-" + self.rid, "withdrawal_release", 0, 0)
        self.r2(sc, "(b) release op3x that has no hold", self.c.wallet_command(relx), "rejected", relx, error="hold_not_found")
        e = {**e, "ops": [*e["ops"], ("withdrawal_release", "rejected", relx["idempotency_key"])]}
        self.verify(sc, "after (b)", user, 300, 0, e)
        stl = self.c.r2_command(user, op, "withdrawal_settle", 0, 0)
        self.r2(sc, "(c) settle op3 after the release", self.c.wallet_command(stl), "rejected", stl, error="hold_not_found")
        e = {**e, "ops": [*e["ops"], ("withdrawal_settle", "rejected", stl["idempotency_key"])]}
        self.verify(sc, "after (c)", user, 300, 0, e)
        k2 = self.c.r2_command(user, op, "withdrawal_reserve", "50", "0.25", key=f"payment-r2:{op}:k2")
        self.r2(sc, "(d) a new reserve for op3 with a new command id", self.c.wallet_command(k2), "rejected", k2, error="operation_already_reserved")
        e = {**e, "ops": [*e["ops"], ("withdrawal_reserve", "rejected", k2["idempotency_key"])]}
        self.verify(sc, "after (d)", user, 300, 0, e)
        model_totals.record(self.ev, user, "USDT", D=300)

    # -- WDR-04 ----------------------------------------------------------------------------------
    def wdr04(self):
        sc, user, op = "WDR-04", self.u("4"), "op4-" + self.rid
        e = self.fund(sc, user, "300")
        cmd, r = self.reserve(sc, user, op, e, "100", "0.25")
        self.r2(sc, "setup reserve op4 net 100 fee 0.25", r, "committed", cmd, net="100", fee="0.25", avail="199.75")
        rec = self.body(r) or {}
        e = {**e, "locks": [("active", "100.25", op)], "fences": [self.fence(rec, "reserve_committed_unclaimed", "100.25")],
             "ops": [("withdrawal_reserve", "committed", cmd["idempotency_key"])], "journals": [*e["journals"], ("reserve_create", "100.25")]}
        self.verify(sc, "after the setup reserve", user, 300, "100.25", e)
        stl = self.c.r2_command(user, op, "withdrawal_settle", 0, 0)
        r = self.c.wallet_command(stl)
        self.r2(sc, "(a) settle op4", r, "committed", stl, net="100", fee="0.25", avail="199.75")
        srec = self.body(r) or {}
        e = {**e, "locks": [("consumed", "100.25", op)], "fences": [self.fence(rec, "closed_by_command", "100.25", "settle")],
             "ops": [*e["ops"], ("withdrawal_settle", "committed", stl["idempotency_key"])], "journals": [*e["journals"], ("settlement", "100.25")]}
        self.verify(sc, "after (a)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25", "total_deposited": "300"})
        r = self.c.wallet_command(stl)
        self.r2(sc, "(b) the identical settle again", r, "replayed", stl, net="100", fee="0.25", avail="199.75", orig=srec)
        self.verify(sc, "after (b)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        sty = self.c.r2_command(user, "op4y-" + self.rid, "withdrawal_settle", 0, 0)
        self.r2(sc, "(c) settle op4y that has no hold", self.c.wallet_command(sty), "rejected", sty, error="hold_not_found")
        e = {**e, "ops": [*e["ops"], ("withdrawal_settle", "rejected", sty["idempotency_key"])]}
        self.verify(sc, "after (c)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        r = self.c.get_wallet(user, "USDT")
        w = self.body(r) or {}
        self.chk(sc, "(d) GET wallet -> 200 real 199.75, locked 0, total_withdrawn 100.25, total_deposited 300",
                 r.status_code == 200 and self.num(w, "real_balance") == D("199.75") and self.num(w, "locked_balance") == 0
                 and self.num(w, "total_withdrawn") == D("100.25") and self.num(w, "total_deposited") == 300, f"HTTP {r.status_code} wallet={w}")
        model_totals.record(self.ev, user, "USDT", D=300, T="100.25")

    def run(self):
        self.readonly("WDR-01")
        for step in (self.wdr01, self.wdr02, self.wdr03, self.wdr04):
            step()


def main() -> int:
    return run_journey("WDR", "01-r2-commands", "WDR-01", Journey)


if __name__ == "__main__":
    sys.exit(main())
