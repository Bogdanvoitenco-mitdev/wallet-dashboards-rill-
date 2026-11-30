#!/bin/sh
# S6/T3 negative proof: the Security model turns RED for an injected event type the wallet does not define, classifies an injected IP refusal as Refused, and never shows an injected secret,
# in a SCRATCH COPY of the demo database. The demo database and the lab are only READ (SELECT, pg_dump); the copy is a NEW database in the demo Postgres container named
# wallet_e2e_security_scratch_<pid>_<random>, created and dropped by this run only (EXIT trap, also after TERM/INT/HUP, then verified gone). Exit 0 only when all expectations hold and the copy is gone.
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd)
PG=wallet-e2e-demo-postgres-1
DB=casino_wallet_prod
SCRATCH=wallet_e2e_security_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')
LOG=$ROOT/docs/rill-evidence/security/negative-proof.log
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
say "security negative proof $(date -u +%Y%m%dT%H%M%SZ) (scratch database $SCRATCH in $PG)"
[ "$(docker inspect -f '{{.State.Running}}' "$PG" 2>/dev/null)" = true ] || fail "$PG is not running"
python3 - "$ROOT/rill/models/security_data.yaml" > "$TMP/model.sql" <<'PY' || fail "cannot extract the model SQL"
import sys, textwrap
t = open(sys.argv[1]).read()
print(textwrap.dedent(t.split("sql: |\n", 1)[1].split("\nrefresh:", 1)[0]))
PY
SUMMARY="select event_type || ' | ' || level_name || ' | ' || level_reason || ' | ' || count(*) from ($(cat "$TMP/model.sql")) m group by event_type, level_name, level_reason order by 1"
evalsum() { # evalsum <database>: the model's own SELECT, aggregated, read-only session
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$1" -At -v ON_ERROR_STOP=1 -c "$SUMMARY"
}
say "== demo database, model result (read-only):"; evalsum "$DB" > "$TMP/demo.txt" || fail "model failed on the demo database"; tee -a "$LOG" < "$TMP/demo.txt"
say "== creating the scratch copy $SCRATCH"
pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1 || fail "cannot create the scratch database"; CREATED=1; say "scratch database $SCRATCH created"
docker exec "$PG" sh -c "pg_dump -U postgres -d $DB | psql -U postgres -d $SCRATCH -q -v ON_ERROR_STOP=0" >/dev/null 2>"$TMP/copy.err"
[ "$(pgx "select count(*) from security_events" "$SCRATCH")" = "$(pgx "select count(*) from security_events" "$DB")" ] || fail "the copy does not hold the same events"
say "copy holds the same event count as the demo database"
say "== scratch copy BEFORE injection:"; evalsum "$SCRATCH" > "$TMP/before.txt" || fail "model failed on the copy"; tee -a "$LOG" < "$TMP/before.txt"
cmp -s "$TMP/demo.txt" "$TMP/before.txt" || fail "the copy differs from the demo database before injection"
say "== injecting into the COPY only: (1) an event of the type wallet_drained_xyz, which the wallet does not define (the table CHECK is dropped in the COPY so the row can exist), (2) an ip_rejected refusal with the reason ip_not_whitelisted, (3) a refusal whose details carry secret-looking keys and a path with a query string and a secret, and a provider id header holding a secret-looking value, and a source IP holding token-looking text"
docker exec -i "$PG" psql -U postgres -d "$SCRATCH" -v ON_ERROR_STOP=1 -q <<'SQL' >>"$LOG" 2>&1 || fail "injection failed"
alter table security_events drop constraint security_events_event_type_check;
insert into security_events (id, tenant_id, provider_id, event_type, source_ip, details, inserted_at) values
 ('cccccccc-0000-4000-8000-000000000001', 'de0de0de-0000-4000-8000-000000000001', 'demo-provider', 'wallet_drained_xyz', '10.9.9.9', '{}', now() at time zone 'utc'),
 ('cccccccc-0000-4000-8000-000000000002', 'de0de0de-0000-4000-8000-000000000001', 'demo-provider', 'ip_rejected', '10.9.9.8', '{"reason": "ip_not_whitelisted", "method": "POST", "path": "/api/wallet/bet"}', now() at time zone 'utc'),
 ('cccccccc-0000-4000-8000-000000000003', 'de0de0de-0000-4000-8000-000000000001', 'hdr CANARY_SECRET_PROVIDER_9f3a', 'signature_rejected', 'tok_CANARY_SECRET_IP_9f3a',
   '{"reason": "invalid_signature", "method": "TRACE CANARY_SECRET_METHOD_9f3a", "path": "/api/wallet/bet?token=CANARY_SECRET_PATH_9f3a", "signature": "CANARY_SECRET_SIG_9f3a", "public_key_pem": "CANARY_SECRET_KEY_9f3a", "body": {"x": "CANARY_SECRET_BODY_9f3a"}}', now() at time zone 'utc'),
 ('cccccccc-0000-4000-8000-000000000004', 'de0de0de-0000-4000-8000-000000000001', 'demo-provider', 'key_deactivated', '10.9.9.6', '{"reason": "CANARY_SECRET_REASON_9f3a free text"}', now() at time zone 'utc'),
 -- two DIFFERENT unregistered providers behind ONE source IP (the wallet's unknown_provider refusal): they must stay two provider rows, with their own counts and first/last seen
 ('cccccccc-0000-4000-8000-000000000005', 'de0de0de-0000-4000-8000-000000000001', 'unknown_one_CANARY_SECRET_UP1_9f3a', 'provider_rejected', '10.9.9.5', '{"reason": "unknown_provider", "method": "POST", "path": "/api/wallet/bet"}', (now() at time zone 'utc') - interval '3 hours'),
 ('cccccccc-0000-4000-8000-000000000006', 'de0de0de-0000-4000-8000-000000000001', 'unknown_one_CANARY_SECRET_UP1_9f3a', 'provider_rejected', '10.9.9.5', '{"reason": "unknown_provider", "method": "POST", "path": "/api/wallet/bet"}', (now() at time zone 'utc') - interval '2 hours'),
 ('cccccccc-0000-4000-8000-000000000007', 'de0de0de-0000-4000-8000-000000000001', 'unknown_two_CANARY_SECRET_UP2_9f3a', 'provider_rejected', '10.9.9.5', '{"reason": "unknown_provider", "method": "POST", "path": "/api/wallet/bet"}', (now() at time zone 'utc') - interval '1 hour');
SQL
say "== scratch copy AFTER injection (same model SELECT):"; evalsum "$SCRATCH" > "$TMP/after.txt" || fail "model failed on the injected copy"; tee -a "$LOG" < "$TMP/after.txt"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select what_happened from ($(cat "$TMP/model.sql")) m where op_id like 'cccccccc%' order by op_id" | tee -a "$LOG" > "$TMP/sentences.txt"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -v ON_ERROR_STOP=1 -c "select m::text from ($(cat "$TMP/model.sql")) m" > "$TMP/everything.txt"
chk() { if grep -qxF "$1" "$2"; then say "ok   $3"; else say "FAIL $3 (expected line: $1)"; BAD=1; fi; }
BAD=0
chk 'wallet_drained_xyz | Mismatch | Unknown security event type | 1' "$TMP/after.txt" "the undefined event type turns RED: Unknown security event type (1)"
chk 'ip_rejected | Refused | Request refused: caller IP not allowed | 1' "$TMP/after.txt" "the IP refusal is Refused (1)"
chk 'signature_rejected | Refused | Request refused: bad or missing signature | 282' "$TMP/after.txt" "the 281 original signature refusals and the injected one stay Refused (282)"
chk 'key_deactivated | OK | Key deactivated | 3' "$TMP/after.txt" "key lifecycle events stay OK (key_deactivated 3)"
grep -qF 'The wallet recorded a security event of type "wallet_drained_xyz", which the wallet does not define (provider demo-provider, from 10.9.9.9).' "$TMP/sentences.txt" && say "ok   unknown-type sentence names the type" || { say "FAIL unknown-type sentence"; BAD=1; }
grep -qF 'The wallet refused a POST request to /api/wallet/bet from 10.9.9.8 (provider demo-provider): IP not allowed.' "$TMP/sentences.txt" && say "ok   IP-refusal sentence names method, path, IP, provider and the mapped reason" || { say "FAIL IP sentence"; BAD=1; }
grep -qE 'The wallet refused a request to \(hidden\) from \(invalid IP #[0-9a-f]{6}\) \(provider \(unregistered provider #[0-9a-f]{6}\)\): invalid signature\.' "$TMP/sentences.txt" && say "ok   a path with a query string is shown as (hidden), an unlisted method is dropped, an unregistered provider id and a non-IP source are replaced by fixed words" || { say "FAIL hidden path / sanitized provider sentence"; BAD=1; }
# the two unregistered providers behind one IP stay two provider rows (model output grouped as the dashboard's table 2 does: by provider label and source IP)
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$PG" psql -U postgres -d "$SCRATCH" -At -F ' | ' -v ON_ERROR_STOP=1 -c "select provider_id, source_ip, count(*), min(pair_first_seen), max(pair_last_seen), min(prov_events), min(ip_events), min(prov_first_seen) || ' / ' || min(prov_last_seen), min(ip_first_seen) || ' / ' || min(ip_last_seen) from ($(cat "$TMP/model.sql")) m where source_ip = '10.9.9.5' group by provider_id, source_ip order by 3 desc" | tee -a "$LOG" > "$TMP/twoprov.txt"
H1=$(printf '%s' 'unknown_one_CANARY_SECRET_UP1_9f3a' | md5sum 2>/dev/null | cut -c1-6); [ -n "$H1" ] || H1=$(printf '%s' 'unknown_one_CANARY_SECRET_UP1_9f3a' | md5 | cut -c1-6)
H2=$(printf '%s' 'unknown_two_CANARY_SECRET_UP2_9f3a' | md5sum 2>/dev/null | cut -c1-6); [ -n "$H2" ] || H2=$(printf '%s' 'unknown_two_CANARY_SECRET_UP2_9f3a' | md5 | cut -c1-6)
[ "$(wc -l < "$TMP/twoprov.txt" | tr -d ' ')" = 2 ] && grep -qE "^\(unregistered provider #$H1\) \| 10.9.9.5 \| 2 \| .* \| .* \| 2 \| 3 \| " "$TMP/twoprov.txt" && grep -qE "^\(unregistered provider #$H2\) \| 10.9.9.5 \| 1 \| .* \| .* \| 1 \| 3 \| " "$TMP/twoprov.txt" && say "ok   two unregistered providers behind one IP stay TWO rows: #$H1 with 2 events and #$H2 with 1 (stable labels = first 6 hex of md5 of the raw id), provider totals 2 and 1, IP total 3" || { say "FAIL two unregistered providers were merged or mislabelled"; BAD=1; }
grep -q "| 2 | 2 | 3 |\|2 | 3 |" "$TMP/twoprov.txt" && true
# the injected secret-looking header values and the KEYS and VALUES of details never appear anywhere in the model output
for canary in CANARY_SECRET_PROVIDER_9f3a CANARY_SECRET_UP1_9f3a CANARY_SECRET_UP2_9f3a CANARY_SECRET_IP_9f3a CANARY_SECRET_METHOD_9f3a CANARY_SECRET_PATH_9f3a CANARY_SECRET_SIG_9f3a CANARY_SECRET_KEY_9f3a CANARY_SECRET_BODY_9f3a CANARY_SECRET_REASON_9f3a; do
  if grep -q "$canary" "$TMP/everything.txt"; then say "FAIL the canary $canary appears in the model output"; BAD=1; else say "ok   the canary $canary (injected) does not appear anywhere in the model output"; fi
done
say "== the demo database is unchanged by this proof:"; evalsum "$DB" > "$TMP/demo2.txt"; cmp -s "$TMP/demo.txt" "$TMP/demo2.txt" && say "ok   demo model result identical before and after" || { say "FAIL demo database result changed (other writers may have written; re-run)"; BAD=1; }
[ "$BAD" = 0 ] || exit 1
say "negative proof OK"
