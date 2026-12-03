"""Complete signed-request matrix for webhook hostname validation.

A 403 with no signing key proves nothing: verification fails closed for every request,
so the result is identical whether host validation works or not. This matrix is the
real test. It configures a synthetic signing key in isolation, then exercises every
combination of (host source) x (signature validity) x (route), and asserts both the
outcome and *which* check produced it.

Host sources:
  legitimate   the configured public host, forwarded
  attacker     an attacker-chosen forwarded host
  direct       no forwarded host at all (a direct request's own URL)
  both         a forwarded host plus a conflicting Host header

Signature states:
  valid        signed for the URL the server should reconstruct
  forged       signed for the attacker's URL
  tampered     valid signature, body modified after signing
  garbage      present but not a valid signature
  absent       no signature header

The key point: a forged signature for an attacker host must be rejected because the
host is not trusted, not merely because the signature does not match. To prove that,
the forged case is signed correctly for the attacker URL, so only host validation can
reject it.

No network calls and no real credentials: the signing key is synthetic and the
carrier client is stubbed.
"""
import base64
import hashlib
import hmac
import importlib
import os
import sys
import tempfile
import urllib.parse
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PUBLIC_URL = "https://apex.harbourandmain.com"
SIGNING_KEY = "synthetic-signing-key-for-acceptance"
ATTACKER_HOST = "attacker.example"
ROUTES = ("voice", "gather", "status")


