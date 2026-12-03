"""Audit regressions: tenant usage metering, tenant slot release, plan-limit refusal.

Runs the real app against an isolated redis-server, like test_tenant_handoff.py.
No network, no paid API, no carrier call.
"""
import importlib
import re
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_tenant_handoff import build, signed, start_redis
from tenancy.routing import active_call_lock_key
from tenancy_fixtures import DID_A


@pytest.fixture()
def world():
    server, state, command = start_redis()
    directory = tempfile.TemporaryDirectory()
    try:
        module, tenants, service = build(Path(directory.name), command)
        # Consumer modules bind `settings` at import, so a config built by this
        # fixture would otherwise be ignored by the siblings that another test module
        # already imported. Rebind them to the live-config proxy rather than a
        # concrete object: a concrete object would outlive this fixture (the temp
        # directory is deleted on teardown) and leave every later test pointing at a
        # database path that no longer exists.
        from config import install_live_settings
        import database as _database, telephony as _telephony, voice_engine as _ve, tenancy_bridge as _tb
        install_live_settings(_database, _telephony, _ve, _tb)
        command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "180"])
        client = TestClient(module.app, base_url="https://qa.invalid")
        with client:
            yield module, tenants, service, client, command
        import config as config_module
        importlib.reload(config_module)
    finally:
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()
        directory.cleanup()


def _inbound(client, sid):
    return signed(client, "voice", {"CallSid": sid, "From": "+12025550177", "To": DID_A})


def _complete(client, sid, seconds):
    return signed(client, "status", {"CallSid": sid, "CallStatus": "completed",
                                     "CallDuration": str(seconds)})


def test_completed_call_is_metered_against_the_tenant_plan(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    assert "<Gather" in _inbound(client, "CA-audit-0001").text
    assert _complete(client, "CA-audit-0001", 90).status_code == 200
    summary = service.usage.summary(alpha.id)
    assert summary["call_count"] == 1
    assert summary["used_minutes"] == 2.0  # 90 s rounds up to 2 billable minutes


def test_replayed_status_callback_is_not_double_counted(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-audit-0002")
    _complete(client, "CA-audit-0002", 90)
    _complete(client, "CA-audit-0002", 90)
    assert service.usage.summary(alpha.id)["call_count"] == 1


def test_tenant_slot_is_released_when_the_call_ends(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-audit-0003")
    assert command(["GET", active_call_lock_key(alpha.id)]) == "CA-audit-0003"
    _complete(client, "CA-audit-0003", 30)
    assert command(["GET", active_call_lock_key(alpha.id)] ) in (None, "")
    second = _inbound(client, "CA-audit-0004")
    assert "<Gather" in second.text, second.text


def test_plan_exhausted_tenant_is_refused_cleanly_not_with_a_server_error(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    service.usage.record_call(alpha.id, duration_seconds=121 * 60)  # starter plan is 120 min
    response = _inbound(client, "CA-audit-0005")
    assert response.status_code == 200
    assert "usage limit" in response.text
    assert "<Gather" not in response.text


def test_tenant_caller_can_continue_after_the_greeting(world):
    module, tenants, service, client, command = world
    _inbound(client, "CA-audit-0006")
    assert command(["GET", module.db.ACTIVE_CALL_KEY]) == "CA-audit-0006"
    turn = signed(client, "gather", {"CallSid": "CA-audit-0006", "SpeechResult": "Are you open today?"})
    assert turn.status_code == 200
    assert "session has ended" not in turn.text


def test_tenant_call_reserves_platform_budget(world):
    module, tenants, service, client, command = world
    _inbound(client, "CA-audit-0007")
    assert command(["GET", "apex:acct:CA-audit-0007"]), "no budget reservation for tenant call"
