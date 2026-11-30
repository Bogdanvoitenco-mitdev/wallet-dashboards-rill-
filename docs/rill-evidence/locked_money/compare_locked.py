#!/usr/bin/env python3
"""S6/T2: every number of the Locked money dashboard equals independent read-only SQL on the demo database.
Side A: SELECT-only SQL written straight on balance_locks and wallets (NOT the model SQL), run with psql in a read-only session in the demo Postgres container.
Side B: the Docker Rill's metrics view locked_metrics through `.tools/rill query --local --resolver metrics_sql` (what the dashboard reads), also under the filter paths of the dashboard
(pinned level OK / Mismatch, a table-2 click, pinned status active): table 1 must not change. Age buckets depend on the clock: the model is refreshed every 2 minutes, so a lock
within 2 minutes of an hour boundary could differ; this script reports that instead of hiding it. Exit 0 only when every number is equal. Output: side-by-side.txt."""
import csv, io, json, subprocess, sys
from decimal import Decimal
ROOT = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
T, B = "de0de0de-0000-4000-8000-000000000001", "demo-brand"
S = Decimal("1e-18")

def pg(sql):
    out = subprocess.check_output(["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "wallet-e2e-demo-postgres-1", "psql", "-U", "postgres", "-d", "casino_wallet_prod", "-A", "-F", "\t", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql], text=True)
    return [l.split("\t") for l in out.strip().splitlines() if l]

def rill(sql):
    out = subprocess.check_output([f"{ROOT}/.tools/rill", "query", "--local", "--resolver", "metrics_sql", "--properties", f"sql={sql}", "--limit", "1000", "--format", "csv"], text=True, cwd=ROOT)
    return list(csv.DictReader(io.StringIO(out)))

def fmt(x):
    d = Decimal(x) * S
    return "0" if d == 0 else format(d.normalize(), "f")

rows, bad = [], 0
def cmp(name, a, b):
    global bad
    ok = str(a) == str(b); bad += (not ok); rows.append((name, str(a), str(b), "equal" if ok else "DIFFERENT"))

L = f"tenant_id='{T}' and brand_id='{B}'"
sql1 = f"""select currency, count(*) filter (where status='active'), coalesce(sum(amount) filter (where status='active'),0), count(*) filter (where status='consumed'),
 count(*) filter (where status='released'), count(*) filter (where status='expired'), count(distinct wallet_id) filter (where status='active') from balance_locks where {L} group by currency order by 1"""
now = "(now() at time zone 'utc')"
red_locks = {r[0]: int(r[1]) for r in pg(f"select currency, count(*) from balance_locks where {L} and status='active' and expires_at is not null and expires_at < {now} group by 1")}
wal = f"""select w.currency, w.id, w.locked_balance, w.real_balance, coalesce((select sum(l.amount) from balance_locks l where l.wallet_id=w.id and l.status='active'),0) from wallets w
 where w.tenant_id='{T}' and w.brand_id='demo-brand'"""
wrows = pg(wal)
w_red, w_tot, w_reason = {}, {}, {}
for cur, wid, lb, rb, s in wrows:
    lb, rb, s = Decimal(lb), Decimal(rb), Decimal(s)
    w_tot[cur] = w_tot.get(cur, 0) + 1
    reasons = [r for r, f in (("Locked balance differs from active locks", lb != s), ("More locked than the wallet has", lb > rb)) if f]
    if reasons:
        w_red[cur] = w_red.get(cur, 0) + 1; k = "; ".join(reasons); w_reason[k] = w_reason.get(k, 0) + 1
tot_locks = {r[0]: int(r[1]) for r in pg(f"select currency, count(*) from balance_locks where {L} group by 1")}

paths = {"all": "", "pinned level OK": " where level_name IN ('OK')", "pinned level Mismatch": " where level_name IN ('Mismatch')", "table 2 click OK · Lock": " where level_key IN ('⚪ OK · Lock')", "pinned status active": " where status IN ('active')"}
cols = "currency, cur_active_locks, cur_active_sum_exact, cur_consumed_locks, cur_released_locks, cur_expired_locks, cur_wallets_with_active, mismatch_rows, ok_rows"
res = {k: {r["currency"]: r for r in rill(f"select {cols} from locked_metrics{w}")} for k, w in paths.items()}
sqlcur = pg(sql1)
# every demo wallet produces a row now, so currencies with wallets but no lock also appear (zeros)
for (cw,) in pg(f"select distinct currency from wallets where tenant_id='{T}' and brand_id='demo-brand' order by 1"):
    if cw not in {r[0] for r in sqlcur}: sqlcur.append([cw, '0', '0', '0', '0', '0', '0'])
sqlcur.sort()
for cur, a, asum, con, rel, exp, wa in sqlcur:
    mism = red_locks.get(cur, 0) + w_red.get(cur, 0); ok = tot_locks.get(cur, 0) - red_locks.get(cur, 0) + w_tot.get(cur, 0) - w_red.get(cur, 0)
    for k, d in res.items():
        r = d.get(cur)
        if k == "pinned level Mismatch" and mism == 0:  # nothing red: no row can match the filter, so the table is empty by design (healthy)
            cmp(f"T1 {cur} no row under {k} (0 mismatches)", "absent", "present" if r else "absent"); continue
        if k in ("table 2 click OK · Lock", "pinned status active") and tot_locks.get(cur, 0) == 0:  # a currency with wallets but no lock has no lock row: the lock-only filters leave nothing
            cmp(f"T1 {cur} no row under {k} (no locks in this currency)", "absent", "present" if r else "absent"); continue
        if r is None: cmp(f"T1 {cur} row present ({k})", "present", "MISSING"); continue
        sfx = "" if k == "all" else f" under {k}"
        cmp(f"T1 {cur} active locks{sfx}", a, r["cur_active_locks"]); cmp(f"T1 {cur} active amount{sfx}", fmt(asum), r["cur_active_sum_exact"])
        cmp(f"T1 {cur} consumed{sfx}", con, r["cur_consumed_locks"]); cmp(f"T1 {cur} released{sfx}", rel, r["cur_released_locks"]); cmp(f"T1 {cur} expired{sfx}", exp, r["cur_expired_locks"])
        cmp(f"T1 {cur} wallets with an active lock{sfx}", wa, r["cur_wallets_with_active"])
    r = res["all"][cur]
    cmp(f"T1 {cur} mismatches (locks {red_locks.get(cur,0)} + wallets {w_red.get(cur,0)})", mism, r["mismatch_rows"]); cmp(f"T1 {cur} OK", ok, r["ok_rows"])
cmp("T1 currencies listed", len(sqlcur), len(res["all"]))

# table 2: level . reason
exp2 = {}
if sum(red_locks.values()): exp2["🔴 Mismatch · Lock expired but still active"] = sum(red_locks.values())
for k, v in w_reason.items(): exp2[f"🔴 Mismatch · {k}"] = v
exp2["⚪ OK · Lock"] = sum(tot_locks.values()) - sum(red_locks.values()); exp2["⚪ OK · Wallet"] = sum(w_tot.values()) - sum(w_red.values())
got = {r["level_key"]: r["checked_rows"] for r in rill("select level_key, checked_rows from locked_metrics")}
for k, v in exp2.items():
    if v: cmp(f"T2 {k}", v, got.get(k, 0))
cmp("T2 rows listed", sum(1 for v in exp2.values() if v), len(got))
cmp("Tile mismatches (locks + wallets)", sum(red_locks.values()) + sum(w_red.values()), rill("select mismatch_rows from locked_metrics")[0]["mismatch_rows"])

# age view: the chart counts active locks per bucket (measure active_locks) and table 4 lists EVERY active lock with its exact amount as TEXT (dimension amount_exact), under every filter.
# The DISPLAYED text is compared with SQL as text (no float anywhere): table 4's amount text per lock, and the chart's per-bucket exact total text, produced by running the dashboard's own chart
# expressions (chart_total.py, node) on the three integer measures amt_whole / amt_hi / amt_lo that Rill returns under the same filter.
def age_sql(extra=""):
    return f"""select l.id::text, l.currency, case when e < 3600 then '0–1 h' when e < 86400 then '1–24 h' else '> 24 h' end b, l.amount from
 (select l.*, extract(epoch from ({now} - l.inserted_at)) e from balance_locks l) l where {L.replace("tenant_id", "l.tenant_id").replace("brand_id", "l.brand_id")} and l.status='active' {extra} order by 1"""
top_user = pg(f"select user_id from balance_locks where {L} and status='active' group by user_id order by count(*) desc, user_id limit 1")[0][0]
top_user_wallet = pg(f"select wallet_id from balance_locks where {L} and status='active' and user_id='{top_user}' limit 1")[0][0]
age_paths = {"all rows": ("", ""), "pinned level OK": (" and level_name IN ('OK')", ""), "pinned level Mismatch": (" and level_name IN ('Mismatch')", f" and l.expires_at is not null and l.expires_at < {now}"),
             f"filter user {top_user}": (f" and user_id IN ('{top_user}')", f" and l.user_id = '{top_user}'"), f"filter wallet of {top_user}": (f" and wallet_id IN ('{top_user_wallet}')", f" and l.wallet_id = '{top_user_wallet}'"),
             "filter lock type withdrawal": (" and lock_type IN ('withdrawal')", " and l.lock_type = 'withdrawal'")}
for lab, (rf, sf) in age_paths.items():
    exp_rows = pg(age_sql(sf))
    got = {r["op_id"]: r for r in rill(f"select age_bucket, currency, amount_exact, op_id from locked_metrics where row_kind IN ('lock') AND status IN ('active'){rf}")}
    chart = json.loads(subprocess.check_output([sys.executable, f"{ROOT}/docs/rill-evidence/locked_money/chart_total.py"], text=True, input=json.dumps(
        [{k: (int(v) if k in ("active_locks", "amt_whole", "amt_hi", "amt_lo") else v) for k, v in r.items()} for r in rill(f"select age_bucket, currency, active_locks, amt_whole, amt_hi, amt_lo from locked_metrics where row_kind IN ('lock') AND status IN ('active'){rf}")])))
    cnt = {(r["currency"], r["age_bucket"]): r for r in chart}
    bad_rows = [i for i, c, bk, amt in exp_rows if i not in got or got[i]["amount_exact"] != fmt(amt) or got[i]["age_bucket"] != bk]
    cmp(f"Age [{lab}] chart bars listed", len(sums_keys := {(c, bk) for _, c, bk, _ in exp_rows}), len(cnt))
    cmp(f"Age [{lab}] locks listed", len(exp_rows), len(got)); cmp(f"Age [{lab}] lock rows whose displayed amount text / bucket differ from SQL", 0, len(bad_rows))
    sums = {}
    for i, c, bk, amt in exp_rows: sums[(c, bk)] = sums.get((c, bk), 0) + Decimal(amt)
    for (c, bk), v in sorted(sums.items()):
        n = sum(1 for i, c2, b2, a2 in exp_rows if (c2, b2) == (c, bk))
        x = cnt.get((c, bk))
        cmp(f"Age [{lab}] {c} {bk} chart count", n, x["active_locks"] if x else "missing"); cmp(f"Age [{lab}] {c} {bk} chart exact total text (the chart's own expressions)", fmt(v), x["total_text"] if x else "missing")

w = max(len(r[0]) for r in rows)
out = [f"{'number':<{w}}  {'SQL on the demo DB':>26}  {'Rill metrics (dashboard)':>26}  result"] + [f"{n:<{w}}  {a:>26}  {b:>26}  {s}" for n, a, b, s in rows] + [f"{len(rows)} numbers compared, {bad} different"]
print("\n".join(out)); open(f"{ROOT}/docs/rill-evidence/locked_money/side-by-side.txt", "w").write("\n".join(out) + "\n"); sys.exit(1 if bad else 0)
