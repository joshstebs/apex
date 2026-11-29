# ApexVoice billing verification pilot, reconciled plan (ONE plan)

**Status: PREPARED, NOT RUN. NOT RUNNABLE until the safeguard verification gate below is closed.** This document reconciles the two pilot proposals into a single plan with a single budget:

- **Proposal 1 (Command Code):** `docs/LIVE_PILOT_PROPOSAL.md` on the PR #22 branch (`integration/phase2-apply`): 10 calls maximum, 180 seconds per call, 30 minutes total talk time, $5.00 CAD ceiling enforced by the application's budget reserve, one scripted functional call first with an inspect-then-decide gate, three one-shot provider checks, readiness drill requiring `settlement_verified: true`, three emergency stop controls.
- **Proposal 2 (Edison):** `03-billing-verification-pilot.md` with its executable runbook `08-pilot-runbook.md`: 13 calls in five groups, structured to isolate each billing line item, 5-minute per-call pilot cap, tally sheet with a $4.00 CAD pause and a $5.00 CAD hard stop, SID-by-SID reconciliation.

**Combined budget: $5.00 CAD total observed provider spend across SignalWire and ElevenLabs for the whole exercise, whichever proposal's calls are being run. There is one pilot and one budget, not two.** Pricing and premium add-ons are unchanged by this plan: the owner-retained provisional pricing ($49/$99/$209 CAD standard voice, premium add-ons as finalized in `02-pricing-margin-model.md`) stays provisional and conditional on this pilot's measured evidence.

## SAFEGUARD VERIFICATION GATE (read first)

**A manual timed stop alone is NOT sufficient to establish a guaranteed spending ceiling, and this pilot must not run on manual stopping alone.** The reconciled plan adopts Command Code's position that enforcement must live in the system (budget reserve, duration control), and Edison's position that enforcement must be proven, not asserted. Command Code's proposal states the watchdog enforces the duration cap and the budget reserve stops admission; both are claims about the running system that have not yet been demonstrated under pilot configuration. The following must be **VERIFIED, with evidence recorded in the session log, before the first live call**:

