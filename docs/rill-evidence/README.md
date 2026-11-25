# Rill dashboard evidence (S3/T3, re-captured in S4/T4)

Exports (CSV) of the six dashboards after the full run `20261125T124115Z-edb26c` (`uv run python journeys/run_all.py`, exit 0, GPL 500 rounds,
1422 PASS, 24 KNOWN, 0 FAIL, wallet commit `bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29`). Screenshots were not made (no browser in the run).

Reproduce: start Rill with `stack/rill.sh up` (localhost only, docs/RILL.md; the capture reads the Docker Rill on 9009), wait for its refresh (up to 5 minutes after the run), then `uv run python docs/rill-evidence/capture.py <run_id>` and `uv run python tools/check_dashboards.py`. Every CSV has the columns `run_id`, `snapshot_at` (UTC export time) and `scope`:

- `latest run`: rows of that run only; `run window`: lab events created from the run start to its last recorded check (`in_latest_run` in the models);
- `whole history`: everything in the lab or in `results/` (earlier runs and tests included), never a per-run value;
- `whole database snapshot`: the Wallet invariants read, taken after the run.

The comparison files state `equal` / `UNEQUAL` per line. Rows of the negative-proof category `ZZZ` are filtered out of every dashboard. The lab models are
re-read every 5 minutes, or at once with `--reset`. Money is `numeric(38,18)` (exact 1e-18 multiplication, no float): sums are exact.

| Dashboard | Healthy means | Value seen | Files |
| --- | --- | --- | --- |
| E2E runs | latest run: 0 FAIL | `latest_run_fail` 0 of 1446 checks, latest run id shown; 24 KNOWN listed (`fail_count` in `1-e2e-runs-history` is earlier runs) | `1-e2e-runs-*.csv` |
| Coverage | every P1 category covered | `p1_not_covered` 0; 57 scenarios (CBK-06 added in S4): 49 covered, 8 blocked (blocker cited), 0 not covered; 8 second-pass categories contract pending | `2-coverage-*.csv` |
| Wallet invariants | all 0, except confirmed KNOWN gaps | `unexpected_violations` 0; `known_gap_violations` 383 (INV-02/INV-03 rows with a confirmed cause); INV-02/INV-03 rows are split with the INV journey's cause predicates (`cause02`, `cause03`), a row without a confirmed cause counts as unexpected. Probe on literal data (SELECT only as `rill_reader`): `probe_invariants.py` -> `3-wallet-invariants-probe.txt` (plain mismatch and chain break are unexpected; bet_limit_change and r2_settle are known) | `3-wallet-invariants-*` |
| Money flow | matches the journeys that ran | run window vs the journeys' model totals (D, S, W, F, X per category): equal for CBK, GPL, WAL, WDR and MNY S/W/F/X; MNY D is UNEQUAL by exactly 1.1234567, the KNOWN MNY-07 credit (INV-05 KNOWN) | `4-money-flow-*.csv` |
| Gameplay | matches the GPL and CBK runs | run window bets, wins, refunds and rollbacks equal the GPL and CBK models; the GPL-02 simulation wallet's bet, win and refund events equal its own journal counts (500 rounds) | `5-gameplay-*.csv` |
| Refusals | the run adds 6 security events: CBK-04 b to f (5, `journeys/CATALOG.md`, approved card) and CBK-06 (1, approved card, S4/ANSWER-2) | expected 6 (a constant from the two approved cards, checked against the catalogue text by `capture.py`; never counted from passing checks), observed 6 (1 `provider_rejected` + 5 `signature_rejected`), equal; the 6 refusal assertions (CBK-04 b-f, CBK-06) are checked separately (all must exist and PASS; `capture.py --selftest` proves five refusals plus one failed assertion is UNEQUAL); the 2 key events (`key_registered`, `key_deactivated`) of the provider setup are shown separately; the AUT journey adds HTTP refusals only and asserts no security event; WDR-02's 403 signal and WDR-13's authorization refusal are shown from the E2E runs result rows (`6-refusals-wdr-403-from-e2e-runs.csv`), not from Refusals | `6-refusals-*.csv` |

**Reading the dashboards (S4/T4 finding, three honest notes).** (1) The lab models are re-read every 5 minutes, so "in the latest run" measures of Money flow, Gameplay and Refusals show 0 for a run that started after the last re-read until the next one (up to about 5 minutes; during a loop of short runs the latest run is always newer than the snapshot). (2) During a re-read (a few seconds every 5 minutes) a dashboard query can fail and show an empty value; reload. (3) The E2E runs and Coverage dashboards are views over `results/*.jsonl`; until S4/T4 Rill never refreshed them when a result file appeared and the browser's metrics queries kept answering from Rill's query cache (the old latest run for over an hour in the Kimi read, while `rill query` and these exports were fresh). `rill/models/results.yaml` now refreshes every minute (`run_in_dev: true`), so a new run shows within about a minute without a restart; and E2E runs, Money flow, Gameplay and Refusals open on All time (`defaults: time_range: inf`) instead of the built-in "Last 6 Hours" (details: docs/RILL.md).

No token, key or password is in these files.
