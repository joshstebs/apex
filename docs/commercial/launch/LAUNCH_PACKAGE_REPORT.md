# ApexVoice commercial launch readiness package, report

Prepared 2026-11-28 by Edison for Josh, Harbour & Main. Nothing was sent to prospects, no calls were placed, no billing was activated, nothing was merged or deployed in preparing this package.

## Headline

ApexVoice is a well-tested staging product with a prepared commercial layer and an empty commercially proven tier. It has never answered a real call on a carrier path and never taken a dollar. The launch decision today is **NO-GO for paying customers**, and GO for one specific next step: the capped billing verification pilot, once its preconditions are met. Full criteria in `07-go-no-go.md`.

## Evidence tiers (detail in 01-evidence-tiers.md)

- **Implemented:** the single-tenant receptionist, the tenancy package, the commercial pages and templates, the test-mode billing package, and the Harbour & Main pilot configuration all exist in the repo. PRs #7 and #12 merged; PR #21 merged the integrated app and business dashboard to main. PRs #9 and #14 were closed unmerged; the old merge order is historical.
- **Staging-verified (agent-reported):** two Oracle staging deployments (builds 41d7a94 and b9910a7) with suites passing inside the ARM64 image, tenant isolation proven over real HTTP, restart, Redis-down, unsigned-webhook and deletion drills passing, and a verified safety state (mock provider, $0 budget, live calling off). These records were written by the deploying agent and have not been independently re-run by Edison on the Oracle host.
- **Commercially proven:** nothing. No live call, no provider invoice, no Stripe charge, no customer. This tier is empty and the package says so wherever it matters.

## PR #22 findings

PR #22 (open, branch `integration/phase2-apply`, 25 files, +2011/-96) applies Tink's Phase 2 remediation to the backend and closes seven findings, including the two that mattered most commercially: tenant spending caps that nothing enforced, and plan ceilings checked only after slot acquisition. It also closes a SQLite injection the author states they executed before fixing. Its test and staging claims are agent-reported and consistent with the staging doc in the same PR. Its own blockers: Upstash unverified, `TENANCY_ENABLED` still false pending the backfill migration, gates 3 and 4 unproven, permanent hostname pending OracleStebs. It is the live merge decision in the repo; merging remains Josh's call.

## Pricing (detail in 02-pricing-margin-model.md)

Model: CAD, FX 1.36, Stripe 2.9% + $0.30, support allowances $10/$20/$40 per month, 40% tested on the fully loaded margin at 70% and 100% of included minutes.

| Package | Recommended | Track S (standard voice $0.0803/min) at 100% | Track P (ElevenLabs $0.1658/min) at 100% |
|---|---|---|---|
| Starter | $49 / 120 min / $0.40 overage | 42.1% pass | 21.2% fail |
| Professional | $99 / 350 min / $0.35 overage | 41.1% pass | 10.9% fail |
| Business | **$209** / 800 min / $0.30 overage (raised from $199, which scored 39.6%) | 42.3% pass | 5.2% fail |
| Enterprise | Custom from $499 | 47.0% pass (illustrative) | 16.2% fail |

- Standard voice (SignalWire Say Economy+) is the only voice that can be included at these prices. ElevenLabs premium voice works only as a paid add-on (+$20 Starter, +$55 Professional at 100% utilisation math; Business per contract or capped).
- Gather worst case (+$0.075/min sensitivity) puts every tier below the floor and two tiers underwater on premium voice. Pricing is conditionally ready, contingent on the pilot.
- Annual discount capped at 10% and not offered on Business yet (it drops Business to 36.4% fully loaded at full utilisation).

## Pilot (detail in 03-billing-verification-pilot.md)

The repo's 13-call, five-group design is finalized with an LLM line item and explicit end-of-pilot evidence criteria. Expected maximum about $3.82 CAD, hard cap $5.00 CAD, named testers only, separate approval for the one recording call. It is designed, not run, and needs Josh's written approval plus provider credentials that do not exist on the staging host today.

## Prospects (detail in 04-prospects-ranked.md, local only, contains contact emails)

**25 of 25 slots are real businesses** from the master lead ledger (127 AI-receptionist prospects have an email on file and are not off-limits). Ranked by warmth of prior contact, template fit and locality, each with a personalized draft. Nothing was sent. The file is deliberately excluded from the GitHub PR because it contains personal contact addresses.

## Customer documents and website copy

`05-customer-docs.md` holds DRAFT onboarding guide, plain-language service agreement (CAD prices, cancellation terms), privacy considerations note, cancellation procedure and support process, all marked DRAFT and requiring legal review. `06-website-copy.md` is publishable-shaped copy with no testimonials, no statistics and no unsupported claims, with placeholders where proof or final prices are missing, including an explicit note that no customer quotes appear because there are no customers yet.

## Remaining blockers, in order

- Billing verification pilot not run: Gather billing and the ElevenLabs track are unknown, and the margin model cannot be finalized without them (B1 to B3).
- No Stripe charge path has ever executed against the running app, even in test mode (B4).
- `TENANCY_ENABLED` false: backfill migration not applied, voice-path tenancy unproven (T2).
- PR #22 unmerged: spending caps, throttling and the injection fix are not in main (T1).
- Legal review not commissioned (L1, L2). Permanent hostname pending OracleStebs (T3). Pilot configuration questions unanswered (S4). Upstash unverified (T4).

## Files in this package

- `REPORT.md` (this file)
- `01-evidence-tiers.md`
- `02-pricing-margin-model.md`
- `03-billing-verification-pilot.md`
- `04-prospects-ranked.md` (local only, not in the PR)
- `05-customer-docs.md`
- `06-website-copy.md`
- `07-go-no-go.md`

A draft PR carries the non-prospect documents into the repo at `docs/commercial/launch/` on branch `feature/apex-launch-package`. It is not merged.
