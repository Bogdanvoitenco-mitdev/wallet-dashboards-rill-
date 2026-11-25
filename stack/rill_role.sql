-- Read-only reporting role for Rill (S3/T2). Idempotent: safe on a fresh database and over existing data.
-- Run by `stack/lab.sh up` (and `stack/lab.sh rill-role`) as the database owner, after the wallet has migrated.
-- BYPASSRLS: the wallet forces row-level security (policies keyed on app.* session settings) on its money tables, so a role without it reads
-- 0 rows; the role stays read-only (default_transaction_read_only = on and SELECT-only grants), so bypassing the row filter cannot change data.
-- The caller puts `\set pw '<password>'` before this file; the password never appears in this repository.
SELECT format('CREATE ROLE rill_reader LOGIN PASSWORD %L', :'pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rill_reader') \gexec
SELECT format('ALTER ROLE rill_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS PASSWORD %L', :'pw') \gexec
ALTER ROLE rill_reader SET default_transaction_read_only = on;
SELECT format('GRANT CONNECT ON DATABASE %I TO rill_reader', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO rill_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO rill_reader;
-- tables the wallet's migrations add later (they are created by the owner running this script)
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO rill_reader;
