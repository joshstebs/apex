"""Dashboard and session regressions: auth, logout, stale sessions, failed requests.

Covers the customer dashboard paths a browser would take, over real HTTP against the
deployed application code: sign-in failure shapes, session expiry, logout revocation,
reuse of a revoked token, a forged tenant path, and how the pages behave when a
request fails. None of these may reveal one business's data to another, and none may
report success it did not achieve.
"""
import importlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tenancy import AuthService, PhoneMapping, SQLiteStore, Tenant, TenantConfig
from tenancy_fixtures import DID_A, DID_B


def start_redis():
    server_binary = shutil.which("redis-server")
    cli_binary = shutil.which("redis-cli")
    if not server_binary or not cli_binary:
        raise SystemExit("Install redis-server and redis-cli to run the dashboard regression test.")
    state = tempfile.TemporaryDirectory()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    server = subprocess.Popen(
        [server_binary, "--bind", "127.0.0.1", "--port", port, "--dir", state.name,
         "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    def command(args):
        result = subprocess.run(
            [cli_binary, "-p", port, "--json", *[str(a) for a in args]],
            check=True, capture_output=True, text=True, timeout=5,
        )
        return json.loads(result.stdout) if result.stdout.strip() else None

    for _ in range(60):
        try:
            if command(["PING"]) == "PONG":
                return server, state, command
        except subprocess.CalledProcessError:
            time.sleep(0.05)
    server.terminate()
    raise RuntimeError("Isolated Redis failed to start")


def _config(name, email, phone, greeting=None):
    return {
        "businessName": name,
        "contact": {"ownerName": "Owner", "email": email, "phone": phone,
                    "address": "", "website": ""},
        "hours": {day: {"open": "09:00", "close": "17:00", "closed": False}
                  for day in ("monday", "tuesday", "wednesday", "thursday",
                              "friday", "saturday", "sunday")},
        "holidays": [], "receptionistName": "Harper",
        "greeting": greeting or f"Thank you for calling {name}. This is an automated assistant.",
        "services": [], "faqs": [],
        "bookingPrefs": {"enabled": True, "mode": "request_only", "leadTimeHours": 2,
                         "slotLengthMinutes": 60, "bufferMinutes": 15,
                         "maxAdvanceDays": 30, "collectFields": ["name", "phone"],
                         "confirmationMethod": "callback", "notes": ""},
        "transferRules": {"enabled": False, "numbers": [], "triggers": [],
                          "maxAttempts": 2, "fallback": "take_message"},
        "afterHours": {"behaviour": "take_message", "greeting": "closed",
                       "emergencyTransferEnabled": False, "emergencyNumber": "",
                       "expectedCallback": "next business day"},
        "messageDelivery": {"methods": ["dashboard"], "emailTo": [], "smsTo": [],
                            "urgentOnlySms": True, "dailySummary": True,
                            "dailySummaryTime": "08:00"},
        "voice": {"voiceId": "21m00Tcm4TlvDq8ikWAM", "personality": "warm",
                  "speakingRate": "normal", "language": "en-CA"},
        "instructions": "", "industry": "general_small_business",
        "timezone": "America/Toronto",
    }


@pytest.fixture()
def app_world():
    server, state, command = start_redis()
    directory = tempfile.mkdtemp()
    try:
        os.environ.update({
            "DB_PATH": os.path.join(directory, "calls.db"),
            "TENANCY_DB_PATH": os.path.join(directory, "tenancy.db"),
            "TENANCY_ENABLED": "false",
            "APEX_ENVIRONMENT": "local",
            "APEX_ADMIN_TOKEN": "dash-admin-token",
            "SESSION_TTL_SECONDS": "43200",
            "LOGIN_MAX_FAILURES_PER_EMAIL": "50",
            "LOGIN_MAX_FAILURES_PER_IP": "500",
            "SIGNALWIRE_SIGNING_KEY": "dash-signing-key",
            "APEX_TTS_PROVIDER": "carrier",
            "RECEPTIONIST_ENABLED": "false",
        })
        import config as config_module
        importlib.reload(config_module)

        store = SQLiteStore(os.environ["TENANCY_DB_PATH"])
        auth = AuthService(store)
        made = {}
        for label, did, password in (("alpha", DID_A, "alpha-password-1234"),
                                     ("beta", DID_B, "beta-password-1234")):
            tenant = Tenant(id=f"ten_{label}", legal_name=f"{label.title()} Inc.",
                            display_name=label.title(), status="active",
                            plan_tier="starter")
            store.create_tenant(tenant)
            owner = auth.create_user(tenant.id, f"{label}@dash.invalid", password, "owner")
            store.put_config(TenantConfig(
                tenant_id=tenant.id, config=_config(f"{label.title()} Co",
                                                    f"{label}@dash.invalid", did),
                version=1, updated_by=owner.id))
            store.add_phone_mapping(PhoneMapping(did=did, tenant_id=tenant.id))
            made[label] = {"tenant": tenant, "email": f"{label}@dash.invalid",
                           "password": password, "id": tenant.id}

        import tenancy_bridge
        service = tenancy_bridge.TenancyService(
            store=store, client=tenancy_bridge.RedisTenantClient(command))
        tenancy_bridge.reset_service(service)

        import app as app_module
        importlib.reload(app_module)
        app_module.tenancy_service = service
        app_module.db._upstash_cmd = command
        command(["SET", app_module.db.SCHEDULER_KEY, "1", "EX", "180"])

        client = TestClient(app_module.app, base_url="https://qa.invalid")
        with client:
            yield {"module": app_module, "service": service, "client": client,
                   "store": store, "command": command, **made}
    finally:
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()
        import config as config_module
        importlib.reload(config_module)


def _login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_failed_sign_in_does_not_reveal_whether_the_account_exists(app_world):
    client = app_world["client"]
    unknown = _login(client, "nobody@dash.invalid", "whatever")
    wrong = _login(client, app_world["alpha"]["email"], "wrong-password")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json(), "failure bodies must be indistinguishable"
    assert "error" in unknown.json()


def test_dashboard_requires_a_session(app_world):
    client = app_world["client"]
    tenant_id = app_world["alpha"]["id"]
    for path in (f"/api/tenants/{tenant_id}", f"/api/tenants/{tenant_id}/usage",
                 f"/api/tenants/{tenant_id}/calls", "/api/auth/session"):
        assert client.get(path).status_code == 401, path


def test_logout_revokes_the_token_immediately(app_world):
    client = app_world["client"]
    token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/api/auth/session", headers=headers).status_code == 200
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    # The same token must not work afterwards, on any route.
    assert client.get("/api/auth/session", headers=headers).status_code == 401
    assert client.get(f"/api/tenants/{app_world['alpha']['id']}", headers=headers).status_code == 401


def test_stale_session_is_refused_after_expiry(app_world):
    client = app_world["client"]
    service = app_world["service"]
    token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/api/auth/session", headers=headers).status_code == 200

    # Move the stored session's expiry into the past, as time would.
    from tenancy.auth import _token_hash
    session = app_world["store"].get_session_by_token_hash(_token_hash(token))
    session.expires_at_epoch = time.time() - 5
    app_world["store"].update_session(session)

    assert client.get("/api/auth/session", headers=headers).status_code == 401
    assert client.get(f"/api/tenants/{app_world['alpha']['id']}", headers=headers).status_code == 401


def test_a_forged_tenant_path_is_forbidden_and_leaks_nothing(app_world):
    client = app_world["client"]
    token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    headers = {"Authorization": "Bearer " + token}
    response = client.get(f"/api/tenants/{app_world['beta']['id']}", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert "beta" not in response.text.lower()


def test_tokens_are_not_interchangeable_between_businesses(app_world):
    client = app_world["client"]
    alpha_token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    beta_token = _login(client, app_world["beta"]["email"], app_world["beta"]["password"]).json()["sessionToken"]
    # Each token only reaches its own tenant.
    assert client.get(f"/api/tenants/{app_world['alpha']['id']}",
                      headers={"Authorization": "Bearer " + alpha_token}).status_code == 200
    assert client.get(f"/api/tenants/{app_world['alpha']['id']}",
                      headers={"Authorization": "Bearer " + beta_token}).status_code == 403


def test_config_read_reports_a_missing_configuration_honestly(app_world):
    """A tenant with no config must say so, not invent one."""
    client = app_world["client"]
    store = app_world["store"]
    bare = Tenant(id="ten_bare", legal_name="Bare", display_name="Bare",
                  status="active", plan_tier="starter")
    store.create_tenant(bare)
    AuthService(store).create_user(bare.id, "bare@dash.invalid", "bare-password-1234", "owner")
    token = _login(client, "bare@dash.invalid", "bare-password-1234").json()["sessionToken"]
    response = client.get(f"/api/tenants/{bare.id}/config",
                          headers={"Authorization": "Bearer " + token})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_failed_request_returns_a_structured_error_not_a_traceback(app_world):
    client = app_world["client"]
    token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    headers = {"Authorization": "Bearer " + token}
    # Unknown object under the caller's own tenant is a clean 404 with the contract body.
    response = client.get(f"/api/tenants/{app_world['alpha']['id']}/calls/does-not-exist",
                          headers=headers)
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert "traceback" not in response.text.lower()

    # A wrong method is also normalised, not a stack trace.
    wrong_method = client.delete(f"/api/tenants/{app_world['alpha']['id']}", headers=headers)
    assert wrong_method.status_code in (404, 405)
    assert "traceback" not in wrong_method.text.lower()


def test_invalid_config_save_is_a_validation_error(app_world):
    client = app_world["client"]
    token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    headers = {"Authorization": "Bearer " + token}
    response = client.put(f"/api/tenants/{app_world['alpha']['id']}/config",
                          headers=headers, json={"config": {"businessName": ""}})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_failed"
    assert response.json()["error"].get("fields")


def test_stale_version_save_is_a_conflict_with_the_current_version(app_world):
    client = app_world["client"]
    token = _login(client, app_world["alpha"]["email"], app_world["alpha"]["password"]).json()["sessionToken"]
    headers = {"Authorization": "Bearer " + token}
    config = _config("Alpha Co", app_world["alpha"]["email"], DID_A)
    response = client.put(f"/api/tenants/{app_world['alpha']['id']}/config",
                          headers=headers, json={"config": config, "expectedVersion": 0})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
