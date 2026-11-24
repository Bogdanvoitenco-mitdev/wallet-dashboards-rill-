# AGENTS.md — permanent project rules

## Journey rules

1. One standalone script per journey; it runs alone and under `run_all.py`.
2. Test data is created through the API under a prefix `e2e_<journey>_` with a fresh id per run. The wallet's history is append-only, so there is no teardown.
3. Every step is one `ev.check("<n> <what>", <condition>, <observed>)`. The condition pins the exact HTTP status **and** the exact error code, never "any 4xx".
4. Every money step is verified beyond the response: balance read-back, then the transaction list, then the database row.
5. Every refusal is followed by a check that nothing moved.
6. A misconfigured wallet fails the journey. Nothing is skipped silently.
7. A confirmed wallet defect is recorded as `KNOWN`: it does not fail the run and shows as `FIXED` once the wallet is corrected.
8. A crash is recorded as `FAIL journey aborted`; the script exits 1 on any failure.
9. No token, private key or password appears in evidence or results.
10. Journeys only ever target the lab or clean-run wallet.

## Project rules

- Money is `Decimal` everywhere. Never `float`.
- No secrets in evidence, results, logs or Git: tokens, private keys, passwords. Generated keys live in `stack/keys/` (git-ignored).
- Lab-only targets: base URL and database come from the environment, with no default database; the database is always named explicitly and read-only.
- Never weaken, skip, rename away, move or delete a check or test to make anything pass.
- The harness never imports a journey; journeys import the harness.
- The wallet repository is read and built, never edited.
- Sprint-only instructions live in `CLAUDE.local.md` / `AGENTS.override.md` (git-ignored, not tracked).
