#!/bin/sh
# Lab stack: the wallet's own compose + stack/compose.lab.yml, own project name.
# Usage: stack/lab.sh up | down [--wipe] | status | rill-role
# `up` also (re)creates the read-only role rill_reader (stack/rill_role.sql), idempotently, over existing data or a fresh database.
# `down` stops only project $LAB_PROJECT; volumes are removed only with --wipe.
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
# WALLET_DIR is required: the wallet checkout you want to check (no default path)
: "${WALLET_DIR:?WALLET_DIR is not set: export WALLET_DIR=<path of your wallet checkout>}"
LAB_PROJECT=${LAB_PROJECT:-wallet-e2e-lab-s1}
LAB_KEYS_DIR=${LAB_KEYS_DIR:-$ROOT/stack/keys}
export LAB_KEYS_DIR

[ -f "$WALLET_DIR/docker-compose.yml" ] || { echo "lab: no docker-compose.yml in WALLET_DIR=$WALLET_DIR" >&2; exit 2; }

compose() {
  docker compose -p "$LAB_PROJECT" --project-directory "$WALLET_DIR" \
    --env-file "$WALLET_DIR/.env.example" \
    -f "$WALLET_DIR/docker-compose.yml" -f "$ROOT/stack/compose.lab.yml" "$@"
}

LAB_DB_USER=${LAB_DB_USER:-postgres}
LAB_DB_NAME=${LAB_DB_NAME:-casino_wallet_prod}

# The role's password: $RILL_READER_PASSWORD, else the git-ignored $LAB_KEYS_DIR/rill_reader.pw (generated once, mode 0600).
rill_role() {
  pw=${RILL_READER_PASSWORD:-}
  if [ -z "$pw" ]; then
    f=$LAB_KEYS_DIR/rill_reader.pw
    [ -f "$f" ] || { mkdir -p "$LAB_KEYS_DIR"; (umask 077; openssl rand -hex 16 > "$f"); }
    pw=$(cat "$f")
  fi
  case $pw in *[!A-Za-z0-9_-]*|"") echo "lab: the rill_reader password may only contain letters, digits, _ and -" >&2; exit 2 ;; esac
  # the password travels on stdin only, never in a command line
  { printf '%s\n' "\\set pw '$pw'"; cat "$ROOT/stack/rill_role.sql"; } |
    compose exec -T postgres psql -U "$LAB_DB_USER" -d "$LAB_DB_NAME" -v ON_ERROR_STOP=1 -q >/dev/null
  # Rill reads the password from its git-ignored project .env
  mkdir -p "$ROOT/rill"; (umask 077; printf 'connector.postgres.password=%s\n' "$pw" > "$ROOT/rill/.env")
  echo "lab: role rill_reader is ready (read-only)"
}

case "${1:-}" in
  up)
    [ -f "$LAB_KEYS_DIR/trust.env" ] || (cd "$ROOT" && uv run python -m harness.keys generate)
    compose up -d --build --wait
    rill_role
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
      echo "lab: PORT NOT BOUND TO 127.0.0.1" >&2; exit 1
    fi
    echo "lab: all published ports are bound to 127.0.0.1"
    ;;
  *) echo "usage: $0 up | down [--wipe] | status | rill-role" >&2; exit 2 ;;
esac
