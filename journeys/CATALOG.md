# Scenario catalogue

Cards follow `docs/SCENARIO-CARD.md`. `uv run python tools/check_catalog.py` checks structure and ids
(`--require-approved` also refuses any `PENDING` approval).

Wallet source citations are paths under `lib/casino_wallet_web/` of the wallet checkout at commit
`bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29` (`qa-wallet-e2e-lab`), unless another path is given.
Error bodies are `{"error": "<code>"}` (`error_response.ex:142-147`, status table `error_response.ex:19-120`).

## Categories

First pass = P1 categories plus Rill (`SPRINTS` decision D-W01); HLT is the foundation journey.
Cards exist below for HLT, AUT (approved 2026-11-24) and for WAL, MNY, GPL, CBK, WDR and INV (written in S2/T1,
approved by Bogdan Voitenco 2026-11-24 with amendments A to C (D-W04, `control/s2/T1-cards-approval.md`)); the second-pass categories get their cards in later tasks.

| Code | Category | Routes | Caller | Priority | Pass |
| --- | --- | --- | --- | --- | --- |
| HLT | Health and readiness | `/health`, `/ready` | none | P3 | first pass (foundation) |
| AUT | Authentication and tenant scope | every `/api/v1` group | all | P1 | first pass |
| WAL | Wallet lifecycle and reads | create, show, currencies, transactions, idempotency lookup, bet limit | `matrix-api`, `matrix-payment` | P1 | first pass |
| MNY | Money movement | credit, debit, reverse, release | `matrix-payment`, `matrix-api` | P1 | first pass |
| CUR | Currency controls | pause, resume, disable, stablecoin status | `matrix-payment` | P2 | not in first pass |
| GPL | Seamless gameplay sessions | `/api/v1/gameplay/*` | `matrix-games` + session claim | P1 | first pass |
| CBK | Signed provider callbacks | `/api/wallet/bet`, `win`, `rollback` | provider signature | P1 | first pass |
| IGF | iGameForge ingress | `/api/v1/provider/igameforge/*` | `matrix-games` + ingress | P2 | not in first pass |
| PRV | Provider credentials | register, rotate, deactivate, list | `matrix-api` | P2 | not in first pass |
| WDR | Withdrawals | `wallet-commands`, admin approve/reject/hold/assign, cancel, withdrawal debit, dispatch claims, dispatch fence | `matrix-payment`, `matrix-api` | P1 | first pass |
| SWP | Swaps | `wallet-commands` (swap reserve, release, realized settle) | `matrix-payment` | P2 | not in first pass |
| FXR | FX | health, convert, normalized aggregates | `matrix-payment`, `matrix-api` | P2 | not in first pass |
| DEP | Deposit receipts | receipt by id and by business key | `matrix-payment` | P2 | not in first pass |
| REC | Reconciliation | results, run summary, run, check and resolve commands | `matrix-api` | P3 | not in first pass |
| OBS | Callback metrics and alerts | metrics, history, alerts | `matrix-api` | P3 | not in first pass |
| INV | Cross-cutting invariants | none (database and ledger) | none | P1 | first pass |

## Cards: HLT and AUT

### HLT-01 Liveness answers 200 with db ok

| Field | Content |
| --- | --- |
| ID and title | HLT-01 Liveness answers 200 with db ok |
| Priority | P3 |
| Preconditions | lab running; no player needed |
| Caller | none (outside the authenticated pipeline) |
| Input | `GET /health`, no headers |
| Expected response | 200; body `status` = `ok`, `db` = `ok`, `redis` = `ok`, `active_wallets` an integer >= 0, `node` a string |
| Expected state | none (read only) |
| Must not happen | any state change; an `Authorization` header is not needed |
| Verification | response only |
| Source of the expected value | `controllers/health_controller.ex:27-44` (status 200 only when db and redis are up, line 32; `db` line 38, `redis` line 39); route in the unauthenticated scope `router.ex:261-263`. (rec) `db` is `ok`: CONFIRMED. The 503 `degraded` path is not tested (needs a broken dependency) |
| Dashboard signal | E2E runs: HLT-01 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### HLT-02 Readiness answers 200 with every check ready

| Field | Content |
| --- | --- |
| ID and title | HLT-02 Readiness answers 200 with every check ready |
| Priority | P3 |
| Preconditions | lab running with the lab trust list (three keys) and the compose consumer settings (`stack/compose.lab.yml` over the wallet compose) |
| Caller | none (outside the authenticated pipeline) |
| Input | `GET /ready`, no headers |
| Expected response | 200; `status` = `ready`; `checks.database` = `up`; `checks.redis` = `up`; `checks.service_auth` = `state` `ready`, `configured` true, `trusted_keys` 3, `failure_class` null; `checks.finalized_deposit_consumer` = `state` `ready`, `enabled` true, `route_proven` true; `checks.policy.state` is `not_configured` or `ready` (either is healthy) |
| Expected state | none (read only) |
| Must not happen | any state change |
| Verification | response only |
| Source of the expected value | `controllers/health_controller.ex:47-66` (200 `ready` needs db, redis, policy state in [ready, not_configured] line 51, service_auth ready line 53, finalized deposits in [disabled, ready] line 55; the 200 branch lines 58-60); `service_auth` lines 101-127 (`trusted_keys` = number of loaded keys, line 109); consumer lines 76-97 and wallet `docker-compose.yml:71-72` (`ENABLED`, `ROUTE_PROVEN` true); policy is the gameplay-policy readiness only, required by `GAMEPLAY_POLICY_READINESS_REQUIRED=false` in `.env.example:209`, so `not_configured` is healthy; this card says nothing about the withdrawal policy. The value `trusted_keys` 3 is lab-specific (three throwaway keys from `harness/keys.py`). Contract value: CONFIRMED in code; observed on the lab 2026-11-24 |
| Dashboard signal | E2E runs: HLT-02 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-01 Missing and malformed bearer token are refused

| Field | Content |
| --- | --- |
| ID and title | AUT-01 Missing and malformed bearer token are refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | none (the point is the missing or bad credential) |
| Input | `POST /api/v1/wallets/{player}/credit`, body `{"amount":"1","currency":"USDT","reference":"deposit"}`, a fresh `Idempotency-Key`; (a) no `Authorization` header; (b) `Authorization: Bearer garbage`; (c) `Authorization: garbage` (no `Bearer` prefix; added by this card, not in the design) |
| Expected response | (a) 401 `missing_bearer_token`; (b) 401 `invalid_bearer_token`; (c) 401 `invalid_bearer_token` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | (a) `authentication/auth.ex:69` -> `error_response.ex:91`; (b) `authentication/service_auth/jwt_verifier.ex:96-110` (token without three dot-separated parts) -> `error_response.ex:65`; (c) `auth.ex:70`. Auth runs before idempotency (pipeline order `router.ex:226-227`). (rec) both codes: CONFIRMED; (c) is new. Observed on the lab 2026-11-24 |
| Dashboard signal | E2E runs: AUT-01 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-02 Wrong audience, environment or issuer are refused

| Field | Content |
| --- | --- |
| ID and title | AUT-02 Wrong audience, environment or issuer are refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-payment` token with exactly one claim changed |
| Input | credit as in AUT-01 with a token from `harness.auth.service_token("matrix-payment", ..., aud=...)` (extra claims override the defaults): (a) `aud` = `urn:other`; (b) `env` = `production`; (c) `iss` = `urn:dragoon-matrix:matrix-payment:other` |
| Expected response | (a) 401 `invalid_jwt_audience`; (b) 401 `invalid_jwt_env`; (c) 401 `invalid_jwt_issuer` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | `jwt_verifier.ex:146-156` (claims checked in order sub, iss line 150, aud line 151 via 175-184, env line 152) -> `error_response.ex:66` (audience), `:67` (env), `:69` (issuer). (rec) all three: CONFIRMED |
| Dashboard signal | E2E runs: AUT-02 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-03 Expired, over-long and jti-less tokens are refused

| Field | Content |
| --- | --- |
| ID and title | AUT-03 Expired, over-long and jti-less tokens are refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-payment` token with a bad time or id claim |
| Input | credit as in AUT-01: (a) `iat`/`nbf` 120 s in the past with a 55 s lifetime (`now=` argument); (b) `exp` = `iat` + 120 (extra claim override; the harness itself refuses a ttl above 60); (c) `jti` = `""` |
| Expected response | (a) 401 `expired_jwt`; (b) 401 `invalid_jwt_iat`; (c) 401 `invalid_jwt_jti` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | (a) `jwt_verifier.ex:208-211` (exp + 5 s skew < now) -> `error_response.ex:116`; (b) `jwt_verifier.ex:231-232` (exp - iat > max ttl 60) -> `error_response.ex:68`; (c) `jwt_verifier.ex:155` -> `error_response.ex:70`. Claims order `jwt_verifier.ex:146-156` (jti before times). (rec) all three: CONFIRMED |
| Dashboard signal | E2E runs: AUT-03 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-04 Unknown kid and a key of another caller are refused

| Field | Content |
| --- | --- |
| ID and title | AUT-04 Unknown kid and a key of another caller are refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-payment` claims |
| Input | credit as in AUT-01: (a) header `kid` = `payment-unknown-001`, signed with the payment key; (b) header `kid` = `payment-e2e-001`, claims `sub` `matrix-payment`, signed with the `matrix-api` private key |
| Expected response | (a) 401 `unknown_jwt_kid`; (b) 401 `invalid_jwt_signature` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | (a) `jwt_verifier.ex:114-117` -> `error_response.ex:118`; (b) `jwt_verifier.ex:135-140` -> `error_response.ex:72`. (rec) both: CONFIRMED. Observed on the lab 2026-11-24 for an unknown kid (`stack/smoke.py`) |
| Dashboard signal | E2E runs: AUT-04 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-05 A games token on a payment route is refused

| Field | Content |
| --- | --- |
| ID and title | AUT-05 A games token on a payment route is refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-games` |
| Input | credit as in AUT-01 with a valid `matrix-games` token |
| Expected response | 403 `service_subject_forbidden` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | `auth.ex:82-85` (subject not in the route's allowed list); credit route allows only `matrix-payment` and `matrix-api` (`router.ex:40-42`, `226-230`) -> `error_response.ex:111`. (rec): CONFIRMED. Observed on the lab 2026-11-24 |
| Dashboard signal | E2E runs: AUT-05 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-06 Tenant header mismatch and missing tenant claim are refused

| Field | Content |
| --- | --- |
| ID and title | AUT-06 Tenant header mismatch and missing tenant claim are refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-payment` |
| Input | credit as in AUT-01: (a) valid token plus header `x-tenant-id: e2e-other-tenant`; (b) token with `tenant_id` = `""` |
| Expected response | (a) 400 `tenant_id_mismatch`; (b) 400 `missing_tenant_id` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | (a) `auth.ex:96-101` (header scope checked against the token tenant) -> `error_response.ex:112`; (b) `jwt_verifier.ex:153` -> `error_response.ex:96`. (rec) both: CONFIRMED. (a) observed on the lab 2026-11-24 |
| Dashboard signal | E2E runs: AUT-06 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-07 Duplicate authorization and tenant headers are refused

| Field | Content |
| --- | --- |
| ID and title | AUT-07 Duplicate authorization and tenant headers are refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-payment` |
| Input | credit as in AUT-01 sent with plain `httpx` and a header list (the harness client takes a dict, so it cannot repeat a header): (a) two `Authorization: Bearer <valid token>` headers; (b) one valid token plus two `x-tenant-id` headers |
| Expected response | (a) 400 `duplicate_authorization_header`; (b) 400 `duplicate_tenant_id_header` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | (a) `auth.ex:71` -> `error_response.ex:28`; (b) `auth.ex:135` -> `error_response.ex:31`. (rec) both: CONFIRMED. Observed on the lab 2026-11-24 (the server keeps repeated headers separate) |
| Dashboard signal | E2E runs: AUT-07 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-08 A mutation without Idempotency-Key is refused

| Field | Content |
| --- | --- |
| ID and title | AUT-08 A mutation without Idempotency-Key is refused |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | `matrix-payment` |
| Input | credit as in AUT-01 with a valid token and NO `Idempotency-Key`. Sending: `harness/client.py` always adds the key on mutations (open note BR-03), so this card ASSUMES the journey sends the request with plain `httpx` and a token from `harness.auth.service_token`; no harness change is needed. (If a later reviewed change adds an explicit opt-out parameter to the client, the card input does not change.) Extra check: two `Idempotency-Key` headers |
| Expected response | 400 `missing_idempotency_key`; extra: 400 `duplicate_idempotency_key_header` |
| Expected state | none |
| Must not happen | a credit row; balance other than 100 |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5) |
| Source of the expected value | `authentication/idempotency.ex:117-121` (missing, required route) and `:134` (duplicate) -> `error_response.ex:93` and `:30`; credit route is `required_idempotency` (`router.ex:44-46`, `226-230`). (rec): CONFIRMED. Observed on the lab 2026-11-24 (against a non-existent player, nothing created) |
| Dashboard signal | E2E runs: AUT-08 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-09 After all refusals the player still holds 100

| Field | Content |
| --- | --- |
| ID and title | AUT-09 After all refusals the player still holds 100 |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01; runs after AUT-01..08, AUT-10 |
| Caller | `matrix-api` for reads; read-only database session |
| Input | `GET /api/v1/wallets/{player}?currency=USDT`; `GET /api/v1/wallets/{player}/transactions?currency=USDT`; read-only SQL on the lab database for the player's wallet row and its `transaction_events` rows |
| Expected response | 200 both reads; `real_balance` equals Decimal 100; transaction list has exactly one row |
| Expected state | balance 100; one `credit` row, 100, before 0, after 100; database `wallets.real_balance` = `100 x 10^18` and one `transaction_events` row of type `credit`, `amount` = `100 x 10^18`, `balance_before` 0, `balance_after` `100 x 10^18` |
| Must not happen | any second row; any balance other than 100; a wallet-creation event row |
| Verification | API read-back, ledger (`harness.ledger`, Decimal), database (`harness.db`, `from_storage`) |
| Source of the expected value | read endpoints `router.ex:56-71`; storage scale 10^18 observed on the lab database (seed `user-001` USDT 100.03 stored as 100030000000000000000); wallet creation writes no event row: `transaction_runtime/mutations.ex:27-39` starts at balance 0 and the lab seed wallets without credits have 0 events. Column names `wallets.real_balance`, `transaction_events.amount, .balance_before, .balance_after, .wallet_id, .type` read from the migrated lab database 2026-11-24 |
| Dashboard signal | E2E runs: AUT-09 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

### AUT-10 Each caller is refused on every route group it must not reach

| Field | Content |
| --- | --- |
| ID and title | AUT-10 Each caller is refused on every route group it must not reach |
| Priority | P1 |
| Preconditions | player `e2e_aut_<run>` (fresh per run, rule 2) with a USDT wallet holding 100: created by `matrix-api` `POST /api/v1/wallets` (201, `wallet_controller.ex:47`), then `matrix-payment` credit 100 (200, `wallet_controller.ex:147`); this is the AUT-09 setup, done once before AUT-01 |
| Caller | each of `matrix-api`, `matrix-payment`, `matrix-games`, only on the groups below |
| Input | a valid token of the forbidden caller on one representative route per group (route groups from `router.ex`): (1) shared reads `GET /api/v1/wallets/{player}?currency=USDT` (lines 56-57; allowed payment, api) -> forbidden: games; (2) api-only reads `GET /api/v1/wallets/{player}/gameplay-sources` (79-80) -> forbidden: payment, games; (3) api-only writes `POST /api/v1/wallets` (178-182) and `POST /api/v1/reconciliation/run` (217-219) -> forbidden: payment, games; (4) payment+api read `GET /api/v1/admin/currencies/stablecoin-status` (95-97) -> forbidden: games; (5) payment+api writes `POST /api/v1/wallets/{player}/credit` (226-230) -> forbidden: games (as AUT-05); (6) payment-only writes `POST /api/v1/wallets/{player}/withdrawal-debit` (235-239) -> forbidden: api, games; (7) games gameplay `GET /api/v1/gameplay/sessions/s1/balance` (163-165) -> forbidden: api, payment; (8) iGameForge `POST /api/v1/provider/igameforge/balance` (169-171) -> forbidden: api, payment. Not a refusal group: recovery lookup `GET /api/v1/transactions/by-idempotency-key/{key}` (73-77) allows all three callers. Mutations carry an `Idempotency-Key` and an empty JSON body |
| Expected response | 403 `service_subject_forbidden` for every forbidden pair above |
| Expected state | none |
| Must not happen | any state change: the plug halts before the controller; the player's balance and ledger stay as after setup |
| Verification | API read-back of the player's balance (still 100) and of the transaction list (still one row), checked right after each refusal (rule 5); for (6) the player's balance is the proof (no withdrawal debit) |
| Source of the expected value | allowed subjects per pipeline `router.ex:12-42`; refusal `auth.ex:82-85` -> `error_response.ex:111`. Observed on the lab 2026-11-24 for groups 1, 2, 3 (`POST /wallets` only), 4, 5, 6, 7 (api and payment); groups 3 (`reconciliation/run`) and 8 are confirmed in code only |
| Dashboard signal | E2E runs: AUT-10 PASS |
| Approved by | Bogdan Voitenco (D-W04, 2026-11-24 central session) |
| Approval date | 2026-11-24 |

