#!/bin/sh
# Negative proofs for the Rill dashboards (S3/T4, QC-RILL-05): the dashboards show a broken check and an unbalanced journal.
#   tools/negative_proofs.sh             the two proofs
#   tools/negative_proofs.sh --selftest  a pre-existing scratch name is never dropped; TERM and INT leave nothing behind (uses throwaway scratch names only)
# Needs the lab (docker) and the Rill binary in .tools/. Exit 0 only when BOTH proofs are observed and the scratch database is removed.
#
# Proof 1: `journeys/hlt/01-health/journey.py --force-fail 1` writes a FAIL row of category HLT (not ZZZ) in its own run. The run goes to a
#   TEMPORARY results directory (the repository's results/ is never touched, so the clean run stays the latest run of the real dashboards);
#   a temporary Rill project with the REAL e2e_runs definitions (copied from rill/) reads it, and the e2e_runs metrics view must show
#   latest_run_fail = 1 for the forced run and the FAIL row.
# Proof 2: the lab database is only READ: pg_dump (schema + the tables of the invariants and models) into a NEW scratch database, ONE
#   unbalanced journal (debit 100, credit 99) inserted into the SCRATCH copy only, a temporary Rill project with the REAL wallet_invariants
#   definitions points its postgres connector (role rill_reader) at the scratch database; the wallet_invariants metrics view must show
#   exactly one violation (INV-04, unequal debit and credit totals) where the baseline shows none. The scratch database is dropped at the end
#   (also on failure) and its absence is checked. The lab row counts must be equal before and after.
set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
RILL=$ROOT/.tools/rill
PROJECT=${LAB_PROJECT:-wallet-e2e-lab-s1}
PG=${PROJECT}-postgres-1
LAB_DB=${LAB_DB_NAME:-casino_wallet_prod}
OUT=$ROOT/docs/rill-evidence/negative-proofs
RUN=$(date -u +%Y%m%dT%H%M%SZ)
# a name no other invocation can share: pid + random suffix (NEGATIVE_PROOFS_SCRATCH is for --selftest only and must keep the prefix)
SCRATCH=${NEGATIVE_PROOFS_SCRATCH:-e2e_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')}
case $SCRATCH in e2e_scratch_*) ;; *) echo "scratch database names must start with e2e_scratch_" >&2; exit 2 ;; esac
TMP=$(mktemp -d)
RILL_PID=""
FAILED=0
OWNS_SCRATCH=0  # claimed by create_scratch before its CREATE, only for a name that did not exist: only then may cleanup drop it
case "${1:-}" in
  --selftest|--hold-after-scratch) LOG=/dev/null ;;  # the test modes never touch the recorded evidence
  *) mkdir -p "$OUT"; LOG=$OUT/negative-proofs.log; : > "$LOG" ;;
esac
say() { echo "$*" | tee -a "$LOG"; }
fail() { say "FAIL: $*"; FAILED=1; }

psql_lab() { docker exec "$PG" psql -U postgres -d "$LAB_DB" -At -c "$1"; }
psql_scr() { docker exec "$PG" psql -U postgres -d "$SCRATCH" -At -c "$1"; }

