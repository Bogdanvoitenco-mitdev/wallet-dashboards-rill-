#!/usr/bin/env python3
"""INV journey: INV-01..INV-05, the cross-cutting invariants over the WHOLE lab database.

Cards: journeys/CATALOG.md (approved 2026-11-24, D-W04, amendments A and F). Run alone:
`uv run python journeys/inv/01-invariants/journey.py [--force-fail <check_no>]`; `journeys/run_all.py` always runs it LAST,
with the run id of the run, so INV-05 can read that run's model file.

INV-01..04 are read-only SQL in exact `numeric` that return violation COUNTS per tenant and currency (every query is
the card's, with the tenant and currency added to the select list); a violation is a FAIL that lists its rows (wallet
or event ids, amounts) and is never adapted away (D-W19). INV-02 and INV-03 are the design's literal invariants over
ALL event types: they are expected to FAIL on a lab that has run R2 settles or bet_limit_change events until the
wallet owner decides.

KNOWN (ANSWER-6, D-W19) is bound to the CHECK and its CAUSE, never to a row count: INV-02 and INV-03 are KNOWN only when
EVERY violating row matches a confirmed cause (a `bet_limit_change` event, whose balance columns hold limit values, or an
R2 settle that moves real_balance without an event row); the queries stay the literal ones, the cause is an additional
classification and every violating row stays in the evidence with its cause. A row that matches no cause keeps the check
FAIL. Violation counts depend on the run (each WAL-05 run adds bet_limit_change events) and are reported, never pinned.

INV-05 reads `<results dir>/<run id>.model.jsonl` (harness/model_totals.py, written by the WAL, MNY, GPL and CBK
journeys from their own Decimal models), reads every wallet of it through the API (matrix-api, HTTP 200 pinned) and
checks `D - real_balance = S - W - F + X + T` per wallet and over the sums, all in `Decimal` with 100 digits (no rounding,
a 10^-18 difference is a difference). It also lists from the database (read-only) every `e2e_(wal|mny|gpl|cbk|wdr)_*`
wallet created since the run started, of the categories that ran, and FAILS if one is missing from the model file (a
forgotten writer call). `run_all.py` names the categories of the run in E2E_RUN_CATEGORIES; INV-05 then reconciles only
those categories' wallets, and a run of categories without model totals (hlt, aut) skips INV-05 with a NOTE. Run standalone (no run id, so no model file
of that run) INV-05 FAILS clearly: it never passes vacuously. A missing wallet, a malformed or duplicate model row and
an empty model file are FAILs too.
"""

import json
import os
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault(
    "WALLET_DIR",
    "/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab",
)

from harness import db, model_totals, settings
from harness.client import Client
from harness.evidence import Evidence

D = Decimal
SHOW = 200  # rows listed per violation check (the count is always the full count)

# -- INV-01: the card's queries (tenant and currency are in the select list) -----------------------------------------
INV01_COUNT = ("select tenant_id, currency, count(*) from wallets where real_balance < 0 or locked_balance < 0 or locked_balance > real_balance "
               "group by 1, 2 order by 1, 2")
INV01_ROWS = ("select tenant_id, currency, id::text, real_balance, locked_balance from wallets where real_balance < 0 or locked_balance < 0 "
              "or locked_balance > real_balance order by 1, 2, 3")
INV01_EVENT_COUNT = "select tenant_id, currency, count(*) from transaction_events where balance_before < 0 or balance_after < 0 group by 1, 2 order by 1, 2"
INV01_EVENT_ROWS = ("select tenant_id, currency, id::text, wallet_id::text, type, balance_before, balance_after from transaction_events "
                    "where balance_before < 0 or balance_after < 0 order by 1, 2, 3")
# -- INV-02: every wallet with at least one event of any type, no exclusion ------------------------------------------
INV02_WHERE = ("from wallets w where exists (select 1 from transaction_events e where e.wallet_id = w.id) and w.real_balance <> "
               "(select e.balance_after from transaction_events e where e.wallet_id = w.id order by e.inserted_at desc, e.id desc limit 1)")
INV02_COUNT = f"select tenant_id, currency, count(*) from (select w.id, w.tenant_id, w.currency, w.real_balance {INV02_WHERE}) v group by 1, 2 order by 1, 2"
INV02_ROWS = ("select w.tenant_id, w.currency, w.id::text, w.real_balance, "
              "(select e.type from transaction_events e where e.wallet_id = w.id order by e.inserted_at desc, e.id desc limit 1), "
              "(select e.balance_after from transaction_events e where e.wallet_id = w.id order by e.inserted_at desc, e.id desc limit 1) "
              f"{INV02_WHERE} order by 1, 2, 3")
# -- INV-03: every event starts where the previous one of its wallet ended -------------------------------------------
INV03_INNER = ("select e.tenant_id, e.currency, e.wallet_id, e.id, e.type, e.balance_before, "
               "lag(e.balance_after) over (partition by e.wallet_id order by e.inserted_at, e.id) as prev from transaction_events e")
