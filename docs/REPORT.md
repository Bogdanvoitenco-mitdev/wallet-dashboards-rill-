# Wallet e2e: final report (S3/T5)

Wallet under test: `qa-wallet-e2e-lab` worktree, commit `bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29` (clean checkout, no `-dirty`). Harness branch `qa/s3-rill-final-run`.
Everything here ran on localhost against a lab or clean-run stack built from that checkout; the wallet was only run, never edited.

## 1. Result in one table

Two consecutive clean runs (`stack/clean_run.sh`, fresh database each time, GPL simulation 500 rounds) gave exactly the same counts:

| Run | Category counts |
| --- | --- |
| `20261125T082738Z-14ffd6` (clean run 1) | AUT 74 PASS, CBK 137 PASS + 1 KNOWN, GPL 285 PASS + 9 KNOWN, HLT 11 PASS, MNY 256 PASS + 9 KNOWN, WAL 98 PASS, WDR 536 PASS, INV 11 PASS + 4 KNOWN; total PASS 1408, KNOWN 23, FIXED 0, FAIL 0, NOTE 11 |
| `20261125T082935Z-6b2605` (clean run 2, the evidence run) | identical (`diff` of the two `results/clean-run-*.counts` files is empty). A first pair of clean runs made before the journeys lost their built-in `WALLET_DIR` default (`20261125T081120Z-7ef040`, `20261125T081329Z-e624d0`) gave the same counts |
| lab run `20261125T072741Z-05796a` (lab database with history) | identical category counts |

0 FAIL everywhere. The KNOWN rows are the confirmed defects and their consequences (section 3). The category counts on a fresh database equal the lab's; what differs is the
size of the INV-02/INV-03 violation lists (fresh: 3 and 4 violating rows; lab with history: 92 and 214 at the same run), because those lists grow with every run (`bet_limit_change` events and R2 settles), which is why
the checks never pin a count.

**RESOLVED in S4/T3 (ANSWER-2, owner decision "C", 2026-11-25): the intermittent FAIL in CBK-04.** In a verification run (`20261125T083643Z-f93733`, not part of the evidence set) `CBK-04 34 after (e): API wallet balance 100 -- HTTP 400 real=None`
failed: a wallet read right after the refused callback (e) answered 400 instead of 200 (the ledger and database checks of the same step passed). That run's FAIL row stays FAIL in its own results.

- **Diagnosis:** diagnostics were added to CBK-04 (on a non-200 wallet read: body, headers, HTTP version, the connection of this and of the previous request); the FAIL was caught once in 46 `--category cbk` runs (`20261125T110239Z-ed6944`: HTTP 400, empty body).
  The wallet log at each failure holds `Bandit.HTTPError Request line HTTP error: "flate\r\n"` after the `Sent 401` of the refused callback (Bandit 1.14.1). Reproduced outside the journey: when the body of a refused callback follows its headers in a separate write (what httpx/h11 does),
  the wallet answers 401 from the headers alone, does not read the body and keeps the connection open, so the next request on that connection answers `400 Bad Request` with an empty body (raw socket: 300 of 300; headers and body in one write: 0 of 300; httpx: a few percent, about 1 in 46 journey runs). **Cause: the wallet's HTTP server, not the check.**
- **Resolution: the harness isolates refused callbacks; the wallet defect is recorded as CBK-06 KNOWN.** CBK-04 sends each refused callback (a) to (f) through its own throwaway connection, so the wallet reads that follow never share a connection with an unread refused body; no assertion of CBK-04 changed.
  30 consecutive `--category cbk` runs afterwards: 0 FAIL, identical counts (CBK 151 PASS + 2 KNOWN). The new approved card **CBK-06** (Bogdan Voitenco, 2026-11-25) tests the defect deterministically (raw socket, one keep-alive connection, two writes): KNOWN only for exactly 401 followed by a 400 with an empty body on the same connection,
  FIXED when the read answers 200 or the connection is closed cleanly, FAIL for anything else.
- **Counts with CBK-06 (S4/T3):** two consecutive full runs `20261125T113526Z-1b2e9e` and `20261125T113715Z-c781c8` (GPL 500 rounds): 1422 PASS, 24 KNOWN (23 + CBK-06), 0 FAIL, 0 FIXED, 11 NOTE, both. The 1408 / 23 counts of the sections above are the S3 evidence run; the tracked evidence set (one file per journey) is now the S4 run `20261125T124115Z-edb26c` (1422 PASS, 24 KNOWN, 0 FAIL; the dashboard evidence in `docs/rill-evidence/` is from the same run).