create_scratch() {
  # Ownership is claimed BEFORE the CREATE runs, and only when the name did not exist a moment earlier: a signal that lands anywhere after the
  # claim (also between a successful CREATE and its result) still reaches a DROP ... IF EXISTS of this invocation's own unique name, while a
  # name that already existed is never claimed, so a failed CREATE never leads to a DROP of somebody else's database.
  [ "$(docker exec "$PG" psql -U postgres -d postgres -At -c "select count(*) from pg_database where datname = '$SCRATCH'")" = 0 ] || return 1
  OWNS_SCRATCH=1
  docker exec "$PG" psql -U postgres -d postgres -At -v ON_ERROR_STOP=1 -c "CREATE DATABASE $SCRATCH" >/dev/null 2>&1; rc=$?
  if [ -n "${NEGATIVE_PROOFS_PAUSE_AFTER_CREATE:-}" ]; then  # selftest hook: a window between the CREATE and its result, signalled by the test
    echo "created" > "$NEGATIVE_PROOFS_PAUSE_AFTER_CREATE"; sleep 30 & RILL_PID=$!; wait "$RILL_PID"
  fi
  [ "$rc" = 0 ] || { OWNS_SCRATCH=0; return 1; }
}
drop_scratch() {  # drops only a database this invocation claimed; idempotent
  [ "$OWNS_SCRATCH" = 1 ] || return 0
  docker exec "$PG" psql -U postgres -d postgres -At -c "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1 && OWNS_SCRATCH=0
}
cleanup() {  # idempotent, ownership-aware; runs on EXIT, which TERM, INT and HUP reach through on_signal
  trap - TERM INT HUP
  if [ -n "$RILL_PID" ]; then kill "$RILL_PID" 2>/dev/null; wait "$RILL_PID" 2>/dev/null; RILL_PID=""; fi
  drop_scratch
  rm -rf "$TMP"  # includes the temporary copy of rill/.env
}
on_signal() { exit "$1"; }  # non-zero, through the EXIT trap
trap cleanup EXIT
trap 'on_signal 143' TERM
trap 'on_signal 130' INT
trap 'on_signal 129' HUP

# --hold-after-scratch (used by --selftest): create the scratch database, a temporary .env and a stand-in process, then wait to be interrupted
if [ "${1:-}" = "--hold-after-scratch" ]; then
  create_scratch || { echo "scratch database $SCRATCH exists or cannot be created: not touched" >&2; exit 1; }
  (umask 077; echo "connector.postgres.password=selftest" > "$TMP/.env")
  sleep 600 & RILL_PID=$!
  echo "$$ $RILL_PID $TMP" > "${NEGATIVE_PROOFS_HOLD_FILE:?}"
  wait "$RILL_PID"
  exit 0
fi

