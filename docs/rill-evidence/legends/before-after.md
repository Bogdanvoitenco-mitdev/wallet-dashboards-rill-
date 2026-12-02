# Legends before and after

Only the legend text and its row height changed. Old text first, new text second, per dashboard.

## wallets

Row height: 200px -> 150px

### Before

**Legend**
- 🔴 **Mismatch**: the data or the money does not add up. The reason says what exactly.
- ⚪ **OK**: the operation adds up.
- ℹ️ **Refused**: the wallet refused the operation (for example not enough money or an invalid callback signature).
- **Real balance**: all money on the wallet. **Locked**: the part reserved for a withdrawal.
- Data refreshes every 2 minutes.

### After

**What this page shows:** every money operation on the demo wallets, with a plain sentence for anything that looks wrong.
- Healthy: no 🔴 rows.
- 🔴 **Mismatch**: the money does not add up. ⚪ **OK**: it adds up. ℹ️ **Refused**: the wallet said no (for example not enough money).
- **Real balance** is all the money on a wallet; **locked** is the part reserved for a withdrawal.
- Updates every 2 minutes.

## ledger

Row height: 230px -> 170px

### Before

**Legend**
- This page checks that the wallet's accounting ledger adds up. Healthy: every journal has equal debits and credits, each currency's total debit equals its total credit (difference exactly 0), and every wallet's ledger balance equals its wallet balance.
- 🔴 **Mismatch**: something does not add up. The reason says what: "Journal does not balance", "Journal has no postings" or "Ledger balance differs from wallet balance".
- ⚪ **OK**: the journal or the wallet adds up.
- **Ledger balance**: all of the player's money in the ledger (cash account plus the withdrawal available and held pockets). **Wallet balance**: the real balance the wallet reports. The difference is ledger minus wallet.
- Data refreshes every 6 minutes. Known limit: a row deleted by hand in the source database stays here until the model is rebuilt from scratch (the wallet itself never deletes these rows).

### After

**What this page shows:** whether the wallet's accounting records (the ledger) add up to the money the wallets show.
- Healthy: no 🔴 rows, and in every currency the two sides of the books match (total debit = total credit, difference 0).
- 🔴 **Mismatch**: something does not add up, the reason says what. ⚪ **OK**: it adds up.
- **Ledger balance** is the player's money in the ledger, **wallet balance** is what the wallet reports; the difference is ledger minus wallet.
- Updates every 6 minutes. Rows deleted by hand in the source stay until a rebuild.

## locked_money

Row height: 280px -> 180px

### Before

