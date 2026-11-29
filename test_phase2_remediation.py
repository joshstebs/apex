"""Phase 2 remediation regressions.

Runs the real app against an isolated redis-server (like test_audit_tenant_settlement.py).
No network, no paid API, no carrier call.

Covers: configurable global and per-tenant concurrency with atomic budget reservation,
durable usage retry and reconciliation, provisional-to-carrier duration correction, duplicate
billing and tenant slot release, capture overwrite and false success, hardcoded owner name,
and login throttling.
"""
import json
from unittest import mock

import pytest

import config as config_holder
from test_audit_tenant_settlement import world, _inbound, _complete  # noqa: F401  (fixture)
from tenancy.routing import active_call_lock_key, active_calls_key
from tenancy.throttle import LoginThrottle, MemoryBackend
from tenancy_fixtures import DID_A, DID_B, PASSWORD_A
from test_tenant_handoff import signed


def _tenant_slots(command, tenant_id):
    return command(["ZRANGE", active_calls_key(tenant_id), "0", "-1"]) or []


def _inbound_to(client, sid, did):
    return signed(client, "voice", {"CallSid": sid, "From": "+12025550177", "To": did})


def _set_limits(platform, tenant):
    config_holder.settings.MAX_CONCURRENT_CALLS = platform
    config_holder.settings.TENANT_MAX_CONCURRENT_CALLS = tenant


# ------------------------------------------------------------------ concurrency
def test_default_ceiling_is_one_call_per_tenant_and_refusal_is_spoken(world):
    module, tenants, service, client, command = world
    assert "<Gather" in _inbound(client, "CA-p2-0001").text
    second = _inbound(client, "CA-p2-0002")
    assert second.status_code == 200
    assert "<Gather" not in second.text
    # A refused call leaves no reservation behind.
    assert not command(["GET", "apex:acct:CA-p2-0002"])


def test_per_tenant_ceiling_is_configurable_and_isolated(world):
    module, tenants, service, client, command = world
    _set_limits(platform=5, tenant=2)
    alpha = tenants["a"]["tenant"]
    assert "<Gather" in _inbound(client, "CA-p2-0101").text
    assert "<Gather" in _inbound(client, "CA-p2-0102").text
    third = _inbound(client, "CA-p2-0103")
    assert "<Gather" not in third.text
    assert not command(["GET", "apex:acct:CA-p2-0103"])
    assert sorted(_tenant_slots(command, alpha.id)) == ["CA-p2-0101", "CA-p2-0102"]
    assert "<Gather" in _inbound_to(client, "CA-p2-0104", DID_B).text


def test_global_ceiling_caps_all_tenants_together(world):
    module, tenants, service, client, command = world
    _set_limits(platform=2, tenant=2)
    assert "<Gather" in _inbound(client, "CA-p2-0201").text
    assert "<Gather" in _inbound_to(client, "CA-p2-0202", DID_B).text
    refused = _inbound(client, "CA-p2-0203")
    assert "<Gather" not in refused.text
    assert not command(["GET", "apex:acct:CA-p2-0203"])
    alpha = tenants["a"]["tenant"]
    assert _tenant_slots(command, alpha.id) == ["CA-p2-0201"]
    assert _complete(client, "CA-p2-0201", 30).status_code == 200
    assert "<Gather" in _inbound(client, "CA-p2-0204").text


def test_multi_slot_calls_can_continue_after_greeting(world):
    module, tenants, service, client, command = world
    _set_limits(platform=3, tenant=2)
    _inbound(client, "CA-p2-0301")
    _inbound(client, "CA-p2-0302")
    for sid in ("CA-p2-0301", "CA-p2-0302"):
        turn = signed(client, "gather", {"CallSid": sid, "SpeechResult": "Are you open today?"})
        assert "session has ended" not in turn.text