# --selftest: a pre-created database must survive a failed CREATE; TERM and INT must remove the scratch database, the process and the temp .env
if [ "${1:-}" = "--selftest" ]; then
  ST=$(mktemp -d); BAD=0
  chk() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; BAD=1; fi; }
  pgx() { docker exec "$PG" psql -U postgres -d "${2:-postgres}" -At -c "$1"; }
  exists() { [ "$(pgx "select count(*) from pg_database where datname = '$1'")" = 1 ]; }
  N=e2e_scratch_selftest_$$
  # 1. collision: the database exists before the run; the run must fail and leave it (and its data) alone
  pgx "CREATE DATABASE ${N}_pre" >/dev/null && pgx "create table keep (x int); insert into keep values (42)" "${N}_pre" >/dev/null
  NEGATIVE_PROOFS_SCRATCH=${N}_pre NEGATIVE_PROOFS_HOLD_FILE=$ST/c sh "$0" --hold-after-scratch >/dev/null 2>&1; code=$?
  chk "a failed CREATE exits non-zero (exit $code)" '[ "$code" != 0 ]'
  chk "the pre-existing database was not dropped" 'exists "${N}_pre"'
  chk "its data is intact" '[ "$(pgx "select x from keep" "${N}_pre")" = 42 ]'
  pgx "DROP DATABASE IF EXISTS ${N}_pre WITH (FORCE)" >/dev/null
  # 2. interruption after the scratch database exists: TERM, then INT
  # (a background job of a non-interactive shell starts with SIGINT ignored, which a script cannot undo: the launcher restores the default first)
  for sig in TERM INT; do
    lc=$(echo "$sig" | tr 'A-Z' 'a-z')  # PostgreSQL folds unquoted names to lower case
    NEGATIVE_PROOFS_SCRATCH=${N}_$lc NEGATIVE_PROOFS_HOLD_FILE=$ST/$sig python3 -c 'import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp("sh", ["sh"] + sys.argv[1:])' "$0" --hold-after-scratch >/dev/null 2>&1 &
    CHILD=$!
    i=0; until [ -s "$ST/$sig" ] || [ $i -gt 60 ]; do i=$((i + 1)); sleep 1; done
    set -- $(cat "$ST/$sig" 2>/dev/null); HELD_TMP=${3:-none}; HELD_PID=${2:-0}
    chk "$sig: the scratch database exists while held" 'exists "${N}_$lc"'
    chk "$sig: the temporary .env exists while held" '[ -f "$HELD_TMP/.env" ]'
    kill -"$sig" "$CHILD" 2>/dev/null; wait "$CHILD"; code=$?
    chk "$sig: exits non-zero (exit $code)" '[ "$code" != 0 ]'
    chk "$sig: the scratch database is gone" '! exists "${N}_$lc"'
    chk "$sig: the stand-in Rill process is gone" '! kill -0 "$HELD_PID" 2>/dev/null'
    chk "$sig: the temporary directory with .env is gone" '[ ! -e "$HELD_TMP" ]'
    pgx "DROP DATABASE IF EXISTS ${N}_$lc WITH (FORCE)" >/dev/null
  done
  # 3. a signal DURING a successful CREATE (between the CREATE and the recording of its result): the database must still be dropped
  for sig in TERM INT; do
    lc=$(echo "$sig" | tr 'A-Z' 'a-z')
    NEGATIVE_PROOFS_SCRATCH=${N}_c$lc NEGATIVE_PROOFS_PAUSE_AFTER_CREATE=$ST/c$sig python3 -c 'import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp("sh", ["sh"] + sys.argv[1:])' "$0" --hold-after-scratch >/dev/null 2>&1 &
    CHILD=$!
    i=0; until [ -s "$ST/c$sig" ] || [ $i -gt 60 ]; do i=$((i + 1)); sleep 1; done
    chk "$sig during CREATE: the database was created" 'exists "${N}_c$lc"'
    kill -"$sig" "$CHILD" 2>/dev/null; wait "$CHILD"; code=$?
    chk "$sig during CREATE: exits non-zero (exit $code)" '[ "$code" != 0 ]'
    chk "$sig during CREATE: the scratch database is gone" '! exists "${N}_c$lc"'
    pgx "DROP DATABASE IF EXISTS ${N}_c$lc WITH (FORCE)" >/dev/null
  done
  rm -rf "$ST"
  [ $BAD = 0 ] && echo "selftest ok: no foreign scratch database is dropped; TERM and INT clean up the database, the process and the temporary .env, also when they land during the CREATE" || echo "selftest FAILED"
  exit $BAD
fi

# lab row counts (read only): everything the proofs could touch
counts() {
  psql_lab "select 'wallets', count(*) from wallets union all select 'transaction_events', count(*) from transaction_events union all select 'ledger_journals', count(*) from ledger_journals union all select 'ledger_postings', count(*) from ledger_postings union all select 'ledger_accounts', count(*) from ledger_accounts union all select 'wallet_source_cash_sessions', count(*) from wallet_source_cash_sessions union all select 'security_events', count(*) from security_events order by 1"
}

