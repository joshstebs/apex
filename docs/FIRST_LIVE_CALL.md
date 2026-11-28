# First controlled live call

This is the procedure for the first real call to a business number. Every step
must pass; a failed step is a stop, not a workaround. Do not skip ahead because a
later step looks easier.

Nothing here has been executed against live providers yet. The application
enforces the safety invariants in this document, but a live call has never been
placed, so treat the first attempt as an experiment with a rollback ready.

## What is enforceable in code vs by procedure

| Control | Enforced in code | Note |
| --- | --- | --- |
| Outbound calling disabled | yes | Hard-coded `False`; no configuration turns it on. |
| Staging cannot spend | yes | Budget forced to $0, mock provider. |
| Caller hears no fabricated booking | yes | Fallback replies never confirm; tools only record requests. |
| Single concurrent call per tenant | yes | Tenant lock in Redis. |
| Duration cap | **partly** | Watchdog polls every ~5s near the deadline. Worst-case overshoot is about one active interval. **Not a carrier-native cutoff.** |
| Webhook authenticity | yes | Signature enforced; unsigned requests are 403. |
| Live calling allowed | **no** | `RECEPTIONIST_ENABLED` defaults false. This is a deliberate step below. |

## 0. Prerequisites

- A deployed staging instance that passes `scripts/deploy_staging.sh --check`.
- SignalWire credentials for the Space that owns the number.
- Credentials: `SIGNALWIRE_PROJECT_ID`, `SIGNALWIRE_API_TOKEN`,
  `SIGNALWIRE_SIGNING_KEY` (or the API token used as the signing key).
- `ELEVENLABS_API_KEY` and `HUGGINGFACE_API_KEY`.
- Durable storage: `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN`.
- A public HTTPS hostname routing to the container. Set `PUBLIC_URL` to exactly
  that hostname; webhook signatures are computed over it.
- One tenant migrated or created (see "Tenant setup" below) with the test DID
  attached and `status=active`.

## 1. Verify the deployment is inert

```sh
BASE=https://apex-staging.example.com
curl -fsS $BASE/api/health | python3 -m json.tool
```

Require, before continuing:

- `staging: true`, `telephony_provider: "mock"`
- `receptionist_enabled: false`, `outbound_calling_enabled: false`
- `durable_storage_configured: true`

An unsigned webhook must be refused:

```sh
curl -s -o /dev/null -w '%{http_code}\n' -X POST $BASE/webhooks/signalwire/voice -d 'CallSid=x'
# expected: 403
```

## 2. Run the in-process readiness drill

```sh
curl -fsS -X POST -H "Authorization: Bearer $APEX_ADMIN_TOKEN" $BASE/api/staging/exercise | python3 -m json.tool
```

Require every step `ok: true` **and** `settlement_verified: true`. If Redis is not
configured the drill reports `settlement_verified: false`: fix storage before
dialing. The drill contacts no provider, so passing it does not prove the
providers work.

## 3. Verify each provider independently

Do these before any call, so a failure is attributable to one system.

**Hugging Face** — one completion, confirm a non-empty reply.

```sh
curl -s https://router.huggingface.co/v1/chat/completions \
  -H "Authorization: Bearer $HUGGINGFACE_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"meta-llama/Llama-3.1-8B-Instruct","messages":[{"role":"user","content":"Reply with the single word ready"}],"max_tokens":8}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["choices"][0]["message"]["content"])'
```

**ElevenLabs** — one short synthesis, confirm MP3 bytes are returned. This spends
a small amount of credit.

```sh
curl -s -o /tmp/apex-test.mp3 -w '%{http_code} %{content_type} %{size_download}\n' \
  "https://api.elevenlabs.io/v1/text-to-speech/${ELEVENLABS_DEFAULT_VOICE_ID}" \
  -H "xi-api-key: $ELEVENLABS_API_KEY" -H 'Content-Type: application/json' \
  -H 'Accept: audio/mpeg' \
  -d "{\"text\":\"This is a provider test.\",\"model_id\":\"${ELEVENLABS_MODEL_ID:-eleven_turbo_v2_5}\"}"
```

**SignalWire** — confirm the DID belongs to this Space and supports voice:

```sh
curl -s -u "$SIGNALWIRE_PROJECT_ID:$SIGNALWIRE_API_TOKEN" \
  "https://$SIGNALWIRE_SPACE_URL/api/laml/2010-04-01/Accounts/$SIGNALWIRE_PROJECT_ID/IncomingPhoneNumbers.json" \
  | python3 -c 'import json,sys; [print(n["phone_number"], n.get("sid")) for n in json.load(sys.stdin)["incoming_phone_numbers"]]'
```

