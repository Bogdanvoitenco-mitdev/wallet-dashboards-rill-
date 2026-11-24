#!/usr/bin/env python3
"""WDR journey 02: WDR-05..WDR-10, the legacy withdrawal routes: reachable refusals tested, positive paths BLOCKED.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/wdr/02-legacy-admin/journey.py [--force-fail <check_no>]`; needs E2E_DATABASE_URL (docs/LAB.md).
The legacy model acts only on rows of the `withdrawals` table and nothing reachable over HTTP or RabbitMQ creates one, so the
positive paths (approve, reject with a reason, hold, assign, player cancel, consuming a withdrawal lock) are recorded as NOTE rows
"BLOCKED <card>: ... not run; blocker: ..." and only the refusals the cards name are asserted (D-W21). After every refusal the
admin list (total 0), the `withdrawals` row count and, where the card names a wallet, its balances, locks and rows are checked.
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


BLOCKER = ("no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (request_withdrawal is internal only, "
           "mutations.ex:254; WALLET_LEGACY_WITHDRAWAL_REQUESTS_ENABLED defaults to false, runtime.exs:134-149, the lab does not set it)")


class Journey(Base):
    def count(self):
        return self.dbrows("select count(*) from withdrawals")[0][0] if self.conn is not None else None

    def none_moved(self, sc, text):
        """The admin list still answers 200 with no row (total 0) and the withdrawals table count is unchanged."""
        r = self.c.admin_withdrawals()
        b = self.body(r) or {}
        self.chk(sc, f"{text}: admin list -> 200 with data [] and meta.total 0", r.status_code == 200 and b.get("data") == [] and (b.get("meta") or {}).get("total") == 0, f"HTTP {r.status_code} body={r.text[:200]}")
        self.chk(sc, f"{text}: database withdrawals count unchanged ({self.base})", self.count() == self.base, f"count={self.count()}")

    def admin(self, sc, text, wid, action, body, status, exact, sub="matrix-api"):
        r = self.c.admin_withdrawal_action(wid, action, body, sub=sub)
        self.answer(sc, text, r, status, exact=exact)
        self.none_moved(sc, f"after {text[:3]}")

    # -- WDR-05 ----------------------------------------------------------------------------------
    def wdr05(self):
        sc, w = "WDR-05", str(uuid.uuid4())
        self.readonly(sc)
        r = self.c.admin_withdrawals()
        b = self.body(r) or {}
        self.chk(sc, "setup: GET /admin/withdrawals answers 200 with total 0 (no legacy row exists)", r.status_code == 200 and b.get("data") == [] and (b.get("meta") or {}).get("total") == 0, f"HTTP {r.status_code} body={r.text[:200]}")
        self.base = self.count()
        self.chk(sc, "setup: database withdrawals table is empty", self.base == 0, f"count={self.base}")
        self.admin(sc, "(a) approve a random UUID", w, "approve", {}, 404, {"error": "withdrawal_not_found"})
        self.admin(sc, "(b) approve not-a-uuid", "not-a-uuid", "approve", {}, 404, {"error": "withdrawal_not_found"})
        self.admin(sc, "(c) approve with a matrix-payment token", w, "approve", {}, 403, {"error": "service_subject_forbidden"}, sub="matrix-payment")
        self.blocked(sc, "approve of a pending withdrawal (answer completed)", BLOCKER)

    # -- WDR-06 ----------------------------------------------------------------------------------
    def wdr06(self):
        sc, w = "WDR-06", str(uuid.uuid4())
        self.admin(sc, "(a) reject a random UUID with a reason", w, "reject", {"reason": "e2e check"}, 404, {"error": "withdrawal_not_found"})
        self.admin(sc, "(b) reject a random UUID without a reason", w, "reject", {}, 404, {"error": "withdrawal_not_found"})
        self.admin(sc, "(c) reject with a reason and a matrix-payment token", w, "reject", {"reason": "e2e check"}, 403, {"error": "service_subject_forbidden"}, sub="matrix-payment")
        self.blocked(sc, "reject with a reason (releases the hold) and the 422 missing_rejection_reason", BLOCKER)

    # -- WDR-07 ----------------------------------------------------------------------------------
    def wdr07(self):
        sc, w = "WDR-07", str(uuid.uuid4())
        self.admin(sc, "(a) hold a random UUID", w, "hold", {"reason": "e2e check"}, 404, {"error": "withdrawal_not_found"})
        self.admin(sc, "(b) hold with a matrix-payment token", w, "hold", {"reason": "e2e check"}, 403, {"error": "service_subject_forbidden"}, sub="matrix-payment")
        self.blocked(sc, "hold of a pending withdrawal (status on_hold)", BLOCKER)

    # -- WDR-08 ----------------------------------------------------------------------------------
    def wdr08(self):
        sc, w, s = "WDR-08", str(uuid.uuid4()), str(uuid.uuid4())
        self.admin(sc, "(a) assign a random UUID to a valid staff id", w, "assign", {"staff_id": s}, 404, {"error": "withdrawal_not_found"})
        self.admin(sc, "(b) staff_id not-a-uuid", w, "assign", {"staff_id": "not-a-uuid"}, 422, {"error": "validation_failed", "details": {"staff_id": ["is invalid"]}})
        self.admin(sc, "(c) empty body", w, "assign", {}, 422, {"error": "missing_required_fields", "required": ["staff_id"]})
        self.admin(sc, "(d) staff_id of blanks", w, "assign", {"staff_id": "   "}, 422, {"error": "missing_required_fields", "required": ["staff_id"]})
        self.blocked(sc, "assign of a pending withdrawal (metadata assigned_to)", BLOCKER)

    def wallet_still(self, sc, text, user, e, real, locked):
        self.verify(sc, text, user, real, locked, e)
        self.chk(sc, f"{text}: database withdrawals count unchanged ({self.base})", self.count() == self.base, f"count={self.count()}")

    # -- WDR-09 ----------------------------------------------------------------------------------
    def wdr09(self):
        sc, user, nobody, w = "WDR-09", self.u("9"), self.u("9nobody"), str(uuid.uuid4())
        e = self.fund(sc, user, "100")
        r = self.c.cancel_withdrawal(user, w)
        self.answer(sc, "(a) cancel a random UUID for a user with a wallet", r, 404, exact={"error": "withdrawal_not_found"})
        self.wallet_still(sc, "after (a)", user, e, 100, 0)
        r = self.c.cancel_withdrawal(nobody, w)
        self.answer(sc, "(b) cancel for a user without a wallet", r, 404, exact={"error": "withdrawal_not_found"})
        self.wallet_still(sc, "after (b)", user, e, 100, 0)
        r = self.c.cancel_withdrawal(user, w, sub="matrix-api")
        self.answer(sc, "(c) cancel with a matrix-api token", r, 403, exact={"error": "service_subject_forbidden"})
        self.wallet_still(sc, "after (c)", user, e, 100, 0)
        self.blocked(sc, "cancel of a pending_review withdrawal (releases the hold)", BLOCKER)
        model_totals.record(self.ev, user, "USDT", D=100)

    # -- WDR-10 ----------------------------------------------------------------------------------
    def wdr10(self):
        sc, user, op = "WDR-10", self.u("10"), "op10-" + self.rid
        e = self.fund(sc, user, "300")
        cmd = self.c.r2_command(user, op, "withdrawal_reserve", "100", "0.25")
        r = self.c.wallet_command(cmd)
        self.r2(sc, "setup reserve op10 net 100 fee 0.25", r, "committed", cmd, net="100", fee="0.25", avail="199.75")
        rec = self.body(r) or {}
        e = {**e, "locks": [("active", "100.25", op)], "fences": [(("reserve_committed_unclaimed"), "100.25", rec.get("recovery_id"), None, None)],
             "ops": [("withdrawal_reserve", "committed", cmd["idempotency_key"])], "journals": [*e["journals"], ("reserve_create", "100.25")]}
        self.wallet_still(sc, "after the setup reserve", user, e, 300, "100.25")
        r = self.c.withdrawal_debit(user, {"amount": "100.25", "currency": "USDT"})
        self.answer(sc, "(a) withdrawal-debit 100.25", r, 404, exact={"error": "lock_not_found"})
        self.wallet_still(sc, "after (a)", user, e, 300, "100.25")
        r = self.c.withdrawal_debit(user, {"amount": "100.25", "currency": "USDT", "reference_id": op})
        self.answer(sc, "(b) withdrawal-debit 100.25 with reference_id op10 (the R2 hold is not a legacy lock)", r, 404, exact={"error": "lock_not_found"})
        self.wallet_still(sc, "after (b)", user, e, 300, "100.25")
        r = self.c.withdrawal_debit(user, {"amount": "0", "currency": "USDT"})
        self.answer(sc, "(c) withdrawal-debit amount 0", r, 422, exact={"error": "invalid_amount"})
        self.wallet_still(sc, "after (c)", user, e, 300, "100.25")
        r = self.c.withdrawal_debit(user, {"amount": "100.25", "currency": "USDT"}, sub="matrix-api")
        self.answer(sc, "(d) withdrawal-debit with a matrix-api token", r, 403, exact={"error": "service_subject_forbidden"})
        self.wallet_still(sc, "after (d)", user, e, 300, "100.25")
        n = self.dbrows("select count(*) from transaction_events e join wallets w on w.id = e.wallet_id where w.user_id=%s and e.type = 'withdrawal_debit'", (user,))
        self.chk(sc, "database: no withdrawal_debit event for the user", n is not None and n[0][0] == 0, f"rows={n}")
        self.blocked(sc, "consuming a legacy withdrawal lock (balance and locked both fall)", BLOCKER)
        model_totals.record(self.ev, user, "USDT", D=300)

    def run(self):
        for step in (self.wdr05, self.wdr06, self.wdr07, self.wdr08, self.wdr09, self.wdr10):
            step()


def main() -> int:
    return run_journey("WDR", "02-legacy-admin", "WDR-05", Journey)


if __name__ == "__main__":
    sys.exit(main())
