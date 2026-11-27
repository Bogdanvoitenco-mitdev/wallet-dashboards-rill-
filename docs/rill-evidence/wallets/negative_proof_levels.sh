#!/bin/sh
# S5/T8 negative proof (D-W64): the Wallets models show ONE injected case per CRITICAL rule (a)..(e) as 🔴 with the right reason and wallet, in a SCRATCH COPY of the demo database.
# (a) event chain break, (b) wallet balance differs from its newest event, (c) locked above real, (d) credit without a ledger journal and a journal whose debit and credit differ, (e) R2 settle and R2 reserve that move the real balance wrongly.
# Same ownership / cleanup logic as negative_proof.sh (T4, copied unchanged below the header).
#   docs/rill-evidence/wallets/negative_proof_levels.sh             run the proof (exit 0 only when it is observed and the scratch database is gone)
#   docs/rill-evidence/wallets/negative_proof_levels.sh --selftest  TERM and INT leave nothing behind (throwaway scratch names only)
# The live demo database and the lab are only READ (SELECT, pg_dump). The scratch database is a NEW database in the demo Postgres container, named
# wallet_e2e_demo_scratch_<pid>_<random>; the single write (one credit event that breaks the balance chain, with its balanced journal) goes into it.
# Ownership rules (kept simple on purpose): every run cleans up ONLY the database ITS OWN create_scratch made, and nobody else's. A run owns a database only when its own
# CREATE DATABASE returned success (CREATED=1). A returned failure created nothing and owns nothing. The name is unique per run (pid + 48 random bits) and a per-name lock
# directory (mkdir is atomic) means only one run may even try to create it. If a signal lands while the CREATE is in flight its result is unknown (ATTEMPT=1): the cleanup
# cancels that exact statement (matched by its full text), waits until it is gone from pg_stat_activity, adopts a database that exists then (the lock was held and the name was
# absent just before), drops it and VERIFIES it is gone. A timeout is never "done": the leftover is named loudly, the lock is kept and the exit status is non-zero.
# The drop runs from an EXIT trap, also after TERM, INT and HUP. The Wallets models are evaluated by running their own SELECT text (rill/models/wallets_operations.yaml)
# with psql against the scratch copy and against the untouched demo database; no Rill project, process or container is started, stopped or changed.
# shellcheck disable=SC2016,SC2329  # chk evaluates its single-quoted condition on purpose; drop_fixtures runs from the EXIT trap
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd)
PG=wallet-e2e-demo-postgres-1           # the demo Postgres only; the lab container is never named for a write
LABPG=wallet-e2e-lab-s1-postgres-1
DB=casino_wallet_prod
TENANT=de0de0de-0000-4000-8000-000000000001
SCRATCH=${WALLETS_PROOF_SCRATCH:-wallet_e2e_demo_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')}
case $SCRATCH in wallet_e2e_demo_scratch_*) ;; *) echo "scratch database names must start with wallet_e2e_demo_scratch_" >&2; exit 2 ;; esac
CREATED=0   # this run's CREATE DATABASE returned success
ATTEMPT=0   # a CREATE DATABASE of this run may be in flight (set before it, cleared when it returns)
LOCK=''     # the lock directory of the scratch name, held by this run
TMP=$(mktemp -d)
LOG=$ROOT/docs/rill-evidence/wallets/negative-proof-levels.log
case ${1:-} in --selftest|--hold) LOG=/dev/null ;; esac

