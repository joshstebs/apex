# ApexVoice billing verification pilot, executable runbook

**Status: PREPARED, NOT RUN.** This runbook executes the design in `03-billing-verification-pilot.md`. No step in this document may be performed until Josh approves the pilot in writing. Group D (the recording call) needs its own separate written approval. Hard cap: **$5.00 CAD total observed provider spend** across SignalWire and ElevenLabs for the entire exercise. The cap does not move, and no one running the pilot has authority to raise it.

Roles: **Approver and account owner:** Josh. **Pilot lead (runs the sessions, keeps the tally, owns the reconciliation memo):** Edison. **Backend readiness:** Command Code. **Staging host:** OracleStebs. **Test callers:** the named individuals in the approved pilot configuration, nobody else.

## Prerequisite coordination checklist (all items closed, with evidence, before Phase 0)

### Josh (approver)

- [ ] Written approval for the pilot placed on file, naming the pilot window and the $5.00 CAD cap. Separate written approval for Group D, or Group D is struck from the matrix.
- [ ] PR #22 merged, or a written waiver stating the pilot runs without its spending-cap, throttling and injection fixes (go/no-go T1).
- [ ] Pilot configuration TO CONFIRM items answered: business hours, named test callers, pilot window, pilot number (existing +12267732234 or a new DID at $0.50 USD/month inside the cap), receptionist name, recording stays off outside Group D (go/no-go S4).
- [ ] SignalWire account funded and ElevenLabs account in good standing, with balances confirmed by Josh; the accounts are his and nobody else can verify funding.
- [ ] Final call on the staging data store for the pilot window: proven Redis surface, or Upstash verified (go/no-go T4).

### Command Code (backend readiness)

- [ ] Backfill migration applied in staging and `TENANCY_ENABLED=true`, proven with simulated calls on the pilot tenant before any live call (go/no-go T2).
- [ ] Tenant spending caps and pilot limits read back from the running configuration and recorded in the session log: per-call cap 5 minutes, concurrency 1, pilot tenant budget set so the application itself refuses work past the pilot envelope.
- [ ] Call-path statement: which SignalWire API surface answers pilot calls (SWML or Compatibility API), in writing in the session log. If SWML, `answer.max_duration` set to 300 in the pilot call flow (see Duration safeguards). If Compatibility API, an explicit statement that no platform duration parameter is being relied on.
- [ ] Duration watchdog (Layer 2 in Duration safeguards) implemented and dry-tested against a simulated call in staging, with the dry test result recorded; or an explicit statement that it does not exist, in which case Layer 3 is the only stop and the pilot lead confirms a second operator is present for every call.
- [ ] Rollback step documented and tested in staging: the exact configuration change that returns the host to the safe state (live calling off, mock or disabled provider path) after the pilot or an abort.
- [ ] Application records verified complete for a simulated call against the record list in `03-billing-verification-pilot.md` (SIDs, per-utterance Gather durations, synthesis path and character counts, webhook deliveries, LLM provider and tokens).
- [ ] Billing package reconciliation tooling runs against staging data, so the post-pilot reconciliation is a procedure, not a build task.

### OracleStebs (staging host)

- [ ] Provider credentials placed on the staging host through the host's secret mechanism: SignalWire project credentials, ElevenLabs key, LLM provider credentials. Credentials never travel through chat, git, or this document. Confirmation states only that they are present and the application reads them.
- [ ] Permanent staging hostname working (Cloudflare ingress for apex-staging.harbourandmain.com), so webhook URLs stay valid for the whole pilot window; no quick tunnels (go/no-go T3).
- [ ] Host clock and timezone verified against UTC, so app timestamps can be matched to provider records by SID and time.
- [ ] Written confirmation that the staging host is the host the pilot runs on, with the deployment build identified (commit or build id in the session log).

## Phase 0: pre-call checklist (completed and signed off in the session log before the first call of every session)

