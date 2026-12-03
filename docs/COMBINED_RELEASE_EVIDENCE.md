# ApexVoice combined release evidence

Final combined build: **`de1db19`**, image `apexvoice:final`
`sha256:35438a037221dcaf740f9ce6de6148c2bce32c438d8b49f9c7dc4e1c34cc246f`,
deployed on `arm-free-1` as `apexvoice-staging`.

Nothing is merged. No live calls, paid APIs, billing or production tenant migration
were activated.

## What this build contains

| Work | Status |
| --- | --- |
| Phase 2 remediation (Tink) + reconciliation | integrated, 3 lost hunks recovered |
| Container hosting, duplicate-charge fixes, duration watchdog | merged earlier |
| Multi-tenant isolation, customer API, dashboards (PR #21) | merged earlier |
| Spending caps, plan reservation, SQLite allowlist, voicemail fix | this branch |
| Login throttle atomic reservation (Codex finding 1) | this branch |
| Stream-bounded body, window-bound refunds, non-evicting store (review findings) | this branch |
| Webhook host validation, configurable proxy trust (PR #25) | **integrated here** |

## Review findings, each measured

### 1. Body limit enforced after buffering
`await request.body()` read the whole upload before the 8 KiB check. The route now
consumes `request.stream()`, stops at the limit, discards what it collected, and also
refuses early on an oversized declared `Content-Length`. Live: a 40 KB sign-in body
returns **413**.

### 2. Refund could hit a newer window
With window-agnostic keys, a stale refund decremented the new window. Demonstrated:
new-window count went 1 -> 0, granting an attacker an attempt. Keys are now
window-scoped and a reservation id makes refunds idempotent. With the fix the same
sequence leaves the count at 1, and a duplicated release refunds 0.

### 3. In-memory store could evict active protections
It pruned only above a threshold and could drop live entries. It is now strictly
bounded: prune expired first, then raise `ThrottleCapacityError` rather than evict.
The login route turns that into **503**, so a full store refuses sign-in instead of
checking a password unprotected.

### Login concurrency, before and after

| Measurement | Before | After | Live, deployed |
| --- | --- | --- | --- |
| Password verifications (limit 5) | 40 (8x) | 5 | — |
| 40 parallel sign-ins | 40 verified | — | **8 verified, 32 refused** |

### Webhook host validation (PR #25, independently confirmed)
With a signing key set, a client-supplied `X-Forwarded-Host` chose the string
signatures were verified against; `app.py` read headers directly so uvicorn's proxy
trust never applied. After the merge an attacker host reconstructs to `PUBLIC_URL`.
Live through the public hostname: attacker host returns **403 on /voice, /gather and
/status**; an unsigned request returns 403.

## Test totals

| Suite | Result |
| --- | --- |
| Standalone scripts | **57/57** |
| Throttle hardening + review findings + proxy | **49/49** |
| Phase 2, settlement, caps, reconciliation, concurrency, backfill, dashboard, upstash | **82/82** |
| QA call + runner | **44/44** |
| Tenant contract (integrated fixture) | **12/12** |
| Tenancy flag (isolated) | **6/6** |
| Package suites | **298/298** |
| Chromium against staging | **19/19** |
| Benchmark gate | pass |

## Deployment state, verified

`staging`, `mock` telephony, `inbound_live_calls_possible=false`,
`receptionist_enabled=false`, `outbound_calling_enabled=false`, budget `0.0`,
`max_concurrent_calls=1`, `durable_storage_configured=true`. Container healthy,
768 MB / 0.75 CPU. Existing services on 3001/3002 untouched.

Backup taken before deploy: `apexvoice-20261129T015553Z` with SHA-256 for both
databases. Previous container retained stopped as `apexvoice-staging-old`.
Rollback: `scripts/restore_staging.sh --image-only` or `--data <backup>`.

## Staging URL

https://important-berkeley-trip-practice.trycloudflare.com — a quick tunnel. The
permanent `apex-staging.harbourandmain.com` still resolves to Cloudflare with no
ingress rule; that needs the dashboard-side change in `docs/ORACLE_STEBS_HANDOFF.md`.
