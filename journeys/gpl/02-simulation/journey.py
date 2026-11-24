#!/usr/bin/env python3
"""GPL-02: seeded rounds of bets, wins and refunds against an exact Decimal model.

    uv run python journeys/gpl/02-simulation/journey.py [--rounds N] [--seed S] [--force-fail <check_no>] [--tamper-round R]

`--rounds` (default 500, D-W24) and `--seed` (default: drawn and PRINTED, and recorded in the evidence as a NOTE) fix the run:
the same seed and round count make the same requests, so a failure reproduces. `--tamper-round R` is the negative proof:
from round R the expected model balance is wrong by 10^-18, so the run must FAIL (never use it for a real run).

Card GPL-02 (journeys/CATALOG.md, approved 2026-11-24). Each round `i` bets `bet-<i>` (round `r<i>`, `ptx-bet-<i>`), then one of
nothing, a win (`win-<i>`) or a full refund (`refund-<i>`); about 1 round in 20 sends a stake above the model balance and about 1 in
25 re-sends the bet unchanged (a replay). Stakes and wins are Decimal with at most 6 decimals; the model is exact Decimal; no float.
Every response is compared with the model (all contract fields); a mismatch is a FAIL row with request and response, the rest is
summed in one PASS row per 50 rounds, together with a wallet and session-balance read-back. At the end the API ledger and the
database (numeric, x 10^18) must equal the model row by row, the event chain must be unbroken, every journal balanced and linked to
one event, and INV-01..04 hold for this wallet. Needs the lab gameplay policy and E2E_DATABASE_URL (no default; without it the
database checks FAIL). The session is never closed.
"""

import argparse
import os
import random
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

from harness import db, keys, ledger, model_totals, settings
from harness.client import Client
from harness.evidence import Evidence

D = Decimal
SCALE = 10**18
GAME, PROVIDER, ENV = "e2e-game-1", "e2e-provider", keys.ENVIRONMENT
# card GPL-02: a bound session with place_bet, record_win, refund_bet; the setup launch and bind and the balance reads of the
# verification use a token with just their own operation
CARD_OPS = ("place_bet", "record_win", "refund_bet")
KIND_OP = {"bets": "place_bet", "wins": "record_win", "refunds": "refund_bet"}


def rate_ok(rate) -> bool:
    """An identity rate: numerator and denominator are positive integer strings and equal (1:1)."""
    if not isinstance(rate, dict):
        return False
    n, d = rate.get("numerator"), rate.get("denominator")
    return all(isinstance(x, str) and x.isascii() and x.isdigit() and int(x) > 0 for x in (n, d)) and int(n) == int(d)
START = D(1000)
BLOCK = 50
SC = "GPL-02"


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return Path(root) / HERE.parent.name / HERE.name / "evidence" if root else HERE / "evidence"


def amount_str(d: Decimal) -> str:
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def micro(units: int) -> Decimal:
    return D(units).scaleb(-6)


