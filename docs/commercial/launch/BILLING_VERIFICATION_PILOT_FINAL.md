# ApexVoice billing verification pilot, final design (DRAFT, do not run without approval)

Status: PREPARED, NOT RUN. This finalizes the design already in the repo (`docs/commercial/BILLING_VERIFICATION_PLAN.md` and `docs/commercial/CONTROLLED_LIVE_TEST_PLAN.md`) and adds the LLM line item and explicit end-of-pilot evidence criteria. **No call in this plan may be placed until Josh approves it in writing.** Group D needs its own separate approval. Hard cap: **$5.00 CAD total observed provider spend** across SignalWire and ElevenLabs for the whole exercise, checked after every session, not at the end. The pilot stops the moment the cap is reached, in whichever group it is in.

## What the pilot must settle

- The SignalWire Gather speech recognition billing unit: per use, per 15-second segment of recognized speech, or a mix. Unpublished by SignalWire; worst case adds about $0.075 CAD per call minute and breaks the pricing model.
- The ElevenLabs billing track for this account: subscription credit-effective cost (modelled at $0.18 USD per 1,000 characters) versus the published direct API track ($0.04 USD per 1,000 characters for Flash/Turbo). A 4.5x difference on the largest cost component.
- The LLM line: what a real call actually costs in Llama 3.1 8B inference on the production path (tokens in and out per call, provider used, amount billed), replacing the $0.015 USD per call allowance in the pricing model.
- Confirmation that published list prices behave as expected for inbound transport, transfers (SIP Refer) and recording, and that failed or duplicated webhook deliveries cost nothing and record nothing twice.

## Preconditions (all must be true before Group A)

- PR #22 merged or explicitly waived by Josh, so the pilot runs against the code that would serve customers (spending caps enforced, durable metering on).
- The Harbour & Main backfill migration applied in staging and `TENANCY_ENABLED=true` proven there first with simulated calls, so the pilot exercises the tenant path, not only the legacy path.
- Pilot configuration confirmed: Josh answers the TO CONFIRM items in `pilots/harbour_main_pilot.json` (business hours, named test callers, pilot window, pilot number: the existing +12267732234 or a new DID at $0.50 USD/month inside the cap, receptionist name, recording stays off).
- Provider credentials placed on the staging host by Josh or Command Code. No credentials exist there today.
- Named test callers only, pilot number only, calls capped at 5 minutes by the pilot limits, one call at a time (concurrency ceilings are 1).

## Call matrix (13 calls, 5 groups, from the repo plan, unchanged in structure)

### Group A: Gather isolation, 6 calls
Prompts spoken with SignalWire Say Economy+ so synthesis cost is known and small. Testers vary the number and length of spoken answers (the Gather inputs); everything else held as constant as practical.

| Call | Gathers | Utterance lengths | Approx. length |
|---|---|---|---|
| A1 | 1 | one 5 s answer | 1 min |
| A2 | 1 | one 30 s answer | 1.5 min |
| A3 | 1 | one 60 s answer | 2 min |
| A4 | 4 | four 10 s answers | 2 min |
| A5 | 8 | eight 10 s answers | 3 min |
| A6 | 8 | eight 30 s answers | 5 min |

Why this isolates the unit: under per-use billing, A1 and A2 cost the same for recognition despite a sixfold length difference, and A4 costs about 4x A1. Under per-segment billing, A2 costs about 2x A1, A3 about 4x A1, and A6 is the most expensive call in the group. Six calls with deliberately different counts and lengths make the models predict visibly different totals. Expected maximum for the group: $1.01 USD (transport $0.099, worst-case recognition 35 segments at $0.015 = $0.525, synthesis about $0.384).

### Group B: voice synthesis isolation, 3 calls
One fixed 3,000-character passage per call, one short Gather answer each, three synthesis paths: B1 SignalWire Say Economy ($0.000008/char, $0.024), B2 SignalWire Say Standard with ElevenLabs Turbo served through SignalWire ($0.0001/char, $0.300), B3 ElevenLabs direct on the current production path ($0.540 at the credit-effective track, $0.120 on the direct API track; which one appears is itself a finding). Group maximum $0.99 USD including transport and recognition allowances.

### Group C: transfer, 1 call
Caller asks for a person; call transfers to the Harbour & Main main line (+15485610651). Verifies SIP Refer ($0.10), outbound leg (about 2 min at $0.0080 = $0.016) and inbound leg (about 3 min at $0.0066 = $0.020). Group maximum $0.14 USD.

