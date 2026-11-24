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

TODO (later task): `stack/` compose files layered on the wallet's own compose.
Two modes: **lab** (data kept between runs) and **clean run** (fresh database, removed after).

## Run journeys

TODO (later task):

    python journeys/run_all.py                 # all journeys
    python journeys/run_all.py <category>      # one category
    python journeys/<category>/<nn>-<slug>/journey.py   # one journey

Results go to `results/<run-id>.jsonl` (git-ignored); text evidence to each journey's `evidence/`.

## Where things are

See [SITEMAP.md](SITEMAP.md). Rules for agents and contributors: [AGENTS.md](AGENTS.md).
