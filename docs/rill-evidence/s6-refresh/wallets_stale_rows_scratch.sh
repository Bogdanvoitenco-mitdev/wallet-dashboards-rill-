#!/bin/sh
# S6/T6: proof, with the DEPLOYED Wallets pipeline (wallets_operations -> wallets_state -> wallets_rows, the real model files), that rows which CHANGE or LEAVE the snapshot do not stay on the dashboard.
# Everything happens on a SCRATCH COPY of the demo database (new database wallet_e2e_wallets_scratch_<pid>_<random> in the demo Postgres container, dropped and verified gone at the end; the demo database is only read) and in a
# throwaway Rill project in a scratch folder run by the host rill binary on ports 19009/19010. Process safety: if either port is in use the script stops BEFORE starting anything and kills nothing; at the end it stops only the
# rill process it started (recorded PID, started with exec). The source snapshot is refreshed every minute in the scratch (the file's `every: 2m` is replaced).
# Cases (each is asserted; the script exits 1 on the first violation):
#   A. CHANGED / LEAVING row: a `reverse` event without a ledger journal is a suspicious row (reverse_without_journal). Adding its journal to the COPY makes that category row LEAVE the snapshot: it must disappear from wallets_rows
#      (a tombstone in wallets_state), while the event's other rows stay.
#   B. DELETED source row: a fixture deposit event is inserted into the COPY (its rows appear), then deleted by hand: its rows must disappear from wallets_rows.
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd); PG=wallet-e2e-demo-postgres-1; DB=casino_wallet_prod; T=de0de0de-0000-4000-8000-000000000001
SCRATCH=wallet_e2e_wallets_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n'); LOG=$ROOT/docs/rill-evidence/s6-refresh/wallets-stale-rows-scratch.log
W=${SCRATCH_DIR:-/private/tmp/claude-501/s6t6-stale-$$}; PORT=19009; RPID=''; CREATED=0
pgx() { docker exec "$PG" psql -U postgres -d "${2:-postgres}" -At -c "$1"; }
say() { printf '%s\n' "$*" | tee -a "$LOG"; }
cleanup() { rc=$?; trap - EXIT TERM INT HUP
  [ -z "$RPID" ] || { kill "$RPID" 2>/dev/null; wait "$RPID" 2>/dev/null; }
  if [ "$CREATED" = 1 ]; then pgx "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1; if [ "$(pgx "select count(*) from pg_database where datname='$SCRATCH'")" = 0 ]; then say "scratch database $SCRATCH removed (verified gone)"; else say "LEFTOVER SCRATCH DATABASE $SCRATCH"; rc=1; fi; fi
  rm -rf "$W"; exit $rc; }
trap cleanup EXIT; trap 'exit 143' TERM; trap 'exit 130' INT; trap 'exit 129' HUP
for P in $PORT 19010; do if lsof -ti tcp:$P -sTCP:LISTEN >/dev/null 2>&1; then echo "port $P is already in use: stopping without starting or killing anything"; exit 1; fi; done
: > "$LOG"; say "wallets stale rows scratch proof $(date -u +%Y%m%dT%H%M%SZ), scratch database $SCRATCH"
pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1 || { say "cannot create the scratch database"; exit 1; }; CREATED=1; say "scratch database created"
docker exec "$PG" sh -c "pg_dump -U postgres -d $DB | psql -U postgres -d $SCRATCH -q" >/dev/null 2>&1
mkdir -p "$W/rill/models" "$W/rill/connectors"; printf 'compiler: rillv1\ndisplay_name: scratch\nolap_connector: duckdb\n' > "$W/rill/rill.yaml"; cp "$ROOT/rill/.env" "$W/rill/.env"
printf 'type: connector\ndriver: postgres\nhost: 127.0.0.1\nport: 5434\ndbname: %s\nuser: rill_reader\npassword: "{{ .env.connector.postgres_demo.password }}"\nsslmode: disable\n' "$SCRATCH" > "$W/rill/connectors/postgres_demo.yaml"
for m in wallets_operations wallets_state wallets_rows; do cp "$ROOT/rill/models/$m.yaml" "$W/rill/models/$m.yaml"; done
sed -i.bak 's/^  every: 2m.*/  every: 1m/' "$W/rill/models/wallets_operations.yaml"; rm -f "$W/rill/models/wallets_operations.yaml.bak"; grep -c "^  every: 1m" "$W/rill/models/wallets_operations.yaml" >/dev/null || { say "cannot set the 1-minute refresh"; exit 1; }
sh -c 'cd "$1" && exec "$2" start . --no-open --port "$3" --port-grpc 19010' sh "$W/rill" "$ROOT/.tools/rill" "$PORT" > "$W/rill.log" 2>&1 &
RPID=$!
q() { n=0; while [ $n -lt 6 ]; do R=$(curl -s -m 30 -X POST 127.0.0.1:$PORT/v1/instances/default/query/resolver -H 'content-type: application/json' -d "{\"resolver\":\"sql\",\"resolverProperties\":{\"sql\":\"$1\",\"connector\":\"duckdb\"}}"); case $R in *'"data"'*) break;; esac; n=$((n+1)); sleep 3; done; printf '%s' "$R"; }
val() { q "$1" | python3 -c "import json,sys; d=json.load(sys.stdin)['data']; print(d[0]['n'] if d else 0)" 2>/dev/null || echo ERR; }
i=0; while [ $i -lt 80 ]; do [ "$(val 'select count(*) as n from wallets_rows')" != ERR ] && [ "$(val 'select count(*) as n from wallets_rows')" -gt 1000 ] 2>/dev/null && break; sleep 4; i=$((i+1)); done
N0=$(val 'select count(*) as n from wallets_rows'); say "baseline rows in wallets_rows: $N0 (the demo shows 11,291)"
fail() { say "FAIL: $*"; exit 1; }
waitfor() { # waitfor <sql returning n> <expected n> <label>: up to ~4 minutes of refreshes
  k=0; while [ $k -lt 48 ]; do [ "$(val "$1")" = "$2" ] && return 0; sleep 5; k=$((k+1)); done; fail "$3 (wanted $2, got $(val "$1"))"; }