## Cards: WAL, MNY, GPL, CBK, WDR, INV (S2/T1, approved with changes 2026-11-24)

Written 2026-11-24 for the human gate of decision D-W18; approved with changes the same day (INV-02 and INV-03 literal, GPL-07 counts refunds, ids pinned in the checker). Rules that hold for every card below:

- Lab scope is the tenant `115ae229-4868-4726-8fbc-94c0b551750f` and brand `dev-brand` from `harness/settings.py`; callers are minted by `harness.auth.service_token` (D-W23).
- Test data (D-W22): every card names its own wallets, created through the API under the journey prefix with a fresh id per run (`e2e_wal_<run>_*`, `e2e_mny_<run>_*`, `e2e_gpl_<run>_*`, `e2e_cbk_<run>_*`, `e2e_wdr_<run>_*`). No seed wallet is used. INV reads the whole database and creates nothing.
- Amounts are compared as `Decimal`: the wallet answers canonical strings without trailing zeros (`"200"` for 200.00, `money.ex:82-93`).
- "Observed on the lab 2026-11-24" means the value was seen on the running lab with the throwaway prefix `e2e_probe_`; it is evidence, the file:line citation stays the source. A card without that sentence was not observable on the lab yet (reason in its Source field).
- Wallet code citations: `lib/casino_wallet_web/` unless the path starts with `lib/`, `docs/`, `docs-referinta/`, `config/` or `scripts/` (then it is relative to the wallet checkout).
- Docs that disagree with the code are recorded as "Docs vs code" in the Source field and collected in the section "Docs vs code notes" at the end; the card follows the code (D-W20).

### WAL-01 Create a wallet, create it again, replay the creation

| Field | Content |
| --- | --- |
| ID and title | WAL-01 Create a wallet, create it again, replay the creation |
| Priority | P1 |
| Preconditions | users `e2e_wal_<run>_a`, `e2e_wal_<run>_b`, `e2e_wal_<run>_c`, none has a wallet; USDT is active, BTC is inactive, `XXX` is not in the catalogue (`lib/casino_wallet/policy/ref_currencies.ex:15-26`) |
| Caller | `matrix-api` |
| Input | (a) `POST /api/v1/wallets`, body `{"user_id":"e2e_wal_<run>_a","brand_id":"dev-brand","currency":"USDT"}`, `Idempotency-Key: K1`; (b) the same body with a new key `K2`; (c) the same body with key `K1` again; (d) body for user `_b` with currency `BTC`; (e) body for user `_c` with currency `XXX` |
| Expected response | (a) 201; body `user_id` = the user, `tenant_id` = the lab tenant, `currency` `USDT`, `status` `active`, `real_balance` `0`, `locked_balance` `0`, `total_deposited` `0`, `total_withdrawn` `0`, `total_wagered` `0`, `total_won` `0`, `deposit_limit` `5000`, `id` a UUID, `inserted_at` an ISO 8601 instant; (b) 409 `wallet_already_exists`; (c) 201, header `x-idempotent-replayed: true`, body equal to (a); (d) 422 `currency_disabled`; (e) 422 `currency_not_supported` |
| Expected state | one USDT wallet for user `_a` holding 0 real and 0 locked, status `active`, daily deposit limit `5000`; no transaction row (the list answers `total` 0); no wallet for users `_b` and `_c` |
| Must not happen | a second wallet row for `_a`; any wallet for `_b` or `_c`; a transaction event for the creation; a non-zero balance |
| Verification | API read-back `GET /api/v1/wallets/{user}?currency=USDT` (200, balances 0) and `GET .../transactions` (total 0); database: exactly one `wallets` row for the user with `real_balance` 0 and `deposit_limit` `5000 x 10^18`, no row for `_b` and `_c` |
| Source of the expected value | create `controllers/wallet_controller.ex:39-50` (201 at line 47; the currency check at line 43 runs before the insert); body `presenters/wallet.ex:17-34`; default limit `lib/casino_wallet/transaction_runtime/mutations.ex:16`; unique wallet per tenant, brand, player and currency -> `wallet_already_exists` `mutations.ex:308-314` -> `error_response.ex:121`; cache of 200/201 answers and the replay header `authentication/idempotency.ex:177-195, 197-217`; currency refusals `lib/casino_wallet/policy/ref_currencies.ex:139-145` -> `error_response.ex:24-25`; creation writes no event row (see AUT-09). (rec) 201 and 409: CONFIRMED. Observed on the lab 2026-11-24 |
| Dashboard signal | E2E runs: WAL-01 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WAL-02 Another tenant or brand cannot read or touch the wallet

| Field | Content |
| --- | --- |
| ID and title | WAL-02 Another tenant or brand cannot read or touch the wallet |
| Priority | P1 |
| Preconditions | user `e2e_wal_<run>_t` with a USDT wallet holding 50: created by `matrix-api` (201), then `matrix-payment` credit 50 (200) |
| Caller | `matrix-api` and `matrix-payment` tokens whose `tenant_id` claim is `e2e-other-tenant` (brand `dev-brand`); then a `matrix-api` token of the lab tenant whose `brand_id` claim is `e2e-other-brand` |
| Input | (a) other tenant `GET /api/v1/wallets/{user}?currency=USDT`; (b) other tenant `GET /api/v1/wallets/{user}/transactions?currency=USDT`; (c) other tenant `matrix-payment` `POST /api/v1/wallets/{user}/credit`, body `{"amount":"1","currency":"USDT"}`, fresh key; (d) other brand `GET /api/v1/wallets/{user}?currency=USDT` |
| Expected response | (a) 404 `wallet_not_found`; (b) 200 with `data` an empty list and `meta` `{"total":0,"page":1,"per_page":20,"pages":0}`; (c) 404 `wallet_not_found`; (d) 404 `wallet_not_found` |
| Expected state | the lab-tenant wallet still holds 50 with one `credit 50` row (0 -> 50); nothing exists for the user under tenant `e2e-other-tenant` or brand `e2e-other-brand` |
| Must not happen | a balance or a row visible to the other tenant or brand; a credit under another tenant; a wallet created by the foreign read or credit |
| Verification | API read-back with the lab token after each refusal (balance 50, one row); database: no `wallets` and no `transaction_events` row with tenant `e2e-other-tenant` for the user, `real_balance` of the real wallet `50 x 10^18` |
| Source of the expected value | wallet scope is resolved by tenant, brand, user and currency `wallet_controller_support.ex:84-98` -> `lib/casino_wallet/transaction_runtime/persistence/wallet_queries.ex:52-59` -> `error_response.ex:123`; show `wallet_controller.ex:62-74`, credit `:129-149` (scope check at line 134 runs before any write); the list is a filtered query that answers 200 and empty `controllers/transaction_controller.ex:32-38, 54-73`, `lib/casino_wallet/ledger/queries.ex:104-122`. (rec) 404 `wallet_not_found` for the wallet read: CONFIRMED. Observed on the lab 2026-11-24 (all four). Docs vs code: the design says only the wallet read; the transaction list of a foreign tenant is 200 and empty, not 404 |
| Dashboard signal | E2E runs: WAL-02 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WAL-03 List currencies, list transactions with paging and filters

| Field | Content |
| --- | --- |
| ID and title | WAL-03 List currencies, list transactions with paging and filters |
| Priority | P1 |
| Preconditions | user `e2e_wal_<run>_p` with two wallets: USDT (created, then credits 1, 2 and 3 with three fresh keys) and USDC (created, then credit 5); every credit is 200 |
| Caller | `matrix-api` (also `matrix-payment` for (a), the route allows both) |
| Input | (a) `GET /api/v1/wallets/{user}/currencies`; transactions `GET /api/v1/wallets/{user}/transactions` with query: (b) `currency=USDT&page=1&per_page=2`; (c) `currency=USDT&page=2&per_page=2`; (d) `currency=USDT&page=3&per_page=2`; (e) `currency=USDC`; (f) `currency=USDT&type=credit`; (g) `currency=USDT&page=0`; (h) `currency=USDT&per_page=1000` |
| Expected response | (a) 200, `user_id` = the user, `wallets` holds exactly the USDC and the USDT wallet, each with `id`, `currency`, `status` `active`, `locked_balance` `0`, `available_for_play` = `available_for_withdrawal` = `real_balance`, and the four `total_*` fields; `real_balance` is `6` for USDT and `5` for USDC; (b) 200, `data` has 2 rows, newest first: amounts `3` then `2`; `meta` `{"total":3,"page":1,"per_page":2,"pages":2}`; (c) 200, 1 row, amount `1`, `meta.page` 2; (d) 200, `data` empty, `meta` `{"total":3,"page":3,"per_page":2,"pages":2}`; (e) 200, 1 row amount `5`, `meta.total` 1; (f) 200, 3 rows; (g) 400 `invalid_pagination`; (h) 200, `meta.per_page` 100. Each row has `id`, `type` `credit`, `currency`, `amount`, `balance_before`, `balance_after`, `reference` `deposit`, `status` `completed`, `metadata`, `timestamp` |
| Expected state | reads only: the USDT chain is 0 -> 1, 1 -> 3, 3 -> 6 and the wallet holds 6; USDC holds 5 |
| Must not happen | a write; a row of another currency in a currency-filtered list; an empty `meta`; more than 100 rows per page |
| Verification | API read-back: the rows equal the journey's own three credits in reverse order; ledger chain check (`harness.ledger.chain_breaks`); database: three `credit` rows for the USDT wallet, `balance_after` of the newest equals `wallets.real_balance` |
| Source of the expected value | list currencies `wallet_controller.ex:82-90`, row shape `presenters/wallet.ex:59-77`; transactions `controllers/transaction_controller.ex:17-30`, filters `:84-90`; ordering newest first `lib/casino_wallet/ledger/queries.ex:86-96`; paging default 20, cap 100, invalid -> `invalid_pagination` `pagination.ex:6-7, 44-60`, `meta` `:72-78`; row fields `presenters/transaction_event.ex:10-30`; error `error_response.ex:61`. Observed on the lab 2026-11-24 for (b), (c), (d), (f), (g) and the single-wallet list; (a) with two wallets and (e), (h) are code-only until the journey runs. Docs vs code: none |
| Dashboard signal | E2E runs: WAL-03 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WAL-04 Idempotency lookup by key, by each allowed caller

| Field | Content |
| --- | --- |
| ID and title | WAL-04 Idempotency lookup by key, by each allowed caller |
| Priority | P1 |
| Preconditions | users `e2e_wal_<run>_k1` and `e2e_wal_<run>_k2` with USDT wallets; `matrix-payment` credits 100 to `_k1` with key `K-look`; credits 7 to `_k1` with key `K-rev` and reverses it by event id (200); credits 3 to `_k1` and 4 to `_k2` with the same key `K-shared` |
| Caller | `matrix-api`, `matrix-payment` and `matrix-games` (the lookup route allows all three) |
| Input | `GET /api/v1/transactions/by-idempotency-key/{key}`: (a) `K-look` with `?player_id=e2e_wal_<run>_k1`, once per caller; (b) `K-look` without `player_id`; (c) an unused key; (d) `K-rev`; (e) `K-look` with a `matrix-api` token of tenant `e2e-other-tenant`; (f) `K-shared` without `player_id`; (g) `K-shared` with `player_id` of each user |
| Expected response | (a) 200 for each caller; body `contract_version` 1, `status` `ok`, `event` with `id` = the credit's transaction id, `type` `credit`, `status` `completed`, `amount` `100`, `currency` `USDT`, `user_id`, `tenant_id`, `brand_id` `dev-brand`, `idempotency_key` `K-look`, `reference` `deposit`, `balance_type` `real`, `metadata`, `timestamp`; (b) 200, the same body; (c) 404 `transaction_not_found`; (d) 409 `transaction_reversed`; (e) 404 `transaction_not_found`; (f) 409 `ambiguous_idempotency_key`; (g) 200 with amount `3` for `_k1` and `4` for `_k2` |
| Expected state | reads only; both credits of `K-shared` exist (one per player), `_k1` holds 100 + 7 - 7 + 3 = 103 after the reversal of the 7 |
| Must not happen | a write; the event of another player or tenant in an answer; a second credit created by the lookup |
| Verification | API read-back: `event.id` equals the id in the transaction list; database: `transaction_events` rows with that key, one per player |
| Source of the expected value | route `router.ex:73-77` (pipeline allows the three callers, `router.ex:34-38`); `controllers/idempotency_lookup_controller.ex:48-57, 70-100` (the reversed event is refused, lines 71-72); lookup rules `lib/casino_wallet/ledger/queries.ex:162-216`; errors `error_response.ex:114-115` and `ambiguous_idempotency_key` `:19`; two players may share a key and the brand-wide lookup without a player is 409 `docs/contracts/idempotency-identity.md` (sections Identity and Readers). (rec) not recorded; no earlier value. Observed on the lab 2026-11-24 for (a) by all three callers, (b), (c), (d), (e); (f) and (g) follow the contract and the code and were not yet observed |
| Dashboard signal | E2E runs: WAL-04 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WAL-05 Set a bet limit, bet above and below it, clear it

| Field | Content |
| --- | --- |
| ID and title | WAL-05 Set a bet limit, bet above and below it, clear it |
| Priority | P1 |
| Preconditions | user `e2e_wal_<run>_b` with a USDT wallet holding 100 (created, credited 100) and no bet limit |
| Caller | `matrix-api` for the limit (`router.ex:178-184`), `matrix-payment` for the bets |
| Input | (a) `POST /api/v1/wallets/{user}/bet-limit`, body `{"currency":"USDT","limit":"10"}`; (b) `POST .../debit` amount `10.01`; (c) debit `10`; (d) debit `9.99`; (e) bet-limit body `{"currency":"USDT","limit":null}`; (f) debit `50`; (g) bet-limit `{"currency":"USDT","limit":"0"}`; (h) bet-limit `10` with a `matrix-payment` token; (i) bet-limit for a user without a wallet |
| Expected response | (a) 200 `{"user_id":<user>,"bet_limit":"10"}`; (b) 422 `bet_limit_exceeded`; (c) 200 balance `90`, `deducted` `10`; (d) 200 balance `80.01`; (e) 200 `{"user_id":<user>,"bet_limit":null}`; (f) 200 balance `30.01`, `deducted` `50`; (g) 422 `invalid_amount`; (h) 403 `service_subject_forbidden`; (i) 404 `wallet_not_found` |
| Expected state | balance after (f) `30.01`; rows in order: `bet_limit_change` (amount `10`, `balance_before` `0`, `balance_after` `10`), `debit 10` (100 -> 90), `debit 9.99` (90 -> 80.01), `bet_limit_change` (amount `0.000000000000000001`, `balance_before` `10`, `balance_after` `0`), `debit 50` (80.01 -> 30.01), plus the initial `credit 100`; `total_wagered` `69.99` |
| Must not happen | a debit row for (b); a balance other than 100 after (b); a limit changed by (g), (h) or (i); any row for (g), (h), (i) |
| Verification | API read-back after each refusal (balance unchanged, row count unchanged); ledger rows above; database: `wallets.bet_limit` `10 x 10^18` after (a) and NULL after (e) |
| Source of the expected value | set limit `wallet_controller.ex:215-234`, answer `wallet_controller_support.ex:34-35`; the debit checks funds first, then the limit `lib/casino_wallet/transaction_runtime/commands.ex:285-292` -> `lib/casino_wallet/financial_kernel/rules.ex:155-162`; `bet_limit_exceeded` `error_response.ex:22`; zero is not a valid amount `request_params.ex:41-47`; the audit row stores limit values in the balance columns `lib/casino_wallet/transaction_runtime/transaction_steps/set_bet_limit.ex:38-43, 83-87`; counter `lib/casino_wallet/transaction_runtime/persistence/lifetime_counters.ex:35-39`. (rec) not recorded. Observed on the lab 2026-11-24 for (a) to (h); (i) is code-only (the wallet scope check `wallet_controller.ex:220` runs first). Docs vs code: none. Note for INV-02 and INV-03: `bet_limit_change` rows carry limits, not balances |
| Dashboard signal | E2E runs: WAL-05 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-01 Credit 200 moves the balance and writes one row and one journal