- **Duration enforcement verified.** Either (a) the platform duration configuration is confirmed for the actual call path (if calls are answered through SWML, `answer.max_duration` set to the pilot cap and read back from the running configuration), or (b) an application watchdog exists, is implemented for the pilot build, and has been **demonstrated in staging against the mock provider**: a simulated call that exceeds the cap is terminated by the watchdog, with the drill result recorded. A code statement that a watchdog exists is not verification.
- **Spending-cap read-back.** Tenant spending cap, per-day cap, per-call cap, concurrency and the pilot budget reserve are read back from the **running** configuration and recorded, not copied from a proposal document.
- **Reserve denomination corrected and verified.** Command Code's proposal sets `MONTHLY_BUDGET_LIMIT_USD=5.00`. That variable is denominated in USD; $5.00 USD is about $6.80 CAD and would breach this plan's $5.00 CAD ceiling. The reserve must be set to the USD equivalent of $5.00 CAD (about $3.68 USD at the 1.36 planning rate, confirmed at the rate on the pilot day) or the ceiling the reserve enforces is not the ceiling in this plan.
- **Budget enforcement demonstrated.** In staging with the mock provider, the readiness drill reports `settlement_verified: true` (Command Code's own gate), and a reserve-exhaustion drill shows the application refusing work that would exceed the pilot envelope. Admission refusal must be observed, not assumed.
- **PR #22 state settled for the pilot.** PR #22 remains pending Command Code's final security remediation (owner instruction, 2026-11-28). The pilot runs against the code that would serve customers, so either PR #22 is merged by the time the gate is reviewed, or Josh waives it in writing with the risk stated. This plan does not merge or waive anything.

Until every item above is verified, the pilot status is **NOT RUNNABLE**, regardless of approvals. The timed manual stop (runbook Layer 3) remains in force during every call as a third layer; it is never the only layer.

Owners for the gate: **Command Code** (call-path statement, watchdog implementation and staging demonstration, reserve denomination fix, spending-cap read-back, readiness and reserve-exhaustion drills, rollback step tested). **OracleStebs** (provider credentials on the staging host via its secret mechanism, permanent staging hostname, host clock verification, host and build identification). **Josh** (written pilot approval, separate written approval for the recording call, pilot configuration answers, account funding confirmation, PR #22 decision or waiver).

## Reconciled call matrix: 10 calls

The smaller of the two call sets is adopted (10), restructured so every billing line item from the 13-call design is still verified: Gather/speech recognition, voice generation on all three synthesis paths, LLM inference, inbound telephony minutes, SIP Refer transfer, recording, and failed/duplicate delivery. Planned talk time is about 24 minutes, inside Command Code's 30-minute envelope. Per-call cap is **240 seconds**, enforced per the gate above: Command Code's 180 seconds would cut the two synthesis passage calls and the eight-Gather call before their scripted content completes, destroying the data points they exist to produce; 240 seconds keeps every call well inside the product's 300-second pilot limit, and the spending ceiling is enforced by the verified reserve and the tally, not by duration alone.

| # | Call | Content | Planned length | Billing lines it verifies |
|---|---|---|---|---|
| 1 | S1, scripted gate call (Command Code step 4) | Fixed script: greeting, one business question, one message request, one appointment request, silence handling, request for a person short of transfer, emergency-guidance request, hang up. Inspect the dashboard record, transcript, tenant capture and usage entry; **the remaining calls proceed only if all four are correct** (Command Code's gate, retained). Per-utterance Gather durations taken from application logs make this a genuine multi-Gather data point for the recognition fit | about 2.5 min | Telephony minutes, Gather (multi-utterance point), LLM, Say Economy+ synthesis |
| 2 | A1 | 1 Gather, one 5 s answer | about 1 min | Gather per-use vs per-segment baseline |
| 3 | A2 | 1 Gather, one 30 s answer | about 1.5 min | Gather length contrast (6x A1 at equal count) |
| 4 | A3 | 1 Gather, one 60 s answer | about 2 min | Gather length contrast (per-segment predicts about 4x A1; per-use predicts equal to A1) |
| 5 | A4 | 8 Gathers, eight 10 s answers | about 3 min | Gather count contrast (per-use predicts about 8x A1; per-segment predicts about 80 s of recognition) |
| 6 | B1 | Fixed 1,500-character passage, Say Standard with ElevenLabs served through SignalWire, one short Gather answer | about 2.5 min | Voice generation, SignalWire-served ElevenLabs path |
| 7 | B2 | Same 1,500-character passage, ElevenLabs direct on the production path, one short Gather answer | about 2.5 min | Voice generation, ElevenLabs billing track (credit-effective vs direct API is itself a finding) |
| 8 | C1 | Caller asks for a person; transfer to the Harbour & Main main line (+15485610651) | about 3 min | SIP Refer charge, outbound leg, inbound leg |
| 9 | D1 | Recording on for this call only, disclosure wording adjusted for this call. **Separate written approval required; if not approved, this call is struck and recording stays an unverified line, stated as such in the memo** | about 2 min | Recording per-minute charge |
| 10 | E1 | Call abandoned during setup; afterwards, deliberate duplicate delivery of its webhook events using staging tooling | under 1 min | Failed-call charging, duplicate delivery creates no duplicate records or charges |

### What was cut from the 13-call design, and why

- **A6 (8 Gathers, 30 s answers, about 5 min) cut.** It was the longest and most expensive call and added one high-leverage per-segment point (240 s of recognition). The remaining five Gather points (S1 multi-utterance, A1 5 s, A2 30 s, A3 60 s, A4 80 s total) still separate the models: per-use predicts cost by count (1, 1, 1, 8), per-segment by seconds (5, 30, 60, 80). If the fit cannot distinguish the models on these points, the memo says so and Gather stays unresolved for pricing, per the original design's own rule; the answer is not bought with extra calls inside a $5 ceiling.
- **Dedicated Say Economy call (old B1) cut.** Every other call's prompts are spoken with Say Economy+, with character counts recorded per call, so that path's rate is measured nine times over without a dedicated call.
- **Second abandoned call (old E2) cut.** Duplicate webhook delivery is a tooling action on E1's events, not a property of a second call. One abandoned call plus duplicate delivery of its events verifies both behaviours.
- **Passage length reduced from 3,000 to 1,500 characters (B1, B2).** Both ElevenLabs tracks are per-character ratios (about $0.18 vs $0.04 USD per 1,000 characters, a 4.5x difference); the track is identifiable at 1,500 characters ($0.27 vs $0.06) and the shorter passage keeps each call inside the 240-second cap.
- **Old A4 (4 Gathers, 10 s answers) merged into S1.** The scripted gate call naturally produces multiple Gathers (message and appointment collection), and the fit uses recorded per-utterance durations, so a separate prescribed 4-Gather call adds cost without adding a distinct prediction.

### What was adopted from Command Code's proposal

- The 10-call ceiling and the inspect-then-decide gate after the first call.
- The three one-shot provider checks before calls begin (one Hugging Face completion, one short ElevenLabs synthesis, one SignalWire number lookup), so a provider failure is attributable before any call. Budgeted inside the tally at a few cents; they count against the same $5.00 CAD.
- The readiness drill (`settlement_verified: true`) as a hard pre-condition, folded into the verification gate.
- The three emergency stop controls as abort layers, in order: operations pause endpoint (requests carrier termination for active calls), `RECEPTIONIST_ENABLED=false` with restart, removing the DID's webhook URLs in SignalWire. The container stop stays a last resort because it also stops the dashboard.
- The abort criteria: wrong business name in a greeting, a fabricated booking or transfer claim in any transcript, any call running more than about 10 seconds past its cap, any cross-tenant data, spend approaching the ceiling, repeated provider errors.
- The success criteria: tenant-correct greetings, no cap breaches, no fabricated commitments in transcripts, usage records reconciling with provider invoices within rounding, total spend at or under $5.00 CAD, no cross-tenant data anywhere.
- Environment discipline: pilot flags applied only for the session and reverted after; `TENANCY_ENABLED=true` only after the backfill migration; concurrency 1 everywhere; inbound only; billing and Stripe inactive.

## Expected cost (modelled, not measured)

- Structured estimate from the 13-call design's per-group maximums, adjusted for the cuts: Gather group about $0.65 USD, synthesis group about $0.52 USD, transfer $0.14 USD, recording $0.09 USD, abandoned call about $0.01 USD, provider checks about $0.05 USD. Subtotal about $1.46 USD; with 25% contingency about $1.83 USD, roughly **$2.48 CAD** at 1.36.
- Cross-check on Command Code's flat model (about $0.135 CAD per minute, 30 minutes reserved): planned talk time of about 24 minutes gives roughly **$3.24 CAD**.
- Both estimates sit inside the $5.00 CAD ceiling with headroom. The ceiling is nevertheless enforced by the verified reserve and the tally hard stops, because both estimates rest on the unverified Gather rate that this pilot exists to measure.

## Session procedure, tally and reconciliation

Carried over unchanged from `08-pilot-runbook.md`, with the tally sheet renumbered to the 10 calls above (S1, A1 to A4, B1, B2, C1, D1, E1):

- Phase 0 pre-call checklist completed and signed off before the first call of every session, including provider baseline snapshots; observed spend is measured against the baseline, never against memory.
- One call at a time, matrix order, named testers only, pilot number only, inside the approved window.
- After every call, the tally row is completed (SID, times, app and provider durations, expected cost, running total). A call without a complete record does not count toward the matrix.
- Hard stops, no discretion: running expected total reaches **$4.00 CAD**, pause and reconcile before any further call; observed or expected total reaches **$5.00 CAD**, the pilot is over; any unattributed charge line, any duration breach, or any non-tester reaching the number halts the session immediately.
- Abort procedure per the runbook: stop placing calls, end any live call, apply the rollback configuration to the safe state and read it back, snapshot provider usage, write the abort note, notify Josh the same day. Resuming after an abort is a new written approval.
- Post-pilot reconciliation per the runbook, in order: raw SignalWire usage export saved first; per-call SID matching with provider-labelled lines (transport, speech-to-text, text-to-speech, recording, Refer); ElevenLabs usage for the window with the track identified; LLM provider usage for the window (Hugging Face on this configuration), replacing the per-call allowance with a measured figure or stating plainly that it cannot be isolated; application reconciliation run with drift reported per call; Group A recognition charges fitted against per-use, per-segment and mixed models with residuals recorded for each; margin model in `02-pricing-margin-model.md` re-run on measured figures only, with any tier below the 40% floor returned to Josh as a pricing decision; `docs/commercial/TELEPHONY_COST_VERIFICATION.md` and go/no-go criteria updated; evidence pack filed and signed off by Edison (commercial evidence) and Command Code (backend records).

## End-of-pilot evidence (all required)

- A completed matrix: 10 of 10 calls with complete records, or a written account of which calls could not be completed inside the cap and why (D1 struck for lack of separate approval is a recorded outcome, not a failure).
- A reconciliation memo listing, per charge type, list price, measured price and variance.
- A stated Gather billing model with supporting residuals, or an explicit statement that the charges do not distinguish the models.
- A stated ElevenLabs billing track and a measured LLM cost per call, or a statement that it cannot be isolated.
- Updated Track S and Track P per-minute costs from measured figures only.

## What this plan does not do

It does not authorize anything, prove call quality with real customers, prove concurrent load behaviour, prove carrier forwarding, or close the legal review gate. It also does not resolve the discrepancy it records: Command Code's proposal describes its own enforcement as already in place, and this plan treats that enforcement as a claim to be verified at the gate. If Command Code's staging demonstration shows the watchdog or reserve behaving differently than described, the gate stays closed and the difference is reported to Josh, not worked around.