### Group D: recording, 1 call (separate approval required)
Recording switched on for this call only, with the disclosure wording adjusted for that call. Verifies recording at $0.002/min (about $0.006) plus transport and recognition. Group maximum $0.09 USD. Recording stays off everywhere else; the product default is off and the pilot greeting discloses transcription only.

### Group E: failed and repeated requests, 2 calls
Two calls abandoned during setup, plus deliberate duplicate delivery of the resulting webhook events using staging tooling. Expected telephony cost near $0 (budgeted $0.02 USD transport). Verifies no charge lines appear for webhook deliveries and duplicates create no duplicate records or charges.

### LLM verification (no extra calls)
Groups A and B already generate real LLM traffic. For every call in those groups, record the inference provider that served the request, tokens in and out, and the amount the provider bills for the test window. If the provider bills by subscription or credit balance rather than per call, record credit consumption for the window and value it at the published track. This replaces the $0.015 USD per call allowance with a measured per-call figure, or states plainly that the provider's billing does not expose one, in which case the allowance stays and is labelled as such.

## Records captured for every call (a call without a complete record does not count and may need repeating inside the cap)

Call SID and transfer leg SID where applicable; from and to numbers; tenant routed to; start and end timestamps; app-recorded duration and provider-billed duration for the same SID; Gather count and the duration of each individual utterance from application logs; synthesis path and tier for every spoken response and the exact character count per call per path; recording on or off and its duration; transfer attempted, result, and outbound leg duration; every webhook delivery including duplicates, with timestamps; the app's own usage record (minutes after per-call rounding, TTS characters, STT seconds as recorded); LLM provider, tokens and billed amount for the call window.

## Reconciliation procedure

- SignalWire: pull per-call usage records and the itemized usage export for the test window. Match each matrix call by SID. Extract per call, exactly as the provider labels them: transport, any speech-to-text line, any text-to-speech line, any recording line, any refer charge.
- ElevenLabs: read account usage history for the window. Record credits consumed around the B3 window and any API charges; identify which published track the consumption matches.
- App side: pull the tenancy call and usage records for the pilot tenant and run the billing package's reconciliation against provider totals; report drift per call and in total.
- Analysis: fit Group A recognition charges against per-use, per-segment and mixed models; record residuals for each model, not just the winner.
- Write-back: update `docs/commercial/TELEPHONY_COST_VERIFICATION.md` moving Gather billing and the ElevenLabs track from unverified to measured, add measured rates to the voice cost model, and if measured Gather cost changes per-minute totals, update the pricing margins in the same change and flag it to Josh explicitly.

## Spend control and stop conditions

- Expected maximum total: $2.81 USD (about $3.82 CAD) including 25% contingency; $3.31 USD (about $4.50 CAD) if a dedicated pilot number is approved. The $5.00 CAD cap does not move.
- Observed spend is checked after every session against provider usage records. Any unexpected charge pattern, any charge line that cannot be attributed to a matrix call, or reaching the cap halts the exercise immediately.
- One concurrency slot, named testers only, pilot window only. No member of the public can reach the pilot number during the exercise (it is not published anywhere).

## Evidence that ends the pilot (all required)

- A completed matrix: 13 of 13 calls with complete per-call records, or a written account of which calls could not be completed inside the cap and why.
- A reconciliation memo listing, per charge type, the list price, the measured price and the variance, signed off by Edison (commercial evidence) and Command Code (backend records).
- A stated Gather billing model (per use, per segment, or mixed) with the residuals that support it, or an explicit statement that the charges do not distinguish the models, in which case pricing keeps the worst-case sensitivity and the go/no-go criteria treat Gather as unresolved.
- A stated ElevenLabs billing track for this account and a measured LLM cost per call (or a statement that it cannot be isolated).
- Updated per-minute costs for Track S and Track P using measured figures only, and a re-run of the margin model. If any tier falls below the 40% fully loaded floor at 100% utilisation on measured figures, pricing returns to Josh for a decision before any sale.

## What the pilot does not prove

A successful pilot proves billing behaviour on 13 short, scripted calls by named testers. It does not prove call quality with real customers, behaviour under concurrent load, carrier forwarding from customer phone systems, or support load. Those are separate gates in `integration/RELEASE_GATES.md` and in the go/no-go criteria.