| Field | Content |
| --- | --- |
| ID and title | MNY-01 Credit 200 moves the balance and writes one row and one journal |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_1` with a USDT wallet holding 0 (created by `matrix-api`, 201) |
| Caller | `matrix-payment` |
| Input | `POST /api/v1/wallets/{user}/credit`, body `{"amount":"200.00","currency":"USDT","reference":"deposit"}`, fresh `Idempotency-Key` |
| Expected response | 200; body `{"status":"ok","balance":"200","currency":"USDT","user_id":<user>,"balance_type":"auto"}`; no replay header |
| Expected state | `real_balance` 200, `locked_balance` 0, `total_deposited` 200, `daily_deposited` 200; exactly one row: `credit`, amount 200, `balance_before` 0, `balance_after` 200, `reference` `deposit`, `status` `completed`; exactly one `ledger_journals` row of type `source_allocation` whose `source_event_id` is that credit and whose postings have equal debit and credit totals (200 each); database `wallets.real_balance` = `200 x 10^18` and the event `amount` = `200 x 10^18` |
| Must not happen | a second row; a balance other than 200; a journal that is unbalanced or missing |
| Verification | API read-back (`GET .../{user}?currency=USDT`), ledger (`harness.ledger`, Decimal), database (`harness.db`, `from_storage`), journal rows for the event |
| Source of the expected value | credit `controllers/wallet_controller.ex:129-149` -> `lib/casino_wallet/funding/use_cases/credit.ex:12-14` -> `lib/casino_wallet/transaction_runtime/commands.ex:309-316` -> saga `lib/casino_wallet/transaction_runtime/transaction_steps/credit.ex:63-77` (row, journal at line 73, notification); answer `wallet_controller_support.ex:38-46` (`balance_type` is `auto` when the request names none, `:13, 102-107`); amount rules `request_params.ex:41-47`; counters `lib/casino_wallet/transaction_runtime/persistence/lifetime_counters.ex:27-33`. (rec) 200 and balance 200: CONFIRMED. Observed on the lab 2026-11-24 (every credit on the lab has one balanced `source_allocation` journal linked by `source_event_id`) |
| Dashboard signal | E2E runs: MNY-01 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-02 Deposit replay does not credit twice

| Field | Content |
| --- | --- |
| ID and title | MNY-02 Deposit replay does not credit twice |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_2` with a USDT wallet holding 0 |
| Caller | `matrix-payment` |
| Input | `POST /api/v1/wallets/{user}/credit`, amount `200.00`, currency `USDT`, `Idempotency-Key: K`; the same request again; then key `K` with amount `999.00` |
| Expected response | first 200; second 200 with header `x-idempotent-replayed: true` and the same body; third 409 `idempotency_replay_conflict` (no replay header) |
| Expected state | balance 200 after all three; exactly one `credit 200` row, 0 -> 200; one journal |
| Must not happen | a second credit row; balance 400 or 1199; a row of 999 |
| Verification | API read-back after each call, ledger, database row equal to `200 x 10^18`; the lookup of key `K` still returns the one credit (see WAL-04) |
| Source of the expected value | cache hit with the same request returns the stored answer and sets the header `authentication/idempotency.ex:177-195` (header line 191); the cache stores 200 and 201 answers with a fingerprint of body and query `:197-217, 355-359`; a different body under the same key is refused `:180-185` -> `error_response.ex:54`. (rec) recorded 2026-11-16 by the earlier suite: CONFIRMED in code. Observed on the lab 2026-11-24 |
| Dashboard signal | E2E runs: MNY-02 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-03 Zero, negative and malformed amounts are refused

| Field | Content |
| --- | --- |
| ID and title | MNY-03 Zero, negative and malformed amounts are refused |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_3` with a USDT wallet holding 100 (credited once) |
| Caller | `matrix-payment` |
| Input | credit with a fresh key and `amount`: (a) `"0"`; (b) `"-5"`; (c) the JSON number `5`; (d) `"0.0000000000000000001"` (19 fractional digits); (e) `"1e2"` |
| Expected response | 422 `invalid_amount` for each of (a) to (e) |
| Expected state | balance 100; exactly one row (the setup credit) |
| Must not happen | any new row; a balance other than 100 |
| Verification | API read-back after each refusal (balance 100, one row); ledger; database row of the setup credit only |
| Source of the expected value | `controllers/wallet_controller.ex:137` -> `request_params.ex:41-47` (only strings pass) -> `lib/casino_wallet/financial_kernel/money.ex:130-137` (positive decimal string with at most 18 fractional digits, no exponent) -> `error_response.ex:50`. (rec) 422 `invalid_amount` for 0 and -5: CONFIRMED. Observed on the lab 2026-11-24 for (a) to (d); (e) is code-only (the regex at `money.ex:64` has no exponent) |
| Dashboard signal | E2E runs: MNY-03 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-04 A debit above the balance is refused, the whole balance can be debited

| Field | Content |
| --- | --- |
| ID and title | MNY-04 A debit above the balance is refused, the whole balance can be debited |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_4` with a USDT wallet holding 200 (credited once), no bet limit |
| Caller | `matrix-payment` |
| Input | (a) `POST /api/v1/wallets/{user}/debit`, body `{"amount":"200.01","currency":"USDT"}`, fresh key; (b) the same with amount `200` |
| Expected response | (a) 422 `{"error":"insufficient_funds","balance_type":"real"}`; (b) 200 `{"status":"ok","balance":"0","currency":"USDT","user_id":<user>,"balance_type":"auto","deducted":"200"}` |
| Expected state | after (a): balance 200, one row; after (b): balance 0, a second row `debit`, amount 200, `balance_before` 200, `balance_after` 0, `reference` `bet`, one `gameplay_debit` journal; `total_wagered` 200 |
| Must not happen | a debit row for (a); a negative balance; a balance other than 200 after (a) |
| Verification | API read-back after (a) and (b); ledger chain 0 -> 200 -> 0; database `real_balance` 0 and no negative value |
| Source of the expected value | debit `controllers/wallet_controller.ex:100-117`; funds check `lib/casino_wallet/transaction_runtime/commands.ex:285-292` -> `lib/casino_wallet/financial_kernel/rules.ex:128-135` (available = real - locked, `>=` passes); body with `balance_type` `error_response.ex:156-160`, status `:46`; saga `lib/casino_wallet/transaction_runtime/transaction_steps/debit.ex:71-93` (reference defaults to `bet`, line 41, counted as wagered `lifetime_counters.ex:35-39`). (rec) 422 `insufficient_funds`: CONFIRMED. Observed on the lab 2026-11-24 (the 10th debit of the MNY-08 probe took the balance exactly to 0) |
| Dashboard signal | E2E runs: MNY-04 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-05 Reverse a credit, reverse it again, refuse bad reversals

| Field | Content |
| --- | --- |
| ID and title | MNY-05 Reverse a credit, reverse it again, refuse bad reversals |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_5` with a USDT wallet; in this order: credit 200 with key `K-c` (row `E1`); after step (f) credit 20 with key `K-c2`; after step (g) credit 30 with key `K-c3` and debit 30 |
| Caller | `matrix-payment` |
| Input | `POST /api/v1/wallets/{user}/reverse`, fresh key unless stated: (a) body `{"currency":"USDT","original_event_id":"<E1>"}` with key `K-r1`; (b) the same request with key `K-r1` again; (c) the same body with a new key; (d) body naming the reverse row `E2` from (a); (e) a random UUID as `original_event_id`; (f) body `{"currency":"USDT"}`; (g) body `{"currency":"USDT","original_idempotency_key":"K-c2"}`; (h) body naming the credit `K-c3` (its funds are spent) |
| Expected response | (a) 200 `{"status":"ok","balance":"0","currency":"USDT","user_id":<user>}`; (b) 200 with `x-idempotent-replayed: true`; (c) 409 `already_reversed`; (d) 409 `reverse_of_reverse_not_allowed`; (e) 404 `original_transaction_not_found`; (f) 422 `missing_required_fields` with `required` `["original_event_id"]`; (g) 200, balance 0 (the 20 credit is taken back); (h) 422 `insufficient_funds` |
| Expected state | rows: `credit 200` (0 -> 200), `reverse 200` (200 -> 0, `reference` `reverse`, metadata `original_event_id` = `E1`, `original_type` `credit`), `credit 20`, `reverse 20`, `credit 30`, `debit 30`; the original credits keep `status` `completed` and their amounts; final balance 0; lookup of key `K-c` now answers 409 `transaction_reversed` |
| Must not happen | a second `reverse` row for `E1`; a changed original row; a negative balance after (h); any row for (c), (d), (e), (f), (h) |
| Verification | API read-back after each refusal; ledger (the compensating row, original untouched); database `real_balance` 0 and `transaction_events` rows as listed; the reverse rows have no journal today (see CBK-05, same saga) |
| Source of the expected value | route `controllers/wallet_controller.ex:162-177`, reference parsing `wallet_controller_support.ex:120-143`, answer `:45-46`; saga `lib/casino_wallet/transaction_runtime/transaction_steps/reverse.ex:85-103` (compensating row, original left unchanged), `:164-186` (only debit and credit reverse, once), `:208-228` (a reversal that would take real below locked is `insufficient_funds`); codes `error_response.ex:18, 97, 99, 106`; lookup of a reversed key `controllers/idempotency_lookup_controller.ex:70-73`. (rec) not recorded. Observed on the lab 2026-11-24 for (a), (c), (e), (f) and the lookup; (b), (d), (g), (h) are code-only |
| Dashboard signal | E2E runs: MNY-05 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-06 Release of locked funds: refusals tested, positive path BLOCKED

| Field | Content |
| --- | --- |
| ID and title | MNY-06 Release of locked funds: refusals tested, positive path BLOCKED |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_6` with a USDT wallet holding 100 and nothing locked; user `e2e_mny_<run>_6h` with a USDT wallet holding 300 and one R2 hold of 100.25 made with the WDR-01 reserve command (locked 100.25, business operation id `OP`) |
| Caller | `matrix-payment` (the route also allows `matrix-api`) |
| Input | `POST /api/v1/wallets/{user}/release`, fresh key: (a) wallet `_6`, body `{"amount":"1","currency":"USDT"}`; (b) wallet `_6`, body with `"reference":"nolock"`; (c) wallet `_6h`, body `{"amount":"100.25","currency":"USDT","reference":"<OP>"}`; (d) wallet `_6`, `{"amount":"0","currency":"USDT"}` |
| Expected response | (a) 404 `lock_not_found`; (b) 404 `lock_not_found`; (c) 404 `lock_not_found`; (d) 422 `invalid_amount` |
| Expected state | `_6` holds 100 and has one row; `_6h` still holds 300 with locked 100.25 and one active lock; no `release` row |
| Must not happen | a `release` row; a changed `locked_balance`; the R2 hold released through the legacy route |
| Verification | API read-back (`locked_balance`) after each refusal; database `balance_locks` of `_6h` still `active` with amount `100.25 x 10^18`, `wallets.locked_balance` unchanged |
| Source of the expected value | BLOCKED positive path (release locked funds, release more than locked): the plain lock that this route releases is created only by an internal call, there is no HTTP route for it (`router.ex` has none); the only lock an HTTP call creates is the R2 withdrawal hold `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/domain.ex:489-504`, and the legacy release does not own it (`lib/casino_wallet/transaction_runtime/transaction_steps/locking.ex:324-330, 351-356`). Reachable refusals: route `router.ex:232`, controller `wallet_controller.ex:186-202`, `lock_not_found` `error_response.ex:88`, amount `:50`. Observed on the lab 2026-11-24 for (a), (b) and (c) with the right reference. Docs vs code: the design lists "release locked funds; release more than locked" as testable; by the code no HTTP path produces a releasable lock |
| Dashboard signal | E2E runs: MNY-06 PASS (refusals); Coverage: positive path BLOCKED, blocker cited |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-07 USDT accepts at most 6 decimals (earlier defect 1)

| Field | Content |
| --- | --- |
| ID and title | MNY-07 USDT accepts at most 6 decimals (earlier defect 1) |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_7` with a USDT wallet holding 0; the lab catalogue says USDT has 6 decimals (`ref_currencies.decimals` = 6) |
| Caller | `matrix-payment` |
| Input | (a) credit amount `1.1234567` (7 fractional digits), fresh key; (b) credit amount `1.123456` (6 digits), fresh key |
| Expected response | (a) 422 `invalid_amount`; (b) 200 `{"status":"ok","balance":"1.123456",...}` |
| Expected state | after (a): balance 0 and no row; after (b): balance `1.123456`, one `credit` row of `1.123456` (database `1123456000000000000`) |
| Must not happen | a stored amount with more than 6 fractional digits for USDT; a balance of `1.1234567` |
| Verification | API read-back, ledger, database (the stored integer is a multiple of `10^12`) |
| Source of the expected value | earlier observation 2026-11-16 (design, defect 1): USDT accepted 7 decimals although the catalogue gives it 6. The catalogue value is `lib/casino_wallet/policy/ref_currencies.ex:16` and the lab row. The wallet code uses one scale of 18 for every currency and no code compares an amount with the currency decimals (`lib/casino_wallet/financial_kernel/money.ex:19-20, 130-137`; no other use of `decimals` in `lib/`). Re-observed on the lab 2026-11-24: (a) answered 200 and balance `201.1234567`, the defect reproduces by the code and on the lab. The refusal code `invalid_amount` is not written in any wallet source: it is the code the same validator gives for 19 digits (`request_params.ex:41-47`). Accepted as written by Bogdan (approval item D, D-W04): 422 `invalid_amount`. Per D-W19 the journey step FAILs while the wallet accepts the amount; it becomes KNOWN only after Bogdan confirms |
| Dashboard signal | E2E runs: MNY-07 FAIL until confirmed, then KNOWN, FIXED when corrected |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### MNY-08 16 parallel debits of 1 on a balance of 10

| Field | Content |
| --- | --- |
| ID and title | MNY-08 16 parallel debits of 1 on a balance of 10 |
| Priority | P1 |
| Preconditions | user `e2e_mny_<run>_8` with a USDT wallet holding 10 (credited once), no bet limit |
| Caller | `matrix-payment` |
| Input | 16 simultaneous `POST /api/v1/wallets/{user}/debit` requests, amount `1`, currency `USDT`, 16 different keys |
| Expected response | exactly 10 answers 200 (balances after each are the distinct values 9, 8, ..., 0 in some order) and exactly 6 answers 422 `{"error":"insufficient_funds","balance_type":"real"}`; no other status |
| Expected state | balance 0; 10 `debit` rows of 1 forming the chain 10 -> 9 -> ... -> 0 with no gap; no row for the 6 refusals; `total_wagered` 10 |
| Must not happen | a balance below 0; more than 10 successful debits; a row whose `balance_before` is not the previous `balance_after` |
| Verification | API read-back; ledger chain (`chain_breaks` empty); database `wallets.real_balance` 0 and `real_balance >= 0`, 10 debit rows plus the setup credit |
| Source of the expected value | one process serialises the wallet `lib/casino_wallet/transaction_runtime/handlers.ex:42-48`; funds check `commands.ex:285-292` -> `rules.ex:128-135`; the real balance is also checked non-negative by the changeset `lib/casino_wallet/transaction_runtime/persistence/wallet_schema.ex:189-201`; codes `error_response.ex:46, 156-160`. Design catalogue MNY-08: 10 succeed, 6 refused. Observed on the lab 2026-11-24: 10 x 200, 6 x 422 `insufficient_funds`, final balance 0 |
| Dashboard signal | E2E runs: MNY-08 PASS; Wallet invariants: 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

GPL setup (named once, used by GPL-01 to GPL-07; each card still names its own user and amounts). Nothing here has run on the lab yet: the lab holds no gameplay policy today (`GET /api/v1/wallets/{user}/gameplay-sources` answered 503 `policy_unavailable` on 2026-11-24), the policy is delivered by the S2 policy task (D-W24, RabbitMQ default exchange, queue `gameplay-policy-events`, event `gameplay.policy.published`), and one lab test provider id is used in the claim and in the policy. The cards are written from the contract, so every GPL value below is marked "contract and code, not observed".

- Policy: schema `r1.gameplay-policy.v1`, `rateProtection` `{"enabled":false}`, `sourceCash` with `contractVersion` `source-cash-v1`, `fundingMode` `cash_only`, `enabled` true, `gameplayCurrencies` `[{"currency":"USDT","enabled":true}]`, `sourceToGameplayPairs` `[]` (a crypto-direct launch needs no pair entry, `docs/contracts/gameplay-api-v1.md` Launch), and one fresh `providerCurrencySupport` entry for the lab game, provider and environment `development` with `supported` true and an `expiresAt` far enough ahead for the whole run (`lib/casino_wallet/gameplay/rules/source_cash_policy.ex:14-80, 117-140`).
- Caller: `matrix-games` token carrying the claim `wallet_gameplay_session` with exactly `version` `gameplay-auth-v1`, `player_id` = the user, `allowed_operations` (the operations the card uses), `origin_provider_id` = the lab test provider, `origin_environment` = `development` = the token `env` (`lib/casino_wallet_web/authentication/service_auth/seamless_gameplay_claims.ex:15-75`). `policy_version` and `policy_hash` for launch come from `gameplay-sources` (matrix-api).
- Player: `e2e_gpl_<run>_*` created by `matrix-api`; the claimed `player_id` is the `user_id` (create sets `player_id` = `user_id`, `lib/casino_wallet/transaction_runtime/mutations.ex:27-38`); `source_wallet_id` is the `id` of the creation answer; funds come from one `matrix-payment` credit (at most 5000 per UTC day, `mutations.ex:16`).
- Error bodies of the money routes are `{"error": <code>, "retryable": <bool>}`; plug-level errors (idempotency, auth) are `{"error": <code>}` only (`controllers/gameplay_json.ex:116`, `docs/contracts/gameplay-api-v1.md` Errors).

### GPL-01 Launch, bind and read the balance of a seamless session

| Field | Content |
| --- | --- |
| ID and title | GPL-01 Launch, bind and read the balance of a seamless session |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_1` with a USDT wallet holding 100 (credited once); claim operations `launch_session`, `bind_session`, `read_session_balance` |
| Caller | `matrix-api` for the source read, then `matrix-games` with the session claim |
| Input | (a) `GET /api/v1/wallets/{user}/gameplay-sources?game_id=<G>&provider_id=<P>&provider_environment=development&accepted_currencies=USDT`; (b) `POST /api/v1/gameplay/sessions`, `Idempotency-Key: L`, body `{"launch_attempt_id":"L","source_wallet_id":"<wallet id>","game_id":"<G>","provider_id":"<P>","provider_environment":"development","accepted_currencies":["USDT"],"policy_version":"<from a>","policy_hash":"<from a>"}`; (c) the same launch again; (d) `POST .../sessions/{session_id}/bind`, fresh key, body `{"provider_session_id":"PS","provider_id":"<P>","game_id":"<G>"}`; (e) `GET .../sessions/{session_id}/balance`; (f) the launch of (b) once more |
| Expected response | (a) 200, one candidate: `source_currency` `USDT`, `free_balance` `100`, `gameplay_currency` `USDT`, `selection` `native`, `eligible` true, `reason` null, plus `policy_version` and `policy_hash`; (b) 201 `{"session_id":<uuid>,"status":"pending","gameplay_currency":"USDT","source_wallet_id":<id>,"source_currency":"USDT","provider_session_id":null}`; (c) 201 with `x-idempotent-replayed: true` and the same body; (d) 200 with `status` `active` and `provider_session_id` `PS`; (e) 200 with `balance` `100`, `currency` `USDT`, `rate_source` `identity`, `rate` an object whose `numerator` equals its `denominator`, `as_of` an ISO 8601 UTC instant, `expires_at` null; (f) 201 with `x-idempotent-replayed: true` and the body of (b) (`status` `pending`, the cached answer, although the session is active now) |
| Expected state | one session row for the player: `status` `active`, `provider_session_id` `PS`, `gameplay_currency` `USDT`, `source_wallet_id` the wallet, `launch_attempt_id` `L`; wallet balance 100 and one transaction row (the setup credit); no `wallet_operations` row for launch, bind or balance |
| Must not happen | money movement; a second session for the same launch attempt; a balance other than 100 |
| Verification | API read-back of wallet and balance; ledger (one row); database: `wallet_source_cash_sessions` row (status, ids) and `wallet_operations` count unchanged for the player |
| Source of the expected value | `docs/contracts/gameplay-api-v1.md` sections Operations, Launch (response kinds), Bind, Balance, Source candidates; routes `router.ex:149-167`; controller `controllers/gameplay_controller.ex:52-76`; launch rules `lib/casino_wallet/gameplay/use_cases/launch.ex:103-166`; invariants "launch, bind and balance move no money and write no `wallet_operations` row" (contract Invariants); the cached launch answer is replayed unchanged (contract Launch, "Redis replay"). (rec) earlier suite: launch 201, bind 200 `active`, balance equals the deposit: CONFIRMED in the contract. Contract and code, not observed (no policy on the lab yet) |
| Dashboard signal | Gameplay: one session `active`, 0 money rows; E2E runs: GPL-01 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### GPL-02 Seeded rounds of bets, wins and refunds match an exact Decimal model