Lab protection (D-W35): each clean run stopped the lab with `stack/lab.sh down` (no `--wipe`), built its own project `wallet-e2e-clean-<pid>-<random>` with its own volume, removed that project's containers, volume and image
and started the lab again. Lab row counts before and after were equal both times: wallets 2103, transaction_events 115003, ledger_journals 114974, ledger_postings 230040, ledger_accounts 5337,
wallet_source_cash_sessions 419, security_events 398. `stack/clean_run.sh --selftest` proves the restore discipline on stubs (normal run, TERM, INT, failed build, no lab).

## 2. Coverage per category

From the catalogue export (`tools/export_catalog.py`) and the latest results; the Coverage dashboard shows the same (`docs/rill-evidence/2-coverage-*.csv`). 56 cards: 48 covered, 8 blocked, 0 not covered; every P1 category is covered (S4/T3 added CBK-06, now 57 cards and 49 covered; the Coverage dashboard shows it once `rill/data/catalog_cards.csv` is re-exported).

| Category | Priority | Cards | Covered | Blocked | Notes |
| --- | --- | --- | --- | --- | --- |
| HLT | P3 | 2 | 2 | 0 | foundation journey |
| AUT | P1 | 10 | 10 | 0 | |
| WAL | P1 | 5 | 5 | 0 | |
| MNY | P1 | 8 | 7 | 1 | MNY-06 positive path blocked (section 4); MNY-07 KNOWN |
| GPL | P1 | 7 | 7 | 0 | GPL-07 KNOWN; GPL-02 simulation 500 rounds |
| CBK | P1 | 6 | 6 | 0 | CBK-05 KNOWN; CBK-06 KNOWN (S4/T3) |
| WDR | P1 | 14 | 7 | 7 | WDR-05..10 and WDR-12 blocked (section 4) |
| INV | P1 | 5 | 5 | 0 | INV-02, INV-03, INV-05 KNOWN |

"Covered" means the card's journey ran in the latest run with check rows and no FAIL. A blocked card still has its reachable refusals tested (its journey passes) but the positive path cannot be exercised through the wallet's API.

## 3. Confirmed wallet defects (for the wallet owner)

All confirmed by Bogdan Voitenco on 2026-11-24 (central session; CBK-06 on 2026-11-25) and recorded as KNOWN with that reference (design rule 7, D-W19). They show FIXED once the wallet is corrected, and FAIL for any observation that is not exactly the confirmed signature (S3/T0, section 8).
Evidence files are the S4 run's (S4/T4, the same run as `docs/rill-evidence/`), `journeys/<category>/<journey>/evidence/20261125T124115Z-edb26c.md`.

