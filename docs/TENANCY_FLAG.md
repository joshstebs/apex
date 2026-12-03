# What `TENANCY_ENABLED` does and does not disable

Verified directly against the code at this branch, not inferred.

## It gates voice routing only

| Behaviour | `TENANCY_ENABLED=false` | `TENANCY_ENABLED=true` |
| --- | --- | --- |
| Inbound call tenant resolution | **off** — legacy single-business path | on — dialed number resolves a tenant |
| Greeting / voice / prompt source | global template + `RECEPTIONIST_BUSINESS_NAME` | the resolved tenant's own config |
| Per-tenant slots, plan minutes, spending caps | not consulted for voice | enforced at admission |
| Tenant-scoped clip and call-state keys | not used for voice | used for voice |
| Customer API (`/api/auth/*`, `/api/tenants/*`, `/api/platform/*`) | **mounted and enforced** | mounted and enforced |
| Tenant data in the store | readable and writable via the API | same |

The two webhook handlers are the only places that consult the flag:

```
app.py: if tenancy_service is not None and tenancy_service.enabled:   (inbound)
app.py: if tenancy_service is not None and tenancy_service.enabled:   (gather turn)
```

## What that means in practice

- **The customer API is never disabled by this flag.** It is mounted whenever the
  tenancy package is importable, and every route authenticates a real session. A
  request without one gets 401; a forged tenant path gets 403. Turning the flag off
  does not expose tenant data and does not open the API anonymously.
- **Turning the flag off does not stop a migrated deployment from serving calls.**
  It reverts calls to the legacy path, which answers every call with the global
  greeting regardless of which DID was dialed. On a multi-tenant deployment that is
  wrong behaviour, not a safe default: two businesses would share one greeting.
- **Turning the flag on without migrated tenants refuses every call.** Resolution
  finds no active phone mapping, so every inbound call is answered "This number is
  not in service" and no record is created. That is why staging keeps it false: the
  Harbour & Main backfill (integration spec step 1) has not been run.

## Consequence for staging

`TENANCY_ENABLED=false` in staging is therefore **not** a blanket "tenancy off"
switch. It means: tenant data and the customer API are live and testable, while
voice continues on the legacy single-business path. That is the intended state
until the backfill migration is reviewed and applied.

The safety properties that actually protect staging are separate and are all
verified in the running container: mock telephony, `$0` budget,
`RECEPTIONIST_ENABLED=false`, outbound disabled, and an unsigned webhook rejected
with 403.
