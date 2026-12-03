# Controlled live pilot proposal

Status: **proposal only, nothing activated.** Requires Josh's explicit approval before
any step here is executed. Staging remains at $0 budget, mock telephony, concurrency 1,
and live receptionist and outbound calling disabled until that approval is given.

## Purpose

Move from "the code path works with the mock provider" to "one real call to one real
number, within a hard spending and duration cap, with evidence captured". This is the
smallest test that produces the provider evidence Gates 3 and 4 require. It is not a
customer pilot and no external tenant is involved.

## Scope

| Item | Value |
| --- | --- |
| Business | Harbour & Main only (`ten_harbour_main`) |
| Number | `+1 (226) 773-2234` (already owned; no purchase needed) |
| Direction | Inbound only. Outbound stays disabled in code. |
| Callers | Josh, plus at most one other person he nominates |
| Maximum calls | **10** |
| Maximum duration per call | **180 seconds** (well under the 1200 s cap) |
| Total maximum talk time | **30 minutes** |
| Maximum expenditure | **$5.00 CAD** hard ceiling, enforced by the existing budget reserve |
| Billing | Inactive. No Stripe. No invoices, no charges. |
| Window | One contiguous session, then the number is repointed away |

Ten calls at 180 seconds is 30 billable minutes. At the modelled base cost of about
$0.135 CAD per minute that is roughly **$4.05 CAD**, inside the $5.00 ceiling with
margin. If the ElevenLabs rate is worse than modelled, the budget reserve stops
admission rather than overspending.

## Required credentials

Give these to the deployment as environment variables. None exist in the repository
or on the host today.

| Variable | Source | Needed for |
| --- | --- | --- |
| `SIGNALWIRE_PROJECT_ID` | SignalWire dashboard | Carrier API, call termination |
| `SIGNALWIRE_API_TOKEN` | SignalWire dashboard | Carrier API auth |
| `SIGNALWIRE_SIGNING_KEY` | SignalWire dashboard | Webhook signature verification. **Set this**: today signatures fail closed only because no key is configured, so with a key the header-trust path becomes active |
| `SIGNALWIRE_SPACE_URL` | Already set (`harbour-and-main.signalwire.com`) | Routing |
| `ELEVENLABS_API_KEY` | ElevenLabs dashboard | Speech synthesis |
| `HUGGINGFACE_API_KEY` | Hugging Face account | Conversation reasoning |
| `UPSTASH_REDIS_REST_URL` / `_TOKEN` | Upstash free tier | Durable call state, locks, budget, usage retry queue. **Required for this pilot**: without it there is no budget enforcement and settlement is unverified |

`APEX_ADMIN_TOKEN` and `CRON_SECRET` are already set on staging.

## Environment changes for the pilot

Applied only for the session, and reverted after:

```sh
APEX_ENVIRONMENT=production
RECEPTIONIST_ENABLED=true
TENANCY_ENABLED=true          # after the backfill migration (see below)
MONTHLY_BUDGET_LIMIT_CAD=5.00 # the pilot ceiling, held in CAD, not a carrier cap
# MONTHLY_BUDGET_LIMIT_USD is left unset: it defaults to 3.57 USD, derived from
# the CAD ceiling at the worst-case FX rate of 1.40 so the CAD ceiling holds.
APEX_MAX_CALL_RESERVE_USD=1.00
MAX_CALL_DURATION_SECONDS=180 # matches the pilot cap
MAX_CONCURRENT_CALLS=1
TENANT_MAX_CONCURRENT_CALLS=1
```

`TENANCY_ENABLED=true` requires the backfill first. Until the migration runs, the flag
must stay false; enabling it with no migrated tenant refuses every call.

## Emergency stop controls

Three independent stops, in the order to reach for them:

1. **Pause, no restart.** `POST /api/operations/pause` with the operations token sets
   the pause flag atomically and requests carrier termination for every active call.
   New calls are refused immediately. This is the fastest stop and does not disturb
   configuration.
2. **Disable the receptionist.** Set `RECEPTIONIST_ENABLED=false` and restart. Every
   inbound call is answered with the "not yet available" message and no provider is
   contacted.
3. **Remove the number's webhook.** In SignalWire, clear the voice and status URLs for
   the DID. The carrier then has nowhere to send the call, which stops traffic at the
   source.

Also available: stop the container (`docker stop apexvoice-staging`), which halts
everything but also stops the dashboard you may want to inspect.

Rollback of code or data: `scripts/restore_staging.sh --image-only` and
`--data <backup>`. Both were verified on disposable copies.

## Procedure

1. **Before any call.** Verify `GET /api/health` reports
   `durable_storage_configured: true` and `receptionist_provider_ready: true`.
   Run the readiness drill and require `settlement_verified: true`; with Redis missing
   it reports false and the pilot does not start.
2. **Provider checks, one each.** A single Hugging Face completion, a single short
   ElevenLabs synthesis, and a SignalWire number lookup. Each isolates one provider so
   a failure is attributable. Record the exact cost each reports.
3. **Migration rehearsal.** Run the tenant backfill against a copy of the staging
   database, confirm two businesses resolve independently, then apply to staging.
4. **One call, scripted.** Josh calls the number and follows a fixed script: greeting,
   one business question, one message request, one appointment request, silence,
   requesting a person, a request for emergency guidance, then hang up. The script is
   fixed so the transcript can be compared against the intent.
5. **Inspect, then decide.** For that single call, check the dashboard record, the
   transcript, the tenant message, and the usage entry. Only if all four are correct
   do the remaining nine calls proceed.
6. **After the session.** Repoint the DID, restore the staging environment variables
   to their inert values, and record costs.

## Evidence to collect

Per call: CallSid, start and end timestamps, carrier-reported duration, transcript,
the tenant capture created, the usage record, and the settlement outcome.

After the session, from the providers:

- **SignalWire invoice lines** for the 10 calls: billed duration and amount, plus the
  speech-recognition line, so the gather-to-STT mapping stops being an assumption.
- **ElevenLabs usage** for the same window: characters synthesised and the cost.
- **Hugging Face usage** for the same window.

These three are the only way to close:
- the Gather speech billing rate (open since Phase 3),
- the ElevenLabs rate track,
- Gate 4's "metered minutes equal billed minutes".

## Success criteria

- Every call answered with the tenant's own greeting and config.
- No call exceeds 180 seconds; the watchdog enforces it.
- No fabricated booking, transfer or callback promise in any transcript.
- Usage records reconcile with provider invoices within rounding.
- Total spend at or under $5.00 CAD.
- No cross-tenant data appears anywhere.

## Abort criteria

Stop the session immediately if any of these occur:

- A call is answered with the wrong business name.
- The assistant confirms a booking or claims a transfer.
- A call runs more than about 10 seconds past 180 seconds.
- Any tenant's data appears in another's view.
- Spend approaches the ceiling.
- Repeated provider errors.

## What this pilot does not do

- It does not onboard an external tenant.
- It does not activate billing or create a charge.
- It does not enable outbound calling.
- It does not prove scale: concurrency stays at 1.
- It does not close Gate 8's legal review, which is a separate decision.
