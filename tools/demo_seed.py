#!/usr/bin/env python3
"""Demo data for the demo wallet stand (S5/T2), ONLY through the wallet API, plus its manifest.

    stack/demo.sh seed [--seed N] [--scale F] [--append --batch B] [--verify-only] [--manifest PATH]

Called by `stack/demo.sh seed`, which points the harness at the demo stand (API 127.0.0.1:4002, RabbitMQ API 127.0.0.1:15674, demo
keys in stack/keys-demo/, tenant de0de0de-0000-4000-8000-000000000001, brand demo-brand) and gives the read-only demo database URL
(role rill_reader, 127.0.0.1:5434) in E2E_DATABASE_URL. This script refuses any other target (`check_target`), refuses a stand that already
holds demo data unless `--append`, and never writes to a database: every row comes from a wallet route. The gameplay policy is published the
way Matrix does (an event on the demo RabbitMQ, which the wallet consumes); that is the wallet's own policy channel, not a database write.

Two stages. `make_plan(seed, scale)` is PURE: from a seed it builds the exact list of requests (a local balance model decides every amount),
so the same seed always builds the same plan and the same expected counts. `run_plan` sends the plan; a step counts in the manifest only when the
wallet answered exactly as planned (status, error code, balance); any other answer is listed as unexpected and the run exits 1.
`verify` then reads the demo database with the read-only role and compares every number with the manifest.

Provider callbacks need a declared provider scope on the demo wallet: stack/compose.demo.yml declares it (WALLET_PROVIDER_INGRESS_JSON for the demo tenant,
provider demo-provider, mode direct); a stand started without it makes the preflight stop with a message.
No secret is written anywhere: the provider key lives in memory for one run.
"""

import argparse
import json
import os
import random
import sys
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parent.parent
D = Decimal
SCALE18 = 10**18

DEMO_URL = "http://127.0.0.1:4002"
DEMO_TENANT = "de0de0de-0000-4000-8000-000000000001"
DEMO_BRAND = "demo-brand"
DEMO_PROJECT = "wallet-e2e-demo"
DEMO_RABBIT = "http://127.0.0.1:15674"
DEMO_DB_PORT = 5434
DEMO_DB_NAME, DEMO_DB_USER = "casino_wallet_prod", "rill_reader"
DEMO_KEYS = ROOT / "stack" / "keys-demo"
GAME, PROVIDER, GAMEPLAY_PROVIDER, ENV = "demo-game-1", "demo-provider", "demo-provider", "development"
POLICY_VERSION = 2
LAB_PORTS = {4001, 5433, 6380, 5673, 15673, 9568}
MANIFEST = ROOT / "demo" / "manifest.json"

# currency -> (decimals of the wallet's catalogue, amount scale in "USD-like units", [first, last] user number of its wallets)
CURRENCIES = {
    "USDT": (6, D("1"), (1, 150)),
    "USDC": (6, D("1"), (41, 120)),
    "ETH": (18, D("0.0003"), (101, 145)),
    "MBTC": (5, D("0.01"), (131, 155)),
}
GAMEPLAY_WALLETS = {"USDT": 80, "USDC": 15, "ETH": 10, "MBTC": 5}  # wallets that get a gameplay session
R2_WALLETS = 60  # USDT wallets used for withdrawals
# one quota per action at scale 1.0 (about 20 thousand operations); the default scale gives about 5 thousand (D-W48 amended)
DEFAULT_SCALE = 0.24
QUOTAS = {
    "gp_round": 7000, "cb_round": 2500, "deposit": 2300, "debit": 1400, "credit_reverse": 150, "reverse_again": 40, "bet_limit": 150,
    "mny07": 60, "r2_cycle": 250, "r2_reject": 100, "cb_badsig": 280, "cb_nosig": 240, "debit_refused": 150, "invalid_amount": 50,
    "gp_refused": 60, "cb_refused": 40,
}
DRAINED = 30  # wallets taken to balance 0 at the end
DEPOSIT_CAP = D(4900)  # the wallet refuses 'deposit' credits above 5000 (native units) per wallet and day: all of this runs within one day


class TargetRefused(SystemExit):
    pass


def check_target(env: dict[str, str]) -> None:
    """Refuse anything that is not the demo stand. Pure: takes the environment, raises TargetRefused (exit 2)."""
    def refuse(why):
        raise TargetRefused(f"demo_seed: refused, not the demo stand: {why}")

    base = env.get("E2E_BASE_URL", "")
    if base != DEMO_URL:
        refuse(f"E2E_BASE_URL is {base!r}, must be exactly {DEMO_URL}")
    if env.get("E2E_TENANT_ID") != DEMO_TENANT or env.get("E2E_BRAND_ID") != DEMO_BRAND:
        refuse(f"tenant/brand must be {DEMO_TENANT}/{DEMO_BRAND}")
    if env.get("LAB_PROJECT") != DEMO_PROJECT:
        refuse(f"LAB_PROJECT must be {DEMO_PROJECT}")
    if env.get("E2E_RABBITMQ_API", "").rstrip("/") != DEMO_RABBIT:
        refuse(f"E2E_RABBITMQ_API must be {DEMO_RABBIT}")
    keys_dir = env.get("LAB_KEYS_DIR", "")
    if not keys_dir or Path(keys_dir).resolve() != DEMO_KEYS.resolve():
        refuse(f"LAB_KEYS_DIR must be {DEMO_KEYS} (the lab keys are never used)")
    url = env.get("E2E_DATABASE_URL", "")
    if url:
        try:
            eff = conninfo_to_dict(url)  # what libpq will really use: a ?port=, ?host=, ?hostaddr= or ?dbname= override wins over the URL authority
        except Exception:  # noqa: BLE001 - an unparsable URL is refused
            refuse("E2E_DATABASE_URL cannot be parsed")
        want = {"host": "127.0.0.1", "port": str(DEMO_DB_PORT), "dbname": DEMO_DB_NAME, "user": DEMO_DB_USER}
        for key, value in want.items():
            if eff.get(key) != value:
                refuse(f"E2E_DATABASE_URL {key} is {eff.get(key)!r}, must be {value!r}")
        if eff.get("hostaddr") not in (None, "127.0.0.1"):
            refuse("E2E_DATABASE_URL hostaddr overrides the host")
    for port in LAB_PORTS:
        if f":{port}" in base or f":{port}" in env.get("E2E_RABBITMQ_API", ""):
            refuse(f"lab port {port}")


