# Lab stack

The wallet checkout in `WALLET_DIR` (required, no default; on the machine of the S1 to S3 sprints it was the `qa-wallet-e2e-lab` worktree, see `docs/WALLET-START.md`)
started with its own `docker-compose.yml` plus the overlay `stack/compose.lab.yml`. Nothing in the
wallet folder is changed.

| What | Value |
| --- | --- |
| Compose project | `wallet-e2e-lab-s1` (override: `LAB_PROJECT`) |
| Containers | `wallet-e2e-lab-s1-{wallet,postgres,redis,rabbitmq}-1` |
| Ports (all `127.0.0.1`) | wallet 4001, metrics 9568, postgres 5433, redis 6380, rabbitmq 5673 / 15673 |
| Trust list | exactly three subjects: `matrix-api` (`api-e2e-001`), `matrix-payment` (`payment-e2e-001`), `matrix-games` (`games-e2e-001`) |
| Keys | `stack/keys/` (git-ignored): `<sub>.pem`, `<sub>.pub.pem`, `trust.json`, `trust.env` |

The overlay replaces the wallet's port lists (`!override`) and loads `stack/keys/trust.env` after the
wallet's own env files, so the wallet's stock and `make dev-secrets` keys are not trusted in the lab.
An unknown subject in the trust list invalidates every key: keep exactly three.

## Commands

    uv run python -m harness.keys generate   # new throwaway keys + trust list (restart the lab afterwards)
    uv run python -m harness.keys selfcheck  # private keys are created 0600 even under umask 022
    stack/lab.sh up                          # generates keys if missing, builds, starts, waits for healthy
    uv run python stack/smoke.py             # 3 x 200 (one read per caller), 1 x 401 unknown_jwt_kid; no money moves; needs the gameplay policy
    stack/lab.sh status                      # containers and ports; fails if a port is not on 127.0.0.1
    stack/lab.sh down                        # stops and removes this lab's containers, keeps volumes
    stack/lab.sh down --wipe                 # also deletes this lab's volume (lab data); only on purpose

`down` only addresses project `wallet-e2e-lab-s1`; other stacks on the machine are never touched.

## Smoke notes

`stack/smoke.py` never moves money (QC-ENV-02: one authenticated read per caller answers 200, an untrusted key is refused).
It needs the gameplay policy (see "Gameplay policy" below). Per run, with one throwaway token per call:

- `matrix-api` and `matrix-payment` read `user-001`'s wallet: `200`.
- `matrix-games` reads the balance of its own smoke session: `GET /api/v1/gameplay/sessions/:id/balance` answers exactly
  `200` (`balance` 0, `currency` USDT, `rate_source` `identity`). To have a session, smoke creates the player
  `e2e_smoke_games` and its USDT wallet once (balance 0, no transaction), reads `policy_version` and `policy_hash` from
  `gameplay-sources` (matrix-api) and launches one session with `POST /api/v1/gameplay/sessions` (201).
  **Every run leaves one new `pending` session row for `e2e_smoke_games`** (no money, no operation, no journal;
  the session is never closed).
- A token signed by an untrusted key is refused: `401 unknown_jwt_kid`.
- Before and after, every wallet of `user-001` and of `e2e_smoke_games` is compared (balance, locked balance,
  transaction count); any difference fails the run.
- Setup is validated: the smoke wallet answers 201 (or already exists) and is empty (balance 0, locked 0, 0
  transactions) and the session balance is exactly 0. A wallet listing or transaction count that is not HTTP 200,
  is malformed or lists no wallets (for `user-001` or `e2e_smoke_games`) fails the run with a message.
- `uv run python stack/smoke.py --self-test` runs the smoke against mocked wallets (no lab needed; it uses the keys in
  `stack/keys/`): the healthy mock must pass and each broken variant (failing or malformed seed listing, a creation that
  credits, a hidden credit, a session balance of 5, a transaction appearing during the run) must fail.

