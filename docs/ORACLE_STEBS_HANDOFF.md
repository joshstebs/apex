# OracleStebs handoff: permanent staging hostname

## What is already true

- The app is deployed and healthy: container `apexvoice-staging`, published on
  `127.0.0.1:8100`, build `767376a`, 768 MB / 0.75 CPU, data volume `apexvoice-data`.
- `apex-staging.harbourandmain.com` **resolves** to Cloudflare (`172.64.80.1`) and
  Cloudflare serves it (`server: cloudflare`, `cf-ray`). It returns **404**, which is the
  Cloudflare edge answering with no origin and no ingress rule for that hostname.
  `harbourandmain.com` on the same zone returns 200, so the zone itself is fine.
- The working temporary URL is a quick tunnel on the same host, which proves the
  container and its health endpoint are reachable from outside.

## What only you can do

The running tunnel is `cloudflared tunnel run` started by `ubuntu`, with no config file
on disk (`/etc/cloudflared` does not exist) and no readable credentials. Its ingress
mapping therefore lives in the Cloudflare dashboard for the named tunnel, not in a file
I can inspect or edit.

Please add one ingress rule mapping the hostname to the container:

```yaml
# in the named tunnel's configuration
ingress:
  - hostname: apex-staging.harbourandmain.com
    service: http://127.0.0.1:8100
  - service: http_status:404
```

Then set `PUBLIC_URL=https://apex-staging.harbourandmain.com` in
`/home/hermes-sandbox/repos/apexvoice-staging.env` and restart the container so cXML
action URLs and signature verification use the permanent host.

## Do not do any of these

- Do **not** change the container publish off `127.0.0.1`. The proxy peer allowlist
  (`--forwarded-allow-ips 172.17.0.1`) and the login throttle both depend on the tunnel
  being the only path in. Publishing on `0.0.0.0` would let any client reach the
  container directly and set its own `X-Forwarded-For`.
- Do **not** add Cloudflare Access in front of the webhook paths. SignalWire must be able
  to POST `/webhooks/signalwire/voice` and `/status` unauthenticated; those requests are
  protected by signature verification instead. If Access is wanted for the dashboards,
  scope it to `/`, `/business` and `/platform` and leave `/webhooks/*` and `/api/health`
  open.
- Do **not** change `RECEPTIONIST_ENABLED`, `TENANCY_ENABLED`, the budget or the
  concurrency ceilings without Josh's approval.

## After the rule is live, verification

```sh
curl -fsS https://apex-staging.harbourandmain.com/api/health
# expect: status ok, staging true, telephony_provider mock,
#         inbound_live_calls_possible false, receptionist_enabled false,
#         monthly_budget_limit_usd 0.0, max_concurrent_calls 1

curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://apex-staging.harbourandmain.com/webhooks/signalwire/voice -d 'CallSid=x'
# expect: 403 (unsigned webhook refused)
```

If `webhook signature verification` ever needs to run with a real signing key, the
`X-Forwarded-Host`/`X-Forwarded-Proto` headers must still arrive from the tunnel peer,
which the allowlist already restricts.

## Rollback record refresh

After the hostname change, append the new `PUBLIC_URL` and capture a fresh backup:

```sh
BK=/home/hermes-sandbox/backups/apexvoice-$(date -u +%Y%m%dT%H%M%SZ)
sudo mkdir -p "$BK"
sudo docker run --rm -v apexvoice-data:/data -v "$BK":/backup alpine \
  sh -c 'cp -a /data/. /backup/ && sha256sum /backup/*.db'
sudo chown -R hermes-sandbox:hermes-sandbox "$BK"
./scripts/restore_staging.sh --verify "$BK"
```

`scripts/restore_staging.sh` supports `--verify`, `--data <dir>` and `--image-only`, and
takes a safety copy of the live volume before any data restore.
