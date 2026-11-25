#!/usr/bin/env python3
"""Regression probe of the Wallet invariants model (S3/T3 B1): rill/models/lab_invariants.yaml run on LITERAL data.

The model's own SQL is read from the yaml and run with its source tables (wallets, transaction_events, ledger_journals, ledger_postings)
shadowed by literal CTEs, as the read-only role rill_reader: SELECT only, nothing is written to the lab, the lab tables are not read.
Cases: a clean wallet; a plain balance mismatch and a chain break (must count as UNEXPECTED); the confirmed causes bet_limit_change and
r2_settle (must count as KNOWN gap); an R2 settle with a wrong balance (UNEXPECTED).
Needs E2E_DATABASE_URL (host, port, database name) and stack/keys/rill_reader.pw (or RILL_READER_PASSWORD). Exit 0 when every case matches.
"""

import os
import re
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[2]
T = "('2026-01-01 00:00:0{}')"


def model_sql() -> str:
    text = (ROOT / "rill/models/lab_invariants.yaml").read_text()
    sql = text.split("sql: |\n", 1)[1].split("\nrefresh:", 1)[0]
    return "\n".join(line.removeprefix("  ") for line in sql.splitlines())


def literal(name, cols, rows):
    """A CTE `name(cols)` of literal rows; typed even when empty."""
    types = dict(c.split(":") for c in cols)
    head = ", ".join(f"null::{t} as {c}" for c, t in types.items())
    if not rows:
        return f"{name} as (select {head} where false)"
    vals = ", ".join("(" + ", ".join(f"{v!r}::{t}" if isinstance(v, str) else f"{v}::{t}" for v, t in zip(r, types.values(), strict=True)) + ")" for r in rows)
    return f"{name} as (select * from (values {vals}) as v({', '.join(types)}))"


def run(conn, wallets, events, journals, postings):
    ctes = [
        literal("wallets", ["id:text", "tenant_id:text", "currency:text", "real_balance:numeric", "locked_balance:numeric"], wallets),
        literal("transaction_events", ["id:text", "wallet_id:text", "tenant_id:text", "currency:text", "type:text", "balance_before:numeric",
                                       "balance_after:numeric", "inserted_at:timestamp"], events),
        literal("ledger_journals", ["id:text", "wallet_id:text", "tenant_id:text", "currency:text", "journal_type:text", "inserted_at:timestamp"], journals),
        literal("ledger_postings", ["journal_id:text", "tenant_id:text", "currency:text", "side:text", "amount:numeric"], postings),
    ]
    sql = re.sub(r"^\s*with ", "with " + ",\n".join(ctes) + ",\n", model_sql(), count=1)
    rows = conn.execute(sql).fetchall()
    conn.rollback()
    return {(r[2], r[3].split(":")[-1].strip() if "confirmed cause" in r[3] else r[3], r[4]): int(r[5]) for r in rows if r[5]}


def main() -> int:
    base = os.environ.get("E2E_DATABASE_URL")
    if not base:
        sys.exit("set E2E_DATABASE_URL (host, port, database name are used)")
    pw = os.environ.get("RILL_READER_PASSWORD") or (ROOT / "stack/keys/rill_reader.pw").read_text().strip()
    conn = psycopg.connect(make_conninfo(base, user="rill_reader", password=pw))
    w = lambda i, real: (i, "t", "USDT", real, 0)
    ev = lambda i, wid, typ, b, a, n: (i, wid, "t", "USDT", typ, b, a, T.format(n).strip("()").strip("'"))
    cases = [
        ("clean wallet", [w("w", 5)], [ev("e1", "w", "credit", 0, 5, 1)], [], [], {}),
        ("plain mismatch: a credit ends at 4, the wallet holds 5", [w("w", 5)], [ev("e1", "w", "credit", 0, 4, 1)], [], [],
         {("INV-02", "NO confirmed cause", "zero"): 1}),
        ("chain break: the second event starts at 6, the first ended at 5", [w("w", 9)],
         [ev("e1", "w", "credit", 0, 5, 1), ev("e2", "w", "credit", 6, 9, 2)], [], [], {("INV-03", "NO confirmed cause", "zero"): 1}),
        ("bet_limit_change newest event (confirmed cause)", [w("w", 5)],
         [ev("e1", "w", "credit", 0, 5, 1), ev("e2", "w", "bet_limit_change", 100, 100, 2)], [], [],
         {("INV-02", "confirmed cause", "known gap"): 1,
          ("INV-03", "confirmed cause", "known gap"): 1}),
        ("r2 settle of 100 after the last event (confirmed cause)", [w("w", 200)], [ev("e1", "w", "credit", 0, 300, 1)],
         [("j", "w", "t", "USDT", "settlement", "2026-01-01 00:00:02")], [("j", "t", "USDT", "debit", 100)],
         {("INV-02", "confirmed cause", "known gap"): 1}),
        ("r2 settle of 100 but the wallet holds 150 (no confirmed cause)", [w("w", 150)], [ev("e1", "w", "credit", 0, 300, 1)],
         [("j", "w", "t", "USDT", "settlement", "2026-01-01 00:00:02")], [("j", "t", "USDT", "debit", 100)],
         {("INV-02", "NO confirmed cause", "zero"): 1}),
    ]
    ok = True
    for name, wallets, events, journals, postings, want in cases:
        got = run(conn, wallets, events, journals, postings)
        # the postings of a settle are unbalanced journals by themselves: INV-04 may add its own rows, only INV-02/INV-03 are compared
        got = {k: v for k, v in got.items() if k[0] in ("INV-02", "INV-03")}
        ok &= got == want
        print(f"{'PASS' if got == want else 'FAIL'} {name}: {got or 'no INV-02/INV-03 violation'}")
    print("invariants model probe: " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