| ID | Defect | Signature observed | Evidence | Confirmation |
| --- | --- | --- | --- | --- |
| MNY-07 | the wallet accepts a USDT amount with 7 decimals although the currency catalogue gives USDT 6 | credit `1.1234567` answers HTTP 200 and is stored as exactly 1123456700000000000 in API, ledger and database | `journeys/mny/01-money-movement/evidence/20261125T124115Z-edb26c.md` (9 KNOWN rows, `MNY-07 5..13`) | `control/s2/ANSWER-2.md` |
| GPL-07 | seamless gameplay bets, wins and refunds do not update `total_wagered` / `total_won` | both stay exactly 0 in API and database while balances and ledger are right | `journeys/gpl/01-sessions/evidence/20261125T124115Z-edb26c.md` (9 KNOWN rows) | `control/s2/ANSWER-3.md` |
| CBK-05 | a signed provider rollback restores the balance and writes the `reverse` row, but no ledger journal for it | bet and rollback HTTP 200, balances 90 then 100, reverse row present, no reverse journal | `journeys/cbk/01-callbacks/evidence/20261125T124115Z-edb26c.md` (`CBK-05 18`, 1 of the file's 2 KNOWN rows; the other is CBK-06) | `control/s2/ANSWER-4.md` |
| CBK-06 | a refused callback leaves its keep-alive connection unusable: the wallet (Bandit 1.14.1) answers the 401 from the headers alone, does not read the request body and does not close the connection, so the next valid request on it answers 400 with an empty body | `POST /api/wallet/bet` with `x-provider-signature: not-base64!` (headers and body in two writes) answers 401 `INVALID_SIGNATURE_ENCODING`; the next valid `GET` wallet read on the same connection answers 400, empty body; wallet log `Bandit.HTTPError Request line HTTP error` after `Sent 401`; probe 300 of 300 | `journeys/cbk/01-callbacks/evidence/20261125T124115Z-edb26c.md` (row `CBK-06 15`, 1 of the file's 2 KNOWN rows) | `control/s4/ANSWER-2.md` |
| INV-02, INV-03 | wallet behaviour against the design's literal invariants: `bet_limit_change` events carry limit values in the balance columns, and an R2 withdrawal settle moves `real_balance` with no event row | violating rows all have a confirmed cause; any row without one is a FAIL | `journeys/inv/01-invariants/evidence/20261125T124115Z-edb26c.md` | `control/s2/ANSWER-6.md`: the owner decides whether the wallet or the invariant changes |
| INV-05 | follows MNY-07: per wallet `D - balance` differs from `S - W - F + X + T` by exactly the 1.1234567 the wallet wrongly accepted | KNOWN only for the MNY-07 wallet and exactly that difference | same INV evidence file (INV-05 5 and 6) | `control/s2/ANSWER-2.md`, `ANSWER-6.md` |

## 4. BLOCKED cards and docs-vs-code notes

Blocked (no path through the wallet's API reaches the positive case; the refusals are tested):

| Card | What is blocked | Blocker |
| --- | --- | --- |
| MNY-06 | release of locked funds, release of more than locked | no HTTP path creates a lock that `/release` can release; the only HTTP lock is the R2 hold and the legacy release does not own it |
| WDR-05 to WDR-10 | admin approve, reject with reason, hold, assign; player cancel; withdrawal debit consuming a legacy lock | no HTTP or RabbitMQ path creates a legacy withdrawals row (legacy requests disabled) |
| WDR-12 | release outcome with data | the guarantee release is off by default (`WALLET_WITHDRAWAL_DISPATCH_FENCE_RELEASE_ENABLED`) and needs a reserve older than 2 hours |

Docs-vs-code notes for the owners (full table with sources: `journeys/CATALOG.md`, "Docs vs code notes"): the withdrawal command kinds documented as not routed are routed; the R2 reserve switch defaults to true although the config says every switch defaults off;
reject without a reason is 404 `withdrawal_not_found` (the reason is checked after the row), not 422; the legacy admin actions have no creator of legacy rows; the transaction-model document promises one transaction for wallet, ledger and audit but the
reversal saga writes no journal (CBK-05); the design's INV-02/INV-03/INV-05 wording needs the amendments above; the other tenant's transaction list answers 200 and empty (WAL-02); a callback replay conflict is HTTP 200 with an error body (CBK-03);
USDT is documented with 6 decimals but one scale of 18 is used and no code compares an amount with `decimals` (MNY-07).

## 5. Card amendment WDR-14 (e)

The approved card WDR-14 input (e) was amended by Bogdan Voitenco on 2026-11-24 (`control/s2/ANSWER-10.md`, D-W04): (e) uses a fresh idempotency key `V4`; with the key `V1` the idempotency layer answers 409 `idempotency_replay_conflict` first, which is correct wallet behaviour.
The expected response of (e), 422 `VALIDATION_FAILED`, is unchanged. No other approved card was changed.

## 6. Not covered, and why

The second-pass categories have no cards or journeys yet (their contracts are to be reviewed first; the Coverage dashboard shows them as "contract pending"): CUR (P2, currency controls), IGF (P2, iGameForge ingress), PRV (P2, provider credentials),
SWP (P2, swaps), FXR (P2, FX), DEP (P2, deposit receipts), REC (P3, reconciliation), OBS (P3, callback metrics and alerts). Also not covered: the blocked positive paths of section 4; the 503 `degraded` health path (needs a broken dependency);
and, for a real environment, anything beyond localhost (journey rule 10).

## 7. Simulation depth

Every S3 run used the GPL-02 simulation with 500 rounds (decision D-W32). The deeper S2 result is cited, not repeated: S2 final R01, seed 20261128, **5000 rounds, 8281 responses compared with the model, 0 mismatches**, on commit `e674566`
(`control/s2/FINAL-combined-sim5000.log`, line "PASS GPL-02 all 5000 rounds ...", exit 0 in `control/s2/FINAL-combined-exits.txt`). The 500-round runs of S3 reached 0 mismatches as well
(`journeys/gpl/02-simulation/evidence/20261125T124115Z-edb26c.md`).

## 8. Deviation D-W27 and its closure

S2 was fast-forwarded into `main` by the owner on 2026-11-24 with one final-judge finding open (`control/s2/FINAL-fast-forward-by-owner.md`): JS-01, "response, API balance, ledger and database are classified independently, so an inconsistent observation can yield mixed
KNOWN/FIXED instead of FAIL" (`journeys/mny/01-money-movement/journey.py`, FINAL R02, judge Sol; QUESTION-13). **Closed by S3/T0, commit `4fb6727`**: for MNY-07, GPL-07 and CBK-05 the journey gathers all observations of the defect and classifies
them once (`harness/evidence.py` `classify` / `known_group`): KNOWN only if every observation is the exact confirmed signature, FIXED only if every observation meets the approved card, FAIL for anything else, including any mix, any non-200 read and any other failed check of the scenario;
every row of the defect carries that one outcome. Each journey has a `--selftest` with regression probes (defect -> KNOWN, card -> FIXED, response/state mixes and non-200 reads -> FAIL); category counts did not change.

## 9. Dashboards and negative proofs

Six Rill dashboards (E2E runs, Coverage, Wallet invariants, Money flow, Gameplay, Refusals) read `results/*.jsonl` and the lab database through the read-only role `rill_reader` (write attempts are refused with the exact PostgreSQL error, `tools/check_readonly_role.py`).
Exports with run context and comparisons against the journeys' own models: `docs/rill-evidence/`. Negative proofs (`tools/negative_proofs.sh`, evidence in `docs/rill-evidence/negative-proofs/`): a run with `--force-fail` shows FAIL in E2E runs, and one unbalanced journal in a scratch copy
of the lab database shows one violation in Wallet invariants; the scratch database is removed and the lab is never written.

## 10. QC-J-07 proof: a stopped wallet makes the journeys FAIL

With only the lab wallet container stopped (`docker stop wallet-e2e-lab-s1-wallet-1`; postgres kept), `uv run python journeys/run_all.py --category hlt` with a temporary results and evidence folder (`E2E_RESULTS_DIR`, `E2E_EVIDENCE_ROOT`, so
nothing of it is in `results/` or in the evidence of the clean run) printed the lines below and **exited 1**; afterwards the wallet was started again, `/health` answered 200 and the lab row counts were equal.

    $ docker stop wallet-e2e-lab-s1-wallet-1
    $ curl --max-time 3 http://127.0.0.1:4001/health     -> no answer (000)
    $ E2E_DATABASE_URL=... E2E_RESULTS_DIR=<tmp>/results E2E_EVIDENCE_ROOT=<tmp>/ev uv run python journeys/run_all.py --category hlt
    run 20261125T083128Z-20abd6 wallet_commit bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29: 2 journeys
    FAIL journey aborted -- ConnectError: [Errno 61] Connection refused
    CATEGORY HLT: 0 PASS, 0 KNOWN, 0 FIXED, 1 FAIL
    INV: 6 PASS, 2 KNOWN, 0 FIXED, 0 FAIL
    SUMMARY run=20261125T083128Z-20abd6 wallet_commit=bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29 journeys=2 failed=1 PASS=6 FAIL=1 KNOWN=2 FIXED=0 NOTE=2
    exit code: 1
    $ docker start wallet-e2e-lab-s1-wallet-1             -> healthy; /health 200; lab counts equal before and after

## 11. WP7: reproduction by someone else

- **Fresh agent session from a fresh clone: DONE** (D-W37). A fresh agent session, given only `README.md`, ran `stack/clean_run.sh` in a clone of this repository and it exited 0. Run `20261125T084646Z-bf6166`; counts AUT 74, CBK 137 PASS + 1 KNOWN, GPL 285 + 9, HLT 11, MNY 256 + 9, WAL 98, WDR 536, INV 11 + 4; total PASS 1408, FAIL 0, KNOWN 23 (NOTE 11) - equal to this report. The script printed "lab data counts equal before and after"; the lab was stopped and restarted by the script and was healthy again.
  Honest limit: the check ran on the candidate before its commit existed, so the clone was the previous commit plus the 24 candidate files, not a clone of the final commit. Its report is `control/s3/WP7-agent-report.md`; it also asked for the two README sentences about NOTE lines and `E2E_DATABASE_URL` that were added afterwards.
- **Second person / second machine: PENDING HUMAN.** The design asks that a second person follows the guide from a fresh clone and that a second machine reaches the same counts. Neither has been done; it needs a human on another machine with their own wallet checkout (README, "Check your own wallet").

## 12. Check your own wallet (D-W34)

`WALLET_DIR` is required by `stack/lab.sh`, `stack/clean_run.sh`, `harness/settings.py` and therefore by every entry point: the built-in default path was removed from `journeys/run_all.py` and from the 12 journeys (owner decision S3 ANSWER-2, option A; nothing else in those files changed),
so `env -u WALLET_DIR uv run python journeys/run_all.py --category hlt` exits 1 at once with `SettingsError: WALLET_DIR is not set` and touches no wallet (`tests/harness/test_entrypoints.py` proves it for `run_all.py` and a journey, and that no entry point carries a hardcoded path).
The wallet commit recorded in results and evidence gets a `-dirty` suffix when the checkout has uncommitted changes (`tests/harness/test_settings.py`). `stack/clean_run.sh` points the policy command and the journeys at its own stack's API (`E2E_BASE_URL`), whatever the caller exported.
The harness tests no longer depend on the caller's environment (`tests/harness/conftest.py`): `env -u WALLET_DIR -u E2E_WALLET_COMMIT tools/check_all.sh` passes.

## 13. Evidence policy (D-W33)

Git keeps exactly one evidence file per journey, from the S4 run `20261125T124115Z-edb26c` (S4/T4; it replaced the S3 final clean run `20261125T082935Z-6b2605`, whose evidence had no CBK-06 rows); the evidence files of every other run are git-ignored (`.gitignore`), the kept ones are added with `git add -f`. `results/` is git-ignored.

## 14. Wallets dashboard (S5, beyond the design's six; D-W47..D-W50)

A 7th Rill dashboard, **Wallets** (Canvas, three levels: currency, category, operations), reads a separate demo wallet stand (compose project `wallet-e2e-demo`, tenant `de0de0de-0000-4000-8000-000000000001`, brand `demo-brand`; the lab and the six dashboards are unchanged).
Demo data came only through the wallet API (`tools/demo_seed.py`, seed 20261126); `demo/manifest.json` totals: **300 wallets** (USDT 150, USDC 80, ETH 45, MBTC 25; frozen 0, balance > 0: 143, 80, 44, 25 for USDT, USDC, ETH, MBTC) and **4891 operations**:
normal 4463, reversed 221 (refund 141, rollback 47, reverse 33), suspicious from known causes 145 (reverse without journal 80, bet limit change 36, R2 settle 24, MNY-07 precision 5), rejected 142 (R2 commands 17, refused callbacks 125), suspicious `new` 0.
The dashboard's numbers equal the manifest (61 numbers compared, 0 different: `docs/rill-evidence/wallets/manifest-vs-dashboard.md`); two fresh seeds gave equal counts.
Negative proof (`docs/rill-evidence/wallets/negative_proof.sh`): in a scratch copy of the demo database, one inserted event that breaks the balance chain shows as one `suspicious` / `new` row with the chain-break reason and its wallet id, the untouched demo database shows 0; the scratch database was removed (also after TERM and INT in the self-test) and the demo and lab row counts were equal.
Error levels (S5/T8): every operation has one level (three levels: 🔴 Mismatch = the former critical rules (healthy 0) plus the repeating wallet bugs, reverse without journal CBK-05/MNY-05 80 + MNY-07 5 on the first batch, 96 + 8 = 104 after batch 2; ⚪ OK; ℹ️ Refused; plain reasons and a What happened sentence per row, ids only in the docs), level counts in the currency table, a level · reason table and a Level column (legend + three tables); the Mismatch rules (a)..(e) are proven on a scratch copy (`docs/rill-evidence/wallets/negative_proof_levels.sh`, `negative-proof-levels.log`).
Honest limits: the wallet has no freeze route (frozen is 0), every row carries the seeding time (no 30 day spread), the wallet's own 8 dev-seed wallets (another tenant) stay in the demo database and are filtered out by tenant, and no browser was used in S5: the click-through walk-through is done by a human or the sprint orchestrator after S5. See [DEMO.md](DEMO.md).
