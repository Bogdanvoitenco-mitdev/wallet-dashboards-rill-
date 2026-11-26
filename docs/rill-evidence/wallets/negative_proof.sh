#!/bin/sh
# S5/T4 negative proof: the Wallets models flag ONE chain-breaking event as suspicious / new, in a SCRATCH COPY of the demo database.
#   docs/rill-evidence/wallets/negative_proof.sh             run the proof (exit 0 only when it is observed and the scratch database is gone)
#   docs/rill-evidence/wallets/negative_proof.sh --selftest  TERM and INT leave nothing behind (throwaway scratch names only)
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
LOG=$ROOT/docs/rill-evidence/wallets/negative-proof.log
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
say "wallets negative proof $(date -u +%Y%m%dT%H%M%SZ) (scratch database $SCRATCH in $PG)"
[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || fail "$PG is not running"
python3 - "$ROOT/rill/models/wallets_operations.yaml" > "$TMP/model.sql" <<'PY' || fail "cannot extract the model SQL"
import sys, textwrap
t = open(sys.argv[1]).read()
print(textwrap.dedent(t.split("sql: |\n", 1)[1].split("\noutput:", 1)[0]))
PY
# the Wallets model, restricted to the suspicious / new rows, as one statement
{ printf 'select op_id, source, currency, category, sub_category, cause, reason, wallet_id, user_id, op_type, amount, balance_before, balance_after, is_primary from (\n'; cat "$TMP/model.sql"; printf '\n) m where category = %s and sub_category = %s order by op_date;\n' "'suspicious'" "'new'"; } > "$TMP/new_rows.sql"
{ printf 'select category, sub_category, count(*) from (\n'; cat "$TMP/model.sql"; printf '\n) m group by 1, 2 order by 1, 2;\n'; } > "$TMP/by_category.sql"
counts() { docker exec "$1" psql -U postgres -d "${2:-$DB}" -At -F ' ' -c "select (select count(*) from wallets), (select count(*) from transaction_events), (select count(*) from ledger_journals), (select count(*) from ledger_postings), (select count(*) from wallet_operation_results), (select count(*) from security_events)"; }
DEMO_BEFORE=$(counts "$PG"); LAB_BEFORE=$(counts "$LABPG")
say "demo database counts before (wallets events journals postings results security_events): $DEMO_BEFORE"
say "lab database counts before: $LAB_BEFORE"

say "== the untouched demo database (read-only): suspicious / new rows of the model"
# evaluated as the container's superuser with the session forced read-only (a SELECT-only evaluation of the model text)
evalsql "$DB" "$TMP/new_rows.sql" "$TMP/live_new.txt" readonly || fail "evaluating the model on the demo database failed: $(head -3 "$TMP/eval.err")"
say "the model on the demo database, rows by category and sub-category (shows the evaluation ran):"
evalsql "$DB" "$TMP/by_category.sql" "$TMP/live_cat.txt" readonly || fail "the by-category evaluation on the demo database failed: $(head -3 "$TMP/eval.err")"
[ "$(grep -c . "$TMP/live_cat.txt")" -gt 0 ] || fail "the by-category evaluation on the demo database returned no rows"
tee -a "$LOG" < "$TMP/live_cat.txt"
LIVE_NEW=$(grep -c . "$TMP/live_new.txt" || true)
say "suspicious / new rows on the demo database: $LIVE_NEW (expected 0)"
[ "$LIVE_NEW" = 0 ] || fail "the demo database already has suspicious / new rows"

create_scratch || fail "cannot create the scratch database $SCRATCH (it exists or the demo stand is down): nothing dropped"
docker exec "$PG" pg_dump -U postgres --no-owner --no-privileges "$DB" > "$TMP/dump.sql" 2>"$TMP/dump.err" || fail "dumping the demo database failed: $(head -3 "$TMP/dump.err")"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -q -v ON_ERROR_STOP=1 < "$TMP/dump.sql" >/dev/null 2>"$TMP/copy.err" || fail "copying the demo database failed: $(head -3 "$TMP/copy.err")"
SCR_COPY=$(counts "$PG" "$SCRATCH")
say "scratch copy counts: $SCR_COPY (demo: $DEMO_BEFORE)"
[ "$SCR_COPY" = "$DEMO_BEFORE" ] || fail "the scratch copy differs from the demo database"
evalsql "$SCRATCH" "$TMP/new_rows.sql" "$TMP/base_new.txt" || fail "baseline evaluation failed: $(head -3 "$TMP/eval.err")"
BASE_NEW=$(grep -c . "$TMP/base_new.txt" || true)
say "baseline on the scratch copy: suspicious / new rows $BASE_NEW (expected 0)"
[ "$BASE_NEW" = 0 ] || fail "the scratch copy already has suspicious / new rows"

# THE ONE WRITE, scratch only: a credit event of 3 whose balance_before (R - 3) is not the previous balance_after (R), so the balance chain breaks; its balance_after equals the wallet's real
# balance (no other violation) and it has a balanced journal (two postings of 3), copied from the same wallet's first deposit.
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 >/dev/null 2>"$TMP/ins.err" <<SQL || fail "inserting the chain-breaking event failed: $(head -3 "$TMP/ins.err")"
do \$\$
declare w record; ev uuid := gen_random_uuid(); jr uuid := gen_random_uuid(); src record;
begin
  select * into w from wallets where tenant_id = '$TENANT' and brand_id = 'demo-brand' and user_id = 'demo_user_0001' and currency = 'USDT';
  insert into transaction_events (id, user_id, type, amount, balance_before, balance_after, idempotency_key, reference, metadata, status, inserted_at, tenant_id, currency, wallet_id, brand_id, player_id)
  values (ev, w.user_id, 'credit', 3000000000000000000, w.real_balance - 3000000000000000000, w.real_balance, 'negative-proof-chain-break', 'deposit', '{}', 'completed', (now() at time zone 'utc'), w.tenant_id, w.currency, w.id, w.brand_id, w.player_id);
  select j.* into src from ledger_journals j join transaction_events e on e.id = j.source_event_id where e.wallet_id = w.id and e.type = 'credit' and e.reference = 'deposit' and e.id <> ev order by j.inserted_at limit 1;
  insert into ledger_journals (id, public_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, operation_id, source_event_id, reference, origin, metadata, inserted_at)
  values (jr, gen_random_uuid(), w.tenant_id, w.brand_id, w.player_id, w.id, w.currency, src.basis, src.journal_type, 'negative-proof-chain-break', 'negative-proof-chain-break', ev, 'deposit', src.origin, '{}', (now() at time zone 'utc'));
  insert into ledger_postings (id, journal_id, account_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, side, amount, sequence, metadata, inserted_at)
  select gen_random_uuid(), jr, p.account_id, p.tenant_id, p.brand_id, p.player_id, p.wallet_id, p.currency, p.basis, p.side, 3000000000000000000, p.sequence, '{}', (now() at time zone 'utc')
  from ledger_postings p where p.journal_id = src.id;
end \$\$;
SQL
say "scratch: 1 chain-breaking event inserted (credit 3, balance_before = real balance - 3), with a balanced journal; the demo database has $(pgx "select count(*) from transaction_events where idempotency_key = 'negative-proof-chain-break'" "$DB") such event"

say "== the Wallets model on the SCRATCH copy: by category, then the suspicious / new rows"
evalsql "$SCRATCH" "$TMP/by_category.sql" "$TMP/scr_cat.txt" || fail "the by-category evaluation on the scratch copy failed: $(head -3 "$TMP/eval.err")"
tee -a "$LOG" < "$TMP/scr_cat.txt"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -x -F ' | ' -v ON_ERROR_STOP=1 < "$TMP/new_rows.sql" > "$TMP/scr_new.txt" 2>"$TMP/eval.err" || fail "evaluation on the scratch copy failed: $(head -3 "$TMP/eval.err")"
tee -a "$LOG" < "$TMP/scr_new.txt"
evalsql "$SCRATCH" "$TMP/new_rows.sql" "$TMP/scr_new_row.txt" || fail "evaluation on the scratch copy failed: $(head -3 "$TMP/eval.err")"
SCR_NEW=$(grep -c . "$TMP/scr_new_row.txt" || true)
WALLET=$(pgx "select id from wallets where tenant_id = '$TENANT' and user_id = 'demo_user_0001' and currency = 'USDT'" "$SCRATCH")
say "suspicious / new rows on the scratch copy: $SCR_NEW (expected 1); wallet id of the event: $WALLET"
grep -q "Event chain break" "$TMP/scr_new_row.txt" && grep -q "$WALLET" "$TMP/scr_new_row.txt" && [ "$SCR_NEW" = 1 ] || fail "the chain-break row is not shown as suspicious / new with its wallet id"
cp "$TMP/scr_new_row.txt" "$ROOT/docs/rill-evidence/wallets/negative-proof-new-row.txt"

say "== the same evaluation on the untouched demo database again (read-only)"
evalsql "$DB" "$TMP/new_rows.sql" "$TMP/live_new2.txt" readonly || fail "the final evaluation on the demo database failed: $(head -3 "$TMP/eval.err")"
evalsql "$DB" "$TMP/by_category.sql" "$TMP/live_cat2.txt" readonly || fail "the final by-category evaluation on the demo database failed: $(head -3 "$TMP/eval.err")"
[ "$(grep -c . "$TMP/live_cat2.txt")" -gt 0 ] || fail "the final by-category evaluation on the demo database returned no rows"
LIVE_NEW2=$(grep -c . "$TMP/live_new2.txt" || true)
say "suspicious / new rows on the demo database after the proof: $LIVE_NEW2 (expected 0)"
[ "$LIVE_NEW2" = 0 ] || fail "the demo database has suspicious / new rows after the proof"

drop_scratch
say "scratch database present after the drop: $(pgx "select count(*) from pg_database where datname = '$SCRATCH'") (expected 0); databases now: $(pgx "select string_agg(datname, ',' order by datname) from pg_database")"
DEMO_AFTER=$(counts "$PG"); LAB_AFTER=$(counts "$LABPG")
say "demo database counts after: $DEMO_AFTER"; say "lab database counts after: $LAB_AFTER"
[ "$DEMO_BEFORE" = "$DEMO_AFTER" ] || fail "the demo database counts changed"
[ "$LAB_BEFORE" = "$LAB_AFTER" ] || fail "the lab database counts changed"
exists "$SCRATCH" && fail "the scratch database is still there"
[ "$BASE_NEW" = 0 ] && [ "$SCR_NEW" = 1 ] && [ "$LIVE_NEW" = 0 ] && [ "$LIVE_NEW2" = 0 ] || fail "the expected counts (baseline 0, copy 1, demo 0 before and after) do not hold"
say "NEGATIVE PROOF OBSERVED: one chain-breaking event in the scratch copy = one suspicious / new row with the chain-break reason and its wallet id; demo database 0 new rows before and after, counts equal; lab counts equal; scratch removed"