INV03_COUNT = f"select x.tenant_id, x.currency, count(*) from ({INV03_INNER}) x where x.prev is not null and x.balance_before <> x.prev group by 1, 2 order by 1, 2"
INV03_ROWS = (f"select x.tenant_id, x.currency, x.wallet_id::text, x.id::text, x.type, x.balance_before, x.prev from ({INV03_INNER}) x "
              "where x.prev is not null and x.balance_before <> x.prev order by 1, 2, 3, 4")
# -- INV-04: every journal balanced, none without postings ----------------------------------------------------------
INV04_UNBAL = ("select tenant_id, journal_id::text as journal_id, currency, sum(case when side = 'debit' then amount else 0 end) as d, "
               "sum(case when side = 'credit' then amount else 0 end) as c from ledger_postings group by tenant_id, journal_id, currency "
               "having sum(case when side = 'debit' then amount else 0 end) <> sum(case when side = 'credit' then amount else 0 end)")
INV04_UNBAL_COUNT = f"select tenant_id, currency, count(*) from ({INV04_UNBAL}) u group by 1, 2 order by 1, 2"
INV04_UNBAL_ROWS = f"select tenant_id, currency, journal_id, d, c from ({INV04_UNBAL}) u order by 1, 2, 3"
INV04_EMPTY = "from ledger_journals j where not exists (select 1 from ledger_postings p where p.journal_id = j.id)"
INV04_EMPTY_COUNT = f"select j.tenant_id, j.currency, count(*) {INV04_EMPTY} group by 1, 2 order by 1, 2"
INV04_EMPTY_ROWS = f"select j.tenant_id, j.currency, j.id::text, j.journal_type, j.source_event_id::text {INV04_EMPTY} order by 1, 2, 3"
TOTALS = "select (select count(*) from wallets), (select count(*) from transaction_events), (select count(*) from ledger_journals), (select count(*) from ledger_postings)"

# -- classification of the violating rows of INV-02 / INV-03 (additional; the literal queries above still decide) --------
SETTLE_AFTER = ("coalesce((select sum(p.amount) from ledger_journals j join ledger_postings p on p.journal_id = j.id where j.wallet_id = {w} "
                "and j.journal_type = 'settlement' and p.side = 'debit' and {lo} and {hi}), 0)")
INV02_CLASS = ("select w.tenant_id, w.currency, w.id::text, w.real_balance, n.type, n.balance_after, coalesce(b.balance_after, 0), "
               + SETTLE_AFTER.format(w="w.id", lo="(b.inserted_at is null or j.inserted_at > b.inserted_at)", hi="true") + " "
               "from wallets w join lateral (select e.type, e.balance_after from transaction_events e where e.wallet_id = w.id order by e.inserted_at desc, e.id desc limit 1) n on true "
               "left join lateral (select e.balance_after, e.inserted_at from transaction_events e where e.wallet_id = w.id and e.type <> 'bet_limit_change' "
               "order by e.inserted_at desc, e.id desc limit 1) b on true where w.real_balance <> n.balance_after order by 1, 2, 3")
INV03_CLASS = ("select x.tenant_id, x.currency, x.wallet_id::text, x.id::text, x.type, x.balance_before, x.prev, x.prev_type, coalesce(b.balance_after, 0), "
               + SETTLE_AFTER.format(w="x.wallet_id", lo="(b.inserted_at is null or j.inserted_at > b.inserted_at)", hi="j.inserted_at < x.at") + " "
               "from (select e.tenant_id, e.currency, e.wallet_id, e.id, e.type, e.balance_before, e.inserted_at as at, "
               "lag(e.balance_after) over w as prev, lag(e.type) over w as prev_type from transaction_events e "
               "window w as (partition by e.wallet_id order by e.inserted_at, e.id)) x "
               "left join lateral (select e.balance_after, e.inserted_at from transaction_events e where e.wallet_id = x.wallet_id and e.type <> 'bet_limit_change' "
               "and (e.inserted_at, e.id) < (x.at, x.id) order by e.inserted_at desc, e.id desc limit 1) b on true "
               "where x.prev is not null and x.balance_before <> x.prev order by 1, 2, 3, 4")
