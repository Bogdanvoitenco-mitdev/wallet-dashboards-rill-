#!/usr/bin/env python3
"""S5/T7/A03 probe: does a refresh of the Wallets models ever break a query? SELECT-only, through the Docker Rill's HTTP API (127.0.0.1:9009), no browser, no database.

    python3 docs/rill-evidence/wallets/probe_refresh.py <seconds> <out.csv>

About once a second it sends three metrics-view aggregation queries against `wallets_metrics`, as the canvas does: level 1 (per currency: operations, active wallets) and level 3
(newest 25 operation rows, row_kind = operation, sorted by operation date desc, the exact-text columns). It writes one CSV row per query: UTC time, query, HTTP status, row count,
level-1 totals (operations must be 4891, active wallets 300) and the error text if any. Exit 0 only when no query failed and every level-1 answer is complete.
"""
import csv
import datetime
import json
import sys
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:9009/v1/instances/default/queries/metrics-views/wallets_metrics/aggregation"
L1 = {"metricsView": "wallets_metrics", "dimensions": [{"name": "currency"}], "measures": [{"name": "operations"}, {"name": "active_wallets"}], "limit": "20"}
L3 = {"metricsView": "wallets_metrics", "dimensions": [{"name": n} for n in ("op_date", "op_type", "amount_exact", "real_after_exact", "locked_after_exact", "available_after_exact")],
      "where": {"cond": {"op": "OPERATION_EQ", "exprs": [{"ident": "row_kind"}, {"val": "operation"}]}}, "sort": [{"name": "op_date", "desc": True}], "limit": "25"}
L2 = {"metricsView": "wallets_metrics", "dimensions": [{"name": "category_key"}], "measures": [{"name": "category_rows"}],
      "where": {"cond": {"op": "OPERATION_EQ", "exprs": [{"ident": "row_kind"}, {"val": "operation"}]}}, "sort": [{"name": "category_rows", "desc": True}], "limit": "50"}


def ask(body):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.load(r), ""
    except urllib.error.HTTPError as e:
        return e.code, {}, e.read().decode()[:300].replace("\n", " ")
    except Exception as e:  # noqa: BLE001 - a connection problem is a failed query, recorded
        return 0, {}, repr(e)[:300]


def main() -> int:
    seconds, out = int(sys.argv[1]), sys.argv[2]
    end, bad = time.time() + seconds, 0
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["utc", "query", "status", "rows", "operations_total", "wallets_total", "ok", "error"])
        while time.time() < end:
            for name, body in (("L1", L1), ("L2", L2), ("L3", L3)):
                t = datetime.datetime.now(datetime.UTC).strftime("%H:%M:%S.%f")[:-3]
                status, d, err = ask(body)
                rows = d.get("data") or []
                ops = sum(int(r.get("operations") or 0) for r in rows) if name == "L1" else ""
                wal = sum(int(r.get("active_wallets") or 0) for r in rows) if name == "L1" else ""
                ok = status == 200 and ((name == "L1" and ops == 4891 and wal == 300) or (name == "L2" and sum(int(r.get("category_rows") or 0) for r in rows if r.get("category_key") == "normal") == 4463 and len(rows) > 5) or (name == "L3" and len(rows) == 25))
                bad += not ok
                w.writerow([t, name, status, len(rows), ops, wal, int(ok), err])
                f.flush()
            time.sleep(1)
    print(f"probe finished: {bad} failed or incomplete answers")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
