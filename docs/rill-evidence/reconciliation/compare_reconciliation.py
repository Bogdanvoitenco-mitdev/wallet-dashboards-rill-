#!/usr/bin/env python3
"""S6/T8: every number of the Reconciliation dashboard equals independent read-only SQL on the demo database.
Side A: SELECT-only SQL written straight on reconciliation_runs / reconciliation_discrepancies / wallets / ledger_* (NOT the model SQL), run with psql in a read-only session in the demo Postgres container; texts are rendered again in Python.
Side B: the Docker Rill's metrics views recon_runs_metrics, recon_state_metrics, recon_check_metrics (what the canvas reads), through the resolver API (metrics_sql), also under the pinned operator filter and a time range.
Check the checker: the ledger side is compared with independent ledger SQL; the Wallets side is compared with what the Wallets dashboard itself shows (wallets_metrics: wallet rows at level Mismatch and their Mismatch operations), because that logic is the Wallets model's and must not be duplicated.
Exit 0 only when every number is equal. Output: the side-by-side table (docs/rill-evidence/reconciliation/side-by-side.txt)."""
import json, os, re, subprocess, sys, time, urllib.request
from decimal import Decimal
T, OTHER = "de0de0de-0000-4000-8000-000000000001", "115ae229-4868-4726-8fbc-94c0b551750f"
S = Decimal("1e-18")
URL = os.environ.get("RILL_URL", "http://127.0.0.1:9009") + "/v1/instances/default/query/resolver"
DB = os.environ.get("PG_DB", "casino_wallet_prod")  # the scratch proof points both at its scratch copy
OUT = os.environ.get("COMPARE_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "side-by-side.txt"))
PLAIN = lambda x, pat: x if re.fullmatch(pat, x) else "(hidden)"  # free text is never shown: only a plain id

def pg(sql):
    out = subprocess.check_output(["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "wallet-e2e-demo-postgres-1", "psql", "-U", "postgres", "-d", DB, "-A", "-F", "\t", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql], text=True)
    return [l.split("\t") for l in out.strip("\n").splitlines() if l != ""]
def rill(sql, tr=None):
    if tr:  # a picker range: the call the canvas markdown makes (resolve-templated-string with additionalTimeRange), the only call that carries the range
        r = urllib.request.Request(URL.replace("/query/resolver", "/queries/resolve-templated-string"), json.dumps({"body": '{{ metrics_sql "' + sql.replace('"', '\\"') + '" }}', "additionalTimeRange": tr}).encode(), {"Content-Type": "application/json"})
        v = json.load(urllib.request.urlopen(r, timeout=60))["body"].strip()
        return [{"runs": v}]
    body = {"resolver": "metrics_sql", "resolverProperties": {"sql": sql}, "limit": 5000}
    r = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=60)).get("data", [])
def ex(x): d = (Decimal(x) * S).normalize(); return "0" if d == 0 else format(d, "f")
rows, bad = [], 0
def cmp(name, a, b):
    global bad
    ok = str(a) == str(b); bad += (not ok); rows.append((name, str(a), str(b), "equal" if ok else "DIFFERENT"))
NOW = time.time()

# ---- runs
runs = pg("select id, coalesce(tenant_id,'(no operator)'), status, to_char(started_at,'YYYY-MM-DD HH24:MI:SS'), wallets_checked, wallets_divergent, wallets_skipped, triggered_by, dimension, to_char(started_at,'MM-DD HH24:MI:SS') from reconciliation_runs order by started_at, id")
got = {r["run_id"]: r for r in rill("select run_id, tenant_id, run_status, run_when, run_label, triggered_by, dimension, wallets_checked, wallets_divergent, wallets_skipped from recon_runs_metrics where row_kind = 'run'")}
cmp("runs listed", len(runs), len(got))
for rid, ten, st, when, c, dv, sk, trg, dim, lab in runs:
    g = got.get(rid, {})
    cmp(f"run {rid[:8]} operator/status/started/trigger/check", f"{ten}|{st}|{when}|{trg}|{dim}", f"{g.get('tenant_id')}|{g.get('run_status')}|{g.get('run_when')}|{g.get('triggered_by')}|{g.get('dimension')}")
    cmp(f"run {rid[:8]} label", f"{ten[:8]} {lab}", g.get("run_label"))
    cmp(f"run {rid[:8]} checked/divergent/skipped", f"{c}/{dv}/{sk}", f"{g.get('wallets_checked')}/{g.get('wallets_divergent')}/{g.get('wallets_skipped')}")
for ten in (T, OTHER):  # pinned operator filter
    n = [r for r in runs if r[1] == ten]; g = rill(f"select runs, runs_completed, wallets_checked, wallets_divergent, wallets_skipped from recon_runs_metrics where tenant_id IN ('{ten}')")[0]
    cmp(f"[{ten[:8]}] runs/completed/checked/divergent/skipped", f"{len(n)}/{sum(r[2]=='completed' for r in n)}/{sum(int(r[4]) for r in n)}/{sum(int(r[5]) for r in n)}/{sum(int(r[6]) for r in n)}", f"{g['runs']}/{g['runs_completed']}/{g['wallets_checked']}/{g['wallets_divergent']}/{g['wallets_skipped']}")
# time range: runs of the last 6 hours / all time (period applies to the run start)
for lab, sec, rng in (("last 6 hours", 6 * 3600, {"start": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 6 * 3600)), "end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + 60))}),):
    exp = int(pg(f"select count(*) from reconciliation_runs where started_at >= now() at time zone 'utc' - interval '{sec} seconds'")[0][0])
    g = rill("select runs from recon_runs_metrics", rng)
    cmp(f"runs in {lab}", exp, g[0]["runs"] if g else 0)

# ---- operators and health (24 h test, made again here from the independent SQL)
ops = pg("""select t.tid, (select count(*) from wallets w where w.tenant_id = t.tid), (select count(*) from reconciliation_runs r where coalesce(r.tenant_id,'(no operator)') = t.tid),
  (select r.status from reconciliation_runs r where coalesce(r.tenant_id,'(no operator)') = t.tid order by r.started_at desc, r.id limit 1),
  (select to_char(r.started_at,'YYYY-MM-DD HH24:MI:SS') from reconciliation_runs r where coalesce(r.tenant_id,'(no operator)') = t.tid order by r.started_at desc, r.id limit 1),
  (select to_char(r.completed_at,'YYYY-MM-DD HH24:MI:SS') || '|' || extract(epoch from r.completed_at)::bigint || '|' || r.wallets_checked || ' checked, ' || r.wallets_divergent || ' divergent, ' || r.wallets_skipped || ' skipped' from reconciliation_runs r where coalesce(r.tenant_id,'(no operator)') = t.tid and r.status = 'completed' and r.completed_at is not null order by r.completed_at desc, r.id limit 1)
  from (select tenant_id as tid from wallets union select coalesce(tenant_id,'(no operator)') from reconciliation_runs union select tenant_id from reconciliation_discrepancies) t order by 1""")
gop = {r["tenant_id"]: r for r in rill("select tenant_id, health, last_status, last_started_when, last_done_when, last_result, runs_total, op_wallets from recon_state_metrics where row_kind IN ('operator')")}
cmp("operators listed", len(ops), len(gop)); overdue = 0
for tid, nw, nr, st, started, done in ops:
    when, ep, res = (done.split("|") + ["", ""])[:3] if done else ("never", None, "")
    red = ep is None or NOW - int(ep) > 86400; overdue += red
    g = gop.get(tid, {})
    cmp(f"operator {tid[:8]} health", "🔴 No reconciliation run in the last 24 hours" if red else "⚪ A run completed in the last 24 hours", g.get("health"))
    cmp(f"operator {tid[:8]} last status / started / completed / result", f"{st or 'no run yet'}|{started or ''}|{when}|{res}", f"{g.get('last_status')}|{g.get('last_started_when')}|{g.get('last_done_when')}|{g.get('last_result')}")
    cmp(f"operator {tid[:8]} runs / wallets", f"{nr}/{nw}", f"{g.get('runs_total')}/{g.get('op_wallets')}")
cmp("operators without a run in 24 h", overdue, rill("select overdue_operators from recon_state_metrics")[0]["overdue_operators"])

# ---- discrepancies
d = pg("""select id, tenant_id, user_id, wallet_id, currency, expected_balance, actual_balance, divergence, severity, status, coalesce(root_cause_category,''), coalesce(resolved_by,''), coalesce(to_char(resolved_at,'YYYY-MM-DD HH24:MI:SS'),''),
  coalesce(to_char(resolved_at,'YYYY-MM-DD HH24:MI'),''), coalesce(resolution_type,''), to_char(inserted_at,'YYYY-MM-DD HH24:MI:SS'), extract(epoch from inserted_at)::bigint from reconciliation_discrepancies order by inserted_at, id""")
gd = {r["disc_id"]: r for r in rill("select disc_id, tenant_id, user_id, wallet_id, currency, expected_exact, actual_exact, difference_exact, severity, disc_status, status_class, root_cause, resolved_by, resolved_when, resolution_type, opened_when, days_open, what_happened from recon_state_metrics where row_kind IN ('discrepancy')")}
cmp("discrepancies listed", len(d), len(gd))
OPEN = ("open", "investigating"); sev_ok = {"info", "warning", "critical", "emergency"}
tot = {}
for (i, ten, user, wid, cur, e, a, dv, sev, st, rc, rby, rwhen, rmin, rtype, opened, ep) in d:
    g = gd.get(i, {}); isopen = st in OPEN
    rcx = PLAIN(rc, r"[a-z0-9_]{1,40}") if rc else "(none given)"; rbyx = PLAIN(rby, r"[A-Za-z0-9_-]{1,40}") if rby else ""; rtypex = PLAIN(rtype, r"[a-z0-9_]{1,40}") if rtype else ""
    cmp(f"disc {i[:8]} operator/user/wallet/currency", f"{ten}|{user}|{wid}|{cur}", f"{g.get('tenant_id')}|{g.get('user_id')}|{g.get('wallet_id')}|{g.get('currency')}")
    cmp(f"disc {i[:8]} expected/actual/difference (exact)", f"{ex(e)}|{ex(a)}|{ex(dv)}", f"{g.get('expected_exact')}|{g.get('actual_exact')}|{g.get('difference_exact')}")
    cmp(f"disc {i[:8]} severity/status/class/root cause", f"{sev}|{st}|{'Open' if isopen else 'Resolved'}|{rcx}", f"{g.get('severity')}|{g.get('disc_status')}|{g.get('status_class')}|{g.get('root_cause')}")
    cmp(f"disc {i[:8]} opened / days open (whole days, cut)", f"{opened}|{int((NOW - int(ep)) // 86400) if isopen else ''}", f"{g.get('opened_when')}|{g.get('days_open')}")
    cmp(f"disc {i[:8]} resolved by/at/type", f"{rbyx}|{rwhen}|{rtypex}", f"{g.get('resolved_by')}|{g.get('resolved_when')}|{g.get('resolution_type')}")
    what = (f"The wallet check found that the wallet of user {user} ({cur}) should hold {ex(e)} but holds {ex(a)}, a difference of {ex(dv)} (actual minus expected). Severity: {sev}. Root cause: {PLAIN(rc, r'[a-z0-9_]{1,40}') if rc else 'not given'}. "
            + (f"Not resolved yet (status {st})." if isopen else f"Closed as {st}" + (f" on {rmin} UTC" if rmin else "") + "."))
    cmp(f"disc {i[:8]} What happened", what, g.get("what_happened"))
    for k in (('c', ten, cur), ('s', ten, cur, sev), ('r', ten, cur, PLAIN(rc, r'[a-z0-9_]{1,40}') if rc else '')):
        t = tot.setdefault(k, [0, 0, 0, 0]); t[0 if isopen else 1] += int(dv); t[2 if isopen else 3] += 1
# The "Amount still open" tile is a chart: the displayed text is produced by the chart's OWN transform (parsed out of the canvas file, evaluated in node), on the rows the chart's own metrics_sql returns,
# under every filter path (none, severity, currency, casino, root cause, status). Expected: independent Python grouping of the SQL rows (Decimal, exact), open problems only.
ROOT = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
Y = open(f"{ROOT}/rill/dashboards/reconciliation.yaml").read(); CH = Y.split("custom_chart:\n")[1:]  # [0] = the verdict chart, [1] = the amount chart
def chart_of(i):
    blk = CH[i]; sql = blk.split("- |\n")[1].split("\n")[0].strip(); sp = blk.split("vega_spec: |\n")[1]; ls = []
    for l in sp.split("\n"):
        if l and not l.startswith("            "): break
        ls.append(l[12:])
    return sql, json.loads("\n".join(ls))
JS = """const [calcs, rows] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const floor = Math.floor, slice = (s, a, b) => String(s).slice(a, b), replace = (s, re, r) => String(s).replace(re, r);
for (const d of rows) for (const [e, as] of calcs) d[as] = new Function('datum', 'floor', 'slice', 'replace', 'return (' + e + ')')(d, floor, slice, replace);
console.log(JSON.stringify(rows));"""
def shown(where):
    sql, spec = chart_of(1); sql = sql.replace("WHERE row_kind IN ('discrepancy')", "WHERE row_kind IN ('discrepancy')" + where)
    rows = rill(sql); calcs = [(t["calculate"], t["as"]) for t in spec["transform"] if "calculate" in t]
    out = json.loads(subprocess.check_output(["node", "-e", JS], input=json.dumps([[[e, a] for e, a in calcs], rows]), text=True))
    return {r["currency"]: (r["Open problems"], r["Amount"]) for r in out}
def rcx_of(x): return PLAIN(x[10], r"[a-z0-9_]{1,40}") if x[10] else "(none given)"
FILTERS = [("no filter", "", lambda x: True), ("severity = emergency", " AND severity IN ('emergency')", lambda x: x[8] == "emergency"), ("severity = warning", " AND severity IN ('warning')", lambda x: x[8] == "warning"),
           ("currency = USDT", " AND currency IN ('USDT')", lambda x: x[4] == "USDT"), ("casino = Wallet test data", " AND casino IN ('Wallet test data')", lambda x: x[1] == OTHER),
           ("casino = Demo casino", " AND casino IN ('Demo casino')", lambda x: x[1] == T),
           ("root cause = software_bug", " AND root_cause IN ('software_bug')", lambda x: rcx_of(x) == "software_bug"), ("status = investigating", " AND disc_status IN ('investigating')", lambda x: x[9] == "investigating"),
           ("severity = critical + currency = USDT", " AND severity IN ('critical') AND currency IN ('USDT')", lambda x: x[8] == "critical" and x[4] == "USDT")]
for lab, where, pred in FILTERS:
    exp = {}
    for x in d:
        if not pred(x) or x[9] not in OPEN: continue
        v = exp.setdefault(x[4], [0, 0]); v[0] += 1; v[1] += int(x[7])
    e = {k: (str(v[0]), ex(v[1])) for k, v in exp.items()}; got = shown(where)
    cmp(f"amount tile [{lab}] currencies listed", len(e), len(got))
    for k, v in e.items(): cmp(f"amount tile [{lab}] {k} displayed open problems / amount", "/".join(v), "/".join(got.get(k, ("MISSING",) * 2)))
# plain labels of the simplified page
CAS = {T: "Demo casino", OTHER: "Wallet test data"}
SERIOUS = {"emergency": "1 · 🔴 Urgent", "critical": "2 · 🟠 Important"}
gp = {r["disc_id"]: r for r in rill("select disc_id, how_serious, what_plain, days_open from recon_state_metrics where row_kind IN ('discrepancy')")}
for (i, ten, user, wid, cur, e, a, dv, sev, st, rc, rby, rwhen, rmin, rtype, opened, ep) in d:
    g = gp.get(i, {}); isopen = st in OPEN
    cmp(f"plain {i[:8]} how serious (emergency=Urgent, critical=Important, else Minor)", SERIOUS.get(sev, "3 · ⚪ Minor"), g.get("how_serious"))
    cmp(f"plain {i[:8]} What happened", f"The check found that player {user} should have {ex(e)} {cur} but has {ex(a)} (difference {ex(dv)}). " + ("Not fixed yet." if isopen else f"Closed ({st})."), g.get("what_plain"))
gc = {r["tenant_id"]: r for r in rill("select tenant_id, casino, check_status, last_check_result from recon_state_metrics where row_kind IN ('operator')")}
for tid, nw, nr, st, started, done in ops:
    when, ep, res = (done.split("|") + ["", ""])[:3] if done else ("never", None, "")
    red = ep is None or NOW - int(ep) > 86400; g = gc.get(tid, {})
    cmp(f"plain casino {tid[:8]}: label / daily check", f"{CAS.get(tid, 'Casino ' + tid[:8])}|" + ("🔴 No check in the last 24 hours" if red else f"⚪ Last check: {when} UTC"), f"{g.get('casino')}|{g.get('check_status')}")
    if ep is not None: cmp(f"plain casino {tid[:8]}: result of the last check", res.replace(" checked, ", " wallets checked, ").replace(" divergent", " don't add up"), g.get("last_check_result"))
g = rill("select open_discrepancies, resolved_discrepancies, oldest_open_days, discrepancies from recon_state_metrics")[0]
op_e = [int(x[16]) for x in d if x[9] in OPEN]
cmp("KPI open / resolved / total", f"{len(op_e)}/{len(d) - len(op_e)}/{len(d)}", f"{g['open_discrepancies']}/{g['resolved_discrepancies']}/{g['discrepancies']}")
cmp("KPI oldest open (days, cut)", int((NOW - min(op_e)) // 86400) if op_e else 0, g["oldest_open_days"])
gf = rill(f"select open_discrepancies from recon_state_metrics where casino IN ('Wallet test data')")[0]
cmp("operator filter (115ae229): open", sum(x[1] == OTHER and x[9] in OPEN for x in d), gf["open_discrepancies"])

# ---- check the checker
LED = f"""select w.id::text, w.user_id, w.currency, coalesce((select sum(case when a.normal_side='debit' then p.amount*(case p.side when 'debit' then 1 else -1 end) else p.amount*(case p.side when 'credit' then 1 else -1 end) end)
   from ledger_accounts a join ledger_postings p on p.account_id=a.id where a.wallet_id=w.id and a.owner_type='player' and p.basis='cash'
   and ((a.family='asset' and a.pocket='cash') or (a.family='liability' and a.pocket in ('cash','locked')))),0), w.real_balance from wallets w where w.tenant_id='{T}' and w.brand_id='demo-brand' order by 1"""
wal = {r[0]: r for r in pg(LED)}
ledred = {i for i, r in wal.items() if Decimal(r[3]) != Decimal(r[4])}
wred = {r["wallet_id"]: int(r["operations"]) for r in rill("select wallet_id, operations from wallets_metrics where row_kind IN ('operation') and level_name IN ('Mismatch') and wallet_id <> ''")}
wredw = {r["wallet_id"] for r in rill("select wallet_id from wallets_metrics where row_kind IN ('wallet') and level_name IN ('Mismatch')")}
cmp("Wallets dashboard: wallets at Mismatch == wallets that have a Mismatch operation", len(wredw), len(wred)); cmp("  same wallet ids", sorted(wredw), sorted(wred))
opened = {}
for x in d:
    if x[9] in OPEN and x[3]: opened[x[3]] = opened.get(x[3], 0) + 1
lastrun = {r[0]: r for r in ops}.get(T)
done = lastrun[5].split("|") if lastrun and lastrun[5] else None
chk = {r["wallet_id"]: r for r in rill("select wallet_id, verdict, seen_on, ledger_difference_exact, wallet_severity, why, user_id, currency from recon_check_metrics")}
cmp("check: wallets listed", len(wal), len(chk))
cnt = {"us_not": 0, "both": 0, "wonly": 0}
sevr = {}
for x in d:
    if x[9] in OPEN and x[3]: sevr[x[3]] = min(sevr.get(x[3], 9), {"emergency": 1, "critical": 2, "warning": 3, "info": 4}[x[8]])
for wid, (i, user, cur, led, real) in wal.items():
    lr, wr, wo = wid in ledred, wid in wredw, opened.get(wid, 0)
    seen = lr or wr
    verdict = ("🔴 Seen by us and by the wallet check" if wo else "🔴 Seen by us, not seen by the wallet check") if seen else ("🔴 Seen by the wallet check only" if wo else "⚪ Not flagged by either")
    cnt["both" if seen and wo else "us_not" if seen else "wonly" if wo else "us_not"] += 1 if (seen or wo) else 0
    diff = ex(Decimal(led) - Decimal(real))
    why = ""
    if seen:
        why = ("Our dashboards flag this wallet (" + (f"the ledger balance differs from the wallet balance, ledger minus wallet = {diff} {cur}" + ("; " if wr else "") if lr else "") + (f"{wred.get(wid, 0)} operation(s) are marked Mismatch on the Wallets dashboard" if wr else "") + "). ")
        why += (f"The wallet check also has {wo} open discrepancy(ies) for it." if wo else "The wallet check has never completed a run for this operator." if not done else
                f"The wallet check has no open discrepancy for it (its last run, {done[0]} UTC, checked {done[2].split(' checked')[0]} wallets and found {done[2].split(', ')[1].split(' divergent')[0]} divergent). It compares a wallet balance with the wallet's own events and the locked balance with the active locks; it does not read the ledger, so it cannot see these differences.")
    elif wo: why = f"The wallet check has {wo} open discrepancy(ies) for this wallet; our dashboards do not flag it."
    g = chk.get(wid, {})
    if seen or wo or g.get("verdict") != "⚪ Not flagged by either":
        cmp(f"check {user} {cur} {wid[:8]}: verdict / seen on / diff / severity", f"{verdict}|{'Ledger balance and Wallets' if lr and wr else 'Ledger balance' if lr else 'Wallets' if wr else ''}|{diff}|{ {1:'emergency',2:'critical',3:'warning',4:'info'}.get(sevr.get(wid), '') }", f"{g.get('verdict')}|{g.get('seen_on')}|{g.get('ledger_difference_exact')}|{g.get('wallet_severity')}")
        cmp(f"check {user} {cur} {wid[:8]}: Why", why, g.get("why"))
k = rill("select seen_by_us, us_not_wallet, seen_by_both, wallet_only, ledger_red, wallets_red, seen_by_wallet, wallets from recon_check_metrics")[0]
seen_all = ledred | wredw
cmp("KPI seen by us / us not wallet / both / wallet only", f"{len(seen_all)}/{sum(1 for w in seen_all if not opened.get(w))}/{sum(1 for w in seen_all if opened.get(w))}/{sum(1 for w in opened if w in wal and w not in seen_all)}", f"{k['seen_by_us']}/{k['us_not_wallet']}/{k['seen_by_both']}/{k['wallet_only']}")
cmp("KPI ledger red / wallets red / wallet check / wallets", f"{len(ledred)}/{len(wredw)}/{sum(1 for w in opened if w in wal)}/{len(wal)}", f"{k['ledger_red']}/{k['wallets_red']}/{k['seen_by_wallet']}/{k['wallets']}")

# "What did the check miss?": the plain Why of every missed wallet, the verdict line and the extra line, rendered by the deployed canvas templates through the Rill API
gw = {r["wallet_id"]: r for r in rill("select wallet_id, why_plain, casino from recon_check_metrics where verdict IN ('🔴 Seen by us, not seen by the wallet check')")}
missed = {w for w in seen_all if not opened.get(w)}
cmp("missed wallets listed in the table", len(missed), len(gw))
for wid in missed:
    i, user, cur, led, real = wal[wid]; lr, wr = wid in ledred, wid in wredw; diff = ex(Decimal(led) - Decimal(real))
    L = f"The accounting ledger and the wallet balance differ by {diff} {cur} (ledger minus wallet)"; Wl = "an operation on this wallet does not add up (see the Wallets page)"
    exp = (L + ", and " + Wl + "." if lr and wr else L + "." if lr else Wl[0].upper() + Wl[1:] + ".")
    cmp(f"plain missed {user} {cur} {wid[:8]}: Why", exp, gw.get(wid, {}).get("why_plain"))
# The verdict line is a chart (it must follow the Casino filter): it is rendered HEADLESS with vega-lite (render_vega.js; VEGA_DIR = a folder with node_modules vega@5.30.0 vega-lite@5.21.0) from the rows the chart's own two
# metrics_sql queries return under each Casino selection, and compared with independent numbers.
blk = Y.split("custom_chart:\n")[1]; vq = [x.split("\n")[0].strip() for x in blk.split("- |\n")[1:3]]; vs = blk.split("vega_spec: |\n")[1]; vl_ = []
for l in vs.split("\n"):
    if l and not l.startswith("            "): break
    vl_.append(l[12:])
vspec = json.loads("\n".join(vl_))
dem = lambda w: wal[w][0] and True
for lab, sel in (("all casinos", None), ("Demo casino", T), ("Wallet test data", OTHER)):
    where = "" if sel is None else f" WHERE casino IN ('{CAS[sel]}')"
    data = {f"query{i + 1}": rill(q.replace(" ORDER BY", where + " ORDER BY")) for i, q in enumerate(vq)}
    texts = json.loads(subprocess.check_output(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "render_vega.js")], input=json.dumps({"spec": vspec, "data": data}), text=True))
    inc = None if sel is None else [sel]; inA = lambda t: inc is None or t in inc  # every casino, also one the demo data does not have
    nopen = sum(1 for x in d if x[9] in OPEN and inA(x[1])); nmiss = len(missed) if inA(T) else 0
    nboth = nb2 = sum(1 for w in seen_all if opened.get(w)) if inA(T) else 0; nonly = sum(1 for w in opened if w in wal and w not in seen_all) if inA(T) else 0
    over = sum(1 for tid, nw, nr, st, started, done in ops if inA(tid) and (not done or NOW - int(done.split("|")[1]) > 86400))
    l1 = ("🔴 At least one casino has had no daily balance check in the last 24 hours." if over else "✅ The daily balance check is running.") + f" Open problems: {nopen}. Wallets the check missed: {nmiss}."
    exp = [l1] + ([f"Also: problems both we and the check see: {nboth}. Problems only the check sees: {nonly}."] if nboth or nonly else [])
    cmp(f"verdict lines [{lab}]", " / ".join(exp), " / ".join(texts))
w = max(len(r[0]) for r in rows)
out = ["%-*s | %s | %s | %s" % (w, "number", "independent SQL", "dashboard", "result")] + ["%-*s | %s | %s | %s" % (w, a, b[:90], c[:90], dd) for a, b, c, dd in rows]
out.append(f"\n{len(rows)} numbers compared, {bad} different")
open(OUT, "w").write("\n".join(out) + "\n")
print("\n".join(out[-12:] if bad == 0 else [l for l in out if "DIFFERENT" in l or "numbers compared" in l]))
sys.exit(1 if bad else 0)
