# Staging integration baseline — 2026-11-28

Baseline commit: **`50a4ee6`** (`50a4ee6977a675562ecc0809238a44ccc2b443f8`), branch `main`, clean working tree, 0 ahead / 0 behind `origin/main`.

This document records what was **actually verified** at that commit on the host where the checks ran (Android/Termux, Python 3.13.13, pytest 9.2.0). It exists so Tink's Phase 2 consolidated patch can be applied and reviewed against a known starting point. Nothing here claims ApexVoice is production ready — it is not.

Scope: mock mode only. No live telephony, no commercial billing, no spend.

## 1. Verification results

### Passed

| Suite | Command | Result |
|---|---|---|
| Standalone scripts | each `test_*.py` executed directly | **44/44 pass** |
| pytest root suite (Chromium + contract excluded) | `pytest --ignore=qa/test_tenant_contract.py --ignore=test_signalwire_elevenlabs_setup.py` | **342 passed, 5 errors** |
| Tenant HTTP contract | `pytest qa/test_tenant_contract.py --tenant-fixture-plugin` | **12/12 pass** |
| Tenancy isolation/auth/usage | `test_tenancy_isolation.py`, `test_tenancy_auth_rbac.py`, `test_tenancy_usage_lifecycle.py` | **3/3 pass** |
| Tenant cache/routing/handoff | `test_tenant_cache_isolation.py`, `test_tenant_routing.py`, `test_tenant_handoff.py` | **3/3 pass** |

The tenant contract suite passing **unskipped** is the notable result: `integration/RELEASE_GATES.md` Gate 2 lists it as required staging evidence and describes the fixture as "still pending". The fixture (`tenancy_world.py`) exists on `main` and the suite runs green when enabled with `--tenant-fixture-plugin`.

### Not passed, and why (environmental, not product defects)

| Item | Count | Cause |
|---|---|---|
| `qa/test_commercial.py` (Chromium) | 5 errors | Playwright on this host: *"This installation of Playwright does not include Node.js. Set PLAYWRIGHT_NODEJS_PATH"*. Documented as CI-only. |
| `test_signalwire_elevenlabs_setup.py` at collection | 1 collection error | Module-level `assert` statements; passes standalone (`python test_signalwire_elevenlabs_setup.py` → PASS) but fails when pytest imports it after other modules. Pre-existing; not introduced here. |

`qa/test_tenant_contract.py` also raises 17 setup errors when the fixture plugin is **not** passed (`fixture 'tenant_world' not found`). That is expected: the fixture is opt-in via `--tenant-fixture-plugin`.

## 2. Staging infrastructure

A staging instance was started locally to exercise the deployment procedure and the app's own readiness drill. No container: **Docker is not installed on this host**, so `scripts/deploy_staging.sh` could not be run here.

```
APEX_ENVIRONMENT=staging  RECEPTIONIST_ENABLED=false  MONTHLY_BUDGET_LIMIT_USD=0.00
uvicorn app:app --host 127.0.0.1 --port 8100     # mock provider, dummy secrets
```

`GET /api/health` confirmed the zero-spend envelope:

| Field | Observed | Required |
|---|---|---|
| `staging` | `true` | true |
| `telephony_provider` | `mock` | mock |
| `inbound_live_calls_possible` | `false` | false |
| `monthly_budget_limit_usd` | `0.0` | 0 |
| `receptionist_enabled` | `false` | false |
| `outbound_calling_enabled` | `false` | false |
| `durable_storage_configured` | `false` | (no Redis locally) |

`POST /api/staging/exercise` (admin token) returned `ok: true`, `providers_contacted: false`, `settlement_verified: false` — it states plainly that billing settlement was not verified:

```
redis_round_trip        -> True
inbound                 -> True      (speech: "say", played_audio: false)
speech_turn             -> True
message_capture         -> True
voicemail               -> True
signed_status           -> True      (signature_valid, forged_rejected)
duplicate_status        -> True
live_admission_refused  -> True      # live call refused under mock/staging
```

Auth gates hold: unsigned webhook → **403**; `/api/operations` and `/api/staging/exercise` without token → **401**. Customer read routes with the admin token → **200** (`/api/templates`, `/api/voices`, `/api/settings`, `/api/dashboard`, `/`).

Resource usage, staging process at idle: **RSS 7.3 MB**, 2 threads, 0.7% CPU after ~3.5 min; staging data dir **95 KB**. Host: 8 cores, 7.1 GB RAM (5.4 GB already in use by other workloads), 85 GB free.

## 3. Oracle host: reachable, not authorized

`docs/ORACLE.md` documents `132.145.108.74`. Verified read-only:

- TCP 22 is **open**; the VM host key is served and was accepted.
- `ssh -i ~/.ssh/id_ed25519 opc@132.145.108.74` → **`Permission denied (publickey)`**.