def test_budget_reservation_stays_atomic_under_multi_slot(world):
    module, tenants, service, client, command = world
    _set_limits(platform=10, tenant=10)
    # The reservation is now the CEILING for the configured duration, not a fixed 1.00,
    # so the number of admissions that fit is budget // reserve rather than a constant.
    reserve, err = module.db._call_reserve_usd()
    assert err is None, err
    budget = module.settings.MONTHLY_BUDGET_LIMIT_USD
    expected = int(budget // reserve)
    admitted = 0
    for i in range(expected + 3):
        sid = f"CA-p2-04{i:02d}"
        if "<Gather" in _inbound(client, sid).text:
            admitted += 1
    assert admitted == expected, f"admitted {admitted}, expected {expected}"
    spent = float(command(["GET", "apex:spend:" + __import__("datetime").datetime.utcnow().strftime("%Y-%m")]))
    assert abs(spent - expected * reserve) < 1e-6


def test_settlement_frees_only_its_own_multi_slot(world):
    module, tenants, service, client, command = world
    _set_limits(platform=3, tenant=3)
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-0501")
    _inbound(client, "CA-p2-0502")
    _complete(client, "CA-p2-0501", 30)
    assert _tenant_slots(command, alpha.id) == ["CA-p2-0502"]
    assert command(["ZRANGE", "apex:active_call_lock", "0", "-1"]) == ["CA-p2-0502"]


# ------------------------------------------------------------------ usage durability
def test_failed_usage_write_is_retried_not_lost(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-0601")
    with mock.patch.object(service.usage, "record_call_once", side_effect=RuntimeError("store down")):
        assert _complete(client, "CA-p2-0601", 90).status_code == 200
    assert service.usage.summary(alpha.id)["call_count"] == 0
    pending = command(["HGETALL", module.USAGE_PENDING_KEY])
    assert "CA-p2-0601" in pending
    assert command(["GET", active_call_lock_key(alpha.id)]) in (None, "")
    assert "<Gather" in _inbound(client, "CA-p2-0602").text
    result = module.reconcile_pending_usage()
    assert result == {"pending": 0, "recovered": 1}
    assert service.usage.summary(alpha.id)["used_minutes"] == 2.0
    assert not command(["HGETALL", module.USAGE_PENDING_KEY])
    assert module.reconcile_pending_usage() == {"pending": 0, "recovered": 0}


def test_reconcile_keeps_entry_while_store_still_failing(world):
    module, tenants, service, client, command = world
    _inbound(client, "CA-p2-0701")
    with mock.patch.object(service.usage, "record_call_once", side_effect=RuntimeError("down")):
        _complete(client, "CA-p2-0701", 60)
        result = module.reconcile_pending_usage()
    assert result["pending"] == 1 and result["recovered"] == 0
    entry = json.loads(command(["HGET", module.USAGE_PENDING_KEY, "CA-p2-0701"]))
    assert entry["attempts"] == 1


def test_replayed_callbacks_never_double_bill(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-0801")
    for _ in range(3):
        _complete(client, "CA-p2-0801", 90)
    summary = service.usage.summary(alpha.id)
    assert summary["call_count"] == 1 and summary["used_minutes"] == 2.0
    module.reconcile_pending_usage()
    assert service.usage.summary(alpha.id)["call_count"] == 1


def test_lost_write_between_settlement_and_metering_heals_on_callback_replay(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-0901")
    with mock.patch.object(module, "finalize_tenant_call"):
        _complete(client, "CA-p2-0901", 120)
    assert service.usage.summary(alpha.id)["call_count"] == 0
    _complete(client, "CA-p2-0901", 120)
    assert service.usage.summary(alpha.id)["call_count"] == 1


def test_provisional_duration_is_corrected_by_the_carrier_callback(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-1001")
    # The settlement ceiling is cap + grace and the cap is now DERIVED from the budget
    # (config._resolve_effective_duration), so it is not the old fixed 1200s. Derive the
    # provisional figure from the live ceiling instead of hardcoding 1500s, which a
    # smaller cap now correctly rejects.
    ceiling = module.settings.MAX_CALL_DURATION_SECONDS + module.settings.STALE_SETTLEMENT_GRACE_SECONDS
    provisional = min(1500, ceiling)
    assert module.apply_call_settlement("CA-p2-1001", provisional, "stale_estimate") == "released"
    summary = service.usage.summary(alpha.id)
    assert summary["call_count"] == 1 and summary["used_minutes"] == round(provisional / 60.0, 2)
    assert _complete(client, "CA-p2-1001", 600).status_code == 200
    summary = service.usage.summary(alpha.id)
    assert summary["call_count"] == 1 and summary["used_minutes"] == 10.0
    module.apply_call_settlement("CA-p2-1001", provisional, "stale_estimate")
    assert service.usage.summary(alpha.id)["used_minutes"] == 10.0


# ------------------------------------------------------------------ captures
def _tool_reply(tool, params):
    return {"text": "Noted, I have that.", "latency_ms": 1, "tool_call": {"tool": tool, "parameters": params}}


def _gather(client, sid, text="please book me"):
    return signed(client, "gather", {"CallSid": sid, "SpeechResult": text})


def test_two_appointment_requests_in_one_call_both_survive(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-1101")
    for service_name in ("Haircut", "Colour"):
        reply = _tool_reply("request_appointment",
                            {"caller_name": "Sam", "service": service_name, "preferred_time": "Friday 2pm"})
        with mock.patch.object(module.voice_engine, "generate_chat_response", return_value=reply):
            _gather(client, "CA-p2-1101")
    rows = [r for r in service.store.list_records(alpha.id, "appointments") if r.call_id == "CA-p2-1101"]
    assert sorted(r.service_name for r in rows) == ["Colour", "Haircut"]


def test_two_messages_in_one_call_both_survive_and_a_retried_turn_does_not_duplicate(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-1201")
    first = _tool_reply("save_receptionist_message", {"caller_name": "Sam", "reason": "Invoice question"})
    second = _tool_reply("save_receptionist_message", {"caller_name": "Sam", "reason": "Change of address"})
    for reply in (first, second, second):
        with mock.patch.object(module.voice_engine, "generate_chat_response", return_value=reply):
            _gather(client, "CA-p2-1201")
    rows = [r for r in service.store.list_records(alpha.id, "messages") if r.call_id == "CA-p2-1201"]
    assert sorted(r.reason for r in rows) == ["Change of address", "Invoice question"]


def test_failed_capture_is_not_reported_as_saved(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-p2-1301")
    reply = _tool_reply("save_receptionist_message", {"caller_name": "Sam", "reason": "Call me"})
    with mock.patch.object(module.voice_engine, "generate_chat_response", return_value=reply), \
            mock.patch.object(service.store, "put_record", side_effect=RuntimeError("disk full")):
        turn = _gather(client, "CA-p2-1301")
    assert "Noted, I have that" not in turn.text
    assert "wasn't able to save" in turn.text
    transcript = " ".join(t["message"] for t in module.db.get_call_transcripts("CA-p2-1301"))
    assert "Details captured" not in transcript
    call = module.db.get_call("CA-p2-1301")
    assert "save_receptionist_message" not in (call.get("extracted_data") or {})
    assert call["outcome_status"] == "capture_failed"
    assert [r for r in service.store.list_records(alpha.id, "messages") if r.call_id == "CA-p2-1301"] == []
    _complete(client, "CA-p2-1301", 60)
    assert module.db.get_call("CA-p2-1301")["outcome_status"] in ("capture_failed", "recorded_for_followup")


def test_successful_capture_still_confirms(world):
    module, tenants, service, client, command = world
    _inbound(client, "CA-p2-1401")
    reply = _tool_reply("save_receptionist_message", {"caller_name": "Sam", "reason": "Call me"})
    with mock.patch.object(module.voice_engine, "generate_chat_response", return_value=reply):
        turn = _gather(client, "CA-p2-1401")
    assert "Noted, I have that" in turn.text
    assert module.db.get_call("CA-p2-1401")["outcome_status"] == "recorded_for_followup"


# ------------------------------------------------------------------ owner name
def test_tenant_call_records_carry_no_hardcoded_owner_name(world):
    module, tenants, service, client, command = world
    _set_limits(platform=3, tenant=1)
    _inbound(client, "CA-p2-1501")
    _inbound_to(client, "CA-p2-1502", DID_B)
    for sid in ("CA-p2-1501", "CA-p2-1502"):
        blob = json.dumps(module.db.get_call(sid))
        assert "Josh" not in blob and "Stebs" not in blob
        assert "user_name" not in module.db.get_call(sid)["dynamic_vars_applied"]
    assert module.db.get_call("CA-p2-1501")["dynamic_vars_applied"]["business_name"] == "Business A"


# ------------------------------------------------------------------ login throttling
def test_login_is_throttled_after_repeated_failures(world):
    module, tenants, service, client, command = world
    email = tenants["a"]["email"]
    limit = config_holder.settings.LOGIN_MAX_FAILURES_PER_EMAIL
    for _ in range(limit):
        r = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
        assert r.status_code == 401
    blocked = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD_A}).status_code == 429
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"})
    assert unknown.status_code == 401


def test_successful_login_clears_the_failure_count(world):
    module, tenants, service, client, command = world
    email = tenants["a"]["email"]
    limit = config_holder.settings.LOGIN_MAX_FAILURES_PER_EMAIL
    for _ in range(limit - 1):
        client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
    assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD_A}).status_code == 200
    for _ in range(limit - 1):
        assert client.post("/api/auth/login", json={"email": email, "password": "wrong-password"}).status_code == 401


def test_throttle_window_expires_and_ip_limit_applies():
    now = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: now[0]), max_per_email=3, max_per_ip=5, window_seconds=60)
    for _ in range(3):
        throttle.record_failure("a@example.com", "10.0.0.1")
    assert throttle.blocked_for("A@Example.com", "10.0.0.9") > 0
    now[0] += 61
    assert throttle.blocked_for("a@example.com", "10.0.0.9") == 0
    for i in range(5):
        throttle.record_failure(f"user{i}@example.com", "10.0.0.2")
    assert throttle.blocked_for("fresh@example.com", "10.0.0.2") > 0


# ------------------------------------------------------------------ config safety
def test_concurrency_settings_reject_bad_values(monkeypatch):
    from config import _bounded_int, _tenant_overrides
    monkeypatch.setenv("MAX_CONCURRENT_CALLS", "banana")
    assert _bounded_int("MAX_CONCURRENT_CALLS", 1, 1, 50) == 1
    monkeypatch.setenv("MAX_CONCURRENT_CALLS", "0")
    assert _bounded_int("MAX_CONCURRENT_CALLS", 1, 1, 50) == 1
    monkeypatch.setenv("MAX_CONCURRENT_CALLS", "9999")
    assert _bounded_int("MAX_CONCURRENT_CALLS", 1, 1, 50) == 50
    assert _tenant_overrides('{"ten_a": 3, "ten_b": 0, "ten_c": "x", "ten_d": true}') == {"ten_a": 3}
    assert _tenant_overrides("not json") == {}