| Field | Content |
| --- | --- |
| ID and title | GPL-02 Seeded rounds of bets, wins and refunds match an exact Decimal model |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_2` with a USDT wallet holding 1000 (credited once); a bound session as in GPL-01 with operations `place_bet`, `record_win`, `refund_bet`; seed printed at start (default 500 rounds, D-W24; the seed and the round count are arguments) |
| Caller | `matrix-games` with the session claim |
| Input | per round `i` (random generator seeded, stakes and wins are `Decimal` with at most 6 decimals): `POST .../sessions/{id}/bets` with `Idempotency-Key` = command id `bet-<i>`, body `{"round_id":"r<i>","provider_transaction_id":"ptx-bet-<i>","amount":"<stake>"}`; then one of: no win; `POST .../wins` (`win-<i>`, `{"round_id":"r<i>","provider_transaction_id":"ptx-win-<i>","amount":"<win>"}`); `POST .../refunds` (`refund-<i>`, `{"round_id":"r<i>","provider_transaction_id":"ptx-refund-<i>","original_provider_transaction_id":"ptx-bet-<i>"}`); and about 1 round in 20 a stake above the model balance |
| Expected response | every bet that fits the model balance: 200 `outcome` `committed`, `kind` `bet`, `game_amount` = `wallet_amount` = the stake, `rate_source` `identity`, `balance` = model balance after the bet; every win: 200 `outcome` `settled`, `kind` `win`, `balance` = model; every full refund: 200 `outcome` `settled`, `kind` `refund`, `wallet_amount` = the stake, `balance` = model; every oversized stake: 422 `{"error":"insufficient_funds","retryable":false}` and the model unchanged. `balance` always equals the model to the last digit |
| Expected state | wallet `real_balance` = the model result; one transaction row per committed command (`debit` reference `bet`, `credit` reference `win` or `refund`) whose `balance_before` is the previous `balance_after`; one journal per committed command, each with equal debit and credit totals; no row for a refusal |
| Must not happen | a response balance different from the model by even 1 unit of 10^-18; a row for a refused bet; a double posting for a replayed command id; a negative balance |
| Verification | API read-back (wallet, session balance) after every 50 rounds and at the end; ledger chain and sums; database `real_balance` and the journal totals; INV-01 to INV-04 pass afterwards; the printed seed reproduces the run |
| Source of the expected value | `docs/contracts/gameplay-api-v1.md` sections Bet, win and refund (W3), Success, Errors; identity rate means 1:1 (contract Invariants); a refund credits exactly the units the bet debited `lib/casino_wallet/gameplay/use_cases/settle_outcome.ex:135-162`; bet admission checks funds `real - locked` `lib/casino_wallet/transaction_runtime/transaction_steps/gameplay_debit.ex:88-110`; win and refund credit `gameplay_credit.ex:58-70`; the error bodies `lib/casino_wallet/gameplay/contracts/seamless_errors.ex:44-76`. (rec) earlier suite: every response balance equals the model. Contract and code, not observed (no policy on the lab yet) |
| Dashboard signal | Gameplay: bets, wins, refunds and refusals match the run; Wallet invariants: 0 violations; E2E runs: GPL-02 PASS with the seed |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### GPL-03 Stakes of zero, below zero and above the balance are refused

| Field | Content |
| --- | --- |
| ID and title | GPL-03 Stakes of zero, below zero and above the balance are refused |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_3` with a USDT wallet holding 50; bound session with `place_bet` and `read_session_balance` |
| Caller | `matrix-games` with the session claim |
| Input | `POST .../sessions/{id}/bets`, body with `round_id`, `provider_transaction_id` (new each time) and `amount`: (a) `"0"`; (b) `"-1"`; (c) `"50.01"`; (d) `"abc"` |
| Expected response | (a) 422 `{"error":"invalid_amount","retryable":false}`; (b) the same; (c) 422 `{"error":"insufficient_funds","retryable":false}`; (d) 422 `{"error":"invalid_amount","retryable":false}` |
| Expected state | balance 50 after every refusal; one transaction row (the setup credit); no `wallet_operations` row for a bet |
| Must not happen | a debit row; a changed balance; a committed round |
| Verification | session balance read-back (`balance` `50`) and wallet read-back after each refusal; ledger; database `wallets.real_balance` `50 x 10^18` |
| Source of the expected value | amount parsing `controllers/gameplay_controller.ex:167-169` -> `request_params.ex:41-47`; funds before limit `lib/casino_wallet/transaction_runtime/transaction_steps/gameplay_debit.ex:88-110`; codes and bodies `seamless_errors.ex:44-76`; contract Errors table (422). (rec) 422 `invalid_amount`, `insufficient_funds`: CONFIRMED in the contract. Contract and code, not observed (no policy on the lab yet) |
| Dashboard signal | Gameplay: refusals counted; E2E runs: GPL-03 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### GPL-04 A partial refund and a second refund are refused

| Field | Content |
| --- | --- |
| ID and title | GPL-04 A partial refund and a second refund are refused |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_4` with a USDT wallet holding 100; bound session with `place_bet` and `refund_bet`; one committed bet of 10 (round `r1`, provider transaction `ptx-b1`), balance 90 |
| Caller | `matrix-games` with the session claim |
| Input | `POST .../sessions/{id}/refunds`, fresh key, body with `round_id` `r1`: (a) `provider_transaction_id` `ptx-r1`, `original_provider_transaction_id` `ptx-b1`, `amount` `"4"`; (b) same ids without `amount`; (c) a new command id and `provider_transaction_id` `ptx-r2`, `original_provider_transaction_id` `ptx-b1`; (d) `original_provider_transaction_id` `ptx-unknown`, round `r9`; (e) then a bet of 1 on round `r9` with `provider_transaction_id` `ptx-unknown` |
| Expected response | (a) 422 `{"error":"refund_amount_mismatch","retryable":false}`; (b) 200 `outcome` `settled`, `kind` `refund`, `wallet_amount` `10`, `balance` `100`; (c) 409 `{"error":"outcome_identity_conflict","retryable":false}`; (d) 200 `{"outcome":"cancelled"}` (that field only); (e) 409 `{"error":"bet_cancelled","retryable":false}` |
| Expected state | balance 100 after (b) and unchanged after (c), (d), (e); rows: setup credit, `debit 10`, one `credit 10` (reference `refund`); no row for (a), (c), (d), (e) |
| Must not happen | a second refund credit (balance 110); a credit for (a); money for (d) |
| Verification | session balance and wallet read-back after each step; ledger (three rows); database `wallet_source_cash_outcomes`: one `refund` row `settled` for `ptx-b1`, one `cancelled` for `ptx-unknown` |
| Source of the expected value | full-stake rule and cancelled refund `lib/casino_wallet/gameplay/use_cases/settle_outcome.ex:1-30, 135-162`; one refund per bet and provider transaction identity `lib/casino_wallet/gameplay/persistence/seamless_outcome_state.ex:314-344` -> `seamless_errors.ex:63`; codes `seamless_errors.ex:51, 59, 63`; contract Bet, win and refund (W3) and Errors. (rec) earlier suite: 422 `refund_amount_mismatch`, a second refund 409: the 409 code is `outcome_identity_conflict` by the code (the earlier note had no code). Contract and code, not observed (no policy on the lab yet); (c) rests on the unique indexes `_refund_once_uq` and `_provider_uq` named in `seamless_outcome_state.ex:314-316` and is the one value to watch |
| Dashboard signal | Gameplay: refusals counted; E2E runs: GPL-04 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### GPL-05 The same key with a different body never debits twice

| Field | Content |
| --- | --- |
| ID and title | GPL-05 The same key with a different body never debits twice |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_5` with a USDT wallet holding 100; bound session with `place_bet` |
| Caller | `matrix-games` with the session claim |
| Input | `POST .../sessions/{id}/bets` with `Idempotency-Key: C1`: (a) body `{"round_id":"r1","provider_transaction_id":"ptx-1","amount":"5"}`; (b) the identical request; (c) the same key `C1` with `amount` `"6"`; (d) a new key `C2` with `provider_transaction_id` `ptx-1` and `amount` `"5"` |
| Expected response | (a) 200 `outcome` `committed`, `balance` `95`; (b) 200 with `x-idempotent-replayed: true`, the same body and balance `95`; (c) 409 `idempotency_replay_conflict`; (d) 409 `provider_transaction_conflict` with `retryable` false |
| Expected state | balance 95; rows: setup credit and exactly one `debit 5` (100 -> 95); exactly one `wallet_operations` row for command `C1` |
| Must not happen | a second debit; a balance of 90 or 89; a row for (c) or (d) |
| Verification | session balance and wallet read-back after each step; ledger (two rows); database `wallet_operations` rows for the player and `real_balance` `95 x 10^18` |
| Source of the expected value | contract Idempotency (Redis replay, different body 409, durable claim per command id) and Bet, win and refund (W3); plug `authentication/idempotency.ex:177-195`, code `error_response.ex:54` (the plug answer has no `retryable`); `provider_transaction_conflict` `seamless_errors.ex:60`. (rec) not recorded. Contract and code, not observed (no policy on the lab yet); (d) is the contract's code for a provider transaction held by another command and is the value to watch |
| Dashboard signal | Gameplay: refusals counted; Money flow: one debit; E2E runs: GPL-05 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### GPL-06 After the session is closed a bet is refused, an earlier round still settles

