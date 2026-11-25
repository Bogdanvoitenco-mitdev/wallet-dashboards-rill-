# Read-only role for Rill (`rill_reader`)

- `stack/lab.sh up` (and `stack/lab.sh rill-role` alone) runs `stack/rill_role.sql` as the database owner after the wallet is healthy.
  It is idempotent: it works on a fresh database and over existing lab data (init scripts do not rerun on an existing volume).
- The role has `LOGIN`, `default_transaction_read_only = on`, SELECT-only grants (also on tables added later) and `BYPASSRLS`
  (the wallet forces row-level security on its money tables; without the bypass the role reads 0 rows).
- Password: `$RILL_READER_PASSWORD`, else the git-ignored `stack/keys/rill_reader.pw` (generated once, mode 0600).
  The script also writes it to the git-ignored `rill/.env` (`connector.postgres.password`) for the Rill connector `rill/connectors/postgres.yaml`.
  It travels on stdin only and is never committed.
- Proof: `E2E_DATABASE_URL=... uv run python tools/check_readonly_role.py` prints the exact PostgreSQL error of every refused write.
- Restart without losing data: `stack/lab.sh down` then `stack/lab.sh up` (never `down --wipe`).
- Money in the `rill/models/lab_*.yaml` models is `numeric(38,18)` in whole currency units (the wallet stores integers x 10^18), never float.
