# ApexVoice final pre-pilot engineering state

Build `767376a`, deployed on `arm-free-1` as image `apexvoice:phase2-fix`.
Everything below was observed on that build.

## Test totals

| Suite | Result |
| --- | --- |
| Standalone scripts (`qa.run_legacy`) | **55/55** |
| Phase 2 remediation, settlement, spending caps | **34/34** |
| Patch reconciliation (source and symbol level) | **21/21** |
| Multi-slot concurrency, reservations, races | **7/7** |
| Upstash REST contract (local server) | **2/2** |
| Tenant backfill, two businesses, rollback | **8/8** |
| Tenancy flag scope and leak tests | **6/6** |
| Dashboard auth, logout, stale session, errors | **10/10** |
| QA call and runner | **44/44** |
| Tenant contract (integrated fixture) | **12/12** |
| Package suites | **298/298** |
| Chromium against staging | **19/19** |
| Sustained simulated calls | 120 calls x 2 turns, no leak |

Total: **497 automated checks** plus the soak.

## Reconciliation against Tink's patch

Three hunks were lost in my manual reconstruction and have been recovered: the dashboard
live-call read, the pause endpoint's multi-slot loop, and `count_active_calls`. All three
sat on multi-slot paths that staging never runs, which is why behavioural tests passed.
`test_phase2_patch_reconciliation.py` now pins every patch behaviour at source and symbol
level so a silent loss fails a test.

## Defects found and fixed beyond the patch

- **Usage ordering race.** A retried queue entry could overwrite a *newer* carrier
  figure, because ordering was not tracked. Usage writes now carry a timestamp, the queue
  carries it through, and the queue write is one atomic Lua script.
- **Ceilings checked after the slot.** Plan and cap limits were only evaluated when slot
  acquisition failed, so an over-cap call was admitted whenever the tenant was idle.
- **SQLite column allowlist.** `update_call` interpolated dict keys into SQL unvalidated.
- **Proxy peer.** The earlier value was loopback, which the tunnel never uses; it is now
  the Docker bridge gateway, verified below.

## Proxy boundary, verified through the public hostname

| Probe | Result |
| --- | --- |
| 8 failed logins, one email | 429 from attempt 9 |
| Distinct emails, one address | per-address limit engages at 30 cumulative |
| Distinct emails, spoofed `X-Forwarded-For` per attempt | 40/40 answered 429, no bypass |

A client therefore cannot choose its own address through the proxy path.

## Backfill and rollback

Two businesses verified with separate greetings, configuration, messages, usage ledgers
and logins; rollback purges only the migrated tenant. Migration rehearsed against an
isolated database copy, which is left byte-identical.

## Backup restoration

Both databases in `apexvoice-20261128T223726Z` hash-match their recorded SHA-256, pass
`PRAGMA integrity_check`, and restore into a disposable copy with identical row counts.
`scripts/restore_staging.sh` provides `--verify`, `--data` and `--image-only`, taking a
safety copy of the live volume before any data restore.

## Upstash

No Upstash credentials exist in this environment and none were purchased. What is proven:
the adapter's request shape, Bearer auth, result decoding and error handling match
Upstash's documented REST contract, exercised against a local server that implements it.
What remains unproven: whether Upstash implements every command we need. Required
configuration: `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` from a free-tier
database; then re-run `scripts/probe_throttle_spoofing.py` and the staging drill against
it, and require `settlement_verified: true`.

## Staging posture, unchanged

`environment=staging`, `telephony_provider=mock`, `inbound_live_calls_possible=false`,
`receptionist_enabled=false`, `outbound_calling_enabled=false`,
`monthly_budget_limit_usd=0.0`, `max_concurrent_calls=1`,
`durable_storage_configured=true`. Resource use 37.7 MiB of 768 MiB.
