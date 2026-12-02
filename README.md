# dragoon-wallet-e2e

End-to-end journeys that exercise the Dragoon wallet through its HTTP API, check
every money movement against the balance, the transaction list and the database,
and feed the results to Rill dashboards. The wallet repository is built and run
here, never edited.

**Local only.** There is no remote and no CI. Every target is a lab or clean-run
wallet on localhost; nothing here may point at a shared or real environment.

## Prerequisites

- macOS or Linux with Docker (Compose v2) running, `git`, `openssl`, `curl`, and [`uv`](https://docs.astral.sh/uv/) (it installs Python >= 3.12 and the locked dependencies).
- A checkout of the wallet repository (it is built and run here, never edited). Free localhost ports: 4001 (wallet), 9568, 5433 (postgres), 6380, 5673, 15673.
- Optional, for the dashboards: the localhost-only Rill start (`stack/rill.sh up`) supports **macOS on Apple silicon with Docker Desktop only** (it refuses elsewhere; free ports 9009 and 49009); the bare `.tools/rill start` is not localhost-only. The pinned Rill binaries go in `.tools/`; [docs/RILL.md](docs/RILL.md) has the download commands, the SHA256 and what to do on another platform.

## Setup

    uv sync --locked
    export WALLET_DIR=<path of your wallet checkout>     # required: the folder with the wallet's docker-compose.yml; there is no default

`stack/lab.sh`, `stack/clean_run.sh` and the harness refuse to run without `WALLET_DIR`. The wallet commit recorded in every result and evidence file is
`git -C $WALLET_DIR rev-parse HEAD`, with a `-dirty` suffix when that checkout has uncommitted changes.

## One command: a fresh-database run

    stack/clean_run.sh

It records the lab's data counts, stops the lab **without deleting its data**, builds a fresh stack from your checkout (own compose project and volume, empty database),
publishes the gameplay policy, runs every journey and INV, prints the per-category summary (also saved to `results/clean-run-<run-id>.counts`), removes only
what it created and starts the lab again; the lab counts must be equal before and after. It takes about two minutes after the first image build and exits 0 only when
everything holds. Without a lab running it simply skips the stop and the restore. `stack/clean_run.sh --selftest` proves the restore discipline on stubs (no stack touched).

Expected counts for the wallet at commit `bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29` (two consecutive clean runs gave exactly these; the GPL simulation runs 500 rounds):

| Category | PASS | KNOWN | FAIL |
| --- | --- | --- | --- |
| AUT | 74 | 0 | 0 |
| CBK | 137 | 1 | 0 |
| GPL | 285 | 9 | 0 |
| HLT | 11 | 0 | 0 |
| MNY | 256 | 9 | 0 |
| WAL | 98 | 0 | 0 |
| WDR | 536 | 0 | 0 |
| INV | 11 | 4 | 0 |
| total | 1408 | 23 | 0 (NOTE 11) |

KNOWN rows are confirmed wallet defects (MNY-07, GPL-07, CBK-05) and the consequences INV-02, INV-03, INV-05; see [docs/REPORT.md](docs/REPORT.md). The same counts come out of a full run on the lab.
NOTE lines are informational: they are not counted as PASS, KNOWN, FIXED or FAIL. `stack/clean_run.sh` needs no `E2E_DATABASE_URL`: it builds the database URL of its own stack at run time.

## Check your own wallet

1. `export WALLET_DIR=<your wallet checkout>` and `uv sync --locked`.
2. Start the lab from that checkout: `stack/lab.sh up` (generates throwaway keys on first use, builds, starts, waits for healthy; ports are fixed and bound to 127.0.0.1).
   Then `uv run python stack/publish_policy.py` once (the gameplay policy; see [docs/LAB.md](docs/LAB.md)).
3. Point the journeys at the lab database without writing a secret anywhere (the values come from the running postgres container):

       export E2E_DATABASE_URL="postgresql://$(docker exec wallet-e2e-lab-s1-postgres-1 printenv POSTGRES_USER):$(docker exec wallet-e2e-lab-s1-postgres-1 printenv POSTGRES_PASSWORD)@127.0.0.1:5433/casino_wallet_prod"

4. Run: `uv run python journeys/run_all.py` (all categories; INV always runs last) or `--category mny,gpl`; one journey: `uv run python journeys/mny/01-money-movement/journey.py`.
   For a fresh database use `stack/clean_run.sh` instead (step 2 and 3 are done for you).
5. Open Rill: `stack/rill.sh up` (localhost only; the bare `.tools/rill start` listens on all interfaces, do not use it, see [docs/RILL.md](docs/RILL.md)), then open http://127.0.0.1:9009 : dashboards E2E runs, Coverage, Wallet invariants, Money flow, Gameplay, Refusals
   (`stack/lab.sh up` also creates the read-only role `rill_reader` and `rill/.env`, see [stack/RILL_ROLE.md](stack/RILL_ROLE.md)). Stop it with `stack/rill.sh down`.

Journeys only ever target the lab or the clean-run stack built from your checkout, on 127.0.0.1 (journey rule 10). A different wallet commit may legitimately give different
counts: the approved scenario cards describe the commit named in the report, and a card is never edited to make a journey pass.

## Wallets dashboard (demo)

A 7th Rill dashboard, **Wallets**, shows wallets and their operations (balances, normal, reversed, suspicious, rejected) over a separate demo wallet stand, so the lab stays untouched. It is not part of the six E2E dashboards.

    export WALLET_DIR=<your wallet checkout>
    stack/demo.sh up && stack/demo.sh seed      # demo stand on 127.0.0.1 (wallet 4002, postgres 5434), then the demo data through the wallet API (about 5 minutes)
    stack/rill.sh up                            # if Rill is not running; then open http://localhost:9009 -> Wallets

Read it in three levels: click a **currency** (wallets, exact balance sum, operations, suspicious, rejected), then a **category** row (first column, e.g. `suspicious · r2_settle`, `reversed · refund`, `rejected · insufficient_funds`), then read the **operations**, newest first, with exact amounts and the real, locked and available balances before and after (locked, available and, for R2 rows, real are calculated from the ledger; real = available + locked), wallet, user, reason and error code.
Every operation has one level (🔴 Mismatch; ⚪ OK; ℹ️ Refused), shown in the level counts of table 1, the level · reason table 2 and the Level column of table 3 (details in docs/DEMO.md). Healthy: no `suspicious` / `new` rows and the 🔴 Mismatch count is only the repeating wallet bugs (104 now: 96 reversals without a journal, 8 extra decimals); every number equals `demo/manifest.json` (300 wallets, 4891 operations). Limits: the wallet cannot freeze a wallet through its API (frozen is always 0) and stamps server time (no 30 day spread).
Details, ports, ids, manifest and the wipe rules (`down --wipe` only on an explicit decision): [docs/DEMO.md](docs/DEMO.md). The click-through walk-through is done by a human or the sprint orchestrator after S5 (no browser was used to build it). The dashboard refreshes every 2 minutes, so data written through the API shows within about 2 minutes.

## Ledger balance dashboard (demo, S6/T1)

An 8th Rill dashboard, **Ledger balance** (`rill/dashboards/ledger.yaml`), checks that the wallet's double-entry ledger adds up on the demo stand (read-only, refreshed every 2 minutes): per currency total debit, total credit and the difference (must be exactly 0), journals and postings; every journal (🔴 "Journal does not balance" / "Journal has no postings"); every wallet's ledger balance against its wallet balance (🔴 "Ledger balance differs from wallet balance"); and where the money sits on the casino side. Open http://localhost:9009 -> Ledger balance. Details and evidence: [docs/DEMO.md](docs/DEMO.md) and `docs/rill-evidence/ledger/`.

## Locked money dashboard (demo, S6/T2)

A 9th Rill dashboard, **Locked money** (`rill/dashboards/locked_money.yaml`), shows the money reserved on the demo wallets: per currency the active locks (count, exact amount), consumed and released locks and wallets with an active lock; the active locks by age (0–1 h, 1–24 h, > 24 h); and the checks 🔴 "Lock expired but still active", "Locked balance differs from active locks" and "More locked than the wallet has". Open http://localhost:9009 -> Locked money. Details and evidence: [docs/DEMO.md](docs/DEMO.md) and `docs/rill-evidence/locked_money/`.

## Security dashboard (demo, S6/T3)

A 10th Rill dashboard, **Security** (`rill/dashboards/security.yaml`), shows the wallet's security events on the demo stand over time: an hourly chart by event type (a spike stands out), counts per event type, provider and source IP with first and last seen, and each event with a plain sentence. Refusals are ℹ️ Refused, key changes ⚪ OK, an event type the wallet does not define 🔴. Only safe fields are shown (never signatures, keys, tokens or raw details). Open http://localhost:9009 -> Security. Details and evidence: [docs/DEMO.md](docs/DEMO.md) and `docs/rill-evidence/security/`.

## Wallet activity dashboard (demo, S6/T4)

An 11th Rill dashboard, **Wallet activity** (`rill/dashboards/activity.yaml`), is the business view of the demo wallets: per currency the wallets, new, active, dormant and frozen wallets and the exact balance sum; the money moved in the period (deposits, withdrawals, bets, wins, exact) with the wallets' own lifetime totals beside it; the top 10 wallets by turnover and by balance; the balance buckets; and a day chart of new and active wallets. Open http://localhost:9009 -> Wallet activity. Details and evidence: [docs/DEMO.md](docs/DEMO.md) and `docs/rill-evidence/activity/`.

The four S6 dashboards (Ledger balance, Locked money, Security, Wallet activity) refresh every 6 minutes, staggered, with merge models that never drop their table; Wallets refreshes every 2 minutes and still shows a missing-table window of a few seconds (open observation). Probe: `python3 docs/rill-evidence/s6-refresh/probe.py --once` (read-only, needs the Docker Rill running).

## Reconciliation dashboard (demo, S6/T8)

A 12th Rill dashboard, **Reconciliation** (`rill/dashboards/reconciliation.yaml`), shows the wallet's own daily balance check for every operator: health (🔴 when no run completed in the last 24 hours), run history, open and resolved discrepancies with exact amounts, and a "check the checker" table that puts every wallet our Ledger balance and Wallets dashboards mark 🔴 next to the wallet's own answer. It only reads; it never starts a reconciliation run. Details: `docs/DEMO.md`, evidence: `docs/rill-evidence/reconciliation/`.

## Start the lab

    stack/lab.sh up            # wallet + postgres + redis + rabbitmq on 127.0.0.1, three throwaway caller keys, the read-only role rill_reader
    stack/lab.sh status
    uv run python stack/smoke.py
    stack/lab.sh down          # stops the lab, keeps its data (down --wipe deletes it, only on purpose)

Details, ports and the database URL for the journeys: [docs/LAB.md](docs/LAB.md).

## Run journeys

    uv run python journeys/run_all.py --category hlt,aut          # one or several categories (needs E2E_DATABASE_URL, see above)

Results go to `results/<run-id>.jsonl` (git-ignored); text evidence to each journey's `evidence/`.
Git keeps exactly one evidence file per journey, from the final clean run; the evidence files of other runs are git-ignored (`.gitignore`), a file to keep is added with `git add -f`.
Every `run_all.py` invocation, with or without `--category`, ends with the INV journey (INV-01..04 over the whole database, INV-05 over the model totals of that run's categories), reported in its own `INV:` summary line.
Scenario cards: [journeys/CATALOG.md](journeys/CATALOG.md), template [docs/SCENARIO-CARD.md](docs/SCENARIO-CARD.md). Dashboard and negative-proof evidence: [docs/rill-evidence/](docs/rill-evidence/).
The final report: [docs/REPORT.md](docs/REPORT.md).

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