# ---------------------------------------------------------------------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Step:
    kind: str
    user: str
    cur: str
    data: dict = field(default_factory=dict)
    tally: tuple = ()  # Counter keys added when the wallet answered as planned


def q(amount: Decimal, cur: str) -> Decimal:
    return amount.quantize(D(1).scaleb(-min(CURRENCIES[cur][0], 6)), rounding=ROUND_DOWN)


def amt(x: Decimal) -> str:
    s = format(x, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def uid(n: int) -> str:
    return f"demo_user_{n:04d}"


class Planner:
    def __init__(self, seed: int, scale: float, batch: int = 1):
        self.rng, self.batch, self.n, self.steps = random.Random(seed), batch, 0, []
        self.real: dict[tuple[str, str], Decimal] = {}
        self.locked: dict[tuple[str, str], Decimal] = {}
        self.sessions: set[tuple[str, str]] = set()
        self.holds: dict[str, tuple[str, Decimal, Decimal]] = {}  # open R2 holds: op -> (user, net, fee)
        self.reversed_keys: list[tuple[str, str, str]] = []
        self.dep: dict[tuple[str, str], Decimal] = {}  # deposits so far per wallet (daily_deposited)
        self.credits: list[tuple[str, str, str, Decimal]] = []  # reversible credits: (user, cur, idempotency key, amount)
        off = 1000 * (batch - 1)
        self.users_of = {c: [uid(i + off) for i in range(lo, hi + 1)] for c, (_d, _s, (lo, hi)) in CURRENCIES.items()}
        self.gp_wallets = {c: self.pick(self.users_of[c], k) for c, k in GAMEPLAY_WALLETS.items()}
        self.r2_users = self.pick(self.users_of["USDT"], R2_WALLETS)
        self.scale = scale

    def pick(self, pool, k):
        return self.rng.sample(pool, min(k, len(pool)))

    def key(self, tag: str) -> str:
        self.n += 1
        return f"demo{self.batch}-{tag}-{self.n:06d}"

    def add(self, kind, user, cur, tally=(), **data):
        self.steps.append(Step(kind, user, cur, data, tuple(tally)))

    def avail(self, u, c):
        return self.real[(u, c)] - self.locked.get((u, c), D(0))

    def unit(self, c):
        return CURRENCIES[c][1]

    def usd(self, lo, hi):
        return D(self.rng.choice([1, 2, 5, 10, 20, 50, 100, 200, 500, 1000][lo:hi]))

    # -- primitives that keep the model --------------------------------------------------------
    def create(self, u, c):
        self.real[(u, c)] = D(0)
        self.add("create", u, c, [("wallet", c)])

    def credit(self, u, c, a, ref="deposit", reversible=False, mny07=False):
        if self.dep.get((u, c), D(0)) + a > DEPOSIT_CAP:
            return None
        self.dep[(u, c)] = self.dep.get((u, c), D(0)) + a
        k = self.key("cr")
        self.real[(u, c)] += a
        reason = [("op", c, "suspicious", "mny07_precision")] if mny07 else [("op", c, "normal")]
        self.add("credit", u, c, [("events", c), *reason], amount=amt(a), ref=ref, key=k, bal=amt(self.real[(u, c)]))
        if reversible:
            self.credits.append((u, c, k, a))
        return k

    def debit(self, u, c, a, ref="withdrawal"):
        self.real[(u, c)] -= a
        self.add("debit", u, c, [("events", c), ("op", c, "normal")], amount=amt(a), ref=ref, key=self.key("db"), bal=amt(self.real[(u, c)]))

    def ensure(self, u, c, need) -> bool:
        """Top the wallet up (a plain deposit) when the available balance does not cover `need`; False when the deposit cap leaves no room."""
        if self.avail(u, c) >= need:
            return True
        top = min(q(max(need * 20, self.unit(c) * self.usd(5, 9)), c), DEPOSIT_CAP - self.dep.get((u, c), D(0)))
        return top >= need and self.credit(u, c, q(top, c)) is not None

    def stake(self, c):
        return q(self.unit(c) * D(self.rng.choice(["0.2", "0.5", "1", "2", "5", "10", "25"])), c) or D(1).scaleb(-5)

    def prize(self, stake, c):
        return q(stake * D(self.rng.choice(["0.5", "1", "1.5", "2", "3", "5", "10"])), c)

    # -- actions ------------------------------------------------------------------------------
    def a_deposit(self):
        c = self.rng.choices(list(CURRENCIES), weights=[50, 27, 15, 8])[0]
        self.credit(self.rng.choice(self.users_of[c]), c, q(self.unit(c) * self.usd(0, 8), c), reversible=self.rng.randrange(8) == 0)

    def a_debit(self):
        c = self.rng.choices(list(CURRENCIES), weights=[50, 27, 15, 8])[0]
        u = self.rng.choice(self.users_of[c])
        a = q(self.unit(c) * self.usd(0, 6), c)
        if self.ensure(u, c, a):
            self.debit(u, c, a)

    def a_mny07(self):
        u = self.rng.choice(self.users_of["USDT"])
        units = self.rng.randint(1, 500) * 10**7 + self.rng.randint(0, 999999) * 10 + self.rng.randint(1, 9)  # 7 decimals, the last one never 0
        self.credit(u, "USDT", D(units).scaleb(-7), mny07=True)

    def a_credit_reverse(self):
        if not self.credits:
            self.a_deposit()
            return
        u, c, k, a = self.credits.pop(self.rng.randrange(len(self.credits)))
        if self.avail(u, c) < a:
            return
        self.real[(u, c)] -= a
        self.add("reverse", u, c, [("events", c), ("op", c, "reversed", "reverse"), ("op", c, "suspicious", "reverse_without_journal")],
                 orig=k, key=self.key("rv"), bal=amt(self.real[(u, c)]))
        self.reversed_keys.append((u, c, k))

    def a_reverse_again(self):
        if self.reversed_keys:
            u, c, k = self.rng.choice(self.reversed_keys)
            self.add("reverse_again", u, c, [("api", "already_reversed")], orig=k, key=self.key("rx"))

    def a_bet_limit(self):
        c = self.rng.choices(list(CURRENCIES), weights=[50, 27, 15, 8])[0]
        self.add("bet_limit", self.rng.choice(self.users_of[c]), c, [("events", c), ("op", c, "suspicious", "bet_limit_change")],
                 limit=str(self.rng.choice([1, 2, 5]) * 1000000 + self.n), key=self.key("bl"))  # a new value each time: an unchanged limit may write no event

    def a_debit_refused(self):
        c = self.rng.choice(list(CURRENCIES))
        u = self.rng.choice(self.users_of[c])
        self.add("debit_refused", u, c, [("api", "insufficient_funds")], amount=amt(self.real[(u, c)] + D(1)), key=self.key("df"))

    def a_invalid_amount(self):
        c = self.rng.choice(list(CURRENCIES))
        self.add("invalid_amount", self.rng.choice(self.users_of[c]), c, [("api", "invalid_amount")], key=self.key("ia"))

    # gameplay session rounds
    def session(self, u, c):
        if (u, c) not in self.sessions:
            if not self.ensure(u, c, self.unit(c) * 300):
                return False
            self.sessions.add((u, c))
            self.add("session", u, c, [], launch=self.key("L"), bind=self.key("B"))
        return True

    def a_gp_round(self):
        c = self.rng.choices(list(GAMEPLAY_WALLETS), weights=[80, 15, 10, 5])[0]
        u = self.rng.choice(self.gp_wallets[c])
        s = self.stake(c)
        if not (self.session(u, c) and self.ensure(u, c, s)):
            return
        n = self.n + 1
        rid, ptx = f"gr{self.batch}-{n}", f"gp-bet-{self.batch}-{n}"
        self.real[(u, c)] -= s
        self.add("gp_bet", u, c, [("events", c), ("op", c, "normal")], amount=amt(s), round=rid, ptx=ptx, key=self.key("gb"), bal=amt(self.avail(u, c)))
        o = self.rng.random()
        if o < 0.43:
            w = self.prize(s, c) or s
            self.real[(u, c)] += w
            self.add("gp_win", u, c, [("events", c), ("op", c, "normal")], amount=amt(w), round=rid, ptx=f"gp-win-{self.batch}-{n}", key=self.key("gw"), bal=amt(self.avail(u, c)))
        elif o < 0.43 + 0.086:
            self.real[(u, c)] += s
            self.add("gp_refund", u, c, [("events", c), ("op", c, "reversed", "refund")], orig=ptx, round=rid, ptx=f"gp-refund-{self.batch}-{n}", key=self.key("gf"), bal=amt(self.avail(u, c)))

    def a_gp_refused(self):
        c = self.rng.choices(list(GAMEPLAY_WALLETS), weights=[80, 15, 10, 5])[0]
        u = self.rng.choice(self.gp_wallets[c])
        if not self.session(u, c):
            return
        n = self.n + 1
        self.add("gp_refused", u, c, [("api", "gameplay_insufficient_funds")], amount=amt(self.avail(u, c) + D(1)), round=f"gr{self.batch}-{n}", ptx=f"gp-bet-{self.batch}-{n}", key=self.key("gx"))

    # signed provider callbacks
    def a_cb_round(self):
        c = self.rng.choices(list(CURRENCIES), weights=[50, 27, 15, 8])[0]
        u = self.rng.choice(self.users_of[c])
        s = self.stake(c)
        if not self.ensure(u, c, s):
            return
        n = self.n + 1
        rid = f"cr{self.batch}-{n}"
        self.real[(u, c)] -= s
        self.add("cb_bet", u, c, [("events", c), ("op", c, "normal")], amount=amt(s), round=rid, key=self.key("cb"), bal=amt(self.real[(u, c)]))
        o = self.rng.random()
        if o < 0.36:
            w = self.prize(s, c) or s
            self.real[(u, c)] += w
            self.add("cb_win", u, c, [("events", c), ("op", c, "normal")], amount=amt(w), round=rid, key=self.key("cw"), bal=amt(self.real[(u, c)]))
        elif o < 0.46:
            self.real[(u, c)] += s
            self.add("cb_rollback", u, c, [("events", c), ("op", c, "reversed", "rollback"), ("op", c, "suspicious", "reverse_without_journal")],
                     round=rid, key=self.key("cv"), bal=amt(self.real[(u, c)]))

    def a_cb_refused(self):
        c = self.rng.choice(list(CURRENCIES))
        u = self.rng.choice(self.users_of[c])
        self.add("cb_refused", u, c, [("api", "callback_insufficient_funds")], amount=amt(self.real[(u, c)] + D(1)), round=f"cx{self.batch}-{self.n + 1}", key=self.key("cc"))

    def a_cb_badsig(self):
        self.add("cb_badsig", self.rng.choice(self.users_of["USDT"]), "USDT", [("rej", "-", "callback:invalid_signature")], key=self.key("bs"))

    def a_cb_nosig(self):
        self.add("cb_nosig", self.rng.choice(self.users_of["USDT"]), "USDT", [("rej", "-", "callback:missing_signature")], key=self.key("ns"))

    # R2 withdrawals (USDT)
    def a_r2_cycle(self):
        u = self.rng.choice(self.r2_users)
        net = q(self.usd(2, 8), "USDT")
        fee, gross = D("0.25"), net + D("0.25")
        if not self.ensure(u, "USDT", gross + 50):
            return
        op = f"demo-op-{self.batch}-{self.n + 1}"
        self.key("r2")
        self.locked[(u, "USDT")] = self.locked.get((u, "USDT"), D(0)) + gross
        self.holds[op] = (u, net, fee)
        self.add("r2_reserve", u, "USDT", [("op", "USDT", "normal"), ("r2", "reserve")], op=op, net=amt(net), fee=amt(fee))
        o = self.rng.random()
        if o < 0.45:
            del self.holds[op]
            self.locked[(u, "USDT")] -= gross
            self.real[(u, "USDT")] -= gross
            self.add("r2_settle", u, "USDT", [("op", "USDT", "suspicious", "r2_settle"), ("r2", "settle")], op=op)
        elif o < 0.75:
            del self.holds[op]
            self.locked[(u, "USDT")] -= gross
            self.add("r2_release", u, "USDT", [("op", "USDT", "normal"), ("r2", "release")], op=op)

    def a_r2_reject(self):
        u, kind = self.rng.choice(self.r2_users), self.rng.choice(["dup", "settle", "release", "big", "nobody"])
        n = self.n + 1
        self.key("rj")
        if kind == "dup":
            held = [(op, nf) for op, (hu, *nf) in sorted(self.holds.items()) if hu == u]
            if not held:
                return
            self.add("r2_dup", u, "USDT", [("rej", "USDT", "operation_already_reserved")], op=held[0][0], net=amt(held[0][1][0]), fee=amt(held[0][1][1]),
                     key=f"demo{self.batch}-r2dup-{n}")
        elif kind == "settle":
            self.add("r2_nohold", u, "USDT", [("rej", "USDT", "hold_not_found")], op=f"demo-nohold-{self.batch}-{n}", cmd="withdrawal_settle")
        elif kind == "release":
            self.add("r2_nohold", u, "USDT", [("rej", "USDT", "hold_not_found")], op=f"demo-nohold-{self.batch}-{n}", cmd="withdrawal_release")
        elif kind == "big":
            self.add("r2_big", u, "USDT", [("rej", "USDT", "insufficient_funds")], op=f"demo-big-{self.batch}-{n}", net=amt(self.avail(u, "USDT") + D(1000)))
        else:
            self.add("r2_nobody", uid(9000 + n % 900), "USDT", [("rej", "USDT", "wallet_not_found")], op=f"demo-nobody-{self.batch}-{n}")

    def build(self):
        for c in CURRENCIES:
            for u in self.users_of[c]:
                self.create(u, c)
                self.credit(u, c, q(self.unit(c) * self.usd(2, 10), c))
        quotas = {k: round(v * self.scale) for k, v in QUOTAS.items()}
        tokens = [k for k, v in quotas.items() for _ in range(v)]
        self.rng.shuffle(tokens)
        for t in tokens:
            getattr(self, "a_" + t)()
        free = [(u, c) for (u, c), r in sorted(self.real.items()) if r > 0 and self.locked.get((u, c), 0) == 0 and c == "USDT" and r == q(r, c)]
        for u, c in self.pick(free, round(DRAINED * self.scale)):
            self.debit(u, c, self.real[(u, c)])
        return self.steps


def make_plan(seed: int = 20261126, scale: float = DEFAULT_SCALE, batch: int = 1) -> tuple[list[Step], dict[tuple[str, str], Decimal]]:
    """The exact request list and the final modelled real balances. Pure: the same arguments give the same plan."""
    p = Planner(seed, scale, batch)
    return p.build(), dict(p.real)


def plan_tally(plan: list[Step]) -> Counter:
    t = Counter()
    for s in plan:
        t.update(s.tally)
    return t


# ---------------------------------------------------------------------------------------------------------------------------------------
# manifest: expected counts from a tally, and the same structure read from the database
# ---------------------------------------------------------------------------------------------------------------------------------------
def expected_from(tally: Counter, final_real: dict[tuple[str, str], Decimal]) -> dict:
    """The manifest `expected` section. Operation categories (see `classification` in the manifest):
    total = money events + committed R2 commands + rejected R2 commands + refused callbacks; normal, reversed and suspicious_known overlap
    only for a reverse without journal (counted in `overlap_reversed_suspicious`)."""
    out = {"currencies": {}, "unattributed_rejected": {}}
    for c in CURRENCIES:
        wallets = tally[("wallet", c)]
        gt0 = sum(1 for (u, cc), r in final_real.items() if cc == c and r > 0)
        rev = {k: tally[("op", c, "reversed", k)] for k in ("refund", "reverse", "rollback")}
        sus = {k: tally[("op", c, "suspicious", k)] for k in ("mny07_precision", "bet_limit_change", "r2_settle", "reverse_without_journal")}
        rej = {k[2]: v for k, v in tally.items() if k[0] == "rej" and k[1] == c}
        overlap = sus["reverse_without_journal"]
        total = tally[("events", c)] + (sum(tally[("r2", x)] for x in ("reserve", "settle", "release")) if c == "USDT" else 0) + sum(rej.values())
        normal = tally[("op", c, "normal")]
        out["currencies"][c] = {
            "wallets": {"active": wallets, "frozen": 0, "balance_gt_0": gt0},
            "operations": {"total": total, "normal": normal, "reversed": rev, "suspicious_known": sus, "suspicious_new": 0,
                           "rejected": dict(sorted(rej.items())), "overlap_reversed_suspicious": overlap},
        }
    out["unattributed_rejected"] = {k[2]: v for k, v in sorted(tally.items()) if k[0] == "rej" and k[1] == "-"}  # no currency: counted once, in the USDT total
    out["currencies"]["USDT"]["operations"]["total"] += sum(out["unattributed_rejected"].values())
    out["api_only_refusals"] = {k[1]: v for k, v in sorted(tally.items()) if k[0] == "api"}
    return out


def _inv_sql() -> str:
    """The INV-01..04 query of the lab model, so 'suspicious, new cause' is the one definition used everywhere."""
    text = (ROOT / "rill" / "models" / "lab_invariants.yaml").read_text()
    body = text.split("sql: |\n", 1)[1].split("\nrefresh:", 1)[0]
    return textwrap.dedent(body)


EVENTS_SQL = """
with ev as (
  select e.currency, e.type, e.reference, e.amount, c.decimals,
         exists (select 1 from ledger_journals j where j.source_event_id = e.id) as has_journal
  from transaction_events e join ref_currencies c on c.code = e.currency
  where e.tenant_id = %s and e.brand_id = %s)
select currency, count(*),
  count(*) filter (where type = 'credit' and reference = 'refund'),
  count(*) filter (where type = 'reverse' and reference = 'rollback'),
  count(*) filter (where type = 'reverse' and reference = 'reverse'),
  count(*) filter (where type in ('credit', 'debit') and amount %% (10::numeric ^ (18 - decimals)) <> 0),
  count(*) filter (where type = 'bet_limit_change'),
  count(*) filter (where type = 'reverse' and not has_journal),
  count(*) filter (where type in ('credit', 'debit') and not (reference = 'refund' or amount %% (10::numeric ^ (18 - decimals)) <> 0))
from ev group by 1"""


def expected_from_db(conn, tenant: str, brand: str) -> dict:
    """The same structure as `expected_from`, read with SELECTs only (the connection is read-only)."""
    def rows(sql, params=()):
        return conn.execute(sql, params).fetchall()

    out = {"currencies": {c: {"wallets": {"active": 0, "frozen": 0, "balance_gt_0": 0}, "operations": {
        "total": 0, "normal": 0, "reversed": {"refund": 0, "reverse": 0, "rollback": 0},
        "suspicious_known": {"mny07_precision": 0, "bet_limit_change": 0, "r2_settle": 0, "reverse_without_journal": 0}, "suspicious_new": 0,
        "rejected": {}, "overlap_reversed_suspicious": 0}} for c in CURRENCIES}, "unattributed_rejected": {}}
    for cur, active, frozen, gt0 in rows("select currency, count(*) filter (where status = 'active'), count(*) filter (where status = 'frozen'), "
                                          "count(*) filter (where real_balance > 0) from wallets where tenant_id = %s and brand_id = %s group by 1", (tenant, brand)):
        out["currencies"][cur]["wallets"] = {"active": active, "frozen": frozen, "balance_gt_0": gt0}
    for cur, total, refund, rollback, rev_api, mny07, limit, nojournal, _plain in rows(EVENTS_SQL, (tenant, brand)):
        o = out["currencies"][cur]["operations"]
        o["total"] += total
        o["reversed"] = {"refund": refund, "reverse": rev_api, "rollback": rollback}
        o["suspicious_known"].update(mny07_precision=mny07, bet_limit_change=limit, reverse_without_journal=nojournal)
        o["overlap_reversed_suspicious"] = nojournal
        o["normal"] += total - refund - rollback - rev_api - mny07 - limit
    r2 = out["currencies"]["USDT"]["operations"]
    for typ, status, code, n in rows("select operation_type, status, error_code, count(*) from wallet_operation_results where tenant_id = %s and brand_id = %s "
                                     "and operation_type like 'withdrawal_%%' group by 1, 2, 3", (tenant, brand)):
        r2["total"] += n
        if status == "rejected":
            r2["rejected"][code] = r2["rejected"].get(code, 0) + n
        elif typ == "withdrawal_settle":
            r2["suspicious_known"]["r2_settle"] += n
        else:
            r2["normal"] += n
    for reason, n in rows("select coalesce(details->>'reason', event_type), count(*) from security_events where tenant_id = %s and event_type = 'signature_rejected' group by 1", (tenant,)):
        out["unattributed_rejected"]["callback:" + reason] = n
        r2["total"] += n
    sus_new = 0
    for t, cur, check, _title, expectation, n, _s in rows(_inv_sql()):
        if t == tenant and expectation == "zero" and check in ("INV-02", "INV-03"):
            out["currencies"][cur]["operations"]["suspicious_new"] += n
            sus_new += n
    out["_suspicious_new_total"] = sus_new
    return out


def add_expected(a: dict, b: dict) -> dict:
    """Sum two `expected` sections (dicts merged, numbers added): the expectation of two batches on one stand."""
    if isinstance(a, dict) or isinstance(b, dict):  # a key missing on one side is 0 (a number) or {} (a section)
        a, b = (a if isinstance(a, dict) else {}), (b if isinstance(b, dict) else {})
        return {k: add_expected(a.get(k, 0), b.get(k, 0)) for k in sorted(set(a) | set(b))}
    return a + b


def cumulative_expected(paths: list[Path]) -> dict:
    """The expected counts of every batch manifest on the stand (each file once): what the whole-tenant database queries must equal."""
    total: dict = {}
    for p in dict.fromkeys(Path(x).resolve() for x in paths):
        total = add_expected(total, json.loads(p.read_text())["expected"])
    return total


def manifest_locations(manifest_arg: Path | None, append: bool, batch: int) -> tuple[Path, Path]:
    """(first manifest, manifest of this run). The first manifest is --manifest, else demo/manifest.json; an appended batch always goes to
    manifest.batchN.json BESIDE it, so append and a later --verify-only read the same set of files, with the default and with a custom path."""
    first = manifest_arg or MANIFEST
    return first, (first.parent / f"manifest.batch{batch}.json" if append else first)


def batch_manifests(first: Path) -> list[Path]:
    """The first manifest plus every manifest.batchN.json next to it."""
    return [first, *sorted(first.parent.glob("manifest.batch*.json"))]


def normalize(x: dict) -> dict:
    """Drop zero entries so a plan without a category and a database without rows compare equal."""
    if isinstance(x, dict):
        return {k: v for k, v in ((k, normalize(v)) for k, v in sorted(x.items())) if v not in (0, {}, None)}
    return x


def compare(manifest_expected: dict, db: dict) -> list[str]:
    a, b = normalize({k: v for k, v in manifest_expected.items() if k != "api_only_refusals"}), normalize({k: v for k, v in db.items() if not k.startswith("_")})
    diffs = []

    def walk(x, y, path):
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y)):
                walk(x.get(k, 0), y.get(k, 0), f"{path}/{k}")
        elif x != y:
            diffs.append(f"{path}: manifest {x} != database {y}")
    walk(a, b, "")
    return diffs