Route and claim rules (wallet code at the lab commit): the balance route is in the scope that requires the
`matrix-games` subject and the signed session claim (`router.ex:163-167`; launch `:149-152`). The token carries the claim
`wallet_gameplay_session` with exactly `version` `gameplay-auth-v1`, `player_id`, `allowed_operations` (here
`read_session_balance`, `launch_session`), `origin_provider_id` and `origin_environment`, which must equal the token
`env` (`lib/casino_wallet_web/authentication/service_auth/seamless_gameplay_claims.ex:15-75`, selected by
`jwt_verifier.ex:62-69`). The route's operation must be in the claim, the player comes only from the claim, and a
`provider_id` or `provider_environment` that differs from the claim is refused (`gameplay_session_auth.ex:36-145`). The
read is limited to sessions of the claim's provider and refused only when the session is closed
(`lib/casino_wallet/gameplay/use_cases/read_session_balance.ex:41-52, 97-102`); a pending session is readable. The harness
builds the claim in `harness/auth.py` (`gameplay_session_claim`) and the calls in `harness/client.py`
(`gameplay_sources`, `launch_session`, `session_balance`).

Observed on the lab on 2026-11-24 (negative proofs): a claim for another provider, or another player, or an unknown
session answers `404 session_not_found`; a claim without `read_session_balance`, a claim with another environment, or a
games token with no session claim answers `403 invalid_gameplay_authorization`; a games token on the wallet read answers
`403 service_subject_forbidden`; a launch with a wrong policy hash answers `409 policy_mismatch` and writes no session.

Running smoke twice leaves every balance and transaction count unchanged (checked before and after each run through the
API and the read-only database: `user-001` USDT 100.03 with 3 transactions, USDC 250, ETH 0.5, SOL 12.5, 0
transactions each; `e2e_smoke_games` USDT 0 with 0 transactions, 0 operations, 0 journals); only the pending session
count of `e2e_smoke_games` grows by one per run.

## Database for the journeys: E2E_DATABASE_URL

The lab database is reached at `127.0.0.1:5433`, database `casino_wallet_prod`. The harness and the journeys
read the database URL from the environment only: there is no default database anywhere in tracked code, and
without the variable the AUT-09 database checks FAIL. For this lab use:

    export E2E_DATABASE_URL='postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@127.0.0.1:5433/casino_wallet_prod'

`<POSTGRES_USER>` and `<POSTGRES_PASSWORD>` are the values of the `postgres` service `environment` in the wallet's
own `docker-compose.yml` (lines 5-6 of the checkout at the recorded commit). They are local development values
for this lab only; they are not written in this repository (no passwords in Git, see AGENTS.md). Sessions
opened by `harness/db.py` are read-only (`default_transaction_read_only = on`).

## Running the checks and the journeys

    tools/check_all.sh               # guards, catalogue, ruff, harness tests; needs no lab and no variable
    tools/check_all.sh --self-test   # each guard plants a violation in a temp dir and must catch it
    export E2E_DATABASE_URL='postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@127.0.0.1:5433/casino_wallet_prod'
    uv run python journeys/run_all.py --category hlt,aut

Each passing AUT run leaves one `e2e_aut_*` wallet holding 100 USDT in the lab (the wallet history is append-only).

## Gameplay policy: `stack/publish_policy.py`

Seamless gameplay (GPL) needs an active gameplay policy for the lab tenant and brand. Matrix sends it as a
`gameplay.policy.published` event; the lab does the same with one command:

    uv run python stack/publish_policy.py                       # policyVersion 1
    uv run python stack/publish_policy.py --policy-version 2    # supersedes the active policy

The command publishes through the RabbitMQ management HTTP API on the lab port (`127.0.0.1:15673`) to the default
exchange of vhost `/dragoon` with routing key `gameplay-policy-events` (the queue the wallet consumes), prints the
version and the hash, then checks that the wallet applied it. It exits 0 only if all of these hold, and 1 otherwise:

- the event was routed to the queue;
- `GET /ready` answered HTTP 200 with `policy.state` `ready` and the lab scope's `active_version` (found by its
  `scope_hash`, the first 16 hex of sha256 of `tenant:brand`; this is not the policy hash) equals the published version;
- the wallet's own read `gameplay-sources` (matrix-api, read only) returns the published `policy_version` and
  `policy_hash`. `/ready` does not expose the policy hash, so this read is what confirms the hash.

A version below the active one is dropped by the wallet as `stale_policy` and dead-lettered: the command prints
"stale: ..." and exits 1 without changing the lab. A duplicate of the active version (same version, same hash) is a
success. `--no-wait` only checks that RabbitMQ routed the event.
RabbitMQ credentials are never stored in the repository: export `E2E_RABBITMQ_USER` and `E2E_RABBITMQ_PASSWORD`
(`<RABBITMQ_USER>` and `<RABBITMQ_PASS>`, the `RABBITMQ_USER` and `RABBITMQ_PASS` values of the wallet service in its own
`docker-compose.yml`), or leave them unset and they are read at run time from the environment of the running lab wallet
container (`wallet-e2e-lab-s1-wallet-1` only).

