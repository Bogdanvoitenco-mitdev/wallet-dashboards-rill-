# Scenario card template

Every scenario gets one card in `journeys/CATALOG.md` **before** its code is written (decision D-W04:
Bogdan approves cards before code). `tools/check_catalog.py` checks the structure.

Rules for a card:

- Heading: `### <CAT>-<nn> <title>` (`CAT` is one of the 16 category codes in the catalogue, `nn` two digits).
- Then one two-column table `| Field | Content |` with **exactly these fields**, in this order, none empty.
- Every expected status, error code and body field cites the wallet source (file and line at the recorded wallet
  commit). A value recorded by the earlier suite is marked **(rec)** until confirmed in the code, then written as
  confirmed; one whose source is not yet known is marked **(contract)** and no value is guessed from a route name.
- `Approved by` is `PENDING` until Bogdan approves; then the approver's name as given in the decision. `Approval date` is `PENDING` or `YYYY-MM-DD`.
  A card with `PENDING` may not be coded (`check_catalog.py --require-approved` fails on it).

| Field | Content |
| --- | --- |
| ID and title | `<CAT>-<nn> <one line>` |
| Priority | P1 (money can be wrong), P2 (operation or admin), P3 (read-only) |
| Preconditions | wallet settings, currency, provider credential, starting balance |
| Caller | `matrix-api`, `matrix-payment`, `matrix-games`, or a signed provider |
| Input | method, path, headers, exact body |
| Expected response | exact status, exact error code or body fields, replay header |
| Expected state | balance after; transaction rows added (type, amount, before, after); database row |
| Must not happen | what stays unchanged on a refusal |
| Verification | which of: API read-back, ledger, database, global invariants |
| Source of the expected value | wallet contract file and section, or wallet code (file:line) |
| Dashboard signal | which dashboard shows it and what value means healthy |
| Approved by | `PENDING` or the approver's name, with the decision reference |
| Approval date | `PENDING` or `YYYY-MM-DD` |

## Worked example

### MNY-02 Deposit replay does not credit twice

| Field | Content |
| --- | --- |
| ID and title | MNY-02 Deposit replay does not credit twice |
| Priority | P1 |
| Preconditions | wallet exists with balance 0, currency USDT available |
| Caller | `matrix-payment` |
| Input | `POST /api/v1/wallets/{user}/credit`, amount `200.00`, currency `USDT`, `Idempotency-Key: K`; the same request again; then key `K` with amount `999.00` |
| Expected response | first 200; second 200 with `x-idempotent-replayed: true`; third 409 `idempotency_replay_conflict` |
| Expected state | balance 200 after all three; exactly one `credit 200` row, 0 -> 200 |
| Must not happen | a second credit row; balance 400 or 1199 |
| Verification | API read-back, ledger, database row equal to `200 x 10^18` |
| Source of the expected value | recorded 2026-11-16 by the earlier suite; confirm in `authentication/idempotency.ex` |
| Dashboard signal | Wallet invariants: 0 violations; E2E runs: MNY-02 PASS |
| Approved by | PENDING |
| Approval date | PENDING |

(The worked example is an illustration from the design, not a catalogue card; it is not checked.)