# start a temporary Rill project and wait until it answers; stop it with stop_rill (only the PID started here)
start_rill() { # project dir
  (cd "$1" && exec "$RILL" start rill --no-open --no-ui > "$TMP/rill.log" 2>&1) &  # exec: $! is the Rill process itself
  RILL_PID=$!
  i=0
  until (cd "$1" && "$RILL" query --local --path rill --sql "select 1" >/dev/null 2>&1); do
    i=$((i + 1)); [ $i -gt 90 ] && { fail "Rill did not start (see $TMP/rill.log)"; return 1; }
    sleep 2
  done
}
stop_rill() { kill "$RILL_PID" 2>/dev/null; wait "$RILL_PID" 2>/dev/null; RILL_PID=""; }
metrics() { # project dir, sql -> csv on stdout; Rill answers `select 1` before its models are ready, so retry until the metrics query returns a header
  i=0
  while :; do
    out=$(cd "$1" && "$RILL" query --local --path rill --resolver metrics_sql --properties "\"sql=$2\"" --limit 10000 --format csv 2>/dev/null)
    [ -n "$out" ] && { printf '%s\n' "$out"; return 0; }
    i=$((i + 1)); [ $i -gt 60 ] && return 1
    sleep 2
  done
}
stamp() { sed "1s/^/run_id,snapshot_at,/; 2,\$s/^/$1,$(date -u '+%Y-%m-%d %H:%M:%S'),/"; }

say "negative proofs $RUN (scratch database $SCRATCH)"
BEFORE=$(counts) || { fail "the lab is not reachable"; exit 1; }
say "lab counts before:"; say "$BEFORE"
RESULTS_BEFORE=$(ls results | wc -l | tr -d ' ')