| Field | Content |
| --- | --- |
| ID and title | GPL-06 After the session is closed a bet is refused, an earlier round still settles |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_6` with a USDT wallet holding 100; bound session with `place_bet`, `record_win`, `read_session_balance`, `bind_session`, `close_session`; one committed bet of 10 (round `r1`, `ptx-b1`), balance 90 |
| Caller | `matrix-games` with the session claim |
| Input | (a) `POST .../sessions/{id}/close`, `Idempotency-Key: C-close`, body `{"command_id":"C-close","reason":"player_exit"}`; (b) `POST .../bets` for round `r2`, `ptx-b2`, amount `5`; (c) `GET .../balance`; (d) `POST .../wins` for round `r1`, `ptx-w1`, amount `25`; (e) a second close with `command_id` `C-close-2` and `reason` `game_switch` |
| Expected response | (a) 200 with `result` `closed`, `close_reason` `player_exit` and the session fields (`status` `closed`); (b) 409 `{"error":"session_closed","retryable":false}`; (c) 409 `session_closed`; (d) 200 `outcome` `settled`, `kind` `win`, `balance` `115`; (e) 200 with `result` `closed` and `close_reason` `player_exit` (the first reason is kept) |
| Expected state | session `closed` with `close_reason` `player_exit`, `closed_by` `games`, `close_command_id` `C-close`; balance 115 after (d); rows: setup credit, `debit 10`, `credit 25` (reference `win`); no row for (b) |
| Must not happen | a debit for (b); a reopened session; a lost win for a round that started before the close |
| Verification | wallet read-back after each step; ledger (three rows); database `wallet_source_cash_sessions` row (`status`, `closed_at`, `close_reason`, `closed_by`, `close_command_id`) and `real_balance` `115 x 10^18` |
| Source of the expected value | contract Close (reasons, `result`, first reason kept), Invariants ("a closed session never reopens; bind and balance on it are 409 `session_closed`") and Bet, win and refund (W3) ("wins and refunds settle ... for rounds that started before the session closed"); `controllers/gameplay_controller.ex:90-100, 192-205`; `seamless_errors.ex:50`. (rec) earlier suite: close 200 `closed`, bet 409 `session_closed`. Contract and code, not observed (no policy on the lab yet) |
| Dashboard signal | Gameplay: one session `closed`; E2E runs: GPL-06 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### GPL-07 Lifetime counters follow seamless play (earlier defect 3)

| Field | Content |
| --- | --- |
| ID and title | GPL-07 Lifetime counters follow seamless play (earlier defect 3) |
| Priority | P1 |
| Preconditions | GPL setup; user `e2e_gpl_<run>_7` with a USDT wallet holding 100 and `total_wagered` and `total_won` both 0; bound session with `place_bet`, `record_win` and `refund_bet` |
| Caller | `matrix-games` with the session claim; `matrix-api` for the read |
| Input | bet 10 (round `r1`, `ptx-b1`), bet 7.5 (round `r2`, `ptx-b2`), win 25 on round `r1` (`ptx-w1`), full refund of the bet `ptx-b2` (round `r2`, `ptx-r2`, no `amount`); then `GET /api/v1/wallets/{user}?currency=USDT` |
| Expected response | the four money calls answer 200 (`balance` 90, 82.5, 107.5, 115); the wallet read answers 200 with `real_balance` `115`, `total_wagered` `17.5`, `total_won` `32.5` (win 25 + refund 7.5) |
| Expected state | `wallets.total_wagered` = `17.5 x 10^18` and `total_won` = `32.5 x 10^18`; rows `debit 10`, `debit 7.5`, `credit 25` (reference `win`), `credit 7.5` (reference `refund`) |
| Must not happen | counters left at 0 while the balance moved |
| Verification | API read-back of the counters, database columns `total_wagered` and `total_won`, ledger rows summed by reference (`bet` for wagered; `win` and `refund` for won) equal the counters |
| Source of the expected value | earlier observation 2026-11-16 (design, defect 3): seamless play did not update `total_wagered` and `total_won`. The counters are the wallet's lifetime counters (`docs-blueprint/wallet-api/platform/balances/data-model.md:58`, which names them; the rule that defines them is in code); per the counter rules a `bet` debit adds to `total_wagered` and a `win` or `refund` credit adds to `total_won` (`lib/casino_wallet/transaction_runtime/persistence/lifetime_counters.ex:27-40`, refunds at line 30; backfill definition `priv/repo/migrations/20260521090000_add_wallet_lifetime_counters.exs`). Approval amendment B (D-W04): expected `total_won` includes the refund. The plain debit and credit paths apply the rule (observed on the lab 2026-11-24: a plain debit of 1 gave `total_wagered` 1); the seamless lanes write only `real_balance` (`lib/casino_wallet/transaction_runtime/transaction_steps/gameplay_debit.ex:97-103` and `gameplay_credit.ex:64-70`), so by the code the defect reproduces. Per D-W19 the step FAILs while the counters stay 0 and becomes KNOWN only after Bogdan confirms |
| Dashboard signal | E2E runs: GPL-07 FAIL until confirmed, then KNOWN, FIXED when corrected |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

CBK setup (named once, used by CBK-01 to CBK-05; each card still names its own user and amounts). Callbacks cannot run on the lab today: its ingress profile is empty, so every callback answers 403 `provider_ingress_scope_unknown` (observed 2026-11-24). The S2 lab-settings task adds one test provider to `WALLET_PROVIDER_INGRESS_JSON` (D-W24); the cards below are written from the code and the wallet's own callback notes.

- Ingress profile entry: `{"tenant_id":"115ae229-4868-4726-8fbc-94c0b551750f","provider_id":"<P>","mode":"direct"}` (`docs/operations/provider-ingress.md`, Profile schema and Lane behaviour). The gate runs before the provider check (`endpoint.ex:6-7`).
- Credential: `POST /api/v1/admin/providers/<P>/credentials` by `matrix-api` (`router.ex:206`) with `public_key_pem` (an RSA public key the journey generates), `ip_whitelist` (a list of CIDR ranges that contains the source address the wallet sees, `172.24.0.1` on the lab host network was seen in a security event), `signature_algorithm` defaults to `rsa_sha256`; answer 201 `{"status":"ok","data":{...}}` (`controllers/provider_admin_controller.ex:32-43`, `authentication/provider/credential.ex:54-83`).
- Request: raw JSON bytes, headers `x-tenant-id`, `x-provider-id`, `x-provider-signature` = base64 RSA-SHA256 over exactly those bytes, and `Idempotency-Key` equal to `transaction_id` (a different key is the answer `idempotency_key_mismatch`, `controllers/game_callback_controller.ex:328-337`); the harness `provider_callback(..., idem=<transaction_id>)` must pass it.
- Answers: success is 200 `{"status":"ok","balance":"<real balance>","currency":"USDT"}`. A business refusal of the callback controller is also HTTP 200 with `{"status":"error","code":"<reason>"}`; only `bet_not_found` and `original_transaction_not_found` are 404 and a full pending queue is 503 (`game_callback_controller.ex:361-376`). Authentication refusals are 4xx with `{"status":"error","code":"<UPPER CASE>"}` (`authentication/provider_auth.ex:22-41`). A bet answers the balance after the bet; a win and a rollback answer the current real balance (`game_callback_controller.ex:292-298`).

### CBK-01 Signed bet, win and rollback keep balances equal to the model

| Field | Content |
| --- | --- |
| ID and title | CBK-01 Signed bet, win and rollback keep balances equal to the model |
| Priority | P1 |
| Preconditions | CBK setup; user `e2e_cbk_<run>_1` with a USDT wallet holding 100 (credited once) |
| Caller | the signed provider `<P>` |
| Input | `POST /api/wallet/<action>` with body keys `player_id` = the user, `currency` `USDT`: (a) `bet`, `round_id` `R1`, `game_id` `G`, `transaction_id` `b1`, `amount` `"10"`; (b) `win`, `R1`, `w1`, `"15"`; (c) `bet`, `R2`, `G`, `b2`, `"7"`; (d) `rollback`, `round_id` `R2`, `transaction_id` `rb2` (no amount: the original bet is found by the round) |
| Expected response | (a) 200 `{"status":"ok","balance":"90","currency":"USDT"}`; (b) 200 balance `105`; (c) 200 balance `98`; (d) 200 balance `105` |
| Expected state | wallet `real_balance` 105; rows in order: `debit 10` (100 -> 90, reference `bet`), `credit 15` (90 -> 105, reference `win`), `debit 7` (105 -> 98, reference `bet`), `reverse 7` (98 -> 105, reference `rollback`, metadata `original_event_id` = the id of the `b2` row) |
| Must not happen | a row that is not listed; a balance other than the model after any step |
| Verification | API read-back after each step; ledger chain; database `real_balance` `105 x 10^18` and the rows above |
| Source of the expected value | callbacks `controllers/game_callback_controller.ex:42-45, 73-76, 103-106`; the callback `transaction_id` is the idempotency key (`:328-337`); a bet debits the real balance, a win credits it without deposit accounting, a rollback appends a compensation `docs-referinta/modules/07-rw-game-callbacks/00-overview.md:10-19`; the rollback finds its bet by round `lib/casino_wallet/gameplay/use_cases/callback_refund_guard.ex:24-31, 62-75`; saga `lib/casino_wallet/transaction_runtime/transaction_steps/reverse.ex:85-103`. (rec) earlier suite: balances match the model. Code and wallet notes, not observed (no ingress entry on the lab yet) |
| Dashboard signal | Gameplay: bets, wins and refunds match the run; E2E runs: CBK-01 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### CBK-02 A bet and a win re-sent unchanged post nothing twice

| Field | Content |
| --- | --- |
| ID and title | CBK-02 A bet and a win re-sent unchanged post nothing twice |
| Priority | P1 |
| Preconditions | CBK setup; user `e2e_cbk_<run>_2` with a USDT wallet holding 100 |
| Caller | the signed provider `<P>` |
| Input | (a) `bet` `R1`, `G`, `b1`, `"10"`; (b) the same bytes again (same signature, same `Idempotency-Key` `b1`); (c) `win` `R1`, `w1`, `"15"`; (d) the same bytes again |
| Expected response | (a) 200 balance `90`; (b) 200 with header `x-idempotent-replayed: true` and body balance `90`; (c) 200 balance `105`; (d) 200 with `x-idempotent-replayed: true` and body balance `105` |
| Expected state | balance 105; exactly two rows: `debit 10` and `credit 15`; one `gameplay_debit` journal and one win journal |
| Must not happen | a third row; balance 95 or 120; a second journal for a replay |
| Verification | API read-back after each step; ledger (two rows); database event and journal counts for the keys `b1` and `w1` |
| Source of the expected value | a retry with a matching stored event answers the stored balance and sets the header `controllers/game_callback_controller.ex:275-286`; the match rule (type, reference, amount, selected metadata) `controllers/game_callback_request.ex:91-99, 153-198`; the cache path `authentication/idempotency.ex:177-195`; wallet notes `docs-referinta/modules/07-rw-game-callbacks/00-overview.md:10-13`. (rec) earlier suite: replay, no second posting. Code and wallet notes, not observed (no ingress entry on the lab yet) |
| Dashboard signal | Gameplay: replays counted; Money flow: one debit and one credit; E2E runs: CBK-02 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### CBK-03 A bet re-sent with a changed amount is a conflict and posts nothing

| Field | Content |
| --- | --- |
| ID and title | CBK-03 A bet re-sent with a changed amount is a conflict and posts nothing |
| Priority | P1 |
| Preconditions | CBK setup; user `e2e_cbk_<run>_3` with a USDT wallet holding 100 |
| Caller | the signed provider `<P>` |
| Input | (a) `bet` `R1`, `G`, `b1`, `"10"`; (b) the same `transaction_id` `b1` with `amount` `"12"` (new signature over the new bytes); (c) the same `b1` with `round_id` `R9` and amount `"10"` |
| Expected response | (a) 200 balance `90`; (b) HTTP 200 `{"status":"error","code":"idempotency_replay_conflict"}`; (c) HTTP 200 `{"status":"error","code":"idempotency_replay_conflict"}` |
| Expected state | balance 90; exactly one `debit 10` row for key `b1` |
| Must not happen | a debit of 12; a second row; balance 88 or 80 |
| Verification | API read-back after each step; ledger (two rows including the setup credit); database rows with key `b1` |
| Source of the expected value | a stored event with another amount or round does not match, so the answer is the conflict `controllers/game_callback_controller.ex:275-286` (the refusal branch calls `callback_error(conn, :idempotency_replay_conflict)`), status 200 for every reason except the two 404 and the 503 `:368-371`; match rule `game_callback_request.ex:91-99, 153-198`; wallet notes: "a changed payload conflicts rather than returning an unrelated cached success" `docs-referinta/modules/07-rw-game-callbacks/00-overview.md:12-13`. (rec) design: contract source named `07-rw-game-callbacks`, no value recorded; the value is taken from the code. Docs vs code: the conflict is an HTTP 200 body, not a 409, unlike the `/api/v1` routes. Code and wallet notes, not observed (no ingress entry on the lab yet) |
| Dashboard signal | Gameplay: conflicts counted; E2E runs: CBK-03 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### CBK-04 Unsigned and wrongly signed callbacks are refused

| Field | Content |
| --- | --- |
| ID and title | CBK-04 Unsigned and wrongly signed callbacks are refused |
| Priority | P1 |
| Preconditions | CBK setup for provider `<P>`; user `e2e_cbk_<run>_4` with a USDT wallet holding 100; a second provider id `<U>` that is not in the ingress profile |
| Caller | none or a wrong signature, never the signed provider `<P>` for a valid body |
| Input | `POST /api/wallet/bet` with a valid bet body (`R1`, `G`, `u1`, amount `"10"`) and: (a) headers of provider `<U>`, no signature; (b) no `x-tenant-id` header; (c) provider `<P>`, no `x-provider-signature`; (d) provider `<P>`, a signature made over other bytes; (e) provider `<P>`, `x-provider-signature` `not-base64!`; (f) provider `<P>`, two `x-provider-signature` headers |
| Expected response | (a) 403 `{"error":"provider_ingress_scope_unknown"}`; (b) 400 `{"status":"error","code":"MISSING_TENANT_ID"}`; (c) 401 `{"status":"error","code":"MISSING_SIGNATURE"}`; (d) 401 `{"status":"error","code":"INVALID_SIGNATURE"}`; (e) 401 `{"status":"error","code":"INVALID_SIGNATURE_ENCODING"}`; (f) 400 `{"status":"error","code":"DUPLICATE_SIGNATURE_HEADER"}` |
| Expected state | balance 100 and one row; one `security_events` row for each of (b), (c), (d), (e), (f) (types `provider_rejected` for (b), `signature_rejected` for the others, `details.reason` the lower-case reason) and none for (a) |
| Must not happen | a debit row; a changed balance; a secret or the signature in an event row |
| Verification | API read-back after each refusal (balance 100, one row); database `security_events` counts by type and reason; `transaction_events` unchanged |
| Source of the expected value | ingress gate `authentication/provider_ingress.ex:45-72` (403 body at line 80) before the provider check, `endpoint.ex:6-7`; provider checks and the code table `authentication/provider_auth.ex:22-41, 76-92, 132-140`; audit types `authentication/provider/security_audit.ex:15-43, 75-87`. (rec) design: 401 `UNKNOWN_PROVIDER` on a dev build and 403 `provider_ingress_scope_unknown` on the release image: the lab runs the release image with the gate enforced, so (a) is 403 and `UNKNOWN_PROVIDER` only appears for a declared provider without a credential. Observed on the lab 2026-11-24 for (a) (403 `provider_ingress_scope_unknown`, empty profile) and (b) (400 `MISSING_TENANT_ID` and one `provider_rejected` row); (c) to (f) need the registered provider |
| Dashboard signal | Refusals: the run adds 5 security events (b to f); E2E runs: CBK-04 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### CBK-05 A rollback writes a ledger journal (earlier defect 2)

| Field | Content |
| --- | --- |
| ID and title | CBK-05 A rollback writes a ledger journal (earlier defect 2) |
| Priority | P1 |
| Preconditions | CBK setup; user `e2e_cbk_<run>_5` with a USDT wallet holding 100 |
| Caller | the signed provider `<P>` |
| Input | (a) `bet` `R1`, `G`, `b1`, `"10"`; (b) `rollback` `R1`, `rb1` |
| Expected response | (a) 200 balance `90`; (b) 200 balance `100` |
| Expected state | rows: `debit 10` (100 -> 90) and `reverse 10` (90 -> 100, reference `rollback`); exactly one journal whose `source_event_id` is the `debit` row (type `gameplay_debit`) and exactly one journal whose `source_event_id` is the `reverse` row, each with equal debit and credit totals (10) |
| Must not happen | a balance change without a journal; an unbalanced journal; a rollback row with no journal |
| Verification | API read-back; ledger; database join `ledger_journals.source_event_id = transaction_events.id` for both rows and the posting sums per journal |
| Source of the expected value | earlier observation 2026-11-16 (design, defect 2): a rollback restored the balance but wrote no journal. Requirement: one database transaction holds wallet, ledger, audit and notification intent `docs/architecture/transaction-model.md:15`, and every financial commit has journals `docs-referinta/modules/05-rw-transaction-ledger/00-overview.md:16-23`. The code has no ledger step in the reversal saga (`lib/casino_wallet/transaction_runtime/transaction_steps/reverse.ex:85-103`, the credit and debit sagas in the same folder have one at `credit.ex:73` and `debit.ex:85`), and the wallet's own note says "W-108 ledger coverage is not yet universal: reverse wiring ... remain separate tasks" (`docs-referinta/modules/05-rw-transaction-ledger/00-overview.md:50-51`). Re-observed on the lab 2026-11-24 through the same saga with `POST .../reverse`: the `reverse` row has 0 journals while the credit and the debit rows have one each. Docs vs code: `transaction-model.md` is marked "refactoring target; verify implementation before claiming conformance", so the doc and the code disagree and the owner's note names the gap. Per D-W19 the step FAILs while no journal exists and becomes KNOWN only after Bogdan confirms (accepted as written, approval gate D-W04: a FAIL goes to a QUESTION) |
| Dashboard signal | Wallet invariants: 0 violations (a missing journal is not counted there, see INV-04); E2E runs: CBK-05 FAIL until confirmed, then KNOWN, FIXED when corrected |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### CBK-06 A refused callback leaves the connection usable (wallet reads or discards the refused body, or closes the connection)

| Field | Content |
| --- | --- |
| ID and title | CBK-06 A refused callback leaves the connection usable (wallet reads or discards the refused body, or closes the connection) |
| Priority | P1 |
| Preconditions | CBK setup for provider `<P>`; user `e2e_cbk_<run>_6` with a USDT wallet holding 100 |
| Caller | none valid: a wrong signature header, never the signed provider `<P>` for a valid body |
| Input | on ONE keep-alive connection, `POST /api/wallet/bet` (valid bet body `R1`, `G`, `u1`, amount `"10"`, provider `<P>`) with `x-provider-signature: not-base64!` where the headers and the body are written in two separate writes (as httpx/h11 does), then a valid `GET` wallet read on the same connection |
| Expected response | the refusal (401, exact code as CBK-04 (e): `{"status":"error","code":"INVALID_SIGNATURE_ENCODING"}`) and then the read answers 200 with the right balance (100); or the server closes the connection after the refusal (the client then sees a clean close, never a 400 on the next request) |
| Expected state | balance 100 and one row (the setup credit); one `security_events` row of type `signature_rejected`, reason `invalid_signature_encoding` |
| Must not happen | the next valid request on the same connection answers 400 / is parsed from the leftover body; a debit row; a changed balance; the signature or a key in an event row |
| Verification | raw socket (no HTTP client), one connection, two writes for the refused request; the refusal's exact status and body; the next read's status and body; then API read-back, ledger and database as after every refusal; `security_events` by type and reason |
| Source of the expected value | wallet log `Bandit.HTTPError Request line HTTP error` after `Sent 401` (Bandit 1.14.1); probe 300/300 (control/s4/T3-A01-executor-handoff.md, QUESTION-2). Observed on the lab 2026-11-25: the wallet answers the refusal from the headers alone, does not read the body and keeps the connection open, so the next request on it answers `400 Bad Request` with an empty body. Confirmed wallet defect (Bogdan Voitenco, 2026-11-25, control/s4/ANSWER-2.md, D-W19): KNOWN only for exactly that signature (refusal 401, then 400 with an empty body on the same connection); FIXED when the read answers 200 or the connection is closed cleanly; anything else FAIL |
| Dashboard signal | Refusals: the run adds one more `signature_rejected` event (`invalid_signature_encoding`); E2E runs: CBK-06 KNOWN, FIXED when the wallet is corrected |
| Approved by | Bogdan Voitenco, 2026-11-25 (S4, ANSWER-2) |
| Approval date | 2026-11-25 |

WDR setup (named once, used by WDR-01 to WDR-14; each card still names its own user, operation id and amounts). Two models exist and they are not connected (D-W21). The R2 model (`POST /api/v1/wallet-commands`: reserve, release, settle) works on the lab. The legacy model (admin approve, reject, hold, assign, player cancel, withdrawal debit) acts only on rows of the `withdrawals` table, and nothing reachable over HTTP or RabbitMQ creates such a row. The legacy positive paths are therefore BLOCKED and their reachable refusals are tested.

- BLOCKER (verbatim, used by WDR-05 to WDR-10): no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled. Sources: the only creator is `request_withdrawal` (`lib/casino_wallet/transaction_runtime/mutations.ex:254`), which no controller or consumer calls (searched `lib/casino_wallet_web/` and the consumers on 2026-11-24); it refuses with `legacy_withdrawal_requests_disabled` unless the setting is true (`lib/casino_wallet/withdrawals/use_cases/request.ex:50-56`); the setting `WALLET_LEGACY_WITHDRAWAL_REQUESTS_ENABLED` defaults to false outside the test environment (`config/runtime.exs:134-149`) and the lab does not set it. No database insert is used to get around it (D-W21).
- R2 command (`r2.wallet.commands.v1`): `POST /api/v1/wallet-commands` by `matrix-payment`; header `Idempotency-Key` = body `idempotency_key` = body `command_id` = `payment-r2:<operation id>:<command kind>`; body keys `contract_version`, `command_id`, `tenant_id`, `brand_id`, `player_id`, `command_kind` (`withdrawal_reserve`, `withdrawal_release`, `withdrawal_settle`), `business_operation_id`, `idempotency_key`, `payload_fingerprint` (`sha256:` of the canonical JSON of `payload`: sorted keys, no spaces, no floats), `financial_context` (`operationId`, `tenantId`, `brandId`, `playerId`, `liabilityOwnerId`, `policyVersion`), `operation_data` `{}`, `payload`. The token carries the extra claims `capability` (`wallet.withdrawal.reserve`, `.release`, `.settle`), `player_id`, `command_kind`, `business_operation_id`, `payload_fingerprint`, `authorization_context_id` (`sha256:` of the canonical `financial_context`) and `authorization_policy_version`, equal to the server values (`lib/casino_wallet/withdrawals/contracts/command_contract.ex`, `lib/casino_wallet/swaps/contracts/command_authorization.ex`). The builder to mirror is the wallet's own `scripts/e2e/scenario.py:192-200, 280-333`; the lab policy version is `matrix-payment-e2e-policy-v1` (`docker-compose.yml:79-81`). A reserve whose player fee is 0 is rejected with `invalid_financial_terms` (observed, cause not traced): every card uses a fee of 0.25.
- Amounts: net payout 100 and fee 0.25 give a gross debit of 100.25 (`amount` objects `{"baseUnits18":"<integer>","currency":"USDT","value":"<decimal>"}`).
- Answers: the command route answers 200 with a receipt for every business outcome: `status` `committed`, `replayed` or `rejected` (a refusal carries `error_code`, no HTTP error); transport and authorization refusals are 4xx/5xx `{"error":<code>}` (`controllers/wallet_command_controller.ex:44-57, 107-141`).

### WDR-01 Reserve a withdrawal: funds are held, a replay answers `replayed`

| Field | Content |
| --- | --- |
| ID and title | WDR-01 Reserve a withdrawal: funds are held, a replay answers `replayed` |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_1` with a USDT wallet holding 300 (credited once, `daily_deposited` 300); operation id `op1`; net 100, fee 0.25, gross 100.25 |
| Caller | `matrix-payment` |
| Input | (a) the reserve command for `op1`; (b) the identical command again; (c) a reserve for `op1` with a new command id `k2` (new key, same terms); (d) `POST /api/v1/wallets/{user}/debit` amount `200` by `matrix-payment` while the hold exists |
| Expected response | (a) 200, `status` `committed`, `contract_version` `r2.wallet.receipts.v2`, `command_kind` `withdrawal_reserve`, `currency` `USDT`, `recovery_id` a UUID, `recovery_state` `reserve_committed_unclaimed`, `receipt_id`, `journal_batch_id`, `committed_at`, `posted_legs` = debit `player_available_liability` 100.25 then credit `player_held_liability` 100.25 (`amount_units` `100250000000000000000`), `resulting_balances` `[{"available_units":"199750000000000000000","currency":"USDT"}]`; (b) 200, `status` `replayed`, the same `receipt_id` and `recovery_id`; (c) 200, `status` `rejected`, `error_code` `operation_already_reserved`, `contract_version` `r2.wallet.receipts.v1`, no `recovery_id`; (d) 422 `{"error":"insufficient_funds","balance_type":"real"}` |
| Expected state | `real_balance` 300, `locked_balance` 100.25, `available_for_play` and `available_for_withdrawal` 199.75; one active `balance_locks` row (`lock_type` `withdrawal`, amount 100.25, `reference_id` `op1`); one `wallet_withdrawal_dispatch_fences` row `reserve_committed_unclaimed` (gross 100.25, `recovery_id` as the fence id); one committed `wallet_operations` row `withdrawal_reserve` (and a `rejected` row for (c)); one `reserve_create` journal with debit total = credit total = 100.25; no `transaction_events` row besides the setup credit |
| Must not happen | a second hold; real balance moving at reserve; a debit row for (d); `locked_balance` other than 100.25 |
| Verification | API read-back (balances) after each step; database: lock, fence, operations and the journal rows above, `wallets.locked_balance` `100.25 x 10^18` equal to the sum of active locks |
| Source of the expected value | route `router.ex:101-104`, controller `wallet_command_controller.ex:44-57`; reserve `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/domain.ex:146-177` (funds `real - locked` at `:281-290`, one reserve per operation `:306-316`, hold row `:489-504`); receipt shapes `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/receipt.ex:21-32, 67-89, 107-111`, `reserve_settlement/operation_result_writer.ex:99-125, 186-189`; replay status `reserve_settlement.ex:365-413`; the fence is created in the reserve transaction `lib/casino_wallet/withdrawals/use_cases/dispatch_fence.ex:106-140`; a plain debit sees only the free balance `rules.ex:128-135`. Observed on the lab 2026-11-24 for (a) to (d) |
| Dashboard signal | Money flow: one hold, 0 transaction rows; E2E runs: WDR-01 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-02 Reserve refusals: above the balance, unknown wallet, untrusted policy, wrong capability

