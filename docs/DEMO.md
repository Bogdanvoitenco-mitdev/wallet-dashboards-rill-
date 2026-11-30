# Demo wallet stand and the Wallets dashboard (S5)

A second wallet stand next to the lab, for demo data only, and the Rill dashboard **Wallets** over it. Same `WALLET_DIR` checkout as the lab (required, read and built only),
compose project `wallet-e2e-demo`, overlay `stack/compose.demo.yml`. `stack/demo.sh` never touches the lab (`wallet-e2e-lab-s1`). Demo data is created ONLY through the wallet API.

| What | Value |
| --- | --- |
| Ports (all `127.0.0.1`) | wallet 4002, metrics 9569, postgres 5434, redis 6381, rabbitmq 5674 / 15674 (the lab uses 4001, 5433, 6380, 5673 / 15673) |
| Scope | tenant `de0de0de-0000-4000-8000-000000000001` (override `DEMO_TENANT`), brand `demo-brand` |
| Ids | users and players `demo_user_NNNN` (4 digits; an appended batch N starts at `1000 * (N - 1) + 1`) |
| Keys | `stack/keys-demo/` (git-ignored): own throwaway caller keys, trust list, `rill_reader.pw`; the provider key of the seeded callbacks lives in memory for one run |
| Database | `casino_wallet_prod` in the demo postgres. The wallet's own dev seeds (8 wallets of tenant `115ae229-...`, one frozen, one SOL) are also there: they are not demo data and are filtered out of every model and number |
| Provider scope | `stack/compose.demo.yml` declares one provider (`demo-provider`, direct) for the demo tenant, so signed callbacks work |
| Gameplay policy | `up` publishes version 1 (USDT); the seeder publishes version 2 (USDT, USDC, ETH, MBTC for game `demo-game-1`, provider `demo-provider`) through the demo RabbitMQ, the wallet's own policy channel |

**The tenant is a UUID, not `demo-tenant`.** The wallet's `ref_players.tenant_id` is a UUID column: with the string `demo-tenant` the gameplay read `gameplay-sources` answered `400 {"error":"Bad Request"}`
(a UUID answers 200). Decided in S5 (ANSWER-1, Q1a A): the fixed, clearly fake UUID above is the demo tenant.

## Commands

    export WALLET_DIR=<wallet checkout>
    stack/demo.sh up          # keys if missing, build, start, publish policy v1, create the read-only role rill_reader
    stack/demo.sh seed        # tools/demo_seed.py: the demo data through the wallet API (about 5 minutes), then it compares itself with demo/manifest.json
    stack/demo.sh status      # containers, ports (fails if one is not on 127.0.0.1), /health
    stack/demo.sh seed --verify-only   # read-only: the database against the manifests (whole tenant)
    stack/demo.sh down        # removes the containers, KEEPS the data volume wallet-e2e-demo_pgdata
    stack/demo.sh rill-role   # recreate the role and rewrite rill/.env (both connectors)

**Wipe rules.** `stack/demo.sh down --wipe` deletes the demo project's data volume (and only that; never the lab's). Run it only on an explicit decision of the owner: it is the only way to get a fresh stand,
and `seed` refuses a stand that already holds demo data (`--append --batch N` adds a separate batch with other users and keys). Two fresh seeds of the same seed give identical counts (checked in S5).

## The demo data and its manifest

`tools/demo_seed.py` builds a seeded plan (fixed seed 20261126, scale 0.24: 5383 requests), sends it, and counts a step only when the wallet answered as planned. It refuses any target that is not the demo stand
(base URL, tenant, brand, RabbitMQ API, keys folder, and the database URL judged by its effective connection parameters: host 127.0.0.1, port 5434, role `rill_reader`).
`demo/manifest.json` records what it did: **300 wallets** (USDT 150, USDC 80, ETH 45, MBTC 25) and **4891 operations** (money events, R2 withdrawal commands, refused callbacks): normal 4463, reversed 221 (refund 141, rollback 47, reverse 33),
suspicious from known causes 145 (reverse without journal 80, bet limit change 36, R2 settle 24, MNY-07 precision 5), rejected 142 (R2 commands 17, refused callbacks 125), suspicious `new` 0. `classification` in the manifest defines every category.
The mix goes through real routes: deposits, debits, 110 gameplay sessions with bets, wins and refunds, signed provider callbacks (bet, win, rollback), bet limit changes, R2 withdrawals (reserve, settle, release), API reversals and refusals.

