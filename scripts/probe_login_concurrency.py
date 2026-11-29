"""Attack the deployed login throttle the way Codex described.

Sends many simultaneous sign-ins for one account through the public hostname and
measures how many actually reached password verification. With the old design every
one of them did; with the fix, only the attempts within the limit do.

Reads only status codes. Sends deliberately wrong passwords, so no account is
touched beyond its failure counter for the window.
"""
import json
import os
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = os.environ["APEX_BASE_URL"].rstrip("/")
EMAIL = os.environ.get("APEX_PROBE_EMAIL", "throttle-attack@invalid.example")
PARALLEL = int(os.environ.get("APEX_PROBE_PARALLEL", "40"))


def login():
    body = json.dumps({"email": EMAIL, "password": "wrong-password"}).encode()
    request = urllib.request.Request(
        BASE + "/api/auth/login", data=body, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception:
        return 0


def run():
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        codes = list(pool.map(lambda _: login(), range(PARALLEL)))

    counts = {code: codes.count(code) for code in sorted(set(codes))}
    verified = counts.get(401, 0)
    limited = counts.get(429, 0)
    print("status counts:", counts)
    print(json.dumps({
        "parallel_requests": PARALLEL,
        "password_verifications": verified,
        "refused_before_hashing": limited,
    }, indent=2))

    # The per-email limit is the binding one here. Allow a small margin for requests
    # that arrive after the window rolls, but the old 40-of-40 behaviour must not recur.
    if verified > 12:
        print(f"FAIL: {verified} password verifications ran concurrently; the limit is 8")
        return 1
    if limited == 0:
        print("FAIL: no attempt was refused, so no throttle is in force")
        return 1
    print(f"PASS: {verified} verifications ran, {limited} refused without hashing")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