| Field | Content |
| --- | --- |
| ID and title | WDR-02 Reserve refusals: above the balance, unknown wallet, untrusted policy, wrong capability |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_2` with a USDT wallet holding 300; operation ids `op2a` to `op2e`; a player `e2e_wdr_<run>_nobody` without a wallet |
| Caller | `matrix-payment` |
| Input | reserve commands: (a) `op2a` net 1000 fee 0.25 (gross 1000.25); (b) `op2b` for the player without a wallet; (c) `op2c` with `financial_context.policyVersion` and the claim `authorization_policy_version` both `other-policy`; (d) `op2d` with the claim `capability` `wallet.withdrawal.settle`; (e) `op2e` with header `Idempotency-Key` different from the body `idempotency_key` |
| Expected response | (a) 200, `status` `rejected`, `error_code` `insufficient_funds`, `contract_version` `r2.wallet.receipts.v1`, no hold; (b) 200, `status` `rejected`, `error_code` `wallet_not_found`; (c) 403 `{"error":"authorization_policy_untrusted"}`; (d) 403 `{"error":"capability_mismatch"}`; (e) 400 `{"error":"idempotency_key_mismatch"}` |
| Expected state | `real_balance` 300, `locked_balance` 0; no `balance_locks`, no fence, no journal for the user; a `rejected` `wallet_operations` row for (a); no row for (c), (d), (e) |
| Must not happen | a hold for any of the five; a changed balance; a `committed` receipt |
| Verification | API read-back after each refusal (300 / 0); database `balance_locks`, `wallet_withdrawal_dispatch_fences`, `ledger_journals` empty for the user |
| Source of the expected value | business refusals are receipts with `status` `rejected` and `error_code` `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/receipt.ex:107-111`, `reserve_settlement/domain.ex:254-263` (`wallet_not_found`), `:281-290` (`insufficient_funds`); transport and authorization errors `controllers/wallet_command_controller.ex:95-135` (`idempotency_key_mismatch` 400 at `:104-105, 126-127`, the 403 auth errors at `:116-117`); trusted policy and capability checks `lib/casino_wallet/withdrawals/contracts/command_contract.ex:399-403, 423-425`. Observed on the lab 2026-11-24 for (a) to (d); (e) is code-only. Docs vs code: `docs/operations/withdrawal-transition/withdrawal-contract-gaps.md:77` (CG-01), `docs/operations/withdrawal-transition/conformance/withdrawal-contract-v1.md:112` and `docs/operations/withdrawal-transition/withdrawal-ownership-matrix.md:426` say the withdrawal kinds are not routed; the code routes all three (`controllers/wallet_command_controller.ex:59-71`) and the lab answers them |
| Dashboard signal | E2E runs: WDR-02 PASS; Refusals: the 403 answers are authorization refusals of the wallet-commands route |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-03 Release a reserve: the hold goes back, a second release finds no hold

| Field | Content |
| --- | --- |
| ID and title | WDR-03 Release a reserve: the hold goes back, a second release finds no hold |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_3` with a USDT wallet holding 300; reserve `op3` (net 50, fee 0.25, gross 50.25) committed, locked 50.25 |
| Caller | `matrix-payment` |
| Input | (a) the release command for `op3`; (b) a release command for an operation `op3x` that has no hold; (c) a settle command for `op3` after the release; (d) a new reserve command for `op3` with a new command id and the same terms |
| Expected response | (a) 200, `status` `committed`, `command_kind` `withdrawal_release`, `posted_legs` = debit `player_held_liability` 50.25 then credit `player_available_liability` 50.25, `resulting_balances` available `300`; (b) 200, `status` `rejected`, `error_code` `hold_not_found`; (c) 200, `status` `rejected`, `error_code` `hold_not_found`; (d) 200, `status` `rejected`, `error_code` `operation_already_reserved` |
| Expected state | after (a): `real_balance` 300, `locked_balance` 0; the lock is `released`; the fence is `closed_by_command`; a `reserve_release` journal (debit 50.25, credit 50.25); unchanged after (b), (c), (d) |
| Must not happen | real balance changing; locked funds left after (a); a second release of the same funds |
| Verification | API read-back after each step; database lock status, fence state, journals and operations (`rejected` rows for (b), (c), (d)) |
| Source of the expected value | release `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/domain.ex:179-212` (the active hold is looked up first, so no hold is `hold_not_found`); the committed reserve consumes the operation `:296-316` (a fresh key cannot reserve it again); receipt `reserve_settlement/receipt.ex:107-111`. Observed on the lab 2026-11-24 for (a) (locked 50.25 -> 0, real unchanged), (b) and (c); (d) is code-only (the lab probe of (d) used a zero fee and was rejected for that reason) |
| Dashboard signal | Money flow: hold created and released, real balance unchanged; E2E runs: WDR-03 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-04 Settle a reserve: real and locked fall by the gross, a replay answers `replayed`

