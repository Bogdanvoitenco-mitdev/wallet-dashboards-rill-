#!/usr/bin/env python3
"""S6/T3 (A02: provider and source IP first/last seen added; distinct unregistered providers are proven on a scratch copy in negative_proof.sh because the demo has only the registered demo-provider): every number of the Security dashboard equals independent read-only SQL on the demo database.
Side A: SELECT-only SQL written straight on security_events (NOT the model SQL), run with psql in a read-only session in the demo Postgres container.
Side B: the Docker Rill's metrics view security_metrics through `.tools/rill query --local --resolver metrics_sql` (what the dashboard reads), also under filter paths (event type, level, provider).
Compared: table 1 (per event type: events, level counts, first/last seen), table 2 (per provider and source IP: events, refused, provider total, IP total, first/last seen), the chart (events per UTC hour per type),
the level counts, and the DISPLAYED text of every event row of table 3 (detail fields and the What happened sentence) against an independent Python rendering of the same rules. Exit 0 only when all are equal."""
import csv, io, subprocess, sys, re
ROOT = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
T = "de0de0de-0000-4000-8000-000000000001"
REFUSED = {"signature_rejected", "ip_rejected", "provider_rejected", "credential_rejected"}; KEYS = {"key_registered", "key_rotated", "key_deactivated"}

