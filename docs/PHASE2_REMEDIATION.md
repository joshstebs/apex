# ApexVoice phase 2 remediation

Base: `main` at `50a4ee6` (checked before starting; no newer commits). This patch supersedes the
phase 1 audit patch and already contains it. Apply this one only.

## What changed

| Area | Change | Files |
|---|---|---|
| Concurrency | `MAX_CONCURRENT_CALLS` (platform) and `TENANT_MAX_CONCURRENT_CALLS` (per tenant) are now real ceilings, both default 1 (unchanged behaviour). Optional operator-only `TENANT_CONCURRENCY_OVERRIDES='{"ten_x": 3}'`. A tenant's ceiling is never above the platform ceiling and is never read from tenant-editable config. | `config.py`, `database.py`, `tenancy/routing.py`, `app.py` |
| Budget | Budget reservation stays in the same single Lua script as the slot, for any ceiling. The multi-slot script is derived from the single-slot script by exact-match replacement that fails loudly if the base script changes. | `database.py` |
| Usage durability | Settlement writes a durable retry entry (`apex:usage_pending`) before writing usage, deletes it on success, and `reconcile_pending_usage()` retries it every maintenance cycle. Tenant slot release no longer depends on the usage write. | `app.py`, `tenancy_bridge.py` |
| Duplicate billing | One usage row per call (id derived from the call id). Replayed carrier callbacks are no-ops. A replay also repairs a usage write lost after the budget settled. | `tenancy/usage.py` |
| Provisional duration | Stale/manual settlement records provisional minutes. The carrier callback replaces them. A provisional figure never overwrites a carrier figure. | `tenancy/usage.py`, `tenancy/models.py` |
| Overwrites | Capture ids come from call id + tool + details, so two different requests in one call are two rows and a retried turn is still one row. | `app.py` |
| False success | If the tenant store write fails the caller hears a failure message, no "Details captured" is logged, nothing is added to `extracted_data`, and the call is marked `capture_failed`. | `app.py` |
| Owner name | Tenant calls no longer carry "Josh Stebs". The single-business line reads `RECEPTIONIST_OWNER_NAME` (default unchanged). | `app.py`, `config.py` |
| Login throttle | Failed logins are counted per email (default 8) and per socket address (default 30) per 900 s, shared in Redis when present. Locked-out attempts get 429 + `Retry-After` and the password is not checked. | `tenancy/throttle.py`, `tenant_api.py` |

## Integration notes for Command Code

New environment variables (all optional): `MAX_CONCURRENT_CALLS`, `TENANT_MAX_CONCURRENT_CALLS`,
`TENANT_CONCURRENCY_OVERRIDES`, `LOGIN_MAX_FAILURES_PER_EMAIL`, `LOGIN_MAX_FAILURES_PER_IP`,
`LOGIN_THROTTLE_WINDOW_SECONDS`, `RECEPTIONIST_OWNER_NAME`. Bad values fall back to the default.

1. **Do not change `MAX_CONCURRENT_CALLS` between 1 and >1 while any call is active.** At 1 the
   slot is a string key; above 1 it is a sorted set under the same key name. Switching with a
   live slot makes admission fail closed (Redis WRONGTYPE becomes "store unavailable"), it does
   not over-admit. Change it in a quiet window. Keep it at 1 for staging unless you are testing it.
2. Redis needs `EVAL`, `ZADD`, `ZSCORE`, `ZCARD`, `ZREM`, `ZREMRANGEBYSCORE`, `HSET`, `HGET`,
   `HDEL`, `HGETALL`. The scripts were run against a real Redis 6.2 only. Not run against Upstash.
3. The maintenance endpoint response only gains `usage_pending` while a retry is outstanding.
   Alert on it, and on the ops error `tenant_usage_stuck` (20 failed retries).
4. Login throttle uses the socket address. See finding M1 below: the container's uvicorn flags let
   a client choose that address, so the per-IP limit is weak until M1 is fixed. The per-email
   limit is not affected.
5. Plan minutes are metered when a call ends. Several simultaneous calls from one tenant can
   overshoot its plan by up to ceiling x 20 minutes before the next admission is refused.
   Keep the tenant ceiling low until in-flight minutes are reserved (not done, see below).

## Findings from the expanded read (not fixed here)

Confirmed means reproduced or read directly in the cited code.

- **M1 medium, confirmed by reading `Dockerfile`:** `uvicorn ... --proxy-headers --forwarded-allow-ips "*"`
  trusts `X-Forwarded-For` from any client. Any per-address control (the new IP throttle, logs) and the
  public-URL reconstruction used for webhook signatures can be influenced by the client. Restrict
  `--forwarded-allow-ips` to the platform proxy. Deployment is Command Code / OracleStebs territory, so
  I did not change it.
- **M2 medium, confirmed by search:** `ops/actions.py` `SpendingCaps` (operator tenant caps) is an
  in-memory registry; nothing outside `ops/` and tests reads it, so a cap set by an operator does not
  stop calls and is lost on restart.
- **L1 low:** the voicemail fallback (`remember_caller_message`) keeps the caller's words only on the
  call record, not in the tenant's messages store, so staff may not see it in the tenant dashboard.
- **L2 low:** `database.py` `update_call` (SQLite path) builds the column list from dict keys without an
  allow-list. All current callers are internal, so this is theoretical.
- **L3 low:** `Dockerfile` uses Python 3.12 but `pyproject.toml` requires >=3.13. `DRILL_SIGNING_KEY` is a
  literal, used only for the staging drill's own self-signature.
- **L4 low:** `.env.example`, `README.md` and `config.py` commit the SignalWire number id and the business
  phone number. Identifiers, not credentials.

## Secret scan (read-only, full history)

55 commits across all remote branches, scanned for cloud/API key shapes, private keys, JWTs, and
`*_TOKEN/_SECRET/_KEY/_PASSWORD = "<literal>"` assignments. No real credential found. Every literal
hit is a test placeholder (`synthetic`, `test-only`, `hf_secret_huggingface_token_445566`,
`sk_live_placeholder_not_real`, fixture passwords). Only tracked env file is `.env.example` (blank values).
Nothing to redact or rotate on this evidence. A pattern scan cannot prove absence: it would miss
secrets in unusual formats.

## Not done / not inspected

- No pre-reservation of plan minutes for in-flight calls (note 5). No change to `SpendingCaps` wiring (M2).
- Webhook replay (no timestamp/nonce) is unchanged from phase 1 and still theoretical.
- Read only in part: `database.py` (admission, settlement, slots, call updates), `tenancy/store.py`,
  `tenancy/lifecycle.py`, `ops/`, frontend `static/`. Not read in depth: `billing/` beyond its unit
  tests, `site/`, `scripts/`, `cloudflare_worker.py`, `api/`, `voice/`.
- Frontend was read for unsafe DOM writes only (dashboard output is escaped); never run in a browser.
- No live SignalWire, ElevenLabs, HuggingFace, Upstash or Oracle. No deployment, no real calls.
- Sandbox is Python 3.10 (repo targets 3.13). `test_voice_clip_fallback.py` has a Python 3.10 syntax
  error that also exists on `main`.