# ---------------------------------------------------------------------------------------------------------------------------------------
# execution
# ---------------------------------------------------------------------------------------------------------------------------------------
class Runner:
    def __init__(self, c, priv: bytes, tenant: str):
        self.c, self.priv, self.tenant = c, priv, tenant
        self.wallet_id: dict[tuple[str, str], str] = {}
        self.session: dict[tuple[str, str], str] = {}
        self.policy: dict[str, dict] = {}
        self.tally, self.unexpected, self.sent = Counter(), [], 0

    @staticmethod
    def body(r):
        try:
            return json.loads(r.text)
        except ValueError:
            return {}

    def bad(self, step, r, why):
        self.unexpected.append({"kind": step.kind, "user": step.user, "currency": step.cur, "why": why, "http": r.status_code, "body": r.text[:200]})

    def ok(self, step, r, cond, why="unexpected answer"):
        if r.status_code == 400 and not r.text and not getattr(step, "retried", False):
            step.retried = True
            raise RuntimeError("HTTP 400 with an empty body")
        if cond:
            self.tally.update(step.tally)
        else:
            self.bad(step, r, why)

    def bal_ok(self, step, b):
        try:
            return D(str(b.get("balance"))) == D(step.data["bal"])
        except Exception:  # noqa: BLE001 - any parse problem is a mismatch
            return False

    def callback(self, action, step, body, **kw):
        body = {"player_id": step.user, "currency": step.cur, "round_id": step.data.get("round", "r"), "transaction_id": step.data["key"], **body}
        return self.c.provider_callback(action, body, provider_id=PROVIDER, private_pem=self.priv, idem=step.data["key"], **kw)

    def r2(self, step, kind, net="0", fee="0", key=None):
        cmd = self.c.r2_command(step.user, step.data["op"], kind, net, fee, key=key)
        return self.c.wallet_command(cmd)

    def run(self, step: Step):
        """Send one step. A transport glitch (an exception, or HTTP 400 with an empty body, seen once on a loaded stand) is retried once with the
        same idempotency key, which the wallet makes safe: a request that was in fact committed answers with the original result."""
        try:
            return self.send(step)
        except Exception:  # noqa: BLE001 - retry once, then let a second failure surface as unexpected
            self.sent += 1
            return self.send(step)

    def send(self, step: Step):  # one branch per request kind
        c, s, d = self.c, step, step.data
        self.sent += 1
        k = s.kind
        if k == "create":
            r = c.create_wallet(s.user, s.cur, idem=f"demo-create-{s.user}-{s.cur}")
            b = self.body(r)
            if r.status_code == 201:
                self.wallet_id[(s.user, s.cur)] = b.get("id")
            self.ok(s, r, r.status_code == 201 and b.get("currency") == s.cur and b.get("status") == "active")
        elif k == "credit":
            r = c.credit(s.user, d["amount"], reference=d["ref"], currency=s.cur, idem=d["key"])
            self.ok(s, r, r.status_code == 200 and self.bal_ok(s, self.body(r)))
        elif k == "debit":
            r = c.debit(s.user, d["amount"], reference=d["ref"], currency=s.cur, idem=d["key"])
            self.ok(s, r, r.status_code == 200 and self.bal_ok(s, self.body(r)))
        elif k in ("reverse", "reverse_again"):
            r = c.request("POST", f"/api/v1/wallets/{s.user}/reverse", sub="matrix-payment", idem=d["key"],
                          body={"currency": s.cur, "original_idempotency_key": d["orig"]})
            b = self.body(r)
            self.ok(s, r, (r.status_code == 200 and self.bal_ok(s, b)) if k == "reverse" else (r.status_code == 409 and b.get("error") == "already_reversed"))
        elif k == "bet_limit":
            r = c.set_bet_limit(s.user, d["limit"], currency=s.cur, idem=d["key"])
            self.ok(s, r, r.status_code == 200 and D(str(self.body(r).get("bet_limit"))) == D(d["limit"]))
        elif k == "debit_refused":
            r = c.debit(s.user, d["amount"], reference="withdrawal", currency=s.cur, idem=d["key"])
            self.ok(s, r, r.status_code == 422 and self.body(r).get("error") == "insufficient_funds")
        elif k == "invalid_amount":
            r = c.debit(s.user, "0", reference="withdrawal", currency=s.cur, idem=d["key"])
            self.ok(s, r, r.status_code == 422 and self.body(r).get("error") == "invalid_amount")
        elif k == "session":
            self.launch(s)
        elif k in ("gp_bet", "gp_win", "gp_refund", "gp_refused"):
            self.gameplay(s)
        elif k in ("cb_bet", "cb_win"):
            r = self.callback("bet" if k == "cb_bet" else "win", s, {"game_id": GAME, "amount": d["amount"]})
            b = self.body(r)
            self.ok(s, r, r.status_code == 200 and b.get("status") == "ok" and self.bal_ok(s, b))
        elif k == "cb_rollback":
            r = self.callback("rollback", s, {})
            b = self.body(r)
            self.ok(s, r, r.status_code == 200 and b.get("status") == "ok" and self.bal_ok(s, b))
        elif k == "cb_refused":
            r = self.callback("bet", s, {"game_id": GAME, "amount": d["amount"]})
            self.ok(s, r, r.status_code == 200 and self.body(r).get("code") == "insufficient_funds")
        elif k in ("cb_badsig", "cb_nosig"):
            body = {"player_id": s.user, "currency": "USDT", "round_id": "rx", "transaction_id": d["key"], "game_id": GAME, "amount": "1"}
            if k == "cb_badsig":
                r = c.provider_callback("bet", body, provider_id=PROVIDER, private_pem=self.priv, idem=d["key"], signature="AAAA")
                self.ok(s, r, r.status_code == 401 and self.body(r).get("code") == "INVALID_SIGNATURE")
            else:
                from harness.client import dumps_body
                r = c.request("POST", "/api/wallet/bet", raw=dumps_body(body), idem=d["key"], headers={"x-tenant-id": self.tenant, "x-provider-id": PROVIDER})
                self.ok(s, r, r.status_code == 401 and self.body(r).get("code") == "MISSING_SIGNATURE")
        elif k == "r2_reserve":
            r = self.r2(s, "withdrawal_reserve", d["net"], d["fee"])
            self.ok(s, r, r.status_code == 200 and self.body(r).get("status") == "committed")
        elif k in ("r2_settle", "r2_release"):
            r = self.r2(s, "withdrawal_" + k[3:])
            self.ok(s, r, r.status_code == 200 and self.body(r).get("status") == "committed")
        elif k == "r2_dup":
            r = self.r2(s, "withdrawal_reserve", d["net"], d["fee"], key=d["key"])
            b = self.body(r)
            self.ok(s, r, r.status_code == 200 and b.get("status") == "rejected" and b.get("error_code") == "operation_already_reserved")
        elif k == "r2_nohold":
            r = self.r2(s, d["cmd"])
            b = self.body(r)
            self.ok(s, r, r.status_code == 200 and b.get("status") == "rejected" and b.get("error_code") == "hold_not_found")
        elif k == "r2_big":
            r = self.r2(s, "withdrawal_reserve", d["net"], "0.25")
            b = self.body(r)
            self.ok(s, r, r.status_code == 200 and b.get("status") == "rejected" and b.get("error_code") == "insufficient_funds")
        elif k == "r2_nobody":
            r = self.r2(s, "withdrawal_reserve", "1", "0.25")
            b = self.body(r)
            self.ok(s, r, r.status_code == 200 and b.get("status") == "rejected" and b.get("error_code") == "wallet_not_found")
        else:
            raise ValueError(f"unknown step kind {k}")

    def launch(self, s):
        c, cur = self.c, s.cur
        if cur not in self.policy:
            r = c.gameplay_sources(s.user, GAME, GAMEPLAY_PROVIDER, ENV, cur)
            self.policy[cur] = self.body(r)
        pol = self.policy[cur]
        wid = self.wallet_id[(s.user, cur)]
        r = c.launch_session(s.user, wid, GAME, GAMEPLAY_PROVIDER, pol.get("policy_version"), pol.get("policy_hash"), s.data["launch"],
                             environment=ENV, currency=cur, operations=("launch_session",))
        b = self.body(r)
        sid = b.get("session_id")
        if r.status_code not in (200, 201) or not sid:  # 201 first time; 200 when the same launch attempt is replayed (a retry after a lost answer)
            return self.bad(s, r, "launch")
        r = c.gameplay_post(f"/sessions/{sid}/bind", s.user, GAMEPLAY_PROVIDER, ("bind_session",),
                            {"provider_session_id": f"PS-{s.data['bind']}", "provider_id": GAMEPLAY_PROVIDER, "game_id": GAME}, s.data["bind"])
        if r.status_code == 200 and self.body(r).get("status") == "active":
            self.session[(s.user, cur)] = sid
        else:
            self.bad(s, r, "bind")

    def gameplay(self, s):
        d, sid = s.data, self.session.get((s.user, s.cur))
        if not sid:
            return self.bad(s, type("R", (), {"status_code": 0, "text": ""})(), "no session")
        ops = ("place_bet", "record_win", "refund_bet")
        path = {"gp_bet": "bets", "gp_refused": "bets", "gp_win": "wins", "gp_refund": "refunds"}[s.kind]
        body = {"round_id": d["round"], "provider_transaction_id": d["ptx"]}
        if s.kind == "gp_refund":
            body["original_provider_transaction_id"] = d["orig"]
        else:
            body["amount"] = d["amount"]
        r = self.c.gameplay_post(f"/sessions/{sid}/{path}", s.user, GAMEPLAY_PROVIDER, ops, body, d["key"])
        b = self.body(r)
        if s.kind == "gp_refused":
            self.ok(s, r, r.status_code == 422 and b.get("error") == "insufficient_funds")
        else:
            self.ok(s, r, r.status_code == 200 and b.get("outcome") in ("committed", "settled") and self.bal_ok(s, b))


