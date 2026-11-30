#!/usr/bin/env python3
"""S6/T4: every number of the Wallet activity dashboard equals independent read-only SQL on the demo database.
Side A: SELECT-only SQL written straight on wallets and transaction_events (NOT the model SQL), run with psql in a read-only session in the demo Postgres container.
Side B: the Docker Rill's metrics view activity_metrics through `.tools/rill query --local --resolver metrics_sql` (what the dashboard reads), for the whole history and for three periods
(from 2026-11-27 00:00 UTC, the first hours of 27 Nov, and an empty period), and under currency filters. A02: operations = money events AND R2 withdrawal commands (wallet_operation_results, linked to the wallet like the Wallets dashboard), quiet past periods and the last 6 hours must still show every currency with zeros,
narrow windows where a wallet is active ONLY through an R2 command are asserted, and the Top 10 / bucket tables (a metrics view with no time dimension) are checked through the Rill API under a past and a future window. Compared: table 1 (wallets, new, active, dormant, frozen, exact balance sum), the day chart (new and active per day),
the money chart (the DISPLAYED exact texts of deposits, withdrawals, bets and wins in the period and the wallets' lifetime totals, produced by running the dashboard's own chart expressions on the integer measures Rill returns),
the top 10 lists (order and exact texts), and the balance buckets. Exit 0 only when everything is equal. Output: side-by-side.txt."""
import csv, io, json, subprocess, sys
from decimal import Decimal
ROOT = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
T, B = "de0de0de-0000-4000-8000-000000000001", "demo-brand"
S = Decimal("1e-18")
def pg(sql):
    out = subprocess.check_output(["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "wallet-e2e-demo-postgres-1", "psql", "-U", "postgres", "-d", "casino_wallet_prod", "-A", "-F", "\t", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql], text=True)
    return [l.split("\t") for l in out.strip().splitlines() if l]
def rill(sql):
    prop = '"' + ("sql=" + sql).replace('"', '""') + '"'
    out = subprocess.check_output([f"{ROOT}/.tools/rill", "query", "--local", "--resolver", "metrics_sql", "--properties", prop, "--limit", "5000", "--format", "csv"], text=True, cwd=ROOT)
    return list(csv.DictReader(io.StringIO(out)))
def fmt(x):
    d = Decimal(x) * S
    return "0" if d == 0 else format(d.normalize(), "f")
rows, bad = [], 0
def cmp(name, a, b):
    global bad
    ok = str(a) == str(b); bad += (not ok); rows.append((name, str(a), str(b), "equal" if ok else "DIFFERENT"))

W = f"w.tenant_id='{T}' and w.brand_id='{B}'"
wallets = pg(f"select w.id::text, w.currency, w.status, w.real_balance, to_char(w.inserted_at,'YYYY-MM-DD HH24:MI:SS.US'), w.user_id, w.total_deposited, w.total_withdrawn, w.total_wagered, w.total_won from wallets w where {W} order by 1")
events = pg(f"select e.id::text, e.wallet_id::text, w.currency, e.type, coalesce(e.reference,''), e.amount, to_char(e.inserted_at,'YYYY-MM-DD HH24:MI:SS.US') from transaction_events e join wallets w on w.id=e.wallet_id where {W}")
r2raw = pg(f"select r.id::text, w.id::text, w.currency, r.operation_type, r.status, to_char(coalesce(r.committed_at, r.inserted_at),'YYYY-MM-DD HH24:MI:SS.US'), coalesce(r.result_payload->'posted_legs','[]'::jsonb)::text from wallet_operation_results r left join wallet_operations o on o.id=r.operation_id and o.tenant_id=r.tenant_id and o.brand_id=r.brand_id join wallets w on w.tenant_id=r.tenant_id and w.brand_id=r.brand_id and w.user_id=r.player_id and w.currency=coalesce(o.gameplay_currency,'USDT') where r.tenant_id='{T}' and r.brand_id='{B}' and r.operation_type like 'withdrawal_%'")
def first_debit(legs):
    ds = [l for l in json.loads(legs) if l.get("side") == "debit"]
    return int(min(ds, key=lambda l: int(l["sequence"]))["amount_units"]) if ds else None
r2 = []
for id_, wid, cur, op, st, ts, legs in r2raw:
    amt = first_debit(legs) if op == "withdrawal_settle" and st != "rejected" else None
    r2.append((id_, wid, cur, "r2", op + "/" + st, amt if amt is not None else 0, ts))
def kind(t, r): return {("credit", "deposit"): "dep", ("debit", "withdrawal"): "wd", ("debit", "bet"): "bet", ("credit", "win"): "win", ("r2", "withdrawal_settle/committed"): "wd"}.get((t, r))
ops = events + r2  # operations: money events and R2 withdrawal commands (the R2 commands have no event rows: checked in sources.txt)
CURS = sorted({w[1] for w in wallets})
now_s = pg("select to_char((now() at time zone 'utc'), 'YYYY-MM-DD HH24:MI:SS.US'), to_char((now() at time zone 'utc') - interval '6 hours', 'YYYY-MM-DD HH24:MI:SS.US')")[0]
# windows where some wallet is active ONLY through an R2 command: a +-1 s window around an R2 command of a wallet that has no money event in that window
r2only = []
for x in sorted(r2, key=lambda r: r[6]):
    t0 = x[6]
    from datetime import datetime, timedelta
    d0 = datetime.strptime(t0, "%Y-%m-%d %H:%M:%S.%f"); lo_, hi_ = (d0 - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S.%f"), (d0 + timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S.%f")
    if not any(e[1] == x[1] and lo_ <= e[6] < hi_ for e in events) and len(r2only) < 3 and all(lo_ != p[0] for p in r2only): r2only.append((lo_, hi_))
periods = {"all time": (None, None), "from 2026-11-27 00:00": ("2026-11-27 00:00:00.000000", None), "27 Nov 00:00 to 08:15": ("2026-11-27 00:00:00.000000", "2026-11-27 08:15:00.000000"),
           "quiet past 28 Nov 00:00 to 29 Nov 00:00": ("2026-11-28 00:00:00.000000", "2026-11-29 00:00:00.000000"),
           "quiet past 28 Nov 00:01 to 00:10 (between the old 15-minute marks)": ("2026-11-28 00:01:00.000000", "2026-11-28 00:10:00.000000"), "quiet past one minute 28 Nov 00:03 to 00:04": ("2026-11-28 00:03:00.000000", "2026-11-28 00:04:00.000000"),
           "quiet past 40 seconds 28 Nov 00:03:10 to 00:03:50 (no whole minute inside: empty by design)": ("2026-11-28 00:03:10.000000", "2026-11-28 00:03:50.000000"), "last 6 hours (now - 6 h)": (now_s[1], None)}
def inr(ts, lo, hi): return (lo is None or ts >= lo) and (hi is None or ts < hi)
assert r2only, "no R2-only window found in the demo data: the R2 case would not be proven"
for i, (lo_, hi_) in enumerate(r2only):
    only = {e[1] for e in r2 if inr(e[6], lo_, hi_)} - {e[1] for e in events if inr(e[6], lo_, hi_)}
    cmp(f"R2-only window {i+1}: wallets active ONLY through an R2 command (must be > 0, else the window proves nothing)", "> 0", "> 0" if only else "0")
for i, (lo_, hi_) in enumerate(r2only): periods[f"R2-only window {i+1} ({lo_[11:23]} to {hi_[11:23]})"] = (lo_, hi_)
FUTURE = ("2099-01-01 00:00:00.000000", None)  # no activity and no calendar mark can exist after now: the table is empty by design
from datetime import datetime as _dt, timedelta
def has_mark(lo, hi):
    """a 1-minute calendar mark (every whole minute from the first hour of activity to now) lies in [lo, hi): independent of the model"""
    first = min(min(e[6] for e in ops), min(w[4] for w in wallets))[:13] + ":00:00.000000"
    top = now_s[0][:16] + ":00.000000"  # the last mark is the current whole minute
    m = max(lo or first, first)
    d = _dt.strptime(m, "%Y-%m-%d %H:%M:%S.%f")
    if d.second or d.microsecond: d = d.replace(second=0, microsecond=0) + timedelta(minutes=1)  # first whole minute at or after lo
    k = d.strftime("%Y-%m-%d %H:%M:%S.%f")
    return k <= top and (hi is None or k < hi)
def present(cur, lo, hi):
    return has_mark(lo, hi) or any(inr(e[6], lo, hi) for e in ops if e[2] == cur) or any(inr(w[4], lo, hi) for w in wallets if w[1] == cur)
def rcond(lo, hi):
    c = []
    if lo: c.append(f"op_date >= '{lo.replace(' ', 'T')}Z'")
    if hi: c.append(f"op_date < '{hi.replace(' ', 'T')}Z'")
    return (" where " + " and ".join(c)) if c else ""
def inr(ts, lo, hi): return (lo is None or ts >= lo) and (hi is None or ts < hi)

for lab, (lo, hi) in periods.items():
    got = {r["currency"]: r for r in rill(f"select currency, wallets, new_wallets, active_wallets, dormant_wallets, frozen_wallets, cur_balance_sum_exact from activity_metrics{rcond(lo, hi)}")}
    for cur in CURS:
        ws = [w for w in wallets if w[1] == cur]
        new = sum(1 for w in ws if inr(w[4], lo, hi)); act = len({e[1] for e in ops if e[2] == cur and inr(e[6], lo, hi)})
        r = got.get(cur)
        if r is None: cmp(f"T1 [{lab}] {cur} row present (every currency stays with zeros)", "present" if present(cur, lo, hi) else "absent (window shorter than one minute, no mark, no activity)", "absent (window shorter than one minute, no mark, no activity)" if not present(cur, lo, hi) else "MISSING"); continue
        cmp(f"T1 [{lab}] {cur} wallets", len(ws), r["wallets"]); cmp(f"T1 [{lab}] {cur} new wallets", new, r["new_wallets"]); cmp(f"T1 [{lab}] {cur} active wallets", act, r["active_wallets"])
        cmp(f"T1 [{lab}] {cur} dormant wallets", len(ws) - act, r["dormant_wallets"]); cmp(f"T1 [{lab}] {cur} frozen wallets", sum(1 for w in ws if w[2] == "frozen"), r["frozen_wallets"])
        cmp(f"T1 [{lab}] {cur} balance sum (exact text)", fmt(sum(Decimal(w[3]) for w in ws)), r["cur_balance_sum_exact"])
    cmp(f"T1 [{lab}] currencies listed", sum(1 for c_ in CURS if present(c_, lo, hi)), len(got))
cmp("T1 [future period 2099] no row (no activity and no calendar mark can exist after now)", 0, len(rill(f"select currency, wallets from activity_metrics{rcond(*FUTURE)}")))

# currency filter paths
for cur in CURS[:2]:
    r = rill(f"select currency, wallets, active_wallets, new_wallets from activity_metrics where currency IN ('{cur}')")
    ws = [w for w in wallets if w[1] == cur]
    cmp(f"T1 [currency filter {cur}] only that currency / wallets / active / new", f"{cur}/{len(ws)}/{len({e[1] for e in ops if e[2] == cur})}/{len(ws)}", f"{r[0]['currency']}/{r[0]['wallets']}/{r[0]['active_wallets']}/{r[0]['new_wallets']}" if len(r) == 1 else f"{len(r)} rows")

# day chart
for lab, (lo, hi) in (("all time", (None, None)), ("from 2026-11-27 00:00", ("2026-11-27 00:00:00.000000", None))):
    exp_new, exp_act = {}, {}
    for w in wallets:
        if inr(w[4], lo, hi): exp_new[w[4][:10]] = exp_new.get(w[4][:10], 0) + 1
    ad = {}
    for e in ops:
        if inr(e[6], lo, hi): ad.setdefault(e[6][:10], set()).add(e[1])
    got = {r["day_bucket"]: r for r in rill(f"select day_bucket, new_wallets, active_wallets from activity_metrics where row_kind IN ('created', 'event'){(' and ' + rcond(lo, hi)[7:]) if lo or hi else ''}")}
    days = sorted(set(exp_new) | set(ad)); cmp(f"Chart days [{lab}] listed", len(days), len(got))
    for d in days:
        cmp(f"Chart day {d} [{lab}] new / active wallets", f"{exp_new.get(d, 0)} / {len(ad.get(d, set()))}", f"{got.get(d, {}).get('new_wallets')} / {got.get(d, {}).get('active_wallets')}")

# money chart: displayed exact texts
LIFE = {"dep": 6, "wd": 7, "bet": 8, "win": 9}
for lab, (lo, hi) in periods.items():
    cond = rcond(lo, hi)
    sel = "currency, cur_life_deposited_exact, cur_life_withdrawn_exact, cur_life_wagered_exact, cur_life_won_exact, " + ", ".join(f"{k}_{p}" for k in ("dep", "wd", "bet", "win") for p in ("whole", "hi", "lo"))
    rr = rill(f"select {sel} from activity_metrics where row_kind IN ('calendar', 'event'){(' and ' + cond[7:]) if cond else ''}")
    rr = [{k: (int(v) if k.endswith(("_whole", "_hi", "_lo")) else v) for k, v in r.items()} for r in rr]
    shown = {r["currency"]: r for r in json.loads(subprocess.check_output([sys.executable, f"{ROOT}/docs/rill-evidence/activity/chart_money.py"], text=True, input=json.dumps(rr)))}
    for cur in CURS:
        sums = {k: 0 for k in LIFE}
        for e in ops:
            if e[2] == cur and inr(e[6], lo, hi) and kind(e[3], e[4]): sums[kind(e[3], e[4])] += int(e[5])
        ws = [w for w in wallets if w[1] == cur]
        r = shown.get(cur)
        if r is None: cmp(f"Money [{lab}] {cur} row present (zero amounts beside the lifetime totals)", "present" if present(cur, lo, hi) else "absent (window shorter than one minute, no mark, no activity)", "absent (window shorter than one minute, no mark, no activity)" if not present(cur, lo, hi) else "MISSING"); continue
        for k, col in LIFE.items():
            cmp(f"Money [{lab}] {cur} {k} in the period (displayed text)", fmt(sums[k]), r[f"{k}_text"] if r else "missing")
            cmp(f"Money [{lab}] {cur} {k} lifetime total_* (displayed text)", "lifetime " + fmt(sum(int(w[col]) for w in ws)), r[f"{k}_life"] if r else "missing")

# top 10
for cur in CURS:
    ws = [w for w in wallets if w[1] == cur]
    turn = {w[0]: sum(int(e[5]) for e in events if e[1] == w[0] and kind(e[3], e[4]) == "bet") for w in ws}
    bytn = sorted(ws, key=lambda w: (-turn[w[0]], w[0]))[:10]; bybal = sorted(ws, key=lambda w: (-int(w[3]), w[0]))[:10]
    gt = rill(f"select turnover_key, user_id, turnover_exact, balance_exact, life_wagered_exact from activity_state_metrics where currency IN ('{cur}') AND rank_turnover IN (1, 2, 3, 4, 5, 6, 7, 8, 9, 10) ORDER BY turnover_key ASC")
    gb = rill(f"select balance_key, user_id, balance_exact, turnover_exact from activity_state_metrics where currency IN ('{cur}') AND rank_balance IN (1, 2, 3, 4, 5, 6, 7, 8, 9, 10) ORDER BY balance_key ASC")
    cmp(f"Top 10 turnover {cur} rows listed", len(bytn), len(gt)); cmp(f"Top 10 balance {cur} rows listed", len(bybal), len(gb))
    for i, w in enumerate(bytn):
        if i < len(gt): cmp(f"Top 10 turnover {cur} #{i+1}", f"{w[5]} | {fmt(turn[w[0]])} | {fmt(w[3])} | {fmt(w[8])}", f"{gt[i]['user_id']} | {gt[i]['turnover_exact']} | {gt[i]['balance_exact']} | {gt[i]['life_wagered_exact']}")
    for i, w in enumerate(bybal):
        if i < len(gb): cmp(f"Top 10 balance {cur} #{i+1}", f"{w[5]} | {fmt(w[3])} | {fmt(turn[w[0]])}", f"{gb[i]['user_id']} | {gb[i]['balance_exact']} | {gb[i]['turnover_exact']}")

# balance buckets (edges written independently here and in the legend)
E = {"USDT": (500, 2000), "USDC": (500, 2000), "ETH": (Decimal("0.1"), 1), "MBTC": (5, 20)}
cnt = {}
for w in wallets:
    v = Decimal(w[3]) * S; a, b = E[w[1]]
    bk = "0 · empty" if v == 0 else "1 · small" if v < a else "2 · medium" if v < b else "3 · large"
    cnt[(w[1], bk)] = cnt.get((w[1], bk), 0) + 1
got = {(r["currency"], r["balance_bucket"]): r for r in rill("select balance_bucket, currency, bucket_range, wallets from activity_state_metrics")}
cmp("Buckets listed", len(cnt), len(got))
for k, n in sorted(cnt.items()): cmp(f"Bucket {k[0]} {k[1]} wallets", n, got.get(k, {}).get("wallets", "missing"))

# the current-state view has no time dimension: the Rill API answers identically for any window (checked live) and the metrics file declares no timeseries
import urllib.request
def api(view, body):
    rq = urllib.request.Request(f"http://localhost:9009/v1/instances/default/queries/metrics-views/{view}/aggregation", data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    return json.load(urllib.request.urlopen(rq, timeout=60))["data"]
cmp("State view declares no timeseries", 0, sum(1 for l in open(f"{ROOT}/rill/metrics/activity_state_metrics.yaml") if l.startswith("timeseries")))
for lab, tr in (("quiet past window", {"start": "2026-11-28T00:00:00Z", "end": "2026-11-29T00:00:00Z"}), ("last 6 hours", {"start": now_s[1].replace(" ", "T") + "Z", "end": now_s[0].replace(" ", "T") + "Z"}), ("future window", {"start": "2099-01-01T00:00:00Z", "end": "2099-01-02T00:00:00Z"})):
    d = {r["currency"]: r["wallets"] for r in api("activity_state_metrics", {"measures": [{"name": "wallets"}], "dimensions": [{"name": "currency"}], "timeRange": tr})}
    cmp(f"State tables under {lab}: wallets per currency", ", ".join(f"{c}:{sum(1 for w in wallets if w[1] == c)}" for c in CURS), ", ".join(f"{c}:{d.get(c)}" for c in CURS))
    d2 = api("activity_state_metrics", {"measures": [{"name": "wallets"}], "dimensions": [{"name": "balance_bucket"}, {"name": "currency"}], "timeRange": tr})
    cmp(f"State tables under {lab}: balance bucket rows", len(cnt), len(d2))
w = max(len(r[0]) for r in rows)
out = [f"{'number':<{w}}  {'SQL on the demo DB':>40}  {'Rill metrics (dashboard)':>40}  result"] + [f"{n:<{w}}  {a:>40}  {b:>40}  {s}" for n, a, b, s in rows] + [f"{len(rows)} numbers compared, {bad} different"]
print("\n".join(out)); open(f"{ROOT}/docs/rill-evidence/activity/side-by-side.txt", "w").write("\n".join(out) + "\n"); sys.exit(1 if bad else 0)
