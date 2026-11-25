#!/bin/sh
# One command for a fresh-database run of every journey and INV (S3/T5, QC-RUN-01..04).
#   WALLET_DIR=<your wallet checkout> stack/clean_run.sh
#   WALLET_DIR=... stack/clean_run.sh --selftest   stubbed docker and lab: the restore discipline, no real stack touched
#
# 1. records the lab's row counts (read only) and stops the lab WITHOUT deleting its data (`stack/lab.sh down`, never --wipe);
# 2. builds and starts a fresh clean-run stack: its own compose project wallet-e2e-clean-<pid>-<random>, its own volume (empty database);
# 3. publishes the gameplay policy to it and runs `journeys/run_all.py` (all journeys, INV last; the GPL simulation runs 500 rounds);
# 4. prints the per-category summary and saves it to results/clean-run-<run-id>.counts (git-ignored);
# 5. removes ONLY what it created (that project's containers, volume and image) and starts the lab again; the lab row counts must be equal.
# Both stacks publish the same ports (unchanged), so they cannot run together. Any exit path, including TERM, INT and HUP, runs the same
# ownership-aware cleanup: the clean project is removed only if this invocation claimed it, the lab is restarted only if this invocation
# stopped it, and `--wipe` is only ever used with the clean project's own name. Exit 0 only if the journeys exit 0, the clean stack is gone,
# the lab is back and the lab counts are equal.
# Needs docker, uv, WALLET_DIR; the journeys' database URL is built at run time from the clean stack's own postgres environment (never stored).
set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
: "${WALLET_DIR:?WALLET_DIR is not set: export WALLET_DIR=<path of your wallet checkout>}"
[ -f "$WALLET_DIR/docker-compose.yml" ] || { echo "clean run: no docker-compose.yml in WALLET_DIR=$WALLET_DIR" >&2; exit 2; }
# test hooks (used by --selftest only): the lab script, the docker command, the policy command, the journeys command, the output folder
LAB_SH=${CLEAN_RUN_LAB_SH:-$ROOT/stack/lab.sh}
DOCKER=${CLEAN_RUN_DOCKER:-docker}
POLICY_CMD=${CLEAN_RUN_POLICY:-uv run python stack/publish_policy.py}
JOURNEYS_CMD=${CLEAN_RUN_JOURNEYS:-uv run python journeys/run_all.py}

LAB=${LAB_PROJECT:-wallet-e2e-lab-s1}
LAB_DB=${LAB_DB_NAME:-casino_wallet_prod}
CLEAN=wallet-e2e-clean-$$-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')
case $CLEAN in "$LAB"*) echo "clean run: the clean project name must differ from the lab's" >&2; exit 2 ;; esac
LAB_PG=${LAB}-postgres-1
CLEAN_PG=${CLEAN}-postgres-1
LAB_STOPPED=0      # claimed BEFORE stopping the lab: cleanup then restarts it
CLEAN_CLAIMED=0    # claimed BEFORE building the clean stack: cleanup then removes exactly this project
CHILD=""
RC=0
OUTDIR=${CLEAN_RUN_OUTDIR:-$ROOT/results}
mkdir -p "$OUTDIR"

say() { echo "clean run: $*"; }
counts() { # container -> row counts of the tables the lab protects (read only)
  $DOCKER exec "$1" psql -U postgres -d "$LAB_DB" -At -c "select 'wallets', count(*) from wallets union all select 'transaction_events', count(*) from transaction_events union all select 'ledger_journals', count(*) from ledger_journals union all select 'ledger_postings', count(*) from ledger_postings union all select 'ledger_accounts', count(*) from ledger_accounts union all select 'wallet_source_cash_sessions', count(*) from wallet_source_cash_sessions union all select 'security_events', count(*) from security_events order by 1"
}
lab_running() { $DOCKER ps --format '{{.Names}}' | grep -qx "$LAB_PG"; }
# run a long command in its own process group so that a signal is handled at once (the trap runs while `wait` is waiting) and cleanup can stop the whole group
set -m
fg() { "$@" & CHILD=$!; wait "$CHILD"; r=$?; CHILD=""; return $r; }
stop_child() { [ -n "$CHILD" ] && { kill -TERM -- "-$CHILD" 2>/dev/null || kill -TERM "$CHILD" 2>/dev/null; wait "$CHILD" 2>/dev/null; CHILD=""; }; return 0; }

