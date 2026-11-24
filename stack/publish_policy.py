#!/usr/bin/env python3
"""Publish the lab gameplay policy the way Matrix does: a `gameplay.policy.published` event on RabbitMQ.

    uv run python stack/publish_policy.py [--policy-version N] [--game-id G] [--provider-id P]

The event goes to the default exchange of vhost `/dragoon` with routing key `gameplay-policy-events` (the queue the
wallet consumes, `lib/casino_wallet/infrastructure/messaging/consumers/gameplay_policy_events.ex`), through the
RabbitMQ management HTTP API on the lab port. The command prints the version and the hash it published, then checks
that the wallet applied it (see the exit codes below).

Same version and same content (same hash) again is a duplicate the wallet accepts without a new projection; a higher
version supersedes the active one; a lower version, or the same version with another hash, is stale and the wallet
dead-letters it. The content depends only on the arguments, so it is repeatable.

RabbitMQ credentials are never stored in the repository: set E2E_RABBITMQ_USER and E2E_RABBITMQ_PASSWORD, or they are
read at run time from the environment of the running lab wallet container (project wallet-e2e-lab-s1 only).
Exit 0 only when the event was routed, /ready answered HTTP 200 with policy.state ready, the lab scope's active version
equals the published version and gameplay-sources returns the published policy_version and policy_hash. A version below
the active one is dropped by the wallet as stale_policy: the command reports it and exits 1. A duplicate of the active
version is a success.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from harness import keys, settings

EVENT_TYPE = "gameplay.policy.published"
SCHEMA_VERSION = "r1.gameplay-policy.v1"
QUEUE = "gameplay-policy-events"
VHOST = "/dragoon"
# fixed instants keep the content, and so the hash, identical for one policy version (a repeat is a duplicate)
SUPPORT_OBSERVED_AT = "2026-01-01T00:00:00Z"
SUPPORT_EXPIRES_AT = "2036-01-01T00:00:00Z"


def canonical_json(value) -> str:
    """The wallet's canonical JSON (`Policy.Public.canonical_json`): sorted keys, no whitespace, no floats."""
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(str(k), ensure_ascii=False) + ":" + canonical_json(value[k]) for k in sorted(value, key=str)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(canonical_json(v) for v in value) + "]"
    if isinstance(value, float):
        raise TypeError("float in a policy")
    return json.dumps(value, ensure_ascii=False)


def policy_hash(tenant_id: str, brand_id: str, publication: dict) -> str:
    """sha256 (lower hex) of the canonical JSON of {schemaVersion, tenantId, brandId, policy, resolvedFrom}
    (`Policy.Public.hash_content/2` and `canonical_hash/1`)."""
    content = {
        "schemaVersion": publication["schemaVersion"],
        "tenantId": tenant_id,
        "brandId": brand_id,
        "policy": publication["policy"],
        "resolvedFrom": publication["resolvedFrom"],
    }
    return hashlib.sha256(canonical_json(content).encode()).hexdigest()


def build_publication(tenant_id, brand_id, version, currency, game_id, provider_id, environment, published_at=None) -> dict:
    policy = {
        "currencyPolicy": {"allowedGameplayCurrencies": [currency], "defaultGameplayCurrency": currency},
        "concurrentSlots": {"mode": "finite", "limit": 100},
        "sessionLifecycle": {"maxSessionAge": "PT12H", "closeDrainBehavior": "reject_late"},
        "betLimits": {"minBet": "0.000001", "maxBet": "1000000.00"},
        "rtpOverlay": {"customRtp": None},
        "rateProtection": {"enabled": False},
        "emergencyAdmissionDeny": {"enabled": False, "reasonCode": None},
        "sourceCash": {
            "contractVersion": "source-cash-v1",
            "fundingMode": "cash_only",
            "enabled": True,
            # crypto-direct play (source currency = gameplay currency) needs no pair entry
            "gameplayCurrencies": [{"currency": currency, "enabled": True}],
            "sourceToGameplayPairs": [],
            "providerCurrencySupport": [
                {
                    "gameId": game_id,
                    "providerId": provider_id,
                    "environment": environment,
                    "currency": currency,
                    "supported": True,
                    "revision": "e2e-lab-support-1",
                    "observedAt": SUPPORT_OBSERVED_AT,
                    "expiresAt": SUPPORT_EXPIRES_AT,
                }
            ],
        },
    }
    overlay = lambda n: {"overlayId": f"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa{n}", "overlayVersion": version}
    publication = {
        "schemaVersion": SCHEMA_VERSION,
        "tenantId": tenant_id,
        "brandId": brand_id,
        "policyVersion": version,
        "publishedAt": published_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "policy": policy,
        "resolvedFrom": {"platform": overlay(1), "tenant": overlay(2), "brand": overlay(3)},
    }
    publication["policyHash"] = policy_hash(tenant_id, brand_id, publication)
    return publication


