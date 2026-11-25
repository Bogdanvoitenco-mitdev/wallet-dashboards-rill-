#!/usr/bin/env python3
"""Exports of the six Rill dashboards with their run context (S3/T3).

    .tools/rill start rill --no-open --no-ui --reset     # started and stopped by the caller (by its PID)
    uv run python docs/rill-evidence/capture.py <run_id>  # from the repository root; run_id = the latest full run
    uv run python docs/rill-evidence/capture.py --selftest  # no Rill, no lab: the Refusals verdict logic

Every CSV carries `run_id`, `snapshot_at` (UTC, when it was exported) and `scope`: 'latest run' (rows of that run), 'run window'
(lab events created since the run started) or 'whole history' (everything in the lab or in results/). The lab dashboards are
read through the metrics views (`metrics_sql`), so the numbers are the dashboards' own. Comparison files state equal/unequal explicitly.
Only counts, ids, statuses, check names and exact decimal sums are exported: no token, key or password.
"""

import csv
import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "rill-evidence"
RILL = [str(ROOT / ".tools" / "rill"), "query", "--local", "--path", "rill", "--format", "csv", "--limit", "10000"]
EXPECTED_REFUSALS = 6  # the approved cards: CBK-04 "the run adds 5 security events (b to f)" plus CBK-06 "the run adds one more signature_rejected event" (S4, ANSWER-2)
CATALOG_SIGNALS = ("Refusals: the run adds 5 security events (b to f)", "Refusals: the run adds one more `signature_rejected` event")


def refusal_verdict(expected, observed, asserted_total, asserted_pass):
    """Refusals: equal only when the lab added exactly the approved number AND all CBK-04 b-f assertions exist and PASS.
    The expectation is the approved constant, never derived from the passing checks (a missing refusal would shrink such a count)."""
    if observed != expected:
        return f"UNEQUAL: observed {observed}, expected {expected}"
    if asserted_total != expected or asserted_pass != expected:
        return f"UNEQUAL: CBK-04 refusal assertions {asserted_pass} PASS of {asserted_total} found, expected {expected} PASS"
    return "equal"


def selftest():
    assert refusal_verdict(6, 6, 6, 6) == "equal"
    assert refusal_verdict(6, 5, 6, 5).startswith("UNEQUAL")  # five refusals, one failed assertion (the reviewer's case)
    assert refusal_verdict(6, 5, 5, 5).startswith("UNEQUAL")  # five refusals, the sixth assertion absent
    assert refusal_verdict(6, 6, 6, 5).startswith("UNEQUAL")  # six refusals but an assertion failed
    assert refusal_verdict(6, 7, 6, 6).startswith("UNEQUAL")
    assert refusal_verdict(6, 5, 6, 6).startswith("UNEQUAL")  # the old expectation (5 events) no longer matches six assertions
    print("selftest ok: Refusals expected 6 vs observed, with the assertion completeness checked separately")


if sys.argv[1:] == ["--selftest"]:
    selftest()
    sys.exit(0)
RUN = sys.argv[1] if len(sys.argv) > 1 else sys.exit("usage: capture.py <run_id> | --selftest")
NOW = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
D = Decimal


