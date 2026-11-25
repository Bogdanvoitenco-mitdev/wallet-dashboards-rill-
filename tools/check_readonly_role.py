#!/usr/bin/env python3
"""Proof that the Rill role `rill_reader` cannot write to the lab database, and that the Rill money scaling is exact (S3/T2).

    uv run python tools/check_readonly_role.py            needs the lab and E2E_DATABASE_URL (only its host, port and database name are used)
    uv run python tools/check_readonly_role.py --selftest  no lab: a fake writable role must fail the check and leave nothing behind

The role's password comes from RILL_READER_PASSWORD or the git-ignored stack/keys/rill_reader.pw (made by `stack/lab.sh up`).
Order: 1. identity and default_transaction_read_only (the run stops here, before any write attempt, when they are wrong);
2. a read; 3. every write attempt, each inside its own transaction that is ALWAYS rolled back, so even a writable role leaves nothing
behind (the statements are also no-ops: `WHERE false`); the exact PostgreSQL error of each refusal is printed;
4. the money scaling probe on literals (SELECT only). Exit 0 only when everything holds.
"""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parent.parent
ROLE = "rill_reader"
READ_ONLY = "25006"  # read_only_sql_transaction
PRIVILEGE = "42501"  # insufficient_privilege
WRITES = [
    ("UPDATE", "UPDATE wallets SET real_balance = real_balance WHERE false"),
    ("DELETE", "DELETE FROM transaction_events WHERE false"),
    ("INSERT", "INSERT INTO security_events SELECT * FROM security_events WHERE false"),
    ("CREATE TABLE", "CREATE TABLE rill_reader_must_not_exist (id int)"),
]
SCALE = "0.000000000000000001"  # the exact factor the Rill models use (never a division by 1e18)


def dsn() -> str:
    base = os.environ.get("E2E_DATABASE_URL")
    if not base or not conninfo_to_dict(base).get("dbname"):
        sys.exit("set E2E_DATABASE_URL to the lab database (as docs/LAB.md shows); its database name is used, its credentials are not")
    pw = os.environ.get("RILL_READER_PASSWORD")
    if not pw:
        f = ROOT / "stack" / "keys" / "rill_reader.pw"
        if not f.exists():
            sys.exit("no role password: run stack/lab.sh up (or set RILL_READER_PASSWORD)")
        pw = f.read_text().strip()
    return make_conninfo(base, user=ROLE, password=pw)


def attempt(conn, label, statements, expected):
    """Run the statements in one transaction, report the outcome, ALWAYS roll back. Returns True when the last one was refused as expected."""
    try:
        for sql in statements:
            conn.execute(sql)
        print(f"FAIL {label}: the write was NOT refused")
        return False
    except psycopg.Error as e:
        refused = e.sqlstate == expected
        print(f"{'PASS' if refused else 'FAIL'} {label} refused (SQLSTATE {e.sqlstate}): {str(e).strip()}")
        return refused
    finally:
        conn.rollback()


def money_probe(conn):
    """Values one atomic unit apart must stay apart after the scaling the models use (a numeric division would merge them)."""
    a, b = "2000000000000000001", "2000000000000000000"
    sa, sb, diff = conn.execute(
        f"select (v1::numeric(40,0) * {SCALE})::numeric(38,18)::text, (v2::numeric(40,0) * {SCALE})::numeric(38,18)::text, "
        f"(((v1::numeric(40,0) + v1::numeric(40,0)) - (v2::numeric(40,0) + v2::numeric(40,0))) * {SCALE})::numeric(38,18)::text "
        f"from (select {a} as v1, {b} as v2) t").fetchone()
    ok = (sa, sb, diff) == ("2.000000000000000001", "2.000000000000000000", "0.000000000000000002")
    print(f"{'PASS' if ok else 'FAIL'} money scaling is exact: {a} -> {sa}, {b} -> {sb}, an unequal journal (debit 2x, credit 2x') differs by {diff}")
    def code(p):  # the model text without its comment lines
        return "\n".join(x for x in p.read_text().splitlines() if not x.lstrip().startswith("#")).lower()

    bad = [p.name for p in sorted((ROOT / "rill" / "models").glob("lab_*.yaml")) if "/ 1e18" in code(p) or "float" in code(p) or "double" in code(p)]
    print(f"{'PASS' if not bad else 'FAIL'} no lab model divides by 1e18 or uses float/double: {bad or 'ok'}")
    return ok and not bad


def run(conn) -> bool:
    who, ro = conn.execute("select current_user, current_setting('default_transaction_read_only')").fetchone()
    conn.rollback()
    print(f"connected as {who}; default_transaction_read_only = {ro}")
    if who != ROLE or ro != "on":
        print("FAIL the role is not read-only by default: stopping before any write attempt")
        return False
    n = conn.execute("select count(*) from wallets").fetchone()[0]
    conn.rollback()
    print(f"read works: select count(*) from wallets -> {n}")
    ok = True
    for label, sql in WRITES:
        ok &= attempt(conn, label, [sql], READ_ONLY)
    # the role may ask for a read-write transaction (rolled back like the rest); the table privileges must still refuse
    ok &= attempt(conn, "UPDATE in a READ WRITE transaction", ["SET TRANSACTION READ WRITE", WRITES[0][1]], PRIVILEGE)
    ok &= money_probe(conn)
    conn.rollback()
    return ok


def selftest() -> None:
    """A fake connection with a WRITABLE role: the check must fail, and no statement may remain uncommitted-then-committed (nothing persists)."""

    class Fake:
        def __init__(self, ro):
            self.ro, self.pending, self.persisted, self.log = ro, [], [], []

        def execute(self, sql):
            self.log.append(sql)
            if sql.startswith("select current_user"):
                return SimpleNamespace(fetchone=lambda: (ROLE, self.ro))
            if sql.startswith("select count"):
                return SimpleNamespace(fetchone=lambda: (1,))
            if sql.startswith("select (v1"):
                return SimpleNamespace(fetchone=lambda: ("2.000000000000000001", "2.000000000000000000", "0.000000000000000002"))
            self.pending.append(sql)  # the writable role accepts every write
            return SimpleNamespace(fetchone=lambda: None)

        def rollback(self):
            self.pending = []

        def commit(self):
            self.persisted += self.pending
            self.pending = []

    for ro in ("off", "on"):
        c = Fake(ro)
        assert run(c) is False, f"a writable role (default {ro}) passed the check"
        assert c.persisted == [] and c.pending == [], f"a write survived: {c.persisted + c.pending}"
        writes = [s for s in c.log if s.split()[0] in ("UPDATE", "DELETE", "INSERT", "CREATE", "SET")]
        assert (writes == []) == (ro == "off"), f"default {ro}: write statements sent = {writes}"
    print("selftest ok: a writable role fails the check, the default-off case stops before any write, and nothing persists")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        selftest()
        return 0
    conn = psycopg.connect(dsn())  # transactions, no autocommit; no read-only option: the role itself must be what refuses
    with conn:
        ok = run(conn)
    print("read-only role: " + ("OK, every write refused" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
