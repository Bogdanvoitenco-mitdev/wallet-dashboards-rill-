# Scenario catalogue

Cards follow `docs/SCENARIO-CARD.md`. `uv run python tools/check_catalog.py` checks structure and ids
(`--require-approved` also refuses any `PENDING` approval).

Wallet source citations are paths under `lib/casino_wallet_web/` of the wallet checkout at commit
`bc8b4a05770b1367e023ccaec0c8dba8d3ce5b29` (`qa-wallet-e2e-lab`), unless another path is given.
Error bodies are `{"error": "<code>"}` (`error_response.ex:142-147`, status table `error_response.ex:19-120`).

## Categories

First pass = P1 categories plus Rill (`SPRINTS` decision D-W01); HLT is the foundation journey.
Cards exist below only for HLT and AUT; the other categories get their cards in later tasks.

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
