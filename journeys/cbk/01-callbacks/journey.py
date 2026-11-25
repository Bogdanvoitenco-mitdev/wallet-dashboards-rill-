#!/usr/bin/env python3
"""CBK journey: CBK-01..CBK-06 signed provider callbacks (bet, win, rollback).

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04). Run alone:
`uv run python journeys/cbk/01-callbacks/journey.py [--force-fail <check_no>]`.
The lab declares exactly one provider scope (stack/compose.lab.yml, WALLET_PROVIDER_INGRESS_JSON); the journey registers
that provider's credential through the admin API (matrix-api). The provider private key is generated once under the
git-ignored stack/keys/ (mode 0600) and never printed or written anywhere else. Needs E2E_DATABASE_URL (docs/LAB.md).
Test data: users `e2e_cbk_<run>_*`. A wallet answer that differs from an approved card is a FAIL (D-W19).
"""

import json
import os
import re
import socket
import sys
import time
import urllib.parse
import uuid
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from harness import auth, db, ledger, model_totals, settings
from harness.client import Client, dumps_body
from harness.evidence import Evidence

D = Decimal
SCALE = 10**18
P, U = "e2e-cbk-provider", "e2e-cbk-undeclared"  # P is the one provider of the lab ingress profile, U is not in it
KEY_PATH = ROOT / "stack" / "keys" / f"provider-{P}.pem"
WHITELIST = ["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]  # the wallet sees the docker gateway


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return Path(root) / HERE.parent.name / HERE.name / "evidence" if root else HERE / "evidence"


def provider_key() -> tuple[bytes, str]:
    """(private PEM, public PEM): generated once, 0600, under the git-ignored stack/keys/."""
    if not KEY_PATH.exists():
        KEY_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        fd = os.open(KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(pem)
    private = KEY_PATH.read_bytes()
    public = serialization.load_pem_private_key(private, password=None).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return private, public


class Journey:
    last_conn = None  # diagnostics (S4/T3): client address of the previous request's connection
    last_hdr = None  # and that response's Connection header

    def __init__(self, ev: Evidence, c: Client, conn):
        self.ev, self.c, self.conn = ev, c, conn
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.rid = uuid.uuid4().hex[:8]
        self.sc, self.n = None, 0
        self.priv, self.pub = provider_key()
        self.last_hdr = None  # the previous response's Connection header (a server that answers `close` ends the connection)
        self.last_conn = None  # client address (ip, port) of the connection that carried the previous request

    # -- helpers ---------------------------------------------------------------------------------
    @staticmethod
    def conn_of(r):
        """The client address (ip, port) of the connection a response came on: the same value twice means the connection was reused."""
        try:
            return r.extensions["network_stream"].get_extra_info("client_addr")
        except (KeyError, AttributeError):  # diagnostics only: never fail a check because of them
            return None

    def u(self, tag):
        return f"e2e_cbk_{self.rid}_{tag}"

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

    @staticmethod
    def num(b, k):
        try:
            return ledger.dec(b[k])
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return None

    def dbrows(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall() if self.conn is not None else None

    def answer(self, sc, text, r, status, exact=None, replayed=False):
        """Exact status and replay indicator; `exact` is the whole body."""
        b = self.body(r)
        ok = r.status_code == status and r.headers.get("x-idempotent-replayed") == ("true" if replayed else None)
        ok = ok and (exact is None or b == exact)
        return self.chk(sc, f"{text} -> {status}" + (" replayed" if replayed else ""), ok,
                        f"HTTP {r.status_code} replayed={r.headers.get('x-idempotent-replayed')} body={r.text[:260]}")

    def ok_answer(self, sc, text, r, balance, replayed=False, original=None):
        """A 200 {"status":"ok","balance":..,"currency":"USDT"}; a replay must be the complete original body."""
        b = self.body(r) or {}
        ok = (r.status_code == 200 and r.headers.get("x-idempotent-replayed") == ("true" if replayed else None)
              and set(b) == {"status", "balance", "currency"} and b.get("status") == "ok" and b.get("currency") == "USDT"
              and self.num(b, "balance") == D(balance) and (original is None or b == original))
        return self.chk(sc, f"{text} -> 200 balance {balance}" + (" replayed, identical to the original body" if replayed else ""), ok,
                        f"HTTP {r.status_code} replayed={r.headers.get('x-idempotent-replayed')} body={r.text[:200]}")

    def cb(self, action, user, key, round_id, amount=None, game="G", **kw):
        body = {"player_id": user, "currency": "USDT", "round_id": round_id, "transaction_id": key}
        if action != "rollback":
            body["game_id"] = game
        if amount is not None:
            body["amount"] = amount
        return body, self.c.provider_callback(action, body, provider_id=P, private_pem=self.priv, idem=key, **kw)

    def events(self, user):
        return self.dbrows("select e.id::text, e.type, e.amount, e.balance_before, e.balance_after, e.reference, e.status, e.idempotency_key, e.metadata "
                           "from transaction_events e join wallets w on w.id = e.wallet_id where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s "
                           "and w.currency='USDT' order by e.inserted_at, e.id", (user, self.tenant, self.brand))

    def journals(self, user):
        """One row per journal of the wallet: type, source event (type, reference, amount), debit and credit posting sums."""
        return self.dbrows(
            "select j.journal_type, e.type, e.reference, e.amount, "
            "coalesce(sum(p.amount) filter (where p.side='debit'), 0), coalesce(sum(p.amount) filter (where p.side='credit'), 0), count(p.id), e.idempotency_key "
            "from ledger_journals j join wallets w on w.id = j.wallet_id left join transaction_events e on e.id = j.source_event_id "
            "left join ledger_postings p on p.journal_id = j.id where w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT' "
            "group by j.id, j.journal_type, e.type, e.reference, e.amount, e.idempotency_key order by j.inserted_at, j.id", (user, self.tenant, self.brand))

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

    def three(self, sc, text, user, bal, rows):
        """API wallet balance, transaction list, database (x 10^18) after a step or a refusal.
        rows: expected ledger rows oldest first (type, amount, before, after, reference)."""
        bal = D(bal)
        r = self.c.get_wallet(user, "USDT")
        w = self.body(r) if r.status_code == 200 else None
        obs = f"HTTP {r.status_code} real={self.num(w, 'real_balance') if w else None}"
        here = self.conn_of(r)
        if r.status_code != 200:  # diagnostics (S4/T3): the body (no secrets in a wallet read) and whether the previous request's connection was reused
            hdr = {k: r.headers.get(k) for k in ("connection", "content-length", "content-type", "server", "keep-alive")}
            obs += (f" body={r.text[:300]!r} conn={here} previous_request_conn={self.last_conn} previous_response_connection_header={self.last_hdr!r} "
                    f"reused={here is not None and here == self.last_conn} http={getattr(r, 'http_version', None)} headers={hdr} extensions={sorted(getattr(r, 'extensions', {}))}")
        self.last_conn, self.last_hdr = here, r.headers.get("connection")
        self.chk(sc, f"{text}: API wallet balance {bal}", w is not None and self.num(w, "real_balance") == bal, obs)
        exp = [(t, D(a), D(x), D(y), ref) for t, a, x, y, ref in rows]
        raw = self.rawrows(user)
        got = [(x["type"], ledger.dec(x["amount"]), ledger.dec(x["balance_before"]), ledger.dec(x["balance_after"]), x["reference"]) for x in raw]
        self.chk(sc, f"{text}: ledger holds exactly {len(exp)} row(s) as expected", got == exp and all(x["status"] == "completed" and x["currency"] == "USDT" for x in raw),
                 str([(t, str(a), str(x), str(y), ref) for t, a, x, y, ref in got]))
        if self.conn is None:
            return self.chk(sc, f"{text}: database row x 10^18", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
        wrow = self.dbrows("select real_balance, locked_balance from wallets where user_id=%s and tenant_id=%s and brand_id=%s and currency='USDT'", (user, self.tenant, self.brand))
        ev = self.events(user)
        dgot = [(str(t), db.from_storage(a), db.from_storage(x), db.from_storage(y), ref) for _i, t, a, x, y, ref, _s, _k, _m in ev]
        ok = len(wrow) == 1 and wrow[0][0] == int(bal * SCALE) and wrow[0][1] == 0 and dgot == exp and all(e[6] == "completed" for e in ev)
        return self.chk(sc, f"{text}: database real_balance {bal} x 10^18, {len(exp)} event row(s)", ok, f"wallet={[(str(a), str(b)) for a, b in wrow]} events={len(dgot)}")

    def start(self, sc, tag):
        """Wallet (201), one credit of 100 (200), both asserted and verified."""
        user = self.u(tag)
        r = self.c.create_wallet(user)
        wb = self.body(r) or {}
        self.chk(sc, f"setup create wallet {user} answers 201 with user, USDT and balance 0", r.status_code == 201 and wb.get("user_id") == user and wb.get("currency") == "USDT" and self.num(wb, "real_balance") == 0, f"HTTP {r.status_code}")
        self.three(sc, "after the wallet creation", user, 0, [])
        r = self.c.credit(user, "100", idem=f"e2e-cbk-{self.rid}-{tag}-fund")
        self.chk(sc, "setup credit 100 answers 200 with balance 100", r.status_code == 200 and self.num(self.body(r) or {}, "balance") == 100, f"HTTP {r.status_code}")
        rows = [("credit", "100", "0", "100", "deposit")]
        self.three(sc, "after the setup credit 100", user, 100, rows)
        return user, rows

    # -- setup: the provider credential through the admin API -------------------------------------------
    def provider_setup(self, sc):
        r = self.c.deactivate_provider(P)
        b = self.body(r) or {}
        self.chk(sc, "setup: deactivate the lab provider credential (200 inactive, or 404 CREDENTIAL_NOT_FOUND when none exists)",
                 (r.status_code == 200 and (b.get("data") or {}).get("status") == "inactive") or (r.status_code == 404 and b == {"status": "error", "code": "CREDENTIAL_NOT_FOUND"}),
                 f"HTTP {r.status_code} {r.text[:200]}")
        r = self.c.register_provider(P, self.pub, WHITELIST)
        d = (self.body(r) or {}).get("data") or {}
        self.chk(sc, "setup: register the provider credential -> 201 active, rsa_sha256, tenant, provider, whitelist as sent",
                 r.status_code == 201 and d.get("status") == "active" and d.get("signature_algorithm") == "rsa_sha256" and d.get("provider_id") == P
                 and d.get("tenant_id") == self.tenant and d.get("ip_whitelist") == WHITELIST and d.get("rotation_expires_at") is None, f"HTTP {r.status_code} {r.text[:300]}")
        r = self.c.provider_credentials()
        mine = [x for x in ((self.body(r) or {}).get("data") or []) if x.get("provider_id") == P]
        self.chk(sc, "setup: the credential list shows exactly one active credential of the provider", r.status_code == 200 and len(mine) == 1 and mine[0].get("status") == "active", f"HTTP {r.status_code} {r.text[:300]}")

    # -- CBK-01 ----------------------------------------------------------------------------------
    def cbk01(self):
        sc = "CBK-01"
        self.provider_setup(sc)
        user, rows = self.start(sc, "1")
        _b, r = self.cb("bet", user, "b1", "R1", "10")
        self.ok_answer(sc, "(a) bet R1 b1 10", r, 90)
        rows = rows + [("debit", "10", "100", "90", "bet")]
        self.three(sc, "after (a)", user, 90, rows)
        _b, r = self.cb("win", user, "w1", "R1", "15")
        self.ok_answer(sc, "(b) win R1 w1 15", r, 105)
        rows = rows + [("credit", "15", "90", "105", "win")]
        self.three(sc, "after (b)", user, 105, rows)
        _b, r = self.cb("bet", user, "b2", "R2", "7")
        self.ok_answer(sc, "(c) bet R2 b2 7", r, 98)
        rows = rows + [("debit", "7", "105", "98", "bet")]
        self.three(sc, "after (c)", user, 98, rows)
        _b, r = self.cb("rollback", user, "rb2", "R2")
        self.ok_answer(sc, "(d) rollback R2 rb2 (no amount)", r, 105)
        rows = rows + [("reverse", "7", "98", "105", "rollback")]
        self.three(sc, "after (d)", user, 105, rows)
        ev = self.events(user)
        b2 = ev[3] if len(ev) == 5 else None  # deposit, b1, w1, b2, rb2
        rev = ev[-1] if ev else None
        self.chk(sc, "database: the reverse row's metadata original_event_id is the id of the b2 debit row", bool(b2 and rev and rev[1] == "reverse" and (rev[8] or {}).get("original_event_id") == b2[0]),
                 f"b2={b2[0] if b2 else None} reverse_metadata={rev[8] if rev else None}")

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- CBK-02 ----------------------------------------------------------------------------------
    def cbk02(self):
        sc = "CBK-02"
        user, rows = self.start(sc, "2")
        _b, r = self.cb("bet", user, "b1", "R1", "10")
        self.ok_answer(sc, "(a) bet R1 b1 10", r, 90)
        first_bet = self.body(r)
        rows = rows + [("debit", "10", "100", "90", "bet")]
        self.three(sc, "after (a)", user, 90, rows)
        _b, r = self.cb("bet", user, "b1", "R1", "10")
        self.ok_answer(sc, "(b) the same bytes again", r, 90, replayed=True, original=first_bet)
        self.three(sc, "after (b)", user, 90, rows)
        _b, r = self.cb("win", user, "w1", "R1", "15")
        self.ok_answer(sc, "(c) win R1 w1 15", r, 105)
        first_win = self.body(r)
        rows = rows + [("credit", "15", "90", "105", "win")]
        self.three(sc, "after (c)", user, 105, rows)
        _b, r = self.cb("win", user, "w1", "R1", "15")
        self.ok_answer(sc, "(d) the same bytes again", r, 105, replayed=True, original=first_win)
        self.three(sc, "after (d)", user, 105, rows)
        ev = self.events(user)
        keys_ = [e[7] for e in ev[1:]]
        self.chk(sc, "database: exactly one event row for each of the keys b1 and w1", len(keys_) == 2 and sum("b1" in k for k in keys_) == 1 and sum("w1" in k for k in keys_) == 1, f"event keys={[e[7] for e in ev]}")
        j = self.journals(user)
        got = [(x[0], x[1], x[2], x[3], x[4], x[5]) for x in j]
        self.chk(sc, "database: journals are the setup deposit, one gameplay_debit (b1) and one win journal (w1), each balanced and equal to its event amount, none for a replay",
                 len(j) == 3 and [x[1:3] for x in j] == [("credit", "deposit"), ("debit", "bet"), ("credit", "win")] and j[1][0] == "gameplay_debit" and "win" in j[2][0]
                 and all(x[4] == x[5] == x[3] and x[6] >= 2 for x in j), f"journals={got}")

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- CBK-03 ----------------------------------------------------------------------------------
    def cbk03(self):
        sc = "CBK-03"
        user, rows = self.start(sc, "3")
        _b, r = self.cb("bet", user, "b1", "R1", "10")
        self.ok_answer(sc, "(a) bet R1 b1 10", r, 90)
        rows = rows + [("debit", "10", "100", "90", "bet")]
        self.three(sc, "after (a)", user, 90, rows)
        _b, r = self.cb("bet", user, "b1", "R1", "12")
        self.answer(sc, "(b) b1 again with amount 12", r, 200, exact={"status": "error", "code": "idempotency_replay_conflict"})
        self.three(sc, "after (b)", user, 90, rows)
        _b, r = self.cb("bet", user, "b1", "R9", "10")
        self.answer(sc, "(c) b1 again with round R9, amount 10", r, 200, exact={"status": "error", "code": "idempotency_replay_conflict"})
        self.three(sc, "after (c)", user, 90, rows)
        self.chk(sc, "database: exactly one event row for the key b1, a debit of 10", len([e for e in self.events(user)[1:] if "b1" in e[7]]) == 1, f"keys={[e[7] for e in self.events(user)]}")

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- CBK-04 ----------------------------------------------------------------------------------
    def sec(self):
        return {r[0]: r[1:] for r in self.dbrows("select id::text, event_type, provider_id, details::text from security_events where details->>'path' = '/api/wallet/bet'")}

    def cbk04(self):
        sc = "CBK-04"
        user, rows = self.start(sc, "4")
        raw = dumps_body({"player_id": user, "currency": "USDT", "round_id": "R1", "game_id": "G", "transaction_id": "u1", "amount": "10"})
        other = dumps_body({"player_id": user, "currency": "USDT", "round_id": "R1", "game_id": "G", "transaction_id": "u1", "amount": "11"})
        sig, wrong = auth.sign_callback(raw, self.priv), auth.sign_callback(other, self.priv)
        base = {"x-tenant-id": self.tenant, "x-provider-id": P}
        steps = [
            ("(a) provider U, no signature", {**base, "x-provider-id": U}, 403, {"error": "provider_ingress_scope_unknown"}, None, [], None),
            ("(b) no x-tenant-id header", {"x-provider-id": P, "x-provider-signature": sig}, 400, {"status": "error", "code": "MISSING_TENANT_ID"}, "provider_rejected", ["missing_tenant_id"], sig),
            ("(c) no x-provider-signature", base, 401, {"status": "error", "code": "MISSING_SIGNATURE"}, "signature_rejected", ["missing_signature"], None),
            ("(d) a signature made over other bytes", {**base, "x-provider-signature": wrong}, 401, {"status": "error", "code": "INVALID_SIGNATURE"}, "signature_rejected", ["invalid_signature"], wrong),
            ("(e) x-provider-signature not-base64!", {**base, "x-provider-signature": "not-base64!"}, 401, {"status": "error", "code": "INVALID_SIGNATURE_ENCODING"}, "signature_rejected", ["invalid_signature_encoding"], "not-base64!"),
            ("(f) two x-provider-signature headers", [*base.items(), ("x-provider-signature", sig), ("x-provider-signature", wrong)], 400, {"status": "error", "code": "DUPLICATE_SIGNATURE_HEADER"}, "signature_rejected", ["duplicate_signature_header"], wrong),
        ]
        for text, headers, status, exact, etype, reasons, secret in steps:
            before = self.sec()
            if isinstance(headers, dict):
                headers = dict(headers)
                headers["content-type"] = "application/json"
                headers["idempotency-key"] = "u1"
            else:
                headers = [*headers, ("content-type", "application/json"), ("idempotency-key", "u1")]
            # S4/T3 (ANSWER-2): a refused callback is answered before its body is read, and the wallet keeps the connection open (CBK-06): it goes
            # through its own throwaway connection, so the wallet reads that follow never share one with an unread refused body
            with httpx.Client(base_url=self.c.cfg.base_url, timeout=self.c.cfg.timeout_s) as refused:
                r = refused.post("/api/wallet/bet", content=raw, headers=headers)
                self.last_conn, self.last_hdr = self.conn_of(r), r.headers.get("connection")
            self.answer(sc, text, r, status, exact=exact)
            self.three(sc, f"after {text[:3]}", user, 100, rows)
            new = [v for k, v in self.sec().items() if k not in before]
            got = sorted((v[0], json.loads(v[2]).get("reason")) for v in new)
            want = sorted((etype, x) for x in reasons)
            # the observation carries allowlisted fields only (type, provider, a lower-case reason); raw details are inspected, never echoed
            safe = [(v[0], v[1], r_ if re.fullmatch(r"[a-z_]{1,40}", r_ or "") else "?") for v, r_ in ((v, json.loads(v[2]).get("reason")) for v in new)]
            self.chk(sc, f"{text[:3]} security_events: {'none' if not want else want}", got == want, f"new events={safe}")
            leaks = sum(1 for v in new if (secret and secret in v[2]) or "BEGIN" in v[2] or sig in v[2] or wrong in v[2])
            self.chk(sc, f"{text[:3]} no signature or key in the new event rows", leaks == 0, f"{len(new)} new row(s) inspected, {leaks} containing a signature or key")

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- CBK-05 ----------------------------------------------------------------------------------
    def cbk05_outcome(self, sc, user, bet, rollback, j):
        """The ONE outcome of the confirmed defect (D-W19, ANSWER-4, JS-01), from every observation: bet and rollback answers `(status, balance)`,
        the wallet read, the reverse event row and the journals `j`. KNOWN only for the exact signature (HTTP 200 everywhere, balances 90 then 100,
        reverse row present, NO reverse journal); FIXED only when the reverse journal is balanced (10 = 10) with those same answers; else FAIL.
        Both also need EVERY other check of CBK-05 to have passed (every wallet read, ledger and database row, the debit journal): one FAIL row forces FAIL."""
        rj = [x for x in j if x[1] == "reverse" and x[2] == "rollback"]
        wr = self.c.get_wallet(user, "USDT")
        wallet_status, w = wr.status_code, self.body(wr) or {}
        reverse_row = any(e[1] == "reverse" and e[5] == "rollback" for e in self.events(user))
        answers = bet == (200, 90) and rollback == (200, 100) and wallet_status == 200 and self.num(w, "real_balance") == 100
        fixed = answers and len(rj) == 1 and rj[0][4] == rj[0][5] == rj[0][3] == D(10) * SCALE and rj[0][6] >= 2
        defect = answers and reverse_row and rj == []
        self.n += 1
        obs = (f"bet HTTP {bet[0]} balance {bet[1]}; rollback HTTP {rollback[0]} balance {rollback[1]}; wallet read HTTP {wallet_status} real_balance {self.num(w, 'real_balance')}; "
               f"reverse journals={[tuple(map(str, x)) for x in rj]} all journals={[tuple(map(str, x)) for x in j]}")
        return self.ev.known_group(
            [(f"{sc} {self.n} database: exactly one journal for the reverse row, balanced (10 = 10)", fixed, defect, obs)],
            "confirmed by Bogdan Voitenco, 2026-11-24, control/s2/ANSWER-4.md", self.ev.scenario_clean(sc))

    def cbk05(self):
        sc = "CBK-05"
        user, rows = self.start(sc, "5")
        _b, r = self.cb("bet", user, "b1", "R1", "10")
        self.ok_answer(sc, "(a) bet R1 b1 10", r, 90)
        bet_status, bet_balance = r.status_code, self.num(self.body(r) or {}, "balance")
        rows = rows + [("debit", "10", "100", "90", "bet")]
        self.three(sc, "after (a)", user, 90, rows)
        _b, r = self.cb("rollback", user, "rb1", "R1")
        self.ok_answer(sc, "(b) rollback R1 rb1", r, 100)
        rollback_status, rollback_balance = r.status_code, self.num(self.body(r) or {}, "balance")
        rows = rows + [("reverse", "10", "90", "100", "rollback")]
        self.three(sc, "after (b)", user, 100, rows)
        j = self.journals(user)
        dj = [x for x in j if x[1] == "debit" and x[2] == "bet"]
        self.chk(sc, "database: exactly one gameplay_debit journal for the debit row, balanced (10 = 10)", len(dj) == 1 and dj[0][0] == "gameplay_debit" and dj[0][4] == dj[0][5] == dj[0][3] == D(10) * SCALE and dj[0][6] >= 2, f"debit journals={[tuple(map(str, x)) for x in dj]}")
        self.cbk05_outcome(sc, user, (bet_status, bet_balance), (rollback_status, rollback_balance), j)

        model_totals.record_rows(self.ev, user, "USDT", rows)

    # -- CBK-06 ----------------------------------------------------------------------------------
    @staticmethod
    def read_response(sock):
        """One complete HTTP/1.x response from a socket, strictly framed. Returns
        ('response', status, body bytes, headers) only for a complete response: a declared Content-Length fully read, or no Content-Length and the
        connection closed (or a 1xx/204/304) with no body; ('closed',) clean EOF before any byte; ('partial', bytes) the connection ended mid-response;
        ('invalid', why) a bad status line, Transfer-Encoding, a repeated or non-numeric Content-Length, bytes after the declared body, or a body without
        Content-Length (never taken as empty); ('timeout',); ('reset',) a socket error."""
        buf = b""
        try:
            while b"\r\n\r\n" not in buf:
                d = sock.recv(65536)
                if not d:
                    return ("closed",) if not buf else ("partial", buf[:80])
                buf += d
            head, _, rest = buf.partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            m = re.fullmatch(r"HTTP/1\.[01] (\d{3})(?: .*)?", lines[0])
            if not m:
                return ("invalid", "status line")
            status, headers = int(m.group(1)), {}
            for k, _, v in (x.partition(":") for x in lines[1:]):
                k = k.strip().lower()
                if k in ("content-length", "transfer-encoding") and k in headers:
                    return ("invalid", f"repeated {k}")
                headers[k] = v.strip()
            if "transfer-encoding" in headers:
                return ("invalid", "transfer-encoding is not supported")
            if "content-length" in headers:
                if not headers["content-length"].isdigit():
                    return ("invalid", "content-length")
                n = int(headers["content-length"])
                while len(rest) < n:
                    d = sock.recv(65536)
                    if not d:
                        return ("partial", buf[:80])
                    rest += d
                return ("response", status, rest, headers) if len(rest) == n else ("invalid", "bytes after the declared body")
            if status in (204, 304) or 100 <= status < 200:
                return ("response", status, b"", headers) if not rest else ("invalid", "a body on a bodiless status")
            while True:  # no Content-Length: the body ends when the server closes the connection
                d = sock.recv(65536)
                if not d:
                    break
                rest += d
            return ("invalid", "a body without content-length") if rest else ("response", status, b"", headers)
        except TimeoutError:
            return ("timeout",)
        except OSError:
            return ("reset",)

    @classmethod
    def refusal_flow(cls, sock, post, raw, get, pause_ms=50):
        """The CBK-06 exchange on one connection: headers, pause, body (two writes), the refusal, a valid GET, its answer. Write failures never abort:
        they are returned as notes, the refusal already sent is still read, and only a proven clean EOF counts as a clean close (a reset stays a reset)."""
        notes = []
        try:
            sock.sendall(post)
        except OSError as e:
            return ("reset",), ("reset",), [f"header write failed: {type(e).__name__}"]
        time.sleep(pause_ms / 1000)
        try:
            sock.sendall(raw)
        except OSError as e:
            notes.append(f"body write failed: {type(e).__name__}")
        first = cls.read_response(sock)
        try:
            sock.sendall(get)
        except OSError as e:
            notes.append(f"GET write failed: {type(e).__name__}")
        return first, cls.read_response(sock), notes

    @staticmethod
    def classify_next(second, want_balance):
        """(fixed, defect) for the next valid read on the connection of a refused callback. fixed: it answers 200 with the right balance, or the
        connection was closed cleanly (EOF, no 400). defect: exactly the confirmed signature, a 400 with an empty body. Anything else is neither (FAIL)."""
        if second[0] == "closed":
            return True, False
        if second[0] == "response" and second[1] == 200:
            try:
                return ledger.dec(json.loads(second[2])["real_balance"]) == D(want_balance), False
            except (ValueError, KeyError, TypeError, ArithmeticError):
                return False, False
        return False, second[0] == "response" and second[1] == 400 and second[2] == b""

    def cbk06(self):
        sc = "CBK-06"
        user, rows = self.start(sc, "6")
        raw = dumps_body({"player_id": user, "currency": "USDT", "round_id": "R1", "game_id": "G", "transaction_id": "u1", "amount": "10"})
        u = urllib.parse.urlparse(self.c.cfg.base_url)
        host = f"{u.hostname}:{u.port}"
        token = auth.service_token("matrix-api", self.tenant, self.brand)
        post = (f"POST /api/wallet/bet HTTP/1.1\r\nHost: {host}\r\nAccept: */*\r\nConnection: keep-alive\r\nx-tenant-id: {self.tenant}\r\nx-provider-id: {P}\r\n"
                f"x-provider-signature: not-base64!\r\ncontent-type: application/json\r\nidempotency-key: u1\r\nContent-Length: {len(raw)}\r\n\r\n").encode()
        get = (f"GET /api/v1/wallets/{user}?currency=USDT HTTP/1.1\r\nHost: {host}\r\nAccept: */*\r\nConnection: keep-alive\r\n"
               f"authorization: Bearer {token}\r\n\r\n").encode()
        before = self.sec()
        # ONE keep-alive connection, no HTTP client: the headers and the body are two separate writes (as httpx/h11 does), a pause between them
        with socket.create_connection((u.hostname, u.port), timeout=10) as s:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(10)
            first, second, notes = self.refusal_flow(s, post, raw, get)
        fb = first[2].decode("utf-8", "replace") if first[0] == "response" else ""
        self.chk(sc, "(a) x-provider-signature not-base64! on a keep-alive connection -> 401 INVALID_SIGNATURE_ENCODING",
                 first[0] == "response" and first[1] == 401 and self.body_of(first[2]) == {"status": "error", "code": "INVALID_SIGNATURE_ENCODING"},
                 f"{first[0]} HTTP {first[1] if first[0] == 'response' else '-'} body={fb[:200]}")
        self.three(sc, "after the refusal", user, 100, rows)
        new = [v for k, v in self.sec().items() if k not in before]
        got = sorted((v[0], json.loads(v[2]).get("reason")) for v in new)
        self.chk(sc, "(a) security_events: [('signature_rejected', 'invalid_signature_encoding')]", got == [("signature_rejected", "invalid_signature_encoding")], f"new events={[(v[0], v[1]) for v in new]}")
        self.chk(sc, "(a) no signature or key in the new event rows", sum(1 for v in new if "BEGIN" in v[2] or "not-base64!" in v[2]) == 0, f"{len(new)} new row(s) inspected")
        model_totals.record_rows(self.ev, user, "USDT", rows)
        fixed, defect = self.classify_next(second, 100)
        obs = (f"next valid read on the same connection: {second[0]}" + (f" HTTP {second[1]} body={second[2][:120]!r}" if second[0] == "response" else f" {second[1:]}" if len(second) > 1 else "")
               + f"; refusal answer connection header={first[3].get('connection') if first[0] == 'response' else None!r}" + (f"; notes={notes}" if notes else ""))
        self.n += 1
        return self.ev.known_group(
            [(f"{sc} {self.n} the next valid read on the same connection answers 200 with balance 100, or the connection was closed cleanly (never a 400)", fixed, defect, obs)],
            "confirmed by Bogdan Voitenco, 2026-11-25, control/s4/ANSWER-2.md (wallet log: Bandit.HTTPError Request line HTTP error after Sent 401, Bandit 1.14.1)",
            self.ev.scenario_clean(sc))

    @staticmethod
    def body_of(raw):
        try:
            return ledger.loads(raw.decode())
        except (ValueError, UnicodeDecodeError):
            return None

    def run(self):
        ro = self.conn.execute("show default_transaction_read_only").fetchone()[0] if self.conn is not None else None
        self.chk("CBK-01", "database session is read-only", ro == "on", f"default_transaction_read_only={ro}")
        for f in (self.cbk01, self.cbk02, self.cbk03, self.cbk04, self.cbk05, self.cbk06):
            f()


def selftest() -> None:
    """Regression probes for CBK-05 (JS-01), no lab: the REAL cbk05() runs, with the real three(), ok_answer(), journals() and cbk05_outcome(),
    against a fake wallet (no key, no lab, no database). Exact defect -> KNOWN; exact card -> FIXED; every fault in any observation -> FAIL."""
    import tempfile
    from types import SimpleNamespace

    ten, S = D(10) * SCALE, SCALE

    class Resp:
        def __init__(self, status, body):
            self.status_code, self.headers, self.text = status, {}, json.dumps(body)

    class Wallet:
        """stage 0 = wallet created, 1 = credited 100, 2 = bet 10 (90), 3 = rolled back (100). Faults: read_fail = {nth wallet read: status}."""
        cfg = SimpleNamespace(tenant_id="t", brand_id="b")

        def __init__(self, journal, read_fail=None, bet_balance="90", rollback_balance="100", ledger_amount="10", db_balance=None):
            self.journal, self.read_fail, self.bal, self.led, self.dbbal = journal, read_fail or {}, (bet_balance, rollback_balance), ledger_amount, db_balance
            self.stage, self.reads = 0, 0

        rows = (("credit", "100", "0", "100", "deposit"), ("debit", "10", "100", "90", "bet"), ("reverse", "10", "90", "100", "rollback"))

        def balance(self):
            return [D(0), D(100), D(90), D(100)][self.stage]

        def create_wallet(self, user):
            return Resp(201, {"user_id": user, "currency": "USDT", "real_balance": "0"})

        def credit(self, user, amount, idem=None):
            self.stage = 1
            return Resp(200, {"balance": "100"})

        def provider_callback(self, action, body, **_):
            self.stage = 2 if action == "bet" else 3
            return Resp(200, {"status": "ok", "balance": self.bal[0] if action == "bet" else self.bal[1], "currency": "USDT"})

        def get_wallet(self, user, cur="USDT"):
            self.reads += 1
            if self.read_fail.get(self.reads):
                return Resp(self.read_fail[self.reads], {"error": "boom"})
            return Resp(200, {"real_balance": str(self.balance())})

        def transactions(self, user, cur="USDT", page=1, per_page=100):
            data = [{"type": t, "amount": self.led if t == "debit" else a, "balance_before": b, "balance_after": c, "reference": r, "status": "completed", "currency": cur}
                    for t, a, b, c, r in self.rows[: self.stage]]
            return Resp(200, {"data": data[::-1], "meta": {"pages": 1}})

        def execute(self, sql, params=()):
            u = lambda x: int(D(x) * S)
            ev = self.rows[: self.stage]
            if sql.startswith("select real_balance"):
                out = [(u(self.balance() if self.dbbal is None or self.stage < 2 else self.dbbal), 0)]
            elif sql.startswith("select e.id"):
                out = [(f"e{i}", t, u(a), u(b), u(c), r, "completed", f"k{i}", "{}") for i, (t, a, b, c, r) in enumerate(ev)]
            else:  # journals: the debit journal exists once the bet is placed; the reverse journal only in the fixed wallet
                out = ([("gameplay_debit", "debit", "bet", ten, ten, ten, 2, "k1")] if self.stage >= 2 else []) + \
                      ([("gameplay_reverse", "reverse", "rollback", ten, ten, ten, 2, "k2")] if self.stage >= 3 and self.journal else [])
            return SimpleNamespace(fetchall=lambda: out)

    def flow(journal, **faults):
        with tempfile.TemporaryDirectory() as d:
            ev = Evidence("CBK", "01-callbacks", "CBK-05", evidence_dir=Path(d) / "e", results_dir=Path(d) / "r", run_id="selftest", wallet_commit="x", quiet=True)
            w = Wallet(journal, **faults)
            jr = Journey.__new__(Journey)
            jr.ev, jr.c, jr.conn, jr.tenant, jr.brand, jr.rid, jr.sc, jr.n, jr.priv = ev, w, w, "t", "b", "r", None, 0, None
            model_totals.record_rows = lambda *a, **k: None
            jr.cbk05()
            last = ev.rows[-1]
            assert last["check_name"].startswith("CBK-05") and "journal for the reverse row" in last["check_name"], last
            statuses = {r["status"] for r in ev.rows if r["status"] in ("KNOWN", "FIXED")}
            return last["status"], statuses, ev.failures

    assert flow(False) == ("KNOWN", {"KNOWN"}, 0)
    assert flow(True) == ("FIXED", {"FIXED"}, 0)
    for journal in (False, True):
        # an earlier non-200 read followed by recovery (reads 1..: create, credit, (a), (b), the outcome's own read)
        for nth in (1, 2, 3, 4, 5):
            for status in (500, 404):
                got, known_fixed, fails = flow(journal, read_fail={nth: status})
                assert got == "FAIL" and not known_fixed and fails >= 1, (journal, nth, status, got)
        # inconsistent response bodies and state: a wrong balance in an answer, a wrong ledger amount, a wrong database balance
        for fault in ({"bet_balance": "80"}, {"rollback_balance": "90"}, {"ledger_amount": "9"}, {"db_balance": D(95)}):
            got, known_fixed, fails = flow(journal, **fault)
            assert got == "FAIL" and not known_fixed and fails >= 1, (journal, fault, got)
    # the outcome function alone: a failed ordinary row of the scenario forces FAIL, signature or card
    ten_j = [("gameplay_debit", "debit", "bet", ten, ten, ten, 2, "k1")]
    with tempfile.TemporaryDirectory() as d:
        for j, want in ((ten_j, "FAIL"), ([*ten_j, ("gameplay_reverse", "reverse", "rollback", ten, ten, ten, 2, "k2")], "FAIL")):
            ev = Evidence("CBK", "01-callbacks", "CBK-05", evidence_dir=Path(d) / "e", results_dir=Path(d) / "r", run_id="selftest", wallet_commit="x", quiet=True)
            jr = Journey.__new__(Journey)
            jr.ev, jr.c, jr.n = ev, Wallet(True), 0
            jr.c.stage = 3
            jr.events = lambda user: [("e", "reverse", 0, 0, 0, "rollback")]
            ev.check("CBK-05 9 after (b): API wallet balance 100", False, "HTTP 500")
            assert jr.cbk05_outcome("CBK-05", "u", (200, 90), (200, 100), j) == want
            ev.results_path.unlink()
    # CBK-06 outcome classification (S4/T3, ANSWER-2): the next valid read after a refusal on the same connection
    ok200 = ("response", 200, b'{"real_balance":"100"}', {})
    for second, want in ((ok200, (True, False)), (("closed",), (True, False)),
                         (("response", 400, b"", {}), (False, True)),
                         (("response", 400, b'{"code":"X"}', {}), (False, False)), (("response", 500, b"", {}), (False, False)),
                         (("response", 200, b'{"real_balance":"99"}', {}), (False, False)), (("response", 200, b"not json", {}), (False, False)),
                         (("timeout",), (False, False)), (("reset",), (False, False)), (("partial", b"HTT"), (False, False))):
        assert Journey.classify_next(second, 100) == want, (second, want)
    print("selftest ok: CBK-06 200 or a clean close -> FIXED, exactly the 400 with an empty body -> KNOWN, every other answer, a hang or a reset -> FAIL")
    # CBK-06 raw-byte parser and complete-flow regressions (S4/T3 A03): framing is validated, KNOWN only for a complete 400 with an empty body
    class FakeSock:
        def __init__(self, recvs, send_errors=()):
            self.recvs, self.send_errors, self.sent = list(recvs), set(send_errors), 0

        def sendall(self, b):
            self.sent += 1
            if self.sent in self.send_errors:
                raise BrokenPipeError()

        def recv(self, n):
            if not self.recvs:
                raise TimeoutError()
            x = self.recvs.pop(0)
            if isinstance(x, Exception):
                raise x
            return x

    def parsed(*chunks):
        return Journey.read_response(FakeSock(chunks))

    def outcome(*chunks):
        r = parsed(*chunks)
        return r[0], Journey.classify_next(r, 100)
    def http(status, body=b"", extra=""):
        return f"HTTP/1.1 {status}\r\ncontent-length: {len(body)}\r\n{extra}\r\n".encode() + body
    bal100, bal99 = b'{"real_balance":"100"}', b'{"real_balance":"99"}'
    h400 = b"HTTP/1.0 400 Bad Request\r\ncontent-length: 0\r\nconnection: close\r\n\r\n"
    assert outcome(h400, b"") == ("response", (False, True))  # complete 400, Content-Length: 0 -> KNOWN
    assert outcome(h400[:30], h400[30:], b"") == ("response", (False, True))  # split across reads
    assert outcome(b"HTTP/1.1 400 Bad Request\r\nconnection: close\r\n\r\n", b"") == ("response", (False, True))  # no Content-Length, closed, no body
    assert outcome(http("200 OK", bal100)) == ("response", (True, False))  # complete 200 -> FIXED
    assert outcome(http("200 OK", bal99), b"") == ("response", (False, False))  # wrong balance
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 5\r\n\r\nab", b"") == ("partial", (False, False))  # premature EOF in the body
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 5\r\n\r\n12345") == ("response", (False, False))  # a 5 byte body is not empty
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ntransfer-encoding: chunked\r\n\r\n1\r\nX\r\n0\r\n\r\n", b"") == ("invalid", (False, False))  # chunked with a body
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ntransfer-encoding: chunked\r\n\r\n0\r\n\r\n", b"") == ("invalid", (False, False))  # chunked is rejected, not read as empty
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ntransfer-encoding: chunked\r\ncontent-length: 0\r\n\r\n") == ("invalid", (False, False))  # ambiguous framing
    assert outcome(b"HTTP/1.1 400 Bad Request\r\n\r\nX", b"") == ("invalid", (False, False))  # a body without Content-Length
    assert outcome(b"HTTP/1.1 400 Bad Request\r\n\r\n") == ("timeout", (False, False))  # no Content-Length and no close: a hang
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 0\r\ncontent-length: 0\r\n\r\n") == ("invalid", (False, False))
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 0x\r\n\r\n") == ("invalid", (False, False))
    assert outcome(b"HTTP/1.1 400 Bad Request\r\ncontent-length: 0\r\n\r\nXY") == ("invalid", (False, False))  # bytes after the declared body
    assert outcome(b"garbage\r\n\r\n") == ("invalid", (False, False))
    assert outcome(b"HTTP/1.1 40", b"") == ("partial", (False, False))
    assert outcome(ConnectionResetError()) == ("reset", (False, False))
    # the complete CBK-06 flow on mocked sockets: 401 refusal, then the next read
    r401 = http("401 Unauthorized", b'{"code":"INVALID_SIGNATURE_ENCODING","status":"error"}')
    def flow(recvs, send_errors=()):
        first, second, notes = Journey.refusal_flow(FakeSock(recvs, send_errors), b"P", b"B", b"G", pause_ms=0)
        return first[:2], second[0], Journey.classify_next(second, 100), notes
    f401 = ("response", 401)
    assert flow([r401, h400, b""]) == (f401, "response", (False, True), [])  # the confirmed signature -> KNOWN
    assert flow([r401, b""]) == (f401, "closed", (True, False), [])  # 401 then a clean close -> FIXED
    got = flow([r401, b""], send_errors={3})  # BrokenPipe on the GET write, then a clean EOF -> FIXED
    assert got[:3] == (f401, "closed", (True, False)) and got[3] == ["GET write failed: BrokenPipeError"], got
    got = flow([r401, ConnectionResetError()], send_errors={3})  # BrokenPipe on the GET write, then a reset -> FAIL
    assert got[:3] == (f401, "reset", (False, False)), got
    got = flow([r401, ConnectionResetError()])  # a reset instead of the answer -> FAIL
    assert got[:3] == (f401, "reset", (False, False)), got
    got = flow([r401, b""], send_errors={2})  # the body write fails (server closed after the 401): no abort, 401 read fully, clean EOF -> FIXED
    assert got[:3] == (f401, "closed", (True, False)) and got[3] == ["body write failed: BrokenPipeError"], got
    got = flow([ConnectionResetError(), b""], send_errors={2})  # the body write fails and the refusal is lost: first is a reset (the 401 check FAILs), never FIXED/KNOWN by itself
    assert got[0][0] == "reset", got
    got = flow([r401[:40], b""])  # a truncated refusal is not a 401
    assert got[0][0] == "partial", got
    got = flow([r401, http("200 OK", bal100)])
    assert got[:3] == (f401, "response", (True, False)), got
    assert flow([r401, h400[:20], b""])[1:3] == ("partial", (False, False))  # a 400 cut short is no signature
    print("selftest ok: CBK-06 strict framing (partial, chunked, no Content-Length with a body -> FAIL; complete 400 with an empty body -> KNOWN; complete 200 -> FIXED) and close paths (clean EOF with or without a write error -> FIXED, reset -> FAIL, no abort)")
    print("selftest ok: CBK-05 one outcome over the complete flow (defect -> KNOWN, card -> FIXED, earlier non-200 read, wrong answer, ledger or database -> FAIL)")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    ev = Evidence.from_argv("CBK", "01-callbacks", "CBK-01", evidence_dir=evidence_dir(),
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