# ---- case A
EV=$(pgx "select e.id from transaction_events e where e.type='reverse' and e.tenant_id='$T' and not exists (select 1 from ledger_journals j where j.source_event_id=e.id) order by e.id limit 1" "$SCRATCH")
WID=$(pgx "select wallet_id from transaction_events where id='$EV'" "$SCRATCH")
SUSP="select count(*) as n from wallets_rows where op_id = '$EV' and category = 'suspicious'"; ALLR="select count(*) as n from wallets_rows where op_id = '$EV'"
say "== case A: reverse event $EV has no ledger journal -> rows: all=$(val "$ALLR") suspicious=$(val "$SUSP")"
[ "$(val "$SUSP")" = 1 ] || fail "the reverse event should start with one suspicious row"
ACC=$(pgx "select string_agg(id::text, ',') from (select id from ledger_accounts where wallet_id='$WID' and family in ('asset','clearing') order by family limit 2) x" "$SCRATCH"); A1=${ACC%%,*}; A2=${ACC##*,}
pgx "insert into ledger_journals (id, tenant_id, brand_id, player_id, wallet_id, currency, basis, journal_type, idempotency_key, source_event_id, inserted_at) select 'dddddddd-0000-4000-8000-000000000001', tenant_id, brand_id, player_id, id, currency, 'cash', 'gameplay_credit_win', 'scratch-journal-for-reverse', '$EV', now() at time zone 'utc' from wallets where id = '$WID'" "$SCRATCH" >/dev/null || fail "cannot insert the journal into the copy"
pgx "insert into ledger_postings (id, journal_id, account_id, tenant_id, brand_id, player_id, wallet_id, currency, basis, side, amount, sequence, inserted_at) select 'dddddddd-0000-4000-8000-0000000000a1'::uuid, 'dddddddd-0000-4000-8000-000000000001'::uuid, '$A1'::uuid, tenant_id, brand_id, player_id, id, currency, 'cash', 'debit', 1, 1, now() at time zone 'utc' from wallets where id='$WID' union all select 'dddddddd-0000-4000-8000-0000000000a2'::uuid, 'dddddddd-0000-4000-8000-000000000001'::uuid, '$A2'::uuid, tenant_id, brand_id, player_id, id, currency, 'cash', 'credit', 1, 2, now() at time zone 'utc' from wallets where id='$WID'" "$SCRATCH" >/dev/null || fail "cannot insert the postings into the copy"
say "journal added to the COPY; waiting for the refresh"
waitfor "$SUSP" 0 "the suspicious row of the reverse event stayed after its journal was added"
say "ok   case A: the suspicious row LEFT the snapshot and is gone from wallets_rows (rows of the event now: $(val "$ALLR"))"
GONE=$(val "select count(*) as n from wallets_state where op_id = '$EV' and category = 'suspicious' and gone"); [ "$GONE" = 1 ] || fail "the left key should be a tombstone in wallets_state"; say "ok   case A: it is kept as a tombstone (gone = true) in wallets_state, hidden by the view"
# ---- case B
FEV=eeeeeeee-0000-4000-8000-000000000001
pgx "insert into transaction_events (id, user_id, type, amount, balance_before, balance_after, idempotency_key, reference, status, inserted_at, tenant_id, currency, wallet_id, brand_id, player_id) select '$FEV', w.user_id, 'credit', 0, w.real_balance, w.real_balance, 'scratch-fixture-event', 'deposit', 'completed', now() at time zone 'utc', w.tenant_id, w.currency, w.id, w.brand_id, w.player_id from wallets w where w.id = '$WID'" "$SCRATCH" >/dev/null || fail "cannot insert the fixture event"
waitfor "select count(*) as n from wallets_rows where op_id = '$FEV'" 1 "the fixture event did not appear"
say "== case B: fixture deposit event appeared on the dashboard; deleting it by hand in the COPY"
pgx "delete from transaction_events where id = '$FEV'" "$SCRATCH" >/dev/null || fail "cannot delete the fixture event"
waitfor "select count(*) as n from wallets_rows where op_id = '$FEV'" 0 "the DELETED source row stayed on the dashboard"
say "ok   case B: the row deleted at the source is gone from wallets_rows after the refresh"
N1=$(val 'select count(*) as n from wallets_rows'); say "rows in wallets_rows at the end: $N1 (baseline $N0, minus the suspicious row of case A)"
say "wallets scratch proof OK"
