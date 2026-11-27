#!/usr/bin/env python3
"""S6/T1: every number of tables 1, 2 and 4 of the Ledger balance dashboard equals independent read-only SQL on the demo database.
Side A: SELECT-only SQL written straight on the tables (NOT the model SQL), run with psql in a read-only session in the demo Postgres container.
Side B: the Docker Rill's metrics view ledger_metrics through `.tools/rill query --local --resolver metrics_sql` (what the dashboard reads).
Exit 0 only when every number is equal. Output: the side-by-side table (also saved as side-by-side.txt). Run twice around a refresh if the demo data is changing (the compare is of one moment)."""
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

def dec(x): return (Decimal(x) * S).normalize() if x not in ("", None) else Decimal(0)
def fmt(d): return format(Decimal(d).normalize(), "f") if Decimal(d) != 0 else "0"

rows, bad = [], 0
def cmp(name, a, b):
    global bad
    ok = str(a) == str(b); bad += (not ok)
    rows.append((name, str(a), str(b), "equal" if ok else "DIFFERENT"))

# table 1: per currency
sql1 = f"""select j.currency, sum(case when p.side='debit' then p.amount else 0 end), sum(case when p.side='credit' then p.amount else 0 end), count(distinct j.id), count(p.id)
 from ledger_journals j left join ledger_postings p on p.journal_id = j.id where j.tenant_id='{T}' and j.brand_id='{B}' group by j.currency order by 1"""
jbad = f"""select currency, count(*) from (select j.id, j.currency, count(p.id) n, coalesce(sum(case when p.side='debit' then p.amount end),0) d, coalesce(sum(case when p.side='credit' then p.amount end),0) c
 from ledger_journals j left join ledger_postings p on p.journal_id=j.id where j.tenant_id='{T}' and j.brand_id='{B}' group by j.id) x where n=0 or d<>c group by currency"""
wbad = f"""select w.currency, count(*) from wallets w where w.tenant_id='{T}' and w.brand_id='{B}'
 and coalesce((select sum(case when a.normal_side='debit' then p.amount*(case p.side when 'debit' then 1 else -1 end) else p.amount*(case p.side when 'credit' then 1 else -1 end) end)
   from ledger_accounts a join ledger_postings p on p.account_id=a.id where a.wallet_id=w.id and a.owner_type='player' and p.basis='cash'
   and ((a.family='asset' and a.pocket='cash') or (a.family='liability' and a.pocket in ('cash','locked')))),0) <> w.real_balance group by w.currency"""
sqlj = {r[0]: int(r[1]) for r in pg(jbad)}; sqlw = {r[0]: int(r[1]) for r in pg(wbad)}
rl = {r["currency"]: r for r in rill("select currency, cur_debit_exact, cur_credit_exact, cur_difference_exact, cur_journals, cur_postings, mismatch_rows, ok_rows from ledger_metrics")}
# the same table-1 query under the two filter paths of the dashboard: pinned level OK, and a clicked table-2 row (level_key); journals and postings must not change
rl_ok = {r["currency"]: r for r in rill("select currency, cur_journals, cur_postings, cur_debit_exact, cur_difference_exact, ok_rows, mismatch_rows from ledger_metrics where level_name IN ('OK')")}
rl_key = {r["currency"]: r for r in rill("select currency, cur_journals, cur_postings, cur_debit_exact, cur_difference_exact, ok_rows, mismatch_rows from ledger_metrics where level_key IN ('⚪ OK · Journal')")}
rl_red = {r["currency"]: r for r in rill("select currency, cur_journals, cur_postings, cur_debit_exact, cur_difference_exact, ok_rows, mismatch_rows from ledger_metrics where level_name IN ('Mismatch')")}
# independent OK counts per currency: journals that balance and have postings + wallets that equal
jok = f"""select currency, count(*) from (select j.id, j.currency, count(p.id) n, coalesce(sum(case when p.side='debit' then p.amount end),0) d, coalesce(sum(case when p.side='credit' then p.amount end),0) c
 from ledger_journals j left join ledger_postings p on p.journal_id=j.id where j.tenant_id='{T}' and j.brand_id='{B}' group by j.id) x where n>0 and d=c group by currency"""