| Field | Content |
| --- | --- |
| ID and title | WDR-04 Settle a reserve: real and locked fall by the gross, a replay answers `replayed` |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_4` with a USDT wallet holding 300; reserve `op4` (net 100, fee 0.25, gross 100.25) committed |
| Caller | `matrix-payment` |
| Input | (a) the settle command for `op4`; (b) the identical command again; (c) a settle command for `op4y` (no hold); (d) `GET /api/v1/wallets/{user}?currency=USDT` |
| Expected response | (a) 200, `status` `committed`, `command_kind` `withdrawal_settle`, `posted_legs` = debit `player_held_liability` 100.25, credit `provider_or_treasury_clearing` 100, credit `fee_revenue` 0.25, `resulting_balances` available `199.75`; (b) 200, `status` `replayed`, same `receipt_id`; (c) 200, `status` `rejected`, `error_code` `hold_not_found`; (d) 200, `real_balance` `199.75`, `locked_balance` `0`, `total_withdrawn` `100.25`, `total_deposited` `300` |
| Expected state | `real_balance` 199.75, `locked_balance` 0, `total_withdrawn` 100.25; the lock is `consumed`; the fence `closed_by_command`; one `settlement` journal whose debit total (100.25) equals its credit total (100 + 0.25); no `transaction_events` row besides the setup credit |
| Must not happen | a second settlement (balance 99.5); locked funds left; an unbalanced journal |
| Verification | API read-back; database wallet row, lock, fence, journals (`settlement` and `reserve_create` balanced) and `wallet_operations` (`withdrawal_settle` committed) |
| Source of the expected value | settle `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/domain.ex:214-251` (real and locked both fall by the gross, `settle_wallet`), legs `ledger_plan.ex` and `rules/ledger_posting.ex`; counters `lifetime_counters.ex:43` (`total_withdrawn`); replay status `reserve_settlement.ex:365-413`. (rec) none; the wallet's own scenario expects the same balances (`scripts/e2e/scenario.py:337-348, 386-392`). Observed on the lab 2026-11-24 for (a) to (d) |
| Dashboard signal | Money flow: one settlement journal; Wallet invariants: 0 violations; E2E runs: WDR-04 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-05 Admin approve: positive path BLOCKED, reachable refusals tested

| Field | Content |
| --- | --- |
| ID and title | WDR-05 Admin approve: positive path BLOCKED, reachable refusals tested |
| Priority | P1 |
| Preconditions | WDR setup; no legacy `withdrawals` row exists for the lab tenant (`GET /api/v1/admin/withdrawals` answers `total` 0); a random UUID `W` |
| Caller | `matrix-api`; `matrix-payment` for (c) |
| Input | `POST /api/v1/admin/withdrawals/{id}/approve`, fresh key, empty body: (a) id `W`; (b) id `not-a-uuid`; (c) id `W` with a `matrix-payment` token |
| Expected response | (a) 404 `{"error":"withdrawal_not_found"}`; (b) 404 `{"error":"withdrawal_not_found"}`; (c) 403 `{"error":"service_subject_forbidden"}`. BLOCKED positive path (approve a pending withdrawal, answer `completed`): not run, blocker below |
| Expected state | no withdrawal row, no balance change anywhere; `GET /api/v1/admin/withdrawals` still answers 200 with `data` `[]` and `meta.total` 0 |
| Must not happen | a created or changed withdrawal row; a debit; a 500 for a malformed id |
| Verification | API read-back of the admin list (total 0); database `withdrawals` count unchanged |
| Source of the expected value | BLOCKED: no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (see the WDR setup for the file and line citations; D-W21). Refusals: route `router.ex:187` (api only, key required `:178-179`), controller `controllers/withdrawal_controller.ex:86-94`, row lookup first `lib/casino_wallet/withdrawals/use_cases/approval.ex:30-41` (`nil` -> `withdrawal_not_found`), `error_response.ex:127`. Observed on the lab 2026-11-24 for (a), (b), (c). Docs vs code: the code and `docs/operations/withdrawal-transition/withdrawal-ownership-matrix.md:374` (L-03, approval completes directly) agree that approve ends in `completed`; the status `approved` has no writer |
| Dashboard signal | E2E runs: WDR-05 PASS (refusals); Coverage: positive path BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-06 Admin reject: positive path BLOCKED, reachable refusals tested

| Field | Content |
| --- | --- |
| ID and title | WDR-06 Admin reject: positive path BLOCKED, reachable refusals tested |
| Priority | P1 |
| Preconditions | WDR setup; no legacy `withdrawals` row exists; a random UUID `W` |
| Caller | `matrix-api`; `matrix-payment` for (c) |
| Input | `POST /api/v1/admin/withdrawals/{id}/reject`, fresh key: (a) id `W`, body `{"reason":"e2e check"}`; (b) id `W`, empty body (no reason); (c) id `W`, body with a reason, `matrix-payment` token |
| Expected response | (a) 404 `{"error":"withdrawal_not_found"}`; (b) 404 `{"error":"withdrawal_not_found"}`; (c) 403 `{"error":"service_subject_forbidden"}`. BLOCKED: reject with a reason (releases the hold) and reject without a reason answering 422 `missing_rejection_reason`: both need an existing withdrawal row |
| Expected state | no withdrawal row, no balance change; admin list `total` 0 |
| Must not happen | a created or changed withdrawal row; 422 for an unknown id (the row lookup comes before the reason check) |
| Verification | API read-back of the admin list; database `withdrawals` count unchanged |
| Source of the expected value | BLOCKED: no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (WDR setup). Refusals: controller `controllers/withdrawal_controller.ex:97-105`; the use case loads the row first, then checks scope, status, key and only then the reason `lib/casino_wallet/withdrawals/use_cases/resolution.ex:44-58, 83-89`, so `missing_rejection_reason` (`error_response.ex:94`) is reachable only with a row. Observed on the lab 2026-11-24 for (a), (b), (c). Docs vs code: the task text and the design expect 422 `missing_rejection_reason` for a reject without a reason; with no legacy row the code answers 404 `withdrawal_not_found` and the 422 case is BLOCKED |
| Dashboard signal | E2E runs: WDR-06 PASS (refusals); Coverage: positive path and 422 case BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-07 Admin hold: positive path BLOCKED, reachable refusals tested

| Field | Content |
| --- | --- |
| ID and title | WDR-07 Admin hold: positive path BLOCKED, reachable refusals tested |
| Priority | P1 |
| Preconditions | WDR setup; no legacy `withdrawals` row exists; a random UUID `W` |
| Caller | `matrix-api`; `matrix-payment` for (b) |
| Input | `POST /api/v1/admin/withdrawals/{id}/hold`, fresh key, body `{"reason":"e2e check"}`: (a) id `W`; (b) id `W` with a `matrix-payment` token |
| Expected response | (a) 404 `{"error":"withdrawal_not_found"}`; (b) 403 `{"error":"service_subject_forbidden"}`. BLOCKED: hold of a pending withdrawal (status `on_hold`, no money moved) |
| Expected state | no withdrawal row, no balance change; admin list `total` 0 |
| Must not happen | a created or changed withdrawal row |
| Verification | API read-back of the admin list; database `withdrawals` count unchanged |
| Source of the expected value | BLOCKED: no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (WDR setup). Refusals: route `router.ex:189`, controller `controllers/withdrawal_controller.ex:108-116`, `lib/casino_wallet/withdrawals/use_cases/admin_queue.ex:134-141` (`update_reviewable` finds no row). Observed on the lab 2026-11-24 for (a) |
| Dashboard signal | E2E runs: WDR-07 PASS (refusals); Coverage: positive path BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-08 Admin assign: staff id validation tested, positive path BLOCKED

| Field | Content |
| --- | --- |
| ID and title | WDR-08 Admin assign: staff id validation tested, positive path BLOCKED |
| Priority | P1 |
| Preconditions | WDR setup; no legacy `withdrawals` row exists; random UUIDs `W` (withdrawal) and `S` (staff) |
| Caller | `matrix-api` |
| Input | `POST /api/v1/admin/withdrawals/{W}/assign`, fresh key: (a) body `{"staff_id":"<S>"}`; (b) body `{"staff_id":"not-a-uuid"}`; (c) empty body; (d) body `{"staff_id":"   "}` |
| Expected response | (a) 404 `{"error":"withdrawal_not_found"}`; (b) 422 `{"error":"validation_failed","details":{"staff_id":["is invalid"]}}`; (c) 422 `{"error":"missing_required_fields","required":["staff_id"]}`; (d) 422 `{"error":"missing_required_fields","required":["staff_id"]}`. BLOCKED: assign of a pending withdrawal (metadata `assigned_to`) |
| Expected state | no withdrawal row, no balance change; admin list `total` 0 |
| Must not happen | a created or changed withdrawal row; a 404 for (b), (c), (d) (the staff id is validated before the row lookup) |
| Verification | API read-back of the admin list; database `withdrawals` count unchanged |
| Source of the expected value | BLOCKED: no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (WDR setup). Refusals: route `router.ex:190`, controller `controllers/withdrawal_controller.ex:119-128, 228-246` (staff id parsed first, UUID cast), `lib/casino_wallet/withdrawals/use_cases/admin_queue.ex:146-150`, `error_response.ex:97, 120, 229-234`. Observed on the lab 2026-11-24 for (a), (b), (c); (d) is code-only. Docs vs code: none |
| Dashboard signal | E2E runs: WDR-08 PASS (refusals); Coverage: positive path BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-09 Player cancel: positive path BLOCKED, reachable refusals tested

| Field | Content |
| --- | --- |
| ID and title | WDR-09 Player cancel: positive path BLOCKED, reachable refusals tested |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_9` with a USDT wallet holding 100 and nothing locked; no legacy `withdrawals` row; a random UUID `W` |
| Caller | `matrix-payment`; `matrix-api` for (c) |
| Input | `DELETE /api/v1/wallets/{user}/withdrawals/{W}`, fresh key: (a) the user with a wallet; (b) a user without a wallet; (c) as (a) with a `matrix-api` token |
| Expected response | (a) 404 `{"error":"withdrawal_not_found"}`; (b) 404 `{"error":"withdrawal_not_found"}`; (c) 403 `{"error":"service_subject_forbidden"}`. BLOCKED: cancel of a `pending_review` withdrawal (releases the hold) |
| Expected state | balance 100, locked 0, one row (the setup credit); no withdrawal row |
| Must not happen | a released or consumed lock; a balance change; a created row |
| Verification | API read-back of the wallet after each refusal; database `withdrawals` and `balance_locks` unchanged |
| Source of the expected value | BLOCKED: no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (WDR setup). Refusals: route `router.ex:238` (payment only), controller `controllers/withdrawal_controller.ex:70-83`, `lib/casino_wallet/withdrawals/public.ex:197-210` (no row for the wallet -> `withdrawal_not_found`). Observed on the lab 2026-11-24 for (a), (b), (c) |
| Dashboard signal | E2E runs: WDR-09 PASS (refusals); Coverage: positive path BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-10 Withdrawal debit: positive path BLOCKED, reachable refusals tested

| Field | Content |
| --- | --- |
| ID and title | WDR-10 Withdrawal debit: positive path BLOCKED, reachable refusals tested |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_10` with a USDT wallet holding 300 and one R2 hold of 100.25 (operation `op10`, as WDR-01) |
| Caller | `matrix-payment`; `matrix-api` for (d) |
| Input | `POST /api/v1/wallets/{user}/withdrawal-debit`, fresh key: (a) body `{"amount":"100.25","currency":"USDT"}`; (b) the same with `"reference_id":"op10"`; (c) amount `"0"`; (d) as (a) with a `matrix-api` token |
| Expected response | (a) 404 `{"error":"lock_not_found"}`; (b) 404 `{"error":"lock_not_found"}` (the R2 hold is not a legacy lock); (c) 422 `{"error":"invalid_amount"}`; (d) 403 `{"error":"service_subject_forbidden"}`. BLOCKED: consuming a legacy withdrawal lock (balance and locked both fall) |
| Expected state | `real_balance` 300, `locked_balance` 100.25, the R2 lock still `active`; no `withdrawal_debit` row |
| Must not happen | the R2 hold consumed or released through this route; a changed balance; a `withdrawal_debit` row |
| Verification | API read-back after each refusal; database `balance_locks` (`active`, `reference_id` `op10`) and `transaction_events` (no `withdrawal_debit`) |
| Source of the expected value | BLOCKED: no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled (WDR setup); a plain lock has no HTTP creator either (MNY-06). Refusals: route `router.ex:239`, controller `wallet_controller.ex:244-260`, lock ownership `lib/casino_wallet/transaction_runtime/transaction_steps/locking.ex:324-330, 351-356`, `error_response.ex:88`. Observed on the lab 2026-11-24 for (a) and (b) (with the real reference `op`); (c) and (d) are code-only. Docs vs code: the surface map says the debit consumes an approved withdrawal lock; no such lock can exist today |
| Dashboard signal | E2E runs: WDR-10 PASS (refusals); Coverage: positive path BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-11 Dispatch claim: one claim wins, the others are denied

| Field | Content |
| --- | --- |
| ID and title | WDR-11 Dispatch claim: one claim wins, the others are denied |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_11` with a USDT wallet holding 300; reserve `op11` (gross 100.25) committed with `recovery_id` `R` from its receipt; a second operation `op11u` that was never reserved |
| Caller | `matrix-payment` |
| Input | `POST /api/v1/withdrawal-dispatch-claims`, body `{"recovery_id":"<R>","business_operation_id":"op11","player_id":"<user>","currency":"USDT"}` unless stated: (a) key `C1`; (b) key `C1` again; (c) key `C2`; (d) key `C3` with `player_id` `other`; (e) a random `recovery_id` with `business_operation_id` `op11u`; (f) after the settle command of `op11` (WDR-04), key `C4`; (g) body without `business_operation_id`; (h) `recovery_id` `x`; (i) body with `tenant_id` `other` |
| Expected response | (a) 200, `result` `claimed`, `state` `claimed`, `claim_id` a UUID, `claimed_at`, `contract_version` `p1-fence.v0`, and the echoed `recovery_id`, `business_operation_id`, `tenant_id`, `brand_id`, `player_id`, `currency`; (b) 200, `result` `claimed` with the same `claim_id` and header `x-idempotent-replayed: true`; (c) 200, `result` `denied_already_claimed`, `state` `claimed`; (d) 200, `result` `denied_identity_mismatch`, `state` `unknown`; (e) 200, `result` `denied_unknown`, `state` `unknown`; (f) 200, `result` `denied_closed`, `state` `closed_by_command`; (g) 422 `{"error":"missing_required_fields"}`; (h) 422 `{"error":"invalid_recovery_id"}`; (i) 400 `{"error":"tenant_id_mismatch"}` |
| Expected state | the fence of `op11` is `claimed` after (a) (one `claim_id`, `claim_idempotency_key` `C1`), unchanged by (b) to (e) and `closed_by_command` after the settle; no balance change by any claim |
| Must not happen | two winning claims; a claim after the settle or release; any balance change |
| Verification | API read-back of the wallet (unchanged by claims); database `wallet_withdrawal_dispatch_fences` row (`state`, `claim_id`, `claim_idempotency_key`) after each step |
| Source of the expected value | route `router.ex:240`, controller `controllers/dispatch_claim_controller.ex:20-29, 100-120`; decisions and bodies `lib/casino_wallet/withdrawals/use_cases/dispatch_fence.ex:54-59, 204-216, 294-330, 334-362` (replay of the same key while claimed, `denied_closed` after a command, unknown and mismatch answers never reveal the stored state). Observed on the lab 2026-11-24 for (a) to (i). Docs vs code: none found; the contract is the moduledoc `use_cases/dispatch_fence.ex:1-24` |
| Dashboard signal | Money flow: no balance change from claims; E2E runs: WDR-11 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-12 Release outcome lookup: no outcome without a guarantee release

| Field | Content |
| --- | --- |
| ID and title | WDR-12 Release outcome lookup: no outcome without a guarantee release |
| Priority | P1 |
| Preconditions | WDR setup; user `e2e_wdr_<run>_12` with a USDT wallet; operation `op12` reserved and then settled (WDR-04), operation `op12u` never reserved |
| Caller | `matrix-payment`; `matrix-api` for (e) |
| Input | `GET /api/v1/withdrawal-release-outcomes/by-business-key/{op}` with query: (a) `op12`, `player_id` = the user, `currency=USDT`; (b) `op12u`, same query; (c) `op12`, no `player_id`; (d) `op12`, no `currency`; (e) as (a) with a `matrix-api` token |
| Expected response | (a) 200 `{"outcome":null}`; (b) 200 `{"outcome":null}`; (c) 422 `{"error":"missing_player_id"}`; (d) 422 `{"error":"missing_currency"}`; (e) 403 `{"error":"service_subject_forbidden"}`. BLOCKED: an outcome object (and `attestation_current`) after a guarantee release |
| Expected state | reads only; no balance change |
| Must not happen | an outcome for an operation that was settled or never reserved; a write |
| Verification | API read-back; database `wallet_withdrawal_release_outcomes` has no row for the operation |
| Source of the expected value | route `router.ex:132-136`, controller `controllers/dispatch_claim_controller.ex:33-50`, body `lib/casino_wallet/withdrawals/use_cases/dispatch_fence.ex:362-395`. BLOCKED positive path (a different blocker from the legacy one): the guarantee release needs the setting `WALLET_WITHDRAWAL_DISPATCH_FENCE_RELEASE_ENABLED` (default false, `config/runtime.exs:126-134`; the lab does not set it), a reserve older than 2 hours that nobody claimed, and an unexpired activation (`lib/casino_wallet/withdrawals/use_cases/dispatch_fence_release.ex:1-25, 52-53`); no journey may wait 2 hours or change that setting (D-W24). Observed on the lab 2026-11-24 for (a), (c) |
| Dashboard signal | E2E runs: WDR-12 PASS (null outcome); Coverage: outcome with data BLOCKED with the blocker |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-13 Dispatch-fence activation: create, replay, refuse bad requests

| Field | Content |
| --- | --- |
| ID and title | WDR-13 Dispatch-fence activation: create, replay, refuse bad requests |
| Priority | P1 |
| Preconditions | WDR setup; no data needed; the activation is tenant and brand wide, so the journey revokes it in WDR-14 and leaves no active activation |
| Caller | `matrix-api`; `matrix-payment` for (g) |
| Input | `POST /api/v1/admin/withdrawal-dispatch-fence/activations`, key `F1` unless stated, body `{"evidence_kind":"operator_assertion","evidence_ref":"e2e-ref-<run>","asserted_by":"e2e-operator-<run>","preconditions":{"claim_before_send_enforced":true,"legacy_workers_drained":true},"expires_at":"<now + 1 hour, whole seconds, UTC>"}`: (a) as given; (b) the same request again; (c) key `F1` with another `evidence_ref`; (d) preconditions with only `claim_before_send_enforced`; (e) `expires_at` 8 days ahead; (f) `GET .../activations?state=active`; (g) as (a) with a `matrix-payment` token |
| Expected response | (a) 201 `{"status":"ok","data":{...}}` with `attestation_id` a UUID, `tenant_id`, `brand_id`, `state` `active`, `evidence_kind` `operator_assertion`, the given `evidence_ref`, `asserted_by` and `preconditions`, `evidence_sha256` null, `valid_from`, `expires_at` (whole seconds), `revoked_at` null; (b) 201 with `x-idempotent-replayed: true` and the same body; (c) 409 `{"error":"idempotency_replay_conflict"}`; (d) 422 `{"status":"error","code":"VALIDATION_FAILED","details":{"preconditions":"must assert exactly claim_before_send_enforced and legacy_workers_drained"}}`; (e) 422 `{"status":"error","code":"VALIDATION_FAILED","details":{"expires_at":"exceeds seven days"}}`; (f) 200 `{"status":"ok","data":[...]}` containing the attestation of (a); (g) 403 `{"error":"service_subject_forbidden"}` |
| Expected state | exactly one `wallet_withdrawal_fence_activations` row from this run, `state` `active`; no row for (c), (d), (e); no money movement |
| Must not happen | an activation with other preconditions or a longer validity than 7 days; a second row for (b) or (c); any balance change |
| Verification | API read-back (the list); database `wallet_withdrawal_fence_activations` rows of the run (count 1, state `active`) |
| Source of the expected value | route `router.ex:194-198`, controller `controllers/dispatch_fence_activation_controller.ex:25-45, 77-108, 110-114`; rules `lib/casino_wallet/withdrawals/persistence/dispatch_fence_activation.ex:18, 52-60, 89-127`; create and replay `lib/casino_wallet/withdrawals/use_cases/dispatch_fence_activation.ex:30-38, 159-205`. Observed on the lab 2026-11-24 for (a) to (g); the Redis replay in (b) and (c) answers before the controller, so the controller's own `IDEMPOTENCY_CONFLICT` 409 is only reachable after the cache expires. Docs vs code: none |
| Dashboard signal | E2E runs: WDR-13 PASS; Refusals: authorization refusal (g) counted |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### WDR-14 Dispatch-fence activation: revoke, replay, refuse bad revocations

