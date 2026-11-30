#!/bin/sh
# S6/T2 negative proof: the Locked money model turns RED for an injected expired-but-active lock, a wallet locked_balance that differs from its active locks, and a wallet with more locked than real,
# in a SCRATCH COPY of the demo database. The demo database and the lab are only READ (SELECT, pg_dump); the copy is a NEW database in the demo Postgres container named
# wallet_e2e_locked_scratch_<pid>_<random>, created and dropped by this run only (EXIT trap, also after TERM/INT/HUP, then verified gone). Exit 0 only when all expectations hold and the copy is gone.
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd)
PG=wallet-e2e-demo-postgres-1
DB=casino_wallet_prod
SCRATCH=wallet_e2e_locked_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')
LOG=$ROOT/docs/rill-evidence/locked_money/negative-proof.log
TMP=$(mktemp -d)
CREATED=0
pgx() { docker exec "$PG" psql -U postgres -d "${2:-postgres}" -At -c "$1"; }
say() { printf '%s\n' "$*" | tee -a "$LOG"; }
cleanup() {
  rc=$?; trap - TERM INT HUP EXIT
  if [ "$CREATED" = 1 ]; then
    pgx "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1
    if [ "$(pgx "select count(*) from pg_database where datname = '$SCRATCH'")" = 0 ]; then say "scratch database $SCRATCH removed (verified gone)"; else say "LEFTOVER SCRATCH DATABASE $SCRATCH in $PG: remove it by hand"; rc=1; fi
  fi
  rm -rf "$TMP"; exit "$rc"
}
trap cleanup EXIT; trap 'exit 143' TERM; trap 'exit 130' INT; trap 'exit 129' HUP
fail() { say "FAIL: $*"; exit 1; }
: > "$LOG"
say "locked-money negative proof $(date -u +%Y%m%dT%H%M%SZ) (scratch database $SCRATCH in $PG)"
[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || fail "$PG is not running"
python3 - "$ROOT/rill/models/locked_data.yaml" > "$TMP/model.sql" <<'PY' || fail "cannot extract the model SQL"
import sys, textwrap
t = open(sys.argv[1]).read()
print(textwrap.dedent(t.split("sql: |\n", 1)[1].split("\nrefresh:", 1)[0]))
PY
SUMMARY="select row_kind || ' | ' || level_name || ' | ' || level_reason || ' | ' || count(*) from ($(cat "$TMP/model.sql")) m group by row_kind, level_name, level_reason order by 1"
evalsum() { # evalsum <database>: the model's own SELECT, aggregated, read-only session
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$1" -At -v ON_ERROR_STOP=1 -c "$SUMMARY"
}
say "== demo database, model result (read-only):"; evalsum "$DB" > "$TMP/demo.txt" || fail "model failed on the demo database"; tee -a "$LOG" < "$TMP/demo.txt"
say "== creating the scratch copy $SCRATCH"
pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1 || fail "cannot create the scratch database"; CREATED=1; say "scratch database $SCRATCH created"
docker exec "$PG" sh -c "pg_dump -U postgres -d $DB | psql -U postgres -d $SCRATCH -q -v ON_ERROR_STOP=0" >/dev/null 2>"$TMP/copy.err"
[ "$(pgx "select count(*) from balance_locks" "$SCRATCH")" = "$(pgx "select count(*) from balance_locks" "$DB")" ] || fail "the copy does not hold the same locks"
say "copy holds the same lock count as the demo database"
say "== scratch copy BEFORE injection:"; evalsum "$SCRATCH" > "$TMP/before.txt" || fail "model failed on the copy"; tee -a "$LOG" < "$TMP/before.txt"
cmp -s "$TMP/demo.txt" "$TMP/before.txt" || fail "the copy differs from the demo database before injection"
say "== injecting into the COPY only: (1) an active investigation lock of 10 USDT created 1 day 23 h 30 min ago that expired 1 h 59 min ago (fractional ages: they must be shown truncated, not rounded up) (its wallet locked_balance = 10, so only the expiry is wrong), (2) a wallet whose locked_balance is 1 with no active lock, (3) a wallet whose locked_balance is real + 1 and whose active lock matches it, so only the over-lock is wrong (the wallet's own CHECK constraint is dropped in the COPY so the state can exist)"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -v ON_ERROR_STOP=1 -q <<'SQL' >>"$LOG" 2>&1 || fail "injection failed"
create temp table pick as
  select id as wallet_id, user_id, player_id, brand_id, tenant_id, currency, real_balance, row_number() over (order by id) as n from wallets w
  where tenant_id = 'de0de0de-0000-4000-8000-000000000001' and currency = 'USDT' and real_balance >= 10000000000000000000 and locked_balance = 0
    and not exists (select 1 from balance_locks l where l.wallet_id = w.id);
insert into balance_locks (id, tenant_id, user_id, currency, lock_type, amount, status, expires_at, inserted_at, wallet_id, brand_id, player_id)
  select 'bbbbbbbb-0000-4000-8000-000000000001', tenant_id, user_id, currency, 'investigation', 10000000000000000000, 'active', (now() at time zone 'utc') - interval '1 hour 59 minutes', (now() at time zone 'utc') - interval '1 day 23 hours 30 minutes', wallet_id, brand_id, player_id from pick where n = 1;
update wallets set locked_balance = 10000000000000000000 where id = (select wallet_id from pick where n = 1);
-- precision-sensitive amounts (wallets 4 and 5, each with ONE matching active lock, so they stay OK): 100.1 (a float shows 100.099999999999994316) and 100.000000000000000001 (a float shows 100)
insert into balance_locks (id, tenant_id, user_id, currency, lock_type, amount, status, inserted_at, wallet_id, brand_id, player_id)
  select 'bbbbbbbb-0000-4000-8000-000000000004'::uuid, tenant_id, user_id, currency, 'investigation', 100100000000000000000, 'active', (now() at time zone 'utc') - interval '10 minutes', wallet_id, brand_id, player_id from pick where n = 4
  union all select 'bbbbbbbb-0000-4000-8000-000000000005', tenant_id, user_id, currency, 'investigation', 100000000000000000001, 'active', (now() at time zone 'utc') - interval '10 minutes', wallet_id, brand_id, player_id from pick where n = 5;
update wallets set locked_balance = 100100000000000000000 where id = (select wallet_id from pick where n = 4);
update wallets set locked_balance = 100000000000000000001 where id = (select wallet_id from pick where n = 5);
update wallets set locked_balance = 1000000000000000000 where id = (select wallet_id from pick where n = 2);
alter table wallets drop constraint locked_not_exceeds_real_balance;
update wallets set locked_balance = (select real_balance + 1000000000000000000 from pick where n = 3) where id = (select wallet_id from pick where n = 3);
insert into balance_locks (id, tenant_id, user_id, currency, lock_type, amount, status, inserted_at, wallet_id, brand_id, player_id)
  select 'bbbbbbbb-0000-4000-8000-000000000003', tenant_id, user_id, currency, 'investigation', real_balance + 1000000000000000000, 'active', (now() at time zone 'utc') - interval '1 hour 59 minutes 30 seconds', wallet_id, brand_id, player_id from pick where n = 3;
SQL
say "== scratch copy AFTER injection (same model SELECT):"; evalsum "$SCRATCH" > "$TMP/after.txt" || fail "model failed on the injected copy"; tee -a "$LOG" < "$TMP/after.txt"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select what_happened from ($(cat "$TMP/model.sql")) m where level_rank = 1 order by 1" | tee -a "$LOG" > "$TMP/sentences.txt"
chk() { if grep -qxF "$1" "$2"; then say "ok   $3"; else say "FAIL $3 (expected line: $1)"; BAD=1; fi; }
BAD=0
chk 'lock | Mismatch | Lock expired but still active | 1' "$TMP/after.txt" "the expired active lock turns RED: Lock expired but still active (1)"
chk 'wallet | Mismatch | Locked balance differs from active locks | 1' "$TMP/after.txt" "the wallet with locked 1 and no active lock turns RED: Locked balance differs from active locks (1)"
chk 'wallet | Mismatch | More locked than the wallet has | 1' "$TMP/after.txt" "the wallet with more locked than real turns RED: More locked than the wallet has (1)"
chk 'lock | OK | OK | 138' "$TMP/after.txt" "the 135 original locks and the new in-time lock and the two precision locks stay OK (138)"
grep -q "lock of 10 USDT (user demo_user_.*) was created 1 d 23 h ago and expired at .* UTC (1 h 59 min ago), but it is still active" "$TMP/sentences.txt" && say "ok   expired-lock sentence names the amount, the age (1 d 23 h, truncated) and the time since expiry (1 h 59 min, truncated)" || { say "FAIL expired-lock sentence"; BAD=1; }
grep -q "The wallet says 1 USDT is locked, but its active locks add up to 0 USDT (a difference of 1, wallet minus locks)." "$TMP/sentences.txt" && say "ok   differs sentence names both values and the difference" || { say "FAIL differs sentence"; BAD=1; }
grep -q "^It has .* USDT locked but only .* USDT in total.$" "$TMP/sentences.txt" && say "ok   more-locked sentence names locked and real" || { say "FAIL more-locked sentence"; BAD=1; }
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select age_text from ($(cat "$TMP/model.sql")) m where op_id = 'bbbbbbbb-0000-4000-8000-000000000003'" > "$TMP/age3.txt"
tee -a "$LOG" < "$TMP/age3.txt"
grep -qx "1 h 59 min" "$TMP/age3.txt" && say "ok   an active lock created 1 h 59 min 30 s ago shows the age 1 h 59 min (truncated)" || { say "FAIL age text of the 1 h 59 min lock"; BAD=1; }
say "== active locks by age over the Mismatch rows only (the rows the dashboard's age chart counts and table 4 lists under the level filter; the exact sum here is for the log only, the dashboard shows each lock's exact amount)"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select age_bucket || ' | ' || count(*) || ' | ' || trim_scale(sum(amount_amt)) from ($(cat "$TMP/model.sql")) m where row_kind = 'lock' and status = 'active' and level_name = 'Mismatch' group by age_bucket" > "$TMP/agemis.txt"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select age_bucket || ' | ' || count(*) || ' | ' || trim_scale(sum(amount_amt)) from ($(cat "$TMP/model.sql")) m where row_kind = 'lock' and status = 'active' group by age_bucket order by 1" >> "$LOG"
tee -a "$LOG" < "$TMP/agemis.txt"
grep -qxF '> 24 h | 1 | 10' "$TMP/agemis.txt" && say "ok   under Mismatch the age view is 1 lock / 10 USDT (not the unfiltered bucket sum)" || { say "FAIL filtered age view"; BAD=1; }
say "== exact amount text (the text the dashboard shows): model amount_exact vs independent SQL on the lock rows, for 100.1 and 100.000000000000000001"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -F ' | ' -v ON_ERROR_STOP=1 -c "select m.op_id, m.amount_exact, trim_scale(l.amount * 0.000000000000000001)::text from ($(cat "$TMP/model.sql")) m join balance_locks l on l.id::text = m.op_id where m.op_id in ('bbbbbbbb-0000-4000-8000-000000000004','bbbbbbbb-0000-4000-8000-000000000005') order by 1" | tee -a "$LOG" > "$TMP/exact.txt"
grep -qxF 'bbbbbbbb-0000-4000-8000-000000000004 | 100.1 | 100.1' "$TMP/exact.txt" && grep -qxF 'bbbbbbbb-0000-4000-8000-000000000005 | 100.000000000000000001 | 100.000000000000000001' "$TMP/exact.txt" && say "ok   displayed amount text equals SQL exactly: 100.1 and 100.000000000000000001 (no float: 100.099999999999994316 / 100)" || { say "FAIL exact amount text"; BAD=1; }
say "== the chart's exact per-bucket total TEXT: the model's three integer parts summed per bucket (as the dashboard's measures do), joined by the dashboard's own chart expressions (chart_total.py), vs independent SQL on balance_locks. all active locks, then the Mismatch rows only"
parts() { # parts <extra where on the model rows>: JSON rows of the three summed integer parts per bucket and currency
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select coalesce(json_agg(r), '[]') from (select age_bucket, currency, count(*)::int as active_locks, sum(amt_whole)::bigint as amt_whole, sum(amt_hi)::bigint as amt_hi, sum(amt_lo)::bigint as amt_lo from ($(cat "$TMP/model.sql")) m where row_kind = 'lock' and status = 'active' $1 group by age_bucket, currency order by 1, 2) r"
}
parts "" | python3 "$ROOT/docs/rill-evidence/locked_money/chart_total.py" | python3 -c "import json,sys; [print(r['age_bucket'], '|', r['active_locks'], '|', r['total_text']) for r in json.load(sys.stdin)]" > "$TMP/chart_all.txt"
parts "and level_name = 'Mismatch'" | python3 "$ROOT/docs/rill-evidence/locked_money/chart_total.py" | python3 -c "import json,sys; [print(r['age_bucket'], '|', r['active_locks'], '|', r['total_text']) for r in json.load(sys.stdin)]" > "$TMP/chart_mis.txt"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -F ' | ' -v ON_ERROR_STOP=1 -c "select case when e < 3600 then '0–1 h' when e < 86400 then '1–24 h' else '> 24 h' end, count(*), trim_scale(sum(amount * 0.000000000000000001))::text from (select amount, extract(epoch from ((now() at time zone 'utc') - inserted_at)) e from balance_locks where tenant_id = 'de0de0de-0000-4000-8000-000000000001' and status = 'active') x group by 1 order by 1" > "$TMP/sql_all.txt"
sort "$TMP/chart_all.txt" > "$TMP/a1"; sort "$TMP/sql_all.txt" > "$TMP/a2"; { echo "chart (all active locks):"; cat "$TMP/a1"; echo "SQL (all active locks):"; cat "$TMP/a2"; echo "chart (Mismatch rows only):"; cat "$TMP/chart_mis.txt"; } | tee -a "$LOG"
cmp -s "$TMP/a1" "$TMP/a2" && say "ok   the chart's exact total text per bucket equals SQL (the 0–1 h bucket holds 100.1 + 100.000000000000000001 = 200.100000000000000001; no float)" || { say "FAIL chart total text vs SQL"; BAD=1; }
grep -qxF '0–1 h | 2 | 200.100000000000000001' "$TMP/a1" && say "ok   the precision bucket reads 2 locks | 200.100000000000000001 exactly" || { say "FAIL precision bucket text"; BAD=1; }
grep -qxF '> 24 h | 1 | 10' "$TMP/chart_mis.txt" && [ "$(wc -l < "$TMP/chart_mis.txt" | tr -d ' ')" = 1 ] && say "ok   under Mismatch the chart total is 1 lock | 10 (follows the level filter)" || { say "FAIL chart total under Mismatch"; BAD=1; }
say "== the demo database is unchanged by this proof:"; evalsum "$DB" > "$TMP/demo2.txt"; cmp -s "$TMP/demo.txt" "$TMP/demo2.txt" && say "ok   demo model result identical before and after" || { say "FAIL demo database result changed (other writers may have written; re-run)"; BAD=1; }
[ "$BAD" = 0 ] || exit 1
say "negative proof OK"