Required scope: `stack/compose.lab.yml` sets `GAMEPLAY_POLICY_REQUIRED_SCOPES` to
`115ae229-4868-4726-8fbc-94c0b551750f:dev-brand` (lab tenant and brand). From that restart on `/ready` is `503` with
`policy.state` `not_ready` (failure class `missing`) until a policy is published, then `200` with `policy.state` `ready`.
`/health` is unaffected (the container health check uses it).

Event (envelope `{"message_id", "event_type": "gameplay.policy.published", "tenant_id", "brand_id", "data": <policy
publication> + "eventId"}`, AMQP properties `message_id`, `content_type` `application/json`, `delivery_mode` 2):

| Field | Value |
| --- | --- |
| `schemaVersion` | `r1.gameplay-policy.v1` |
| `tenantId`, `brandId` | the lab tenant and brand (`harness/settings.py`) |
| `policyVersion` | the `--policy-version` argument, a positive integer (default 1) |
| `policyHash` | sha256, lower-case hex, of the canonical JSON (sorted keys, no whitespace) of `{schemaVersion, tenantId, brandId, policy, resolvedFrom}` (`Policy.Public.canonical_hash/1`, `hash_content/2`) |
| `publishedAt` | the publish instant, ISO 8601 UTC (not part of the hash) |
| `resolvedFrom` | platform, tenant and brand overlays: fixed ids, `overlayVersion` = the policy version |
| `policy.rateProtection` | `{"enabled": false}` |
| `policy.sourceCash` | `contractVersion` `source-cash-v1`, `fundingMode` `cash_only`, `enabled` true, `gameplayCurrencies` `[{"currency": "USDT", "enabled": true}]`, `sourceToGameplayPairs` `[]` (a crypto-direct session needs no pair), `providerCurrencySupport` one entry: game `e2e-game-1`, provider `e2e-provider`, environment `development`, currency `USDT`, `supported` true, `revision` `e2e-lab-support-1`, `observedAt` `2026-01-01T00:00:00Z`, `expiresAt` `2036-01-01T00:00:00Z` |
| other `policy` keys | `currencyPolicy` (USDT), `concurrentSlots` (finite, 100), `sessionLifecycle`, `betLimits` (0.000001 to 1000000.00), `rtpOverlay`, `emergencyAdmissionDeny` (disabled): the shape of the wallet's test fixtures; the wallet reads only `rateProtection` and `sourceCash` |

The instants and the overlay ids are fixed, so one version always has one hash. Behaviour (wallet code
`lib/casino_wallet/policy/public.ex`, `lib/casino_wallet/policy/synchronization/delivery.ex`): the same version with the
same hash again is a duplicate (accepted, no new projection); a higher version supersedes the active one; a lower
version, or the same version with another hash, is `stale_policy` and is dead-lettered; a wrong hash, schema version,
scope or a version below 1 is refused and never becomes the policy of the required scope. Every other brand published
this way gets its own projection, so publish only the lab scope. Use `--game-id`, `--provider-id` and `--environment`
for the provider that the GPL sessions claim (their claim `origin_environment` equals the token `env`, `development`).

## Signed provider callbacks (CBK journey)

- `stack/compose.lab.yml` declares exactly one provider scope in `WALLET_PROVIDER_INGRESS_JSON`: tenant `115ae229-4868-4726-8fbc-94c0b551750f`, provider `e2e-cbk-provider`, mode `direct`. Every other provider answers 403 `provider_ingress_scope_unknown`. Changing it needs `stack/lab.sh down` then `stack/lab.sh up` (volumes kept, never `--wipe`).
- The journey `journeys/cbk/01-callbacks/journey.py` registers the provider's credential itself through the admin API (matrix-api): deactivate, then register again (the wallet answers 409 `CREDENTIAL_EXISTS` for an active credential and reactivates an inactive one).
- The provider private key is generated once as `stack/keys/provider-e2e-cbk-provider.pem` (git-ignored, mode 0600) and is never printed, committed or written to evidence. If that file is deleted the journey generates a new key and re-registers it.
- The credential whitelist is the private ranges `127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` (the wallet sees the docker gateway, `172.24.0.1`, as the source address).
