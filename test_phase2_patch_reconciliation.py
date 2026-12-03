"""Every behaviour Tink's Phase 2 patch introduces must still be present.

Passing behavioural tests do not prove a patch was applied faithfully: a lost hunk
can hide behind a code path staging never exercises (single-slot mode). This module
pins the patch at the source and symbol level, then exercises the multi-slot paths
that staging does not run.

Each check names the patch area it guards, so a regression report says what broke.
"""
import inspect
import re

import pytest

import app as module
import database
import tenancy_bridge
from tenancy.routing import CallAdmission


def source_of(func):
    return inspect.getsource(func)


# ---------------------------------------------------------------- config.py
def test_concurrency_settings_exist_and_are_bounded():
    from config import _bounded_int, _tenant_overrides
    assert _bounded_int("NOPE_NOT_SET", 1, 1, 50) == 1
    assert _tenant_overrides('{"ten_a": 2}') == {"ten_a": 2}


# ---------------------------------------------------------------- database.py
def test_multi_slot_helpers_all_exist():
    db = database.Database
    for name in ("multi_slot_mode", "slot_holder_matches", "active_slot_ids",
                 "_multi_slot_acquire_script", "_multi_slot_release_script"):
        assert hasattr(db, name), f"patch helper missing: {name}"
    assert db.HOSTED_SLOT_SCORE == "9999999999"


def test_count_active_calls_uses_slot_ids():
    """The patch changed this from a single GET to a slot count."""
    body = source_of(database.Database.count_active_calls)
    assert "active_slot_ids()" in body, "count_active_calls lost the multi-slot patch"
    assert '["GET", "apex:active_call_lock"]' not in body


def test_release_path_derives_the_multi_slot_script():
    body = source_of(database.Database.release_call_slot)
    assert "_multi_slot_release_script(script)" in body, "settlement no longer derives the ZREM script"


def test_admission_passes_slot_arguments():
    body = source_of(database.Database.try_acquire_call_slot)
    assert "extra_args = [str(settings.MAX_CONCURRENT_CALLS)" in body
    assert "*extra_args" in body, "admission no longer forwards the multi-slot arguments"


def test_derivation_fails_loudly_when_the_base_script_changes():
    with pytest.raises(RuntimeError):
        database.Database._multi_slot_acquire_script("return 1")
    with pytest.raises(RuntimeError):
        database.Database._multi_slot_release_script("return 1")


# ---------------------------------------------------------------- app.py
def test_usage_durability_symbols_exist():
    for name in ("USAGE_PENDING_KEY", "USAGE_RETRY_WARN_ATTEMPTS", "_usage_period_for",
                 "_apply_pending_usage", "finalize_tenant_call", "reconcile_pending_usage"):
        assert hasattr(module, name), f"usage durability symbol missing: {name}"
    assert module.USAGE_PENDING_KEY == "apex:usage_pending"
    assert module.USAGE_RETRY_WARN_ATTEMPTS == 20


def test_settlement_meters_usage():
    body = source_of(module.apply_call_settlement)
    assert "finalize_tenant_call(call, int(duration), source=source)" in body, \
        "settlement no longer meters tenant usage"


def test_settlement_preserves_capture_failed():
    body = source_of(module.apply_call_settlement)
    assert 'outcome_status") == "capture_failed"' in body, \
        "settlement no longer preserves a failed capture"


def test_sweep_uses_all_slots():
    body = source_of(module.sweep_stale_reservations)
    assert "db.active_slot_ids()" in body, "stale sweep lost multi-slot support"
    assert 'db._upstash_cmd(["GET", db.ACTIVE_CALL_KEY])' not in body


def test_watchdog_reads_the_soonest_deadline_across_slots():
    body = source_of(module.active_call_remaining_seconds)
    assert "db.active_slot_ids()" in body, "watchdog lost multi-slot support"
    assert "min(remaining)" in body, "watchdog no longer takes the soonest deadline"


def test_dashboard_reports_every_live_slot():
    """The dashboard live-call read must not use a single GET value."""
    body = source_of(module.build_operations_dashboard)
    assert "db.active_slot_ids()" in body, "dashboard lost multi-slot live-call detection"


def test_pause_endpoint_handles_multi_slot():
    body = source_of(module.pause_calls) if hasattr(module, "pause_calls") else None
    if body is None:
        # The handler is registered inside the FastAPI factory; read the module source.
        body = inspect.getsource(module)
    assert "multi_slot_mode()" in body, "pause endpoint lost multi-slot handling"
    assert "ZRANGE', KEYS[2], 0, -1" in body, "pause endpoint no longer captures every slot"


def test_capture_id_is_derived_not_positional():
    body = source_of(module._capture_id)
    assert "sha256" in body
    first = module._capture_id("msg", "CA-1", "save_receptionist_message", {"reason": "a"})
    second = module._capture_id("msg", "CA-1", "save_receptionist_message", {"reason": "b"})
    repeat = module._capture_id("msg", "CA-1", "save_receptionist_message", {"reason": "a"})
    assert first != second, "two different requests in one call must not share an id"
    assert first == repeat, "a retried identical turn must reuse its id"


def test_capture_failure_speaks_a_failure():
    assert hasattr(module, "CAPTURE_FAILED_REPLY")
    assert "wasn't able to save" in module.CAPTURE_FAILED_REPLY
    body = source_of(module.handle_signalwire_gather_turn)
    assert "capture_failed = not persist_tenant_capture(" in body
    assert "reply_text = CAPTURE_FAILED_REPLY" in body
    assert "Capture FAILED, nothing was saved" in body


def test_owner_name_is_configurable_and_not_used_for_tenants():
    body = source_of(module.handle_signalwire_inbound_or_connect)
    assert "settings.RECEPTIONIST_OWNER_NAME" in body
    assert '"user_name": "Josh Stebs"' not in body, "hardcoded owner name returned"
    assert "tenant_context is not None" in body


# ---------------------------------------------------------------- tenancy/*
def test_call_admission_accepts_a_ceiling_and_reports_holds():
    signature = inspect.signature(CallAdmission.__init__)
    assert "max_concurrent" in signature.parameters
    assert hasattr(CallAdmission, "holds")
    assert hasattr(CallAdmission, "active_calls")


def test_usage_meter_has_once_semantics():
    from tenancy.usage import UsageMeter
    for name in ("call_usage_id", "record_call_once", "in_flight_minutes", "cap_exceeded"):
        assert hasattr(UsageMeter, name), f"usage meter missing: {name}"


def test_throttle_backends_and_window():
    from tenancy.throttle import LoginThrottle, MemoryBackend, RedisBackend
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=2, max_per_ip=5, window_seconds=60)
    throttle.record_failure("a@example.com", "10.0.0.1")
    throttle.record_failure("a@example.com", "10.0.0.1")
    assert throttle.blocked_for("a@example.com", "10.0.0.1") > 0
    clock[0] += 61
    assert throttle.blocked_for("a@example.com", "10.0.0.1") == 0
    assert RedisBackend is not None


def test_bridge_exposes_the_hash_and_eval_surface():
    client = tenancy_bridge.RedisTenantClient(lambda args: None)
    for name in ("hset", "hget", "hdel", "hgetall", "ttl", "eval"):
        assert callable(getattr(client, name)), f"bridge missing redis surface: {name}"


def test_usage_record_model_carries_source():
    from tenancy.models import UsageRecord
    record = UsageRecord(id="u", tenant_id="t", source="carrier")
    assert record.source == "carrier"
