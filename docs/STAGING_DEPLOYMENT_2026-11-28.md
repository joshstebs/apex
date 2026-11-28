# ApexVoice integrated staging deployment, 2026-11-28

First deployment of the integrated application (backend + tenancy + commercial
layer) to real infrastructure. Everything below was observed, not projected.

## Build and host

| Item | Value |
| --- | --- |
| Commit | `41d7a94` (Serve commercial pages and add a real multi-tenant business dashboard) |
| Image | `apexvoice:staging-next` `sha256:5dd24769d9aa…` |
| Host | `arm-free-1`, Oracle `VM.Standard.A1.Flex`, aarch64, 2 vCPU, 11.7 GB RAM |
| SSH | `hermes-sandbox@132.145.108.74` with the `termux-oracle` ed25519 key |
| Container | `apexvoice-staging`, 768 MB / 0.75 CPU, restart `unless-stopped` |
| Port | `127.0.0.1:8100` (loopback only; exposed through Cloudflare Tunnel) |
| Volume | `apexvoice-data` → `/data` (SQLite `voice_agents.db`, `tenancy.db`) |
| Staging URL | https://underwear-association-containing-adjusted.trycloudflare.com |
| Permanent URL | https://apex-staging.harbourandmain.com (pending Cloudflare ingress) |

## Resource use

| Measure | Value |
| --- | --- |
| Container RSS | 38.65 MiB of 768 MiB (5.03%) |
| Container CPU | 0.13% at idle |
| Host RAM | 4.66 GB used of 11.9 GB; 7.26 GB available |
| Disk | 30 GB of 45 GB used (68%) |

Existing services were not disturbed: ports 3001 and 3002 still answer 200 and the
other pre-existing endpoints respond as before. The deployment was a blue/green
swap, with the previous container stopped and retained as rollback.

## Safety state, verified in the running container

`environment=staging`, `telephony_provider=mock`, `inbound_live_calls_possible=false`,
`receptionist_enabled=false`, `outbound_calling_enabled=false`,
`monthly_budget_limit_usd=0.0`, `durable_storage_configured=true`. An unsigned
webhook returns 403. Staging cannot place or bill a call.

## Test results on this build

| Suite | Result |
| --- | --- |
| Standalone scripts, in the ARM64 image | **44/44** |
| Call + runner pytest, in the image | **44/44** |
| Tenant contract (integrated fixture), in the image | **12/12** |
| Tenancy, billing, commercial package suites | 6/6 pass |
| `compileall` | clean |
| `qa/benchmark.py --check` | pass |
| Chromium against staging, 3 viewports | **14/14** |
| Chromium business dashboard, live sign-in | **5/5** |

## Drills

- **Restart:** container restarted mid-life; health returned 200 and all 10 tenants survived.
- **Redis unavailable:** `/api/operations` returns 503; no crash, no fallback to another tenant's data.
- **Unsigned webhook:** 403 before any side effect.
- **Tenant deletion:** a disposable tenant was deleted through the lifecycle path; its owner could no longer authenticate and the audit trail retained `tenant.created` then `tenant.deleted`.

## Backup taken before deployment

`/home/hermes-sandbox/backups/apexvoice-20261128T202827Z/` with mode `700`: the SQLite
database, `container-inspect.json`, `container-meta.txt` (image id, memory, CPU),
`env-names.txt` (names only, values redacted) and `db-sha256.txt`
(`84008a62a1ff1e4c07fa920d7791b7b1c284aa924493fed772148f849a121a7e`).

## Rollback

```sh
ENVF=/home/hermes-sandbox/repos/apexvoice-staging.env
sudo docker rm -f apexvoice-staging
sudo docker rename apexvoice-staging-old apexvoice-staging
sudo docker start apexvoice-staging
```

The previous image id is recorded in `/home/hermes-sandbox/repos/apexvoice-rollback.txt`.
Because the data volume is shared, rollback keeps the same database; a schema change
would need the backup above restored instead.

## Not done here

`TENANCY_ENABLED` remains **false**: the Harbour & Main backfill migration (patch
spec step 1) has not been run, so enabling it without migrated tenants would refuse
every call. Tenancy is exercised in staging through the API and the automated
suites, not through the voice webhook.

Provider credentials do not exist on this host, so no live call, synthesis or
completion was made. `docs/FIRST_LIVE_CALL.md` is the procedure once they are supplied.
