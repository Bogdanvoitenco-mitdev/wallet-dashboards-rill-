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
    uv run python stack/smoke.py             # 3 x 200 (one per caller) + 1 x 401 unknown_jwt_kid
    stack/lab.sh status                      # containers and ports; fails if a port is not on 127.0.0.1
    stack/lab.sh down                        # stops and removes this lab's containers, keeps volumes
    stack/lab.sh down --wipe                 # also deletes this lab's volume (lab data); only on purpose

`down` only addresses project `wallet-e2e-lab-s1`; other stacks on the machine are never touched.

## Smoke notes

`matrix-games` has no plain read route (its routes are gameplay sessions and the recovery lookup by
idempotency key). Smoke therefore first credits 0.01 USDT to `user-001` as `matrix-payment` under key
`e2e_smoke_<random>`, then reads it back as `matrix-games`. The wallet history is append-only, so each
smoke run leaves one such credit in the lab database.
