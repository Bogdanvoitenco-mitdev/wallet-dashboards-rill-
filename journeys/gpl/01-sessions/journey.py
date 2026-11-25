#!/usr/bin/env python3
"""GPL journey: GPL-01, GPL-03..GPL-07 seamless gameplay sessions (GPL-02 is journeys/gpl/02-simulation).

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/gpl/01-sessions/journey.py [--force-fail <check_no>]`.
Needs the lab gameplay policy (stack/publish_policy.py) and E2E_DATABASE_URL (no default; without it the database
checks FAIL, rule 6). Test data: users `e2e_gpl_<run>_*` created through the API, fresh run id, no seed wallet.

Every money step is verified through the API wallet read, the session balance, the transaction list and the database
(x 10^18); every refusal is followed at once by the same checks (rule 5). A wallet answer that differs from an approved
card is a FAIL; the card and the check are never adapted (D-W19).
"""

import json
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

from harness import db, keys, ledger, model_totals, settings
from harness.client import Client
from harness.evidence import Evidence

D = Decimal
SCALE = 10**18
GAME, PROVIDER, ENV = "e2e-game-1", "e2e-provider", keys.ENVIRONMENT  # the provider support of stack/publish_policy.py
# the operations each card's claim names (journeys/CATALOG.md, Preconditions); a call whose operation the card does not
# list (setup launch or bind, a balance read for verification) uses a token with just that one operation
CARD_OPS = {
    "GPL-01": ("launch_session", "bind_session", "read_session_balance"),
    "GPL-03": ("place_bet", "read_session_balance"),
    "GPL-04": ("place_bet", "refund_bet"),
    "GPL-05": ("place_bet",),
    "GPL-06": ("place_bet", "record_win", "read_session_balance", "bind_session", "close_session"),
    "GPL-07": ("place_bet", "record_win", "refund_bet"),
}
KNOWN_REF = "confirmed by Bogdan Voitenco, 2026-11-24, control/s2/ANSWER-3.md"
KIND_OP = {"bets": "place_bet", "wins": "record_win", "refunds": "refund_bet", "close": "close_session"}


def rate_ok(rate) -> bool:
    """An identity rate: numerator and denominator are positive integer strings and equal (1:1)."""
    if not isinstance(rate, dict):
        return False
    n, d = rate.get("numerator"), rate.get("denominator")
    return all(isinstance(x, str) and x.isascii() and x.isdigit() and int(x) > 0 for x in (n, d)) and int(n) == int(d)


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return Path(root) / HERE.parent.name / HERE.name / "evidence" if root else HERE / "evidence"


