#!/bin/sh
# Rill UI reachable on localhost only. Usage: stack/rill.sh up | down | status | logs
# `up` runs on macOS (Apple silicon) with Docker Desktop only and refuses elsewhere; down, status and logs work on any platform.
# The pinned Rill (v0.92.1) has no bind-address flag: `rill start` listens on *:9009 and *:49009 (the LAN). Here the same Rill version runs in a
# container whose ports are published on 127.0.0.1 only (like the lab), with the same project folder (read-only), the same results/*.jsonl and
# the lab database through rill_reader. No sudo, no firewall or system setting. Only the container and the volume named below are touched.
#   RILL_PORT / RILL_PORT_GRPC   host ports (default 9009 / 49009; `rill query --local` needs the default 9009)
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
NAME=wallet-e2e-rill
HTTP=${RILL_PORT:-9009}
GRPC=${RILL_PORT_GRPC:-49009}
# image built once from stack/Dockerfile.rill (base pinned by digest); the Rill binary is mounted from .tools/linux, not downloaded at start
IMAGE=wallet-e2e-rill:v0.92.1
BIN=$ROOT/.tools/linux/rill
# SHA256 of the linux arm64 binary inside rill_linux_arm64.zip (zip SHA256 96839923f8e0c39e37cb3b7fffb5e3948581a41145854612b5735cd4547a03fc, release v0.92.1)
BIN_SHA=c2e6a960b80ffde3bc49c7e9971071165c4791b49bbb65c7c26ad9da2520328f

case ${1:-} in
  up)
    # Supported: macOS on Apple silicon with Docker Desktop (arm64 binary pin; the lab's Postgres is published on 127.0.0.1 only and is reached
    # through Docker Desktop's host.docker.internal, which native Linux Docker does not give). Anything else is refused, not guessed.
    [ "$(uname -sm)" = "Darwin arm64" ] && [ "$(docker info --format '{{.OperatingSystem}}' 2>/dev/null)" = "Docker Desktop" ] || {
      echo "rill: the localhost-only start supports macOS on Apple silicon with Docker Desktop only (found: $(uname -sm), docker: $(docker info --format '{{.OperatingSystem}}' 2>/dev/null || echo none)). See docs/RILL.md, 'Other platforms'." >&2
      exit 2
    }
    [ -f "$BIN" ] || { echo "rill: $BIN is missing, see docs/RILL.md (Linux binary for the container)" >&2; exit 2; }
    [ "$(shasum -a 256 "$BIN" | cut -d' ' -f1)" = "$BIN_SHA" ] || { echo "rill: $BIN does not match the pinned SHA256" >&2; exit 2; }
    [ -f "$ROOT/rill/.env" ] || { echo "rill: rill/.env is missing: run stack/lab.sh up first (creates the role rill_reader)" >&2; exit 2; }
    docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build -q -t "$IMAGE" -f "$ROOT/stack/Dockerfile.rill" "$ROOT/stack" >/dev/null
    docker volume create "$NAME-state" >/dev/null
    docker run -d --name "$NAME" --restart no \
      -p "127.0.0.1:$HTTP:$HTTP" -p "127.0.0.1:$GRPC:$GRPC" \
      --add-host host.docker.internal:host-gateway \
      -v "$ROOT:/work:ro" \
      -v "$NAME-state:/work/rill/tmp" \
      -v "$BIN:/usr/local/bin/rill:ro" \
      -v "$ROOT/stack/rill-postgres.yaml:/work/rill/connectors/postgres.yaml:ro" \
      -v "$ROOT/stack/rill-postgres-demo.yaml:/work/rill/connectors/postgres_demo.yaml:ro" \
      -w /work "$IMAGE" rill start rill --no-open --port "$HTTP" --port-grpc "$GRPC" >/dev/null
    echo "rill: http://127.0.0.1:$HTTP (container $NAME; grpc 127.0.0.1:$GRPC); stop with stack/rill.sh down"
    ;;
  down)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    echo "rill: container $NAME removed (volume $NAME-state kept; docker volume rm $NAME-state resets Rill's snapshot)"
    ;;
  status)
    docker ps -a --filter "name=^$NAME\$" --format '{{.Names}} {{.Status}}'
    docker port "$NAME" 2>/dev/null || true
    ;;
  logs) docker logs --tail 50 "$NAME" ;;
  *) echo "usage: stack/rill.sh up | down | status | logs" >&2; exit 2 ;;
esac