def rabbit_api() -> str:
    url = os.environ.get("E2E_RABBITMQ_API", "http://127.0.0.1:15673").rstrip("/")
    if urlparse(url).hostname not in settings.LOCAL_HOSTS:
        raise SystemExit(f"publish_policy: RabbitMQ API host refused (only {sorted(settings.LOCAL_HOSTS)}): journey rule 10")
    return url


def rabbit_credentials() -> tuple[str, str]:
    user, password = os.environ.get("E2E_RABBITMQ_USER"), os.environ.get("E2E_RABBITMQ_PASSWORD")
    if user and password:
        return user, password
    container = f"{os.environ.get('LAB_PROJECT', 'wallet-e2e-lab-s1')}-wallet-1"
    out = subprocess.run(["docker", "exec", container, "printenv", "RABBITMQ_USER", "RABBITMQ_PASS"], capture_output=True, text=True, check=False)
    lines = out.stdout.split("\n")
    if out.returncode != 0 or len(lines) < 2 or not lines[0] or not lines[1]:
        raise SystemExit("publish_policy: no RabbitMQ credentials: set E2E_RABBITMQ_USER and E2E_RABBITMQ_PASSWORD (or start the lab)")
    return lines[0], lines[1]


def publish(publication: dict, message_id: str | None = None) -> bool:
    """Publish one event; True when RabbitMQ routed it to the queue."""
    mid = message_id or f"policy-{publication['tenantId']}-{publication['brandId']}-v{publication['policyVersion']}-{uuid.uuid4().hex[:12]}"
    envelope = {
        "message_id": mid,
        "event_type": EVENT_TYPE,
        "tenant_id": publication["tenantId"],
        "brand_id": publication["brandId"],
        "data": {**publication, "eventId": f"event-{mid}"},
    }
    body = {
        "properties": {"message_id": mid, "content_type": "application/json", "delivery_mode": 2},
        "routing_key": QUEUE,
        "payload": json.dumps(envelope, separators=(",", ":")),
        "payload_encoding": "string",
    }
    r = httpx.post(f"{rabbit_api()}/api/exchanges/%2Fdragoon/amq.default/publish", json=body, auth=rabbit_credentials(), timeout=15)
    r.raise_for_status()
    return bool(r.json().get("routed"))


def scope_hash(tenant_id: str, brand_id: str) -> str:
    """The id /ready gives each required scope: first 16 hex of sha256("tenant:brand") (`Policy.Readiness.scope_hash/1`).
    It is NOT the policy hash."""
    return hashlib.sha256(f"{tenant_id}:{brand_id}".encode()).hexdigest()[:16]


def read_ready(base_url: str) -> tuple[int, dict]:
    r = httpx.get(f"{base_url}/ready", timeout=10)
    try:
        return r.status_code, (r.json().get("checks") or {}).get("policy") or {}
    except ValueError:
        return r.status_code, {}


def scope_entry(pol: dict, tenant_id: str, brand_id: str) -> dict:
    want = scope_hash(tenant_id, brand_id)
    return next((e for e in pol.get("checked_scopes") or [] if e.get("scope_hash") == want), {})


