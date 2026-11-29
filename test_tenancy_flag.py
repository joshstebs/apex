"""`TENANCY_ENABLED` gates voice routing only; the customer API stays enforced.

Run this module in its own pytest process. It reloads `config` and `app` to flip
the flag, and a reload leaves the sibling modules other suites import bound to the
previous objects, so mixing it with them in one process makes those suites fail
for an unrelated reason. CI runs it as its own step (see .github/workflows).


This pins the behaviour documented in docs/TENANCY_FLAG.md, because "tenancy off"
reads like a blanket switch and it is not one. Getting it wrong either leaves a
multi-tenant deployment answering everyone with one greeting, or exposes the
customer API anonymously.
"""
import importlib
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from tenancy import PhoneMapping, SQLiteStore, Tenant

SIGNING_KEY = "flag-signing-key"
DID = "+12267732234"

_BOOTS = []


def _boot(tenancy_enabled, tenant=False):
    # A fresh directory per boot: a shared store would carry one test's phone
    # mapping into the next and silently change what is being tested.
    directory = tempfile.mkdtemp()
    _BOOTS.append(directory)
    # Clear the durable-store variables other modules mutate at import time
    # (test_call_lifecycle.py sets UPSTASH_REDIS_REST_URL to a dead mock and VERCEL=1
    # at module scope). Left in place, this module would build a Redis-backed throttle
    # pointed at "https://mock.invalid" and fail while trying to reach it, which has
    # nothing to do with the flag being tested.
    for stale in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN",
                  "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "VERCEL", "APEX_HOSTED"):
        os.environ.pop(stale, None)
    os.environ.update({
        "TENANCY_ENABLED": "true" if tenancy_enabled else "false",
        "TENANCY_DB_PATH": os.path.join(directory, "tenancy.db"),
        "DB_PATH": os.path.join(directory, "calls.db"),
        "APEX_ENVIRONMENT": "local",
        "SIGNALWIRE_SIGNING_KEY": SIGNING_KEY,
        "SIGNALWIRE_PHONE_NUMBER": DID,
        "APEX_TTS_PROVIDER": "carrier",
        "ELEVENLABS_API_KEY": "",
        # Voice routing only runs past the receptionist switch, so the flag tests set it.
        "RECEPTIONIST_ENABLED": "true",
        "REQUIRE_MATCHING_INBOUND_NUMBER": "true",
    })
    import config as config_module
    importlib.reload(config_module)
    # A reload rebuilds `config.settings`, but other modules in the same process
    # assign onto it at import time (fixtures set UPSTASH_REDIS_REST_URL to
    # "https://qa-redis.invalid" and similar). Clear the attributes that route this
    # test at a store it does not own, so it exercises a plain local SQLite path.
    for attr in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN",
                 "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"):
        setattr(config_module.settings, attr, "")
    import tenancy_bridge
    tenancy_bridge.reset_service(None)
    import app as app_module
    importlib.reload(app_module)
    # The service is a module global; a reload does not clear it, so a previous
    # test's store would keep answering. Reset it explicitly.
    app_module.tenancy_service = None
    store = SQLiteStore(os.environ["TENANCY_DB_PATH"])
    if tenant:
        store.create_tenant(Tenant(id="ten_flag", legal_name="Flag",
                                   display_name="Flag Co", status="active",
                                   plan_tier="starter"))
        store.add_phone_mapping(PhoneMapping(did=DID, tenant_id="ten_flag"))
    service = tenancy_bridge.TenancyService(store=store, client=None)
    tenancy_bridge.reset_service(service)
    app_module.tenancy_service = service
    return app_module


def _signed(client, fields):
    import base64
    import hashlib
    import hmac
    import urllib.parse
    payload = urllib.parse.urlencode(fields)
    canonical = ("http://testserver/webhooks/signalwire/voice"
                 + "".join(k + fields[k] for k in sorted(fields)))
    digest = hmac.new(SIGNING_KEY.encode(), canonical.encode(), hashlib.sha1).digest()
    return client.post("/webhooks/signalwire/voice", content=payload, headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "X-SignalWire-Signature": base64.b64encode(digest).decode(),
    })