# where a cause can show in the invariant, among the wallets of THIS run (%s = their ids as text): INV-02 a wallet whose newest event is a
# bet_limit_change, or a settlement after its newest event; INV-03 a bet_limit_change event with another event on the wallet, or a settlement
# followed by a later event
EXERCISED = {
    "INV-02": {
        "bet_limit_change": ("select count(*) from wallets w where w.id::text = any(%s) and (select e.type from transaction_events e where e.wallet_id = w.id "
                             "order by e.inserted_at desc, e.id desc limit 1) = 'bet_limit_change'"),
        "r2_settle": ("select count(*) from ledger_journals j where j.wallet_id::text = any(%s) and j.journal_type = 'settlement' "
                      "and not exists (select 1 from transaction_events e where e.wallet_id = j.wallet_id and e.inserted_at > j.inserted_at)"),
    },
    "INV-03": {
        "bet_limit_change": ("select count(*) from transaction_events e where e.wallet_id::text = any(%s) and e.type = 'bet_limit_change' "
                             "and exists (select 1 from transaction_events o where o.wallet_id = e.wallet_id and o.id <> e.id)"),
        "r2_settle": ("select count(*) from ledger_journals j where j.wallet_id::text = any(%s) and j.journal_type = 'settlement' "
                      "and exists (select 1 from transaction_events e where e.wallet_id = j.wallet_id and e.inserted_at > j.inserted_at)"),
    },
}
RUN_WALLETS_SQL = ("select id::text from wallets where user_id ~ %s and tenant_id = %s and brand_id = %s and inserted_at >= %s")
LIMIT = "bet_limit_change"
INV02_03_REF = "confirmed by Bogdan Voitenco, 2026-11-24, control/s2/ANSWER-6.md"
INV05_REF = "confirmed by Bogdan Voitenco, 2026-11-24, control/s2/ANSWER-2.md (MNY-07); INV-05 consequence per control/s2/ANSWER-6.md"
MNY07_EXTRA = Decimal("1.1234567")  # the 7-decimal credit of MNY-07 that the wallet wrongly accepts
MODELLED = ("wal", "mny", "gpl", "cbk", "wdr")  # categories whose journeys write model totals
PREFIX_SQL = "select user_id, currency from wallets where user_id ~ %s and tenant_id = %s and brand_id = %s and inserted_at >= %s order by 1, 2"

REQUIRED = ("category", "journey", "user_id", "currency", *model_totals.FIELDS)


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return Path(root) / HERE.parent.name / HERE.name / "evidence" if root else HERE / "evidence"


def parse_model(text: str):
    """Model file text -> (rows, errors). A row is valid only with every field, string totals that are finite non-negative decimals."""
    rows, errors, seen = [], [], set()
    for n, line in enumerate(text.splitlines(), 1):
        try:
            r = json.loads(line)
            if not isinstance(r, dict) or set(r) != set(REQUIRED):
                raise ValueError(f"fields {sorted(r) if isinstance(r, dict) else type(r).__name__} are not {sorted(REQUIRED)}")
            if not all(isinstance(r[k], str) and r[k] for k in REQUIRED[:4]):
                raise ValueError("category, journey, user_id and currency must be non-empty strings")
            tot = {}
            for k in model_totals.FIELDS:
                if not isinstance(r[k], str):
                    raise TypeError(f"{k} is not a decimal string")
                tot[k] = D(r[k])
                if not tot[k].is_finite() or tot[k] < 0:
                    raise ValueError(f"{k} is not a finite non-negative decimal")
            key = (r["user_id"], r["currency"])
            if key in seen:
                raise ValueError(f"wallet {key} appears twice")
            seen.add(key)
            rows.append({**r, **tot})
        except (ValueError, TypeError, InvalidOperation) as exc:
            errors.append(f"line {n}: {exc}")
    return rows, errors


def cause02(r):
    """INV-02 row (tenant, currency, wallet, real, newest type, newest balance_after, base balance_after, settle gross after base)
    -> the confirmed cause, or None. The wallet's real_balance must equal the balance after its last REAL money event minus the
    R2 settles after it, and the mismatch must come from a bet_limit_change newest event or from such a settle."""
    with model_totals.precise():
        _t, _c, _w, real, newest, _after, base, settle = r
        if real != base - settle:
            return None
        limit, settled = newest == LIMIT, settle > 0
    return "bet_limit_change + r2_settle" if limit and settled else "bet_limit_change" if limit else "r2_settle" if settled else None


def cause03(r):
    """INV-03 row (tenant, currency, wallet, event, type, before, prev after, prev type, base balance_after, settle gross between)
    -> the confirmed cause, or None. A bet_limit_change event carries limit values in its balance columns; an event after a
    limit change or an R2 settle must start at the last real money balance minus the settles."""
    with model_totals.precise():
        _t, _c, _w, _e, typ, before, _prev, prev_type, base, settle = r
        if typ == LIMIT:
            return "bet_limit_change event"
        if before != base - settle:
            return None
        limit, settled = prev_type == LIMIT, settle > 0
    return "after bet_limit_change + r2_settle" if limit and settled else "after bet_limit_change" if limit else "after r2_settle" if settled else None


def is_mny07(row):
    """The MNY-07 wallet of a model: category MNY, journey 01-money-movement, USDT, user id e2e_mny_*_7."""
    return (row["category"] == "MNY" and row["journey"] == "01-money-movement" and row["currency"] == "USDT"
            and row["user_id"].startswith("e2e_mny_") and row["user_id"].endswith("_7"))


def classify05(row, bal):
    """A failing INV-05 wallet is MNY-07-caused only if it is the MNY-07 wallet of the model (category MNY, journey
    01-money-movement, e2e_mny_*_7, USDT: MNY-07 is a USDT card) and the wallet holds exactly the 7-decimal credit more than the model."""
    with model_totals.precise():
        diff = (row["D"] - bal) - (row["S"] - row["W"] - row["F"] + row["X"] + row["T"])
    mny07 = is_mny07(row)
    return ("MNY-07" if mny07 and diff == -MNY07_EXTRA else None), diff