| Field | Content |
| --- | --- |
| ID and title | WDR-14 Dispatch-fence activation: revoke, replay, refuse bad revocations |
| Priority | P1 |
| Preconditions | WDR setup; the active activation `A` created by WDR-13 (attestation id `A`) |
| Caller | `matrix-api` |
| Input | `POST /api/v1/admin/withdrawal-dispatch-fence/activations/{id}/revoke`, body `{"revoked_by":"e2e-operator-<run>","reason":"e2e restore"}`, key `V1` unless stated: (a) id `A`; (b) id `A` with a new key `V2`; (c) id `A` with key `V1` again; (d) a random UUID; (e) id `A` with body lacking `reason`, with a new key `V4` (never used before in the run); (f) `GET .../activations?state=active` |
| Expected response | (a) 200 `{"status":"ok","data":{...}}` with `state` `revoked` and `revoked_at` set, the other fields as in WDR-13; (b) 409 `{"status":"error","code":"ACTIVATION_ALREADY_REVOKED","details":{}}`; (c) 200 with `x-idempotent-replayed: true` and the same body as (a); (d) 404 `{"status":"error","code":"ACTIVATION_NOT_FOUND","details":{}}`; (e) 422 `{"status":"error","code":"VALIDATION_FAILED","details":{}}`; (f) 200, no entry with attestation id `A` |
| Expected state | the run's activation is `revoked` with `revoked_by`, `revoke_reason` and `revoke_idempotency_key` `V1`; no active activation left by the run; a revoked activation is never changed again |
| Must not happen | a second revocation under a new key succeeding; an active activation left in the lab |
| Verification | API read-back (the list with `state=active` and `state=revoked`); database row of `A` |
| Source of the expected value | route `router.ex:200-204`, controller `controllers/dispatch_fence_activation_controller.ex:48-63, 14-22`; revoke rules and replay by revoke key `lib/casino_wallet/withdrawals/use_cases/dispatch_fence_activation.ex:42-70, 96-123`. Observed on the lab 2026-11-24 for (a) to (e) (the answer of (c) came from the Redis replay). Docs vs code: none. Amended by Bogdan Voitenco, 2026-11-24, control/s2/ANSWER-10.md: (e) uses a fresh key; with key `V1` the idempotency layer answers 409 `idempotency_replay_conflict` first (design: "same key and another body is 409"), which is correct wallet behaviour. |
| Dashboard signal | E2E runs: WDR-14 PASS; Coverage: restore step done (0 active activations) |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

INV setup (INV-01 to INV-04): one journey `journeys/inv/`, run after every `run_all` over the whole lab database through `harness.db` (read-only session, explicit `E2E_DATABASE_URL`, no default). It creates no wallet and no money; it also reads the seed wallets, because an invariant covers every row (D-W22 forbids using a seed wallet for test data, not reading it). Each check counts violating rows, so a PASS is `0`; counts are grouped by tenant and currency for the Wallet invariants dashboard. INV-01 and INV-04 returned 0 on the lab on 2026-11-24; INV-02 and INV-03 are the design's literal invariants and are expected to return rows where a wallet's own flows break them (see their Docs vs code context); a check is never adapted to the wallet (D-W19).

### INV-01 No wallet has a negative or inconsistent balance

| Field | Content |
| --- | --- |
| ID and title | INV-01 No wallet has a negative or inconsistent balance |
| Priority | P1 |
| Preconditions | INV setup; the journeys of the run have finished |
| Caller | none (read-only database session) |
| Input | `SELECT tenant_id, currency, count(*) FROM wallets WHERE real_balance < 0 OR locked_balance < 0 OR locked_balance > real_balance GROUP BY 1, 2`, and `SELECT count(*) FROM transaction_events WHERE balance_before < 0 OR balance_after < 0` |
| Expected response | the first query returns no row; the second returns 0 |
| Expected state | none (read only) |
| Must not happen | a wallet with `real_balance` below 0, `locked_balance` below 0 or `locked_balance` above `real_balance`; an event with a negative balance |
| Verification | database (exact `numeric`, counts only); a violation is reported with the wallet id and the amounts |
| Source of the expected value | the balance columns are non-negative `NUMERIC(40,0)` integers `lib/casino_wallet/financial_kernel/money.ex:139-150`; the changesets refuse a negative real balance `lib/casino_wallet/transaction_runtime/persistence/wallet_schema.ex:189-201` and the database refuses `locked_balance` above `real_balance` (constraint `locked_not_exceeds_real_balance`, named in `lib/casino_wallet/transaction_runtime/transaction_steps/reverse.ex:208-222`); design INV-01. Observed on the lab 2026-11-24: 0 rows after the probes of MNY-08 (balance exactly 0) and the R2 flows |
| Dashboard signal | Wallet invariants: INV-01 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### INV-02 Every wallet's balance equals its last transaction event

| Field | Content |
| --- | --- |
| ID and title | INV-02 Every wallet's balance equals its last transaction event |
| Priority | P1 |
| Preconditions | INV setup |
| Caller | none (read-only database session) |
| Input | for every wallet with at least one event of any type: `SELECT w.id, w.real_balance FROM wallets w WHERE EXISTS (SELECT 1 FROM transaction_events e WHERE e.wallet_id = w.id) AND w.real_balance <> (SELECT e.balance_after FROM transaction_events e WHERE e.wallet_id = w.id ORDER BY e.inserted_at DESC, e.id DESC LIMIT 1)` (all event types, no exclusion, no settlement adjustment: the design invariant exactly as written) |
| Expected response | no row |
| Expected state | none (read only) |
| Must not happen | a wallet whose `real_balance` differs from the `balance_after` of its newest event |
| Verification | database (exact `numeric`); wallets without events are not compared; each violating wallet is reported as evidence (id, `real_balance`, newest event type and `balance_after`) |
| Source of the expected value | design catalogue INV-02 "every wallet's balance equals its last transaction event", stated literally (approval amendment A, `control/s2/T1-cards-approval.md`, D-W04); every credit, debit, reverse and adjustment writes an event with the balance after it (`credit.ex:63-77`, `debit.ex:71-93`, `reverse.ex:85-103` under `lib/casino_wallet/transaction_runtime/transaction_steps/`). Docs vs code (context for a later QUESTION, D-W19; the check is not adapted): an R2 settle lowers `real_balance` by the gross and writes a `settlement` journal but no event (`lib/casino_wallet/withdrawals/use_cases/reserve_settlement/domain.ex:214-251`), and a `bet_limit_change` event stores limit values in `balance_before` and `balance_after` (`lib/casino_wallet/transaction_runtime/transaction_steps/set_bet_limit.ex:38-43`). Observed on the lab 2026-11-24: the literal query returns 3 wallets (two with a settled R2 withdrawal: wallet 199.75, newest event 300; one whose newest event is a `bet_limit_change`), so the step is expected to FAIL on a lab that has run WDR-04 or WAL-05 until the wallet owner decides; the orchestrator then raises the QUESTION with the rows |
| Dashboard signal | Wallet invariants: INV-02 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### INV-03 Every event starts where the previous one ended

| Field | Content |
| --- | --- |
| ID and title | INV-03 Every event starts where the previous one ended |
| Priority | P1 |
| Preconditions | INV setup |
| Caller | none (read-only database session) |
| Input | for each wallet, all its events ordered by `inserted_at, id`; for each event with a predecessor `P`, `balance_before` must equal `P.balance_after`. Query: `SELECT x.wallet_id, x.balance_before, x.prev FROM (SELECT e.wallet_id, e.balance_before, lag(e.balance_after) OVER (PARTITION BY e.wallet_id ORDER BY e.inserted_at, e.id) AS prev FROM transaction_events e) x WHERE x.prev IS NOT NULL AND x.balance_before <> x.prev` (all event types, no exclusion, no settlement adjustment) |
| Expected response | no row |
| Expected state | none (read only) |
| Must not happen | a gap or an overlap between two consecutive events of one wallet; the first event of a wallet is not required to start at 0 (a seed wallet starts at 100) |
| Verification | database (exact `numeric`); the API chain check `harness.ledger.chain_breaks` covers the same rule per wallet inside the journeys |
| Source of the expected value | design catalogue INV-03 "every event starts where the previous one ended", stated literally (approval amendment A, D-W04); each event stores `balance_before` and `balance_after` and a wallet process serialises writes (`events.ex:29-49`, `handlers.ex:42-48`); lock, release and withdrawal-debit events keep `balance_before = balance_after = real_balance` (`locking.ex:133-138, 158-163`). Docs vs code (context for a later QUESTION, D-W19; the check is not adapted): the same two flows as INV-02 break the chain, an R2 settle between two events (no event row) and `bet_limit_change` events (limit values in the balance columns). Observed on the lab 2026-11-24: the literal query returns 6 rows in 3 wallets (one wallet credited after a settle: events 0 -> 300 then 199.75 -> 209.75; two wallets with `bet_limit_change` rows), so the step is expected to FAIL until the wallet owner decides |
| Dashboard signal | Wallet invariants: INV-03 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### INV-04 Every ledger journal has equal debit and credit totals

| Field | Content |
| --- | --- |
| ID and title | INV-04 Every ledger journal has equal debit and credit totals |
| Priority | P1 |
| Preconditions | INV setup |
| Caller | none (read-only database session) |
| Input | `SELECT journal_id, currency FROM ledger_postings GROUP BY journal_id, currency HAVING sum(CASE WHEN side = 'debit' THEN amount ELSE 0 END) <> sum(CASE WHEN side = 'credit' THEN amount ELSE 0 END)`, and `SELECT count(*) FROM ledger_journals j WHERE NOT EXISTS (SELECT 1 FROM ledger_postings p WHERE p.journal_id = j.id)` |
| Expected response | the first query returns no row; the second returns 0 |
| Expected state | none (read only) |
| Must not happen | a journal whose debit total differs from its credit total in any currency; a journal without postings |
| Verification | database (exact `numeric`); the check counts journals only: a money movement that wrote no journal is not found here (see CBK-05) |
| Source of the expected value | the commit boundary validates balanced postings before insert (`docs-referinta/modules/05-rw-transaction-ledger/00-overview.md:16-23`; `lib/casino_wallet/ledger/transaction_steps.ex`, posting builders under `lib/casino_wallet/ledger/persistence/`); design INV-04. Observed on the lab 2026-11-24: 66 journals, 0 unbalanced, 0 without postings (types `source_allocation`, `gameplay_debit`, `reserve_create`, `reserve_release`, `settlement`, `opening_balance`) |
| Dashboard signal | Wallet invariants: INV-04 0 violations |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

### INV-05 Per run: deposits minus final balances equal the model of stakes, wins and refunds

| Field | Content |
| --- | --- |
| ID and title | INV-05 Per run: deposits minus final balances equal the model of stakes, wins and refunds |
| Priority | P1 |
| Preconditions | the journeys WAL, MNY, GPL, CBK and WDR of one run have finished; each journey writes, next to its own run results under the run id, the model totals of every wallet it created under its prefix (`D` deposits, `S` stakes and debits, `W` wins, `F` refunds and rollbacks of bets, `X` reversals of credits, `T` settled withdrawal gross); INV-05 reads those totals (approval item F, D-W04); the exact record format is fixed by the INV journey task |
| Caller | `matrix-api` for the reads |
| Input | for every wallet of the run: `GET /api/v1/wallets/{user}?currency=USDT`; then the sums over all wallets of the run |
| Expected response | every read answers 200; the sums satisfy `sum(D) - sum(real_balance) = sum(S) - sum(W) - sum(F) + sum(X) + sum(T)` exactly in `Decimal` |
| Expected state | none (read only) |
| Must not happen | any difference, however small; a wallet of the run missing from the model |
| Verification | API read-back against the journeys' own model, independent of the database; the per-wallet form `D - real_balance = S - W - F + X + T` is also checked and a failing wallet is named |
| Source of the expected value | the money rules of the wallet: a credit adds, a debit subtracts, a reversal gives back the amount of a debit or takes back the amount of a credit, a settle lowers the real balance by the gross (`credit.ex:53-61`, `debit.ex:39-69`, `reverse.ex:208-228` under `lib/casino_wallet/transaction_runtime/transaction_steps/`, `lib/casino_wallet/withdrawals/use_cases/reserve_settlement/domain.ex:214-251`); design INV-05. Observed on the lab 2026-11-24 for single wallets: credit 300 and settle 100.25 left 199.75; credit 100 and bets 10, 9.99, 50 left 30.01. Docs vs code: the design states `deposits - final balances = stakes - wins - refunds`; reversals of credits (`X`) and settled withdrawals (`T`) also change a balance, so the card adds them (they are 0 in a run without those operations). Model totals are handed over as written by each journey next to its run results (approval item F) |
| Dashboard signal | Wallet invariants: INV-05 difference 0; E2E runs: INV-05 PASS |
| Approved by | Bogdan Voitenco (D-W04, T1-cards-approval.md, approved with changes A to C; D to G accepted as recommended) |
| Approval date | 2026-11-24 |

## BLOCKED cards and what blocks them

| Card | What is blocked | Blocker |
| --- | --- | --- |
| MNY-06 | release of locked funds, release of more than locked | no HTTP path creates a lock that `/release` can release; the only HTTP lock is the R2 hold and the legacy release does not own it (`locking.ex:324-330, 351-356`; `reserve_settlement/domain.ex:489-504`) |
| WDR-05 | admin approve answering `completed` | no HTTP or RabbitMQ path creates a legacy withdrawals row; legacy requests disabled |
| WDR-06 | admin reject with a reason; 422 `missing_rejection_reason` | the same (the 422 needs a row because the row lookup comes first, `resolution.ex:44-58`) |
| WDR-07 | admin hold of a pending withdrawal | the same |
| WDR-08 | admin assign of a pending withdrawal | the same |
| WDR-09 | player cancel of a `pending_review` withdrawal | the same |
| WDR-10 | withdrawal debit consuming a legacy lock | the same, and no plain lock has an HTTP creator |
| WDR-12 | release outcome with data | the guarantee release is off (`WALLET_WITHDRAWAL_DISPATCH_FENCE_RELEASE_ENABLED` defaults to false) and needs a reserve older than 2 hours (`dispatch_fence_release.ex:52-53`) |

Cards that cannot run until a later S2 task has changed the lab (not BLOCKED by the wallet): GPL-01 to GPL-07 need the gameplay policy; CBK-01 to CBK-05 need the lab ingress entry and the provider credential.

## Docs vs code notes

Collected for the wallet owner and the S3 report (D-W19, D-W20). Each card also carries its own note.

| Where | Document says | Code says | Card |
| --- | --- | --- | --- |
| `docs/operations/withdrawal-transition/withdrawal-contract-gaps.md:77` (CG-01), `docs/operations/withdrawal-transition/conformance/withdrawal-contract-v1.md:112`, `docs/operations/withdrawal-transition/withdrawal-ownership-matrix.md:426` | the withdrawal command kinds are not routed | `controllers/wallet_command_controller.ex:59-71` routes reserve, release and settle and the lab answers them | WDR-01 to WDR-04 |
| `config/runtime.exs:162-163` | "Every switch defaults off" for the R2 withdrawal switches | the reserve-settlement switch defaults to true when unset (`lib/casino_wallet/withdrawals/use_cases/reserve_settlement.ex:499`) | WDR setup |
| design catalogue and the task text, WDR-06 | reject without a reason is 422 `missing_rejection_reason` | with no legacy row it is 404 `withdrawal_not_found`; the reason is checked after the row (`resolution.ex:44-58, 83-89`) | WDR-06 |
| design catalogue, WDR-05..10 ("depends on WDR-01") | admin actions follow a reserve | they act on legacy rows only and no path creates one (D-W21) | WDR-05 to WDR-10 |
| design catalogue, MNY-06 | release locked funds, release more than locked | no HTTP path produces a releasable lock | MNY-06 |
| `docs/architecture/transaction-model.md:15` | one database transaction holds wallet, ledger, audit and notification intent | the reversal saga writes no journal (`reverse.ex:85-103`); the owner's note `docs-referinta/modules/05-rw-transaction-ledger/00-overview.md:50-51` names the gap | CBK-05, MNY-05 |
| design INV-02 and INV-03 (stated literally by amendment A) | balance equals the last event; each event starts where the previous ended | an R2 settle moves the balance with no event; `bet_limit_change` events hold limits; the literal queries return 3 and 6 rows on the lab, so the INV step FAILs and a QUESTION follows (D-W19) | INV-02, INV-03 |
| design INV-05 | `deposits - balances = stakes - wins - refunds` | reversals of credits and settled withdrawals also move balances, so the card adds `X` and `T` (0 without those operations); model totals come from each journey (approval item F) | INV-05 |
| design WAL-02 | another tenant reads the wallet: 404 | true for the wallet read; the transaction list of another tenant is 200 and empty | WAL-02 |
| design CBK-04 | 401 `UNKNOWN_PROVIDER` on a dev build, 403 `provider_ingress_scope_unknown` on the release image | consistent; the lab behaves as the release image and `UNKNOWN_PROVIDER` needs a declared provider without a credential | CBK-04 |
| callback routes `/api/wallet/*` | (design speaks of 409-style conflicts for changed payloads) | a replay conflict is HTTP 200 `{"status":"error","code":"idempotency_replay_conflict"}` | CBK-03 |
| design MNY-07 and defect 1 | USDT has 6 decimals | the catalogue says 6 (`ref_currencies.ex:16`) but one scale of 18 is used and no code compares an amount with `decimals` (`money.ex:19-20`) | MNY-07 |
