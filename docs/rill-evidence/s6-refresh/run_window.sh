#!/bin/sh
# S6/T5: the probe window. Runs probe.py every 20 s for MINUTES minutes (default 30) and samples the Rill container CPU / memory every 2 minutes (docker stats --no-stream, read-only).
# usage: run_window.sh <label> [minutes]    writes docs/rill-evidence/s6-refresh/<label>-probe.jsonl, <label>-stats.txt, <label>-summary.txt; exit code = the probe's exit code (0 = no error, no refresh-caused empty result)
set -u
cd "$(dirname "$0")/../../.." || exit 2
L=${1:?label}; M=${2:-30}; D=docs/rill-evidence/s6-refresh
: > "$D/$L-stats.txt"
python3 "$D/probe.py" --minutes "$M" --every 20 --out "$D/$L-probe.jsonl" > "$D/$L-summary.txt" 2>&1 &
P=$!
while kill -0 "$P" 2>/dev/null; do
  printf '%s ' "$(date -u +%H:%M:%S)" >> "$D/$L-stats.txt"; docker stats --no-stream --format '{{.CPUPerc}} cpu {{.MemUsage}}' wallet-e2e-rill >> "$D/$L-stats.txt"
  i=0; while [ $i -lt 24 ] && kill -0 "$P" 2>/dev/null; do sleep 5; i=$((i+1)); done
done
wait "$P"; RC=$?
echo "probe exit code $RC" >> "$D/$L-summary.txt"; cat "$D/$L-summary.txt"; exit "$RC"