CAUSES = ("bet_limit_change", "r2_settle")


def verdict_02_03(labels, in_run, exercised):
    """INV-02/INV-03 verdicts (ANSWER-6, ANSWER-9, design rule 7). `labels`: the cause label of every violating row (None = no confirmed
    cause), `in_run`: whether the row's wallet was created by THIS run, `exercised`: per cause, whether this run exercised it where it
    can violate the invariant. Returns (main, fixed): main is FAIL when any row matches no confirmed cause, KNOWN when there are
    violating rows (all with a confirmed cause, earlier runs reported as history), PASS with none; `fixed` lists the causes that were
    exercised in this run and none of THIS run's violating rows has them (FIXED rows). A cause that was not exercised is never FIXED."""
    if any(label is None for label in labels):
        return "FAIL", []
    main = "KNOWN" if labels else "PASS"
    fixed = [c for c in CAUSES if exercised.get(c) and not any(mine and c in label for label, mine in zip(labels, in_run, strict=True))]
    return main, fixed


def judge05(bad, other, statuses, mny07=False):
    """INV-05 per-wallet verdict: `bad` failing wallets, `other` those not caused by MNY-07, `statuses` unreadable wallets,
    `mny07` whether the run's model holds the MNY-07 USDT wallet. FIXED only when that wallet is in the model and every wallet,
    it included, reconciles (design rule 7); a clean run without it is an ordinary PASS."""
    if statuses:
        return "FAIL"
    return ("FIXED" if mny07 else "PASS") if not bad else "KNOWN" if not other else "FAIL"


def judge05_sum(diff, extra, per_wallet, statuses, wallets):
    """INV-05 aggregate verdict, derived from the per-wallet verdict: never FIXED on its own, FAIL whenever a wallet fails (an aggregate
    that nets to 0 through cancelling discrepancies is FAIL), KNOWN only for exactly the MNY-07 difference."""
    if not wallets or statuses or per_wallet == "FAIL":
        return "FAIL"
    if per_wallet == "KNOWN":
        return "KNOWN" if diff == extra else "FAIL"
    return "PASS" if diff == 0 else "FAIL"


def assess05(rows, real):
    """(failing wallets, aggregate difference, wallets failing for another cause than MNY-07, sum of the MNY-07 differences)."""
    bad, diff = reconcile(rows, real)
    other, extra = [], D(0)
    with model_totals.precise():
        for r in rows:
            bal = real.get((r["user_id"], r["currency"]))
            if bal is None:
                continue
            cause, d = classify05(r, bal)
            if d != 0 and cause is None:
                other.append(r)
            elif d != 0:
                extra += d
    return bad, diff, other, extra


def totals(rows):
    """Displayed totals, summed with 100 digits: 1e-18 beside 1e12 is shown exactly."""
    with model_totals.precise():
        return {k: str(sum((r[k] for r in rows), D(0))) for k in model_totals.FIELDS}


def missing_from_model(db_wallets, rows):
    """Wallets of the run's prefixes in the database that no model row covers."""
    have = {(r["user_id"], r["currency"]) for r in rows}
    return sorted(w for w in db_wallets if tuple(w) not in have)


def reconcile(rows, real):
    """rows: parsed model rows; real: {(user, currency): Decimal real_balance or None when the API has no such wallet}.
    Returns (failing wallet descriptions, sum difference). Everything exact in Decimal."""
    bad, lhs, rhs = [], D(0), D(0)
    with model_totals.precise():
        for r in rows:
            key = (r["user_id"], r["currency"])
            bal = real.get(key)
            if bal is None:
                bad.append(f"{key[0]} {key[1]} ({r['category']}/{r['journey']}): missing from the API")
                continue
            left = r["D"] - bal
            right = r["S"] - r["W"] - r["F"] + r["X"] + r["T"]
            lhs, rhs = lhs + left, rhs + right
            if left != right:
                bad.append(f"{key[0]} {key[1]} ({r['category']}/{r['journey']}): D {r['D']} - real_balance {bal} = {left} but S - W - F + X + T = {right}, difference {left - right}")
        return bad, lhs - rhs


