#!/usr/bin/env python3
"""S6/T7: proof, through the Rill API (resolve-templated-string, the call the canvas markdown makes with the picker range as additionalTimeRange), of the title line "Data in this period (UTC): first - last operation" of the Wallets and
Wallet activity dashboards. It takes the markdown template FROM the dashboard files (so the proof is of the deployed text) and resolves it for: all time, last 6 hours, last 7 days, 27 Nov 2026 and an empty period (2030), and compares each result
with the first/last operation computed by independent read-only SQL on the demo database. Exit 1 on any difference.
usage: period_line_probe.py"""
import datetime, json, re, subprocess, sys
ROOT = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
T = "de0de0de-0000-4000-8000-000000000001"
def pg(sql):
    return subprocess.check_output(["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "wallet-e2e-demo-postgres-1", "psql", "-U", "postgres", "-d", "casino_wallet_prod", "-A", "-t", "-F", "\t", "-c", sql], text=True).strip()
def template(dash):
    y = open(f"{ROOT}/rill/dashboards/{dash}.yaml").read()
    m = re.search(r"markdown:\n\s+content: \|\n((?:\s+.*\n)+?)(?=\s*- height|\Z)", y[y.index("Period line"):]) if "Period line" in y else None
    if not m: sys.exit(f"{dash}: no period line markdown found")
    lines = [l.strip() for l in m.group(1).split("\n") if l.strip() and not l.strip().startswith("#")]
    return " ".join(lines)
def resolve(body, rng):
    req = {"body": body}
    if rng: req["additionalTimeRange"] = rng
    return json.loads(subprocess.check_output(["curl", "-s", "-m", "30", "-X", "POST", "127.0.0.1:9009/v1/instances/default/queries/resolve-templated-string", "-H", "content-type: application/json", "-d", json.dumps(req)], text=True))
now = datetime.datetime.now(datetime.timezone.utc); iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ"); fmt = lambda s: s[:16].replace("T", " ")
periods = [("all time", None), ("last 6 hours", {"start": iso(now - datetime.timedelta(hours=6)), "end": iso(now)}), ("last 7 days", {"start": iso(now - datetime.timedelta(days=7)), "end": iso(now)}),
           ("27 Nov 2026", {"start": "2026-11-27T00:00:00Z", "end": "2026-11-28T00:00:00Z"}), ("empty period (2030)", {"start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"})]
SQL = {"wallets": "select to_char(min(t), 'YYYY-MM-DD HH24:MI'), to_char(max(t), 'YYYY-MM-DD HH24:MI') from (select inserted_at t from transaction_events where tenant_id = '%s' and inserted_at >= '%%s' and inserted_at < '%%s' union all select coalesce(committed_at, inserted_at) from wallet_operation_results where tenant_id = '%s' and operation_type like 'withdrawal_%%%%' and coalesce(committed_at, inserted_at) >= '%%s' and coalesce(committed_at, inserted_at) < '%%s') x" % (T, T)}
bad = 0
for dash in ("wallets", "activity"):
    body = template(dash)
    for lab, rng in periods:
        got = resolve(body, rng).get("body", "ERROR")
        lo, hi = (rng["start"][:19].replace("T", " "), rng["end"][:19].replace("T", " ")) if rng else ("1970-01-01", "2999-01-01")
        if dash == "wallets":
            # Wallets operations = money events + R2 commands + refused callbacks (security_events signature_rejected)
            q = "select to_char(min(t), 'YYYY-MM-DD HH24:MI'), to_char(max(t), 'YYYY-MM-DD HH24:MI') from (select inserted_at t from transaction_events where tenant_id = '%s' union all select coalesce(committed_at, inserted_at) from wallet_operation_results where tenant_id = '%s' and operation_type like 'withdrawal_%%' union all select inserted_at from security_events where tenant_id = '%s' and event_type = 'signature_rejected') x where t >= '%s' and t < '%s'" % (T, T, T, lo, hi)
        else:
            q = "select to_char(min(t), 'YYYY-MM-DD HH24:MI'), to_char(max(t), 'YYYY-MM-DD HH24:MI') from (select e.inserted_at t from transaction_events e join wallets w on w.id = e.wallet_id where w.tenant_id = '%s' union all select coalesce(r.committed_at, r.inserted_at) from wallet_operation_results r join wallets w on w.tenant_id = r.tenant_id and w.user_id = r.player_id where r.tenant_id = '%s' and r.operation_type like 'withdrawal_%%') x where t >= '%s' and t < '%s'" % (T, T, lo, hi)
        f, l = (pg(q).split("\t") + ["", ""])[:2]
        exp = "**Data in this period (UTC):** " + (f"{f} – {l}" if f else "no operations in this period")
        ok = got == exp; bad += not ok
        print(f"{'ok  ' if ok else 'DIFF'} {dash:9s} {lab:20s} -> {got}" + ("" if ok else f"   (SQL expects: {exp})"))
sys.exit(1 if bad else 0)
