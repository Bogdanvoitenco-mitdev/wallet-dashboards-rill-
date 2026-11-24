#!/usr/bin/env python3
"""HLT journey: HLT-01 liveness and HLT-02 readiness of the lab wallet (cards in journeys/CATALOG.md).

Run alone: `uv run python journeys/hlt/01-health/journey.py [--force-fail <check_no>]`.
Environment: E2E_BASE_URL (default http://127.0.0.1:4001). Optional, set by the caller: E2E_RUN_ID (run_all.py
sets it so all journeys share one result file), E2E_EVIDENCE_ROOT (evidence goes to
<root>/hlt/01-health/evidence instead of the journey folder), E2E_RESULTS_DIR (default: results/).
"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
# the wallet checkout whose commit is recorded in every result row (same default as stack/lab.sh)
os.environ.setdefault(
    "WALLET_DIR",
    "/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab",
)

from harness.client import Client
from harness.evidence import Evidence


def evidence_dir() -> Path:
    root = os.environ.get("E2E_EVIDENCE_ROOT")
    return (
        Path(root) / HERE.parent.name / HERE.name / "evidence"
        if root
        else HERE / "evidence"
    )


def run(ev: Evidence, c: Client) -> None:
    # HLT-01 /health
    ev.scenario_id = "HLT-01"
    r = c.health()
    body = r.json() if r.status_code == 200 else {}
    ev.check(
        "HLT-01.1 GET /health answers 200",
        r.status_code == 200,
        f"HTTP {r.status_code}",
    )
    ev.check(
        "HLT-01.2 status is ok",
        body.get("status") == "ok",
        f"status={body.get('status')!r}",
    )
    ev.check("HLT-01.3 db is ok", body.get("db") == "ok", f"db={body.get('db')!r}")
    ev.check(
        "HLT-01.4 redis is ok",
        body.get("redis") == "ok",
        f"redis={body.get('redis')!r}",
    )
    ev.check(
        "HLT-01.5 active_wallets is an integer >= 0 and node is a string",
        isinstance(body.get("active_wallets"), int)
        and not isinstance(body.get("active_wallets"), bool)
        and body["active_wallets"] >= 0
        and isinstance(body.get("node"), str),
        f"active_wallets={body.get('active_wallets')!r}",
    )

    # HLT-02 /ready
    ev.scenario_id = "HLT-02"
    r = c.ready()
    body = (
        r.json()
        if r.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    checks = body.get("checks") or {}
    auth = checks.get("service_auth") or {}
    dep = checks.get("finalized_deposit_consumer") or {}
    pol = checks.get("policy") or {}
    ev.check(
        "HLT-02.1 GET /ready answers 200", r.status_code == 200, f"HTTP {r.status_code}"
    )
    ev.check(
        "HLT-02.2 status is ready",
        body.get("status") == "ready",
        f"status={body.get('status')!r}",
    )
    ev.check(
        "HLT-02.3 database and redis are up",
        checks.get("database") == "up" and checks.get("redis") == "up",
        f"database={checks.get('database')!r} redis={checks.get('redis')!r}",
    )
    ev.check(
        "HLT-02.4 service_auth is ready, configured, 3 trusted keys, no failure class",
        auth.get("state") == "ready"
        and auth.get("configured") is True
        and auth.get("trusted_keys") == 3
        and auth.get("failure_class") is None,
        f"service_auth={auth}",
    )
    ev.check(
        "HLT-02.5 finalized deposit consumer is ready, enabled, route proven",
        dep.get("state") == "ready"
        and dep.get("enabled") is True
        and dep.get("route_proven") is True,
        f"consumer={dep}",
    )
    ev.check(
        "HLT-02.6 gameplay policy state is not_configured or ready",
        pol.get("state") in ("not_configured", "ready"),
        f"policy.state={pol.get('state')!r}",
    )


def main() -> int:
    ev = Evidence.from_argv(
        "HLT",
        "01-health",
        "HLT-01",
        evidence_dir=evidence_dir(),
        run_id=os.environ.get("E2E_RUN_ID"),
        results_dir=os.environ.get("E2E_RESULTS_DIR"),
    )
    try:
        run(ev, Client())
    except Exception as exc:  # noqa: BLE001  rule 8: a crash is a FAIL, never a silent exit
        ev.crash(exc)
    return ev.finish()


if __name__ == "__main__":
    sys.exit(main())