def publish_policy(cfg, c) -> str:
    """Policy version 2 for the demo scope: the four currencies for the demo game and provider (version 1 from `stack/demo.sh up` covers USDT only)."""
    sys.path.insert(0, str(ROOT / "stack"))
    import publish_policy as pp
    pub = pp.build_publication(cfg.tenant_id, cfg.brand_id, POLICY_VERSION, "USDT", GAME, GAMEPLAY_PROVIDER, ENV)
    pol, names = pub["policy"], list(CURRENCIES)
    pol["currencyPolicy"] = {"allowedGameplayCurrencies": names, "defaultGameplayCurrency": "USDT"}
    pol["sourceCash"]["gameplayCurrencies"] = [{"currency": n, "enabled": True} for n in names]
    sup = pol["sourceCash"]["providerCurrencySupport"][0]
    pol["sourceCash"]["providerCurrencySupport"] = [{**sup, "currency": n, "revision": "demo-support-1"} for n in names]
    pub["policyHash"] = pp.policy_hash(cfg.tenant_id, cfg.brand_id, pub)
    if not pp.publish(pub):
        raise SystemExit("demo_seed: the policy event was not routed (is the demo stand up?)")
    ok, msg = pp.wait_applied(cfg, POLICY_VERSION, 30)
    if not ok and "stale" not in msg:
        raise SystemExit(f"demo_seed: policy not applied: {msg}")
    pol_read = c.gameplay_sources("demo_user_0001", GAME, GAMEPLAY_PROVIDER, ENV, "USDT").json()
    if pol_read.get("policy_hash") != pub["policyHash"]:
        raise SystemExit("demo_seed: the active policy is not the one published here")
    return pub["policyHash"]


