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

## Verification performed

- **44/44 standalone scripts**, many against a real loopback `redis-server`.
- **44 call/runner pytest tests** and **12 tenant contract tests**, plus the 5 tenancy/billing package suites.
- Chromium commercial suite, ARM64 container smoke and security scans pass in GitHub CI on every PR.
- `compileall` clean; benchmark gate passes.
- 7 Playwright checks were previously green via CI only; Playwright cannot run on this Android host.

## Still blocking production

1. **Live provider validation.** No real SignalWire call, ElevenLabs synthesis or Hugging Face completion has been executed. `qa/production-evidence.json` records this as blocked.
2. **No exact carrier cutoff.** SignalWire's `<Dial timeLimit>` applies only to a dialed leg; this receptionist uses `Gather` turns, so no native limit exists. Enforcement is a watchdog: slow while idle, ~5s as the deadline approaches. Measured worst-case overshoot is about one active interval, not zero.
3. **No deployment yet.** Oracle SSH still refuses the available keys; no host has been provisioned. `scripts/deploy_staging.sh` verifies safety invariants on start.
4. **Billing reconciliation.** Reservations and spend are application estimates, not invoices. `/subscription` reports `billingEnabled: false`; no charge is ever created.
5. **Retention and privacy.** Redis holds transcripts and messages up to 24 hours, unencrypted, with no operator-facing deletion control. Tenant delete does purge, but there is no per-call purge.
6. **Human handoff and booking.** A request for a person becomes a message record. An appointment becomes a `requested` record. Neither transfers, confirms, notifies staff, nor books. `TENANCY_ENABLED` defaults to **false** and the Harbour & Main backfill migration has not been applied.
7. **Historical credentials.** No review or rotation of past credential alerts has been done in this pass.

## Safety state

`RECEPTIONIST_ENABLED=false`. Outbound calling is disabled in code and cannot be
enabled by configuration. Staging forces a $0 budget and the mock provider. No
phone number routing was changed.

## Change history

Older entries were removed because they described a Vercel-only architecture and
listed blockers that no longer exist (lock expiry, single-use clips, Vercel
deployment). For traceability use `git log --follow RELEASE_STATUS.md` and the
per-commit messages on `main`; each merge records what was verified and what was
not.