# ---- proof 1: --force-fail shows FAIL in E2E runs ------------------------------------------------------------------
say "== proof 1: a forced failure in E2E runs"
P1=$TMP/p1
mkdir -p "$P1/rill/models" "$P1/rill/metrics" "$P1/rill/dashboards" "$P1/results" "$P1/ev"
cp rill/rill.yaml "$P1/rill/"
cp rill/models/results.yaml rill/models/e2e_checks.yaml "$P1/rill/models/"
cp rill/metrics/e2e_runs_metrics.yaml "$P1/rill/metrics/"
cp rill/dashboards/e2e_runs.yaml "$P1/rill/dashboards/"
CLEAN=$(ls results/*.jsonl | grep -v '\.model\.jsonl' | sort | tail -1)
cp "$CLEAN" "$P1/results/"
CLEAN_ID=$(basename "$CLEAN" .jsonl)
say "clean run copied for comparison: $CLEAN_ID"
E2E_RESULTS_DIR=$P1/results E2E_EVIDENCE_ROOT=$P1/ev uv run python journeys/hlt/01-health/journey.py --force-fail 1 > "$TMP/hlt.out" 2>&1
HLT_EXIT=$?
say "forced journey exit code: $HLT_EXIT (expected 1)"
[ "$HLT_EXIT" = 1 ] || fail "the forced run did not exit 1"
FORCED=$(ls "$P1/results" | grep -v "$CLEAN_ID" | grep '\.jsonl$' | sed 's/\.jsonl$//' | head -1)
say "forced run id: $FORCED"
if start_rill "$P1"; then
  metrics "$P1" "select latest_run_id, latest_run_checks, latest_run_fail from e2e_runs_metrics" | stamp "$FORCED" > "$OUT/proof1-e2e-runs-latest.csv"
  metrics "$P1" "select run_id, status, check_name, checks from e2e_runs_metrics where status = 'FAIL'" | stamp "$FORCED" > "$OUT/proof1-e2e-runs-fail-rows.csv"
  # the row's own text: the check name and the harness's forced-failure observation, from the results model that E2E runs is built on
  (cd "$P1" && "$RILL" query --local --path rill --format csv --limit 10 --sql "select check_name, status, observed from e2e_checks where run_id = '$FORCED' and status = 'FAIL'") | stamp "$FORCED" > "$OUT/proof1-forced-fail-row.csv"
  stop_rill
  say "the forced FAIL row:"; cat "$OUT/proof1-forced-fail-row.csv" | tee -a "$LOG"
  say "e2e_runs latest run:"; cat "$OUT/proof1-e2e-runs-latest.csv" | tee -a "$LOG"
  say "e2e_runs FAIL rows:"; cat "$OUT/proof1-e2e-runs-fail-rows.csv" | tee -a "$LOG"
  grep -q "^$FORCED,.*,$FORCED,[0-9]*,1$" "$OUT/proof1-e2e-runs-latest.csv" || fail "E2E runs does not show the forced run as latest with 1 FAIL"
  grep -q "forced failure (--force-fail 1)" "$OUT/proof1-forced-fail-row.csv" || fail "the forced FAIL row is not in E2E runs"
  [ "$(grep -c "$FORCED" "$OUT/proof1-e2e-runs-fail-rows.csv")" = 1 ] || fail "the forced run should have exactly one FAIL row"
fi
[ "$(ls results | wc -l | tr -d ' ')" = "$RESULTS_BEFORE" ] || fail "the repository results/ changed: the forced run must stay isolated"
[ $FAILED = 0 ] && say "PROOF 1 OBSERVED: the forced failure shows FAIL in E2E runs (latest run $FORCED, 1 FAIL); results/ untouched"

# ---- proof 2: one unbalanced journal in a scratch copy shows one violation in Wallet invariants ---------------------------
say "== proof 2: an unbalanced journal in a scratch copy"
create_scratch || { fail "cannot create the scratch database $SCRATCH (it exists or the lab is down): nothing dropped"; exit 1; }
TABLES="-t wallets -t transaction_events -t ledger_journals -t ledger_postings -t ledger_accounts -t wallet_source_cash_sessions -t wallet_source_cash_rounds -t security_events"
docker exec "$PG" pg_dump -U postgres --schema-only "$LAB_DB" | docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -q -v ON_ERROR_STOP=1 >/dev/null 2>"$TMP/schema.err" || fail "schema copy failed: $(head -3 "$TMP/schema.err")"
# shellcheck disable=SC2086
docker exec "$PG" pg_dump -U postgres --data-only --disable-triggers $TABLES "$LAB_DB" | docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -q -v ON_ERROR_STOP=1 >/dev/null 2>"$TMP/data.err" || fail "data copy failed: $(head -3 "$TMP/data.err")"
SCR_J=$(psql_scr "select count(*) from ledger_journals"); LAB_J=$(psql_lab "select count(*) from ledger_journals")
say "scratch copy holds $SCR_J journals (lab: $LAB_J)"
[ "$SCR_J" = "$LAB_J" ] || fail "the scratch copy differs from the lab"

# the invariants model SQL (the SAME text rill/models/lab_invariants.yaml runs), baseline on the scratch copy before the insert
INV_SQL=$(awk '/^sql: \|/{f=1; next} /^refresh:/{f=0} f' rill/models/lab_invariants.yaml | sed 's/^  //')
baseline=$(printf '%s\n' "select count(*) filter (where expectation = 'zero' and violations > 0), coalesce(sum(violations) filter (where expectation = 'zero'), 0) from ($INV_SQL) q" | docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -At -F ' ' )
say "baseline on the scratch copy (rows with violations that must be 0, their sum): $baseline"
[ "$baseline" = "0 0" ] || fail "the scratch copy already has violations that must be 0: $baseline"

docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 >/dev/null <<SQL || fail "inserting the unbalanced journal failed"
with src as (select j.* from ledger_journals j where (select count(*) from ledger_postings p where p.journal_id = j.id) = 2 order by j.inserted_at limit 1),
nj as (insert into ledger_journals (id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, inserted_at)
       select gen_random_uuid(), tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, 'negative-proof-unbalanced', now() from src returning id)
insert into ledger_postings (id, journal_id, account_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, side, amount, sequence, inserted_at)
select gen_random_uuid(), (select id from nj), p.account_id, p.tenant_id, p.brand_id, p.player_id, p.wallet_id, p.currency, p.basis, p.side,
       case p.side when 'debit' then 100 else 99 end, p.sequence, now()
from ledger_postings p where p.journal_id = (select id from src);
SQL
say "scratch: $(psql_scr "select count(*) from ledger_journals j where journal_type is not null and idempotency_key = 'negative-proof-unbalanced'") unbalanced journal inserted (debit 100, credit 99); lab has $(psql_lab "select count(*) from ledger_journals where idempotency_key = 'negative-proof-unbalanced'")"

# a temporary Rill project with the REAL wallet_invariants definitions and a connector pointed at the scratch database (role rill_reader)
P2=$TMP/p2
mkdir -p "$P2/rill/models" "$P2/rill/metrics" "$P2/rill/dashboards" "$P2/rill/connectors" "$P2/results"
cp rill/rill.yaml "$P2/rill/"
cp rill/models/results.yaml rill/models/e2e_checks.yaml rill/models/latest_run.yaml rill/models/lab_invariants.yaml rill/models/invariants_data.yaml "$P2/rill/models/"
cp rill/metrics/wallet_invariants_metrics.yaml "$P2/rill/metrics/"
cp rill/dashboards/wallet_invariants.yaml "$P2/rill/dashboards/"
sed "s/^dbname: .*/dbname: $SCRATCH/" rill/connectors/postgres.yaml > "$P2/rill/connectors/postgres.yaml"
grep -q "dbname: $SCRATCH" "$P2/rill/connectors/postgres.yaml" || fail "the temporary connector does not point at the scratch database"
(umask 077; cp rill/.env "$P2/rill/.env")  # the role's password, copied into the temp dir and removed with it
cp "$CLEAN" "$P2/results/"
if start_rill "$P2"; then
  metrics "$P2" "select latest_run_id, unexpected_violations, known_gap_violations from wallet_invariants_metrics" | stamp "$CLEAN_ID" > "$OUT/proof2-wallet-invariants-scratch.csv"
  metrics "$P2" "select check_id, title, expectation, violations from wallet_invariants_metrics where expectation = 'zero'" | stamp "$CLEAN_ID" > "$OUT/proof2-wallet-invariants-scratch-by-check.csv"
  stop_rill
  say "wallet_invariants on the SCRATCH copy:"; cat "$OUT/proof2-wallet-invariants-scratch.csv" | tee -a "$LOG"
  cat "$OUT/proof2-wallet-invariants-scratch-by-check.csv" | grep -v ",0$" | tee -a "$LOG"
  grep -q "^$CLEAN_ID,.*,$CLEAN_ID,1," "$OUT/proof2-wallet-invariants-scratch.csv" || fail "Wallet invariants does not show exactly 1 unexpected violation on the scratch copy"
  grep -q "INV-04,journal with unequal debit and credit totals,zero,1$" "$OUT/proof2-wallet-invariants-scratch-by-check.csv" || fail "the violation is not the INV-04 unbalanced journal"
fi

# remove the scratch database and prove it is gone
drop_scratch
LEFT=$(docker exec "$PG" psql -U postgres -d postgres -At -c "select count(*) from pg_database where datname = '$SCRATCH'")
say "scratch database present after the drop: $LEFT (expected 0)"
[ "$LEFT" = 0 ] || fail "the scratch database was not removed"

# the lab itself was never written
AFTER=$(counts)
say "lab counts after:"; say "$AFTER"
[ "$BEFORE" = "$AFTER" ] || fail "lab row counts changed"
[ "$(psql_lab "select count(*) from ledger_journals where idempotency_key = 'negative-proof-unbalanced'")" = 0 ] || fail "the unbalanced journal is in the LAB"
printf '%s\n' "$BEFORE" | sed "s/^/before,/" > "$OUT/lab-counts-before-after.csv"; printf '%s\n' "$AFTER" | sed "s/^/after,/" >> "$OUT/lab-counts-before-after.csv"
[ $FAILED = 0 ] && say "PROOF 2 OBSERVED: one unbalanced journal in the scratch copy = 1 violation in Wallet invariants; scratch removed; lab counts equal"
[ $FAILED = 0 ] && say "NEGATIVE PROOFS OK" || say "NEGATIVE PROOFS FAILED"
exit $FAILED
