# dragoon-wallet-e2e

End-to-end journeys that exercise the Dragoon wallet through its HTTP API, check
every money movement against the balance, the transaction list and the database,
and feed the results to Rill dashboards. The wallet repository is built and run
here, never edited.

**Local only.** There is no remote and no CI. Every target is a lab or clean-run
wallet on localhost; nothing here may point at a shared or real environment.

## Setup

    uv sync --locked          # Python >= 3.12, locked dependencies

## Start the lab

    stack/lab.sh up            # wallet + postgres + redis + rabbitmq on 127.0.0.1, three throwaway caller keys
    stack/lab.sh status
    uv run python stack/smoke.py

Details, ports and the database URL for the journeys: [docs/LAB.md](docs/LAB.md). Clean-run mode (fresh database
per run) comes in a later task.

## Run journeys

    export E2E_DATABASE_URL='postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@127.0.0.1:5433/casino_wallet_prod'   # lab only, see docs/LAB.md
    uv run python journeys/run_all.py --category hlt,aut          # one or several categories
    uv run python journeys/aut/01-hostile-callers/journey.py      # one journey

Results go to `results/<run-id>.jsonl` (git-ignored); text evidence to each journey's `evidence/`.
Every `run_all.py` invocation, with or without `--category`, ends with the INV journey (INV-01..04 over the whole lab database, INV-05 over the model totals of that run's categories), reported in its own `INV:` summary line.
Scenario cards: [journeys/CATALOG.md](journeys/CATALOG.md), template [docs/SCENARIO-CARD.md](docs/SCENARIO-CARD.md).

## Guards

    tools/check_all.sh              # all guards pass on the tree (no lab, no E2E_DATABASE_URL needed)
    tools/check_all.sh --self-test  # every guard catches a violation it plants itself

`check_all.sh` runs, and reports every step even after a failure:

- `tools/check_imports.py`: a journey never imports a journey, the harness never imports a journey, nothing
  imports the earlier suite (`wallet_e2e`).
- `tools/check_money_types.py`: no `float(` and no float literals in money files of `harness/` and `journeys/`.
- `tools/scan_secrets.py evidence results journeys/*/*/evidence`: no JWT-shaped string, PEM block or
  unredacted `Authorization` / Bearer value. The task paths `evidence` and `results` are scanned when they exist
  (a missing one is skipped); committed journey evidence lives under `journeys/*/*/evidence/`, so those folders
  are scanned as well.
- `tools/check_catalog.py --require-approved`, `ruff check`, and `pytest -q tests/harness`.

Each guard also runs alone, e.g. `uv run python tools/check_imports.py --self-test`.

## Where things are

See [SITEMAP.md](SITEMAP.md). Rules for agents and contributors: [AGENTS.md](AGENTS.md).
