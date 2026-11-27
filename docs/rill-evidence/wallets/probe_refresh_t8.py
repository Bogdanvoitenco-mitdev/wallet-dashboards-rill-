#!/usr/bin/env python3
"""S5/T8 probe: does a refresh of the Wallets models ever break a query? SELECT-only, Docker Rill HTTP API (127.0.0.1:9009), no browser, no database.

    python3 docs/rill-evidence/wallets/probe_refresh_t8.py <seconds> <out.csv>

About once a second it sends the three queries the canvas issues against `wallets_metrics`: L1 (table 1: per currency the operations, the period wallet measure and the 🔴/🟠/⚪/ℹ️ counts),
L2 (table 2: per level_key, operations, ordered by level rank) and CHART (the 'Problems by reason' bars: operations per SHORT reason label for 🔴/🟠/ℹ️, sorted descending, must equal table 2's rows), FILTER (table 1 with the Level filter = Normal) and L3 (table 3: the newest 25 operation rows, one per operation, with level, limit, what-was-cancelled). The demo stand is
quiet now (batch 2 is finished), so the answers must be 200, non-empty and EQUAL to the first answer (operations, wallets), the four level counts must add up to the operations of the same
answer (one snapshot) and critical must be 0. One CSV row per query; exit 0 only when nothing failed.
"""
import csv
import datetime
import json
import sys
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:9009/v1/instances/default/queries/metrics-views/wallets_metrics/aggregation"
OPS = {"cond": {"op": "OPERATION_EQ", "exprs": [{"ident": "row_kind"}, {"val": "operation"}]}}
Q = {
    "L1": {"metricsView": "wallets_metrics", "dimensions": [{"name": "currency"}],
           "measures": [{"name": n} for n in ("operations", "active_wallets_period", "critical_ops", "known_ops", "normal_ops", "refusal_ops")], "limit": "20"},
    "L2": {"metricsView": "wallets_metrics", "dimensions": [{"name": "level_key"}, {"name": "level_rank"}], "measures": [{"name": "operations"}], "where": OPS, "sort": [{"name": "level_rank"}], "limit": "50"},
    "CHART": {"metricsView": "wallets_metrics", "dimensions": [{"name": "reason_short"}, {"name": "level"}], "measures": [{"name": "operations"}],
              "where": {"cond": {"op": "OPERATION_AND", "exprs": [OPS, {"cond": {"op": "OPERATION_IN", "exprs": [{"ident": "level_rank"}, {"val": [1, 2, 4]}]}}]}},
              "sort": [{"name": "operations", "desc": True}], "limit": "20"},
    "FILTER": {"metricsView": "wallets_metrics", "dimensions": [{"name": "currency"}], "measures": [{"name": "operations"}, {"name": "active_wallets_period"}],
               "where": {"cond": {"op": "OPERATION_AND", "exprs": [OPS, {"cond": {"op": "OPERATION_IN", "exprs": [{"ident": "level_name"}, {"val": ["OK"]}]}}]}}, "limit": "20"},
    "L3": {"metricsView": "wallets_metrics", "dimensions": [{"name": n} for n in ("op_date", "level", "op_type", "amount_exact", "limit_exact", "real_after_exact", "locked_after_exact", "cancelled", "wallet_id")],
           "where": {"cond": {"op": "OPERATION_AND", "exprs": [OPS, {"cond": {"op": "OPERATION_IN", "exprs": [{"ident": "op_primary"}, {"val": ["Y"]}]}}]}},
           "sort": [{"name": "op_date", "desc": True}], "limit": "25"},
}


def ask(body):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r), ""
    except urllib.error.HTTPError as e:
        return e.code, {}, e.read().decode()[:300].replace("\n", " ")
    except Exception as e:  # noqa: BLE001 - a connection problem is a failed query, recorded
        return 0, {}, repr(e)[:300]


def main() -> int:
    seconds, out = int(sys.argv[1]), sys.argv[2]
    end, bad, first, last = time.time() + seconds, 0, None, {}
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["utc", "query", "status", "rows", "detail", "ok", "error"])
        while time.time() < end:
            for name, body in Q.items():
                t = datetime.datetime.now(datetime.UTC).strftime("%H:%M:%S.%f")[:-3]
                status, d, err = ask(body)
                rows = d.get("data") or []
                ok, detail = status == 200 and len(rows) > 0, ""
                if ok and name == "L2":
                    last["L2"] = {r["level_key"]: int(r["operations"]) for r in rows}
                if ok and name == "L1":
                    g = lambda n: sum(int(r.get(n) or 0) for r in rows)  # noqa: E731
                    ops, wal = g("operations"), g("active_wallets_period")
                    first = first or (ops, wal)
                    ok = (ops, wal) == first and g("critical_ops") + g("known_ops") + g("normal_ops") + g("refusal_ops") == ops and g("critical_ops") == 0
                    detail = f"ops={ops} wallets={wal} critical={g('critical_ops')} known={g('known_ops')} normal={g('normal_ops')} refusal={g('refusal_ops')}"
                elif ok and name == "CHART":
                    counts = [int(r["operations"]) for r in rows]
                    l2 = sorted((v for k, v in last.get("L2", {}).items() if not (k.startswith("⚪") or k.startswith("⚪ OK"))), reverse=True)
                    ok = bool(l2) and counts == l2 and len({r["reason_short"] for r in rows}) == len(rows)
                    detail = f"bars={len(rows)} total={sum(counts)} (counts equal table 2 without Normal, sorted desc, labels distinct)"
                elif ok and name == "FILTER":
                    detail = f"Level=OK ops={sum(int(r.get('operations') or 0) for r in rows)} wallets={sum(int(r.get('active_wallets_period') or 0) for r in rows)}"
                elif ok and name == "L3":
                    ok = len(rows) == 25
                bad += not ok
                w.writerow([t, name, status, len(rows), detail, int(ok), err])
                f.flush()
            time.sleep(1)
    print(f"probe finished: {bad} failed, empty or inconsistent answers")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