API limits, stated honestly: **no wallet can be frozen through the API** (no route), so frozen is 0 for the demo tenant (the column stays); **all rows carry the seeding time** (the wallet stamps server time), there is no 30 day spread;
refusals the wallet does not record (a debit above the balance, a bad amount) leave no row and are only in the manifest's `api_only_refusals`.

## Read-only role and Rill connector

`stack/rill_role.sql` (same as the lab): `rill_reader`, SELECT only, `default_transaction_read_only = on`, BYPASSRLS. Connector `rill/connectors/postgres_demo.yaml` (host `127.0.0.1`, port 5434, password from the git-ignored `rill/.env`, key `connector.postgres_demo.password`),
so host `.tools/rill validate rill` exits 0. The Docker Rill gets `stack/rill-postgres-demo.yaml` (host `host.docker.internal`) mounted over it by `stack/rill.sh`, like `stack/rill-postgres.yaml` for the lab.
`stack/lab.sh up` rewrites `rill/.env` with the lab line only: run `stack/demo.sh rill-role` after it. The Docker Rill sees NEW files by itself; it did not notice file deletions (docs/RILL.md).

## The Wallets dashboard

`rill/dashboards/wallets.yaml` (Canvas) over the metrics view `rill/metrics/wallets_metrics.yaml` and the models `rill/models/wallets_*.yaml`, all demo-only (tenant and brand filter in every SELECT, the demo connector only, exact `numeric(38,18)`, refreshed every 2 minutes).
Open http://localhost:9009 -> Wallets (start Rill with `stack/rill.sh up`). **Read it in three levels:**

