#!/bin/sh
# S6/T5/A02: proof, with the DEPLOYED strategy and the REAL model SQL, that a merge refresh handles (1) a CHANGED row and (2) a row that would LEAVE the result.
# Everything happens on a SCRATCH COPY of the demo database (new database wallet_e2e_locked_scratch_<pid>_<random> in the demo Postgres container, dropped and verified gone at the end; the demo database is only read)
# and in a throwaway Rill project in a scratch folder run by the host rill binary on ports 19009/19010 (a bare `rill start` also listens on other interfaces, so it only holds this copy for a few minutes).
# Process safety: if port 19009 or 19010 is already in use the script stops BEFORE starting anything and kills nothing; at the end it stops ONLY the rill process it started itself (its recorded PID, started with exec so the PID is rill).
# Models in the scratch project: m_new = rill/models/locked_data.yaml as deployed (every wallet always produces a row), m_old = the same file from git HEAD (wallets only with a lock or a locked balance).
# Steps: inject into the COPY a wallet with locked_balance 1 and no lock (red "Locked balance differs from active locks"); refresh; correct it to 0 (and read again after the refresh).
# Expected: m_new: row red then OK (changed, nothing stale); m_old: row red then STILL red (the old row of a key that left the result is kept by the merge).
set -u
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd); PG=wallet-e2e-demo-postgres-1; DB=casino_wallet_prod
SCRATCH=wallet_e2e_locked_scratch_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n'); LOG=$ROOT/docs/rill-evidence/s6-refresh/stale-rows-scratch.log
W=${SCRATCH_DIR:-/private/tmp/claude-501/s6t5-stale-$$}; PORT=19009; RPID=''; CREATED=0
pgx() { docker exec "$PG" psql -U postgres -d "${2:-postgres}" -At -c "$1"; }
say() { printf '%s\n' "$*" | tee -a "$LOG"; }
cleanup() { rc=$?; trap - EXIT TERM INT HUP
  [ -z "$RPID" ] || { kill "$RPID" 2>/dev/null; wait "$RPID" 2>/dev/null; }
  if [ "$CREATED" = 1 ]; then pgx "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" >/dev/null 2>&1; if [ "$(pgx "select count(*) from pg_database where datname='$SCRATCH'")" = 0 ]; then say "scratch database $SCRATCH removed (verified gone)"; else say "LEFTOVER SCRATCH DATABASE $SCRATCH"; rc=1; fi; fi
  rm -rf "$W"; exit $rc; }
trap cleanup EXIT; trap 'exit 143' TERM; trap 'exit 130' INT; trap 'exit 129' HUP
for P in $PORT 19010; do if lsof -ti tcp:$P -sTCP:LISTEN >/dev/null 2>&1; then echo "port $P is already in use: stopping without starting or killing anything"; exit 1; fi; done
: > "$LOG"; say "stale rows scratch proof $(date -u +%Y%m%dT%H%M%SZ), scratch database $SCRATCH"
pgx "CREATE DATABASE $SCRATCH" >/dev/null 2>&1 || { say "cannot create the scratch database"; exit 1; }; CREATED=1; say "scratch database created"
docker exec "$PG" sh -c "pg_dump -U postgres -d $DB | psql -U postgres -d $SCRATCH -q" >/dev/null 2>&1
mkdir -p "$W/rill/models" "$W/rill/connectors"; printf 'compiler: rillv1\ndisplay_name: scratch\nolap_connector: duckdb\n' > "$W/rill/rill.yaml"; cp "$ROOT/rill/.env" "$W/rill/.env"
printf 'type: connector\ndriver: postgres\nhost: 127.0.0.1\nport: 5434\ndbname: %s\nuser: rill_reader\npassword: "{{ .env.connector.postgres_demo.password }}"\nsslmode: disable\n' "$SCRATCH" > "$W/rill/connectors/postgres_demo.yaml"
python3 - "$ROOT" "$W" <<'PY'
import re, subprocess, sys
root, w = sys.argv[1:3]
new = open(f"{root}/rill/models/locked_data.yaml").read()
old = subprocess.check_output(["git", "-C", root, "show", "HEAD:rill/models/locked_data.yaml"], text=True)
sec = open(f"{root}/rill/models/security_data.yaml").read()
for name, t in (("m_new", new), ("m_old", old), ("m_sec", sec)):
    t = re.sub(r'  cron: "[^"]*"[^\n]*', "  every: 1m", t)
    open(f"{w}/rill/models/{name}.yaml", "w").write(t)
