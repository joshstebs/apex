"""Integrated tenancy fixture for cross-tenant HTTP isolation tests.

Builds a real ApexVoice application instance with two independent tenants in a
temporary tenant store, then hands the tests a live Starlette client. Nothing is
mocked at the API boundary: the tests exercise the same router, session auth and
RBAC checks a customer request would hit.

The fixture is exposed as the ``tenant_world`` pytest fixture, which
``qa/test_tenant_contract.py`` activates with ``--tenant-fixture-plugin``.
"""

import json
import os
import tempfile
from pathlib import Path

import pytest

from tenancy import SQLiteStore
from tenancy_fixtures import build_two_tenants, DID_A, DID_B, PASSWORD_A, PASSWORD_B


class TenantWorld(dict):
    """Mapping of role name -> record set, plus a live HTTP client."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.client = None
        self.store = None
        self.module = None
        self.service = None


def _login(client, email, password):
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["sessionToken"]


@pytest.fixture(scope="function")
def tenant_world(request, tmp_path):
    """Two tenants, two sessions, one live app client."""
    tenancy_path = tmp_path / "tenancy.db"
    call_path = tmp_path / "calls.db"

    env = {
        "DB_PATH": str(call_path),
        "TENANCY_DB_PATH": str(tenancy_path),
        "TENANCY_ENABLED": "true",
        "APEX_ENVIRONMENT": "local",
        "APEX_ADMIN_TOKEN": "integrated-admin-token",
        "PUBLIC_URL": "https://qa.invalid",
        "SIGNALWIRE_SPACE_URL": "offline-qa.signalwire.com",
        "SIGNALWIRE_PROJECT_ID": "synthetic",
        "SIGNALWIRE_API_TOKEN": "synthetic",
        "SIGNALWIRE_SIGNING_KEY": "integrated-signing-key",
        "SIGNALWIRE_PHONE_NUMBER": DID_A,
        "HUGGINGFACE_ROUTER_URL": "https://qa-model.invalid/chat",
        "HUGGINGFACE_API_KEY": "synthetic",
        "ELEVENLABS_API_KEY": "",
        "APEX_TTS_PROVIDER": "carrier",
        "RECEPTIONIST_ENABLED": "true",
        "MONTHLY_BUDGET_LIMIT_USD": "5.00",
        "APEX_MAX_CALL_RESERVE_USD": "1.00",
        "CRON_SECRET": "integrated-scheduler-secret",
    }

    saved = dict(os.environ)
    os.environ.update(env)
    try:
        import importlib
        import config as config_module
        importlib.reload(config_module)

        store = SQLiteStore(str(tenancy_path))
        world_data = build_two_tenants(store)

        import tenancy_bridge
        from tenancy import PlatformOperator
        service = tenancy_bridge.TenancyService(store=store, client=None)
        tenancy_bridge.reset_service(service)

        import app as app_module
        importlib.reload(app_module)
        app_module.tenancy_service = service

        from fastapi.testclient import TestClient
        client = TestClient(app_module.app, base_url="https://qa.invalid")

        world = TenantWorld(world_data)
        world.client = client
        world.store = store
        world.module = app_module
        world.service = service
        world["client"] = client
        world["store"] = store
        world["missing_record"] = {
            "calls": "call_does_not_exist",
            "messages": "msg_does_not_exist",
            "appointments": "appt_does_not_exist",
        }
        world["valid_updates"] = {
            "messages": {"status": "resolved", "notes": "Handled."},
            "appointments": {"status": "confirmed", "notes": "Confirmed by staff."},
        }

        with client:
            alpha_token = _login(client, world_data["a"]["email"], PASSWORD_A)
            beta_token = _login(client, world_data["b"]["email"], PASSWORD_B)
            world["owner"] = {
                "id": world_data["a"]["tenant"].id, "token": alpha_token,
                "records": {
                    "calls": world_data["a"]["tenant"] and "call_a1",
                    "messages": "msg_a1",
                    "appointments": "appt_a1",
                },
            }
            world["other"] = {
                "id": world_data["b"]["tenant"].id, "token": beta_token,
                "records": {"calls": "call_b1", "messages": "msg_b1", "appointments": "appt_b1"},
            }
            yield world
    finally:
        os.environ.clear()
        os.environ.update(saved)
        import importlib
        import config as config_module
        importlib.reload(config_module)
