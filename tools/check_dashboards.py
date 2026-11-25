"""Equality proof for the Money flow and Gameplay dashboards (S4/T1).

Compares what Rill shows (rill query on the running project: money_flow_data, gameplay_data, lab_*) with the lab database read directly as
rill_reader, per (e2e category, type/kind, reference/status, currency): exact event counts and exact Decimal amounts.

  export E2E_DATABASE_URL=postgresql://<user>:<pw>@127.0.0.1:5433/casino_wallet_prod   # target only; the role is replaced by rill_reader (rill/.env)
  uv run python tools/check_dashboards.py [--run <run_id>] [--wait <seconds>]   # Rill must be running; exit 1 on any difference
  uv run python tools/check_dashboards.py --self-test                           # the comparison must fail on a lagging snapshot (no lab needed)

Wallets of a run: every player id starting with a journey prefix `e2e_<category>_<hex8>` found in the run's own result file
(results/<run>.jsonl) and model file; this does not depend on Rill or on timestamps. The database side is never narrowed to what Rill holds: a
snapshot that has not caught up is a FAIL (the script retries every 15 s up to --wait seconds, default 330, then fails).
Latest run: the "in the latest run" window (start to last recorded check of the run) must equal those wallets' rows and contain no other row.
Any run: those wallets' rows in Rill must equal the database. Whole history: Rill's models must equal the whole tables.
"""

import argparse
import csv
import io
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # run as a file, only tools/ is on the path

from harness.db import DatabaseNotNamed

SCALE = "0.000000000000000001"  # exact numeric scale, never a division
PREFIX = re.compile(r"e2e_[a-z]+_[0-9a-f]{8}")


RILL_TRIES, RILL_RETRY_S = (
    8,
    5,
)  # a query that fails while Rill re-reads a model (a few seconds, every 5 minutes) is retried: 8 tries, 5 s apart