class Journey:
    def __init__(self, ev: Evidence, c: Client, conn):
        self.ev, self.c, self.conn = ev, c, conn
        self.sc, self.n = None, 0

    def label(self, sc, text):
        if sc != self.sc:
            self.sc, self.n = sc, 0
        self.ev.scenario_id = sc
        self.n += 1
        return f"{sc} {self.n} {text}"

    def chk(self, sc, text, cond, obs=""):
        return self.ev.check(self.label(sc, text), cond, obs)

    @staticmethod
    def amt(v):
        if isinstance(v, int | D) and not isinstance(v, bool):
            with model_totals.precise():
                return format(db.from_storage(v).normalize(), "f")
        return str(v)

    def q(self, sql):
        return self.conn.execute(sql).fetchall()

    def run_wallet_ids(self):
        """Ids of the wallets this run's journeys created (the prefixes of the categories that ran, since the run started): the same
        window as the INV-05 wallet check. Empty when the window cannot be determined (then no cause counts as exercised)."""
        ran = os.environ.get("E2E_RUN_CATEGORIES")
        cats = [c for c in (ran.split(",") if ran is not None else MODELLED) if c in MODELLED]
        try:
            start = datetime.strptime(self.ev.run_id.split("-")[0], "%Y%m%dT%H%M%SZ")
        except ValueError:
            return []
        if not cats or self.conn is None:
            return []
        return [r[0] for r in self.conn.execute(RUN_WALLETS_SQL, (f"^e2e_({'|'.join(cats)})_", self.c.cfg.tenant_id, self.c.cfg.brand_id, start)).fetchall()]

    def viol(self, sc, text, count_sql, rows_sql, cls_sql=None, cause=None):
        """Violation counts per tenant and currency (SQL, exact numeric); any violation is listed with its rows."""
        counts = self.q(count_sql)
        total = sum(c for _t, _cur, c in counts)
        if not total and cls_sql is None:
            return self.chk(sc, f"{text}: no violation", True, "no violation")
        obs = f"violations per (tenant, currency): {[(t, cur, c) for t, cur, c in counts]} (the count depends on the run, it is never pinned)"
        if cls_sql is None:
            rows = self.q(rows_sql)
            shown = [tuple(self.amt(v) if isinstance(v, D) else v for v in r) for r in rows[:SHOW]]
            return self.chk(sc, f"{text}: violations", False, f"{obs}; rows (showing {len(shown)} of {len(rows)}): {shown}")
        rows = self.q(rows_sql) if total else []
        # the classification re-reads the same violating rows with their context; it must cover exactly the literal rows
        cls = self.q(cls_sql) if total else []
        i = 2 if sc == "INV-02" else 3
        if sorted(r[i] for r in rows) != sorted(r[i] for r in cls):
            return self.chk(sc, f"{text}: the cause classification covers exactly the violating rows", False, obs)
        labels = [cause(r) for r in cls]
        mine_ids = set(self.run_ids)
        in_run = [r[2] in mine_ids for r in cls]  # wallet id of the row (INV-02: the wallet, INV-03: the event's wallet)
        exercised = {c: bool(self.run_ids) and self.q_one(EXERCISED[sc][c], [self.run_ids]) > 0 for c in CAUSES}
        main, fixed = verdict_02_03(labels, in_run, exercised)
        tally = {}
        for label, mine in zip(labels, in_run, strict=True):
            key = ("this run" if mine else "earlier runs", label or "UNMATCHED")
            tally[key] = tally.get(key, 0) + 1
        listed = sorted(zip(labels, in_run, cls, strict=True), key=lambda x: (x[0] is not None, not x[1]))[:SHOW]
        shown = [("this run" if mine else "earlier run", label or "UNMATCHED", *[self.amt(v) if isinstance(v, D) else v for v in r]) for label, mine, r in listed]
        obs += (f"; causes by origin (earlier runs are history): {tally}; exercised in this run: {exercised}; rows (unmatched first, then this run; "
                f"showing {len(shown)} of {len(cls)}): {shown}")
        if main == "FAIL":
            self.chk(sc, f"{text}: a violating row matches no confirmed cause", False, obs)
        elif main == "KNOWN":
            self.ev.known(self.label(sc, f"{text}: every violating row matches a confirmed cause"), True, f"{obs} -- {INV02_03_REF}")
        else:
            self.chk(sc, f"{text}: no violation", True, obs)
        for c in fixed:  # design rule 7: exercised in this run and none of this run's rows violates: the confirmed behaviour is gone
            self.ev.known(self.label(sc, f"{text}: cause {c} was exercised in this run and none of this run's rows violates the invariant"), False,
                          f"exercised in this run: {exercised[c]}; this run's wallets: {len(mine_ids)} -- {INV02_03_REF}")
        return main != "FAIL"

    def q_one(self, sql, params):
        return self.conn.execute(sql, params).fetchone()[0]

    def run(self):
        if self.conn is None:
            self.chk("INV-01", "database session is read-only", False, "E2E_DATABASE_URL is not set: export it as in docs/LAB.md")
            self.chk("INV-01", "database is reachable and INV-01..04 can run", False, "no database")
        else:
            ro = self.conn.execute("show default_transaction_read_only").fetchone()[0]
            self.chk("INV-01", "database session is read-only", ro == "on", f"default_transaction_read_only={ro}")
            self.run_ids = self.run_wallet_ids()
            w, e, j, p = self.q(TOTALS)[0]
            self.chk("INV-01", "the checks do not run on an empty database: wallets, events, journals and postings all exist", min(w, e, j, p) > 0,
                     f"wallets={w} events={e} journals={j} postings={p}")
            self.viol("INV-01", "no wallet with a negative real or locked balance, or locked above real", INV01_COUNT, INV01_ROWS)
            self.viol("INV-01", "no event with a negative balance_before or balance_after", INV01_EVENT_COUNT, INV01_EVENT_ROWS)
            self.ev.note("violation counts depend on the run: every WAL-05 run adds bet_limit_change events, so INV-02/INV-03 counts grow; they are reported, never pinned")
            self.viol("INV-02", "every wallet with events has real_balance equal to the balance_after of its newest event (all event types)", INV02_COUNT, INV02_ROWS, INV02_CLASS, cause02)
            self.viol("INV-03", "every event starts where the previous event of its wallet ended (all event types)", INV03_COUNT, INV03_ROWS, INV03_CLASS, cause03)
            self.viol("INV-04", "every journal has equal debit and credit totals per currency", INV04_UNBAL_COUNT, INV04_UNBAL_ROWS)
            self.viol("INV-04", "no journal without postings", INV04_EMPTY_COUNT, INV04_EMPTY_ROWS)
        self.inv05()

    def inv05(self):
        sc = "INV-05"
        ran = os.environ.get("E2E_RUN_CATEGORIES")
        self.modelled = [c for c in (ran.split(",") if ran is not None else MODELLED) if c in MODELLED]
        if ran is not None and not self.modelled:
            self.ev.note(f"INV-05 skipped: the categories of this run ({ran}) write no model totals")
            return
        path = model_totals.model_path(self.ev)
        if not path.is_file():
            self.chk(sc, "the run's model file exists", False, f"{path} does not exist: INV-05 needs the model totals of the journeys of this run; run it through journeys/run_all.py (INV runs last), never alone")
            return
        rows, errors = parse_model(path.read_text())
        self.chk(sc, "every model row is well formed (all fields, decimal strings, no duplicate wallet)", not errors, "; ".join(errors[:20]) or f"{len(rows)} rows")
        self.chk(sc, "the model file holds at least one wallet", len(rows) > 0, f"{path.name}: {len(rows)} wallet rows")
        by_cat = {}
        for r in rows:
            by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
        self.ev.note(f"model wallets by category: {by_cat}")
        absent = [c for c in self.modelled if c.upper() not in by_cat]
        self.chk(sc, "every modelled category of this run wrote model totals", not absent, f"categories of the run: {self.modelled}; without model rows: {absent}")
        real, statuses = {}, []
        for r in rows:
            resp = self.c.get_wallet(r["user_id"], r["currency"])
            if resp.status_code != 200:
                statuses.append(f"{r['user_id']} {r['currency']}: HTTP {resp.status_code}")
                real[(r["user_id"], r["currency"])] = None
                continue
            b = json.loads(resp.text)
            try:
                real[(r["user_id"], r["currency"])] = D(b["real_balance"])
            except (KeyError, TypeError, InvalidOperation):
                statuses.append(f"{r['user_id']} {r['currency']}: no usable real_balance in {resp.text[:120]}")
                real[(r["user_id"], r["currency"])] = None
        self.chk(sc, f"every wallet of the model answers HTTP 200 with a real_balance ({len(rows)} reads)", not statuses, "; ".join(statuses[:20]) or "all 200")
        bad, diff, other, extra = assess05(rows, real)
        name = "per wallet D - real_balance = S - W - F + X + T, exactly"
        has07 = any(is_mny07(r) for r in rows)
        verdict = judge05(bad, other, statuses, has07)
        if verdict == "PASS":
            self.chk(sc, name, True, f"{len(rows)} wallets reconcile")
        elif verdict == "FIXED":
            self.ev.known(self.label(sc, f"{name}: every wallet reconciles, the MNY-07 wallet too"), False, f"{len(rows)} wallets reconcile -- {INV05_REF}")
        elif verdict == "KNOWN":
            self.ev.known(self.label(sc, f"{name}: every failing wallet is the MNY-07 wallet"), True, f"{'; '.join(bad)} -- {INV05_REF}")
        else:
            self.chk(sc, name, False, "; ".join(bad[:50]))
        tot = totals(rows)
        text = "over all wallets sum(D) - sum(real_balance) = sum(S) - sum(W) - sum(F) + sum(X) + sum(T), exactly (difference 0)"
        verdict = judge05_sum(diff, extra, judge05(bad, other, statuses, has07), statuses, rows)
        if verdict == "PASS":
            self.chk(sc, text, True, f"difference={diff} totals={tot}")
        elif verdict == "KNOWN":
            self.ev.known(self.label(sc, f"{text}: the difference is exactly the MNY-07 credit"), True, f"difference={diff} totals={tot} -- {INV05_REF}")
        else:
            self.chk(sc, text, False, f"difference={diff} totals={tot}")
        self.wallets_in_model(rows)

    def wallets_in_model(self, rows):
        """BR-01: every e2e_(wal|mny|gpl|cbk|wdr)_* wallet the database got since the run started is in the model file."""
        sc = "INV-05"
        try:
            start = datetime.strptime(self.ev.run_id.split("-")[0], "%Y%m%dT%H%M%SZ")
        except ValueError:
            self.chk(sc, "every e2e wallet created since the run started is in the model file", False, f"the run id {self.ev.run_id!r} carries no start time")
            return
        if self.conn is None:
            self.chk(sc, "every e2e wallet created since the run started is in the model file", False, "no database")
            return
        pattern = f"^e2e_({'|'.join(self.modelled)})_"
        got = self.conn.execute(PREFIX_SQL, (pattern, self.c.cfg.tenant_id, self.c.cfg.brand_id, start)).fetchall()
        miss = missing_from_model(got, rows)
        self.chk(sc, f"every {pattern[1:]}* wallet created since the run started ({start:%Y-%m-%d %H:%M:%S} UTC) is in the model file", bool(got) and not miss,
                 f"{len(got)} wallets in the database, {len(rows)} in the model; missing from the model: {miss[:30]}")


