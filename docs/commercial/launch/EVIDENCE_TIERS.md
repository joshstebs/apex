# ApexVoice evidence tiers, PR #22 review, and staging record assessment

Prepared 2026-11-28. Three tiers are kept strictly separate. "Implemented" means code exists in the repo. "Staging-verified" means there is a record of it running on the Oracle staging host. "Commercially proven" means real provider billing or a real customer proves it. Almost everything in the staging tier rests on deployment records written by the agent that performed the deployment (Command Code's work, in PR bodies and repo docs). Those records are detailed and internally consistent, with image hashes, backup hashes and drill results, but Edison has not independently re-run them on the Oracle host. They are labelled **agent-reported staging evidence** throughout.

## PR #22 review (joshstebs/apex)

- **What it is:** "Phase 2 remediation applied, verified on ARM64 staging, seven open findings closed." Open, not draft, not merged. Branch `integration/phase2-apply` into `main`, 3 commits (21963f1d, b9910a74, ead99555), 25 files, +2011/-96. Opened 2026-11-28 22:42 UTC, after PRs #7, #12 and #21 had already merged.
- **What it changes:** applies Tink's consolidated Phase 2 patch (which includes Phase 1) to the backend and closes findings the patch itself recorded but did not fix. Code touched: `app.py` (+351/-78), `config.py`, `database.py`, new `tenancy/spending.py` and `tenancy/throttle.py`, changes to `tenancy/routing.py`, `tenancy/usage.py`, `tenancy/models.py`, `tenancy_bridge.py`, `tenant_api.py`, Dockerfile, CI workflow, plus five new test files and `docs/TENANCY_FLAG.md`.
- **Findings it closes (per the PR body):** tenant spending caps were an in-memory registry nothing read; now a persisted tenant record consulted at admission, failing closed if unreadable. Plan ceilings were only checked when slot acquisition failed; now checked before taking a slot, with in-flight minutes reserved. A SQLite column-name injection in `update_call` (the author states they executed the injection before fixing it) is closed with a shared field allowlist. Voicemail was marked recorded without writing a tenant message row; now writes the row and marks `capture_failed` if the write fails. Trusted-proxy was `--forwarded-allow-ips "*"`; now defaults to 127.0.0.1. Login throttling per email and socket. Usage counters surfaced on the dashboard with a stuck warning. Python version pinned to 3.12 consistently.
- **Concurrency and metering from the patch:** platform and per-tenant concurrency ceilings (both default 1) with the budget reservation inside the same atomic Lua script; durable usage retry with reconciliation; one usage row per call with provisional-to-carrier correction; capture IDs derived from call, tool and details.
- **Its own stated blockers (not hidden):** Upstash compatibility unverified (the full Redis command surface and both Lua scripts were proven on Redis 8.8.0 only, and the author has no Upstash credentials). `TENANCY_ENABLED` stays false because the backfill migration is not applied. Release gates 3 and 4 (live telephony, accurate billing) unproven. Permanent staging hostname still needs root-owned Cloudflare ingress work from OracleStebs.
- **Edison's assessment:** this is the most consequential open PR in the repo. It is the backend integration the Phase 3 package was waiting for, and it lands on `main`, not on the Phase 3 branch, so the merge order in the old plan (PR #12, then #7, #9, #14) is now historical: #12 and #7 merged, #21 merged, #9 and #14 were closed unmerged, and #22 is the live decision. Its test claims (49/49 legacy, 34/34 phase 2, 298/298 package suites, 19/19 Chromium against staging) are **agent-reported**; they match the staging deployment doc in the same PR but have not been independently re-run by Edison. Merging is Josh's call, and the PR itself says do not merge without approval.

## What the Oracle staging records actually prove

Two records exist in the repo: `docs/STAGING_DEPLOYMENT_2026-11-28.md` on main (integrated build 41d7a94, via merged PR #21) and `docs/STAGING_DEPLOYMENT_PHASE2_2026-11-28.md` on the PR #22 branch (build b9910a7). Both describe deployments to the Oracle host `arm-free-1`, container `apexvoice-staging`, loopback port 8100 behind a Cloudflare quick tunnel.

They prove, at the level of agent-reported records with hashes and drill logs:

- The integrated application (backend, tenancy package, commercial pages) builds as an ARM64 image and runs on real infrastructure at trivial resource cost (about 39 MiB of a 768 MiB limit, 0.14% CPU idle).
- Test suites pass inside the deployed image, including the tenant contract suite run unskipped over real HTTP (12/12), with cross-tenant probes returning 403, no-token 401, and foreign IDs indistinguishable from missing ones.
- Drills pass: container restart with all 10 tenants retained, Redis unavailable returning 503 without leaking another tenant's data, unsigned webhook returning 403, tenant deletion purging access while the audit trail survives, duplicate callback replay not double-billing, failed usage write queued and retried.
- The safety state is real and verified in the running container: `telephony_provider=mock`, `inbound_live_calls_possible=false`, `receptionist_enabled=false`, `outbound_calling_enabled=false`, `monthly_budget_limit_usd=0.0`. **Staging cannot place or bill a call.**

They do **not** prove:

- Anything about live telephony. The provider is mock and no provider credentials exist on the host. No real call has ever been answered by this system on a carrier path.
- Anything about billing. The staging record states plainly that `/subscription` returns `billingEnabled: false`, usage is labelled estimated, no Stripe webhook has ever been delivered to the running app, and no invoice has ever been reconciled.
- Voice-path tenancy. `TENANCY_ENABLED=false` in both deployments; tenancy is proven through the API and HTTP surfaces, not through the voice webhook, because the backfill migration has not been run.
- Upstash behaviour (records were made against Redis; Upstash is untested), sustained concurrent load (no soak at volume), or transcript ageing at the retention limit.

## Evidence table

### Implemented (code exists; cite branch or file)

| Capability | Where | Notes |
|---|---|---|
| Single-tenant voice receptionist (SignalWire webhooks, Gather speech, LLM answers, message capture, transfers) | `main`: `app.py`, `config.py`, `database.py`, `telephony.py`, `voice_engine.py` | The original product. Predates tenancy. |
| Tenancy package (tenants, auth, RBAC, routing, usage, lifecycle) | `main`: `tenancy/` (merged via PR #21 and earlier work) | Present on main, but the voice path does not use it until `TENANCY_ENABLED` is on and the backfill migration runs. |
| Commercial layer: onboarding, dashboard, demo pages, industry templates, pricing and privacy docs | `main`: `static/commercial/`, `docs/commercial/`, `docs/legal-drafts/` | PR #7 merged 2026-11-28. Pages save browser drafts; the onboarding wizard does not yet post its config document to the live endpoint per Gate 6. |
| Billing package (plans, test-mode Stripe handling, usage reconciliation helpers) | `main`: tenancy/billing work from PR #9 lineage and PR #21 | Test mode only, with a hard live-mode guard. No charge path has ever executed. |
| Spending caps, login throttling, durable usage retry, injection fix | PR #22 branch only (`integration/phase2-apply`) | Not on main until #22 merges. |
| Platform operations package and admin | PR #14 lineage, closed unmerged; parts superseded by PR #21/#22 work | Treat as reference material, not a merge candidate, until someone reconciles it against current main. |
| Pilot configuration for Harbour & Main | `main`: `pilots/harbour_main_pilot.json` | Draft config, verified facts only, hours and test callers still TO CONFIRM in the file itself. |

### Staging-verified (agent-reported records from the Oracle staging host)

| Claim | Record | Build |
|---|---|---|
| Integrated app runs on ARM64 Oracle, healthy, low resource use | Both staging docs | 41d7a94, then b9910a7 |
| Tenant isolation over real HTTP (401/403/indistinguishable 404) | Gate 2 in `integration/RELEASE_GATES.md` (PR #22 branch) | 41d7a94 |
| Session issue, expiry, revocation; operator token rejected on customer routes | Gate 5 | 41d7a94 |
| Operator onboarding flow over HTTP (create tenant, owner login, config save, version conflict 409) | Gate 6 | 41d7a94 |
| Browser checks against the deployed origin, 3 viewports, no overflow | Gate 7; staging docs (14/14, then 19/19) | both |
| Restart, Redis-down, unsigned-webhook and deletion drills | Gate 10; staging docs | both |
| Durable usage metering: failed writes retry, replays never double-bill | Gate 1 / Phase 2 doc | b9910a7 |
| Spending caps enforced at admission, persist across restart, fail closed | Gate 11 / PR #22 body | b9910a7 |
| Staging cannot spend money ($0 budget, mock provider, live calling flags off) | Both staging docs, verified in container | both |

### Commercially proven (real billing or real customer evidence)

| Claim | Status |
|---|---|
| A real caller has been answered on a carrier path | **Not proven. Never happened.** |
| SignalWire Gather speech billing unit and rate | **Not proven.** Not published by SignalWire; no invoice exists. |
| ElevenLabs billing track for this account (subscription credits vs direct API) | **Not proven.** No invoice or usage record reconciled. |
| LLM per-call cost on the production path | **Not proven.** Allowance only; no provider bill. |
| A Stripe charge, webhook-driven activation, dunning or refund | **Not proven.** Billing is disabled in staging; no charge path has ever executed. |
| Any paying customer, pilot customer, or signed agreement | **None.** |
| Support load per customer | **Unknown.** No customers, no tickets. Allowance in the pricing model is an assumption. |

The commercially proven tier is empty. That is the honest headline of this package: ApexVoice is a well-tested staging product with a prepared commercial layer, and it has never carried a real call or a real dollar.
