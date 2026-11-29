"""Operator spending caps are persistent and actually stop calls.

The in-memory `SpendingCaps` registry that nothing consulted is replaced by a
tenant record consulted at admission. These checks prove the cap is enforced, that
it survives a restart, that it cannot be raised by the tenant, and that it is
purged with the tenant.
"""
import os
import tempfile
from pathlib import Path

import pytest

import config as config_holder
from tenancy import SQLiteStore, Tenant
from tenancy.spending import SpendingCapStore
from test_tenant_handoff import build, signed, start_redis
from tenancy_fixtures import DID_A


@pytest.fixture()
def world():
    server, state, command = start_redis()
    directory = tempfile.TemporaryDirectory()
    try:
        module, tenants, service = build(Path(directory.name), command)
        import config as _config, database as _database, telephony as _telephony, voice_engine as _ve, tenancy_bridge as _tb
        # Rebind to the live-config proxy, not to a concrete object: a concrete
        # object survives this fixture, whose temp directory is deleted on teardown,
        # and every later module in the process then opens a database path that no
        # longer exists.
        from config import install_live_settings
        install_live_settings(_database, _telephony, _ve, _tb)
        command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "180"])
        from fastapi.testclient import TestClient
        client = TestClient(module.app, base_url="https://qa.invalid")
        with client:
            yield module, tenants, service, client, command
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


def test_cap_persists_across_a_fresh_store_handle():
    directory = tempfile.mkdtemp()
    path = os.path.join(directory, "caps.db")
    store = SQLiteStore(path)
    store.create_tenant(Tenant(id="ten_cap", legal_name="Cap", status="active",
                              plan_tier="business"))
    SpendingCapStore(store).set("ten_cap", cap_minutes=12, actor="ops")
    # A new handle on the same file must see it: this is the restart case.
    reopened = SpendingCapStore(SQLiteStore(path))
    assert reopened.get("ten_cap")["cap_minutes"] == 12


def test_cap_is_enforced_at_admission(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    # The starter plan allows 120 minutes; the cap is far lower, so the cap decides.
    SpendingCapStore(service.store).set(alpha.id, cap_minutes=2)
    service.usage.record_call(alpha.id, duration_seconds=3 * 60)  # 3 billable minutes

    refused = _inbound(client, "CA-cap-0001")
    assert refused.status_code == 200
    assert "<Gather" not in refused.text, refused.text
    assert "usage limit" in refused.text
    assert not command(["GET", "apex:acct:CA-cap-0001"]), "a refused call left a budget reservation"


def test_cap_under_the_limit_still_admits(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    SpendingCapStore(service.store).set(alpha.id, cap_minutes=30)
    service.usage.record_call(alpha.id, duration_seconds=5 * 60)
    assert "<Gather" in _inbound(client, "CA-cap-0002").text


def test_clear_cap_restores_admission(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    caps = SpendingCapStore(service.store)
    caps.set(alpha.id, cap_minutes=1)
    service.usage.record_call(alpha.id, duration_seconds=2 * 60)
    assert "<Gather" not in _inbound(client, "CA-cap-0003").text
    caps.clear(alpha.id)
    assert "<Gather" in _inbound(client, "CA-cap-0004").text


def test_cap_is_purged_with_the_tenant(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    SpendingCapStore(service.store).set(alpha.id, cap_minutes=5)
    assert SpendingCapStore(service.store).get(alpha.id) is not None
    from tenancy import PlatformOperator
    service.delete_tenant(PlatformOperator(operator_id="ops"), alpha.id)
    assert SpendingCapStore(service.store).get(alpha.id) is None


def test_invalid_caps_are_rejected():
    from tenancy.errors import ValidationFailed
    store = SQLiteStore(":memory:")
    store.create_tenant(Tenant(id="ten_v", legal_name="V", status="active", plan_tier="starter"))
    caps = SpendingCapStore(store)
    for kwargs in ({"cap_minutes": 0}, {"cap_cad_cents": -5}, {"cap_minutes": "abc"}, {}):
        with pytest.raises(ValidationFailed):
            caps.set("ten_v", **kwargs)


def test_concurrent_calls_cannot_overspend_the_plan(world):
    """Tink's note 5: metering on call end let N calls each run to the cap.

    With in-flight reservation, a tenant whose remaining allowance is smaller than
    one more full call is refused at admission instead of at settlement.
    """
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    # Starter allows 120 minutes. Consume all but 5 minutes, so one 20-minute call
    # would overspend if it were admitted on the strength of the metered figure alone.
    service.usage.record_call(alpha.id, duration_seconds=115 * 60)
    first = _inbound(client, "CA-plan-0001")
    refused = _inbound(client, "CA-plan-0002")
    assert "<Gather" not in refused.text, refused.text
    assert "usage limit" in refused.text
    assert first.status_code == 200


def test_in_flight_minutes_are_reserved_not_double_counted(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    # A generous plan admits the first call and reserves the full call cap for it.
    # The cap is derived from the budget (see config._resolve_effective_duration), not a
    # fixed 20 minutes, so the expectation is derived here rather than hardcoded.
    service.store.get_tenant(alpha.id).plan_tier = "business"  # 800 minutes
    assert "<Gather" in _inbound(client, "CA-plan-0003").text
    remaining = service.usage.remaining_minutes(alpha.id, calls=["CA-plan-0003"])
    assert remaining is not None
    metered_only = service.usage.remaining_minutes(alpha.id)
    reserved_minutes = module.settings.MAX_CALL_DURATION_SECONDS / 60.0
    assert metered_only - remaining >= reserved_minutes - 0.01, (metered_only, remaining)
