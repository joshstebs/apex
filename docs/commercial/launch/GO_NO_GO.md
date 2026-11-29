# ApexVoice go / no-go criteria for the first paying customer

Every criterion below must be met, or explicitly waived by Josh in writing with the risk stated, before the first paying customer is onboarded. Status is as of 2026-11-28 and uses the evidence tiers from 01-evidence-tiers.md. A staging pass is not a substitute for a billing or live-telephony criterion.

## Technical

| # | Criterion | Status |
|---|---|---|
| T1 | PR #22 merged, or Josh waives it in writing knowing the spending-cap, throttling and injection fixes are not in production code | **NO** (open, unmerged) |
| T2 | Backfill migration applied and `TENANCY_ENABLED=true` proven in staging with simulated calls on two tenants and two DIDs staying on their own configurations | **NO** (flag false in both staging deployments; concurrent telephony isolation unproven) |
| T3 | Permanent staging/production hostname working (Cloudflare ingress for apex-staging.harbourandmain.com), not a quick tunnel that expires between sessions | **NO** (needs OracleStebs, root-owned config) |
| T4 | Upstash compatibility proven, or production runs on the proven Redis 8.8.0 surface with that decision recorded | **NO** (Redis proven; Upstash unverified, no credentials) |
| T5 | Onboarding wizard posts its configuration to the live endpoint and a full onboarding run (create, configure, test call) completes against staging | **PARTIAL** (operator HTTP flow proven; the wizard itself still saves a browser draft) |
| T6 | Transcript ageing at the configured retention limit demonstrated in staging; per-call operator deletion control exists | **NO** (tenant deletion proven; ageing and per-call deletion unproven) |
| T7 | Soak test: sustained concurrent simulated calls with zero duplicate charges and zero cross-tenant errors | **NO** (not run at volume) |
| T8 | Credential history review completed and any credential that ever appeared in git history or logs rotated | **NO** (pattern scan only; no rotation performed) |

## Billing

| # | Criterion | Status |
|---|---|---|
| B1 | Billing verification pilot run under Josh's written approval, inside the $5 CAD cap, with the reconciliation memo completed | **NO** (designed, not run; executable runbook now prepared in `08-pilot-runbook.md` with pre-call checklist, duration safeguards, tally sheet, hard stop rules, abort procedure and reconciliation steps; still needs provider credentials on the host and the prerequisite checklist closed by Command Code, OracleStebs and Josh) |
| B2 | Gather billing model measured (per use, per segment, or mixed) and the margin model re-run on measured figures with every tier at or above the 40% fully loaded floor at 100% utilisation | **NO** (Gather unpublished and unmeasured; worst case breaks all tiers) |
| B3 | ElevenLabs billing track for this account identified from a real usage record | **NO** |
| B4 | Stripe test-mode cycle executed against the running application: signed webhook delivered, checkout activates a tenant, failed payment moves to past due, recovery restores active | **NO** (billing disabled in staging; no webhook ever delivered to the app) |
| B5 | Final price list approved by Josh in writing | **PARTIAL** (updated 2026-11-28: Josh retained $49/$99/$209 CAD standard voice and the premium add-on table in `02-pricing-margin-model.md` as the provisional price list. It stays provisional, conditional on pilot billing evidence; B5 is met only when Josh confirms the final list after the pilot re-runs the margin model on measured figures) |
| B6 | Canadian tax treatment set up with professional advice (HST in Ontario; Quebec excluded or handled) | **NO** |

## Legal and privacy

| # | Criterion | Status |
|---|---|---|
| L1 | Legal drafts in `docs/legal-drafts/` reviewed by a lawyer: terms, privacy policy, recording and transcription consent, AI disclosure, acceptable use, service limitations | **NO** (all drafts, unreviewed; the customer documents in `05-customer-docs.md` now carry the Canadian pass, PIPEDA and provincial positions, recording consent including a two-party script option, retention schedule and CASL terms, every statement marked as a draft position for this review) |
| L2 | Service agreement finalized from the draft in this package, with liability and annual-plan terms settled | **NO** |
| L3 | Recording stays off by default in production configuration, and the greeting's transcription disclosure is the exact wording callers hear | **PARTIAL** (off by default and disclosed in staging config; the end-to-end disclosure on a live call is unproven because no live call has run) |
| L4 | Carrier forwarding verified for the first customer's carrier, or the customer uses a provided number | **NO** (TELUS landline conditional forwarding specifically unverified) |

## Support and operations

| # | Criterion | Status |
|---|---|---|
| S1 | Support process in this package adopted, with hours and response targets the one-operator business can actually meet | **PARTIAL** (documented as draft; not yet adopted or staffed as a commitment) |
| S2 | Incident and rollback runbook tested once against staging (the drills exist; a written incident report from at least one drill filed) | **PARTIAL** (drills run and recorded; no incident report filed) |
| S3 | Support time tracking in place from the first customer, so the pricing model's support allowances get replaced by measurements | **NO** |
| S4 | Pilot configuration TO CONFIRM items answered by Josh (hours, test callers, pilot window, pilot number, receptionist name) | **NO** (open in `pilots/harbour_main_pilot.json`) |

## The decision rule

- **Today: NO-GO for paying customers.** Billing criteria B1 to B5 and live-telephony evidence are entirely unmet, and the commercially proven tier is empty.
- **GO for exactly one thing next:** the approved, capped billing verification pilot on the Harbour & Main tenant, run from the runbook in `08-pilot-runbook.md` once its prerequisite checklist is closed (T1 or its waiver, S4, provider credentials, backend and host readiness). The pilot is how B1 to B3 get answered for about $4 CAD of expected spend. Provisional pricing ($49/$99/$209 and the premium add-on table) is retained and does not change this rule: no customer is quoted until the pilot closes and Josh confirms the final list under B5.
- A limited free or paid pilot with a friendly local business becomes defensible only after the billing pilot closes B1 to B3, T2 is proven in staging, and L1 legal review is at least commissioned with the disclosure and consent wording approved for use. Anything earlier sells a product whose per-minute cost is genuinely unknown.