def rows_of(args):
    out = subprocess.run([*RILL, *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return list(csv.DictReader(io.StringIO(out)))


def ms(sql):  # metrics_sql: the dashboard's own metrics view
    return rows_of(["--resolver", "metrics_sql", "--properties", f'"sql={sql}"'])


def sq(sql):  # plain SQL on the Rill models
    return rows_of(["--sql", sql])


def write(name, rows, scope):
    if not rows:
        rows = [{}]
    cols = ["run_id", "snapshot_at", "scope", *[c for c in rows[0] if c not in ("run_id", "snapshot_at", "scope")]]
    with (OUT / f"{name}.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({"run_id": RUN, "snapshot_at": NOW, "scope": scope, **r})
    print(f"{name}: {len(rows)} rows [{scope}]")


def dec(v):
    return D(v) if v not in ("", None, "null") else D(0)


# 1 E2E runs ----------------------------------------------------------------------------------------------------------
write("1-e2e-runs-healthy", ms("select latest_run_id, latest_run_checks, latest_run_fail from e2e_runs_metrics"), "latest run")
write("1-e2e-runs-by-category", ms(f"select category, status, checks from e2e_runs_metrics where run_id = '{RUN}' and status <> 'NOTE'"), "latest run")
write("1-e2e-runs-known", ms(f"select category, scenario_id, check_name, checks from e2e_runs_metrics where run_id = '{RUN}' and status = 'KNOWN'"), "latest run")
write("1-e2e-runs-history", ms("select fail_count, known_count, checks from e2e_runs_metrics"), "whole history")
# 2 Coverage ----------------------------------------------------------------------------------------------------------
write("2-coverage-healthy", ms("select newest_run_id, p1_not_covered, covered, blocked, contract_pending, not_covered, scenarios from coverage_metrics"), "latest run per scenario")
write("2-coverage-by-category", ms("select category, priority, covered, blocked, not_covered, contract_pending, scenarios from coverage_metrics"), "latest run per scenario")
write("2-coverage-blocked", ms("select card_id, blocker, blocked from coverage_metrics where status = 'blocked'"), "latest run per scenario")
# 3 Wallet invariants (a snapshot of the lab database, read after the run) --------------------------------------------
write("3-wallet-invariants-healthy", ms("select latest_run_id, snapshot_at, unexpected_violations, known_gap_violations from wallet_invariants_metrics"), "whole database snapshot")
write("3-wallet-invariants-by-check", ms("select check_id, title, expectation, tenant_id, currency, violations from wallet_invariants_metrics"), "whole database snapshot")
# 4 Money flow --------------------------------------------------------------------------------------------------------
write("4-money-flow-whole-history", ms("select type, currency, events, amount_total from money_flow_metrics"), "whole history")
win = ms("select e2e_category, model_field, run_events, run_amount from money_flow_metrics where in_latest_run = true")
write("4-money-flow-run-window", win, "run window")
model = {}  # (category, field) -> exact Decimal sum of the journeys' own model rows of this run
for line in (ROOT / "results" / f"{RUN}.model.jsonl").read_text().splitlines():
    r = json.loads(line)
    for k in "DSWFXT":
        model[(r["category"].lower(), k)] = model.get((r["category"].lower(), k), D(0)) + D(r[k])
lab = {(r["e2e_category"], r["model_field"]): dec(r["run_amount"]) for r in win}
cmp_rows = []
for cat in sorted({c for c, _ in model}):
    for k in "DSWFX":
        m, g = model.get((cat, k), D(0)), lab.get((cat, k), D(0))
        note = "equal" if m == g else f"UNEQUAL by {g - m}"
        if m != g and (cat, k) == ("mny", "D") and g - m == D("1.1234567"):
            note += ": the KNOWN MNY-07 credit (7 decimals accepted, ANSWER-2; INV-05 KNOWN)"
        cmp_rows.append({"category": cat, "model_field": k, "journeys_model": m, "lab_run_window": g, "result": note})
write("4-money-flow-run-vs-journeys", cmp_rows, "run window vs the journeys' model")
# 5 Gameplay ----------------------------------------------------------------------------------------------------------
write("5-gameplay-whole-history", ms("select kind, status, events, amount_total from gameplay_metrics"), "whole history")
gw = ms("select e2e_category, kind, status, run_events, run_amount from gameplay_metrics where in_latest_run = true")
write("5-gameplay-run-window", gw, "run window")
g = {}
for r in gw:
    key = (r["e2e_category"], r["kind"])
    g[key] = g.get(key, D(0)) + dec(r["run_amount"])
gcmp = []
for cat in ("gpl", "cbk"):
    for label, field, kinds in (("bets", "S", ("bet",)), ("wins", "W", ("win",)), ("refunds and rollbacks", "F", ("refund", "rollback"))):
        lab_sum, m = sum((g.get((cat, k), D(0)) for k in kinds), D(0)), model.get((cat, field), D(0))
        gcmp.append({"category": cat, "what": label, "journeys_model": m, "lab_run_window": lab_sum, "result": "equal" if lab_sum == m else f"UNEQUAL by {lab_sum - m}"})
# GPL-02: the simulation wallet's committed commands by event reference, from its own NOTE
sim_user = next(json.loads(x)["user_id"] for x in (ROOT / "results" / f"{RUN}.model.jsonl").read_text().splitlines() if json.loads(x)["journey"] == "02-simulation")
note = next(r["check_name"] for r in sq(f"select check_name from results where run_id = '{RUN}' and scenario_id = 'GPL-02' and check_name like 'journal types by event reference%'"))
want = {ref: int(n) for ref, n in re.findall(r"\(\('(\w+)', '\w+'\), (\d+)\)", note)}
have = {r["reference"]: int(r["n"]) for r in sq(f"select reference, count(*) n from lab_transactions where player_id = '{sim_user}' group by 1")}
for ref in ("bet", "win", "refund"):
    gcmp.append({"category": "gpl-02 simulation", "what": f"{ref} events (500 rounds)", "journeys_model": want.get(ref, 0), "lab_run_window": have.get(ref, 0),
                 "result": "equal" if want.get(ref, 0) == have.get(ref, 0) else "UNEQUAL"})
write("5-gameplay-run-vs-journeys", gcmp, "run window vs the journeys")
# 6 Refusals ----------------------------------------------------------------------------------------------------------
write("6-refusals-whole-history", ms("select kind, event_type, reason, events from refusals_metrics"), "whole history")
write("6-refusals-run-window", ms("select kind, event_type, reason, run_events from refusals_metrics where in_latest_run = true"), "run window")
catalog = (ROOT / "journeys" / "CATALOG.md").read_text()
assert all(sig in catalog for sig in CATALOG_SIGNALS), "an approved CBK-04 / CBK-06 dashboard signal changed: update EXPECTED_REFUSALS from the cards"
asserted = sq(f"select status from results where run_id = '{RUN}' and scenario_id in ('CBK-04', 'CBK-06') and check_name like '%security_events: [(%'")
asserted_pass = sum(r["status"] == "PASS" for r in asserted)
obs = ms("select run_refusals, run_key_events from refusals_metrics")[0]
verdict = refusal_verdict(EXPECTED_REFUSALS, int(obs["run_refusals"]), len(asserted), asserted_pass)
write("6-refusals-expected-vs-observed", [
    {"what": "security refusals added by the run (CBK-04 b to f = 5, CBK-06 = 1)", "expected": EXPECTED_REFUSALS, "observed": obs["run_refusals"], "result": verdict},
    {"what": "CBK-04 b to f and CBK-06 refusal assertions in the run's result rows", "expected": f"{EXPECTED_REFUSALS} PASS", "observed": f"{asserted_pass} PASS of {len(asserted)}",
     "result": "equal" if len(asserted) == asserted_pass == EXPECTED_REFUSALS else "UNEQUAL"},
    {"what": "key events of the provider setup (key_registered, key_deactivated), shown separately", "expected": "", "observed": obs["run_key_events"], "result": "informational"},
    {"what": "security events added by the AUT journey", "expected": 0, "observed": "see note", "result": "AUT adds HTTP refusals only; it asserts no security event"},
], "run window")
write("6-refusals-wdr-403-from-e2e-runs", sq(f"select scenario_id, status, check_name from results where run_id = '{RUN}' and scenario_id in ('WDR-02', 'WDR-13') and check_name like '%403%' order by check_no"), "latest run")