cleanup() {
  in=$?  # the status this script was exiting with: it is kept; a cleanup failure turns a success into a failure
  trap - TERM INT HUP
  [ "$RC" = 0 ] && RC=$in
  stop_child
  if [ "$CLEAN_CLAIMED" = 1 ]; then
    say "removing the clean-run stack $CLEAN (its containers, its volume, its image)"
    LAB_PROJECT=$CLEAN "$LAB_SH" down --wipe >/dev/null 2>&1 || { say "FAIL: could not remove $CLEAN"; RC=1; }
    $DOCKER image rm "${CLEAN}-wallet" >/dev/null 2>&1
    left=$($DOCKER ps -a --format '{{.Names}}' | grep -c "^${CLEAN}-"; $DOCKER volume ls --format '{{.Name}}' | grep -c "^${CLEAN}_")
    [ "$(echo "$left" | tr -d '\n ')" = "00" ] && CLEAN_CLAIMED=0 || { say "FAIL: containers or volumes of $CLEAN are left"; RC=1; }
  fi
  if [ "$LAB_STOPPED" = 1 ]; then
    say "starting the lab again"
    if fg "$LAB_SH" up >/dev/null 2>&1; then LAB_STOPPED=0; else say "FAIL: the lab did not come back: run stack/lab.sh up"; RC=1; fi
  fi
  if [ -n "${BEFORE:-}" ]; then
    AFTER=$(counts "$LAB_PG" 2>/dev/null)
    if [ "$BEFORE" = "$AFTER" ]; then say "lab data counts equal before and after"; else say "FAIL: lab data counts differ"; say "before: $BEFORE"; say "after:  $AFTER"; RC=1; fi
  fi
  exit "$RC"
}
on_signal() { RC=${1:-1}; say "interrupted (signal $1): cleaning up"; exit "$RC"; }
trap cleanup EXIT
trap 'on_signal 143' TERM
trap 'on_signal 130' INT
trap 'on_signal 129' HUP

if [ "${1:-}" = "--selftest" ]; then
  trap - EXIT TERM INT HUP
  ST=$(mktemp -d); BAD=0; SELF=$ROOT/stack/clean_run.sh
  trap 'rm -rf "$ST"' EXIT
  mkdir "$ST/stub"
  cat > "$ST/stub/lab.sh" <<'STUB'
#!/bin/sh
P=${LAB_PROJECT:-wallet-e2e-lab-s1}
echo "$P $*" >> "$STUB_LOG"
case "$P:$1" in
  wallet-e2e-lab-s1:up) touch "$STUB_DIR/lab_up" ;;
  wallet-e2e-lab-s1:down) rm -f "$STUB_DIR/lab_up" ;;
  *:up) [ -n "${STUB_CLEAN_UP_FAILS:-}" ] && exit 1; touch "$STUB_DIR/clean_up" ;;
  *:down) rm -f "$STUB_DIR/clean_up" ;;
esac
STUB
  cat > "$ST/stub/docker" <<'STUB'
#!/bin/sh
case "$1" in
  ps) [ "${2:-}" = "-a" ] || { [ -f "$STUB_DIR/lab_up" ] && echo wallet-e2e-lab-s1-postgres-1; } ;;
  exec) [ -n "${STUB_COUNTS_FAIL:-}" ] && case "$*" in *psql*) exit 1 ;; esac
        case "$*" in *POSTGRES_USER*) echo u ;; *POSTGRES_PASSWORD*) echo p ;; *) echo "wallets|5" ;; esac ;;
