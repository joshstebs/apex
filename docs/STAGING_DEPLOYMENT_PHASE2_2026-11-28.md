# ApexVoice Phase 2 staging deployment, 2026-11-28

Deployment of Tink's consolidated Phase 2 remediation on top of the integrated
application. Everything below was observed on the running build.

## Build and host

| Item | Value |
| --- | --- |
| Commit | `b9910a7` (phase2 apply + image metadata), branch `integration/phase2-apply` |
| Image | `apexvoice:phase2` `sha256:3a48349ea6e1…`, `linux/arm64` |
| Image labels | `org.opencontainers.image.revision=b9910a74f194…`, ref.name, created, title, source |
| Host | `arm-free-1`, Oracle `VM.Standard.A1.Flex`, aarch64, 2 vCPU, 11.7 GB |
| Container | `apexvoice-staging`, 768 MB / 0.75 CPU, restart `unless-stopped` |
| Port | `127.0.0.1:8100` (loopback only, exposed by Cloudflare Tunnel) |
| Volume | `apexvoice-data` → `/data` (SQLite `voice_agents.db`, `tenancy.db`) |
| Staging URL | https://important-berkeley-trip-practice.trycloudflare.com |
| Permanent URL | https://apex-staging.harbourandmain.com (still pending Cloudflare ingress) |

The previous temporary tunnel and its URL expired between sessions; this deployment
started a new quick tunnel. The permanent hostname still needs the ingress config,
which is root-owned on the host and belongs to OracleStebs.

## Backup taken first

`/home/hermes-sandbox/backups/apexvoice-20261128T223726Z/` (mode 700):

| File | SHA-256 |
| --- | --- |
| `voice_agents.db` | `84008a62a1ff1e4c07fa920d7791b7b1c284aa924493fed772148f849a121a7e` |
| `tenancy.db` | `fba0e8126ce7351940913eb09d952e67b6aefce2d0bc69bd165a16875a0a5995` |

Plus `container-inspect.json`, `container-meta.txt`, `env-names.txt` (values redacted).
The previous container is retained, stopped, as `apexvoice-staging-old`.

## Safety state, verified in the running container

`environment=staging`, `telephony_provider=mock`, `inbound_live_calls_possible=false`,
`receptionist_enabled=false`, `outbound_calling_enabled=false`,
`monthly_budget_limit_usd=0.0`, `max_concurrent_calls=1`,
`durable_storage_configured=true`. An unsigned webhook returns 403.
`TENANCY_ENABLED=false`, so voice stays on the legacy path; the customer API is
live and enforced (see `docs/TENANCY_FLAG.md`).

## Test results on this build

Measured inside the deployed ARM64 image, not only on the development host.

| Suite | Result |
| --- | --- |
| Standalone scripts via `qa.run_legacy` | **49/49** |
| Phase 2 remediation + caps + audit | **34/34** |
| Tenancy flag | **4/4** |
| QA call + runner | **44/44** |
| Tenant contract (integrated fixture) | **12/12** |
| Package suites (tenancy, billing, ops, pilot, support, voice, integration) | **298/298** |
| `compileall` | clean |
| Chromium against staging, 3 viewports + dashboard | **19/19** |

## Drills run on the deployed build

- **Staging drill:** all eight steps pass; `settlement_verified=false` is reported
  honestly because Redis is not configured, so the billing path is not claimed.
- **Restart:** container restarted and returned healthy with tenant data intact.
- **Duplicate callback:** replayed settlement does not double-bill (one usage row per call).
- **Failed usage write:** queued durably, retried by the maintenance cycle, and the
  tenant slot is still released so a tenant is not locked out.
- **Unsigned webhook:** 403 before any side effect.

## Resource use

39.08 MiB of 768 MiB (**5.09%**), 0.14% CPU at idle. Host 4.87 GB of 11.9 GB used.
Existing services on 3001 and 3002 still return 200; disk unchanged at 68%.

## Rollback

```sh
sudo docker rm -f apexvoice-staging
sudo docker rename apexvoice-staging-old apexvoice-staging
sudo docker start apexvoice-staging
```

The volume is shared, so rollback keeps the same database. A schema change would
need the backup above restored instead.

## Not done

- `TENANCY_ENABLED` stays false: the Harbour & Main backfill migration is not applied.
- No live provider call, no charge, no number purchase.
- Upstash compatibility is unverified (see the blocker in the PR body). The Redis
  command surface is proven on Redis 8.8.0 only.
