# Wallet start (S1/T2, QC-ENV-01)

Recorded 2026-11-24. The wallet is run only, never edited.

- Worktree used for the S1 to S3 sprints on that machine (an example value of `WALLET_DIR`, not a default): `/Users/bogdanmitdev/Developer/dragoon-cto-2/worktrees/dragon/dragoon-wallet/qa-wallet-e2e-lab`
- `git -C <worktree> rev-parse HEAD` -> `bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29` (exit 0)
- Compose project: `qa-wallet-e2e-lab` (derived from the folder name; the Makefile sets no project name)

## Before start

- `docker ps` / `lsof -nP -iTCP:<port> -sTCP:LISTEN` for 4001, 5433, 6380, 5673, 15673, 9568: all free.
- Foreign containers present and untouched: `wer-lab-*` (up), `dragoon-matrix-*` (up), `dragoon-*` web/hindsight (up), `dragoon-wallet-*` (4 containers, exited; left stopped, not started).
- `git status --short --ignored` in the worktree: empty.
- The operator stopped the primary `dragoon-wallet` stack (ANSWER-2) because it binds the same host ports.

## Commands (argv -> exit)

| # | Command | Exit |
| --- | --- | --- |
| 1 | `make -C <worktree> up` | 0 |
| 2 | `curl -fsS http://127.0.0.1:4001/health` | 0 (HTTP 200) |
| 3 | `curl -sS http://127.0.0.1:4001/ready` | 0 (HTTP 200) |
| 4 | `git -C <worktree> status --short` | 0, empty |
| 5 | `git -C <worktree> status --short --ignored` | 0, two ignored files (below) |
| 6 | `make -C <worktree> down` | 0 |

`make up` ran `dev-secrets` itself ("wrote ./.env.dev-secrets.local"), then `docker compose --env-file .env.example up -d --build --wait`. The wallet image was built from the worktree; all four services reached Healthy.

## Health body

`/health` -> 200:

    {"node":"casino_wallet@cfb36e3d5ec0","status":"ok","db":"ok","redis":"ok","active_wallets":0}

`/ready` -> 200: database up, redis up, `finalized_deposit_consumer` enabled/ready/route_proven true, `service_auth` ready with `trusted_keys: 4`, `policy` `state: not_configured`. This `policy` entry is the gameplay readiness check, not the withdrawal authorization policy; the withdrawal policy was not observed, so no disagreement with `RUNNING.md` is claimed about it.

## Containers created by `make up`

| Container | Host ports |
| --- | --- |
| `qa-wallet-e2e-lab-wallet-1` | 4001->4000, 9568->9568 |
| `qa-wallet-e2e-lab-postgres-1` | 5433->5432 |
| `qa-wallet-e2e-lab-redis-1` | 6380->6379 |
| `qa-wallet-e2e-lab-rabbitmq-1` | 5673->5672, 15673->15672 |

Also created: network `qa-wallet-e2e-lab_default`, volume `qa-wallet-e2e-lab_pgdata`. The database in the postgres container is `casino_wallet_prod`; it holds the 8 seed wallets (user-001 ETH/SOL/USDC/USDT, user-002 MBTC/USDT, user-003 USDT, user-vip USDT).

## Ignored files in the worktree (names only)

- `.env.dev-secrets.local` (variables: `WALLET_SERVICE_AUTH_AUDIENCE`, `WALLET_SERVICE_AUTH_ENV`, `WALLET_SERVICE_AUTH_MAX_TOKEN_TTL_SECONDS`, `WALLET_SERVICE_AUTH_TRUSTED_KEYS_JSON`)
- `.env.dev-secrets.service-auth-private.pem.local`

Tracked and untracked files of the worktree are unchanged.

## Where `RUNNING.md` disagrees with what happened

1. `REWARD_MINT_TECHNICAL_CREDENTIAL` / `REWARD_MINT_KEYSET`: `RUNNING.md` says the wallet refuses to start without them and that `make dev-secrets` generates them. They do not exist in the Makefile, `scripts/dev/dev-secrets.sh`, `docker-compose.yml` or `.env.example`; the wallet started without them. Only docs still mention them. `make dev-secrets` writes the `WALLET_SERVICE_AUTH_*` variables above.
2. Private key file: `RUNNING.md` names `.env.dev-secrets.reward-private.pem.local`; the file produced is `.env.dev-secrets.service-auth-private.pem.local`.
3. `/health` body is `{"node","status","db","redis","active_wallets"}`; `RUNNING.md` shows `{"status":"ok","db":"ok","redis":"ok",...}` for `make dev`. Compatible; `active_wallets` is 0 right after start (live wallet processes, not seed rows).
4. Language/structure: `RUNNING.md` is in Romanian; the "Ridicare cu Docker" section matches what happened (ports 4001/5433/6380/5673/15673, `make up` builds and waits).
5. `RUNNING.md` says `make down` keeps data in volume `pgdata`: confirmed, `qa-wallet-e2e-lab_pgdata` remains after `make down` (no `-v`).

## End state

`make down` removed the four `qa-wallet-e2e-lab-*` containers and the network. The volume `qa-wallet-e2e-lab_pgdata` was kept. The foreign `dragoon-wallet-*` containers are still exited.
