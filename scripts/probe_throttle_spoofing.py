"""Can an external client choose its own address, and thus evade the throttle?

The interesting question is not whether the app honours X-Forwarded-For (it does,
by design, from a trusted peer). It is whether an untrusted client can supply one
that reaches the app. That depends entirely on the tunnel, so this must be tested
through the public hostname, not from the host.

No credentials, no paid calls: this only sends failed logins and reads status codes.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("APEX_BASE_URL", "").rstrip("/")
EMAIL = "throttle-probe@invalid.example"

# Far above the per-address limit (30) so a shared or bypassed limit is visible.
ATTEMPTS = int(os.environ.get("APEX_PROBE_ATTEMPTS", "40"))


def post_login(headers=None):
    body = json.dumps({"email": EMAIL, "password": "definitely-wrong"}).encode()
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


def run():
    assert BASE, "APEX_BASE_URL is required"
    statuses = []
    for _ in range(ATTEMPTS):
        statuses.append(post_login())

    counts = {code: statuses.count(code) for code in sorted(set(statuses))}
    print("no spoofed header:", counts)

    # Now the same email with a different claimed address every time. If the tunnel
    # strips or overwrites X-Forwarded-For, the throttle still engages. If it passes
    # the client's value through, the per-address limit is bypassed entirely.
    spoofed = []
    for index in range(ATTEMPTS):
        spoofed.append(post_login({"X-Forwarded-For": f"198.51.100.{index}"}))
    spoof_counts = {code: spoofed.count(code) for code in sorted(set(spoofed))}
    print("with spoofed header:", spoof_counts)

    throttled_plain = counts.get(429, 0)
    throttled_spoof = spoof_counts.get(429, 0)

    verdict = {
        "attempts": ATTEMPTS,
        "plain": counts,
        "spoofed": spoof_counts,
        "throttle_engaged_plain": throttled_plain > 0,
        "throttle_engaged_with_spoof": throttled_spoof > 0,
        "header_spoof_bypasses_address_limit": throttled_plain > 0 and throttled_spoof == 0,
    }
    print(json.dumps(verdict, indent=2))

    # The email counter is per email, not per address, so it must resist both ways
    # unless the tunnel masks it too. Report rather than assert a security property
    # the environment cannot guarantee.
    if verdict["header_spoof_bypasses_address_limit"]:
        print("FINDING: a client-supplied X-Forwarded-For reaches the app, so the "
              "per-address login limit can be evaded. The per-email limit still applies.")
    elif not verdict["throttle_engaged_plain"]:
        print("FINDING: no throttling observed through the tunnel; investigate before "
              "relying on it.")
    else:
        print("PASS: the proxy path does not let a client choose its own address.")


if __name__ == "__main__":
    run()