sqljok = {r[0]: int(r[1]) for r in pg(jok)}
sqlwtot = {r[0]: int(r[1]) for r in pg(f"select currency, count(*) from wallets where tenant_id='{T}' and brand_id='{B}' group by currency")}
for cur, d, c, nj, npst in pg(sql1):
    r = rl[cur]
    cmp(f"T1 {cur} total debit", fmt(dec(d)), r["cur_debit_exact"]); cmp(f"T1 {cur} total credit", fmt(dec(c)), r["cur_credit_exact"])
    cmp(f"T1 {cur} difference", fmt(dec(d) - dec(c)), r["cur_difference_exact"]); cmp(f"T1 {cur} journals", nj, r["cur_journals"]); cmp(f"T1 {cur} postings", npst, r["cur_postings"])
    cmp(f"T1 {cur} mismatches (journals {sqlj.get(cur,0)} + wallets {sqlw.get(cur,0)})", sqlj.get(cur, 0) + sqlw.get(cur, 0), r["mismatch_rows"])
    w_ok = sqlwtot.get(cur, 0) - sqlw.get(cur, 0)
    cmp(f"T1 {cur} OK (journals {sqljok.get(cur,0)} + wallets {w_ok})", sqljok.get(cur, 0) + w_ok, r["ok_rows"])
    for lab, dd in (("pinned level OK", rl_ok), ("table 2 click OK · Journal", rl_key), ("pinned level Mismatch", rl_red)):
        x = dd.get(cur)
        if x is None:
            cmp(f"T1 {cur} row under {lab}", "present", "MISSING"); continue
        cmp(f"T1 {cur} journals under {lab}", nj, x["cur_journals"]); cmp(f"T1 {cur} postings under {lab}", npst, x["cur_postings"])
        cmp(f"T1 {cur} total debit under {lab}", fmt(dec(d)), x["cur_debit_exact"]); cmp(f"T1 {cur} difference under {lab}", fmt(dec(d) - dec(c)), x["cur_difference_exact"])
cmp("T1 currencies listed", len(pg(sql1)), len(rl))


# table 2: level . reason
tot_j = int(pg(f"select count(*) from ledger_journals where tenant_id='{T}' and brand_id='{B}'")[0][0]); tot_w = int(pg(f"select count(*) from wallets where tenant_id='{T}' and brand_id='{B}'")[0][0])
nj_bad = sum(sqlj.values()); nw_bad = sum(sqlw.values())
n_nopost = int(pg(f"select count(*) from ledger_journals j where tenant_id='{T}' and brand_id='{B}' and not exists (select 1 from ledger_postings p where p.journal_id=j.id)")[0][0])
exp = {"🔴 Mismatch · Journal does not balance": nj_bad - n_nopost, "🔴 Mismatch · Journal has no postings": n_nopost, "🔴 Mismatch · Ledger balance differs from wallet balance": nw_bad,
       "⚪ OK · Journal": tot_j - nj_bad, "⚪ OK · Wallet": tot_w - nw_bad}
got = {r["level_key"]: r["checked_rows"] for r in rill("select level_key, checked_rows from ledger_metrics where row_kind in ('journal', 'wallet')")}
for k, v in exp.items():
    if v: cmp(f"T2 {k}", v, got.get(k, 0))
cmp("T2 rows listed", sum(1 for v in exp.values() if v), len(got))
# chart / tile: mismatches
cmp("Tile mismatches (journals + wallets)", nj_bad + nw_bad, rill("select mismatch_rows from ledger_metrics")[0]["mismatch_rows"])

# table 4: casino side
sql4 = f"""select a.owner_type, a.family, a.pocket, a.currency, count(*), sum(case when a.normal_side='debit' then coalesce(x.d,0)-coalesce(x.c,0) else coalesce(x.c,0)-coalesce(x.d,0) end)
 from ledger_accounts a left join (select account_id, sum(case when side='debit' then amount else 0 end) d, sum(case when side='credit' then amount else 0 end) c from ledger_postings group by account_id) x on x.account_id=a.id
 where a.tenant_id='{T}' and a.brand_id='{B}' group by 1,2,3,4 order by 1,2,3,4"""
r4 = {(r["owner_type"], r["family"], r["pocket"], r["currency"]): r for r in rill("select owner_type, family, pocket, currency, balance_exact, account_rows from ledger_metrics where row_kind IN ('account')")}
for ot, fa, po, cu, n, bal in pg(sql4):
    r = r4.get((ot, fa, po, cu)); cmp(f"T4 {ot}/{fa}/{po}/{cu} balance", fmt(dec(bal)), r["balance_exact"] if r else "missing"); cmp(f"T4 {ot}/{fa}/{po}/{cu} accounts", n, r["account_rows"] if r else "missing")
cmp("T4 rows listed", len(pg(sql4)), len(r4))

w = max(len(r[0]) for r in rows)
out = [f"{'number':<{w}}  {'SQL on the demo DB':>30}  {'Rill metrics (dashboard)':>30}  result"] + [f"{n:<{w}}  {a:>30}  {b:>30}  {s}" for n, a, b, s in rows] + [f"{len(rows)} numbers compared, {bad} different"]
print("\n".join(out)); open(f"{ROOT}/docs/rill-evidence/ledger/side-by-side.txt", "w").write("\n".join(out) + "\n"); sys.exit(1 if bad else 0)
