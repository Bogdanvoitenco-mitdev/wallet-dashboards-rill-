# SITEMAP

| Path | Purpose |
| --- | --- |
| `README.md`, `AGENTS.md`, `SITEMAP.md` | how to run, rules for AI agents, this file map |
| `stack/` | compose files layered on the wallet's own compose |
| `stack/keys/` | generated test signing keys (git-ignored) |
| `harness/` | small library used by every journey (settings, keys, auth, client, evidence, ledger, db) |
| `journeys/` | `CATALOG.md` (every scenario card, status, not covered), `run_all.py`, and `<category>/<nn>-<slug>/` with `journey.py` and `evidence/` |
| `results/` | `<run-id>.jsonl`, one row per check (git-ignored) |
| `rill/` | Rill connectors, models, metrics, dashboards (`rill/tmp/` git-ignored) |
| `docs/` | `SCENARIO-CARD.md`, the card template |
| `.tools/` | locally downloaded tooling (git-ignored) |

Folders other than the top three files appear as later tasks create them.
