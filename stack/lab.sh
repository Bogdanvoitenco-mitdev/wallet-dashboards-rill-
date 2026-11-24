#!/bin/sh
# Lab stack: the wallet's own compose + stack/compose.lab.yml, own project name.
# Usage: stack/lab.sh up | down [--wipe] | status
# `down` stops only project $LAB_PROJECT; volumes are removed only with --wipe.
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
WALLET_DIR=${WALLET_DIR:-/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab}
LAB_PROJECT=${LAB_PROJECT:-wallet-e2e-lab-s1}
LAB_KEYS_DIR=${LAB_KEYS_DIR:-$ROOT/stack/keys}
export LAB_KEYS_DIR

[ -f "$WALLET_DIR/docker-compose.yml" ] || { echo "lab: no docker-compose.yml in WALLET_DIR=$WALLET_DIR" >&2; exit 2; }

compose() {
  docker compose -p "$LAB_PROJECT" --project-directory "$WALLET_DIR" \
    --env-file "$WALLET_DIR/.env.example" \
    -f "$WALLET_DIR/docker-compose.yml" -f "$ROOT/stack/compose.lab.yml" "$@"
}

case "${1:-}" in
  up)
    [ -f "$LAB_KEYS_DIR/trust.env" ] || (cd "$ROOT" && uv run python -m harness.keys generate)
    compose up -d --build --wait
    ;;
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
  *) echo "usage: $0 up | down [--wipe] | status" >&2; exit 2 ;;
esac
