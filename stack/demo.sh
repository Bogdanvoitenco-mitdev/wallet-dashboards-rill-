#!/bin/sh
# Demo wallet stand (S5): the wallet's own compose + stack/compose.demo.yml, project wallet-e2e-demo, next to the lab.
# Usage: stack/demo.sh up | seed | status | down [--wipe] | rill-role
# `up` generates throwaway keys (stack/keys-demo/, git-ignored) if missing, starts the stack, publishes the gameplay policy of
#   $DEMO_TENANT:$DEMO_BRAND and (re)creates the read-only role rill_reader on the demo database (stack/rill_role.sql).
# `down` keeps the data volume; only `down --wipe` deletes it (this project's volume only). Never touches the lab project.
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
: "${WALLET_DIR:?WALLET_DIR is not set: export WALLET_DIR=<path of your wallet checkout>}"
DEMO_PROJECT=wallet-e2e-demo
DEMO_KEYS_DIR=$ROOT/stack/keys-demo
# D-W48 says `demo-tenant`, but the wallet needs a UUID tenant (ref_players.tenant_id is binary_id: the string gives HTTP 400 on player lookups), so the demo tenant is this fixed UUID
DEMO_TENANT=${DEMO_TENANT:-de0de0de-0000-4000-8000-000000000001}
DEMO_BRAND=demo-brand
DEMO_URL=http://127.0.0.1:4002
export DEMO_KEYS_DIR DEMO_TENANT

[ -f "$WALLET_DIR/docker-compose.yml" ] || { echo "demo: no docker-compose.yml in WALLET_DIR=$WALLET_DIR" >&2; exit 2; }

compose() {
  docker compose -p "$DEMO_PROJECT" --project-directory "$WALLET_DIR" \
    --env-file "$WALLET_DIR/.env.example" \
    -f "$WALLET_DIR/docker-compose.yml" -f "$ROOT/stack/compose.demo.yml" "$@"
}

# env that points the harness (keys, token claims) and publish_policy.py at the demo stand
demo_env() {
  E2E_BASE_URL=$DEMO_URL E2E_TENANT_ID=$DEMO_TENANT E2E_BRAND_ID=$DEMO_BRAND \
  E2E_RABBITMQ_API=http://127.0.0.1:15674 LAB_PROJECT=$DEMO_PROJECT LAB_KEYS_DIR=$DEMO_KEYS_DIR "$@"
}

# read-only role for Rill; password in the git-ignored $DEMO_KEYS_DIR/rill_reader.pw, travels on stdin only
rill_role() {
  f=$DEMO_KEYS_DIR/rill_reader.pw
  [ -f "$f" ] || { mkdir -p "$DEMO_KEYS_DIR"; (umask 077; openssl rand -hex 16 > "$f"); }
  pw=$(cat "$f")
  case $pw in *[!A-Za-z0-9_-]*|"") echo "demo: the rill_reader password may only contain letters, digits, _ and -" >&2; exit 2 ;; esac
  { printf '%s\n' "\\set pw '$pw'"; cat "$ROOT/stack/rill_role.sql"; } |
    compose exec -T postgres psql -U postgres -d casino_wallet_prod -v ON_ERROR_STOP=1 -q >/dev/null
  # rill/.env is shared with the lab (stack/lab.sh up rewrites it with the lab line only: run `stack/demo.sh rill-role` after it)
  lab_pw=
  [ -f "$ROOT/stack/keys/rill_reader.pw" ] && lab_pw=$(cat "$ROOT/stack/keys/rill_reader.pw")
  mkdir -p "$ROOT/rill"
  (umask 077
   { [ -z "$lab_pw" ] || printf 'connector.postgres.password=%s\n' "$lab_pw"
     printf 'connector.postgres_demo.password=%s\n' "$pw"; } > "$ROOT/rill/.env")
  echo "demo: role rill_reader is ready on the demo database (read-only)"
}

case "${1:-}" in
  up)
    [ -f "$DEMO_KEYS_DIR/trust.env" ] || (cd "$ROOT" && LAB_KEYS_DIR=$DEMO_KEYS_DIR uv run python -m harness.keys generate)
    compose up -d --build --wait
    (cd "$ROOT" && demo_env uv run python stack/publish_policy.py)
    rill_role
    ;;
  seed)
    # tools/demo_seed.py (S5/T2): demo data only through the wallet API; it refuses any other target. The read-only demo database URL
    # (role rill_reader) is for its verification queries and is passed in the environment of the seeder only.
    shift
    [ -f "$DEMO_KEYS_DIR/rill_reader.pw" ] || { echo "demo: seed needs the read-only role: run stack/demo.sh up first" >&2; exit 2; }
    DB_URL="postgresql://rill_reader:$(cat "$DEMO_KEYS_DIR/rill_reader.pw")@127.0.0.1:5434/casino_wallet_prod"
    (export E2E_DATABASE_URL=$DB_URL; cd "$ROOT" && demo_env uv run python tools/demo_seed.py "$@")
    ;;
  rill-role) rill_role ;;
  down)
    case "${2:-}" in
      "") compose down ;;
      --wipe) compose down -v ;;
      *) echo "usage: $0 down [--wipe]" >&2; exit 2 ;;
    esac
    ;;
  status)
    compose ps --format 'table {{.Name}}\t{{.Status}}\t{{.Ports}}'
    if compose ps --format '{{.Ports}}' | tr ',' '\n' | grep -E '[0-9]->' | grep -v '127\.0\.0\.1:' | grep -q .; then
      echo "demo: PORT NOT BOUND TO 127.0.0.1" >&2; exit 1
    fi
    echo "demo: all published ports are bound to 127.0.0.1"
    code=$(curl -s -o /dev/null -w '%{http_code}' "$DEMO_URL/health" || true)
    [ "$code" = 200 ] || { echo "demo: $DEMO_URL/health answered HTTP $code" >&2; exit 1; }
    echo "demo: $DEMO_URL/health HTTP 200"
    ;;
  *) echo "usage: $0 up | seed | status | down [--wipe] | rill-role" >&2; exit 2 ;;
esac
