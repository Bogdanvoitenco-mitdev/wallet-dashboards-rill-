#!/bin/sh
# S6/T8: negative / branch proof of the Reconciliation dashboard on a SCRATCH COPY of the demo database (new database wallet_e2e_recon_scratch_<pid>_<random> in the demo Postgres container, dropped and verified gone at the end;
# the demo database is only read) and a throwaway Rill project in a scratch folder run by the host rill binary on ports 19009/19010 (own PID only; if either port is in use the script stops BEFORE starting anything and kills nothing).
# The demo data has no resolved discrepancy, no discrepancy on a demo wallet, no stale operator and no operator without a run, so the COPY is changed to show every branch:
#   1. the demo operator's runs are moved 3 days into the past -> its health is 🔴 "No reconciliation run in the last 24 hours" (the other operator stays ⚪ and gets a newer run that is still `running`, so "last run status" differs from "last completed run");
#   2. an open discrepancy is added for a wallet that the Ledger and Wallets dashboards mark 🔴 -> "Seen by us and by the wallet check";
#   3. an open discrepancy is added for a wallet that nobody else flags -> "Seen by the wallet check only";
#   4. a RESOLVED discrepancy (with a free-text resolution note and a root cause with odd characters) -> note never shown, root cause "(hidden)", resolved totals;
#   5. an existing discrepancy changes from open to accepted -> the row changes (merge update);
#   6. a discrepancy of an operator that has no wallet and no run -> operator row "never", 🔴.
# Then compare_reconciliation.py (independent SQL on the COPY against the scratch Rill) must report 0 different, and the note text must appear nowhere in the scratch Rill.
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd); PG=wallet-e2e-demo-postgres-1; DB=casino_wallet_prod; HERE=$ROOT/docs/rill-evidence/reconciliation
SCRATCH=wallet_e2e_recon_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n'); LOG=$HERE/recon-scratch.log
W=${SCRATCH_DIR:-/private/tmp/claude-501/s6t8-scratch-$$}; PORT=19009; RPID=''; CREATED=0
pgx() { docker exec "$PG" psql -U postgres -d "${2:-postgres}" -At -c "$1"; }
say() { printf '%s\n' "$*" | tee -a "$LOG"; }
cleanup() { rc=$?; trap - EXIT TERM INT HUP
  [ -z "$RPID" ] || { kill "$RPID" 2>/dev/null; wait "$RPID" 2>/dev/null; }
  if [ "$CREATED" = 1 ]; then pgx "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1; if [ "$(pgx "select count(*) from pg_database where datname='$SCRATCH'")" = 0 ]; then say "scratch database $SCRATCH removed"; else say "WARNING: scratch database $SCRATCH still exists"; rc=1; fi; fi
  rm -rf "$W"; exit $rc; }