def test_flag_off_does_not_disable_the_customer_api():
    module = _boot(tenancy_enabled=False)
    client = TestClient(module.app)
    assert module.get_tenancy().enabled is False
    # The API is still mounted, and still refuses anonymous access.
    for method, path in (("POST", "/api/auth/login"), ("GET", "/api/auth/session"),
                         ("GET", "/api/tenants/ten_flag")):
        response = client.request(method, path, json={} if method == "POST" else None)
        # Login now validates its own body, so an empty document is 400 rather than
        # the framework's 422. Either way it is refused without a password check.
        assert response.status_code in (400, 401, 422), (path, response.status_code)


def test_flag_off_uses_the_legacy_voice_path():
    module = _boot(tenancy_enabled=False)
    client = TestClient(module.app)
    response = _signed(client, {"CallSid": "CA-flag-1", "From": "+12025550177", "To": DID})
    assert response.status_code == 200
    # No tenant resolution, so the dialed number is never reported as unassigned.
    assert "not in service" not in response.text


def test_flag_on_resolves_the_dialed_number():
    module = _boot(tenancy_enabled=True, tenant=True)
    client = TestClient(module.app)
    assert module.get_tenancy().enabled is True
    response = _signed(client, {"CallSid": "CA-flag-2", "From": "+12025550177", "To": DID})
    assert response.status_code == 200
    # The tenant path ran: it either answered as the tenant or refused for a
    # receptionist reason, but never fell back to the unassigned-number message.
    assert "not in service" not in response.text


def test_flag_on_refuses_an_unmapped_number():
    module = _boot(tenancy_enabled=True, tenant=False)
    client = TestClient(module.app)
    response = _signed(client, {"CallSid": "CA-flag-3", "From": "+12025550177", "To": DID})
    assert response.status_code == 200
    assert "not in service" in response.text


def test_flag_off_cannot_leak_another_businesses_greeting():
    """With tenancy off every number gets the legacy greeting, never a tenant's.

    The risk this guards: turning the flag off on a migrated deployment could fall
    back to a per-tenant greeting chosen somehow, or to a default that names a real
    business the caller did not dial. Both would leak one business to another.
    """
    module = _boot(tenancy_enabled=False, tenant=True)
    client = TestClient(module.app)
    # A tenant exists with a distinctive greeting, and its number is mapped.
    store = module.get_tenancy().store
    for tenant in store.list_tenants():
        config = store.get_config(tenant.id)
        if config:
            config.config["greeting"] = "LEAKED-TENANT-GREETING"
            store.put_config(config)

    response = _signed(client, {"CallSid": "CA-leak-1", "From": "+12025550177", "To": DID})
    assert response.status_code == 200
    assert "LEAKED-TENANT-GREETING" not in response.text, (
        "a tenant greeting reached a call while tenancy was disabled")


def test_flag_off_uses_the_single_business_name_not_a_tenant():
    module = _boot(tenancy_enabled=False, tenant=True)
    client = TestClient(module.app)
    response = _signed(client, {"CallSid": "CA-leak-2", "From": "+12025550177", "To": DID})
    assert response.status_code == 200
    # The legacy template renders {{business_name}} from the single-business setting.
    # The XML escapes "&", so compare against the escaped form rather than raw text.
    import html
    settings = __import__("config").settings
    spoken = html.unescape(response.text)
    assert settings.RECEPTIONIST_BUSINESS_NAME in spoken, spoken[:200]
    # No tenant identity leaks into a call served by the legacy path.
    for tenant in module.get_tenancy().store.list_tenants():
        assert tenant.display_name not in spoken
    assert "LEAKED-TENANT-GREETING" not in spoken
