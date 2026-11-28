# Remote staging verification — 2026-11-28

Independent verification of the ApexVoice staging deployment on `arm-free-1`.
Every value below was read from the running remote system or its public URL in
this pass. Where a prior record disagreed, the live measurement is stated and the
discrepancy is named rather than smoothed over.

Verified by: Command Code (Termux), key `termux-oracle`, user `hermes-sandbox`.
Nothing was deployed, restarted, stopped or configured by this pass. Read-only.

## Correction to my earlier report

My previous baseline said "no host has been provisioned" and "Oracle SSH refuses
the available keys". **Both were wrong.**

- I tested only `opc@132.145.108.74`, which is not an authorized account. I
  generalised a single failed login into "no access".
- `hermes-sandbox@132.145.108.74` authenticates and has passwordless sudo. I had
  previously claimed successful `hermes-sandbox` access, then contradicted it; the
  second report was the wrong one. The key was authorised deliberately by
  OracleStebs per `botlog@77c405f:infra/apexvoice-staging.md`, which is titled
  "restore Command Code SSH".
- The staging container and tunnel are live. Concluding otherwise from my own
  stopped local instance was a category error: local mock instance and remote
  deployment are different things.

## 1. Access, verified now

```
$ ssh -i ~/.ssh/id_ed25519 hermes-sandbox@132.145.108.74 'id -un; hostname'
hermes-sandbox
arm-free-1
$ sudo -n true → SUDO OK
```

`ubuntu` and `opc` both still refuse the key. That is correct: OracleStebs
authorised `ubuntu` and `hermes-sandbox`; `opc` was never in scope.

## 2. What is deployed

| Item | Value |
| --- | --- |
| Container | `apexvoice-staging`, **Up, healthy**, ExitCode 0, **0 restarts**, not OOM-killed |
| Image | `apexvoice:staging-next` `sha256:5dd24769d9aa…` |
| **Deployed commit** | **`41d7a94`** — "Serve commercial pages and add a real multi-tenant business dashboard" |
| Host | `arm-free-1`, aarch64, 2 vCPU, 11.7 GB RAM, 45 GB disk (30 GB used, 68%) |
| Port | `127.0.0.1:8100` loopback only |
| Tunnel | `apexvoice-staging-tunnel.service` — **active, enabled** |
| Temporary URL | https://underwear-association-containing-adjusted.trycloudflare.com — **HTTP 200** |
| Permanent URL | `apex-staging.harbourandmain.com` — **404 / no DNS record** |

### How the deployed commit was established

The image carries **no commit label** (`Config.Labels` is `null`) and no `COMMIT`
file, so commit identity was proven by hashing the deployed source and comparing
against git objects:

| File | sha256 (deployed) | Matches |
| --- | --- | --- |
| `app.py` | `2632216870b9…` | `41d7a94` only |
| `config.py` | `fb4e1120d88b…` | `41d7a94`, `50a4ee6` |
| `database.py` | `405f3ca9d779…` | `41d7a94`, `50a4ee6` |
| `tenancy_bridge.py` | `d57b0769a617…` | `41d7a94`, `50a4ee6` |
| `telephony.py` | `1b53ebf092b3…` | `41d7a94`, `50a4ee6` |
| `voice_engine.py` | `73c6d1ab4bc5…` | `41d7a94`, `50a4ee6` |

`app.py` is the discriminator: `41d7a94` adds `/business`, `/platform` and the
`/static` mount. All three are live on the public URL (**200**), which no earlier
commit can serve. Conclusion: the running build is `41d7a94`.

### Two deploys happened, and that explains the stale records

| Record | Says | Truth |
| --- | --- | --- |
| `botlog@77c405f:infra/apexvoice-staging.md` §4 | built from `a6762a2` | Was true for OracleStebs' first deploy; superseded |
| `~/repos/apex-staging-evidence/build.txt` | `commit=50a4ee6` | Was true at 20:36; superseded at 20:49 |
| `~/repos/apex-staging-evidence/health.json` | `50a4ee6` status | Same |
| Live container, measured now | — | **`41d7a94`** |

Timeline: `apexvoice-staging-old` exited 9 min before this pass holding image
`e1723d6a…` (= `50a4ee6`); `apexvoice-staging` started 7 min before on
`5dd24769…` (= `41d7a94`). The evidence files were not rewritten after the second
deploy.

## 3. Zero-spend state, read from the running container

```
APEX_ENVIRONMENT=staging        APEX_TELEPHONY_PROVIDER=mock
RECEPTIONIST_ENABLED=false      OUTBOUND_CALLING_ENABLED=false
MONTHLY_BUDGET_LIMIT_USD=0.00   TENANCY_ENABLED=false
```

Health payload over the public URL: `staging: true`, `telephony_provider: mock`,
`inbound_live_calls_possible: false`, `monthly_budget_limit_usd: 0.0`,
`outbound_calling_enabled: false`, `receptionist_enabled: false`,
`durable_storage_configured: **true**` (local_sqlite), `redis_configured: false`.

Staging cannot place or bill a call. No paid resource exists to bill.

## 4. Persistent storage

Named volume `apexvoice-data` → `/data`, host path
`/var/lib/docker/volumes/apexvoice-data/_data`, **160 KB**, owned `10001:10001`:

| File | Size | Modified |
| --- | --- | --- |
| `tenancy.db` | 102400 | 20:49 (current deploy) |
| `voice_agents.db` | 53248 | 18:40 (first deploy) |

`voice_agents.db` predates the current container, which is direct proof the volume
survives redeployment. SQLite state is on the volume, not in the image.