esac
exit 0
STUB
  chmod +x "$ST/stub/lab.sh" "$ST/stub/docker"
  chk() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; BAD=1; fi; }
  # run the real script against the stubs: $1 = journeys command, the rest = extra env; lab starts "up" unless STUB_LAB_DOWN is set
  fresh() { : > "$ST/log"; rm -f "$ST/lab_up" "$ST/clean_up" "$ST/started"; [ -n "${STUB_LAB_DOWN:-}" ] || touch "$ST/lab_up"; }
  hooks() { echo "STUB_DIR=$ST STUB_LOG=$ST/log CLEAN_RUN_LAB_SH=$ST/stub/lab.sh CLEAN_RUN_DOCKER=$ST/stub/docker CLEAN_RUN_OUTDIR=$ST/out"; }
  launch() { # journeys command -> starts the script in the background with the default SIGINT, child pid in $CHILDPID
    # shellcheck disable=SC2046
    env $(hooks) CLEAN_RUN_POLICY="echo \$E2E_BASE_URL > $ST/policy_url" CLEAN_RUN_JOURNEYS="$1" python3 -c 'import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp("sh", ["sh"] + sys.argv[1:])' "$SELF" >"$ST/out.txt" 2>&1 &
    CHILDPID=$!
  }
  OK='echo "CATEGORY X: 1 PASS, 0 KNOWN, 0 FIXED, 0 FAIL"; echo "SUMMARY run=r1 wallet_commit=c journeys=1 failed=0 PASS=1 FAIL=0 KNOWN=0 FIXED=0 NOTE=0"'
  lineno() { grep -n "$1" "$ST/log" | head -1 | cut -d: -f1; }
  nowipe_lab() { ! grep -q "^wallet-e2e-lab-s1 down --wipe" "$ST/log"; }
  order() { a=$(lineno "$1"); b=$(lineno "$2"); [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }
  # A. a normal run: lab stopped (no wipe), clean stack built, journeys, clean stack wiped, lab restarted, summary saved
  fresh; launch "$OK"; wait "$CHILDPID"; code=$?
  chk "normal run exits 0 (exit $code)" '[ "$code" = 0 ]'
  chk "order: lab down, clean up, clean wipe, lab up" 'order "^wallet-e2e-lab-s1 down" "^wallet-e2e-clean-.* up" && order "^wallet-e2e-clean-.* up" "^wallet-e2e-clean-.* down --wipe" && order "^wallet-e2e-clean-.* down --wipe" "^wallet-e2e-lab-s1 up"'
  chk "the lab is never wiped" 'nowipe_lab'
  chk "the summary is saved" 'grep -q "CATEGORY X" "$ST"/out/clean-run-r1.counts'
  # B. TERM and INT while the journeys run: exit non-zero, the clean stack wiped, the lab restarted, the lab never wiped
  for sig in TERM INT; do
    fresh; launch "touch $ST/started; exec sleep 600"
    i=0; until [ -f "$ST/started" ] || [ $i -gt 30 ]; do i=$((i + 1)); sleep 1; done
    kill -"$sig" "$CHILDPID"; wait "$CHILDPID"; code=$?
    chk "$sig during the journeys: exits non-zero (exit $code)" '[ "$code" != 0 ]'
    chk "$sig: the clean stack is wiped and the lab restarted after it" 'order "^wallet-e2e-clean-.* down --wipe" "^wallet-e2e-lab-s1 up"'
    chk "$sig: the lab is never wiped" 'nowipe_lab'
    chk "$sig: the journeys process is gone" '! pgrep -f "sleep 600" >/dev/null'
  done
  # C. the clean stack fails to start: still wiped (claimed before the build), the lab restarted, non-zero
  fresh; STUB_CLEAN_UP_FAILS=1; export STUB_CLEAN_UP_FAILS; launch "$OK"; wait "$CHILDPID"; code=$?; unset STUB_CLEAN_UP_FAILS
  chk "a failed clean stack exits non-zero (exit $code)" '[ "$code" != 0 ]'
  chk "it is still wiped and the lab restarted" 'order "^wallet-e2e-clean-.* down --wipe" "^wallet-e2e-lab-s1 up" && nowipe_lab'
  # D. no lab running: nothing is stopped or restarted
  STUB_LAB_DOWN=1; fresh; unset STUB_LAB_DOWN; launch "$OK"; wait "$CHILDPID"; code=$?
  chk "without a lab: exits 0 (exit $code)" '[ "$code" = 0 ]'
  chk "without a lab: the lab is neither stopped nor started" '! grep -q "^wallet-e2e-lab-s1" "$ST/log"'
  # E. the first read of the lab counts fails: non-zero (the status is kept through the cleanup), and the lab is never stopped
  fresh; STUB_COUNTS_FAIL=1; export STUB_COUNTS_FAIL; launch "$OK"; wait "$CHILDPID"; code=$?; unset STUB_COUNTS_FAIL
  chk "an unreadable lab count exits non-zero (exit $code)" '[ "$code" != 0 ]'
  chk "the lab was not stopped and no clean stack was built" '[ ! -s "$ST/log" ]'
  # F. an inherited E2E_BASE_URL for another local wallet must not reach the policy command or the journeys
  fresh; E2E_BASE_URL=http://127.0.0.1:4000; export E2E_BASE_URL
  launch 'echo "$E2E_BASE_URL" > '"$ST"'/journeys_url; '"$OK"; wait "$CHILDPID"; code=$?; unset E2E_BASE_URL
  chk "with a conflicting inherited E2E_BASE_URL the run still exits 0 (exit $code)" '[ "$code" = 0 ]'
  chk "the journeys talk to the clean stack's API, not to the inherited URL" '[ "$(cat "$ST/journeys_url")" = http://127.0.0.1:4001 ]'
  chk "the policy command talks to the clean stack's API too" '[ "$(cat "$ST/policy_url")" = http://127.0.0.1:4001 ]'
  # G. inherited ports (E2E_API_PORT, E2E_DB_PORT) must not move the API or the database away from the clean stack's fixed ports
  fresh; E2E_API_PORT=4000; E2E_DB_PORT=5999; export E2E_API_PORT E2E_DB_PORT
  launch 'echo "$E2E_BASE_URL" > '"$ST"'/journeys_url; echo "$E2E_DATABASE_URL" > '"$ST"'/journeys_db; '"$OK"; wait "$CHILDPID"; code=$?; unset E2E_API_PORT E2E_DB_PORT
  chk "with conflicting E2E_API_PORT and E2E_DB_PORT the run still exits 0 (exit $code)" '[ "$code" = 0 ]'
  chk "the journeys' API is the fixed port 4001" '[ "$(cat "$ST/journeys_url")" = http://127.0.0.1:4001 ]'
  chk "the policy command's API is the fixed port 4001" '[ "$(cat "$ST/policy_url")" = http://127.0.0.1:4001 ]'
  chk "the journeys' database is the fixed port 5433" 'case "$(cat "$ST/journeys_db")" in *@127.0.0.1:5433/*) true ;; *) false ;; esac'
  [ $BAD = 0 ] && echo "selftest ok: stop and restore the lab without --wipe, wipe only the clean project, TERM/INT/failed build/no lab/unreadable counts/conflicting API URL, API port and DB port" || echo "selftest FAILED"
  exit $BAD
fi

if lab_running; then
  BEFORE=$(counts "$LAB_PG") || { say "cannot read the lab counts"; exit 1; }
  say "lab data counts before:"; echo "$BEFORE" | sed 's/^/    /'
  LAB_STOPPED=1
  say "stopping the lab (data kept: no --wipe)"
  fg "$LAB_SH" down || { say "FAIL: could not stop the lab"; RC=1; exit 1; }
else
  say "the lab is not running: nothing to stop or restore"
fi

CLEAN_CLAIMED=1
say "building the clean-run stack $CLEAN from $WALLET_DIR"
fg env LAB_PROJECT="$CLEAN" "$LAB_SH" up >"$OUTDIR/clean-run-up-$$.log" 2>&1 || { say "FAIL: the clean-run stack did not start (last lines of its log):"; tail -5 "$OUTDIR/clean-run-up-$$.log"; RC=1; exit 1; }
rm -f "$OUTDIR/clean-run-up-$$.log"

# everything the journeys and the policy command talk to is the clean stack: an inherited E2E_BASE_URL (or a fixed run id) must not redirect them
# pinned to the ports Compose publishes (4001 API, 5433 postgres; ports unchanged): no inherited variable can move them
E2E_BASE_URL="http://127.0.0.1:4001"
export E2E_BASE_URL
unset E2E_RUN_ID
# the database URL is built from the clean stack's own postgres environment at run time: nothing is stored
PGU=$($DOCKER exec "$CLEAN_PG" printenv POSTGRES_USER) && PGP=$($DOCKER exec "$CLEAN_PG" printenv POSTGRES_PASSWORD) || { say "FAIL: cannot read the clean stack's database settings"; RC=1; exit 1; }
E2E_DATABASE_URL="postgresql://$PGU:$PGP@127.0.0.1:5433/$LAB_DB"
export E2E_DATABASE_URL
unset PGU PGP
fg env LAB_PROJECT="$CLEAN" sh -c "$POLICY_CMD" || { say "FAIL: the gameplay policy was not applied"; RC=1; exit 1; }
LOG=$OUTDIR/clean-run-$$.out
say "running the journeys: $JOURNEYS_CMD"
fg sh -c "{ $JOURNEYS_CMD 2>&1; echo \$? > '$LOG.rc'; } | tee '$LOG'"
JR=$(cat "$LOG.rc" 2>/dev/null || echo 1)
rm -f "$LOG.rc"
RUN_ID=$(sed -n 's/^SUMMARY run=\([^ ]*\) .*/\1/p' "$LOG" | tail -1)
COUNTS=$OUTDIR/clean-run-${RUN_ID:-unknown}.counts
grep -E '^(CATEGORY|INV:|SUMMARY)' "$LOG" | sed 's/ wallet_commit=[^ ]*//; s/run=[^ ]* //' > "$COUNTS"
say "summary of run ${RUN_ID:-?} (saved to ${COUNTS#"$ROOT"/}):"; sed 's/^/    /' "$COUNTS"
rm -f "$LOG"
[ "$JR" = 0 ] || { say "the journeys exited $JR"; RC=1; }
exit "$RC"