- [ ] Approval documents on file and the session is inside the approved pilot window.
- [ ] Safe-state flags verified by reading the running configuration, not from memory: live calling enabled for the pilot tenant only, every other tenant disabled, `billingEnabled` state as expected for the pilot, recording **off** (on only inside an approved Group D call).
- [ ] Budget configuration verified by reading the running configuration: tenant spending cap value, per-day cap value, pilot limits (5-minute per-call cap, concurrency 1). Record the values in the session log.
- [ ] Provider baseline snapshot taken: SignalWire usage export or dashboard totals for the account as of session start, and the ElevenLabs credit or usage balance. Record both numbers; reconciliation and the cap are measured against this baseline, never against memory.
- [ ] Duration safeguards armed: Layer 1 configuration confirmed if applicable, Layer 2 watchdog running (or Layer 3 staffing confirmed), operator stopwatch ready, pilot lead knows the Call SID capture point.
- [ ] Tally sheet open (below), one row prepared per matrix call in the session's groups.
- [ ] Pilot number reachability test: one internal check that the number routes to the pilot tenant and to nothing else. This check is configuration verification, not a billable test call; if it rings through as a live call, it counts as a call, goes on the tally, and its cost counts against the cap.
- [ ] Abort path reviewed out loud by pilot lead and operator: who ends a live call, who flips the rollback configuration, who snapshots provider usage.

## Duration safeguards (three layers; at least two must be live for every call)

- **Layer 1, platform configuration (where the platform supports it).** SignalWire's SWML reference documents `answer.max_duration` (default 14,400 seconds) as a platform-enforced maximum duration for a call answered through SWML (SignalWire SWML reference, `answer` method, checked 2026-11-28). **Applicability to ApexVoice is UNVERIFIED:** it holds only if pilot calls are answered through SWML. Command Code's call-path statement (prerequisites) decides this. If SWML applies, the pilot call flow sets `max_duration` to 300 and the value is read back before Group A. If the pilot runs on the Compatibility API, no equivalent documented per-call duration parameter was found in SignalWire's Compatibility API documentation as of 2026-11-28; nobody claims one, and Layers 2 and 3 carry the full load.
- **Layer 2, application watchdog.** A timer starts from the answer timestamp the application records for each Call SID. At 5:00 elapsed, the call is ended programmatically through SignalWire's documented call-control surface: the Compatibility API "Update a Call" request with status completed, or the Calling API `calling.end` command (both in SignalWire's published REST documentation, checked 2026-11-28). Whether ApexVoice's codebase already contains this watchdog is a Command Code prerequisite answer, not an assumption.
- **Layer 3, timed manual stop (always live, regardless of Layers 1 and 2).** The operator starts a stopwatch at answer. At 4:45 the operator tells the tester to wrap up. At 5:00 the tester hangs up. If the call is still live at 5:15, the operator ends it from the SignalWire console or API immediately and the pilot lead logs a safeguard incident; the session pauses until the incident is understood.

## Session procedure

- Calls run one at a time, in matrix order, only inside the pilot window, only from named testers to the pilot number.
- After **every call**: the pilot lead completes that call's tally row, including app-recorded duration and the expected cost computed from the matrix group's expected maximums in `03-billing-verification-pilot.md`. A call without a complete record does not count toward the matrix (per the design document) and is flagged on the tally.
- After **every session**: the pilot lead pulls provider usage (SignalWire usage records for the window, ElevenLabs usage for the window) and records the observed totals against the Phase 0 baseline. Provider records can lag; if observed totals are not yet visible, the session log says so and the next session does not start until they are, or Josh accepts the lag risk in writing.
- **Hard stop rules (no discretion):**
  - Running expected total reaches **$4.00 CAD**: pause. No further calls until observed provider totals are reconciled against the tally and the remaining headroom is at least twice the next group's expected maximum.
  - Observed or expected total reaches **$5.00 CAD**: the pilot is over. Finish the current call if one is live (subject to the duration safeguards), then run the abort procedure's shutdown steps and move to reconciliation with whatever matrix coverage exists.
  - Any charge line that cannot be attributed to a matrix call: halt immediately, run the abort procedure, and do not resume without Josh's written decision.
  - Any call exceeds 5:00, or any safeguard layer fails during a call: halt the session, log the incident, and do not resume until the cause is identified.
  - Anyone other than a named tester reaches the pilot number: halt the session and notify Josh the same day.

## Spend tally sheet (one per pilot; kept with the session log)

