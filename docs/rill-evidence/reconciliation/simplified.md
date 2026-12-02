# Daily balance check: old and new structure

## Structure
| Old | New |
|---|---|
| Legend (5 bullets, technical) | Legend: "What this page shows" + 4 bullets |
| 8 KPI tiles, symlog run chart, table 1 health, table 2 run history | Verdict line (a Vega text chart over two filtered queries, so it follows the Casino filter; a markdown line did not); "Is the daily check running?" (one line per casino); run history moved to the bottom |
| Tables 3a, 3b, 3c (by operator/currency, severity, root cause) | "What did the check find?": tile Open problems + "Amount still open, per currency" (exact) |
| 3d discrepancy table (severity, status, root cause, ids) | One table, most serious first: Player, Currency, Should be, Is, Difference, How serious, Days open, What happened |
| Section 4: 4 KPI tiles + explanation + table 4a (verdicts, ids) | "What did the check miss?": tile Wallets the check missed + one plain line + table Player, Currency, Ledger minus wallet, Why; the "both / only the check" counts appear as one extra line only when not zero |
| Pinned filter: Operator (id) | Pinned filter: Casino |
| Section numbers 1, 2, 3a-3d, 4, 4a | Headings are the questions |

## Label mapping
Operator -> Casino; Discrepancy -> Problem; Divergent -> Doesn't add up; Open/Resolved discrepancy -> Open/Closed problem; Operator `de0de0de-...` -> Demo casino; `115ae229-...` -> Wallet test data (labels only, defined in the metrics views `recon_*_metrics`, the model columns are unchanged); Severity emergency / critical / warning (and info) -> 🔴 Urgent / 🟠 Important / ⚪ Minor ("1 ·", "2 ·", "3 ·" in front only sort the most serious first); User -> Player; Expected / Actual -> Should be / Is; seen by us, not seen by the wallet check -> Wallets the check missed; 24 hour rule text -> "🔴 No check in the last 24 hours" / "⚪ Last check: <time> UTC".

## Numbers
Unchanged data and models (no change to the refresh of the check model). `compare_reconciliation.py` checks all earlier numbers plus the new verdict line, the extra line, the casino labels, the daily-check text, How serious, What happened, the amount tile under 9 filter paths and the plain Why of every missed wallet against independent SQL: 548 numbers 0 different on the demo database, 593 on the scratch copy (`recon_scratch.sh`, which shows the 🔴 verdict, the extra line and resolved problems).

Correction round: the verdict line used to ignore the Casino filter (a markdown template does not receive the canvas filter); it is now a chart. The run history lost its "Skipped" column (technical word).