pgx() { docker exec "$PG" psql -U postgres -d "${2:-postgres}" -At -c "$1"; }
exists() { [ "$(pgx "select count(*) from pg_database where datname = '$1'")" != 0 ]; }
lock_name() {  # one run at a time may try to create a given name
  mkdir -p "${TMPDIR:-/tmp}/wallet_e2e_scratch_locks" && mkdir "${TMPDIR:-/tmp}/wallet_e2e_scratch_locks/$SCRATCH.lock" 2>/dev/null || return 1
  LOCK="${TMPDIR:-/tmp}/wallet_e2e_scratch_locks/$SCRATCH.lock"
}
create_scratch() {
  lock_name || return 1                        # another run holds this name (or a stale lock): stop, own nothing
  exists "$SCRATCH" && { rmdir "$LOCK"; LOCK=''; return 1; }   # the name exists already: never claimed, never dropped
  ATTEMPT=1
  # test hooks (self-test only): hold a run inside the window in which a signal leaves the CREATE result unknown
  if [ "${WALLETS_PROOF_PAUSE:-}" = before ]; then : > "${WALLETS_PROOF_HOLD_FILE:?}"; sleep 300 & wait $!; fi
  if pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1; then
    if [ "${WALLETS_PROOF_PAUSE:-}" = after ]; then : > "${WALLETS_PROOF_HOLD_FILE:?}"; sleep 300 & wait $!; fi
    CREATED=1; ATTEMPT=0; return 0
  fi
  ATTEMPT=0                                    # CREATE DATABASE is atomic: a returned failure created nothing, so there is nothing to own or drop
  rmdir "$LOCK"; LOCK=''; return 1
}
create_active() { pgx "select count(*) from pg_stat_activity where query = 'CREATE DATABASE $SCRATCH' and pid <> pg_backend_pid()"; }
wait_create_gone() {  # wait (seconds) until no CREATE DATABASE of this name is running; 0 when gone
  i=0; while [ "$i" -lt "$1" ]; do [ "$(create_active)" = 0 ] && return 0; sleep 1; i=$((i+1)); done; [ "$(create_active)" = 0 ]
}
leftover() { echo "LEFTOVER SCRATCH DATABASE: $SCRATCH in $PG could not be confirmed removed ($1); lock $LOCK kept; remove it by hand after checking it is the one this run created" >&2; }
drop_scratch() {  # 0 = nothing of this run is left; 1 = a possible leftover (reported loudly, lock kept)
  if [ "$ATTEMPT" = 1 ]; then                  # the CREATE of this run was interrupted: its result is unknown
    pgx "select pg_cancel_backend(pid) from pg_stat_activity where query = 'CREATE DATABASE $SCRATCH' and pid <> pg_backend_pid()" >/dev/null 2>&1
    wait_create_gone 30 || { pgx "select pg_terminate_backend(pid) from pg_stat_activity where query = 'CREATE DATABASE $SCRATCH' and pid <> pg_backend_pid()" >/dev/null 2>&1; wait_create_gone 30; } || { leftover "the CREATE is still running"; return 1; }
    exists "$SCRATCH" && CREATED=1             # the CREATE had finished: adopt it (lock held, the name was absent just before)
    ATTEMPT=0
  fi
  if [ "$CREATED" = 1 ]; then
    pgx "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1
    if exists "$SCRATCH"; then leftover "the DROP did not remove it"; return 1; fi
    CREATED=0
  fi
  [ -z "$LOCK" ] || { rmdir "$LOCK" 2>/dev/null; LOCK=''; }
  return 0
}
cleanup() { trap - TERM INT HUP; rc=0; drop_scratch || rc=1; rm -rf "$TMP"; [ "$rc" = 0 ] || exit 1; }
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
# one evaluation of a model statement: stdout to $3, stderr to $TMP/eval.err, ON_ERROR_STOP, the exit status is the caller's to check
evalsql() { # evalsql <database> <statement file> <stdout file> [readonly]
  if [ "${4:-}" = readonly ]; then docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$1" -At -F ' | ' -v ON_ERROR_STOP=1 < "$2" > "$3" 2>"$TMP/eval.err"
  else docker exec -i "$PG" psql -U postgres -d "$1" -At -F ' | ' -v ON_ERROR_STOP=1 < "$2" > "$3" 2>"$TMP/eval.err"; fi
}
say() { printf '%s\n' "$*" | tee -a "$LOG"; }
fail() { say "FAIL: $*"; exit 1; }

