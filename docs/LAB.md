# Lab stack

The wallet from `WALLET_DIR` (default: the `qa-wallet-e2e-lab` worktree, see `docs/WALLET-START.md`)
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
    uv run python stack/smoke.py             # read-only: 2 x 200, 2 x 404 transaction_not_found, 1 x 401 unknown_jwt_kid
    stack/lab.sh status                      # containers and ports; fails if a port is not on 127.0.0.1
    stack/lab.sh down                        # stops and removes this lab's containers, keeps volumes
    stack/lab.sh down --wipe                 # also deletes this lab's volume (lab data); only on purpose

`down` only addresses project `wallet-e2e-lab-s1`; other stacks on the machine are never touched.

## Smoke notes

`stack/smoke.py` never moves money (decision BR-01 = B). It checks, with one throwaway token per call:

- `matrix-api` and `matrix-payment` read `user-001`'s wallet: `200`.
- `matrix-payment` and `matrix-games` look up an idempotency key that was never used (the recovery lookup is
  the only read open to `matrix-games`): exactly `404 transaction_not_found`. That answer means authentication
  passed and no row exists, so nothing was written.
- A token signed by an untrusted key is refused: `401 unknown_jwt_kid`.

Running smoke twice leaves every `user-001` balance and its transaction count unchanged (checked on the lab
before and after both runs: USDT 100.03 with 3 transactions, USDC 250, ETH 0.5, SOL 12.5, 0 transactions each).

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