PY
grep -c "every: 1m" "$W/rill/models/m_new.yaml" "$W/rill/models/m_old.yaml" | tee -a "$LOG" >/dev/null
sh -c 'cd "$1" && exec "$2" start . --no-open --port "$3" --port-grpc 19010' sh "$W/rill" "$ROOT/.tools/rill" "$PORT" > "$W/rill.log" 2>&1 &
RPID=$!
# the control model m_old (the previous, drop-and-create kind of table) can be missing for a moment while it is rebuilt: retry a few times so the proof does not read that gap as an answer
q() { n=0; while [ $n -lt 6 ]; do R=$(curl -s -m 20 -X POST 127.0.0.1:$PORT/v1/instances/default/query/resolver -H 'content-type: application/json' -d "{\"resolver\":\"sql\",\"resolverProperties\":{\"sql\":\"$1\",\"connector\":\"duckdb\"}}"); case $R in *'"data"'*) break;; esac; n=$((n+1)); sleep 3; done; printf '%s' "$R"; }
i=0; while [ $i -lt 60 ]; do [ "$(q 'select count(*) as n from m_new' | grep -c '"n"')" = 1 ] && [ "$(q 'select count(*) as n from m_old' | grep -c '"n"')" = 1 ] && break; sleep 3; i=$((i+1)); done
say "== baseline (the copy as the demo): wallet rows in m_new / m_old, red rows"
for m in m_new m_old; do say "$m: $(q "select count(*) filter (where row_kind = 'wallet') as wallets, count(*) filter (where level_rank = 1) as red from $m" | python3 -c "import json,sys; d=json.load(sys.stdin)['data'][0]; print(d)")"; done
WID=$(pgx "select id from wallets where tenant_id='de0de0de-0000-4000-8000-000000000001' and currency='USDT' and real_balance >= 1000000000000000000 and locked_balance = 0 and not exists (select 1 from balance_locks l where l.wallet_id = wallets.id) order by id limit 1" "$SCRATCH")
say "== injecting into the COPY: wallet $WID gets locked_balance 1 and no lock (a wrong locked balance)"
pgx "update wallets set locked_balance = 1000000000000000000 where id = '$WID'" "$SCRATCH" >/dev/null
row() { q "select level_name, level_reason from $1 where row_kind = 'wallet' and op_id = '$WID'" | python3 -c "import json,sys; d=json.load(sys.stdin)['data']; print(d[0] if d else 'NO ROW')"; }
i=0; while [ $i -lt 40 ]; do A=$(row m_new); case $A in *Mismatch*) break;; esac; sleep 5; i=$((i+1)); done
say "after the refresh: m_new -> $(row m_new)"; say "                     m_old -> $(row m_old)"
say "== correcting the COPY: locked_balance back to 0"
pgx "update wallets set locked_balance = 0 where id = '$WID'" "$SCRATCH" >/dev/null
i=0; while [ $i -lt 40 ]; do B=$(row m_new); case $B in *"'OK'"*) break;; esac; sleep 5; i=$((i+1)); done
sleep 70
say "after the next refresh: m_new -> $(row m_new)"; say "                          m_old -> $(row m_old)"
for m in m_new m_old; do say "$m wallet rows now: $(q "select count(*) as n from $m where row_kind = 'wallet'" | python3 -c "import json,sys; print(json.load(sys.stdin)['data'][0]['n'])")"; done
OKN=$(row m_new); OLD=$(row m_old)
case $OKN in *"'OK'"*) say "ok   deployed model: the corrected wallet changed from Mismatch to OK (nothing stale)";; *) say "FAIL deployed model kept a stale row: $OKN"; exit 1;; esac
case $OLD in *Mismatch*) say "ok   control (old filter): the corrected wallet's red row is STILL there: this is the stale row the fix removes";; *) say "NOTE control (old filter) did not keep the stale row: $OLD";; esac
say "== disappearing source rows: rows deleted BY HAND in the COPY (the wallet itself never deletes them): one lock (not referenced by a dispatch fence) and one security event"
LID=$(pgx "select id from balance_locks l where not exists (select 1 from wallet_withdrawal_dispatch_fences f where f.lock_id = l.id) order by id limit 1" "$SCRATCH"); EID=$(pgx "select id from security_events order by id limit 1" "$SCRATCH")
say "delete lock: $(pgx "delete from balance_locks where id = '$LID' returning 'deleted'" "$SCRATCH" 2>&1 | head -1)   delete security event: $(pgx "delete from security_events where id = '$EID' returning 'deleted'" "$SCRATCH" 2>&1 | head -1)"
cnt() { q "select count(*) as n from $1 where op_id = '$2'" | python3 -c "import json,sys; print(json.load(sys.stdin)['data'][0]['n'])"; }
sleep 75
say "after one refresh: lock row in m_new = $(cnt m_new "$LID") (0 = gone), in m_old = $(cnt m_old "$LID"); security event row in m_sec = $(cnt m_sec "$EID") (0 = gone)"
say "scratch proof done"