if [ "${1:-}" = "--hold" ]; then              # used by --selftest: create the scratch database, then wait to be interrupted
  create_scratch || exit 1
  : > "${WALLETS_PROOF_HOLD_FILE:?}"; sleep 300 & wait $!; exit 0
fi
if [ "${1:-}" = "--selftest" ]; then
  # Each child run cleans up its own database; this parent drops ONLY the fixture it created itself (PRE_OWNED, set after its own successful CREATE).
  BAD=0; N=wallet_e2e_demo_scratch_selftest_$$; PRE_OWNED=0
  chk() { if eval "$1"; then echo "ok   $2"; else echo "FAIL $3"; BAD=1; fi; }  # chk <condition> <ok text> <fail text>
  drop_pre() { if [ "$PRE_OWNED" = 1 ]; then pgx "DROP DATABASE IF EXISTS ${N}_pre WITH (FORCE)" >/dev/null 2>&1; PRE_OWNED=0; fi; }
  trap 'drop_pre; cleanup' EXIT
  trap 'exit 143' TERM
  trap 'exit 130' INT
  fresh() { exists "$1" && { echo "ABORT: $1 exists already (not ours): nothing touched"; exit 2; }; }  # a self-test name that exists is never used
  hold() { # hold <name> <signal-or-none> <pause mode>: start a held child run, wait until it is held, optionally signal it; sets code
    H=$TMP/hold_$1; rm -f "$H"
    WALLETS_PROOF_SCRATCH=$1 WALLETS_PROOF_HOLD_FILE=$H WALLETS_PROOF_PAUSE=${3:-} python3 -c 'import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp("sh", ["sh"] + sys.argv[1:])' "$0" --hold >/dev/null 2>&1 &
    pid=$!; i=0; while [ ! -f "$H" ] && [ $i -lt 100 ]; do sleep 0.2; i=$((i+1)); done
  }
  # 1. a database of that name that already exists (a fixture of this self-test) must survive a run that cannot create it
  fresh "${N}_pre"
  pgx "CREATE DATABASE ${N}_pre" >/dev/null 2>&1 || { echo "ABORT: the fixture ${N}_pre cannot be created: nothing touched"; exit 2; }
  PRE_OWNED=1
  WALLETS_PROOF_SCRATCH=${N}_pre sh "$0" --hold >/dev/null 2>&1; code=$?
  chk '[ "$code" != 0 ] && exists "${N}_pre"' "an existing database is not dropped and the run that cannot create it fails (exit $code)" "an existing database was dropped, or the run did not fail (exit $code)"
  drop_pre
  # 2. two runs for ONE name: the second cannot take the lock, fails, and leaves the first run's database alone; the first cleans up itself
  fresh "${N}_race"
  hold "${N}_race" none ""
  WALLETS_PROOF_SCRATCH=${N}_race sh "$0" --hold >/dev/null 2>&1; code=$?
  chk '[ "$code" != 0 ] && exists "${N}_race"' "a second run for the same name stops (exit $code) and does not drop the first run's database" "the second run for the same name did not stop, or dropped the database (exit $code)"
  kill -TERM $pid 2>/dev/null; wait $pid 2>/dev/null
  chk '! exists "${N}_race"' "the first run removes its own database itself when interrupted" "the first run left ${N}_race behind"
  # 3. a run interrupted after its database exists: TERM, then INT
  for sig in TERM INT; do
    lc=$(printf '%s' "$sig" | tr '[:upper:]' '[:lower:]')  # PostgreSQL folds unquoted names to lower case
    fresh "${N}_$lc"
    hold "${N}_$lc" "$sig" ""
    chk 'exists "${N}_$lc"' "$sig: the scratch database exists while the run is held" "$sig: no scratch database while held"
    kill -"$sig" $pid 2>/dev/null; wait $pid 2>/dev/null; code=$?
    chk '! exists "${N}_$lc"' "$sig: the scratch database is gone (exit $code)" "$sig: ${N}_$lc is still there (exit $code)"
  done
  # 4. a signal inside the window in which the CREATE result is unknown (ATTEMPT=1): before the CREATE ran, and after it ran but before it was recorded
  for mode in before after; do
    fresh "${N}_w$mode"
    hold "${N}_w$mode" TERM "$mode"
    kill -TERM $pid 2>/dev/null; wait $pid 2>/dev/null; code=$?
    chk '! exists "${N}_w$mode" && [ "$code" = 143 ]' "TERM with the CREATE result unknown ($mode the CREATE): no database left, exit $code, no lock" "TERM with the CREATE result unknown ($mode): ${N}_w$mode left or exit $code"
    chk '[ ! -d "${TMPDIR:-/tmp}/wallet_e2e_scratch_locks/${N}_w$mode.lock" ]' "the lock of ${N}_w$mode is released" "the lock of ${N}_w$mode is still there"
  done
  [ $BAD = 0 ] && echo "selftest ok" || echo "selftest FAILED"; exit $BAD