## 4. Tenant setup

The tenant that owns the DID must exist and be active. Tenant onboarding is a
platform-operator action:

```sh
curl -fsS -X POST $BASE/api/platform/tenants \
  -H "Authorization: Bearer $APEX_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"legalName":"Harbour & Main","displayName":"Harbour & Main",
       "ownerEmail":"owner@example.com","ownerPassword":"<long password>",
       "planTier":"professional","did":"+12267732234"}'
```

Confirm routing resolves before dialing:

```sh
curl -fsS $BASE/api/health >/dev/null   # must still report durable storage true
```

A number that resolves to no active tenant is refused with "This number is not in
service" and creates no record. That is the correct behaviour, not a bug.

## 5. Point the DID at the deployment (the moment it can ring)

SignalWire Phone Numbers → the test DID → Edit Settings → Inbound Call Settings,
using the **Compatibility API / cXML** handler:

- Voice URL (POST): `$BASE/webhooks/signalwire/voice`
- Status callback (POST): `$BASE/webhooks/signalwire/status`

Do this only after steps 1–4 pass. Until now nothing can reach the app.

## 6. Enable the receptionist, then dial once

Set on the deployment, then restart:

```sh
APEX_ENVIRONMENT=production
RECEPTIONIST_ENABLED=true
REQUIRE_MATCHING_INBOUND_NUMBER=true
MONTHLY_BUDGET_LIMIT_USD=5.00      # platform ceiling, not a carrier cap
APEX_MAX_CALL_RESERVE_USD=3.00     # conservative full-call reservation
```

Call the number yourself. Verify, in order:

1. The greeting names the correct business and discloses that it is automated.
2. Your speech is transcribed in the dashboard transcript.
3. A reply is spoken (ElevenLabs audio, or carrier speech if synthesis failed).
4. Ask for an appointment: you are told it is a **request pending confirmation**,
   never confirmed.
5. Ask for a person: you are told a message will be taken, never transferred.
6. Hang up. The status callback settles the call.

## 7. Verify after the call

- `/api/dashboard` (admin token): the call appears with duration and estimated cost.
- The tenant dashboard: the call, and the message or appointment request, appear
  for **that tenant only**.
- Redis: no `apex:t:*` key from another tenant changed. Spot check:
  `SCAN 0 MATCH apex:t:* COUNT 100`.
- If the status callback never arrived, the watchdog settles the reservation at the
  cap. Confirm `stale_unsettled` is empty after the grace period.

## 8. Roll back immediately if

- The greeting names the wrong business.
- The assistant confirms a booking or claims a transfer.
- A call runs past the cap by more than a few seconds.
- Any cross-tenant data appears.
- Provider errors repeat.

Rollback is: set `RECEPTIONIST_ENABLED=false` and restart, then remove the DID's
webhook in SignalWire. The app refuses new calls within one restart; in-flight
calls end at the cap.

## Known gaps to state plainly

- **No exact carrier cutoff.** SignalWire's `<Dial timeLimit>` applies only to a
  dialed leg, and this receptionist uses `Gather` turns, so no native duration
  limit exists. Enforcement is a ~5-second watchdog.
- **No live transfer.** Asking for a person creates a message.
- **No real booking.** Appointments are requests; no calendar integration exists.
- **No billing.** Usage is recorded; no charge is created.
- **No staff notification.** Records appear in the dashboard; nobody is emailed or
  paged.
- **Transcripts in Redis are unencrypted** and retained up to 24 hours.

## Required credentials

| Variable | Purpose |
| --- | --- |
| `SIGNALWIRE_PROJECT_ID`, `SIGNALWIRE_API_TOKEN` | Carrier API and call termination |
| `SIGNALWIRE_SIGNING_KEY` | Webhook signature verification |
| `ELEVENLABS_API_KEY` | Speech synthesis |
| `HUGGINGFACE_API_KEY` | Conversation reasoning |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | Durable call state, locks, budget |
| `APEX_ADMIN_TOKEN` | Operator and platform endpoints |
| `APEX_OPERATIONS_TOKEN` | Command Center pause endpoint (optional) |
| `CRON_SECRET` | External scheduler endpoint (optional on a container) |
| `PUBLIC_URL` | Exact public HTTPS hostname for signature checks |