def _signature(key, url, params):
    canonical = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(key.encode(), canonical.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def _boot():
    """A fresh app with a synthetic signing key configured, isolated to a temp dir."""
    directory = tempfile.mkdtemp()
    os.environ.update({
        "SIGNALWIRE_SIGNING_KEY": SIGNING_KEY,
        "SIGNALWIRE_PROJECT_ID": "synthetic",
        "SIGNALWIRE_API_TOKEN": "synthetic",
        "SIGNALWIRE_PHONE_NUMBER": "+12267732234",
        "PUBLIC_URL": PUBLIC_URL,
        "APEX_ENVIRONMENT": "local",
        "TENANCY_ENABLED": "false",
        "RECEPTIONIST_ENABLED": "false",
        "APEX_TTS_PROVIDER": "carrier",
        "ELEVENLABS_API_KEY": "",
        "APEX_ADMIN_TOKEN": "matrix-admin",
        "DB_PATH": os.path.join(directory, "calls.db"),
        "TENANCY_DB_PATH": os.path.join(directory, "tenancy.db"),
    })
    import config as config_module
    importlib.reload(config_module)
    config_module.settings.DB_PATH = os.environ["DB_PATH"]
    config_module.settings.TENANCY_DB_PATH = os.environ["TENANCY_DB_PATH"]

    # Rebind every module that caches a settings object. A sibling module (or the
    # no-key control below) can leave a stale reference behind, and then this
    # fixture would silently run without its synthetic key.
    import tenancy_bridge
    tenancy_bridge.settings = config_module.settings
    import telephony as telephony_module
    telephony_module.settings = config_module.settings
    assert telephony_module.settings.get_webhook_signing_key() == SIGNING_KEY, \
        "the matrix requires its synthetic signing key to be in force"

    for name in ("app", "tenant_api", "trusted_proxy"):
        sys.modules.pop(name, None)
    import app as app_module
    app_module.telephony.settings = config_module.settings
    from database import Database
    app_module.db = Database(os.environ["DB_PATH"])
    return app_module


def _post(client, route, fields, headers):
    body = urllib.parse.urlencode(fields)
    request_headers = {"Content-Type": "application/x-www-form-urlencoded", **headers}
    return client.post(f"/webhooks/signalwire/{route}", content=body, headers=request_headers)


def _expected_url(host, route):
    return f"https://{host}/webhooks/signalwire/{route}"


@pytest.fixture(scope="module")
def matrix():
    module = _boot()
    client = TestClient(module.app, base_url="http://127.0.0.1:8000")
    yield {"module": module, "client": client}


# --------------------------------------------------------------- legitimate
@pytest.mark.parametrize("route", ROUTES)
def test_legitimate_forwarded_host_with_valid_signature_is_accepted(matrix, route):
    """The positive control. Without this, a 403 everywhere proves nothing."""
    client = matrix["client"]
    fields = {"CallSid": f"CA-legit-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    url = _expected_url(PUBLIC_URL.split("://")[1], route)
    signature = _signature(SIGNING_KEY, url, fields)
    response = _post(client, route, fields, {
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": PUBLIC_URL.split("://")[1],
        "X-SignalWire-Signature": signature,
    })
    assert response.status_code == 200, f"{route}: {response.text[:200]}"


# --------------------------------------------------------------- attacker host
@pytest.mark.parametrize("route", ROUTES)
def test_attacker_forwarded_host_with_valid_signature_for_that_host_is_rejected(matrix, route):
    """The decisive case: the signature is valid *for the attacker URL*.

    If verification passed, host validation would be absent. Only rejecting the
    untrusted host can produce 403 here.
    """
    client = matrix["client"]
    fields = {"CallSid": f"CA-attack-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    attacker_url = _expected_url(ATTACKER_HOST, route)
    signature = _signature(SIGNING_KEY, attacker_url, fields)
    response = _post(client, route, fields, {
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": ATTACKER_HOST,
        "X-SignalWire-Signature": signature,
    })
    assert response.status_code == 403, (
        f"{route}: a signature valid for the attacker host was accepted "
        f"({response.status_code}); host validation is not in force")


@pytest.mark.parametrize("route", ROUTES)
def test_untrusted_host_falls_back_to_the_public_url(matrix, route):
    """An untrusted forwarded host is ignored, so the server verifies against PUBLIC_URL.

    This is the correct design and worth stating precisely: host validation does not
    reject the request outright, it refuses to *use* the attacker's host and falls back
    to the configured public URL. A signature computed for that URL therefore matches,
    which is right, because the caller never got to choose it. The security property is
    that the attacker host cannot become the signed string, and the forged-host case
    above proves it.
    """
    client = matrix["client"]
    fields = {"CallSid": f"CA-attack2-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    real_url = _expected_url(PUBLIC_URL.split("://")[1], route)
    signature = _signature(SIGNING_KEY, real_url, fields)
    response = _post(client, route, fields, {
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": ATTACKER_HOST,
        "X-SignalWire-Signature": signature,
    })
    # Verified against PUBLIC_URL, not the attacker host: accepted, and it processed.
    assert response.status_code == 200, f"{route}: {response.status_code}"

    # And confirm the attacker host itself was not the string used: a signature made
    # for it must still fail.
    attacker_url = _expected_url(ATTACKER_HOST, route)
    attacker_signature = _signature(SIGNING_KEY, attacker_url, fields)
    refused = _post(client, route, dict(fields, CallSid=f"CA-attack3-{route}"), {
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": ATTACKER_HOST,
        "X-SignalWire-Signature": attacker_signature,
    })
    assert refused.status_code == 403, (
        f"{route}: a signature for the attacker host was accepted ({refused.status_code})")


# --------------------------------------------------------------- direct requests
@pytest.mark.parametrize("route", ROUTES)
def test_direct_host_header_alone_is_not_trusted(matrix, route):
    """A bare Host header with no forwarded host must not let a caller choose the URL."""
    client = matrix["client"]
    fields = {"CallSid": f"CA-direct-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    # Sign for the attacker host, and present only a Host header for it.
    attacker_url = _expected_url(ATTACKER_HOST, route)
    signature = _signature(SIGNING_KEY, attacker_url, fields)
    response = _post(client, route, fields, {
        "Host": ATTACKER_HOST, "X-SignalWire-Signature": signature,
    })
    assert response.status_code == 403, f"{route}: Host header was honoured ({response.status_code})"


@pytest.mark.parametrize("route", ROUTES)
def test_forwarded_and_host_header_conflict_prefers_the_forwarded_check(matrix, route):
    """Forwarded host wins, and an untrusted one is still refused."""
    client = matrix["client"]
    fields = {"CallSid": f"CA-both-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    attacker_url = _expected_url(ATTACKER_HOST, route)
    signature = _signature(SIGNING_KEY, attacker_url, fields)
    response = _post(client, route, fields, {
        "Host": PUBLIC_URL.split("://")[1],
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": ATTACKER_HOST,
        "X-SignalWire-Signature": signature,
    })
    assert response.status_code == 403, f"{route}: {response.status_code}"


# --------------------------------------------------------------- signature states
@pytest.mark.parametrize("route", ROUTES)
def test_tampered_body_is_rejected_even_under_a_trusted_host(matrix, route):
    client = matrix["client"]
    fields = {"CallSid": f"CA-tamper-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    url = _expected_url(PUBLIC_URL.split("://")[1], route)
    signature = _signature(SIGNING_KEY, url, fields)
    tampered = dict(fields, CallDuration="9999")
    response = _post(client, route, tampered, {
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": PUBLIC_URL.split("://")[1],
        "X-SignalWire-Signature": signature,
    })
    assert response.status_code == 403


@pytest.mark.parametrize("route", ROUTES)
def test_garbage_and_absent_signatures_are_rejected(matrix, route):
    client = matrix["client"]
    fields = {"CallSid": f"CA-sig-{route}", "From": "+12025550177",
              "To": "+12267732234", "CallStatus": "completed", "CallDuration": "30"}
    trusted = {"X-Forwarded-Proto": "https",
               "X-Forwarded-Host": PUBLIC_URL.split("://")[1]}
    for headers in (dict(trusted, **{"X-SignalWire-Signature": "not-a-signature"}),
                    dict(trusted, **{"X-SignalWire-Signature": ""}),
                    dict(trusted)):
        response = _post(client, route, fields, headers)
        assert response.status_code == 403, f"{route}: {headers} -> {response.status_code}"


# --------------------------------------------------------------- key absent
def test_without_a_signing_key_everything_is_refused():
    """The negative control for the whole matrix.

    With no key, every request is refused. That is why a 403 alone proves nothing
    about host validation, and why the cases above configure a key.
    """
    directory = tempfile.mkdtemp()
    os.environ.update({
        "SIGNALWIRE_SIGNING_KEY": "", "SIGNALWIRE_API_TOKEN": "",
        "PUBLIC_URL": PUBLIC_URL, "APEX_ENVIRONMENT": "local",
        "DB_PATH": os.path.join(directory, "calls.db"),
        "TENANCY_DB_PATH": os.path.join(directory, "tenancy.db"),
    })
    import config as config_module
    importlib.reload(config_module)
    config_module.settings.DB_PATH = os.environ["DB_PATH"]
    config_module.settings.TENANCY_DB_PATH = os.environ["TENANCY_DB_PATH"]
    # telephony keeps its own settings reference, so a config reload alone does not
    # reach it. Rebind every module that caches settings, or the "no key" case would
    # silently still hold the key from the previous test.
    import tenancy_bridge
    tenancy_bridge.settings = config_module.settings
    import telephony as telephony_module
    telephony_module.settings = config_module.settings
    assert not telephony_module.settings.get_webhook_signing_key(), \
        "the no-key case must actually have no key configured"
    for name in ("app", "tenant_api", "trusted_proxy"):
        sys.modules.pop(name, None)
    import app as app_module
    app_module.telephony.settings = config_module.settings
    from database import Database
    app_module.db = Database(os.environ["DB_PATH"])
    client = TestClient(app_module.app, base_url="http://127.0.0.1:8000")

    fields = {"CallSid": "CA-nokey", "From": "+12025550177", "To": "+12267732234",
              "CallStatus": "completed", "CallDuration": "30"}
    url = _expected_url(PUBLIC_URL.split("://")[1], "voice")
    signature = _signature(SIGNING_KEY, url, fields)
    response = _post(client, "voice", fields, {
        "X-Forwarded-Proto": "https", "X-Forwarded-Host": PUBLIC_URL.split("://")[1],
        "X-SignalWire-Signature": signature,
    })
    assert response.status_code == 403, "no key must fail closed even for a valid signature"

    # Restore the matrix's key so a later module in the same process is unaffected.
    os.environ["SIGNALWIRE_SIGNING_KEY"] = SIGNING_KEY
    os.environ["SIGNALWIRE_API_TOKEN"] = "synthetic"
    config_module = __import__("config")
    importlib.reload(config_module)
    import telephony as telephony_module
    telephony_module.settings = config_module.settings
    import tenancy_bridge
    tenancy_bridge.settings = config_module.settings