## 5. Resource limits and measured use

Limits from `docker inspect`: `Memory=805306368` (768 MB), `NanoCpus=750000000`
(0.75 CPU), `RestartPolicy=unless-stopped`, `User=apex` (non-root),
`ReadonlyRootfs=false`.

Measured live: **38.7 MiB / 768 MiB (5.04%)**, **CPU 0.12%**, 0 restarts,
`OOMKilled=false`. Host: 2 vCPU, 11.7 GB RAM (~7 GB available), load avg 0.31.
Disk: 30/45 GB used. Docker footprint 281.7 MB images (171 MB reclaimable), one
volume at 155 KB.

## 6. Access control on the public URL

| Request | Result | Expected |
| --- | --- | --- |
| `GET /api/health` | 200 | 200 |
| `GET /api/assistants` no token | **401** | 401 |
| `GET /api/assistants` wrong token | **401** | 401 |
| `POST /webhooks/signalwire/voice` unsigned | **403** | 403 |
| `GET /api/platform/tenants` no token | **401** | 401 |
| `GET /api/tenants/ten_x` no token | **401** | 401 |

The commercial pages (`/`, `/business`, `/platform`, `/static/...`) are served 200
unauthenticated by design — they are static shells that then call the API. They
contain no secrets: a scan for `APEX_ADMIN_TOKEN`, `SIGNALWIRE*`, `ELEVENLABS*`,
`gho_` and `sk-` patterns in `/platform` returned nothing, and the only
"token" matches are UI copy explaining that a platform token is not a customer
token.

## 7. Rollback capability — works, but the record is stale

Real chain, all three verified present on the host:

| Stage | Image | Commit (`app.py` hash) | State |
| --- | --- | --- | --- |
| Running | `5dd24769…` (`staging-next`) | `2632216870b9` = `41d7a94` | Up, healthy |
| Previous | `e1723d6a…` (dangling, untagged) | `04599f518571` = `50a4ee6` | Container `apexvoice-staging-old`, **exited 0** |
| Original | `11c21ed1…` (`apexvoice:staging`) | `8f7f25cafa54` = `a6762a2` | Tag present |

**Defect:** `~/repos/apexvoice-rollback.txt` records
`OLD_IMAGE=sha256:11c21ed1…`, which is the *original* image, not the image the
current build replaced (`e1723d6a…`). Following that file literally would roll back
two generations, from `41d7a94` past `50a4ee6` to `a6762a2`, silently skipping the
intermediate build. The retained `apexvoice-staging-old` container is the correct
rollback, and it is intact, so rollback is *possible*; the *record* is wrong.

`QA`: prior evidence describes a blue/green swap with the previous container
retained as rollback. That is accurate for artefacts, not for `rollback.txt`.

## 8. Findings carried forward

1. **`TENANCY_ENABLED=false` does not disable the tenant API.** Confirmed again on
   the remote build: with the flag off, `/api/auth/login`, `/api/tenants/{id}` and
   `/api/platform/tenants` all route and answer **401** `{"error":{"code":"unauthenticated"}}`.
   The flag gates voice-path resolution only (`app.py:604`, `755`); the router
   mounts unconditionally at `app.py:1359`. Fails closed, but contradicts the
   documented rollback used by Gate 10. Forwarded to Tink.
2. **Platform concurrency ceiling is non-atomic.** `admit_tenant_call` does a
   `count_active_calls()` read then a separate `SET … NX`, so two simultaneous
   admissions can both observe `active < MAX_CONCURRENT_CALLS`. Forwarded to Tink.
3. **Image carries no commit identity.** `Config.Labels` is null and there is no
   `COMMIT` file, so build provenance required source hashing. Recommend an
   `org.opencontainers.image.revision` label at build time.
4. **Stale rollback record** (§7).
5. **Stale deployment evidence** — `build.txt`/`health.json` describe `50a4ee6`
   while `41d7a94` runs.
6. **Permanent hostname not live** — `apex-staging.harbourandmain.com` has no DNS
   record (404). The temporary quick-tunnel hostname changes on tunnel restart, so
   the staging URL is not stable. Needs the Cloudflare ingress rule OracleStebs
   documented as dashboard-manual.
7. **Disk headroom** — 68% used. Not urgent, 15 GB free, but images already hold
   171 MB reclaimable.

## 9. Browser testing

Playwright **cannot run on this host**: the bundled driver aborts with
`Error: Unsupported platform: android`. This is not a configuration problem —
Playwright does not support Android, and pointing `PLAYWRIGHT_NODEJS_PATH` at the
Termux Node binary changes the failure to `Connection closed while reading from
the driver`. No Chromium exists on `arm-free-1` either.

Browser evidence therefore comes from an agent with working Chromium.
`evidence/staging-browser/business-dashboard-{mobile,tablet,desktop}.png` are real
390×844 / 834×1112 / 1440×900 renders of the live staging business dashboard
(`Dash 898975`, `starter · active`, `0 of 120 minutes used`, "Billing is not
active … no invoice or charge is produced"). I viewed the mobile capture directly:
it is styled, populated from the live API, and states honestly that no charge is
created. I did not produce those screenshots and do not claim them as my own.

## 10. Not verified in this pass

- No live SignalWire / ElevenLabs / Hugging Face call — no credentials exist on
  the host (`botlog@77c405f` §3 confirms none are recoverable) and it is out of scope.
- No billing: `billingEnabled: false`, no invoice, no charge.
- No restart, config change, deploy or rollback was *executed*; rollback
  readiness was established by inspection only.
- Multi-tenant concurrency under load is Tink's Phase 2 scope and remains unproven.
