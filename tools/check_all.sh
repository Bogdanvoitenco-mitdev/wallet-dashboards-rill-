#!/bin/sh
# All project guards from the repository root; needs neither the lab nor E2E_DATABASE_URL.
#   tools/check_all.sh              run every guard, ruff, the harness tests and the catalogue check
#   tools/check_all.sh --self-test  run each guard's self-test (plants a violation, must catch it)
# Runs every step even after a failure and exits 1 if any step failed.
set -u
cd "$(dirname "$0")/.."

fail=0
step() {
  name=$1; shift
  echo "== $name"
  "$@" || { echo "!! FAILED: $name"; fail=1; }
}

if [ "${1:-}" = "--self-test" ]; then
  step "check_imports self-test" uv run python tools/check_imports.py --self-test
  step "check_money_types self-test" uv run python tools/check_money_types.py --self-test
  step "scan_secrets self-test" uv run python tools/scan_secrets.py --self-test
else
  step "check_imports" uv run python tools/check_imports.py
  step "check_money_types" uv run python tools/check_money_types.py
  # evidence/ and results/ per the task, plus the committed journey evidence; a missing path is skipped
  step "scan_secrets" uv run python tools/scan_secrets.py evidence results journeys/*/*/evidence
  step "check_catalog" uv run python tools/check_catalog.py --require-approved
  step "ruff" uv run ruff check harness tests journeys tools stack
  step "harness tests" uv run pytest -q tests/harness
fi

[ "$fail" = 0 ] && echo "ALL OK" || echo "SOME STEPS FAILED"
exit "$fail"