So the host exists and is network-reachable, and no key on this device is authorized for it. This is the same blocker `RELEASE_STATUS.md` records at line 35 ("Oracle SSH still refuses the available keys; no host has been provisioned"). Authorizing a key is an infrastructure change requiring Oracle-side access (OCI Run Command) and is **OracleStebs' call**, not something to work around from this device.

## 4. Rollback capability — one real gap

Documented rollback is "set `TENANCY_ENABLED` false" (`INTEGRATION_AND_MERGE_PLAN.md` steps 3, 7; `RELEASE_GATES.md` Gate 10). Measured behaviour at this commit:

- `TENANCY_ENABLED` is read in exactly **one** place: `tenancy_bridge.py:187` (`TenancyService.enabled`).
- It gates **voice-path tenant resolution only**: `app.py:604` (inbound) and `app.py:755` (gather turn). With the flag off, those two branches are skipped and the legacy single-tenant path runs. That part of the rollback works.
- It does **not** gate the tenant HTTP API. `app.py:1359` mounts `tenant_api.build_router(...)` whenever `tenancy_bridge` imports, with no flag check. Verified on the running instance with `TENANCY_ENABLED=false`: `POST /api/auth/login` and `GET /api/tenants/ten_abc` both answered **401** `{"error":{"code":"unauthenticated",...}}` — routed, auth-checked and answering, not disabled.

Consequence: turning the flag off is not a full rollback of the multi-tenant surface. The voice path reverts; the customer API remains mounted and reachable. It fails closed (unauthenticated), so this is not an access-control hole, but it contradicts the documented rollback and must be resolved before Gate 10 can be cleared.

This is recorded as a finding for Tink's patch and for whoever owns the rollback decision — **not** fixed here, to avoid duplicating Tink's remediation work.

## 5. Multi-tenant defects in Tink's audit — where the code stands

Independently inspected, to establish what a patch must change. Not remediated here.

| Reported area | Current code | Observation |
|---|---|---|
| Tenant admission | `app.py:76 admit_tenant_call` → platform ceiling (`db.count_active_calls`) then `tenancy.CallAdmission.try_admit` (`tenancy/routing.py:167`, lock `apex:t:{tenant}:active_call_lock`) | Per-tenant lock exists. The platform ceiling is a **non-atomic** count-then-set across the global key, so two simultaneous admissions can both read `active < MAX`. |
| Budget reservation | `database.py:_call_reserve_usd` + `apex:spend:{month}`, `apex:reserve:{call_id}`, `apex:acct:{call_id}` | These accounting keys are **global**, not tenant-scoped, while admission is per-tenant. Per-tenant budget isolation therefore depends on `UsageMeter` alone; the reservation ledger is shared. |
| Usage metering | `tenancy/usage.py` `UsageMeter.record_call`; `app.py:116+` records on completion | Recording happens at call completion. A crashed call that never completes records nothing. |
| Call-lock settlement | `CallAdmission.release` (`tenancy/routing.py:196`) deletes the per-tenant lock and call key | Release is unconditional on lock value match (`if self.redis.get(lock) == call_id`), which is correct, but no test here exercises two tenants settling concurrently against Redis. |

Package-level suites (6 tenancy suites, 12 HTTP contract tests) pass. Concurrency and durability across tenants under load are **not** demonstrated by them.

## 6. What this baseline does not establish

- No live SignalWire call, ElevenLabs synthesis or Hugging Face completion has been executed, and none was attempted.
- No billing charge was created. `/subscription` reports `billingEnabled: false`.
- No container deployment was performed (no Docker on this host); `scripts/deploy_staging.sh` was read, not run.
- No Oracle deployment; SSH is unauthorized.
- Multi-tenant concurrency and durable billing reconciliation are Tink's Phase 2 scope and are unverified here.

## 7. Outstanding release blockers

1. **Oracle SSH unauthorized** — key must be installed via OCI Run Command by OracleStebs; host then needs inspection before any deploy.
2. **No Docker on the verification host** — container deployment procedure is unexercised end to end.
3. **Rollback gap** (§4) — `TENANCY_ENABLED` does not disable the tenant HTTP API.
4. **Global budget/reservation keys alongside per-tenant admission** (§5) — likely the defect class Tink reported; needs remediation, not duplication.
5. **Non-atomic platform concurrency ceiling** (§5).
6. **Live provider validation** — never executed; requires Josh's explicit approval.
7. **No carrier duration cutoff** — watchdog only; worst-case overshoot of about one active interval.
8. **Retention/privacy** — Redis holds transcripts up to 24h unencrypted; no operator-facing per-call purge.
9. **Human handoff / booking** — records a request; neither transfers nor books.
10. **Credential history** — no review or rotation performed.
