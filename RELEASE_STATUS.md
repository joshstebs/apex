# ApexVoice release status (2026-11-28, integrated staging build)

## What changed in this pass

- **Container hosting.** Production behaviour was gated on the `VERCEL` variable, so the app could not run correctly anywhere else. `is_serverless_runtime()` / `is_hosted_runtime()` now distinguish an ephemeral filesystem from a long-lived container, and call-state reads and writes follow the configured store. Previously a container with Redis reserved the slot in Redis and then read an empty local SQLite, so a live call was invisible to its own webhook turns.
- **Dockerfile and Render config** added, plus `docs/DEPLOYMENT.md` (Oracle Free Tier + Cloudflare Tunnel, Render). The image runs non-root, mounts `/data`, and has a healthcheck.
- **Duplicate TTS charges fixed.** A failed shared-cache write discarded already-paid audio and the next retry synthesized it again. Clip IDs were random per call, so a retried webhook re-rendered the greeting into a new billable clip; they are now derived from voice + text (truncated SHA-256, still opaque).
- **Silent-call slot retention.** Hosted slot semantics (no TTL until carrier confirmation) were `VERCEL`-only. A silent caller on a container could lose the slot mid-call and be settled against a slot it no longer owned.
- **In-container duration watchdog** with an adaptive cadence (see below).
- **Staging readiness panel.** The drill returned `ok:true` while settlement was skipped for lack of Redis. It now reports `settlement_verified` and the dashboard states plainly when billing was not verified.
- **SQLite lifecycle.** Connections are closed per transaction (PR #6), so handles no longer leak.

## Multi-tenant integration

`docs/commercial/BACKEND_INTEGRATION_PATCH_SPEC.md` steps 2-5 are implemented against the published `tenancy/` package, which was not modified.

- The dialed number is the only source of tenant identity. Unknown and suspended numbers are refused before any billable work, with a message that names no business.
- Greeting, voice and prompt come from the tenant's own configuration, so one business cannot speak as another.
- Every clip, cache, call-state and budget key is under `apex:t:{tenant}:`. Clip ids are deterministic from text, so the tenant prefix is what keeps two tenants saying the same sentence apart. Tenant delete purges those keys before removing records.
- Customer API: session auth, RBAC on every handler, tenant/config/usage/subscription/calls/messages/appointments, export, and platform create/suspend/reactivate/delete/audit. Tenant scope always comes from the session; a foreign object id is indistinguishable from a missing one.
- The previously skipped cross-tenant contract suite now runs: 12/12 pass against the live API in CI.

## Phase 2 remediation

Tink's consolidated Phase 2 patch is applied on PR #22 and deployed as build `767376a`.
Reconciling my manual reconstruction against the original found three lost hunks (the
dashboard live-call read, the pause endpoint's multi-slot loop, and `count_active_calls`),
all recovered; a source-and-symbol test now pins every patch behaviour so a silent
transcription loss fails rather than passing review.

Beyond the patch:
- Operator spending caps are a persisted tenant record consulted at admission; they
  survive restart, cannot be raised by the tenant, are purged with the tenant, and fail
  closed when unreadable.
- Plan and cap ceilings are checked **before** a slot is taken. They were only checked on
  a failed acquisition, so an over-cap call was admitted whenever the tenant was idle.
- Plan minutes are reserved for calls already in flight, so concurrent calls cannot
  jointly overspend the allowance.
- A usage-ordering bug was found and fixed: a retried queue entry could overwrite a
  **newer** carrier figure. Writes now carry a timestamp and the queue write is atomic.
- The SQLite update path uses a shared column allowlist; it previously interpolated dict
  keys into SQL with none (an injected column expression was accepted before the fix).
- The voicemail fallback writes a tenant message row instead of only flagging the call.
- The proxy peer is the Docker bridge gateway, verified through the public hostname: a
  client-supplied `X-Forwarded-For` does not reset either login limit.
- Python is declared 3.12 everywhere.

## Login throttling (Codex audit, build `6eb2c62`)

Admission and failure recording were separate steps: the limit was checked, the
password verified, and only then was a failure recorded. Verification is the expensive
part and ran outside any lock, so concurrent requests all passed the check first.

Measured, 40 simultaneous requests against a limit of 5:

| Design | Password verifications | Refused without hashing |
| --- | --- | --- |
| Before | **40** (8x over-admission) | 0 |
| After | **5** | 35 |
| Live, deployed, via the public hostname | **8** | 32 |

Attempts are now reserved atomically before verification; a refused attempt increments
nothing, and a successful sign-in refunds its own attempt. The request body is bounded
and validated before parsing or hashing (413 oversized, 400 malformed or non-object).
A throttle-store outage fails closed with 500 rather than an unchecked credential.
21 regression tests cover both backends, concurrency, lockout expiry, spoofed proxy
headers and malformed bodies.

## Verification performed

Measured in the deployed ARM64 image and against the running staging build.

| Suite | Result |
| --- | --- |
| Standalone scripts (`qa.run_legacy`) | **55/55** |
| Phase 2 remediation, settlement, spending caps | **34/34** |
| Patch reconciliation (source and symbol level) | **21/21** |
| Multi-slot concurrency, reservations, races | **7/7** |
| Upstash REST contract (local server) | **2/2** |
| Tenant backfill, two businesses, rollback | **8/8** |
| Tenancy flag scope and leak tests | **6/6** |
| Dashboard auth, logout, stale session, errors | **10/10** |
| QA call and runner | **44/44** |
| Tenant contract (integrated fixture) | **12/12** |
| Package suites | **298/298** |
| Sustained simulated calls | 120 calls x 2 turns, **no slot or usage leaked** |
| Chromium against staging | **19/19** |

Playwright cannot run on this Android host, so browser checks run on the Oracle host and
in CI. `compileall` clean; benchmark gate passes.

## Deployed build (verified this pass)

| Item | Value |
| --- | --- |
| Commit | `ead9955` (PR #22 head; image labels `b9910a7`, the commit before its docs-only change) |
| Identity evidence | `/app/{app,config,database,tenancy_bridge,telephony,voice_engine}.py` hashes match PR #22 head byte-for-byte |
| Image | `apexvoice:phase2` `sha256:3a48349ea6e1…`, linux/arm64, `org.opencontainers.image.revision` present |
| Container | `apexvoice-staging` — healthy, **0 restarts**, 768 MB / 0.75 CPU, non-root `apex`, 38.7 MiB (5%) used |
| Volume | `apexvoice-data` → `/data`; `voice_agents.db` predates the container, so state survives redeploy |
| Staging URL | `https://important-berkeley-trip-practice.trycloudflare.com` (rotates — see blocker 3) |
| Permanent URL | `apex-staging.harbourandmain.com` — still no DNS/ingress |

## Phase 2 reconciliation against the deployed build

| Area | Verdict |
| --- | --- |
| Atomic admission | **Resolved** — per-tenant and multi-slot ceilings use one Lua `EVAL`; the platform ceiling delegates to `db.try_acquire_call_slot`, a single script covering budget reserve, slot and durable state. |
| Spending caps | **Resolved** — persisted on the tenant store, read at admission, purged with the tenant, fail-closed when unreadable; replaces the in-memory registry nothing consulted. |
| Usage reconciliation | **Resolved** — `record_call_once` is idempotent per call id, corrects a provisional duration on carrier report, and queues failed writes on `apex:usage_pending` for retry. |
| Tenant isolation | **Resolved at HTTP level** — 12/12 contract tests unskipped, six package suites, identical 401/404 bodies. Concurrency under live traffic unproven. |
| Rollback behaviour | **Documented, not changed** — `TENANCY_ENABLED` still gates voice routing only; verified live (`/api/tenants/*` → 401 with the flag off). Now defended in `docs/TENANCY_FLAG.md`. |
| Trusted proxy | **Not implemented** — no peer/proxy setting exists; throttling uses `request.client.host` only and webhook URL reconstruction still trusts forwarded headers. See blocker 5. |
| Deployment records | **Resolved** — rollback file now names generations by commit rather than bare digests. |
| Image commit metadata | **Partial** — label present, but `/api/health` exposes no `build` block, so the record's `VERIFY_AFTER_ROLLBACK` command raises `KeyError: 'build'`. |
| Customer dashboard | **Functional** — pages serve 200, login throttle returns 429 after 8 failures, no secrets in the public HTML. |

Verified on the running build: staging drill **8/8 steps**, `providers_contacted=false`,
`settlement_verified=false` (no Redis — stated honestly). CI's exact invocations pass:
**34 + 4 + 12**. GitHub CI on PR #22 passes on ARM64 container, Python/call
simulation, Commercial Chromium, security scans and required checks. Public URL:
unsigned webhook **403**; tenant API **401** without a session; forged bearer **401**.

Known test defect, not a merge blocker: `test_tenancy_flag.py` fails with
`sqlite3.OperationalError` under a combined pytest run because `config.DB_PATH` is
read at import time. CI runs that file in its own process, so CI is green.

## Controlled live pilot

`docs/LIVE_PILOT_PROPOSAL.md` is prepared and **not activated**: 10 inbound calls,
180 s each, $5.00 CAD ceiling, Harbour & Main only, with three independent emergency
stops. It requires seven provider credentials that do not exist here, plus Josh's
explicit approval. It is the only path to closing Gates 3 and 4.

## Still blocking production

1. **Live provider validation.** No real SignalWire call, ElevenLabs synthesis or Hugging Face completion has been executed, and no credentials exist on the host. Requires Josh's explicit approval.
2. **No exact carrier cutoff.** `<Dial timeLimit>` covers only a dialed leg; this receptionist uses `Gather` turns, so enforcement is a watchdog (~5s near the deadline) with worst-case overshoot of about one interval.
3. **No stable staging address.** The permanent hostname has no DNS record and quick-tunnel hostnames rotate — `underwear-association-containing-adjusted` is already dead. Needs the Cloudflare ingress rule OracleStebs documented as dashboard-manual.
4. **Billing reconciliation.** Reservations and spend are application estimates, not invoices. `/subscription` reports billing disabled; no charge is created. `settlement_verified` is false in staging because there is no Redis.
5. **Throttle/IP trust boundary is not enforced, contrary to the gate text.** The app sees `172.17.0.1` for every external caller, so the per-IP limit (30/900s) is shared by all users behind the tunnel. Reproduced: after 30 failed logins an unrelated email got 429. The same gap applies to webhook signature URL reconstruction once a signing key exists; today it fails closed because no key is configured.
6. **Retention and privacy.** Redis holds transcripts and messages up to 24 hours, unencrypted, with no operator-facing deletion control. Tenant delete does purge, but there is no per-call purge.
7. **Human handoff and booking.** A request for a person becomes a message record; an appointment becomes a `requested` record. Neither transfers, confirms, notifies staff, nor books. `TENANCY_ENABLED` stays false and the Harbour & Main backfill migration has not been applied.
8. **Historical credentials.** Tink's scan of 55 commits found no real credential, but a pattern scan cannot prove absence and no rotation was performed.
9. **Stale rollback values.** `CURRENT_COMMIT=41d7a94` predates the phase2 deploy, and the verify command raises `KeyError` because `/api/health` exposes no `build` block.

## Safety state

`RECEPTIONIST_ENABLED=false`. Outbound calling is disabled in code and cannot be
enabled by configuration. Staging forces a $0 budget and the mock provider.
`TENANCY_ENABLED=false`, so voice stays on the legacy path while the customer API
is live and authenticated. No phone number routing was changed. No live call,
charge or paid resource was created in producing this document.

## Change history

Older entries were removed because they described a Vercel-only architecture and
listed blockers that no longer exist (lock expiry, single-use clips, Vercel
deployment). For traceability use `git log --follow RELEASE_STATUS.md` and the
per-commit messages on `main`; each merge records what was verified and what was
not.
