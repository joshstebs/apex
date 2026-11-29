"""Is the per-address login limit real, and can a client evade it?

Varies the email every attempt so the per-email (8) limit never triggers, leaving
only the per-address limit (30) to observe. Then repeats with a different claimed
X-Forwarded-For each time: if the proxy path ever trusts a client-supplied value,
the count resets and no 429 appears.
"""
import json
import os
import urllib.error
import urllib.request

BASE = os.environ["APEX_BASE_URL"].rstrip("/")
ATTEMPTS = int(os.environ.get("APEX_ADDR_ATTEMPTS", "38"))


def login(email, headers=None):
    body = json.dumps({"email": email, "password": "wrong-password"}).encode()
    request = urllib.request.Request(
        BASE + "/api/auth/login", data=body, method="POST",
        headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception:
        return 0


def counts(codes):
    return {code: codes.count(code) for code in sorted(set(codes))}


plain = [login(f"addr-probe-{index}@invalid.example") for index in range(ATTEMPTS)]
print("distinct emails, one real address:", counts(plain))

spoofed = [login(f"spoof-probe-{index}@invalid.example",
                 {"X-Forwarded-For": f"198.51.100.{index}"})
           for index in range(ATTEMPTS)]
print("distinct emails, spoofed address :", counts(spoofed))

print(json.dumps({
    "per_address_limit_engages": 429 in plain,
    "spoof_resets_the_limit": 429 not in spoofed,
}, indent=2))
