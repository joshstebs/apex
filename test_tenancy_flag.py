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
        assert response.status_code in (401, 422), (path, response.status_code)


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