def preflight(c, cfg) -> bytes:
    """Provider scope declared on the wallet, credential registered with a fresh in-memory key. Returns the private PEM."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    c.deactivate_provider(PROVIDER)
    r = c.register_provider(PROVIDER, pub, ["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"])
    if r.status_code != 201:
        raise SystemExit(f"demo_seed: provider credential not registered: HTTP {r.status_code} {r.text[:120]}")
    probe = c.provider_callback("bet", {"player_id": "demo_user_0000", "currency": "USDT", "round_id": "probe", "transaction_id": "probe", "game_id": GAME, "amount": "1"},
                                provider_id=PROVIDER, private_pem=priv, idem="demo-preflight-probe")
    if probe.status_code == 403 and "provider_ingress_scope_unknown" in probe.text:
        raise SystemExit("demo_seed: the demo wallet declares no provider scope; restart the stand with WALLET_PROVIDER_INGRESS_JSON="
                         f"'[{{\"tenant_id\":\"{DEMO_TENANT}\",\"provider_id\":\"{PROVIDER}\",\"mode\":\"direct\"}}]' stack/demo.sh up")
    return priv


def build_manifest(seed, scale, batch, tally, final_real, runner) -> dict:
    exp = expected_from(tally, final_real)
    return {
        "schema": "demo-manifest-v1",
        "stand": {"project": DEMO_PROJECT, "tenant_id": DEMO_TENANT, "brand_id": DEMO_BRAND, "user_ids": "demo_user_NNNN", "currencies": list(CURRENCIES)},
        "parameters": {"seed": seed, "scale": scale, "batch": batch, "gameplay_policy_version": POLICY_VERSION, "game": GAME, "provider": PROVIDER},
        "expected": exp,
        "classification": {
            "operation": "one row of: transaction_events (money events), wallet_operation_results of withdrawal_* commands (R2), security_events signature_rejected (refused callbacks)",
            "normal": "events that are not refund/reverse/rollback/mny07/bet_limit_change, plus committed R2 reserve and release",
            "reversed": "refund = credit event with reference refund; rollback = reverse event with reference rollback (provider callback); reverse = reverse event with reference reverse (API)",
            "suspicious_known": {"mny07_precision": "credit/debit with more fractional digits than ref_currencies.decimals (amount mod 10^(18-decimals) <> 0)",
                                 "bet_limit_change": "transaction_events.type = bet_limit_change (balance columns hold limit values)",
                                 "r2_settle": "wallet_operation_results withdrawal_settle committed (ledger_journals.journal_type = settlement moves real_balance without an event)",
                                 "reverse_without_journal": "reverse event with no ledger_journals row whose source_event_id is the event (CBK-05, MNY-05)"},
            "suspicious_new": "INV-02/INV-03 violation with NO confirmed cause: the zero-expectation rows of rill/models/lab_invariants.yaml for the demo tenant",
            "rejected": "wallet_operation_results status rejected by error_code; refused callbacks (security_events signature_rejected) are unattributed to a currency and counted once in the USDT total",
            "overlap_reversed_suspicious": "reverse events without journal are counted in both reversed and suspicious_known",
        },
        "not_possible_through_the_api": {"frozen_wallets": "the wallet has no route that freezes a wallet; frozen is 0 for the demo tenant (the only frozen wallet in a stand is the wallet's own dev seed of another tenant)"},
        "timestamps": "the wallet stamps rows with server time: all rows carry the seeding time, not a 30 day spread",
    }


def exists_already(c) -> bool:
    return c.get_wallet(uid(1), "USDT").status_code == 200


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=20261126)
    ap.add_argument("--scale", type=float, default=DEFAULT_SCALE, help="quota multiplier: 0.24 (default) is about 5 thousand operations, 1.0 about 20 thousand")
    ap.add_argument("--append", action="store_true", help="add a new batch to a stand that already holds demo data")
    ap.add_argument("--batch", type=int, default=1, help="batch number, 1 for a fresh stand; with --append 2 or more")
    ap.add_argument("--manifest", type=Path, default=None, help="the FIRST manifest (default demo/manifest.json); appended batches are written beside it as manifest.batchN.json")
    ap.add_argument("--verify-only", action="store_true", help="compare the existing manifest with the database and exit")
    a = ap.parse_args(argv)
    check_target(dict(os.environ))
    if a.append and a.batch < 2:
        ap.error("--append needs --batch 2 or more")
    if not a.append and a.batch != 1:
        ap.error("--batch above 1 needs --append")
    first, manifest_path = manifest_locations(a.manifest, a.append, a.batch)
    sys.path.insert(0, str(ROOT))
    from harness import db, settings
    from harness.client import Client
    cfg = settings.load()
    if not cfg.database_url:
        raise SystemExit("demo_seed: E2E_DATABASE_URL (the read-only demo database) is required for the verification")
    conn = db.connect(cfg.database_url)
    c = Client(cfg)
    if a.verify_only:  # the whole tenant: the first manifest and every batch manifest beside it
        return report_compare(cumulative_expected(batch_manifests(first)), expected_from_db(conn, cfg.tenant_id, cfg.brand_id))
    if a.append and not first.exists():
        raise SystemExit(f"demo_seed: --append needs the first manifest {first} (the verification sums every batch)")
    if exists_already(c) and not a.append:
        raise SystemExit("demo_seed: the demo stand already holds demo data (demo_user_0001): use --append --batch N, or `stack/demo.sh down --wipe` for a fresh stand")
    priv = preflight(c, cfg)
    publish_policy(cfg, c)
    plan, final_real = make_plan(a.seed, a.scale, a.batch)
    print(f"demo_seed: {len(plan)} requests planned (seed {a.seed}, scale {a.scale}, batch {a.batch})", flush=True)
    run = Runner(c, priv, cfg.tenant_id)
    for i, step in enumerate(plan, 1):
        run.run(step)
        if i % 1000 == 0:
            print(f"demo_seed: {i}/{len(plan)} requests, {len(run.unexpected)} unexpected", flush=True)
    manifest = build_manifest(a.seed, a.scale, a.batch, run.tally, final_real, run)
    manifest["expected"]["api_only_refusals"] = {k[1]: v for k, v in sorted(run.tally.items()) if k[0] == "api"}
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"demo_seed: manifest written to {manifest_path}")
    if run.unexpected:
        print(f"demo_seed: FAIL {len(run.unexpected)} unexpected answers, first 10:", file=sys.stderr)
        for u in run.unexpected[:10]:
            print("  ", json.dumps(u), file=sys.stderr)
    # the database queries count the whole tenant, so an appended batch is verified against the sum of all batch manifests
    expected = cumulative_expected(batch_manifests(first)) if a.append else manifest["expected"]
    code = report_compare(expected, expected_from_db(conn, cfg.tenant_id, cfg.brand_id))
    return 1 if run.unexpected else code


def report_compare(expected: dict, db_side: dict) -> int:
    diffs = compare(expected, db_side)
    print("demo_seed: manifest vs database: " + ("EQUAL" if not diffs else f"{len(diffs)} DIFFERENCES"))
    for d in diffs:
        print("  ", d)
    print(f"demo_seed: suspicious_new (INV-02/03 without a confirmed cause) in the database: {db_side.get('_suspicious_new_total')}")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
