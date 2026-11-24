#!/usr/bin/env python3
"""WDR journey 03: WDR-11 dispatch claims and WDR-12 release outcome lookup.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/wdr/03-dispatch/journey.py [--force-fail <check_no>]`; needs E2E_DATABASE_URL (docs/LAB.md).
WDR-11: one claim wins, the others are denied; the dispatch fence row (state, claim id, claim key) is read after every step and no
claim moves money. WDR-12: reads only; the release outcome with data needs a guarantee release (setting off in the lab, a reserve
older than 2 hours) and is recorded as a BLOCKED NOTE row (D-W24). Model totals: both wallets settle 100.25 (T).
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


BLOCKER12 = ("the guarantee release needs WALLET_WITHDRAWAL_DISPATCH_FENCE_RELEASE_ENABLED (default false, runtime.exs:126-134, not set in the lab), "
             "a reserve older than 2 hours that nobody claimed and an unexpired activation (dispatch_fence_release.ex:1-25, 52-53); no journey may wait "
             "2 hours or change that setting (D-W24)")


class Journey(Base):
    def reserve_op(self, sc, user, op, e):
        cmd = self.c.r2_command(user, op, "withdrawal_reserve", "100", "0.25")
        r = self.c.wallet_command(cmd)
        self.r2(sc, f"setup reserve {op[:5]} net 100 fee 0.25", r, "committed", cmd, net="100", fee="0.25", avail="199.75")
        rec = self.body(r) or {}
        e = {**e, "locks": [("active", "100.25", op)], "fences": [("reserve_committed_unclaimed", "100.25", rec.get("recovery_id"), None, None)],
             "ops": [("withdrawal_reserve", "committed", cmd["idempotency_key"])], "journals": [*e["journals"], ("reserve_create", "100.25")]}
        self.verify(sc, "after the setup reserve", user, 300, "100.25", e)
        return rec, e

    def settle_op(self, sc, user, op, rec, e):
        stl = self.c.r2_command(user, op, "withdrawal_settle", 0, 0)
        self.r2(sc, f"settle {op[:5]}", self.c.wallet_command(stl), "committed", stl, net="100", fee="0.25", avail="199.75")
        e = {**e, "locks": [("consumed", "100.25", op)], "fences": [("closed_by_command", "100.25", rec.get("recovery_id"), "settle", e["fences"][0][4])],
             "ops": [*e["ops"], ("withdrawal_settle", "committed", stl["idempotency_key"])], "journals": [*e["journals"], ("settlement", "100.25")]}
        self.verify(sc, "after the settle", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        return e

    def fence_row(self, rid_):
        """The complete stored dispatch fence row (state, claim, timestamps, close reason): every refusal and replay must leave it as it was."""
        return self.dbrows("select state, claim_id::text, claim_idempotency_key, claimed_at, released_at, closed_at, closed_reason, gross_units, lock_id::text, updated_at "
                           "from wallet_withdrawal_dispatch_fences where id::text = %s", (rid_,))

    def claim(self, sc, text, body, key, status, fields=None, exact=None, replayed=False, stable=None):
        before = self.fence_row(stable) if stable else None
        r = self.c.dispatch_claim(body, key)
        self.answer(sc, text, r, status, exact=exact, fields=fields, replayed=replayed)
        if stable:
            after = self.fence_row(stable)
            self.chk(sc, f"{text[:3]} the stored fence row (state, claim_id, claim key, timestamps, close reason) is unchanged", len(before) == 1 and before == after, f"before={before} after={after}")
        return r

    # -- WDR-11 ----------------------------------------------------------------------------------
    def wdr11(self):
        sc, user, op = "WDR-11", self.u("11"), "op11-" + self.rid
        e = self.fund(sc, user, "300")
        rec, e = self.reserve_op(sc, user, op, e)
        rid_ = rec.get("recovery_id")
        body = {"recovery_id": rid_, "business_operation_id": op, "player_id": user, "currency": "USDT"}
        echo = {"recovery_id": rid_, "business_operation_id": op, "tenant_id": self.tenant, "brand_id": self.brand, "player_id": user, "currency": "USDT", "contract_version": "p1-fence.v0"}
        c1, c2, c3, c4 = (f"C{i}-{self.rid}" for i in (1, 2, 3, 4))
        r = self.claim(sc, "(a) claim with key C1", body, c1, 200, fields={**echo, "result": "claimed", "state": "claimed"})
        first = self.body(r) or {}
        self.chk(sc, "(a) claim_id is a UUID and claimed_at is set", is_uuid(first.get("claim_id")) and isinstance(first.get("claimed_at"), str), f"claim_id={first.get('claim_id')} claimed_at={first.get('claimed_at')}")
        e = {**e, "fences": [("claimed", "100.25", rid_, None, c1)]}
        self.verify(sc, "after (a)", user, 300, "100.25", e)
        self.chk(sc, "(a) database: the fence holds claim_id of the answer", self.dbrows("select claim_id::text from wallet_withdrawal_dispatch_fences where id::text=%s", (rid_,)) == [(first.get("claim_id"),)], "")
        r = self.claim(sc, "(b) claim with key C1 again", body, c1, 200, exact=first, replayed=True, stable=rid_)
        self.verify(sc, "after (b)", user, 300, "100.25", e)
        self.claim(sc, "(c) claim with key C2", body, c2, 200, fields={"result": "denied_already_claimed", "state": "claimed", "contract_version": "p1-fence.v0"}, stable=rid_)
        self.verify(sc, "after (c)", user, 300, "100.25", e)
        self.claim(sc, "(d) claim with key C3 and player_id other", {**body, "player_id": "other"}, c3, 200, fields={"result": "denied_identity_mismatch", "state": "unknown", "contract_version": "p1-fence.v0"}, stable=rid_)
        self.verify(sc, "after (d)", user, 300, "100.25", e)
        self.claim(sc, "(e) claim for a random recovery_id and the never reserved op11u", {**body, "recovery_id": str(uuid.uuid4()), "business_operation_id": "op11u-" + self.rid},
                   f"C5-{self.rid}", 200, fields={"result": "denied_unknown", "state": "unknown", "contract_version": "p1-fence.v0"}, stable=rid_)
        self.verify(sc, "after (e)", user, 300, "100.25", e)
        e = self.settle_op(sc, user, op, rec, e)
        self.claim(sc, "(f) claim with key C4 after the settle", body, c4, 200, fields={**echo, "result": "denied_closed", "state": "closed_by_command"}, stable=rid_)
        self.verify(sc, "after (f)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        nb = {k: v for k, v in body.items() if k != "business_operation_id"}
        self.claim(sc, "(g) body without business_operation_id", nb, f"C6-{self.rid}", 422, fields={"error": "missing_required_fields"}, stable=rid_)
        self.verify(sc, "after (g)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        self.claim(sc, "(h) recovery_id x", {**body, "recovery_id": "x"}, f"C7-{self.rid}", 422, exact={"error": "invalid_recovery_id"}, stable=rid_)
        self.verify(sc, "after (h)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        self.claim(sc, "(i) body with tenant_id other", {**body, "tenant_id": "other"}, f"C8-{self.rid}", 400, exact={"error": "tenant_id_mismatch"}, stable=rid_)
        self.verify(sc, "after (i)", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
        model_totals.record(self.ev, user, "USDT", D=300, T="100.25")

    # -- WDR-12 ----------------------------------------------------------------------------------
    def wdr12(self):
        sc, user, op, opu = "WDR-12", self.u("12"), "op12-" + self.rid, "op12u-" + self.rid
        e = self.fund(sc, user, "300")
        rec, e = self.reserve_op(sc, user, op, e)
        e = self.settle_op(sc, user, op, rec, e)
        q = {"player_id": user, "currency": "USDT"}

        def read(text, o, params, status, exact, sub="matrix-payment"):
            r = self.c.release_outcome(o, params, sub=sub)
            self.answer(sc, text, r, status, exact=exact)
            self.verify(sc, f"after {text[:3]}", user, "199.75", 0, e, counters={"total_withdrawn": "100.25"})
            n = self.dbrows("select count(*) from wallet_withdrawal_release_outcomes where business_operation_id in (%s, %s) and tenant_id=%s", (op, opu, self.tenant))
            self.chk(sc, f"{text[:3]} database: no release outcome row for op12 or op12u", n is not None and n[0][0] == 0, f"rows={n}")

        read("(a) outcome of the settled op12", op, q, 200, {"outcome": None})
        read("(b) outcome of the never reserved op12u", opu, q, 200, {"outcome": None})
        read("(c) op12 without player_id", op, {"currency": "USDT"}, 422, {"error": "missing_player_id"})
        read("(d) op12 without currency", op, {"player_id": user}, 422, {"error": "missing_currency"})
        read("(e) as (a) with a matrix-api token", op, q, 403, {"error": "service_subject_forbidden"}, sub="matrix-api")
        self.blocked(sc, "an outcome object and attestation_current after a guarantee release", BLOCKER12)
        model_totals.record(self.ev, user, "USDT", D=300, T="100.25")

    def run(self):
        self.readonly("WDR-11")
        self.wdr11()
        self.wdr12()


def main() -> int:
    return run_journey("WDR", "03-dispatch", "WDR-11", Journey)


if __name__ == "__main__":
    sys.exit(main())