**Legend**
- This page shows the money reserved ("locked") on wallets for withdrawals and other holds, how long it has been locked, and whether the wallet agrees. Healthy: no lock is past its expiry, each wallet's locked balance equals the sum of its active locks, and no wallet has more locked than it holds.
- **Status**: active (money is reserved now), consumed (finalised by an approved withdrawal), released (given back), expired (an active lock past its expiry, closed by the wallet's cleanup job).
- 🔴 **Mismatch**: something does not add up. The reason says what: "Lock expired but still active", "Locked balance differs from active locks" or "More locked than the wallet has".
- ⚪ **OK**: the lock or the wallet adds up.
- **Amounts** are exact text, never rounded. The age chart shows, per age bucket and currency, the number of active locks and their exact total amount (it follows every filter); table 4 lists every active lock with its exact amount.
- **Age**: for an active lock the time since it was created; for a closed lock how long it was held. All times are UTC.
- Data refreshes every 6 minutes. Known limit: a row deleted by hand in the source database stays here until the model is rebuilt from scratch (the wallet itself never deletes these rows).

### After

**What this page shows:** money reserved ("locked") on wallets for withdrawals, how long it has been locked, and whether the wallet agrees.
- Healthy: no 🔴 rows, and no lock is past its expiry.
- 🔴 **Mismatch**: something does not add up (a lock expired but is still active, locked money differs from the active locks, or more is locked than the wallet holds). ⚪ **OK**: it adds up.
- **Status**: active = reserved now, consumed = paid out, released = given back, expired = ran out. Times are UTC.
- Updates every 6 minutes. Rows deleted by hand in the source stay until a rebuild.

## security

Row height: 250px -> 170px

### Before

**Legend**
- This page shows what the wallet recorded about the security of its provider connections: refused requests (bad or missing signature, caller IP not allowed, unknown provider, bad credential) and key changes (registered, rotated, deactivated). A tall bar in the chart is a spike.
- ℹ️ **Refused**: the wallet correctly refused a request. A few are normal; a burst from one source IP is worth a look.
- ⚪ **OK**: a provider key was registered, rotated or deactivated.
- 🔴 **Mismatch**: an event type the wallet does not define ("Unknown security event type"). Healthy: none.
- Only safe fields are shown (type, provider, source IP, time, the refusal reason from a fixed list, the request method and path). Signatures, keys, tokens and the raw event details are never shown. Times are UTC.
- Data refreshes every 6 minutes. Known limit: a row deleted by hand in the source database stays here until the model is rebuilt from scratch (the wallet itself never deletes these rows).

### After

**What this page shows:** what the wallet recorded about the security of its provider connections: refused requests and key changes.
- Healthy: no 🔴 rows. A few ℹ️ Refused are normal; a burst from one source IP is worth a look.
- ℹ️ **Refused**: the wallet correctly refused a request. ⚪ **OK**: a provider key was registered, rotated or switched off. 🔴 **Mismatch**: an event type the wallet does not know.
- Secrets, keys and raw details are never shown. Times are UTC.
- Updates every 6 minutes. Rows deleted by hand in the source stay until a rebuild.

## activity

Row height: 330px -> 190px

### Before

**Legend**
- This page shows how many wallets the demo stand has, how active they are, how much money moves and who the biggest wallets are. It only shows numbers; it does not judge them (the Wallets and Ledger balance dashboards do that).
- **Active wallet**: a wallet with at least one operation in the selected period: a money event (deposit, withdrawal, bet, win, refund, reversal ...) or an R2 withdrawal command (reserve, release, settle), the same rule as the Wallets dashboard. **Dormant**: no operation in the period. **New**: created in the period. The wallet count, **Frozen** and the **balance sum** are current, not limited by the period, and every currency stays in table 1 for any period of at least one minute (a quiet period shows zeros).
- **Honest note**: the demo stand stamps server time on everything, so all demo wallets and operations sit on a few days (26 and 27 November 2026, UTC). The day chart therefore has only a few points, and a short period such as 6 hours can show no activity at all.
- **Money moved**: deposits, withdrawals, bets and wins are summed from the wallet's money events in the period (exact). A committed R2 settle counts as a withdrawal (its gross amount). The wallets' own lifetime totals (the `total_*` columns) are shown under each number as they are; they are not compared here.
- **Balance buckets** (edges per currency): empty = exactly 0; USDT and USDC: small below 500, medium 500 to below 2000, large 2000 and above; ETH: small below 0.1, medium 0.1 to below 1, large 1 and above; MBTC: small below 5, medium 5 to below 20, large 20 and above.
- **Top 10** lists and the balance buckets show the current state of every wallet whatever period is selected (they have no time dimension). The Top 10 lists are all time (turnover = the sum of the wallet's bets), per currency. All amounts are exact text.
- Data refreshes every 6 minutes. Known limit: a row deleted by hand in the source database stays here until the model is rebuilt from scratch (the wallet itself never deletes these rows).

### After

**What this page shows:** how many wallets there are, how active they are, how much money moves and which wallets are the biggest. It only shows numbers; it does not judge them.
- **Active**: at least one operation in the selected period. **Dormant**: none. **New**: created in the period. The Wallets (all time) count, frozen wallets, balances and the Top 10 are always the current state.
- The demo data sits on 26 and 27 November 2026 (UTC), so a short period such as 6 hours can be empty.
- All amounts are exact.
- Updates every 6 minutes. Rows deleted by hand in the source stay until a rebuild.

## reconciliation

Row height: 330px -> 190px

### Before

**Legend**
- The wallet checks itself once a day (02:00 UTC, "reconciliation"): it compares each wallet's real balance with its own events and the locked balance with the active locks. It does **not** read the ledger. A run records every wallet it finds different as a **discrepancy**. This page shows those runs and discrepancies for every operator, and checks the checker against our own dashboards.
- Pick one operator in the filter at the top (use "Add filter" for severity, currency, root cause or status: the counts AND the exact totals in 3a-3c follow every filter); the default is all operators. The time range only changes the run history (table 2 and the chart); everything else is the current state.
- 🔴 **No reconciliation run in the last 24 hours**: the operator's newest completed run is older than 24 hours (or there is none). In production the check is nightly, so this should never show. ⚪ means a run completed in the last 24 hours. On a laptop that sleeps at 02:00 UTC the check does not run by itself; on the demo stand someone starts it.
- **Open** discrepancy = status open or investigating. **Resolved** = resolved or accepted. Amounts are exact; "difference" is actual minus expected as the wallet stored it. "Days open" counts whole days (cut, never rounded).
- **Check the checker** (section 4, demo operator only): every wallet that the Ledger balance or the Wallets dashboard marks 🔴, next to whether the wallet check has an open discrepancy for it. "Seen by us, not seen by the wallet check" counts the wallets we flag that the wallet's own check does not: the wallet check does not look at the ledger or at our operation checks, so a ledger-versus-wallet difference is outside what it can see.
- Free-text notes of a resolution are never shown. Times are UTC. Data refreshes every 6 minutes. Known limit: a row deleted by hand in the source database stays here until the model is rebuilt from scratch (the wallet itself does not delete runs or discrepancies).

### After

**What this page shows:** the wallet's own daily balance check for every operator, what it found, and whether our dashboards agree with it.
- Healthy: ⚪ for every operator and no open discrepancies. In operator health 🔴 means no check completed in the last 24 hours (it should run nightly; on the demo stand someone starts it).
- **Open**: still being looked at. **Resolved**: closed. Pick an operator or add filters at the top; the time range only changes the run history.
- **Check the checker** (section 4): wallets our dashboards mark 🔴 (ledger or operation mismatch), next to the wallet check's answer. The wallet check does not read the ledger or our operation checks.
- Updates every 6 minutes. Rows deleted by hand in the source stay until a rebuild.