| # | Matrix call | Call SID | Start (ET) | End (ET) | Duration, app (s) | Duration, provider (s) | Expected cost (CAD) | Running expected total (CAD) | Observed total at session check (CAD) | Complete record? | Initials |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | A1 | | | | | | | | | | |
| 2 | A2 | | | | | | | | | | |
| 3 | A3 | | | | | | | | | | |
| 4 | A4 | | | | | | | | | | |
| 5 | A5 | | | | | | | | | | |
| 6 | A6 | | | | | | | | | | |
| 7 | B1 | | | | | | | | | | |
| 8 | B2 | | | | | | | | | | |
| 9 | B3 | | | | | | | | | | |
| 10 | C1 | | | | | | | | | | |
| 11 | D1 (separate approval) | | | | | | | | | | |
| 12 | E1 | | | | | | | | | | |
| 13 | E2 | | | | | | | | | | |

Expected-cost basis: the per-group expected maximums in `03-billing-verification-pilot.md` (Group A $1.01 USD, Group B $0.99 USD, Group C $0.14 USD, Group D $0.09 USD, Group E $0.02 USD; USD figures converted at 1.36 for the tally). Expected maximum total $2.81 USD (about $3.82 CAD) including 25% contingency, $3.31 USD (about $4.50 CAD) if a dedicated pilot number was approved.

## Abort procedure

- Stop placing calls. Note the time and the reason on the tally.
- End any live call using Layer 2 or Layer 3.
- Apply Command Code's rollback configuration so the host returns to the safe state (live calling off). Confirm by reading the configuration back.
- Snapshot provider usage immediately (SignalWire and ElevenLabs) and record observed totals against the baseline.
- Write the abort note into the reconciliation memo: reason, matrix coverage achieved, expected and observed totals, any unattributed charges, any safeguard incidents.
- Notify Josh the same day with the abort note. Resuming after an abort is a new written approval, not a continuation.

## Post-pilot reconciliation (exact steps, in order)

- Export the SignalWire itemized usage for the full pilot window (account-level usage export plus per-call usage records). Save the raw exports with the session log before analysing anything.
- For each tally row, match the provider record by Call SID. Extract per call, using the provider's own labels: transport minutes and charge, any speech-to-text line, any text-to-speech line, any recording line, any SIP Refer charge. Record provider-billed duration beside app-recorded duration; flag any call where they differ by more than 5 seconds.
- Pull the ElevenLabs usage history for the window. Record credits consumed across the Group B window and any API charges; state which published track the consumption matches (subscription credit-effective or direct API), or state that it cannot be distinguished.
- Pull the LLM provider's usage for the window: provider, tokens in and out per call window, amount billed or credits consumed. If the provider exposes no per-call figure, the memo says so and the pricing allowance stays labelled as an allowance.
- Run the application's billing reconciliation (tenancy call and usage records for the pilot tenant against provider totals). Report drift per call and in total; any duplicate record or duplicate charge is reported as its own finding.
- Fit Group A recognition charges against the three candidate models (per use, per 15-second segment, mixed). Record the residuals for each model in the memo, not only the winning model. If the charges do not distinguish the models, the memo states that plainly and Gather stays unresolved for pricing.
- Recompute Track S and Track P per-minute costs using measured figures only, then re-run the margin model in `02-pricing-margin-model.md`, including the premium add-on table. Any tier below the 40% fully loaded floor at 100% utilisation on measured figures goes back to Josh as a pricing decision before any sale; the memo does not quietly adjust prices.
- Update the repo's `docs/commercial/TELEPHONY_COST_VERIFICATION.md`, moving Gather billing and the ElevenLabs track from unverified to measured (or recording why they remain unverified), and update go/no-go criteria B1 to B3 with the outcome.
- File the evidence pack: approvals, session logs, tally sheet, raw provider exports, reconciliation memo. The memo is signed off by Edison (commercial evidence) and Command Code (backend records), per the design document.

## What this runbook does not do

It does not authorize anything. It does not prove call quality, load behaviour, carrier forwarding, or support load. It exists so that when Josh approves the pilot, the exercise runs inside enforceable limits and produces evidence that can settle the pricing model, and so that any person picking it up can see exactly where the hard stops are.