def selftest() -> None:
    """Regression probes on throw-away data (no wallet, no database): the precision, the INV-05 logic, the cause matching."""
    from harness.model_totals import precise
    zero = {"category": "X", "journey": "J", "user_id": "u", "currency": "USDT", "D": D(0), "S": D(0), "W": D(0), "F": D(0), "X": D(0), "T": D(0)}
    row = lambda **k: [{**zero, **k}]
    with precise():
        big, tiny = D(10) ** 12, D("0.000000000000000001")
        both = big + tiny
    bad, diff = reconcile(row(D=big, S=big, W=tiny), {("u", "USDT"): D(0)})
    assert bad and diff == tiny, (bad, diff)  # 1e-18 next to 10^12 must not vanish (the default 28-digit context loses it)
    assert reconcile(row(D=big, S=big), {("u", "USDT"): D(0)}) == ([], 0)
    assert reconcile(row(D=D(100), S=D(10)), {("u", "USDT"): D("90.000000000000000001")})[0], "off by 1e-18 passed"
    assert reconcile(row(D=D(1)), {("u", "USDT"): None})[0], "missing wallet passed"
    class Ev:
        category, journey, run_id = "T", "j", "r"
    import tempfile
    from pathlib import Path as P
    with tempfile.TemporaryDirectory() as tmp:
        Ev.results_dir = P(tmp)
        model_totals.record_rows(Ev, "u", "USDT", [("credit", tiny, k * tiny, (k + 1) * tiny, "deposit") for k in range(3)])  # 3 x 1e-18
        model_totals.record_rows(Ev, "w", "USDT", [("credit", big, 0, big, "deposit"), ("credit", tiny, big, both, "deposit")])
        rows, errs = parse_model(model_totals.model_path(Ev).read_text())
        assert not errs and [r["D"] for r in rows] == [3 * tiny, both] and str(both) == str(rows[1]["D"]), rows
    # the cause matching: matched-only rows are KNOWN, an unmatched row stays FAIL, a corrupt balance is never excused
    assert cause02(("t", "c", "w", D(199), "credit", D(300), D(300), D(100))) is None  # real is not base - settle
    assert cause02(("t", "c", "w", D(200), "credit", D(300), D(300), D(100))) == "r2_settle"
    assert cause02(("t", "c", "w", D(5), "bet_limit_change", D(0), D(5), D(0))) == "bet_limit_change"
    assert cause02(("t", "c", "w", D(5), "debit", D(4), D(4), D(0))) is None  # a plain mismatch, no cause
    assert cause03(("t", "c", "w", "e", "bet_limit_change", D(0), D(100), "credit", D(100), D(0))) == "bet_limit_change event"
    assert cause03(("t", "c", "w", "e", "debit", D(100), D(10), "bet_limit_change", D(100), D(0))) == "after bet_limit_change"
    assert cause03(("t", "c", "w", "e", "credit", D("199.75"), D(300), "credit", D(300), D("100.25"))) == "after r2_settle"
    assert cause03(("t", "c", "w", "e", "debit", D(99), D(100), "credit", D(100), D(0))) is None  # a plain chain break
    assert cause03(("t", "c", "w", "e", "debit", D(98), D(10), "bet_limit_change", D(100), D(0))) is None  # after a limit change but not at the real balance
    m7 = {**zero, "category": "MNY", "journey": "01-money-movement", "user_id": "e2e_mny_ab_7", "D": D("1.123456")}
    assert classify05(m7, D("2.2469127"))[0] == "MNY-07"
    assert classify05(m7, D("2.2469128"))[0] is None, "a different difference was excused"
    assert classify05({**m7, "user_id": "e2e_mny_ab_6"}, D("2.2469127"))[0] is None, "another wallet was excused"
    assert classify05({**m7, "category": "WAL"}, D("2.2469127"))[0] is None
    usdc = {**m7, "currency": "USDC"}
    assert classify05(usdc, D("2.2469127"))[0] is None, "a USDC wallet with the MNY-07 suffix and difference was excused"
    assert classify05(m7, D("2.2469127"))[0] == "MNY-07"
    none_ex, ex_limit = {"bet_limit_change": False, "r2_settle": False}, {"bet_limit_change": True, "r2_settle": False}
    # INV-02/INV-03 (ANSWER-9): (a) clean, cause not exercised -> PASS, never FIXED
    assert verdict_02_03([], [], none_ex) == ("PASS", []), "a clean run without the cause must be PASS"
    # (c) cause exercised in this run and none of its rows violates -> PASS plus a FIXED for that cause only
    assert verdict_02_03([], [], ex_limit) == ("PASS", ["bet_limit_change"])
    # (d) cause exercised and violating (this run) -> KNOWN, no FIXED for it
    assert verdict_02_03(["bet_limit_change event"], [True], ex_limit) == ("KNOWN", [])
    # earlier runs' violations are history: KNOWN, and the cause exercised cleanly in this run is still FIXED
    assert verdict_02_03(["bet_limit_change event"], [False], ex_limit) == ("KNOWN", ["bet_limit_change"])
    # a cause that was not exercised is never FIXED, even with history rows of another cause
    assert verdict_02_03(["r2_settle"], [False], ex_limit) == ("KNOWN", ["bet_limit_change"])
    assert verdict_02_03(["after bet_limit_change + r2_settle"], [True], {"bet_limit_change": True, "r2_settle": True}) == ("KNOWN", [])
    # an unmatched violating row is FAIL and never FIXED
    assert verdict_02_03(["bet_limit_change event", None], [True, False], ex_limit) == ("FAIL", [])
    # INV-05
    assert judge05(["w"], [], [], True) == "KNOWN" and judge05(["w"], ["x"], [], True) == "FAIL" and judge05([], [], ["unreadable"], True) == "FAIL"
    clean = row(D=D(10), S=D(10))  # a clean model WITHOUT any MNY wallet (wal, gpl, cbk, hlt, aut runs)
    assert not any(is_mny07(r) for r in clean)
    assert judge05([], [], [], False) == "PASS", "a clean model without MNY-07 must be PASS, never FIXED"
    assert judge05_sum(D(0), D(0), "PASS", [], clean) == "PASS"
    fixed = [{**m7, "D": D("1.123456")}]  # the MNY-07 USDT wallet in the model, reconciling (the wallet refuses 7 decimals)
    assert any(is_mny07(r) for r in fixed) and judge05([], [], [], True) == "FIXED"
    assert judge05_sum(D(0), D(0), "FIXED", [], fixed) == "PASS", "the aggregate is never FIXED on its own"
    assert classify05(m7, D("2.2469127"))[0] == "MNY-07" and judge05(["w"], [], [], True) == "KNOWN"  # the 1.1234567 difference
    assert judge05_sum(D("-1.1234567"), D("-1.1234567"), "KNOWN", [], row()) == "KNOWN"
    assert judge05_sum(D("-1.1234567"), D("-1.1234566"), "KNOWN", [], row()) == "FAIL" and judge05_sum(D(0), D(0), "PASS", [], []) == "FAIL"
    assert not is_mny07(usdc) and classify05(usdc, D("2.2469127"))[0] is None and judge05(["w"], ["w"], [], False) == "FAIL"  # the USDC lookalike
    assert classify05({**m7, "user_id": "e2e_mny_ab_6"}, D("2.2469127"))[0] is None and judge05(["w"], ["x"], [], True) == "FAIL"  # an unmatched failing wallet
    # (b) cancelling discrepancies: the MNY-07 wallet keeps its -1.1234567 and an unrelated wallet is +1.1234567 off: the aggregate nets to 0
    other_w = {**zero, "user_id": "e2e_wal_x_1", "category": "WAL", "journey": "01-wallet-lifecycle", "D": D("5")}
    real = {("e2e_mny_ab_7", "USDT"): D("2.2469127"), ("e2e_wal_x_1", "USDT"): D("3.8765433")}  # 5 - 3.8765433 = +1.1234567 against the model
    bad, diff, other, extra = assess05([m7, other_w], real)
    assert diff == 0 and len(bad) == 2 and len(other) == 1 and extra == D("-1.1234567"), (bad, diff, other, extra)
    per = judge05(bad, other, [], True)
    assert per == "FAIL" and judge05_sum(diff, extra, per, [], [m7, other_w]) == "FAIL", "cancelling discrepancies must FAIL, per wallet and aggregate"
    bad, diff, other, extra = assess05([m7], {("e2e_mny_ab_7", "USDT"): D("2.2469127")})
    per = judge05(bad, other, [], True)
    assert per == "KNOWN" and judge05_sum(diff, extra, per, [], [m7]) == "KNOWN"
    # displayed totals keep 1e-18 beside 1e12
    assert totals([{**zero, "D": big}, {**zero, "D": tiny}])["D"] == "1000000000000.000000000000000001", totals([{**zero, "D": big}, {**zero, "D": tiny}])
    assert missing_from_model([("a", "USDT"), ("b", "USDT")], row(user_id="a")) == [("b", "USDT")], "a forgotten writer call passed"
    print("selftest ok: precision, INV-02/03/05 verdicts (PASS, KNOWN, FIXED, FAIL), cancelling discrepancies, cause matching, forgotten-writer-call detection")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    ev = Evidence.from_argv("INV", "01-invariants", "INV-01", evidence_dir=evidence_dir(),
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
