# Demo wallet stand (S5)

A second wallet stand next to the lab, for demo data only. Same `WALLET_DIR` checkout (required, read and built only), compose project
`wallet-e2e-demo`, overlay `stack/compose.demo.yml`. The lab (`wallet-e2e-lab-s1`) is never touched by `stack/demo.sh`.

| What | Value |
| --- | --- |
| Ports (all `127.0.0.1`) | wallet 4002, metrics 9569, postgres 5434, redis 6381, rabbitmq 5674 / 15674 |
| Scope | tenant `de0de0de-0000-4000-8000-000000000001` (override `DEMO_TENANT`), brand `demo-brand` |
| Keys | `stack/keys-demo/` (git-ignored): own throwaway caller keys, trust list, `rill_reader.pw` |
| Database | `casino_wallet_prod` in the demo postgres; the wallet's dev seeds (8 wallets of tenant `115ae229-...`) are also there |

**Tenant is a UUID, not `demo-tenant`.** D-W48 names `demo-tenant`, but the wallet's `ref_players.tenant_id` is `binary_id`: with the string
`demo-tenant` the gameplay read `gameplay-sources` answers `400 {"error":"Bad Request"}` (a UUID tenant answers 200). The stand therefore uses the fixed UUID above
as the demo tenant; a dashboard may label it "demo-tenant". Central decision needed if the literal string is required.

## Commands

    export WALLET_DIR=<wallet checkout>
    stack/demo.sh up          # keys if missing, build, start, publish the gameplay policy (v1), create the read-only role
    stack/demo.sh seed        # calls stack/demo_seed.py (S5/T2); refuses until that exists
    stack/demo.sh status      # containers, ports (fails if one is not on 127.0.0.1), /health
    stack/demo.sh down        # removes the containers, KEEPS the data volume wallet-e2e-demo_pgdata
    stack/demo.sh down --wipe # also deletes this project's volume (demo data); never the lab's
    stack/demo.sh rill-role   # recreate the role and rewrite rill/.env (both connectors)

## Read-only role for Rill

`stack/rill_role.sql` (same as the lab): `rill_reader`, SELECT only, `default_transaction_read_only = on`, BYPASSRLS. Rill connector
`rill/connectors/postgres_demo.yaml` (host `127.0.0.1`, port 5434, password from the git-ignored `rill/.env`, key `connector.postgres_demo.password`), so host
`.tools/rill validate rill` exits 0. The Docker Rill gets `stack/rill-postgres-demo.yaml` (same, host `host.docker.internal`) mounted over it by `stack/rill.sh`,
exactly like `stack/rill-postgres.yaml` for the lab; after changing the mounts run `stack/rill.sh down && stack/rill.sh up`.
`stack/lab.sh up` rewrites `rill/.env` with the lab line only: run `stack/demo.sh rill-role` after it.
Proof (Docker Rill running): `.tools/rill query --local --path rill --connector postgres_demo --limit 20 --sql "select count(*) from wallets"`.

## Canvas probe (S5/T1)

Rill v0.92.1 serves `type: canvas` in the Docker Rill. No browser is used in S5, so the proof is HTTP and queries only: a probe (inline-data model, metrics view,
canvas with a KPI and two tables; `click_to_filter` is on by default for `table`) gave `GET /canvas/canvas_probe` HTTP 200, runtime resources Canvas, 3 Components,
MetricsView and Model all idle without error (component specs read back from the runtime API), and the queries behind the tables: all rows total 22, with the filter a click on USDT sets
(`currency = 'USDT'`) total 7. The click itself (UI behaviour) was not exercised. The probe files were removed again; copies are in the S5 control folder (`T1-A02-canvas-probe-files/`).