1. **Currency** table: per currency active wallets, frozen, wallets with balance > 0, the exact balance sum (text, as stored, trailing zeros trimmed), operations, suspicious, rejected. Refused callbacks carry no currency and sit under `-`. Click a currency.
2. **Category** table: the first column is the clickable key `category · detail` (for example `suspicious · r2_settle`, `suspicious · mny07_precision`, `reversed · refund`, `rejected · insufficient_funds`, `normal`; a suspicious row with no confirmed cause is `suspicious · new · none`, and one that also has a known cause is `suspicious · new · <cause>`, so it never shares a key with the plain known-cause row); click it to list exactly that row. An operation can be in two categories (a reverse without a ledger journal is reversed AND suspicious). The other columns (category, sub-category, known cause) filter by that single field if you click them.
3. **Operations** table, newest first, no totals row: date, currency, category, type, exact amount, then four balance columns, each exact (no rounding: a 7-decimal MNY-07 credit shows its 7 decimals): **Real balance before / after**, **Locked before / after** (available = real - locked, not shown), then user, player, wallet id, tenant, brand, reason, error code, operation id. real = available + locked. Event rows: real is the stored event balance; locked (the player's R2 holds from the ledger, up to the event time) is CALCULATED; it is empty for `bet_limit_change` rows (the stored values are limit values, shown in the Limit column). R2 rows: locked is CALCULATED from the held postings of the player (before / after the command), real = available (the receipt value) + locked is CALCULATED; so a settle reads real 4901 -> 4700.75, locked 200.25 -> 0 (demo_user_0010; available stays 4700.75). Rejected R2 commands and refused callbacks have none of these. The Wallets models re-read the demo database every 2 minutes (`refresh: every: 2m`, `run_in_dev: true`, as the lab models), so data written through the API appears within about 2 minutes; level 3 refreshes a few seconds after a click.

### Error levels (S5/T8, D-W64/D-W65/D-W68..D-W70; level names S5/T10, D-W80)

The canvas is a **legend** (what the three levels and the Real/Locked balances mean, and that the data refreshes every 2 minutes) and exactly **three tables**: 1. Currency, 2. Level · reason, 3. Operations. No KPI row and no "Problem wallets" table (D-W70): table 1 carries the level counts as emoji columns (🔴 Mismatch, ℹ️ Refused, ⚪ OK). To look at one wallet, add the "+" filter on User id or Wallet id.
Every operation has exactly ONE of three levels (also the Level column of table 3). The canvas shows plain words only, never bug ids:
**🔴 Mismatch** (the money does not add up; plain reasons: Money missing between operations, Wallet balance differs from last operation, Reserved more than the balance, No accounting record, Accounting record does not balance, Withdrawal changed balance by wrong amount, plus the two repeating wallet bugs below). Mapping of the reasons to the wallet defect ids (docs only, not on the canvas): *reversal/rollback without a ledger journal* = CBK-05/MNY-05 (96 rows now), *amount with more decimals than the currency allows* = MNY-07 (8 rows now); the other reasons are the former critical rules (a)..(e) and are 0 while the wallet is healthy;
**⚪ OK** (ordinary credits and debits, bet limit changes, correct R2 settle/reserve/release, refunds and reversals with a journal); **ℹ️ Refused** (the wallet rightly refused the request: insufficient funds, hold not found, wallet not found, already reserved, invalid or missing callback signature). Table 3 column **What happened** gives one plain sentence per Mismatch/Refused row, built from the row's real values (OK rows are empty).
An operation that matches several Mismatch reasons shows them together; Mismatch wins over OK and Refused; counts are one per operation (now 🔴 104, ⚪ 5,567, ℹ️ 167, total 5,838). Table 2 is **level · reason** (first column is the clickable key, one row per operation); the old category columns stay in the metrics view, so the T3..T7 numbers still compare.
Table 3 shows **Real balance before / after** and **Locked before / after** (the Available columns are removed: available = real - locked), **Level**, **Limit** (bet_limit_change rows show the new limit here and have no real or locked balance) and **What was cancelled** (reverse/rollback rows: the original type, reference and operation id from `transaction_events.metadata`; gameplay refunds carry no such key, so it is empty). Empty values are shown as empty cells, not `null`.
**Period semantics**: with a time range, a wallet counts as active when it has at least one operation in that range (not by creation date); the wallet status, the balance > 0 count and the balance sum are CURRENT (not limited by the range). All time equals the manifests.
The Level filter values are plain: `Mismatch`, `OK`, `Refused`. The chart order can stay stale after a filter is cleared until the page is reloaded (accepted, ANSWER-6 B).
The Mismatch rules are proven on a scratch copy of the demo database: `docs/rill-evidence/wallets/negative_proof_levels.sh` (one injected case per rule (a)..(e); the demo database and the lab are never written; the copy is taken only when the demo counts are stable).
After the batch 2 load the expected numbers are `demo/manifest.json` + `manifest.batch2.json` summed: `uv run python docs/rill-evidence/wallets/compare_manifest.py <manifest.batch2.json>`.

A click filters the whole canvas, so level 1 shows wallet columns of 0 while a category is selected (wallet rows have no operation category); the brand filter hides the refused callbacks (the wallet records no brand for them). Clear the filters at the top to start again.
`suspicious` / `new` means a violation without a confirmed cause (chain break, wallet balance differs from its newest event, negative or locked above real, event without journal or unbalanced journal): healthy is 0. The known causes (MNY-07, bet limit change, R2 settle, reverse without journal) are named in the reason text.
The numbers on the dashboard equal `demo/manifest.json` (61 numbers, `docs/rill-evidence/wallets/compare_manifest.py`; extra batch manifests given as arguments are summed, and the T8 level numbers are compared too).

**No browser was used in S5.** The click-through walk-through of the dashboard is done by a human or the sprint orchestrator after S5; the evidence here is read-only queries, HTTP and psql.

## Negative proof

`docs/rill-evidence/wallets/negative_proof.sh` creates a SCRATCH database in the demo postgres container (unique name `wallet_e2e_demo_scratch_<pid>_<random>`, ownership claimed before the CREATE, dropped on every exit path including TERM, INT and HUP; `--selftest` proves it),
copies the demo database into it with `pg_dump`, inserts ONE credit event whose `balance_before` is not the previous `balance_after` (plus its balanced journal), and evaluates the Wallets model's own SELECT text with psql: the copy shows exactly one `suspicious` / `new` row
("Event chain break ...") with its wallet id, the untouched demo database 0 before and after. The demo database, the lab and the running Rill are only read. Evidence: `negative-proof.log`, `negative-proof-new-row.txt`.

## The Ledger balance dashboard (S6/T1)

`rill/dashboards/ledger.yaml` (Canvas) over `rill/metrics/ledger_metrics.yaml` and the models `rill/models/ledger_data.yaml` (one PostgreSQL statement through the read-only demo connector, refreshed every 2 minutes by `cron: "*/2 * * * *"`, `run_in_dev: true`) and `ledger_rows.yaml` (materialized copy, like `wallets_rows`). Demo tenant and brand only; amounts are exact (`numeric(38,18)` whole units, trimmed text in the tables). The canvas is a legend, a tile with the mismatch counts (an explicit 0 when healthy), a chart of mismatches by reason, and four tables: 1. Currency (total debit, total credit, difference, journals, postings, mismatch and OK counts; click a currency), 2. Level · reason (click), 3. Journals and wallets (problems first; the "What happened" sentence for every 🔴 row), 4. Casino side (balance per owner type / account family / pocket / currency). Pinned filters: tenant, brand, level.

- **Journal check**: debit sum <> credit sum is 🔴 "Journal does not balance" (both sums and the difference in the sentence); a journal with no postings is 🔴 "Journal has no postings"; the rest is ⚪ OK.
- **Player money check**: the player's money in the ledger is the SUM of the player's cash-basis accounts: `asset`/`cash` (deposits, gameplay) + `liability`/`cash` (available) + `liability`/`locked` (held). The wallet source posts withdrawals (reserve, release, settle) only to the two liability pockets and clearing/revenue, never to `asset`/`cash`, so the two lanes together are the player's money; asset/cash alone fits 251 of 400 wallets and none of the 37 wallets with a settlement, the sum fits 275 and leaves 125 that are all explained. Proof, both definitions side by side: `docs/rill-evidence/ledger/player-money-proof.txt`. A difference to `wallets.real_balance` is 🔴 "Ledger balance differs from wallet balance".
- **What the demo shows today** (a real finding, not hidden or relabeled): every journal balances and every currency's difference is 0, but 125 of 400 wallets differ from the ledger, all 125 because reverse/rollback events changed the wallet balance without any ledger journal (CBK-05/MNY-05); 0 are unexplained. (No R2 settlement difference remains under this definition.)
- **Evidence** (`docs/rill-evidence/ledger/`): `compare_ledger.py` -> `side-by-side.txt` (every number of tables 1, 2 and 4 equals independent read-only SQL), `player-money-proof.sql/.txt`, `negative_proof.sh` -> `negative-proof.log` (on a SCRATCH COPY created and dropped by the script, an injected unbalanced journal, a journal without postings and a wallet difference turn 🔴 through the same model SQL; the demo database is never written).
- No browser was used; the click-through is done by a human or the sprint orchestrator.

## The Locked money dashboard (S6/T2)

`rill/dashboards/locked_money.yaml` (Canvas) over `rill/metrics/locked_metrics.yaml` and the models `rill/models/locked_data.yaml` (one PostgreSQL statement through the read-only demo connector, `cron: "*/2 * * * *"`, `run_in_dev: true`) and `locked_rows.yaml` (materialized copy). Demo tenant and brand only; amounts exact; times UTC. The canvas is a legend, a tile with the mismatch counts (explicit 0 when healthy), a chart of active locks by age, and four tables: 1. Currency (active locks and exact amount, consumed, released, expired, wallets with an active lock, mismatch and OK counts; these numbers are repeated on every row so the level filters do not change them), 2. Level · reason (click), 3. Locks and wallets newest first (with the "What happened" sentence for every 🔴 row), 4. Active locks by age (every active lock with its exact amount as text and its age bucket); the age chart shows, per age bucket and currency, the number of active locks and their EXACT total amount as text, built from three whole-number measures (whole units, first 9 decimals, last 9 decimals) that Rill adds up under the current filters and the chart's expressions join, so both the count and the total follow every filter (level, status, user, clicks); no float amount is shown anywhere. Pinned filters: tenant, brand, level, status.

- **Meaning, from the wallet source** (`transaction_runtime/lock/persistence/schema.ex`, `jobs/expired_lock_cleanup.ex`): a lock is `active`, then `released` (settled without consuming funds), `consumed` (finalised by a withdrawal approval) or `expired` (an active lock past `expires_at`, closed by a cleanup job that runs every 30 minutes). The wallet's `locked_balance` must equal the sum of its active locks. Age = time since created for an active lock, time held for a closed one.
- **Checks**: 🔴 "Lock expired but still active" (status active and `expires_at` passed; the sentence gives the lock's age and the time since expiry); 🔴 "Locked balance differs from active locks" (both values and the difference); 🔴 "More locked than the wallet has" (locked above real; both reasons are shown together when both apply); the rest ⚪ OK.
- **What the demo shows today**: 135 locks, all type `withdrawal` (29 active = 1182.25 USDT on 22 wallets, 61 consumed, 45 released, 0 expired), none has an `expires_at`; every wallet's locked balance equals its active locks and no wallet has more locked than real: 0 🔴 rows. Only USDT has locks, so table 1 has one row. Active ages: 15 locks (568.75) 1–24 h, 14 locks (613.5) over 24 h. The expired check therefore has no live example; it is proven on a scratch copy.
- **Evidence** (`docs/rill-evidence/locked_money/`): `compare_locked.py` -> `side-by-side.txt` (every number equals independent read-only SQL, also under the dashboard's filter paths), `negative_proof.sh` -> `negative-proof.log` (on a SCRATCH COPY created and dropped by the script, an expired active lock, a locked balance that differs from its locks and a wallet with more locked than real each turn 🔴 through the same model SQL; the demo database is never written).
- No browser was used; the click-through is done by a human or the sprint orchestrator.

## The Security dashboard (S6/T3)

`rill/dashboards/security.yaml` (Canvas) over `rill/metrics/security_metrics.yaml` and the models `rill/models/security_data.yaml` (one PostgreSQL statement through the read-only demo connector, `cron: "*/2 * * * *"`, `run_in_dev: true`) and `security_rows.yaml` (materialized copy). Demo tenant only (`security_events` has no brand column; the pinned filters are tenant, event type and level). The canvas is a legend, a chart of events per UTC hour by type, and three tables: 1. Event type (events, level, first and last seen; click), 2. Provider · source IP (events, refused, provider total, IP total, first and last seen of the pair, of the provider and of the IP; click), 3. Events newest first (time, type, provider, source IP, refusal reason, method, path, level and a "What happened" sentence). The totals and first/last seen columns are repeated on every row, so they do not change with the filters; the Events counts do.

- **Classification, proven from the wallet source** (`docs/rill-evidence/security/type-mapping.txt`): the wallet defines seven types: `signature_rejected`, `ip_rejected`, `provider_rejected`, `credential_rejected` -> ℹ️ Refused; `key_registered`, `key_rotated`, `key_deactivated` -> ⚪ OK; any other type -> 🔴 "Unknown security event type". The table's own CHECK allows only the seven, so the red rule has no live example (proven on a scratch copy).
- **Safety** (`docs/rill-evidence/security/details-safety.txt`, `details-safety-data.txt`): keys of `details` in the data are `reason`, `method`, `path`. Shown only: the refusal reason mapped to a fixed word list, the method (GET/POST/PUT/PATCH/DELETE) and a plain request path (else "(hidden)"); a deactivation reason is admin free text and is never shown; the raw `details` is not selected at all. Provider id is shown only for a registered provider (else "(unregistered provider #xxxxxx)", where xxxxxx is the first 6 hex digits of the md5 of the raw id, so different unknown providers stay separate rows with their own counts and first/last seen; only the id column of `provider_credentials` is read), a source IP only when it looks like an IP (else "(invalid IP #xxxxxx)"). The raw values are never shown.
- **What the demo shows today**: 286 events, all from provider `demo-provider` and source IP `172.25.0.1`: 281 `signature_rejected` (invalid signature 151, missing signature 130, all `POST /api/wallet/bet`), 3 `key_registered`, 2 `key_deactivated`; 0 🔴. All events fall in three UTC hours (26 Nov 09:00: 126, 13:00: 26, 27 Nov 08:00: 134).
- **Evidence** (`docs/rill-evidence/security/`): `compare_security.py` -> `side-by-side.txt` (every number equals independent read-only SQL, also under filter paths; the displayed text of every event row equals an independent rendering), `negative_proof.sh` -> `negative-proof.log` (on a SCRATCH COPY created and dropped by the script: an undefined event type turns 🔴, an IP refusal is Refused, injected secret-looking values never appear in the model output; the demo database is never written).
- No browser was used; the click-through is done by a human or the sprint orchestrator.