def pg(sql):
    out = subprocess.check_output(["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "wallet-e2e-demo-postgres-1", "psql", "-U", "postgres", "-d", "casino_wallet_prod", "-A", "-F", "\t", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql], text=True)
    return [l.split("\t") for l in out.strip().splitlines() if l]
def rill(sql):
    out = subprocess.check_output([f"{ROOT}/.tools/rill", "query", "--local", "--resolver", "metrics_sql", "--properties", f"sql={sql}", "--limit", "5000", "--format", "csv"], text=True, cwd=ROOT)
    return list(csv.DictReader(io.StringIO(out)))
rows, bad = [], 0
def cmp(name, a, b):
    global bad
    ok = str(a) == str(b); bad += (not ok); rows.append((name, str(a), str(b), "equal" if ok else "DIFFERENT"))

ev = pg(f"select id::text, event_type, provider_id, source_ip, to_char(inserted_at,'YYYY-MM-DD HH24:MI:SS'), to_char(date_trunc('hour', inserted_at),'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), coalesce(details->>'reason','~'), coalesce(details->>'method','~'), coalesce(details->>'path','~') from security_events where tenant_id='{T}' order by id")
def lvl(t): return "Refused" if t in REFUSED else "OK" if t in KEYS else "Mismatch"
REASON = {"invalid_signature": "invalid signature", "missing_signature": "missing signature"}  # the values present in the demo data; the model maps the full closed list
paths = {"all": "", "event type signature_rejected": " where event_type IN ('signature_rejected')", "level OK": " where level_name IN ('OK')", "level Refused": " where level_name IN ('Refused')", "level Mismatch": " where level_name IN ('Mismatch')"}
def sel(rec, tf):  # independent filter on the SQL side
    return [e for e in rec if tf(e)]
tfs = {"all": lambda e: True, "event type signature_rejected": lambda e: e[1] == "signature_rejected", "level OK": lambda e: lvl(e[1]) == "OK", "level Refused": lambda e: lvl(e[1]) == "Refused", "level Mismatch": lambda e: lvl(e[1]) == "Mismatch"}

# table 1 and level counts under every path
for lab, w in paths.items():
    exp = {}
    for e in sel(ev, tfs[lab]): exp[e[1]] = exp.get(e[1], 0) + 1
    got = {r["event_type"]: r for r in rill(f"select event_type, events, refused_events, ok_events, mismatch_events from security_metrics{w}")}
    cmp(f"T1 [{lab}] event types listed", len(exp), len(got))
    for t, n in exp.items():
        r = got.get(t, {}); cmp(f"T1 [{lab}] {t} events", n, r.get("events", "missing"))
        cmp(f"T1 [{lab}] {t} level counts (refused/ok/mismatch)", f"{n if t in REFUSED else 0}/{n if t in KEYS else 0}/{n if lvl(t) == 'Mismatch' else 0}", f"{r.get('refused_events')}/{r.get('ok_events')}/{r.get('mismatch_events')}")
# first / last seen per type (repeated, not filtered) and per provider+IP
first = {}; last = {}
for e in ev:
    first[e[1]] = min(first.get(e[1], e[4]), e[4]); last[e[1]] = max(last.get(e[1], e[4]), e[4])
for r in rill("select event_type, type_first_seen, type_last_seen from security_metrics"):
    cmp(f"T1 {r['event_type']} first / last seen", f"{first[r['event_type']]} / {last[r['event_type']]}", f"{r['type_first_seen']} / {r['type_last_seen']}")
# table 2
pair = {}
for e in ev: pair.setdefault((e[2], e[3]), []).append(e)
provn = {}; ipn = {}
for e in ev: provn[e[2]] = provn.get(e[2], 0) + 1; ipn[e[3]] = ipn.get(e[3], 0) + 1
for lab, w in {"all": "", "provider click demo-provider": " where provider_id IN ('demo-provider')", "event type key_registered": " where event_type IN ('key_registered')"}.items():
    tf = {"all": lambda e: True, "provider click demo-provider": lambda e: e[2] == "demo-provider", "event type key_registered": lambda e: e[1] == "key_registered"}[lab]
    got = {(r["provider_id"], r["source_ip"]): r for r in rill(f"select provider_id, source_ip, events, refused_events, prov_events, ip_events, pair_first_seen, pair_last_seen, prov_first_seen, prov_last_seen, ip_first_seen, ip_last_seen from security_metrics{w}")}
    exp = {}
    for e in ev:
        if tf(e): exp.setdefault((e[2], e[3]), []).append(e)
    cmp(f"T2 [{lab}] provider/IP rows listed", len(exp), len(got))
    for k, es in exp.items():
        r = got.get(k, {}); allp = pair[k]
        cmp(f"T2 [{lab}] {k[0]} / {k[1]} events (refused)", f"{len(es)} ({sum(1 for e in es if e[1] in REFUSED)})", f"{r.get('events')} ({r.get('refused_events')})")
        cmp(f"T2 [{lab}] {k[0]} / {k[1]} provider total / IP total", f"{provn[k[0]]} / {ipn[k[1]]}", f"{r.get('prov_events')} / {r.get('ip_events')}")
        cmp(f"T2 [{lab}] {k[0]} / {k[1]} first / last seen", f"{min(e[4] for e in allp)} / {max(e[4] for e in allp)}", f"{r.get('pair_first_seen')} / {r.get('pair_last_seen')}")
        pe = [e for e in ev if e[2] == k[0]]; ie = [e for e in ev if e[3] == k[1]]
        cmp(f"T2 [{lab}] provider {k[0]} first / last seen", f"{min(e[4] for e in pe)} / {max(e[4] for e in pe)}", f"{r.get('prov_first_seen')} / {r.get('prov_last_seen')}")
        cmp(f"T2 [{lab}] source IP {k[1]} first / last seen", f"{min(e[4] for e in ie)} / {max(e[4] for e in ie)}", f"{r.get('ip_first_seen')} / {r.get('ip_last_seen')}")
# chart: events per hour per type (the chart query), also under the event type filter
for lab, w, tf in (("all", "", lambda e: True), ("event type signature_rejected", " where event_type IN ('signature_rejected')", lambda e: e[1] == "signature_rejected")):
    exp = {}
    for e in ev:
        if tf(e): exp[(e[5], e[1])] = exp.get((e[5], e[1]), 0) + 1
    got = {(r["hour_bucket"], r["event_type"]): r["events"] for r in rill(f"select hour_bucket, event_type, events from security_metrics{w}")}
    cmp(f"Chart [{lab}] hour/type bars listed", len(exp), len(got))
    for k, n in sorted(exp.items()): cmp(f"Chart [{lab}] {k[0]} {k[1]}", n, got.get(k, "missing"))
# table 3: the displayed text of every event
got = {r["op_id"]: r for r in rill("select op_id, detail_reason, detail_method, detail_path, level_name, level_reason, what_happened from security_metrics")}
badrows = 0
for id_, t, prov, ip, ts, hb, reason, method, path in ev:
    if t in REFUSED:
        rt = REASON.get(reason, "other"); exp = (rt, method if method in ("GET", "POST", "PUT", "PATCH", "DELETE") else "", path if re.fullmatch(r"/[A-Za-z0-9_./-]{0,79}", path) else "(hidden)")
        sentence = f"The wallet refused a {method} request to {path} from {ip} (provider {prov}): {rt}."
    else:
        exp = ("", "", ""); sentence = f"A provider key was {t[4:] if False else {'key_registered': 'registered', 'key_rotated': 'rotated'}.get(t, 'deactivated')} for provider {prov} (from {ip})."
    r = got.get(id_)
    if not r or (r["detail_reason"], r["detail_method"], r["detail_path"]) != exp or r["what_happened"] != sentence or r["level_name"] != lvl(t): badrows += 1
cmp("T3 events listed", len(ev), len(got)); cmp("T3 events whose displayed detail fields / sentence / level differ from the independent rendering", 0, badrows)
cmp("T3 free-text deactivation reason never shown (events whose sentence contains it)", 0, sum(1 for r in got.values() if "e2e lab reset" in r["what_happened"] or "e2e lab reset" in r["detail_reason"]))

w = max(len(r[0]) for r in rows)
out = [f"{'number':<{w}}  {'SQL on the demo DB':>30}  {'Rill metrics (dashboard)':>30}  result"] + [f"{n:<{w}}  {a:>30}  {b:>30}  {s}" for n, a, b, s in rows] + [f"{len(rows)} numbers compared, {bad} different"]
print("\n".join(out)); open(f"{ROOT}/docs/rill-evidence/security/side-by-side.txt", "w").write("\n".join(out) + "\n"); sys.exit(1 if bad else 0)