def rill(sql, run=subprocess.run, sleep=time.sleep):
    """Rows of a `rill query` (csv). A failing query is retried a bounded number of times, then raised: only a persistent error fails the proof."""
    cmd = [
        str(ROOT / ".tools/rill"),
        "query",
        "--local",
        "--path",
        "rill",
        "--limit",
        "10000",
        "--format",
        "csv",
        "--sql",
        sql,
    ]
    for attempt in range(RILL_TRIES):
        r = run(cmd, cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0:
            return list(csv.DictReader(io.StringIO(r.stdout)))
        if attempt < RILL_TRIES - 1:
            sleep(RILL_RETRY_S)
    raise RuntimeError(
        f"rill query failed {RILL_TRIES} times (exit {r.returncode}): {r.stderr.strip()[-300:]}"
    )


def target_of(url):
    """host, port and database of the lab from E2E_DATABASE_URL; the database must be named (same refusal as harness/db.py)."""
    if not url:
        raise DatabaseNotNamed(
            "E2E_DATABASE_URL is not set: export it as docs/LAB.md shows (the database target has no default)"
        )
    t = conninfo_to_dict(url)
    if not t.get("dbname"):
        # libpq would otherwise pick a database by itself (user name, PGDATABASE)
        raise DatabaseNotNamed("the database URL must name the database (.../dbname)")
    return t


def pg_conn():
    try:
        target = target_of(os.environ.get("E2E_DATABASE_URL"))
    except DatabaseNotNamed as e:
        sys.exit(str(e))
    pw = (ROOT / "rill/.env").read_text().split("=", 1)[1].strip()
    # only host, port and database come from the environment; the role is always the read-only rill_reader
    info = make_conninfo(
        host=target.get("host"),
        port=target.get("port"),
        dbname=target["dbname"],
        user="rill_reader",
        password=pw,
        options="-c default_transaction_read_only=on",
    )
    return psycopg.connect(info)


def d(v):
    return Decimal(v) if v not in ("", None) else Decimal(0)


def key(r, *cols):
    return tuple(r[c] for c in cols)


def diff(label, rill_rows, db_rows, out):
    """True when equal. Rows are {group: (count, Decimal amount)}; a group missing on either side is a difference."""
    bad = {
        k: (rill_rows.get(k), db_rows.get(k))
        for k in sorted(set(rill_rows) | set(db_rows))
        if rill_rows.get(k) != db_rows.get(k)
    }
    out.append(
        f"{'EQUAL  ' if not bad else 'UNEQUAL'} {label}: {len(db_rows)} groups, {sum(v[0] for v in db_rows.values())} database rows (rill {sum(v[0] for v in rill_rows.values())})"
    )
    out += [f"    {k}: rill={a} database={b}" for k, (a, b) in bad.items()]
    return not bad


def run_prefixes(run):
    texts = [
        (ROOT / "results" / f"{run}{s}").read_text() for s in (".jsonl", ".model.jsonl")
    ]
    found = sorted({p for t in texts for p in PREFIX.findall(t)})
    if not found:
        sys.exit(f"no e2e_<category>_<hex8> journey prefix in results/{run}.jsonl")
    return found


def covers(snapshot_newest, last_row):
    """The snapshot (ISO text from Rill, UTC) reaches the run's last database row (naive UTC datetime or None)."""
    if last_row is None:
        return True
    return bool(snapshot_newest) and datetime.fromisoformat(
        snapshot_newest
    ) >= last_row.replace(tzinfo=UTC)


def evaluate(run, latest, prefixes, c, out):
    ok = True
    # prefixes are e2e_[a-z]+_[0-9a-f]{8} by construction; a journey may extend its prefix (AUT: e2e_aut_<hex8><more hex>)
    rx = "^(" + "|".join(prefixes) + ")"
    win = "and in_latest_run" if run == latest["latest_run_id"] else ""
    cat = "coalesce(substring(player_id from '^e2e_([a-z]+)_'), 'other')"
    # Money flow: events and exact amounts per category, type, reference, currency (sums as text: the CSV would pass a DECIMAL through a float)
    rr = {
        key(r, "e2e_category", "type", "reference", "currency"): (
            int(r["n"]),
            d(r["a"]),
        )
        for r in rill(
            f"select e2e_category, type, reference, currency, count(*) n, sum(amount)::varchar a from money_flow_data where regexp_matches(player_id, '{rx}') {win} group by all"
        )
    }
    db = {
        (r[0], r[1], r[2], r[3]): (r[4], r[5])
        for r in c.execute(
            f"select {cat}, type, reference, currency, count(*), sum(amount * {SCALE}) from transaction_events where player_id ~ %s group by 1,2,3,4",
            (rx,),
        )
    }
    ok &= diff(
        "Money flow, events and amounts per category/type/reference/currency",
        rr,
        db,
        out,
    )
    # Gameplay: sessions, rounds, bets, wins, refunds, rollbacks per category, kind, status, currency
    gr = {
        key(r, "e2e_category", "kind", "status", "currency"): (int(r["n"]), d(r["a"]))
        for r in rill(
            f"select e2e_category, kind, status, coalesce(currency, '') currency, count(*) n, coalesce(sum(amount), 0)::varchar a from gameplay_data where regexp_matches(player_id, '{rx}') {win} group by all"
        )
    }
    gdb = {}
    for tbl, kind, status in (
        ("wallet_source_cash_sessions", "session", "status"),
        ("wallet_source_cash_rounds", "round", "'opened'"),
    ):
        for r in c.execute(
            f"select {cat}, '{kind}', {status}, coalesce(gameplay_currency, ''), count(*), 0::numeric from {tbl} where player_id ~ %s group by 1,2,3,4",
            (rx,),
        ):
            gdb[(r[0], r[1], r[2], r[3])] = (r[4], d(str(r[5])))
    for r in c.execute(
        f"select {cat}, reference, status, coalesce(currency, ''), count(*), sum(amount * {SCALE}) from transaction_events where player_id ~ %s and reference in ('bet','win','refund','rollback') group by 1,2,3,4",
        (rx,),
    ):
        gdb[(r[0], r[1], r[2], r[3])] = (r[4], r[5])
    ok &= diff(
        "Gameplay, sessions/rounds/bets/wins/refunds/rollbacks per category/kind/status/currency",
        gr,
        gdb,
        out,
    )
    # each Rill model must reach the last row of the run in its own table (never judged against another model's cut-off)
    for model, tbl, sql in (
        (
            "lab_transactions",
            "transaction_events",
            "select max(inserted_at) m from lab_transactions",
        ),
        (
            "lab_sessions",
            "wallet_source_cash_sessions",
            "select max(inserted_at) m from lab_sessions",
        ),
        (
            "lab_gameplay",
            "wallet_source_cash_rounds",
            "select max(inserted_at) m from lab_gameplay where kind = 'round'",
        ),
    ):
        last = c.execute(
            f"select max(inserted_at) from {tbl} where player_id ~ %s", (rx,)
        ).fetchone()[0]
        snap = rill(sql)[0]["m"]
        good = covers(snap, last)
        out.append(
            f"{'EQUAL  ' if good else 'UNEQUAL'} {model} covers the run's last row in {tbl}: run last {last}, snapshot newest {snap}"
        )
        ok &= good
    if win:
        n_out = len(
            rill(
                f"select 1 from money_flow_data where in_latest_run and not regexp_matches(player_id, '{rx}')"
            )
        ) + len(
            rill(
                f"select 1 from gameplay_data where in_latest_run and kind <> 'refusal' and not regexp_matches(player_id, '{rx}')"
            )
        )
        n_in = int(
            rill("select count(*) n from money_flow_data where in_latest_run")[0]["n"]
        ) + int(
            rill("select count(*) n from gameplay_data where in_latest_run")[0]["n"]
        )
        good = n_out == 0 and n_in > 0
        out.append(
            f"{'EQUAL  ' if good else 'UNEQUAL'} window ({latest['run_started_at']} to {latest['run_ended_at']}): {n_in} rows, {n_out} outside the run's wallets"
        )
        ok &= good
    # whole history: Rill's models equal the whole tables (a lab write after the last refresh is a lag: retried, then FAIL)
    wh = rill("select count(*) n, sum(amount)::varchar a from money_flow_data")[0]
    w = c.execute(
        f"select count(*), sum(amount * {SCALE}) from transaction_events"
    ).fetchone()
    ok &= diff(
        "whole history, transaction events",
        {(): (int(wh["n"]), d(wh["a"]))},
        {(): (w[0], w[1])},
        out,
    )
    for model, sql, tbl in (
        (
            "lab_sessions",
            "select count(*) n from lab_sessions",
            "wallet_source_cash_sessions",
        ),
        (
            "gameplay_data sessions",
            "select count(*) n from gameplay_data where kind = 'session'",
            "wallet_source_cash_sessions",
        ),
        (
            "gameplay_data rounds",
            "select count(*) n from gameplay_data where kind = 'round'",
            "wallet_source_cash_rounds",
        ),
    ):
        n = c.execute(f"select count(*) from {tbl}").fetchone()[0]
        ok &= diff(
            f"whole history, {model}",
            {(): (int(rill(sql)[0]["n"]), Decimal(0))},
            {(): (n, Decimal(0))},
            out,
        )
    return ok


def self_test():
    one, two = {("k",): (1, Decimal(5))}, {("k",): (2, Decimal(5))}
    assert diff("lagging snapshot (1 of 2 events)", one, two, []) is False, (
        "a lagging snapshot must be a failure"
    )
    assert (
        diff(
            "one atomic unit apart",
            {(): (1, Decimal(10))},
            {(): (1, Decimal("10.000000000000000001"))},
            [],
        )
        is False
    )
    assert (
        diff("group missing in Rill", {}, one, []) is False
        and diff("extra group in Rill", one, {}, []) is False
    )
    assert diff("equal", two, two, []) is True
    assert PREFIX.findall(
        "x e2e_aut_2a297279 e2e_wal_5a9cc9aa_b e2e_mny_ccd5948f_8a"
    ) == ["e2e_aut_2a297279", "e2e_wal_5a9cc9aa", "e2e_mny_ccd5948f"]
    last = datetime(2026, 11, 25, 9, 44, 43, 191563)
    assert (
        covers("2026-11-25T09:44:43.191563Z", last)
        and covers("2026-11-25T09:44:44Z", last)
        and covers("", None)
    )
    assert (
        not covers("2026-11-25T09:44:43.19Z", last)
        and not covers("2026-11-25T08:39:32Z", last)
        and not covers("", last)
    )
    for bad in (
        None,
        "",
        "postgresql://127.0.0.1:5433",
        "postgresql://127.0.0.1:5433/",
        "host=127.0.0.1 port=5433",
    ):
        try:
            target_of(bad)
        except DatabaseNotNamed:
            continue
        raise AssertionError(f"target {bad!r} must be refused")
    assert target_of("postgresql://127.0.0.1:5433/db")["dbname"] == "db"
    # a rejected target never reaches psycopg.connect
    real, env = psycopg.connect, os.environ.get("E2E_DATABASE_URL")
    psycopg.connect = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("connect called for an unnamed database")
    )
    os.environ["E2E_DATABASE_URL"] = "postgresql://127.0.0.1:5433"
    try:
        pg_conn()
        raise AssertionError("pg_conn must refuse an unnamed database")
    except SystemExit as e:
        assert e.code and "name the database" in str(e.code)
    finally:
        psycopg.connect = real
        if env is None:
            del os.environ["E2E_DATABASE_URL"]
        else:
            os.environ["E2E_DATABASE_URL"] = env
    # a query that hits a re-read window is retried (bounded); a persistent failure is raised
    from types import SimpleNamespace

    calls, naps = [], []

    def flaky(fails):
        def run(cmd, **kw):
            calls.append(1)
            if len(calls) <= fails:
                return SimpleNamespace(
                    returncode=1,
                    stdout="",
                    stderr="Catalog Error: table does not exist",
                )
            return SimpleNamespace(returncode=0, stdout="n\n7\n", stderr="")

        return run

    assert (
        rill("select 7", run=flaky(2), sleep=naps.append) == [{"n": "7"}]
        and len(calls) == 3
        and naps == [RILL_RETRY_S] * 2
    )
    calls.clear(), naps.clear()
    try:
        rill("select 7", run=flaky(10**6), sleep=naps.append)
        raise AssertionError("a persistent failure must be raised")
    except RuntimeError as e:
        assert (
            "failed 8 times" in str(e)
            and len(calls) == RILL_TRIES
            and len(naps) == RILL_TRIES - 1
        )
    print(
        "self-test OK: a lagging, missing, extra or one-atomic-unit-off snapshot fails; coverage and run prefixes parse; an unnamed database is refused before any connection; a Rill query is retried a bounded number of times"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--wait", type=int, default=330)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return 0
    latest = rill("select latest_run_id, run_started_at, run_ended_at from latest_run")[
        0
    ]
    run = a.run or latest["latest_run_id"]
    prefixes = run_prefixes(run)
    print(
        f"run {run} (latest {latest['latest_run_id']}); {len(prefixes)} journey prefixes from its result files"
    )
    deadline = time.monotonic() + a.wait
    with pg_conn() as c:
        while True:
            out = []
            ok = evaluate(run, latest, prefixes, c, out)
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(15)  # the snapshot may be refreshing (every 5 minutes)
    print("\n".join(out))
    print("RESULT", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
