# Staging signing-key configuration — requirements for Oracle

**This document contains no credentials and must never contain any.** It describes the
*shape* of the configuration so Oracle can provision it locally on the staging host.
Do not transmit the key value through Slack, Botlog, git, or any chat channel.

Owner of the secret: **OracleStebs** (staging host operator). Consumer: the ApexVoice
staging container. I (Bosun) do not need the value and am not requesting it.

---

## Why this is blocking

Without a signing key, `verify_signalwire_webhook` fails closed: every request returns
403. That is the correct production behaviour, but it means Stage 1 of the acceptance
procedure would "pass" every hostname-validation case by rejecting everything — proving
nothing about the validation logic itself.

So: **Stage 1 is vacuous until a signing key is configured.** That is why this document
exists.

---

## Required configuration (names only, no values)

| Name | Where | Required | Notes |
| --- | --- | --- | --- |
| `SIGNALWIRE_SIGNING_KEY` | container env | yes | The SignalWire project signing key. Non-empty. Read by `settings.get_webhook_signing_key()`. |
| `SIGNALWIRE_API_TOKEN` | container env | fallback | Only used if `SIGNALWIRE_SIGNING_KEY` is empty. Either one satisfies the check; prefer the dedicated signing key. |
| `ENFORCE_WEBHOOK_SIGNATURE` | container env | yes | Must be truthy for the gate to be meaningful. |

Provisioning rule: the value must be written **on the staging host only**, in the
container's environment (compose env file, systemd `Environment=`, or the platform's
secret store). It must never be committed, echoed into a log, or pasted into a chat.

---

## Verification without revealing the key

Run on the staging host. Prints only a boolean and a fingerprint length — never the key.

```sh
# 1. The variable is present and non-empty (length only, not the value)
python3 - <<'EOF'
import os
k = os.environ.get("SIGNALWIRE_SIGNING_KEY", "")
print("signing key configured:", bool(k.strip()))
print("length:", len(k))
EOF

# 2. The application sees it (boolean only)
python3 -c "from config import settings; print('app sees key:', bool(settings.get_webhook_signing_key().strip()))"

# 3. A correctly signed request is ACCEPTED (proves the key is the right one)
#    Signs with the same key locally; prints the status code only.
python3 - <<'EOF'
import os, urllib.parse, urllib.request
from telephony import compute_signalwire_laml_signature
key = os.environ["SIGNALWIRE_SIGNING_KEY"]
url = "https://apex-staging.harbourandmain.com/webhooks/signalwire/voice"
fields = {"CallSid": "CA-selftest", "From": "+15550000000"}
sig = compute_signalwire_laml_signature(key, url, fields)
req = urllib.request.Request(url + "?" + urllib.parse.urlencode(fields),
                             data=urllib.parse.urlencode(fields).encode(), method="POST",
                             headers={"Content-Type": "application/x-www-form-urlencoded",
                                      "X-SignalWire-Signature": sig})
try:
    print("signed request status:", urllib.request.urlopen(req, timeout=15).status)
except Exception as exc:
    print("signed request status:", getattr(exc, "code", exc))
EOF
```

**Expected:** `configured: True`, `app sees key: True`, and a signed request that is
**not** 403. A 403 on the signed request means the key is wrong or the host is not
allowlisted — both are configuration faults, not validation successes.

---

## Stage 1 gate (from the acceptance procedure)

Once provisioned, every one of these must return **403** on the public staging hostname:

- attacker `X-Forwarded-Host` + forged signature
- attacker host sent as a **direct `Host` header** (no forwarded header)
- malformed signature, empty signature, valid signature over a tampered body
- suffix attack `apex-staging.harbourandmain.com.attacker.example`
- comma list `attacker.example,apex-staging.harbourandmain.com`

and a **correctly signed** request to each of `/voice`, `/gather`, `/status` must return
**200**. Both halves matter: all-403 proves only that the key is missing.

---

## Offline substitute

`tests/test_webhook_signature_matrix.py` and `tests/test_trusted_proxy.py` cover the same
matrix with **synthetic keys** generated in-process. They do not need this configuration
and must keep passing regardless of what staging has provisioned. That is the offline
acceptance path; the staging run is the live confirmation, not a replacement.