def wait_applied(cfg, version: int, timeout_s: float = 30.0) -> tuple[bool, str]:
    """True only when /ready answers HTTP 200 with policy.state ready and the active version of the lab scope
    equals the published version. An active version above it means the wallet dropped the event as stale."""
    deadline, why = time.monotonic() + timeout_s, "no answer"
    while time.monotonic() < deadline:
        status, pol = read_ready(cfg.base_url)
        entry = scope_entry(pol, cfg.tenant_id, cfg.brand_id)
        active = entry.get("active_version")
        if status == 200 and pol.get("state") == "ready" and active == version:
            return True, f"/ready HTTP 200 policy.state=ready active_version={active}"
        if isinstance(active, int) and active > version:
            return False, (f"stale: the wallet dropped version {version} (stale_policy); the active version is {active}, "
                           f"publish a version above {active}")
        why = f"/ready HTTP {status} policy.state={pol.get('state')} active_version={active}"
        time.sleep(0.5)
    return False, f"not applied within {timeout_s:.0f}s: {why}"


def confirm_active(cfg, pub: dict, args) -> tuple[bool, str]:
    """/ready does not expose the policy hash. The wallet's own read `gameplay-sources` (matrix-api, read only, an
    unknown user is a 200 with no candidates) returns the active policy_version and policy_hash of the lab scope."""
    from harness.client import Client

    r = Client(cfg).request(
        "GET", "/api/v1/wallets/e2e_policy_check/gameplay-sources", sub="matrix-api",
        params={"game_id": args.game_id, "provider_id": args.provider_id, "provider_environment": args.environment,
                "accepted_currencies": args.currency},
    )
    if r.status_code != 200:
        return False, f"gameplay-sources answered HTTP {r.status_code}"
    body = r.json()
    got_v, got_h = str(body.get("policy_version")), body.get("policy_hash")
    if got_v != str(pub["policyVersion"]) or got_h != pub["policyHash"]:
        return False, f"the active policy is version {got_v} hash {got_h}, not the published version {pub['policyVersion']} hash {pub['policyHash']}"
    return True, f"active policy confirmed by gameplay-sources: policy_version={got_v} policy_hash={got_h}"


def main(argv=None) -> int:
    cfg = settings.load()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--policy-version", type=int, default=1, help="positive integer; a higher version supersedes the active one")
    ap.add_argument("--game-id", default="e2e-game-1")
    ap.add_argument("--provider-id", default="e2e-provider")
    ap.add_argument("--environment", default=keys.ENVIRONMENT, help="provider environment; GPL sessions use the token env")
    ap.add_argument("--currency", default=cfg.currency)
    ap.add_argument("--no-wait", action="store_true", help="do not wait for /ready")
    a = ap.parse_args(argv)
    if a.policy_version < 1:
        ap.error("--policy-version must be a positive integer")
    pub = build_publication(cfg.tenant_id, cfg.brand_id, a.policy_version, a.currency, a.game_id, a.provider_id, a.environment)
    routed = publish(pub)
    print(
        f"published policyVersion={pub['policyVersion']} policyHash={pub['policyHash']} tenant={cfg.tenant_id} brand={cfg.brand_id} "
        f"currency={a.currency} game={a.game_id} provider={a.provider_id} environment={a.environment} "
        f"exchange=amq.default routing_key={QUEUE} vhost={VHOST} routed={str(routed).lower()}",
        flush=True,
    )
    if not routed:
        print("FAIL the event was not routed to the queue (is the lab up?)", file=sys.stderr)
        return 1
    if a.no_wait:
        return 0
    ok, msg = wait_applied(cfg, a.policy_version)
    print(f"{'ok' if ok else 'FAIL'} {msg}", flush=True)
    if ok:
        ok, msg = confirm_active(cfg, pub, a)
        print(f"{'ok' if ok else 'FAIL'} {msg}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
