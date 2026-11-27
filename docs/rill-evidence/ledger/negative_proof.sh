#!/bin/sh
# S6/T1 negative proof: the Ledger balance model turns RED for an injected unbalanced journal, an injected journal without postings and an injected wallet/ledger difference,
# in a SCRATCH COPY of the demo database. The demo database and the lab are only READ (SELECT, pg_dump); the copy is a NEW database in the demo Postgres container named
# wallet_e2e_ledger_scratch_<pid>_<random>, created and dropped by this run only (EXIT trap, also after TERM/INT/HUP, then verified gone). Exit 0 only when all expectations hold and the copy is gone.
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd)
PG=wallet-e2e-demo-postgres-1
DB=casino_wallet_prod
SCRATCH=wallet_e2e_ledger_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')
LOG=$ROOT/docs/rill-evidence/ledger/negative-proof.log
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
say "ledger negative proof $(date -u +%Y%m%dT%H%M%SZ) (scratch database $SCRATCH in $PG)"
[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || fail "$PG is not running"
python3 - "$ROOT/rill/models/ledger_data.yaml" > "$TMP/model.sql" <<'PY' || fail "cannot extract the model SQL"
import sys, textwrap
t = open(sys.argv[1]).read()
print(textwrap.dedent(t.split("sql: |\n", 1)[1].split("\nrefresh:", 1)[0]))
PY
SUMMARY="select row_kind || ' | ' || level_name || ' | ' || level_reason || ' | ' || count(*) from ($(cat "$TMP/model.sql")) m where row_kind in ('journal','wallet') group by row_kind, level_name, level_reason order by 1"
evalsum() { # evalsum <database>: the model's own SELECT, aggregated, read-only session
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$1" -At -v ON_ERROR_STOP=1 -c "$SUMMARY"
}
say "== demo database, model result (read-only):"; evalsum "$DB" > "$TMP/demo.txt" || fail "model failed on the demo database"; tee -a "$LOG" < "$TMP/demo.txt"
BEFORE_DEMO=$(pgx "select count(*) || ' journals, ' || coalesce(sum(real_balance),0) || ' wallet sum' from ledger_journals, (select sum(real_balance) real_balance from wallets) w group by w.real_balance" "$DB")
say "== creating the scratch copy $SCRATCH"
pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1 || fail "cannot create the scratch database"; CREATED=1; say "scratch database $SCRATCH created"
docker exec "$PG" sh -c "pg_dump -U postgres -d $DB | psql -U postgres -d $SCRATCH -q -v ON_ERROR_STOP=0" >/dev/null 2>"$TMP/copy.err"
[ "$(pgx "select count(*) from ledger_journals" "$SCRATCH")" = "$(pgx "select count(*) from ledger_journals" "$DB")" ] || fail "the copy does not hold the same journals"
say "copy holds the same journal count as the demo database"
say "== scratch copy BEFORE injection:"; evalsum "$SCRATCH" > "$TMP/before.txt" || fail "model failed on the copy"; tee -a "$LOG" < "$TMP/before.txt"
cmp -s "$TMP/demo.txt" "$TMP/before.txt" || fail "the copy differs from the demo database before injection"
say "== injecting into the COPY only: (1) a journal with debit 100 and credit 90, (2) a journal with no postings, (3) wallet real_balance + 1 on a wallet that matched"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -v ON_ERROR_STOP=1 -q <<'SQL' >>"$LOG" 2>&1 || fail "injection failed"
create temp table pick as
  select w.id as wallet_id, w.player_id, w.currency, a.id as account_id from wallets w join ledger_accounts a on a.wallet_id = w.id and a.owner_type = 'player' and a.family = 'asset' and a.pocket = 'cash'
  where w.tenant_id = 'de0de0de-0000-4000-8000-000000000001' and w.currency = 'USDT'
    and (select sum(balance) from ledger_account_balances b where b.wallet_id = w.id and b.owner_type = 'player' and b.basis = 'cash' and ((b.family = 'asset' and b.pocket = 'cash') or (b.family = 'liability' and b.pocket in ('cash', 'locked')))) = w.real_balance
  order by w.id limit 1;
insert into ledger_journals (id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, inserted_at)
  select 'aaaaaaaa-0000-4000-8000-000000000001', 'de0de0de-0000-4000-8000-000000000001', 'demo-brand', player_id, wallet_id, currency, 'cash', 'gameplay_debit', 'ledger-proof-unbalanced', now() from pick;
insert into ledger_postings (id, journal_id, account_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, side, amount, sequence, inserted_at)
  select 'aaaaaaaa-0000-4000-8000-0000000000a1'::uuid, 'aaaaaaaa-0000-4000-8000-000000000001'::uuid, account_id, 'de0de0de-0000-4000-8000-000000000001', 'demo-brand', player_id, wallet_id, currency, 'cash', 'debit', 100000000000000000000, 1, now() from pick
  union all
  select 'aaaaaaaa-0000-4000-8000-0000000000a2', 'aaaaaaaa-0000-4000-8000-000000000001', account_id, 'de0de0de-0000-4000-8000-000000000001', 'demo-brand', player_id, wallet_id, currency, 'cash', 'credit', 90000000000000000000, 2, now() from pick;
insert into ledger_journals (id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, inserted_at)
  select 'aaaaaaaa-0000-4000-8000-000000000002', 'de0de0de-0000-4000-8000-000000000001', 'demo-brand', player_id, wallet_id, currency, 'cash', 'gameplay_debit', 'ledger-proof-empty', now() from pick;
update wallets set real_balance = real_balance + 1000000000000000000 where id = (select wallet_id from pick);
SQL
say "== scratch copy AFTER injection (same model SELECT):"; evalsum "$SCRATCH" > "$TMP/after.txt" || fail "model failed on the injected copy"; tee -a "$LOG" < "$TMP/after.txt"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select what_happened from ($(cat "$TMP/model.sql")) m where op_id in ('aaaaaaaa-0000-4000-8000-000000000001','aaaaaaaa-0000-4000-8000-000000000002') or (row_kind = 'wallet' and wallet_id = (select wallet_id from ledger_journals where id = 'aaaaaaaa-0000-4000-8000-000000000001')::text) order by 1" | tee -a "$LOG" > "$TMP/sentences.txt"
chk() { if grep -qxF "$1" "$2"; then say "ok   $3"; else say "FAIL $3 (expected line: $1)"; BAD=1; fi; }
BAD=0
chk 'journal | Mismatch | Journal does not balance | 1' "$TMP/after.txt" "the unbalanced journal turns RED: Journal does not balance (1)"
chk 'journal | Mismatch | Journal has no postings | 1' "$TMP/after.txt" "the journal without postings turns RED: Journal has no postings (1)"
chk 'wallet | Mismatch | Ledger balance differs from wallet balance | 126' "$TMP/after.txt" "the wallet difference turns RED: Ledger balance differs from wallet balance (125 -> 126)"
grep -q 'has debits of 100 USDT but credits of 90 USDT, a difference of 10' "$TMP/sentences.txt" && say "ok   sentence names both sums and the difference" || { say "FAIL sentence"; BAD=1; }
grep -q 'a difference of 9 (ledger minus wallet)' "$TMP/sentences.txt" && say "ok   wallet sentence names both values and the difference (+10 from the injected unbalanced journal on the same player account, -1 from the wallet change = 9)" || { say "FAIL wallet sentence"; BAD=1; }
say "== the demo database is unchanged by this proof:"; evalsum "$DB" > "$TMP/demo2.txt"; cmp -s "$TMP/demo.txt" "$TMP/demo2.txt" && say "ok   demo model result identical before and after" || { say "FAIL demo database result changed (other writers may have written; re-run)"; BAD=1; }
[ "$BAD" = 0 ] || exit 1
say "negative proof OK"
