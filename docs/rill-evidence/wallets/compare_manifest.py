#!/usr/bin/env python3
"""S5/T3: the Wallets dashboard's numbers against demo/manifest.json, READ-ONLY.

Every number comes from the metrics view the Canvas uses (`wallets_metrics`), asked through the running Docker Rill with `rill query --local --resolver metrics_sql`
(HTTP to localhost:9009; no database is touched here). Run from the repository root:  uv run python docs/rill-evidence/wallets/compare_manifest.py
Exit 0 only when every compared number is equal.
S5/T8: optional extra manifest files (batch 2, ...) given as arguments are SUMMED with demo/manifest.json (numbers added leaf by leaf), because the central batch loads add to the demo stand;
the T8 checks (period wallet measures, the four levels) are added to the T3 checks, none removed. The manifest counts refused callbacks (no currency) inside USDT; the dashboard shows them under currency '-', so
manifest USDT = dashboard USDT + dashboard '-' for `total`, and the callback error codes are compared to the manifest's `unattributed_rejected`.
"""

import csv
import io
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RILL = ROOT / ".tools" / "rill"
MANIFEST = ROOT / "demo" / "manifest.json"


def ask(sql: str) -> list[dict]:
    prop = '"sql=' + sql.replace('"', '""') + '"'  # the flag is a CSV of key=value pairs: a SQL text with commas is quoted
    out = subprocess.run([str(RILL), "query", "--local", "--path", str(ROOT / "rill"), "--resolver", "metrics_sql", "--properties", prop, "--limit", "1000", "--format", "csv"],
                         capture_output=True, text=True, check=False, cwd=ROOT)
    if out.returncode != 0:
        raise SystemExit(f"rill query failed (exit {out.returncode}): {out.stderr[:300]}")
    return list(csv.DictReader(io.StringIO(out.stdout)))


def merge(a, b):
    """Sum two manifest `expected` trees (numbers added, dicts merged)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: merge(a.get(k, 0), b.get(k, 0)) if k in a and k in b else a.get(k, b.get(k)) for k in set(a) | set(b)}
    return a + b


def num(x):
    return 0 if x in ("", "null", None) else int(Decimal(x))


def main() -> int:
    exp = json.loads(MANIFEST.read_text())["expected"]
    for extra in sys.argv[1:]:
        exp = merge(exp, json.loads(Path(extra).read_text())["expected"])
    ops = "row_kind = 'operation'"
    wal = {r["currency"]: r for r in ask("select currency, active_wallets, frozen_wallets, wallets_balance_gt_0 from wallets_metrics where row_kind = 'wallet'")}
    walp = {r["currency"]: r for r in ask("select currency, active_wallets_period, frozen_wallets_period, wallets_balance_gt_0_period from wallets_metrics where row_kind = 'operation'")}
    lev = ask("select currency, critical_ops, known_ops, normal_ops, refusal_ops from wallets_metrics where row_kind = 'operation'")
    tot = {r["currency"]: r for r in ask("select currency, operations, normal from wallets_metrics where " + ops)}
    sub = ask("select currency, category, sub_category, cause, category_rows from wallets_metrics where " + ops)
    rej = ask("select currency, error_code, category_rows from wallets_metrics where category = 'rejected'")
    new = ask("select suspicious_new from wallets_metrics where " + ops)
    rows, bad = [], 0

    def check(what, want, got):
        nonlocal bad
        ok = want == got
        bad += not ok
        rows.append((what, want, got, "equal" if ok else "DIFFERENT"))

    cb_total = sum(num(r["category_rows"]) for r in rej if r["currency"] == "-")
    for c, m in exp["currencies"].items():
        w, o = m["wallets"], m["operations"]
        check(f"{c} wallets active", w["active"], num(wal[c]["active_wallets"]))
        check(f"{c} wallets frozen", w["frozen"], num(wal[c]["frozen_wallets"]))
        check(f"{c} wallets balance > 0", w["balance_gt_0"], num(wal[c]["wallets_balance_gt_0"]))
        check(f"{c} wallets active (period measure, all time)", w["active"], num(walp[c]["active_wallets_period"]))
        check(f"{c} wallets frozen (period measure, all time)", w["frozen"], num(walp[c]["frozen_wallets_period"]))
        check(f"{c} wallets balance > 0 (period measure, all time)", w["balance_gt_0"], num(walp[c]["wallets_balance_gt_0_period"]))
        check(f"{c} operations total" + (" (= dashboard USDT + '-')" if c == "USDT" else ""), o["total"], num(tot[c]["operations"]) + (num(tot["-"]["operations"]) if c == "USDT" else 0))
        check(f"{c} normal", o["normal"], num(tot[c]["normal"]))
        for kind, n in o["reversed"].items():
            check(f"{c} reversed {kind}", n, sum(num(r["category_rows"]) for r in sub if r["currency"] == c and r["category"] == "reversed" and r["sub_category"] == kind))
        for cause, n in o["suspicious_known"].items():
            check(f"{c} suspicious known {cause}", n, sum(num(r["category_rows"]) for r in sub if r["currency"] == c and r["category"] == "suspicious" and r["cause"] == cause))
        check(f"{c} suspicious new", o["suspicious_new"], sum(num(r["category_rows"]) for r in sub if r["currency"] == c and r["category"] == "suspicious" and r["sub_category"] == "new"))
        codes = {r["error_code"]: num(r["category_rows"]) for r in rej if r["currency"] == c}
        for code in sorted(set(o["rejected"]) | set(codes)):
            check(f"{c} rejected {code}", o["rejected"].get(code, 0), codes.get(code, 0))
    un = {r["error_code"]: num(r["category_rows"]) for r in rej if r["currency"] == "-"}
    for code in sorted(set(exp["unattributed_rejected"]) | set(un)):
        check(f"'-' refused callbacks {code}", exp["unattributed_rejected"].get(code, 0), un.get(code, 0))
    check("operations total, all currencies", sum(m["operations"]["total"] for m in exp["currencies"].values()), sum(num(r["operations"]) for r in tot.values()))
    # S5/T8 levels: critical = suspicious new, known defect = reverse without journal + MNY-07, refusal = rejected R2 + refused callbacks, normal = the rest (one level per operation)
    ex = exp["currencies"]
    want = {"critical": sum(m["operations"]["suspicious_new"] for m in ex.values()),
            "known": sum(m["operations"]["suspicious_known"]["reverse_without_journal"] + m["operations"]["suspicious_known"]["mny07_precision"] for m in ex.values()),
            "refusal": sum(sum(m["operations"]["rejected"].values()) for m in ex.values()) + sum(exp["unattributed_rejected"].values())}
    want["normal"] = sum(m["operations"]["total"] for m in ex.values()) - sum(want.values())
    for key, col in (("critical", "critical_ops"), ("known", "known_ops"), ("normal", "normal_ops"), ("refusal", "refusal_ops")):
        check(f"level {key} operations, all currencies", want[key], sum(num(r[col]) for r in lev))
    check("suspicious_new in the metrics view", 0, num(new[0]["suspicious_new"]) if new else 0)
    check("refused callbacks counted once", sum(exp["unattributed_rejected"].values()), cb_total)
    print("| number | manifest(s) | Wallets metrics view | result |\n|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")
    print(f"\n{len(rows)} numbers compared, {bad} different")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