trap cleanup EXIT; trap 'exit 143' TERM; trap 'exit 130' INT; trap 'exit 129' HUP
for P in $PORT 19010; do if lsof -ti tcp:$P -sTCP:LISTEN >/dev/null 2>&1; then echo "port $P is already in use: stopping without starting or killing anything"; exit 1; fi; done
: > "$LOG"; say "reconciliation scratch proof $(date -u +%Y%m%dT%H%M%SZ), scratch database $SCRATCH"
pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1 || { say "cannot create the scratch database"; exit 1; }; CREATED=1; say "scratch database created"
docker exec "$PG" sh -c "pg_dump -U postgres -d $DB | psql -U postgres -d $SCRATCH -q" >/dev/null 2>&1
mkdir -p "$W/rill/models" "$W/rill/metrics" "$W/rill/connectors"; printf 'compiler: rillv1\ndisplay_name: scratch\nolap_connector: duckdb\n' > "$W/rill/rill.yaml"; cp "$ROOT/rill/.env" "$W/rill/.env"
printf 'type: connector\ndriver: postgres\nhost: 127.0.0.1\nport: 5434\ndbname: %s\nuser: rill_reader\npassword: "{{ .env.connector.postgres_demo.password }}"\nsslmode: disable\n' "$SCRATCH" > "$W/rill/connectors/postgres_demo.yaml"
for m in ledger_data wallets_operations wallets_state wallets_rows recon_data recon_check_data; do cp "$ROOT/rill/models/$m.yaml" "$W/rill/models/$m.yaml"; done
for m in wallets_metrics recon_runs_metrics recon_state_metrics recon_check_metrics; do cp "$ROOT/rill/metrics/$m.yaml" "$W/rill/metrics/$m.yaml"; done
# the scratch refreshes faster than the deployed 2- and 6-minute schedules
sed -i.bak 's/^  every: 2m.*/  every: 1m/' "$W/rill/models/wallets_operations.yaml"
for m in ledger_data recon_data; do sed -i.bak 's/^  cron: .*/  cron: "*\/2 * * * *"/' "$W/rill/models/$m.yaml"; done; rm -f "$W"/rill/models/*.bak
sh -c 'cd "$1" && exec "$2" start . --no-open --port "$3" --port-grpc 19010' sh "$W/rill" "$ROOT/.tools/rill" "$PORT" > "$W/rill.log" 2>&1 &
RPID=$!
q() { curl -s -m 60 -X POST 127.0.0.1:$PORT/v1/instances/default/query/resolver -H 'content-type: application/json' -d "{\"resolver\":\"sql\",\"resolverProperties\":{\"sql\":\"$1\",\"connector\":\"duckdb\"},\"limit\":10}"; }
val() { q "$1" | python3 -c "import json,sys; d=json.load(sys.stdin)['data']; print(d[0]['n'] if d else 0)" 2>/dev/null || echo ERR; }
fail() { say "FAIL: $*"; exit 1; }
waitfor() { k=0; while [ $k -lt 90 ]; do [ "$(val "$1")" = "$2" ] && return 0; sleep 5; k=$((k+1)); done; fail "$3 (wanted $2, got $(val "$1"))"; }
waitfor "select count(*) as n from recon_check_data" 400 "the pipeline did not build (recon_check_data should have 400 wallets)"
say "baseline: recon_check_data 400 wallets, discrepancies $(val "select count(*) as n from recon_data where row_kind = 'discrepancy'")"
# ---- changes in the COPY
RED=$(q "select wallet_id as n from ledger_data where row_kind = 'wallet' and level_rank = 1 order by wallet_id limit 1" | python3 -c "import json,sys; print(json.load(sys.stdin)['data'][0]['n'])")
CLEAN=$(q "select wallet_id as n from recon_check_data where verdict like '%Not flagged%' order by wallet_id limit 1" | python3 -c "import json,sys; print(json.load(sys.stdin)['data'][0]['n'])")
CLEAN2=$(q "select wallet_id as n from recon_check_data where verdict like '%Not flagged%' order by wallet_id desc limit 1" | python3 -c "import json,sys; print(json.load(sys.stdin)['data'][0]['n'])")
say "chosen wallets: red=$RED clean=$CLEAN clean2=$CLEAN2"
RUN=$(pgx "select id from reconciliation_runs where tenant_id='de0de0de-0000-4000-8000-000000000001' limit 1" "$SCRATCH")
pgx "update reconciliation_runs set started_at = started_at - interval '3 days', completed_at = completed_at - interval '3 days', inserted_at = inserted_at - interval '3 days' where tenant_id = 'de0de0de-0000-4000-8000-000000000001'" "$SCRATCH" >/dev/null
pgx "insert into reconciliation_runs (id, tenant_id, status, started_at, completed_at, wallets_checked, wallets_divergent, triggered_by, metadata, inserted_at, dimension, wallets_skipped) values ('cccccccc-0000-4000-8000-000000000001', '115ae229-4868-4726-8fbc-94c0b551750f', 'running', now() at time zone 'utc', null, 0, 0, 'manual', '{}', now() at time zone 'utc', 'ledger', 0)" "$SCRATCH" >/dev/null
INS="insert into reconciliation_discrepancies (id, run_id, tenant_id, user_id, currency, expected_balance, actual_balance, divergence, severity, status, resolved_by, resolved_at, resolution_type, resolution_notes, inserted_at, wallet_id, player_id, dimension, root_cause_category, metadata)"
pgx "$INS select 'dddddddd-0000-4000-8000-000000000001', '$RUN', w.tenant_id, w.user_id, w.currency, 1000000000000000000, 1500000000000000000, 500000000000000000, 'warning', 'investigating', null, null, null, null, now() at time zone 'utc' - interval '2 days 5 hours', w.id, w.player_id, 'ledger', 'software_bug', '{}' from wallets w where w.id = '$RED'" "$SCRATCH" >/dev/null
pgx "$INS select 'dddddddd-0000-4000-8000-000000000002', '$RUN', w.tenant_id, w.user_id, w.currency, 7000000000000000000, 6999999999999999999, -1, 'info', 'open', null, null, null, null, now() at time zone 'utc' - interval '1 hour', w.id, w.player_id, 'ledger', null, '{}' from wallets w where w.id = '$CLEAN'" "$SCRATCH" >/dev/null
pgx "$INS select 'dddddddd-0000-4000-8000-000000000003', '$RUN', w.tenant_id, w.user_id, w.currency, 0, 250000000000000000000, 250000000000000000000, 'critical', 'resolved', 'admin-7', now() at time zone 'utc' - interval '1 day', 'manual_adjustment', 'FREETEXTNOTE-DO-NOT-SHOW', now() at time zone 'utc' - interval '3 days', w.id, w.player_id, 'ledger', 'bad cause!', '{}' from wallets w where w.id = '$CLEAN2'" "$SCRATCH" >/dev/null
pgx "update reconciliation_discrepancies set status = 'accepted', resolved_by = 'admin-9', resolved_at = now() at time zone 'utc', resolution_type = 'accepted_risk', resolution_notes = 'FREETEXTNOTE-2' where id = '0fb0e463-f0a7-4a42-b10d-065e08f1a8b4'" "$SCRATCH" >/dev/null
pgx "$INS values ('dddddddd-0000-4000-8000-000000000004', '$RUN', 'tenant-without-runs', 'u1', 'EUR', 0, 10000000000000000, 10000000000000000, 'critical', 'open', null, null, null, null, now() at time zone 'utc' - interval '36 hours', null, null, 'ledger', 'rounding', '{}')" "$SCRATCH" >/dev/null
say "scratch data changed (6 cases); waiting for the refresh"
waitfor "select count(*) as n from recon_data where row_kind = 'discrepancy'" 12 "the new discrepancies did not arrive"
waitfor "select count(*) as n from recon_data where row_kind = 'operator'" 3 "the operator without runs did not appear"
waitfor "select count(*) as n from recon_check_data where wallet_open = 1" 2 "recon_check_data did not follow (2 demo wallets should have an open discrepancy: the red one and the clean one)"
# ---- what the dashboard now shows
mq() { curl -s -m 60 -X POST 127.0.0.1:$PORT/v1/instances/default/query/resolver -H 'content-type: application/json' -d "{\"resolver\":\"metrics_sql\",\"resolverProperties\":{\"sql\":\"$1\"},\"limit\":50}"; }
mq "select tenant_id, health, last_status, last_done_when from recon_state_metrics where row_kind IN ('operator')" | python3 -c "
import json,sys
for r in json.load(sys.stdin)['data']: print('  operator', r['tenant_id'][:12], '|', r['health'], '|', r['last_status'], '|', r['last_done_when'])" | tee -a "$LOG"
mq "select seen_by_us, us_not_wallet, seen_by_both, wallet_only from recon_check_metrics" | python3 -c "
import json,sys
r=json.load(sys.stdin)['data'][0]; print('  check the checker:', r)
assert (r['seen_by_both'], r['wallet_only']) == (1, 1), r" | tee -a "$LOG" || fail "both / wallet only counts"
HX=$(mq "select health from recon_state_metrics where row_kind IN ('operator') and tenant_id IN ('de0de0de-0000-4000-8000-000000000001')" | grep -c 'No reconciliation run in the last 24 hours'); [ "$HX" = 1 ] || fail "the demo operator should be red"
HX=$(mq "select health from recon_state_metrics where row_kind IN ('operator') and tenant_id IN ('tenant-without-runs')" | grep -c 'No reconciliation run in the last 24 hours'); [ "$HX" = 1 ] || fail "the operator without runs should be red"
HX=$(mq "select overdue_operators from recon_state_metrics" | python3 -c "import json,sys; print(json.load(sys.stdin)['data'][0]['overdue_operators'])"); [ "$HX" = 2 ] || fail "two operators should be overdue, got $HX"
say "ok   health: the operator with 3-day-old runs and the operator without runs are 🔴, the operator with a fresh completed run is ⚪ (2 overdue)"
ALL=$(mq "select what_happened, resolved_by, resolution_type, root_cause, expected_exact, actual_exact, difference_exact from recon_state_metrics where row_kind IN ('discrepancy')"); echo "$ALL" | grep -q FREETEXTNOTE && fail "a resolution note is visible"
say "ok   no resolution note text appears in any discrepancy column"
echo "$ALL" | grep -q '(hidden)' || fail "the odd root cause should be shown as (hidden)"; say "ok   the root cause with odd characters is shown as (hidden)"
say "== independent compare on the COPY"
RILL_URL=http://127.0.0.1:$PORT PG_DB=$SCRATCH COMPARE_OUT=$HERE/side-by-side-scratch.txt python3 "$HERE/compare_reconciliation.py" > "$W/cmp.txt" 2>&1; CRC=$?; tail -3 "$W/cmp.txt" | tee -a "$LOG"
[ $CRC = 0 ] || { cat "$W/cmp.txt" | grep DIFFERENT | head -20 | tee -a "$LOG"; fail "the compare script found differences on the COPY"; }
say "reconciliation scratch proof OK"
