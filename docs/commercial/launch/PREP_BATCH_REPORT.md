# ApexVoice preparation batch, report

Prepared 2026-11-28 by Edison for Josh, Harbour & Main, under the owner-approved preparation batch. Boundaries held: the billing pilot was not run, no calls were placed, no prospect was contacted, nothing was merged or deployed, no billing was activated, and no costs were incurred. The prospect file (`04-prospects-ranked.md`) was read locally for the CASL review and was not modified, copied, or included in any remote.

## What changed

- `02-pricing-margin-model.md`: status changed from recommendation to **owner-retained provisional pricing** ($49/$99/$209 CAD standard voice, retained by Josh 2026-11-28), explicitly conditional on pilot billing evidence. Premium add-on economics finalized (below).
- `08-pilot-runbook.md` (new): the pilot design turned into an executable runbook with enforceable safeguards, prerequisite owners, a spend tally sheet, hard stop rules, an abort procedure and exact reconciliation steps. Not run.
- `05-customer-docs.md`: Canadian requirements pass across the agreement, privacy note and cancellation procedure (below).
- `09-casl-outreach-review.md` (new): CASL review of all 25 outreach drafts, a per-prospect consent-record checklist, and mandatory revised template language. Nothing sent.
- `07-go-no-go.md`: B1 updated for the runbook, B5 moved to PARTIAL (provisional prices retained; final confirmation still gated on the pilot), L1 updated for the Canadian pass, decision rule updated. **Verdict logic unchanged: NO-GO for paying customers today.**
- Draft PR #23 (branch `feature/apex-launch-package`) receives one update commit carrying the non-prospect document changes: the updated pricing model, customer docs and go/no-go, plus the new runbook and CASL review under `docs/commercial/launch/`. Not merged.

## Premium voice add-on economics (final)

Model basis identical to the pricing document (standard $0.0803/min, premium $0.1658/min, delta $0.0855/min, FX 1.36, Stripe 2.9% + $0.30, same fixed and support allowances; the replication reproduces the document's published tier margins exactly). Minimum add-on holding exactly 40% fully loaded at 100% premium usage: Starter $16.14, Professional $50.44, Business $111.39.

| Tier | Final add-on (provisional) | Margin at 70% premium usage | Margin at 100% | Margin-floor break-even usage |
|---|---|---|---|---|
| Starter (120 min) | +$20/month (validated, unchanged) | 47.7% | 43.2% (41.9% if invoiced separately) | 121% of included minutes |
| Professional (350 min) | +$55/month (validated, unchanged) | 47.5% | 41.7% (40.5% if invoiced separately) | 109% of included minutes |
| Business (800 min), full premium | Per contract, floor +$112/month | n/a | 40.1% at the floor | 100% at the floor (no cushion; that is why it is per contract) |
| Business, Premium-400 option | +$55/month, first 400 minutes premium | 40.8% at full cap use | same | Cap binds first |

Break-even usage is the premium share of included minutes at which the fully loaded margin falls to exactly 40%; above 100% means the floor holds across all included minutes. Caveat unchanged: under the Gather worst case the add-on subscriptions score 30.1% (Starter) and 24.6% (Professional), so add-on prices are provisional on the same pilot evidence as base prices.

## Pilot runbook safeguards (summary; full text in `08-pilot-runbook.md`)

- Pre-call checklist that reads live flags and budget configuration back from the running system before any call (pilot tenant only, recording off, caps and concurrency values recorded), plus a provider baseline snapshot so the cap is measured, never estimated from memory.
- Duration control in three layers: platform configuration where supported (SignalWire's SWML reference documents `answer.max_duration`; **applicability to ApexVoice's call path is UNVERIFIED** and is a Command Code prerequisite answer; no equivalent Compatibility API parameter was found in the documentation checked, and none is claimed), an application watchdog ending the call at 5:00 through SignalWire's documented call-control endpoints (existence in the codebase is a Command Code prerequisite, not an assumption), and a timed manual stop procedure that is always live.
- Spend tally after every call, provider totals checked after every session, hard stops at $4.00 CAD expected (pause and reconcile) and $5.00 CAD observed or expected (pilot over), plus immediate halts for unattributed charges, duration breaches, or a non-tester reaching the number.
- Abort procedure returning the host to its safe state, and reconciliation steps that end with the margin model re-run on measured figures only.
- Prerequisite owners: **Josh** (written approval, separate Group D approval, PR #22 decision, pilot configuration answers, account funding), **Command Code** (migration and `TENANCY_ENABLED` proof, caps read-back, call-path statement, watchdog, rollback step, complete app records, reconciliation tooling), **OracleStebs** (credentials on the host via its secret mechanism, permanent hostname, clock verification, host/build identification).

## Customer documents, Canadian pass (summary; full text in `05-customer-docs.md`)

Every legal statement is marked as a draft position for legal review, not advice. Added or revised: PIPEDA and provincial positions (Ontario basis, Alberta/BC PIPA, Quebec Law 25 exclusion, Ontario PHIPA note for clinic customers), a service-provider processing clause with cross-border subprocessor disclosure and breach notification to the customer, recording and transcription consent built on the Criminal Code one-party consent position plus privacy-statute and CRTC considerations, a two-party consent greeting script option for cross-border callers, a retention schedule (24-hour Redis expiry by design, subscription plus 90 days for call records, 30 days for recordings, caller-requested deletion, tax records retained outside the product), CASL communication terms, and cancellation/refund mechanics aligned between the agreement and the cancellation procedure (end of paid period, no partial-month refund as a draft position, final-period overage, annual early termination still an open draft item that blocks selling annual plans until settled).

## CASL review (summary; full text in `09-casl-outreach-review.md`)

- **None of the 25 drafts may be sent as written.** All 25 lack an unsubscribe mechanism and all 25 have incomplete sender identification (no mailing address, no phone in the message). Subject lines pass, with the rule that follow-up subjects are used only where a prior message was actually sent. Body claims pass against the evidence tiers.
- Consent basis is not yet established for any prospect: the ledger shows an address on file, not the conspicuous-publication facts CASL puts the onus on us to prove. Prior outbound contact does not create implied consent. Twelve ranks use individual or webmail addresses and need an individual publication check.
- Deliverables: a per-prospect consent-record checklist, an approved subject-line set, and a mandatory footer (full sender identification and unsubscribe wording) that every draft must carry. Prospects are referred to by rank and business name only; no addresses were reproduced.

## Blockers, unchanged or new

- Pilot still blocked on its prerequisites: PR #22 decision (T1), `TENANCY_ENABLED` proof (T2), permanent hostname (T3), provider credentials on the host, pilot configuration answers (S4), and Josh's written approval. The runbook removes the "no procedure" blocker only.
- Pricing finalization still blocked on measured Gather billing and the ElevenLabs track (B2, B3); provisional prices cannot be quoted until then (B5).
- Outreach blocked on a mailing address from Josh, per-prospect consent records, and legal review; sending remains a separate approval in any case.
- Legal review still not commissioned (L1, L2); the Canadian pass gives the lawyer a complete draft to review, it does not substitute for one.
- Duration enforcement has an honest gap: if the pilot call path is not SWML and no watchdog exists yet, Layer 3 (manual timed stop) is the only duration control until Command Code builds one. The runbook states this rather than papering over it.