fi

: > "$LOG"
say "wallets negative proof (levels) $(date -u +%Y%m%dT%H%M%SZ) (scratch database $SCRATCH in $PG)"
[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || fail "$PG is not running"
python3 - "$ROOT/rill/models/wallets_operations.yaml" > "$TMP/model.sql" <<'PY' || fail "cannot extract the model SQL"
import sys, textwrap
t = open(sys.argv[1]).read()
print(textwrap.dedent(t.split("sql: |\n", 1)[1].split("\nrefresh:", 1)[0]))
PY
# the Wallets model (the SAME text Rill runs), restricted to the operation rows (one per operation), as one statement
{ printf 'select level_rank, level_key, level_reason, wallet_id, op_type, op_id, what_happened from (\n'; cat "$TMP/model.sql"; printf '\n) m where row_kind = %s and is_primary and level_rank = 1 order by level_reason, wallet_id;\n' "'operation'"; } > "$TMP/red.sql"
{ printf 'select level_rank, count(*) from (\n'; cat "$TMP/model.sql"; printf '\n) m where row_kind = %s and is_primary group by 1 order by 1;\n' "'operation'"; } > "$TMP/levels.sql"
counts() { docker exec "$1" psql -U postgres -d "${2:-$DB}" -At -F ' ' -c "select (select count(*) from wallets), (select count(*) from transaction_events), (select count(*) from ledger_journals), (select count(*) from ledger_postings), (select count(*) from wallet_operation_results), (select count(*) from security_events)"; }
# a batch load into the demo stand (central, S5/T8 note) must not be mid-write when the copy is taken: two reads 12 s apart must be equal
DEMO_BEFORE=$(counts "$PG"); sleep 12; DEMO_BEFORE2=$(counts "$PG")
[ "$DEMO_BEFORE" = "$DEMO_BEFORE2" ] || fail "the demo database is still changing (a batch load?): $DEMO_BEFORE then $DEMO_BEFORE2; nothing created"
LAB_BEFORE=$(counts "$LABPG")
say "demo database counts before (wallets events journals postings results security_events), stable across two reads 12 s apart: $DEMO_BEFORE"
say "lab database counts before: $LAB_BEFORE"

say "== the untouched demo database (read-only): levels and Mismatch rows of the model"
evalsql "$DB" "$TMP/levels.sql" "$TMP/live_levels.txt" readonly || fail "evaluating the model on the demo database failed: $(head -3 "$TMP/eval.err")"
[ "$(grep -c . "$TMP/live_levels.txt")" -gt 0 ] || fail "the level evaluation on the demo database returned no rows"
say "operations per level on the demo database (1 Mismatch, 3 OK, 4 Refused):"; tee -a "$LOG" < "$TMP/live_levels.txt"
evalsql "$DB" "$TMP/red.sql" "$TMP/live_red.txt" readonly || fail "evaluating the Mismatch rows on the demo database failed: $(head -3 "$TMP/eval.err")"
LIVE_RED=$(grep -c . "$TMP/live_red.txt" || true)
say "Mismatch rows on the demo database: $LIVE_RED (expected 104: 96 reversals without a journal + 8 decimals)"
[ "$LIVE_RED" = 104 ] || fail "the demo database does not have the 104 expected Mismatch rows"

create_scratch || fail "cannot create the scratch database $SCRATCH (it exists or the demo stand is down): nothing dropped"
docker exec "$PG" pg_dump -U postgres --no-owner --no-privileges "$DB" > "$TMP/dump.sql" 2>"$TMP/dump.err" || fail "dumping the demo database failed: $(head -3 "$TMP/dump.err")"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -q -v ON_ERROR_STOP=1 < "$TMP/dump.sql" >/dev/null 2>"$TMP/copy.err" || fail "copying the demo database failed: $(head -3 "$TMP/copy.err")"
# a restored dump has no planner statistics: without ANALYZE the model's joins run as nested loops and the evaluation takes many minutes
docker exec "$PG" psql -U postgres -d "$SCRATCH" -q -c "ANALYZE" >/dev/null 2>"$TMP/analyze.err" || fail "ANALYZE of the scratch copy failed: $(head -3 "$TMP/analyze.err")"
SCR_COPY=$(counts "$PG" "$SCRATCH")
say "scratch copy counts: $SCR_COPY (demo at the time of the copy: $DEMO_BEFORE2)"
[ "$SCR_COPY" = "$DEMO_BEFORE2" ] || fail "the scratch copy differs from the demo database"
evalsql "$SCRATCH" "$TMP/levels.sql" "$TMP/base_levels.txt" || fail "baseline evaluation failed: $(head -3 "$TMP/eval.err")"
evalsql "$SCRATCH" "$TMP/red.sql" "$TMP/base_red.txt" || fail "baseline Mismatch evaluation failed: $(head -3 "$TMP/eval.err")"
BASE_RED=$(grep -c . "$TMP/base_red.txt" || true)
say "baseline on the scratch copy: Mismatch rows $BASE_RED (expected 104); operations per level:"; tee -a "$LOG" < "$TMP/base_levels.txt"
[ "$BASE_RED" = 104 ] || fail "the scratch copy does not start with 104 Mismatch rows"

# THE INJECTIONS, scratch only. Wallets are picked by rule from the copy: ETH wallets (no R2 activity) for (a)-(d), the first committed R2 settle and reserve (different players) for (e).
# the wallet's own guards forbid these states (CHECK locked <= real; append-only ledger and receipt triggers): the cases (c), (e1), (e2) need states the wallet cannot reach, so the guards are removed IN THE SCRATCH COPY ONLY
docker exec "$PG" psql -U postgres -d "$SCRATCH" -q -c 'ALTER TABLE wallets DROP CONSTRAINT locked_not_exceeds_real_balance; ALTER TABLE ledger_postings DISABLE TRIGGER USER; ALTER TABLE wallet_operation_results DISABLE TRIGGER USER' >/dev/null 2>"$TMP/alter.err" || fail "removing the guards in the scratch copy failed: $(head -3 "$TMP/alter.err")"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 >"$TMP/ins.out" 2>"$TMP/ins.err" <<SQL || fail "the injections failed: $(head -3 "$TMP/ins.err")"
do \$\$
declare w record; ev uuid; jr uuid; src record; s record; r record; k int := 0;
begin
  -- (a) chain break: a credit of 3 whose balance_before (R - 3) is not the previous balance_after (R); balance_after = R (no other violation); a balanced journal copied from the wallet's first deposit
  for w in select * from wallets where tenant_id = '$TENANT' and brand_id = 'demo-brand' and currency = 'ETH' order by user_id limit 4 loop
    k := k + 1; ev := gen_random_uuid(); jr := gen_random_uuid();
    if k = 1 then
      insert into transaction_events (id, user_id, type, amount, balance_before, balance_after, idempotency_key, reference, metadata, status, inserted_at, tenant_id, currency, wallet_id, brand_id, player_id)
      values (ev, w.user_id, 'credit', 3000000000000000000, w.real_balance - 3000000000000000000, w.real_balance, 'negproof-a', 'deposit', '{}', 'completed', (now() at time zone 'utc'), w.tenant_id, w.currency, w.id, w.brand_id, w.player_id);
      select j.* into src from ledger_journals j join transaction_events e on e.id = j.source_event_id where e.wallet_id = w.id and e.type = 'credit' and e.reference = 'deposit' and e.id <> ev order by j.inserted_at limit 1;
      insert into ledger_journals (id, public_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, operation_id, source_event_id, reference, origin, metadata, inserted_at)
      values (jr, gen_random_uuid(), w.tenant_id, w.brand_id, w.player_id, w.id, w.currency, src.basis, src.journal_type, 'negproof-a', 'negproof-a', ev, 'deposit', src.origin, '{}', (now() at time zone 'utc'));
      insert into ledger_postings (id, journal_id, account_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, side, amount, sequence, metadata, inserted_at)
      select gen_random_uuid(), jr, p.account_id, p.tenant_id, p.brand_id, p.player_id, p.wallet_id, p.currency, p.basis, p.side, 3000000000000000000, p.sequence, '{}', (now() at time zone 'utc') from ledger_postings p where p.journal_id = src.id;
    elsif k = 2 then
      -- (b) the wallet's real balance differs from its newest event by 1, no confirmed cause
      update wallets set real_balance = real_balance + 1000000000000000000 where id = w.id;
    elsif k = 3 then
      -- (c) locked balance above the real balance
      update wallets set locked_balance = real_balance + 1000000000000000000 where id = w.id;
    else
      -- (d1) a credit of 3 with a consistent chain and wallet balance but NO ledger journal
      insert into transaction_events (id, user_id, type, amount, balance_before, balance_after, idempotency_key, reference, metadata, status, inserted_at, tenant_id, currency, wallet_id, brand_id, player_id)
      values (ev, w.user_id, 'credit', 3000000000000000000, w.real_balance, w.real_balance + 3000000000000000000, 'negproof-d1', 'deposit', '{}', 'completed', (now() at time zone 'utc'), w.tenant_id, w.currency, w.id, w.brand_id, w.player_id);
      update wallets set real_balance = real_balance + 3000000000000000000 where id = w.id;
    end if;
  end loop;
  -- (d2) a credit with a journal whose debit total (3) differs from its credit total (2), on another wallet (the ETH wallet after the four above)
  select * into w from wallets where tenant_id = '$TENANT' and brand_id = 'demo-brand' and currency = 'ETH' order by user_id offset 4 limit 1;
  ev := gen_random_uuid(); jr := gen_random_uuid();
  insert into transaction_events (id, user_id, type, amount, balance_before, balance_after, idempotency_key, reference, metadata, status, inserted_at, tenant_id, currency, wallet_id, brand_id, player_id)
  values (ev, w.user_id, 'credit', 3000000000000000000, w.real_balance, w.real_balance + 3000000000000000000, 'negproof-d2', 'deposit', '{}', 'completed', (now() at time zone 'utc'), w.tenant_id, w.currency, w.id, w.brand_id, w.player_id);
  update wallets set real_balance = real_balance + 3000000000000000000 where id = w.id;
  select j.* into src from ledger_journals j join transaction_events e on e.id = j.source_event_id where e.wallet_id = w.id and e.type = 'credit' and e.reference = 'deposit' and e.id <> ev order by j.inserted_at limit 1;
  insert into ledger_journals (id, public_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, operation_id, source_event_id, reference, origin, metadata, inserted_at)
  values (jr, gen_random_uuid(), w.tenant_id, w.brand_id, w.player_id, w.id, w.currency, src.basis, src.journal_type, 'negproof-d2', 'negproof-d2', ev, 'deposit', src.origin, '{}', (now() at time zone 'utc'));
  insert into ledger_postings (id, journal_id, account_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, side, amount, sequence, metadata, inserted_at)
  select gen_random_uuid(), jr, p.account_id, p.tenant_id, p.brand_id, p.player_id, p.wallet_id, p.currency, p.basis, p.side, case when p.side = 'debit' then 3000000000000000000 else 2000000000000000000 end, p.sequence, '{}', (now() at time zone 'utc')
  from ledger_postings p where p.journal_id = src.id;
  -- (e1) an R2 settle whose receipt amount is 1 above what the settle takes out of the locked pocket: the real balance falls by less than "its amount"
  select * into s from wallet_operation_results where tenant_id = '$TENANT' and operation_type = 'withdrawal_settle' and status = 'committed' order by inserted_at limit 1;
  update wallet_operation_results set result_payload = jsonb_set(result_payload, '{posted_legs,0,amount_units}', to_jsonb(((result_payload->'posted_legs'->0->>'amount_units')::numeric + 1000000000000000000)::text)) where id = s.id;
  -- (e2) an R2 reserve (another player) whose journal postings are both raised by 1: balanced, but the locked pocket and so the real balance move by 1 more than the reserve's amount
  select * into r from wallet_operation_results where tenant_id = '$TENANT' and operation_type = 'withdrawal_reserve' and status = 'committed' and player_id <> s.player_id order by inserted_at limit 1;
  update ledger_postings set amount = amount + 1000000000000000000 where journal_id = r.ledger_journal_id;
  raise notice 'WALLETS_OK';
end \$\$;
SQL
say "scratch: injected (a) chain break, (b) wallet balance off by 1, (c) locked above real, (d1) credit without journal, (d2) journal 3 debit / 2 credit, (e1) R2 settle receipt amount +1, (e2) R2 reserve postings +1"

say "== the Wallets model on the SCRATCH copy: operations per level, then the Mismatch rows"
evalsql "$SCRATCH" "$TMP/levels.sql" "$TMP/scr_levels.txt" || fail "the level evaluation on the scratch copy failed: $(head -3 "$TMP/eval.err")"
tee -a "$LOG" < "$TMP/scr_levels.txt"
evalsql "$SCRATCH" "$TMP/red.sql" "$TMP/scr_red.txt" || fail "the Mismatch evaluation on the scratch copy failed: $(head -3 "$TMP/eval.err")"
tee -a "$LOG" < "$TMP/scr_red.txt"
cp "$TMP/scr_red.txt" "$ROOT/docs/rill-evidence/wallets/negative-proof-levels-red-rows.txt"
SCR_RED=$(grep -c . "$TMP/scr_red.txt" || true)
say "Mismatch rows on the scratch copy: $SCR_RED (expected 111 = 104 + 7 injected)"
# wallets of the cases, read from the copy
wid() { pgx "select id from wallets where tenant_id = '$TENANT' and currency = 'ETH' order by user_id offset $1 limit 1" "$SCRATCH"; }
WA=$(wid 0); WB=$(wid 1); WC=$(wid 2); WD1=$(wid 3); WD2=$(wid 4)
WE1=$(pgx "select w.id from wallet_operation_results r join wallets w on w.tenant_id = r.tenant_id and w.user_id = r.player_id and w.currency = 'USDT' where r.tenant_id = '$TENANT' and r.operation_type = 'withdrawal_settle' and r.status = 'committed' order by r.inserted_at limit 1" "$SCRATCH")
WE2=$(pgx "select w.id from wallet_operation_results r join wallets w on w.tenant_id = r.tenant_id and w.user_id = r.player_id and w.currency = 'USDT' where r.tenant_id = '$TENANT' and r.operation_type = 'withdrawal_reserve' and r.status = 'committed' and r.player_id <> (select player_id from wallet_operation_results where tenant_id = '$TENANT' and operation_type = 'withdrawal_settle' and status = 'committed' order by inserted_at limit 1) order by r.inserted_at limit 1" "$SCRATCH")
okcase() { # okcase <rule> <reason text> <wallet id> <sentence fragment>: the row with that reason AND that wallet AND that sentence exists and is Mismatch
  if grep -F "$2" "$TMP/scr_red.txt" | grep -F "$3" | grep -qF "$4"; then say "OK   rule $1: Mismatch row '$2' on wallet $3 with sentence containing '$4'"; else fail "rule $1: no Mismatch row with '$2' and '$4' on wallet $3"; fi
}
okcase a "Money missing between operations" "$WA" "starts from"
okcase b "Wallet balance differs from last operation" "$WB" "The wallet shows"
okcase c "Reserved more than the balance" "$WC" "reserved for a withdrawal"
okcase d1 "No accounting record" "$WD1" "accounting has no record"
okcase d2 "Accounting record does not balance" "$WD2" "does not balance"
okcase e1 "Withdrawal changed balance by wrong amount" "$WE1" "real balance changed by"
okcase e2 "Withdrawal changed balance by wrong amount" "$WE2" "real balance changed by"
[ "$SCR_RED" = 111 ] || fail "expected exactly 111 Mismatch rows in the scratch copy (104 + 7), got $SCR_RED"
# nothing else moved: Refused (4) is equal to the baseline and OK (3) lost nothing but the injected operations (checked by the Mismatch count above)
for lvl in 4; do
  b=$(awk -v l=$lvl '$1 == l {print $2}' FS=' [|] ' "$TMP/base_levels.txt"); s=$(awk -v l=$lvl '$1 == l {print $2}' FS=' [|] ' "$TMP/scr_levels.txt")
  say "level $lvl: baseline ${b:-0}, scratch ${s:-0}"; [ "${b:-0}" = "${s:-0}" ] || fail "level $lvl changed by the injections (baseline ${b:-0}, scratch ${s:-0})"
done

say "== the same evaluation on the untouched demo database again (read-only)"
evalsql "$DB" "$TMP/red.sql" "$TMP/live_red2.txt" readonly || fail "the final Mismatch evaluation on the demo database failed: $(head -3 "$TMP/eval.err")"
LIVE_RED2=$(grep -c . "$TMP/live_red2.txt" || true)
say "Mismatch rows on the demo database after the proof: $LIVE_RED2 (expected 104)"
[ "$LIVE_RED2" = 104 ] || fail "the demo database Mismatch rows changed after the proof"

drop_scratch
say "scratch database present after the drop: $(pgx "select count(*) from pg_database where datname = '$SCRATCH'") (expected 0); databases now: $(pgx "select string_agg(datname, ',' order by datname) from pg_database")"
DEMO_AFTER=$(counts "$PG"); LAB_AFTER=$(counts "$LABPG")
say "demo database counts after: $DEMO_AFTER"; say "lab database counts after: $LAB_AFTER"
[ "$DEMO_BEFORE2" = "$DEMO_AFTER" ] || fail "the demo database counts changed during the proof"
[ "$LAB_BEFORE" = "$LAB_AFTER" ] || fail "the lab database counts changed"
exists "$SCRATCH" && fail "the scratch database is still there"
say "NEGATIVE PROOF OBSERVED: each injected case (a)..(e) is shown as a Mismatch row with its plain reason, wallet and What-happened sentence in the scratch copy (104 + 7 Mismatch rows, Refused unchanged); demo database 104 Mismatch rows before and after, counts equal; lab counts equal; scratch removed"
