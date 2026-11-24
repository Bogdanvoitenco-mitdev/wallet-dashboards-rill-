#!/usr/bin/env python3
"""WDR journey 04: WDR-13 dispatch-fence activation (create, replay, refusals) and WDR-14 revoke, in the same run.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/wdr/04-fence-activation/journey.py [--force-fail <check_no>]`; needs E2E_DATABASE_URL (docs/LAB.md).
The activation is tenant and brand wide: the journey creates one (evidence_ref e2e-ref-<run>), revokes it in WDR-14 and leaves no
active activation; if the lab already holds an active one before the journey starts, that precondition FAILS and the journey
stops without creating anything. No wallet and no money are involved, so there are no model totals.
"""

import os
import re
import sys
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "WALLET_DIR",
    "/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab",
)

from harness import db, ledger, settings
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


PRECOND = {"claim_before_send_enforced": True, "legacy_workers_drained": True}
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


class Journey(Base):
    def rows(self):
        return self.dbrows("select state, evidence_kind, evidence_ref, asserted_by, preconditions, idempotency_key, revoked_by, revoke_reason, revoke_idempotency_key, id::text "
                           "from wallet_withdrawal_fence_activations where tenant_id=%s and brand_id=%s and evidence_ref=%s order by inserted_at", (self.tenant, self.brand, self.ref))

    def listing(self, sc, text, state):
        """The activation list of a state: None unless it answered HTTP 200 with status ok and a data list of well-formed rows."""
        r = self.c.fence_activations({"state": state})
        b = self.body(r)
        valid = (r.status_code == 200 and isinstance(b, dict) and b.get("status") == "ok" and isinstance(b.get("data"), list)
                 and all(isinstance(x, dict) and is_uuid(x.get("attestation_id")) and isinstance(x.get("state"), str) for x in b["data"]))
        self.chk(sc, f"{text}: GET activations?state={state} -> 200 with status ok and a data list of well-formed rows", valid, f"HTTP {r.status_code} {r.text[:200]}")
        return b["data"] if valid else None

    def snap(self):
        """The complete state of every activation row of the tenant and brand (ids, state, evidence, validity, revocation, timestamps)."""
        return self.dbrows("select id::text, state, evidence_kind, evidence_ref, evidence_sha256, preconditions, asserted_by, idempotency_key, request_fingerprint, valid_from, expires_at, "
                           "revoked_at, revoked_by, revoke_reason, revoke_idempotency_key, updated_at from wallet_withdrawal_fence_activations where tenant_id=%s and brand_id=%s order by id",
                           (self.tenant, self.brand))

    def stay(self, sc, text, call, status, exact, replayed=False):
        """A refusal or replay: the exact answer, then at once the complete activation state must equal the state before the request."""
        before = self.snap()
        r = call()
        self.answer(sc, text, r, status, exact=exact, replayed=replayed)
        after = self.snap()
        changed = sorted({x[0] for x in (before or []) if x not in (after or [])} | {x[0] for x in (after or []) if x not in (before or [])})
        self.chk(sc, f"{text[:3]} the complete activation state ({len(before or [])} rows: ids, state, evidence, expires_at, revocation) is unchanged", before is not None and before == after, f"changed rows={changed}")
        return r

    def owned_active(self, sc, text):
        """The run's own active activations from a valid listing (None when the listing is invalid: a FAIL row is written)."""
        rows = self.listing(sc, text, "active")
        if rows is None:
            return None
        return [x for x in rows if x.get("evidence_ref") == self.ref or x.get("attestation_id") == getattr(self, "attestation", None)]

    def cleanup(self):
        """Leave no active activation of this run, whatever happened. API only (a database failure cannot prevent it). Every answer is
        validated, the known owned id is revoked even when the listing is unusable, and a last listing must be valid and free of the run's
        activations; a failed cleanup is its own FAIL row and the original failure propagates unchanged."""
        sc = "WDR-14"
        if getattr(self, "ref", None) is None:
            return
        try:
            owned = self.owned_active(sc, "cleanup")
            known = getattr(self, "attestation", None)
            targets = [x.get("attestation_id") for x in (owned or [])]
            if owned is None and known:
                targets = [known]  # the listing is unusable: revoke the known owned id anyway
            for aid in dict.fromkeys(targets):
                rr = self.c.fence_activation_revoke(aid, {"revoked_by": self.by, "reason": "e2e cleanup"}, f"VC-{self.rid}")
                b = self.body(rr)
                self.chk(sc, f"cleanup: revoke the run's active activation {aid} -> 200 with state revoked",
                         rr.status_code == 200 and isinstance(b, dict) and b.get("status") == "ok" and (b.get("data") or {}).get("state") == "revoked", f"HTTP {rr.status_code} {rr.text[:200]}")
            left = self.owned_active(sc, "cleanup verification")
            self.chk(sc, "cleanup: a valid listing shows no active activation of the run", left == [], f"left={left}")
        except Exception as exc:  # noqa: BLE001  the cleanup must never hide the original failure
            self.chk(sc, "cleanup: the run's activation could be revoked and verified", False, f"{type(exc).__name__}: {exc}")

    def whole_seconds(self, v):
        """expires_at is the requested instant, in whole seconds (the wallet writes it as ...:SS.000000Z)."""
        try:
            t = datetime.fromisoformat(v)
        except (AttributeError, ValueError):
            return False
        return t == datetime.fromisoformat(self.expires) and t.microsecond == 0

    def data_ok(self, d, state):
        return (is_uuid(d.get("attestation_id")) and d.get("tenant_id") == self.tenant and d.get("brand_id") == self.brand and d.get("state") == state
                and d.get("evidence_kind") == "operator_assertion" and d.get("evidence_ref") == self.ref and d.get("asserted_by") == self.by
                and d.get("preconditions") == PRECOND and d.get("evidence_sha256") is None and isinstance(d.get("valid_from"), str) and self.whole_seconds(d.get("expires_at"))
                and (d.get("revoked_at") is None if state == "active" else isinstance(d.get("revoked_at"), str)))

    # -- WDR-13 ----------------------------------------------------------------------------------
    def wdr13(self):
        sc = "WDR-13"
        self.readonly(sc)
        self.ref, self.by = f"e2e-ref-{self.rid}", f"e2e-operator-{self.rid}"
        self.expires = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.f1 = f"F1-{self.rid}"
        pre = self.listing(sc, "setup", "active")
        dbact = self.dbrows("select count(*) from wallet_withdrawal_fence_activations where tenant_id=%s and brand_id=%s and state='active'", (self.tenant, self.brand))
        clean = pre == [] and dbact == [(0,)]
        self.chk(sc, "setup: the listing is valid and the API and the database both confirm no active activation before the journey", clean,
                 f"api={None if pre is None else [(x.get('attestation_id'), x.get('evidence_ref')) for x in pre]} database_active={dbact}")
        if not clean:
            raise RuntimeError("the activation preflight did not confirm 'no active activation': nothing was created")
        self.body_a = {"evidence_kind": "operator_assertion", "evidence_ref": self.ref, "asserted_by": self.by, "preconditions": dict(PRECOND), "expires_at": self.expires}
        r = self.c.fence_activation_create(self.body_a, self.f1)
        b = self.body(r) or {}
        d = b.get("data") or {}
        self.answer(sc, "(a) create the activation with key F1", r, 201)
        self.chk(sc, "(a) body: status ok, data with attestation_id, tenant, brand, state active, the given evidence, preconditions and whole-second expires_at, evidence_sha256 null, valid_from, revoked_at null",
                 b.get("status") == "ok" and self.data_ok(d, "active") and bool(ISO.match(d.get("expires_at") or "")), f"body={r.text[:420]}")
        self.attestation = d.get("attestation_id")
        self.first = b
        row = self.rows()
        self.chk(sc, "(a) database: exactly one activation row of the run, active, with the given evidence, asserter, preconditions and key F1",
                 len(row) == 1 and row[0][:6] == ("active", "operator_assertion", self.ref, self.by, PRECOND, self.f1) and row[0][9] == self.attestation, f"rows={row}")
        self.stay(sc, "(b) the same request again", lambda: self.c.fence_activation_create(self.body_a, self.f1), 201, self.first, replayed=True)
        self.chk(sc, "(b) database: still one row", len(self.rows()) == 1, f"rows={len(self.rows())}")
        self.stay(sc, "(c) key F1 with another evidence_ref", lambda: self.c.fence_activation_create({**self.body_a, "evidence_ref": self.ref + "-other"}, self.f1), 409, {"error": "idempotency_replay_conflict"})
        self.chk(sc, "(c) database: still one row of the run and none for the other evidence_ref", len(self.rows()) == 1 and not self.dbrows("select 1 from wallet_withdrawal_fence_activations where evidence_ref=%s", (self.ref + "-other",)), "")
        self.stay(sc, "(d) preconditions with only claim_before_send_enforced",
                  lambda: self.c.fence_activation_create({**self.body_a, "preconditions": {"claim_before_send_enforced": True}}, f"F3-{self.rid}"), 422,
                  {"status": "error", "code": "VALIDATION_FAILED", "details": {"preconditions": "must assert exactly claim_before_send_enforced and legacy_workers_drained"}})
        self.chk(sc, "(d) database: still one row of the run", len(self.rows()) == 1, "")
        far = (datetime.now(UTC) + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.stay(sc, "(e) expires_at 8 days ahead", lambda: self.c.fence_activation_create({**self.body_a, "expires_at": far}, f"F4-{self.rid}"), 422,
                  {"status": "error", "code": "VALIDATION_FAILED", "details": {"expires_at": "exceeds seven days"}})
        self.chk(sc, "(e) database: still one row of the run", len(self.rows()) == 1, "")
        act = self.listing(sc, "(f)", "active")
        mine = [x for x in (act or []) if x.get("attestation_id") == self.attestation]
        self.chk(sc, "(f) the list contains the attestation of (a), complete as created", len(mine) == 1 and self.data_ok(mine[0], "active"), f"matching={len(mine)} of {len(act or [])}")
        self.stay(sc, "(g) as (a) with a matrix-payment token", lambda: self.c.fence_activation_create(self.body_a, self.f1, sub="matrix-payment"), 403, {"error": "service_subject_forbidden"})
        self.chk(sc, "(g) database: still one row of the run, active", len(self.rows()) == 1 and self.rows()[0][0] == "active", "")

    # -- WDR-14 ----------------------------------------------------------------------------------
    def wdr14(self):
        sc = "WDR-14"
        v1 = f"V1-{self.rid}"
        rb = {"revoked_by": self.by, "reason": "e2e restore"}
        path_id = self.attestation
        r = self.c.fence_activation_revoke(path_id, rb, v1)
        b = self.body(r) or {}
        d = b.get("data") or {}
        self.answer(sc, "(a) revoke A with key V1", r, 200)
        self.chk(sc, "(a) body: status ok, state revoked, revoked_at set, the other fields as created", b.get("status") == "ok" and self.data_ok(d, "revoked") and d.get("attestation_id") == path_id, f"body={r.text[:420]}")
        first = b
        row = self.rows()
        self.chk(sc, "(a) database: the row is revoked with revoked_by, revoke_reason and revoke_idempotency_key V1",
                 len(row) == 1 and row[0][0] == "revoked" and row[0][6:9] == (self.by, "e2e restore", v1), f"rows={row}")
        self.stay(sc, "(b) revoke A again with key V2", lambda: self.c.fence_activation_revoke(path_id, rb, f"V2-{self.rid}"), 409,
                  {"status": "error", "code": "ACTIVATION_ALREADY_REVOKED", "details": {}})
        self.chk(sc, "(b) database: the row is unchanged (revoke key V1)", self.rows()[0][6:9] == (self.by, "e2e restore", v1), f"rows={self.rows()}")
        self.stay(sc, "(c) revoke A with key V1 again", lambda: self.c.fence_activation_revoke(path_id, rb, v1), 200, first, replayed=True)
        self.stay(sc, "(d) revoke a random UUID", lambda: self.c.fence_activation_revoke(str(uuid.uuid4()), rb, f"V3-{self.rid}"), 404,
                  {"status": "error", "code": "ACTIVATION_NOT_FOUND", "details": {}})
        # card as amended by ANSWER-10: a new key V4 (with V1 the idempotency layer answers 409 first, correct wallet behaviour)
        self.stay(sc, "(e) revoke A with a new key V4 and a body lacking reason", lambda: self.c.fence_activation_revoke(path_id, {"revoked_by": self.by}, f"V4-{self.rid}"), 422,
                  {"status": "error", "code": "VALIDATION_FAILED", "details": {}})
        self.chk(sc, "(e) database: the row is unchanged (revoke key V1, reason e2e restore)", self.rows()[0][0] == "revoked" and self.rows()[0][6:9] == (self.by, "e2e restore", v1), f"rows={self.rows()}")
        act = self.listing(sc, "(f)", "active")
        self.chk(sc, "(f) no active entry with the attestation id A, and none left by the run", act is not None and not [x for x in act if x.get("attestation_id") == path_id or x.get("evidence_ref") == self.ref], f"active={None if act is None else len(act)}")
        rev = self.listing(sc, "(f)", "revoked")
        self.chk(sc, "(f) the revoked list holds A", any(x.get("attestation_id") == path_id for x in (rev or [])), f"revoked={None if rev is None else len(rev)}")
        self.chk(sc, "database: no active activation of the run is left", not self.dbrows("select 1 from wallet_withdrawal_fence_activations where evidence_ref=%s and state='active'", (self.ref,)), "")

    def run(self):
        try:
            self.wdr13()
            self.wdr14()
        finally:
            self.cleanup()  # leaves no active activation of this run, also after an exception; the original failure propagates


def main() -> int:
    return run_journey("WDR", "04-fence-activation", "WDR-13", Journey)


if __name__ == "__main__":
    sys.exit(main())