class Journey:
    def __init__(self, ev: Evidence, c: Client, conn):
        self.ev, self.c, self.conn = ev, c, conn
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.rid = uuid.uuid4().hex[:8]
        self.sc, self.n = None, 0
        self.card_ops = ()
        self.known_ref = None  # set while the checks of a confirmed wallet defect run (D-W19)
        self.group = []  # held rows of that defect: (name, meets the card, exactly the defect, observed)

    # -- helpers ---------------------------------------------------------------------------------
    def u(self, tag):
        return f"e2e_gpl_{self.rid}_{tag}"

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

    def flush_known(self, sc):
        """One outcome for every held observation of the confirmed defect: KNOWN only if all are the exact signature, FIXED only if all meet the card,
        and in both cases no other check of the scenario failed (balances, ledger, sums are right); else FAIL."""
        out = self.ev.known_group(self.group, KNOWN_REF, self.ev.scenario_clean(sc))
        self.group = []
        return out

    def opsfor(self, needed):
        return self.card_ops if needed in self.card_ops else (needed,)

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

    def dbrows(self, sql, params):
        return self.conn.execute(sql, params).fetchall() if self.conn is not None else None

    def answer(self, sc, text, r, status, fields=None, exact=None, replayed=False):
        """Exact status; `fields` must all match, `exact` is the whole body; the replay header only when replayed."""
        b = self.body(r)
        ok = r.status_code == status and r.headers.get("x-idempotent-replayed") == ("true" if replayed else None)
        ok = ok and (exact is None or b == exact)
        ok = ok and all(isinstance(b, dict) and b.get(k) == v for k, v in (fields or {}).items())
        return self.chk(sc, f"{text} -> {status}" + (" replayed" if replayed else ""), ok,
                        f"HTTP {r.status_code} replayed={r.headers.get('x-idempotent-replayed')} body={r.text[:260]}")

    def money(self, sc, text, r, kind, outcome, sid, rnd, amount, balance):
        """A 200 bet, win or refund answer: every field of the contract (docs/contracts/gameplay-api-v1.md Success)."""
        b = self.body(r) or {}
        rate = b.get("rate")
        ok = (
            r.status_code == 200 and r.headers.get("x-idempotent-replayed") is None
            and b.get("outcome") == outcome and b.get("kind") == kind and b.get("session_id") == sid and b.get("round_id") == rnd
            and self.num(b, "game_amount") == D(amount) and self.num(b, "wallet_amount") == D(amount)
            and b.get("gameplay_currency") == "USDT" and b.get("wallet_currency") == "USDT" and b.get("currency") == "USDT"
            and b.get("rate_source") == "identity" and rate_ok(rate)
            and self.num(b, "balance") == D(balance) and isinstance(b.get("operation_id"), str)
        )
        return self.chk(sc, f"{text} -> 200 {outcome} {kind} amount {amount} balance {balance}", bool(ok), f"HTTP {r.status_code} body={r.text[:300]}")

    def refusal(self, sc, text, r, status, code, retryable=False):
        return self.answer(sc, f"{text} -> {status} {code}", r, status, exact={"error": code, "retryable": retryable})

    def three(self, sc, text, user, bal, rows, sid=None, nops=None, locked=0, cur="USDT"):
        """API wallet and session balance, transaction list, database (x 10^18) after a step or a refusal.
        rows: expected ledger rows oldest first (type, amount, before, after, reference)."""
        bal = D(bal)
        r = self.c.get_wallet(user, cur)
        w = self.body(r) if r.status_code == 200 else None
        self.chk(sc, f"{text}: API wallet balance {bal} locked {locked}", w is not None and self.num(w, "real_balance") == bal and self.num(w, "locked_balance") == D(locked),
                 f"HTTP {r.status_code} real={self.num(w, 'real_balance') if w else None}")
        if sid:
            r = self.c.session_balance(sid, user, PROVIDER, operations=self.opsfor("read_session_balance"))
            b = self.body(r) or {}
            self.chk(sc, f"{text}: session balance {bal}", r.status_code == 200 and self.num(b, "balance") == bal and b.get("currency") == cur and rate_ok(b.get("rate")), f"HTTP {r.status_code} {r.text[:120]}")
        exp = [(t, D(a), D(x), D(y), ref) for t, a, x, y, ref in rows]
        raw = self.rawrows(user, cur)
        got = [(x["type"], ledger.dec(x["amount"]), ledger.dec(x["balance_before"]), ledger.dec(x["balance_after"]), x["reference"]) for x in raw]
        self.chk(sc, f"{text}: ledger holds exactly {len(exp)} row(s) as expected", got == exp and all(x["status"] == "completed" and x["currency"] == cur for x in raw),
                 str([(t, str(a), str(x), str(y), ref) for t, a, x, y, ref in got]))
        if self.conn is None:
            return self.chk(sc, f"{text}: database row x 10^18", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        wrow = self.dbrows("select real_balance, locked_balance from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency=%s", (user, self.tenant, self.brand, cur))
        erows = self.dbrows("select e.type, e.amount, e.balance_before, e.balance_after, e.reference, e.status from transaction_events e join wallets w on w.id = e.wallet_id "
                            "where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency=%s order by e.inserted_at, e.id", (user, self.tenant, self.brand, cur))
        dgot = [(str(t), db.from_storage(a), db.from_storage(x), db.from_storage(y), ref) for t, a, x, y, ref, st in erows]
        ok = len(wrow) == 1 and wrow[0][0] == int(bal * SCALE) and wrow[0][1] == int(D(locked) * SCALE) and dgot == exp and all(e[5] == "completed" for e in erows)
        obs = f"wallet={[(str(a), str(b)) for a, b in wrow]} events={len(dgot)}"
        if nops is not None:
            n = self.dbrows("select count(*) from wallet_operations where player_id=%s and tenant_id=%s and brand_id=%s", (user, self.tenant, self.brand))[0][0]
            ok, obs = ok and n == nops, obs + f" wallet_operations={n} (expected {nops})"
        return self.chk(sc, f"{text}: database real_balance {bal} x 10^18, {len(exp)} event row(s)" + (f", {nops} operation row(s)" if nops is not None else ""), ok, obs)

    def rawrows(self, user, cur="USDT"):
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

    def session_row(self, sc, text, user, **expect):
        """The player's session rows in the database: exactly one, with the expected columns."""
        rows = self.dbrows("select status, provider_session_id, gameplay_currency, source_wallet_id::text, launch_attempt_id, close_reason, closed_by, close_command_id, closed_at is not null, id::text "
                           "from wallet_source_cash_sessions where player_id=%s and tenant_id=%s and brand_id=%s", (user, self.tenant, self.brand))
        if rows is None:
            return self.chk(sc, text, False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        keys_ = ["status", "provider_session_id", "gameplay_currency", "source_wallet_id", "launch_attempt_id", "close_reason", "closed_by", "close_command_id", "closed", "id"]
        row = dict(zip(keys_, rows[0], strict=True)) if len(rows) == 1 else {}
        return self.chk(sc, text, len(rows) == 1 and all(row.get(k) == v for k, v in expect.items()), f"rows={len(rows)} row={row}")

    def counters(self, sc, text, user, wagered, won, bal):
        """The lifetime counters read back (API and database); the same API read must also show the expected real_balance `bal` (a read
        whose balance is wrong is neither the defect nor the card)."""
        r = self.c.get_wallet(user)
        w = self.body(r) or {}
        q = self.dbrows("select total_wagered, total_won from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency='USDT'", (user, self.tenant, self.brand))
        self.chk(sc, f"{text}: API total_wagered {wagered} total_won {won}", r.status_code == 200 and self.num(w, "real_balance") == D(bal) and self.num(w, "total_wagered") == D(wagered) and self.num(w, "total_won") == D(won),
                 f"real_balance={w.get('real_balance')} (expected {bal}) total_wagered={w.get('total_wagered')} total_won={w.get('total_won')}",
                 defect=r.status_code == 200 and self.num(w, "real_balance") == D(bal) and self.num(w, "total_wagered") == 0 and self.num(w, "total_won") == 0)
        self.chk(sc, f"{text}: database total_wagered {wagered} x 10^18, total_won {won} x 10^18", q is not None and len(q) == 1 and q[0][0] == int(D(wagered) * SCALE) and q[0][1] == int(D(won) * SCALE),
                 f"rows={q}", defect=q is not None and len(q) == 1 and q[0][0] == 0 and q[0][1] == 0)

    def start(self, sc, tag, amount, bind=True):
        """Wallet (201, then credit 200), policy read, launch (201) and bind (200), every answer asserted and verified."""
        self.card_ops = CARD_OPS[sc]
        user = self.u(tag)
        r = self.c.create_wallet(user)
        wb = self.body(r) or {}
        self.chk(sc, f"setup create wallet {user} answers 201 with user, USDT and balance 0", r.status_code == 201 and wb.get("user_id") == user and wb.get("currency") == "USDT" and self.num(wb, "real_balance") == 0, f"HTTP {r.status_code}")
        wid = wb.get("id")
        self.three(sc, "after the wallet creation", user, 0, [])
        r = self.c.credit(user, amount, idem=f"e2e-gpl-{self.rid}-{tag}-fund")
        self.chk(sc, f"setup credit {amount} answers 200 with balance {amount}", r.status_code == 200 and self.num(self.body(r) or {}, "balance") == D(amount), f"HTTP {r.status_code}")
        rows = [("credit", amount, 0, amount, "deposit")]
        self.three(sc, f"after the setup credit {amount}", user, amount, rows)
        pol = self.sources(sc, user, wid, amount)
        launch = f"L-{self.rid}-{tag}"
        r = self.c.launch_session(user, wid, GAME, PROVIDER, pol["policy_version"], pol["policy_hash"], launch, operations=self.opsfor("launch_session"))
        b = self.body(r) or {}
        sid = b.get("session_id")
        self.chk(sc, "setup launch -> 201 pending", r.status_code == 201 and b.get("status") == "pending" and b.get("source_wallet_id") == wid and b.get("provider_session_id") is None, f"HTTP {r.status_code} {r.text[:200]}")
        self.session_row(sc, "setup: database session row is pending", user, status="pending", launch_attempt_id=launch)
        if bind:
            r = self.c.gameplay_post(f"/sessions/{sid}/bind", user, PROVIDER, self.opsfor("bind_session"), {"provider_session_id": "PS", "provider_id": PROVIDER, "game_id": GAME}, f"bind-{self.rid}-{tag}")
            self.answer(sc, "setup bind", r, 200, {"status": "active", "session_id": sid, "provider_session_id": "PS", "source_wallet_id": wid})
            self.session_row(sc, "setup: database session row is active with provider_session_id PS", user, status="active", provider_session_id="PS")
        self.three(sc, "after the setup session", user, amount, rows, sid=sid, nops=0)
        return user, wid, sid, rows

    def sources(self, sc, user, wid, free):
        r = self.c.gameplay_sources(user, GAME, PROVIDER, ENV)
        b = self.body(r) or {}
        cands = b.get("candidates") or []
        cand = cands[0] if len(cands) == 1 else {}
        ok = (r.status_code == 200 and len(cands) == 1 and cand.get("source_currency") == "USDT" and self.num(cand, "free_balance") == D(free)
              and cand.get("gameplay_currency") == "USDT" and cand.get("selection") == "native" and cand.get("eligible") is True and cand.get("reason") is None
              and cand.get("source_wallet_id") == wid and isinstance(b.get("policy_version"), str) and len(b.get("policy_hash") or "") == 64)
        self.chk(sc, f"gameplay-sources -> 200, one eligible native USDT candidate with free_balance {free}, policy version and hash", ok, f"HTTP {r.status_code} {r.text[:300]}")
        return b

    def cmd(self, user, sid, kind, key, **body):
        return self.c.gameplay_post(f"/sessions/{sid}/{kind}", user, PROVIDER, self.opsfor(KIND_OP[kind]), body, key)

    # -- GPL-01 ----------------------------------------------------------------------------------
    def gpl01(self):
        sc, user = "GPL-01", self.u("1")
        self.card_ops = CARD_OPS[sc]
        r = self.c.create_wallet(user)
        wb = self.body(r) or {}
        self.chk(sc, "setup create wallet answers 201 with user, USDT and balance 0", r.status_code == 201 and wb.get("user_id") == user and self.num(wb, "real_balance") == 0, f"HTTP {r.status_code}")
        wid = wb.get("id")
        self.three(sc, "after the wallet creation", user, 0, [])
        r = self.c.credit(user, "100", idem=f"e2e-gpl-{self.rid}-1-fund")
        self.chk(sc, "setup credit 100 answers 200 with balance 100", r.status_code == 200 and self.num(self.body(r) or {}, "balance") == 100, f"HTTP {r.status_code}")
        rows = [("credit", 100, 0, 100, "deposit")]
        self.three(sc, "after the setup credit", user, 100, rows)
        pol = self.sources(sc, user, wid, "100")
        L = f"L-{self.rid}-1"
        launch = lambda: self.c.launch_session(user, wid, GAME, PROVIDER, pol["policy_version"], pol["policy_hash"], L, operations=self.opsfor("launch_session"))
        r = launch()
        b = self.body(r) or {}
        sid = b.get("session_id")
        pending = {"status": "pending", "gameplay_currency": "USDT", "source_wallet_id": wid, "source_currency": "USDT", "provider_session_id": None}
        try:
            uuid.UUID(sid)
            uuid_ok = True
        except (TypeError, ValueError):
            uuid_ok = False
        self.chk(sc, "launch -> 201 pending with the exact session fields and a UUID session_id", uuid_ok and r.status_code == 201 and b == {**pending, "session_id": sid}, f"HTTP {r.status_code} {r.text[:260]}")
        self.session_row(sc, "database: one session row, pending, launch attempt L, gameplay USDT, source wallet", user, status="pending", launch_attempt_id=L, gameplay_currency="USDT", source_wallet_id=wid, provider_session_id=None)
        self.three(sc, "after the launch", user, 100, rows, nops=0)
        r2 = launch()
        self.answer(sc, "the same launch again", r2, 201, exact=b, replayed=True)
        self.session_row(sc, "database: still one session row after the replayed launch", user, status="pending", launch_attempt_id=L)
        self.three(sc, "after the replayed launch", user, 100, rows, nops=0)
        r = self.c.gameplay_post(f"/sessions/{sid}/bind", user, PROVIDER, self.opsfor("bind_session"), {"provider_session_id": "PS", "provider_id": PROVIDER, "game_id": GAME}, f"bind-{self.rid}-1")
        self.answer(sc, "bind", r, 200, {"status": "active", "session_id": sid, "provider_session_id": "PS", "source_wallet_id": wid, "source_currency": "USDT", "gameplay_currency": "USDT"})
        self.session_row(sc, "database: one session row, active, provider_session_id PS", user, status="active", provider_session_id="PS", launch_attempt_id=L, gameplay_currency="USDT", source_wallet_id=wid)
        self.three(sc, "after the bind", user, 100, rows, nops=0)
        r = self.c.session_balance(sid, user, PROVIDER, operations=self.opsfor("read_session_balance"))
        b = self.body(r) or {}
        rate = b.get("rate")
        try:
            datetime.fromisoformat(b["as_of"])
            asof = b["as_of"].endswith("Z")
        except (KeyError, ValueError, TypeError):
            asof = False
        self.chk(sc, "balance -> 200 balance 100 USDT, identity rate (positive integer strings, numerator equal to denominator), as_of ISO UTC, expires_at null",
                 r.status_code == 200 and self.num(b, "balance") == 100 and b.get("currency") == "USDT" and b.get("rate_source") == "identity"
                 and rate_ok(rate) and asof and "expires_at" in b and b["expires_at"] is None, f"HTTP {r.status_code} {r.text[:260]}")
        self.three(sc, "after the balance read", user, 100, rows, sid=sid, nops=0)
        self.answer(sc, "the launch once more (cached answer, session is active now)", launch(), 201, exact=self.body(r2), replayed=True)
        self.session_row(sc, "database: still one session row, active", user, status="active", provider_session_id="PS", launch_attempt_id=L)
        self.three(sc, "after the last launch", user, 100, rows, sid=sid, nops=0)

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- GPL-03 ----------------------------------------------------------------------------------
    def gpl03(self):
        sc = "GPL-03"
        user, _wid, sid, rows = self.start(sc, "3", "50")
        for i, (label, amount, code) in enumerate((("a amount 0", "0", "invalid_amount"), ("b amount -1", "-1", "invalid_amount"),
                                                   ("c amount 50.01", "50.01", "insufficient_funds"), ("d amount abc", "abc", "invalid_amount"))):
            r = self.cmd(user, sid, "bets", f"bet-{i}", round_id=f"r{i}", provider_transaction_id=f"ptx-{i}", amount=amount)
            self.refusal(sc, f"bet {label}", r, 422, code)
            self.three(sc, f"after bet {label}", user, 50, rows, sid=sid, nops=0)

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- GPL-04 ----------------------------------------------------------------------------------
    def outcomes(self, sc, text, user, expected):
        q = self.dbrows("select outcome_type, status, original_provider_transaction_id from wallet_source_cash_outcomes where player_id=%s and tenant_id=%s and brand_id=%s", (user, self.tenant, self.brand))
        self.chk(sc, text, q is not None and sorted(q) == sorted(expected), f"outcome rows={q}")

    def gpl04(self):
        sc = "GPL-04"
        user, _wid, sid, rows = self.start(sc, "4", "100")
        r = self.cmd(user, sid, "bets", "bet-1", round_id="r1", provider_transaction_id="ptx-b1", amount="10")
        self.money(sc, "setup bet 10", r, "bet", "committed", sid, "r1", "10", "90")
        rows = [*rows, ("debit", 10, 100, 90, "bet")]
        self.three(sc, "after the setup bet", user, 90, rows, sid=sid)
        refund = lambda key, ptx, orig, rnd="r1", **kw: self.cmd(user, sid, "refunds", key, round_id=rnd, provider_transaction_id=ptx, original_provider_transaction_id=orig, **kw)
        self.refusal(sc, "refund of 4 against a bet of 10", refund("ref-a", "ptx-r1", "ptx-b1", amount="4"), 422, "refund_amount_mismatch")
        self.three(sc, "after the partial refund", user, 90, rows, sid=sid)
        self.outcomes(sc, "database: no outcome row after the refused partial refund", user, [])
        r = refund("ref-b", "ptx-r1", "ptx-b1")
        self.money(sc, "full refund without amount", r, "refund", "settled", sid, "r1", "10", "100")
        rows = [*rows, ("credit", 10, 90, 100, "refund")]
        self.three(sc, "after the full refund", user, 100, rows, sid=sid)
        self.outcomes(sc, "database: one settled refund outcome for ptx-b1", user, [("refund", "settled", "ptx-b1")])
        self.refusal(sc, "second refund with a new command id and provider transaction", refund("ref-c", "ptx-r2", "ptx-b1"), 409, "outcome_identity_conflict")
        self.three(sc, "after the second refund", user, 100, rows, sid=sid)
        self.outcomes(sc, "database: still one settled refund outcome after the second refund", user, [("refund", "settled", "ptx-b1")])
        r = refund("ref-d", "ptx-r9", "ptx-unknown", rnd="r9")
        self.answer(sc, "refund of an unknown bet", r, 200, exact={"outcome": "cancelled"})
        self.three(sc, "after the cancelled refund", user, 100, rows, sid=sid)
        self.outcomes(sc, "database: a settled refund for ptx-b1 and a cancelled one for ptx-unknown", user, [("refund", "settled", "ptx-b1"), ("refund", "cancelled", "ptx-unknown")])
        r = self.cmd(user, sid, "bets", "bet-9", round_id="r9", provider_transaction_id="ptx-unknown", amount="1")
        self.refusal(sc, "bet of 1 with the provider transaction of the cancelled refund", r, 409, "bet_cancelled")
        self.three(sc, "after the bet on the cancelled transaction", user, 100, rows, sid=sid)
        self.outcomes(sc, "database: outcome rows unchanged after the refused bet", user, [("refund", "settled", "ptx-b1"), ("refund", "cancelled", "ptx-unknown")])

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- GPL-05 ----------------------------------------------------------------------------------
    def gpl05(self):
        sc = "GPL-05"
        user, _wid, sid, rows = self.start(sc, "5", "100")
        bet = lambda key, **kw: self.cmd(user, sid, "bets", key, **kw)
        body = {"round_id": "r1", "provider_transaction_id": "ptx-1", "amount": "5"}
        r = bet("C1", **body)
        self.money(sc, "bet 5 with key C1", r, "bet", "committed", sid, "r1", "5", "95")
        first = self.body(r)
        rows = [*rows, ("debit", 5, 100, 95, "bet")]
        self.three(sc, "after the first bet", user, 95, rows, sid=sid, nops=1)
        self.answer(sc, "the identical request again", bet("C1", **body), 200, exact=first, replayed=True)
        self.three(sc, "after the replay", user, 95, rows, sid=sid, nops=1)
        self.answer(sc, "key C1 with amount 6", bet("C1", **{**body, "amount": "6"}), 409, exact={"error": "idempotency_replay_conflict"})
        self.three(sc, "after the changed body", user, 95, rows, sid=sid, nops=1)
        self.refusal(sc, "key C2 with the provider transaction ptx-1", bet("C2", **body), 409, "provider_transaction_conflict")
        self.three(sc, "after the reused provider transaction", user, 95, rows, sid=sid, nops=1)
        n = self.dbrows("select count(*) from wallet_operations where player_id=%s and tenant_id=%s and brand_id=%s and command_id=%s", (user, self.tenant, self.brand, "C1"))
        self.chk(sc, "database: exactly one wallet_operations row for command C1", n is not None and n[0][0] == 1, f"rows={n}")

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- GPL-06 ----------------------------------------------------------------------------------
    def gpl06(self):
        sc = "GPL-06"
        user, wid, sid, rows = self.start(sc, "6", "100")
        r = self.cmd(user, sid, "bets", "bet-1", round_id="r1", provider_transaction_id="ptx-b1", amount="10")
        self.money(sc, "setup bet 10", r, "bet", "committed", sid, "r1", "10", "90")
        rows = [*rows, ("debit", 10, 100, 90, "bet")]
        self.three(sc, "after the setup bet", user, 90, rows, sid=sid, nops=1)
        closed = {"status": "closed", "result": "closed", "close_reason": "player_exit", "session_id": sid, "source_wallet_id": wid, "provider_session_id": "PS", "source_currency": "USDT", "gameplay_currency": "USDT"}
        r = self.cmd(user, sid, "close", "C-close", command_id="C-close", reason="player_exit")
        self.answer(sc, "close with C-close and reason player_exit", r, 200, exact=closed)
        self.session_row(sc, "database: session closed, reason player_exit, closed_by games, command C-close, closed_at set", user, status="closed", close_reason="player_exit", closed_by="games", close_command_id="C-close", closed=True)
        self.three(sc, "after the close", user, 90, rows, nops=1)
        r = self.cmd(user, sid, "bets", "bet-2", round_id="r2", provider_transaction_id="ptx-b2", amount="5")
        self.refusal(sc, "bet on the closed session", r, 409, "session_closed")
        self.three(sc, "after the bet on the closed session", user, 90, rows, nops=1)
        r = self.c.session_balance(sid, user, PROVIDER, operations=self.opsfor("read_session_balance"))
        self.answer(sc, "balance read of the closed session", r, 409, fields={"error": "session_closed"})
        self.three(sc, "after the balance read of the closed session", user, 90, rows, nops=1)
        r = self.cmd(user, sid, "wins", "win-1", round_id="r1", provider_transaction_id="ptx-w1", amount="25")
        self.money(sc, "win 25 for the round started before the close", r, "win", "settled", sid, "r1", "25", "115")
        rows = [*rows, ("credit", 25, 90, 115, "win")]
        self.three(sc, "after the win", user, 115, rows, nops=2)
        r = self.cmd(user, sid, "close", "C-close-2", command_id="C-close-2", reason="game_switch")
        self.answer(sc, "second close with C-close-2 and reason game_switch keeps the first reason", r, 200, exact=closed)
        self.session_row(sc, "database: session still closed with reason player_exit and command C-close", user, status="closed", close_reason="player_exit", closed_by="games", close_command_id="C-close", closed=True)
        self.three(sc, "after the second close", user, 115, rows, nops=2)

        model_totals.record_rows(self.ev, user, "USDT", rows)

    def final_read(self, sc, user):
        """The last defect observation of GPL-07 (held with the counter rows after setup and each step; flush_known gives their ONE outcome)."""
        r = self.c.get_wallet(user)
        w = self.body(r) or {}
        self.known_ref = KNOWN_REF
        self.chk(sc, "final wallet read: real_balance 115, total_wagered 17.5, total_won 32.5 (win 25 + refund 7.5)",
                 r.status_code == 200 and self.num(w, "real_balance") == 115 and self.num(w, "total_wagered") == D("17.5") and self.num(w, "total_won") == D("32.5"), f"HTTP {r.status_code} wallet={w}",
                 defect=r.status_code == 200 and self.num(w, "real_balance") == 115 and self.num(w, "total_wagered") == 0 and self.num(w, "total_won") == 0)
        self.known_ref = None

    # -- GPL-07 ----------------------------------------------------------------------------------
    def gpl07(self):
        sc = "GPL-07"
        user, _wid, sid, rows = self.start(sc, "7", "100")
        self.counters(sc, "after setup", user, 0, 0, 100)  # 0 and 0 under both the defect and the card: an ordinary check, not part of the defect group
        steps = [("bets", "bet-1", {"round_id": "r1", "provider_transaction_id": "ptx-b1", "amount": "10"}, "bet", "committed", "10", "90", ("debit", 10, 100, 90, "bet"), "10", "0"),
                 ("bets", "bet-2", {"round_id": "r2", "provider_transaction_id": "ptx-b2", "amount": "7.5"}, "bet", "committed", "7.5", "82.5", ("debit", "7.5", 90, "82.5", "bet"), "17.5", "0"),
                 ("wins", "win-1", {"round_id": "r1", "provider_transaction_id": "ptx-w1", "amount": "25"}, "win", "settled", "25", "107.5", ("credit", 25, "82.5", "107.5", "win"), "17.5", "25"),
                 ("refunds", "ref-2", {"round_id": "r2", "provider_transaction_id": "ptx-r2", "original_provider_transaction_id": "ptx-b2"}, "refund", "settled", "7.5", "115", ("credit", "7.5", "107.5", 115, "refund"), "17.5", "32.5")]
        for path, key, body, kind, outcome, amount, bal, row, wag, won in steps:
            r = self.cmd(user, sid, path, key, **body)
            self.money(sc, f"{kind} {amount}", r, kind, outcome, sid, body["round_id"], amount, bal)
            rows = [*rows, row]
            self.three(sc, f"after the {kind}", user, bal, rows, sid=sid)
            # confirmed wallet defect (D-W19): KNOWN while the counters do not follow the rule, FIXED once they do (one outcome, flushed in final_read)
            self.known_ref = KNOWN_REF
            self.counters(sc, f"after the {kind}", user, wag, won, bal)
            self.known_ref = None
        self.final_read(sc, user)
        by = {}
        for x in self.rawrows(user):
            by[x["reference"]] = by.get(x["reference"], D(0)) + ledger.dec(x["amount"])
        self.chk(sc, "ledger rows summed by reference equal the counters: bet 17.5, win + refund 32.5",
                 by.get("bet") == D("17.5") and by.get("win", D(0)) + by.get("refund", D(0)) == D("32.5"), f"sums={ {k: str(v) for k, v in by.items()} }")
        self.flush_known(sc)  # after every other check of the scenario, so KNOWN needs balances, ledger and sums right too

        model_totals.record_rows(self.ev, user, "USDT", rows)

    def run(self):
        if self.conn is None:
            self.chk("GPL-01", "database session is read-only", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        else:
            ro = self.conn.execute("show default_transaction_read_only").fetchone()[0]
            self.chk("GPL-01", "database session is read-only", ro == "on", f"default_transaction_read_only={ro}")
        for step in (self.gpl01, self.gpl03, self.gpl04, self.gpl05, self.gpl06, self.gpl07):
            step()


def selftest() -> None:
    """Regression probes for GPL-07 (JS-01), no lab: the REAL counters/final_read/flush_known run against a fake wallet whose API read and
    database row are set per observation. Exact defect -> KNOWN; exact card -> FIXED; any mix, a non-200 read, a failed balance/ledger check -> FAIL."""
    import itertools
    import tempfile
    from types import SimpleNamespace

    steps = [(0, 0), (10, 0), (D("17.5"), 0), (D("17.5"), 25), (D("17.5"), D("32.5"))]
    balances = ["100", "90", "82.5", "107.5", "115", "115"]  # after setup, after each step, the final read

    class Resp:
        def __init__(self, status, body):
            self.status_code, self.headers, self.text = status, {}, json.dumps(body)

    class Wallet:
        cfg = SimpleNamespace(tenant_id="t", brand_id="b")

        def __init__(self, api, dbs, read=200, wrong_balance=None):
            self.api, self.dbs, self.read, self.i, self.k, self.wrong = api, dbs, read, 0, 0, wrong_balance

        def get_wallet(self, user, cur="USDT"):
            mode, (wag, won), bal = self.api[self.i], steps[min(self.i, 4)], balances[self.i]
            bal = "999" if self.wrong == self.i else bal  # a wrong balance confined to one counter read
            self.i += 1
            if self.read != 200:
                return Resp(self.read, {"error": "boom"})
            wag, won = (0, 0) if mode == "defect" else (wag, won)
            return Resp(200, {"real_balance": bal, "total_wagered": str(wag), "total_won": str(won)})

        def execute(self, sql, params=()):
            wag, won = (0, 0) if self.dbs[self.k] == "defect" else steps[self.k]
            self.k += 1
            return SimpleNamespace(fetchall=lambda: [(int(D(wag) * SCALE), int(D(won) * SCALE))])

    def run(api, dbs, read=200, other_fail=False, wrong_balance=None):
        with tempfile.TemporaryDirectory() as d:
            ev = Evidence("GPL", "01-sessions", "GPL-07", evidence_dir=Path(d) / "e", results_dir=Path(d) / "r", run_id="selftest", wallet_commit="x", quiet=True)
            w = Wallet(api, dbs, read, wrong_balance)
            j = Journey(ev, w, w)
            if other_fail:
                ev.scenario_id = "GPL-07"
                ev.check("balances and ledger", False, "wrong")
            for n, (wag, won) in enumerate(steps):
                j.known_ref = KNOWN_REF if n else None  # step 0 is the ordinary "after setup" check
                j.counters("GPL-07", f"step {n}", "u", wag, won, balances[n])
                j.known_ref = None
            j.final_read("GPL-07", "u")
            j.flush_known("GPL-07")
            return [r["status"] for r in ev.rows if r["status"] not in ("NOTE", "PASS") and "balances and ledger" not in r["check_name"]]

    # one wallet read and one database row per observation: 5 counter observations, the final read is API only (database index 5 is never read)
    for api in itertools.product(("defect", "fixed"), repeat=2):
        for dbs in itertools.product(("defect", "fixed"), repeat=2):
            a, b = [api[0]] * 3 + [api[1]] * 3, [dbs[0]] * 3 + [dbs[1]] * 2  # step 0 reads (0, 0): the same in both modes
            want = "KNOWN" if set(a + b) == {"defect"} else "FIXED" if set(a + b) == {"fixed"} else "FAIL"
            got = run(a, b)
            assert set(got) == {want} and len(got) == 9, (a, b, want, got)
    one = run(["defect"] * 6, ["defect"] * 5)
    assert set(one) == {"KNOWN"}, one
    mixed = run(["defect"] * 5 + ["fixed"], ["defect"] * 5)  # only the final read differs
    assert set(mixed) == {"FAIL"}, mixed
    for i in range(5):  # CR-4: a wrong balance in one counter read, under defect counters and under compliant counters
        for mode, db_mode in (("defect", "defect"), ("fixed", "fixed")):
            assert set(run([mode] * 6, [db_mode] * 5, wrong_balance=i)) == {"FAIL"}, (i, mode)
    assert set(run(["defect"] * 6, ["defect"] * 5, read=500)) == {"FAIL"}, "non-200 read"
    assert set(run(["fixed"] * 6, ["fixed"] * 5, read=500)) == {"FAIL"}, "non-200 read"
    assert set(run(["defect"] * 6, ["defect"] * 5, other_fail=True)) == {"FAIL"}, "balances or ledger wrong must not be KNOWN"
    assert set(run(["fixed"] * 6, ["fixed"] * 5, other_fail=True)) == {"FAIL"}, "balances or ledger wrong must not be FIXED either"
    print("selftest ok: GPL-07 one outcome (defect -> KNOWN, card -> FIXED, every API/database mix -> FAIL, non-200 read -> FAIL, other failed check -> FAIL)")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    ev = Evidence.from_argv("GPL", "01-sessions", "GPL-01", evidence_dir=evidence_dir(),
                            run_id=os.environ.get("E2E_RUN_ID"), results_dir=os.environ.get("E2E_RESULTS_DIR"))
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
