# Negative proofs (S3/T4)

`tools/negative_proofs.sh` (exit 0 only when both proofs are observed and the scratch database is gone). Last run: see `negative-proofs.log`.

1. **A forced failure shows FAIL in E2E runs.** `journeys/hlt/01-health/journey.py --force-fail 1` exits 1 and writes one FAIL row of category HLT
   (`HLT-01.1 ... forced failure (--force-fail 1)`; category HLT, so the dashboards' `category <> 'ZZZ'` filter keeps it). The run goes to a temporary
   results directory and a temporary Rill project with the real `e2e_runs` definitions (copied from `rill/`) reads it next to a copy of the clean run:
   `proof1-e2e-runs-latest.csv` shows the forced run as the latest run with `latest_run_fail` 1, `proof1-e2e-runs-fail-rows.csv` and `proof1-forced-fail-row.csv` the row.
   The repository's `results/` is never touched (the script checks the file count), so the clean run stays the latest run of the real dashboards.
2. **One unbalanced journal in a scratch copy shows one violation in Wallet invariants.** The lab database is only read (`pg_dump` of the schema and of the tables
   the invariants and models use) into a new scratch database; one journal (debit 100, credit 99) is inserted into the scratch copy only. A temporary Rill project with the
   real `wallet_invariants` definitions and a connector (role `rill_reader`) pointed at the scratch database shows `unexpected_violations` 1, the INV-04 line
   "journal with unequal debit and credit totals" 1 (`proof2-*.csv`); the same model SQL gives 0 on the scratch copy before the insert (log). The scratch database is
   dropped and its absence checked; `lab-counts-before-after.csv`: lab row counts equal, and the lab holds no journal with the proof's idempotency key.

The temporary projects (with a copy of the git-ignored `rill/.env`) live in a temp directory removed on exit; only the Rill processes the script started are stopped, by PID.

Safety of the script itself (`tools/negative_proofs.sh --selftest`, throwaway scratch names, no lab data touched):
the scratch name is `e2e_scratch_<pid>_<random>`; ownership is claimed before the `CREATE DATABASE` runs, and only for a name that did not exist a moment earlier, so a signal that lands during or right after a successful CREATE still ends in the DROP, while a name that already existed (failed CREATE) is never claimed and its database and data are left alone; TERM, INT and HUP run the same cleanup through the EXIT trap and exit non-zero (143, 130, 129),
removing the scratch database, the Rill process the script started and the temporary copy of `.env`. The self-test proves each of these, including TERM and INT delivered between the CREATE and the recording of its result.