class Sim:
    def __init__(self, ev, c, conn, rounds, seed, tamper):
        self.ev, self.c, self.conn, self.rounds, self.seed, self.tamper = ev, c, conn, rounds, seed, tamper
        self.tenant, self.brand = c.cfg.tenant_id, c.cfg.brand_id
        self.rng = random.Random(seed)
        self.user = f"e2e_gpl_{uuid.uuid4().hex[:8]}_2"
        self.model = START
        self.rows = [("credit", START, D(0), START, "deposit")]  # expected ledger rows, oldest first
        self.compared = self.mismatches = 0
        self.sid = self.wid = None
        self.commands = 0

    # -- helpers ---------------------------------------------------------------------------------
    def check(self, text, cond, obs=""):
        self.ev.scenario_id = SC
        return self.ev.check(f"{SC} {text}", cond, obs)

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

    def expected(self):
        """The model balance the wallet must report; the tamper option shifts it by 10^-18 from a round on."""
        return self.model

    def cmd(self, kind, key, **body):
        return self.c.gameplay_post(f"/sessions/{self.sid}/{kind}", self.user, PROVIDER, CARD_OPS, body, key)

    def mismatch(self, rnd, what, request, r):
        self.mismatches += 1
        self.check(f"round {rnd} {what}", False, f"request={request} HTTP {r.status_code} replayed={r.headers.get('x-idempotent-replayed')} response={r.text[:400]} model_balance={self.model}")

    def money_ok(self, rnd, r, kind, outcome, rid, amount, balance, replayed=False, original=None):
        """Every contract field of a 200 bet, win or refund answer against the model; a replay must be the complete
        original body (including the operation id) with the replay header."""
        self.compared += 1
        b = self.body(r) or {}
        rate = b.get("rate")
        ok = (
            r.status_code == 200
            and r.headers.get("x-idempotent-replayed") == ("true" if replayed else None)
            and b.get("outcome") == outcome and b.get("kind") == kind and b.get("session_id") == self.sid and b.get("round_id") == rid
            and self.num(b, "game_amount") == amount and self.num(b, "wallet_amount") == amount
            and b.get("gameplay_currency") == "USDT" and b.get("wallet_currency") == "USDT" and b.get("currency") == "USDT"
            and b.get("rate_source") == "identity" and rate_ok(rate) and (not replayed or (original is not None and b == original))
            and self.num(b, "balance") == balance and isinstance(b.get("operation_id"), str)
        )
        if not ok:
            self.mismatch(rnd, f"{kind} {'replay ' if replayed else ''}answer differs from the model", {"amount": str(amount)}, r)
        return b

    def balance_read(self, rnd, why):
        r = self.c.session_balance(self.sid, self.user, PROVIDER, operations=("read_session_balance",))
        b = self.body(r) or {}
        self.compared += 1
        if not (r.status_code == 200 and self.num(b, "balance") == self.expected() and rate_ok(b.get("rate"))):
            self.mismatch(rnd, f"session balance after {why} differs from the model", "GET balance", r)

    # -- setup -----------------------------------------------------------------------------------
    def setup(self):
        r = self.c.create_wallet(self.user)
        wb = self.body(r) or {}
        self.wid = wb.get("id")
        self.check("setup create wallet -> 201 with user, USDT, balance 0", r.status_code == 201 and wb.get("user_id") == self.user and wb.get("currency") == "USDT" and self.num(wb, "real_balance") == 0, f"HTTP {r.status_code}")
        r = self.c.credit(self.user, "1000", idem=f"e2e-gpl-{self.user}-fund")
        self.check("setup credit 1000 -> 200 with balance 1000", r.status_code == 200 and self.num(self.body(r) or {}, "balance") == START, f"HTTP {r.status_code}")
        src = self.c.gameplay_sources(self.user, GAME, PROVIDER, ENV)
        pol = self.body(src) or {}
        cands = pol.get("candidates") or []
        self.check("gameplay-sources -> 200, one eligible native USDT candidate with free_balance 1000", src.status_code == 200 and len(cands) == 1 and cands[0].get("eligible") is True
                   and cands[0].get("selection") == "native" and self.num(cands[0], "free_balance") == START and cands[0].get("source_wallet_id") == self.wid, f"HTTP {src.status_code} {src.text[:200]}")
        launch = f"L-{self.user}"
        r = self.c.launch_session(self.user, self.wid, GAME, PROVIDER, pol.get("policy_version"), pol.get("policy_hash"), launch, operations=("launch_session",))
        b = self.body(r) or {}
        self.sid = b.get("session_id")
        self.check("launch -> 201 pending", r.status_code == 201 and b.get("status") == "pending" and b.get("source_wallet_id") == self.wid and bool(self.sid), f"HTTP {r.status_code} {r.text[:200]}")
        r = self.c.gameplay_post(f"/sessions/{self.sid}/bind", self.user, PROVIDER, ("bind_session",), {"provider_session_id": "PS", "provider_id": PROVIDER, "game_id": GAME}, f"bind-{self.user}")
        b = self.body(r) or {}
        self.check("bind -> 200 active with provider_session_id PS", r.status_code == 200 and b.get("status") == "active" and b.get("provider_session_id") == "PS" and b.get("session_id") == self.sid, f"HTTP {r.status_code} {r.text[:200]}")
        self.readback(0, "setup")

    def readback(self, rnd, why):
        r = self.c.get_wallet(self.user)
        w = self.body(r) or {}
        s = self.c.session_balance(self.sid, self.user, PROVIDER, operations=("read_session_balance",))
        sb = self.body(s) or {}
        exp = self.expected()
        self.check(f"{why}: API wallet and session balance equal the model {exp}", r.status_code == 200 and self.num(w, "real_balance") == exp and self.num(w, "locked_balance") == 0
                   and s.status_code == 200 and self.num(sb, "balance") == exp and rate_ok(sb.get("rate")), f"wallet={w.get('real_balance')} session={sb.get('balance')} model={exp}")

    # -- rounds ----------------------------------------------------------------------------------
    def round(self, i):
        rng, rid = self.rng, f"r{i}"
        if i == self.tamper:
            self.model += D("0.000000000000000001")  # negative proof only
        if self.model == 0 or rng.randrange(100) < 5:
            stake = self.model + micro(rng.randint(1, 1_000_000))  # above the balance: refused, nothing moves
            body = {"round_id": rid, "provider_transaction_id": f"ptx-bet-{i}", "amount": amount_str(stake)}
            r = self.cmd("bets", f"bet-{i}", **body)
            self.compared += 1
            if not (r.status_code == 422 and self.body(r) == {"error": "insufficient_funds", "retryable": False}):
                self.mismatch(i, "oversized stake not refused with 422 insufficient_funds", body, r)
            self.balance_read(i, "the refused stake")  # nothing moved, checked at once
            return
        stake = micro(rng.randint(1, 1_000_000))
        stake = min(stake, self.model)
        body = {"round_id": rid, "provider_transaction_id": f"ptx-bet-{i}", "amount": amount_str(stake)}
        after = self.model - stake
        r = self.cmd("bets", f"bet-{i}", **body)
        first = self.body(r)
        self.money_ok(i, r, "bet", "committed", rid, stake, after)
        self.rows.append(("debit", stake, self.model, after, "bet"))
        self.model = after
        self.commands += 1
        if rng.randrange(100) < 4:  # replay of the same command id: same answer, no second posting
            r = self.cmd("bets", f"bet-{i}", **body)
            self.money_ok(i, r, "bet", "committed", rid, stake, after, replayed=True, original=first)
        pick = rng.randrange(100)
        if pick < 40:
            return
        if pick < 80:
            win = max(micro(1), (stake * D(rng.randint(100, 4000)) / D(1000)).quantize(micro(1), rounding="ROUND_DOWN"))
            after = self.model + win
            r = self.cmd("wins", f"win-{i}", round_id=rid, provider_transaction_id=f"ptx-win-{i}", amount=amount_str(win))
            self.money_ok(i, r, "win", "settled", rid, win, after)
            self.rows.append(("credit", win, self.model, after, "win"))
        else:
            win = stake
            after = self.model + stake
            r = self.cmd("refunds", f"refund-{i}", round_id=rid, provider_transaction_id=f"ptx-refund-{i}", original_provider_transaction_id=f"ptx-bet-{i}")
            self.money_ok(i, r, "refund", "settled", rid, stake, after)
            self.rows.append(("credit", stake, self.model, after, "refund"))
        self.model = after
        self.commands += 1

    def run_rounds(self):
        start_cmp, start_mm = self.compared, self.mismatches
        for i in range(1, self.rounds + 1):
            self.round(i)
            if i % BLOCK == 0 or i == self.rounds:
                lo = (i - 1) // BLOCK * BLOCK + 1
                self.readback(i, f"rounds {lo}..{i}")
                self.check(f"rounds {lo}..{i}: {self.compared - start_cmp} responses compared with the model so far, {self.mismatches - start_mm} mismatches",
                           self.mismatches == start_mm, f"model_balance={self.model} committed_commands={self.commands}")
        self.check(f"all {self.rounds} rounds: {self.compared} responses compared with the model, 0 mismatches", self.mismatches == 0, f"mismatches={self.mismatches}")

    # -- final verification ----------------------------------------------------------------------
    def final(self):
        exp = [(t, D(a), D(x), D(y), ref) for t, a, x, y, ref in self.rows]
        raw, page = [], 1
        while True:
            r = self.c.transactions(self.user, "USDT", page=page, per_page=100)
            if r.status_code != 200:
                self.check(f"API ledger page {page} answers HTTP 200", False, f"HTTP {r.status_code} {r.text[:200]}")
                return
            b = ledger.loads(r.text)
            raw = b["data"][::-1] + raw
            if page >= b["meta"]["pages"]:
                break
            page += 1
        self.check(f"all {page} API ledger pages answered HTTP 200", True, "")
        got = [(x["type"], ledger.dec(x["amount"]), ledger.dec(x["balance_before"]), ledger.dec(x["balance_after"]), x["reference"]) for x in raw]
        bad = next((k for k, (a, b2) in enumerate(zip(got, exp, strict=False)) if a != b2), None)
        self.check(f"API ledger holds exactly the {len(exp)} model rows (type, amount, before, after, reference), all completed USDT", got == exp and all(x["status"] == "completed" and x["currency"] == "USDT" for x in raw),
                   f"rows={len(got)} first_difference_at={bad} got={got[bad] if bad is not None and bad < len(got) else None} model={exp[bad] if bad is not None and bad < len(exp) else None}")
        self.check("API ledger chain is unbroken", not ledger.chain_breaks(ledger.parse_rows({"data": raw[::-1]})), "")
        if self.conn is None:
            self.check("database checks", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
            return
        q = lambda sql, p=None: self.conn.execute(sql, p or (self.user, self.tenant, self.brand)).fetchall()
        wallet = "w.user_id=%s and w.tenant_id=%s and w.brand_id=%s and w.currency='USDT'"
        w = q(f"select real_balance, locked_balance from wallets w where {wallet}")
        self.check(f"database wallet real_balance equals the model {self.expected()} x 10^18, locked 0", len(w) == 1 and w[0][0] == int(self.expected() * SCALE) and w[0][1] == 0, f"wallet={w}")
        ev = q(f"select e.id::text, e.type, e.amount, e.balance_before, e.balance_after, e.reference, e.status from transaction_events e join wallets w on w.id = e.wallet_id where {wallet} order by e.inserted_at, e.id")
        dgot = [(str(t), db.from_storage(a), db.from_storage(x), db.from_storage(y), ref) for _, t, a, x, y, ref, st in ev]
        self.check(f"database holds exactly the {len(exp)} model event rows, all completed (no row for a refusal)", dgot == exp and all(e[6] == "completed" for e in ev), f"rows={len(dgot)}")
        chain = q(f"select count(*) from (select e.balance_before b, lag(e.balance_after) over (order by e.inserted_at, e.id) p from transaction_events e join wallets w on w.id = e.wallet_id where {wallet}) x where p is not null and p <> b")
        self.check("INV-03 (this wallet): every event starts where the previous one ended", chain[0][0] == 0, f"breaks={chain[0][0]}")
        last = q(f"select (select e.balance_after from transaction_events e where e.wallet_id = w.id order by e.inserted_at desc, e.id desc limit 1) = w.real_balance from wallets w where {wallet}")
        self.check("INV-02 (this wallet): real_balance equals the balance_after of its last event", last[0][0] is True, f"{last}")
        neg = q(f"select (w.real_balance < 0 or w.locked_balance < 0 or w.locked_balance > w.real_balance) or exists(select 1 from transaction_events e where e.wallet_id = w.id and (e.balance_before < 0 or e.balance_after < 0)) from wallets w where {wallet}")
        self.check("INV-01 (this wallet): no negative or inconsistent balance", neg[0][0] is False, f"{neg}")
        jr = q(f"select j.id::text, j.journal_type, j.source_event_id::text, coalesce(sum(p.amount) filter (where p.side='debit'),0), coalesce(sum(p.amount) filter (where p.side='credit'),0), count(p.id) "
               f"from ledger_journals j join wallets w on w.id = j.wallet_id left join ledger_postings p on p.journal_id = j.id where {wallet} group by j.id, j.journal_type, j.source_event_id")
        by_event = {e[0]: e for e in ev}
        linked = {j[2] for j in jr}
        unbal = [j for j in jr if j[3] != j[4] or j[5] < 2]
        wrong_amt = [j for j in jr if j[2] in by_event and j[3] != by_event[j[2]][2]]
        self.check(f"INV-04 (this wallet): {len(jr)} journals, one per event, every one balanced with its postings, linked to its event, total equal to the event amount",
                   len(jr) == len(ev) and linked == set(by_event) and not unbal and not wrong_amt,
                   f"journals={len(jr)} events={len(ev)} unlinked_events={len(set(by_event) - linked)} unbalanced_or_empty={len(unbal)} amount_mismatch={len(wrong_amt)}")
        types = {}
        for j in jr:
            types[(by_event[j[2]][5] if j[2] in by_event else None, j[1])] = types.get((by_event[j[2]][5] if j[2] in by_event else None, j[1]), 0) + 1
        self.ev.note(f"journal types by event reference: {sorted(types.items(), key=str)}")
        ops = q("select count(*) from wallet_operations where player_id=%s and tenant_id=%s and brand_id=%s")
        self.check(f"database: exactly {self.commands} wallet_operations rows (one per committed command, none for a refusal or a replay)", ops[0][0] == self.commands, f"rows={ops[0][0]}")


def main() -> int:
    ap = argparse.ArgumentParser(description="GPL-02 seeded simulation")
    ap.add_argument("--rounds", type=int, default=500)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--tamper-round", type=int, default=None, help="negative proof: the model is wrong by 10^-18 from this round")
    args, _ = ap.parse_known_args()
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(1, 2**31)
    ev = Evidence.from_argv("GPL", "02-simulation", SC, evidence_dir=evidence_dir(), run_id=os.environ.get("E2E_RUN_ID"), results_dir=os.environ.get("E2E_RESULTS_DIR"))
    print(f"GPL-02 simulation: seed={seed} rounds={args.rounds}" + (f" TAMPER from round {args.tamper_round}" if args.tamper_round else ""), flush=True)
    ev.note(f"seed={seed} rounds={args.rounds} block={BLOCK} start_balance=1000 tamper_round={args.tamper_round}")
    conn = None
    try:
        url = settings.load().database_url
        conn = db.connect(url) if url else None
        ro = conn.execute("show default_transaction_read_only").fetchone()[0] if conn else None
        ev.check(f"{SC} database session is read-only", ro == "on", f"default_transaction_read_only={ro}")
        sim = Sim(ev, Client(), conn, args.rounds, seed, args.tamper_round)
        sim.setup()
        sim.run_rounds()
        sim.final()
        model_totals.record_rows(ev, sim.user, "USDT", sim.rows)
    except Exception as exc:  # noqa: BLE001  rule 8: a crash is a FAIL, never a silent exit
        ev.crash(exc)
    finally:
        if conn is not None:
            conn.close()
    return ev.finish()


if __name__ == "__main__":
    sys.exit(main())
