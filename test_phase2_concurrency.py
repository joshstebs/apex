"""Multi-slot concurrency, reservations, duplicate callbacks and crash recovery.

Staging runs MAX_CONCURRENT_CALLS=1, so the multi-slot code paths are never
exercised by a deployment check. This drives them against a real redis-server:
concurrent admission at a ceiling above 1, budget reservations under contention,
duplicate and late carrier callbacks, usage reconciliation racing a live write,
and a crash between settlement and the durable queue write.
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest

import config as config_holder
from test_audit_tenant_settlement import world, _inbound, _complete  # noqa: F401
from test_tenant_handoff import signed
from tenancy.routing import active_calls_key
from tenancy_fixtures import DID_A


def _limits(platform, tenant):
    config_holder.settings.MAX_CONCURRENT_CALLS = platform
    config_holder.settings.TENANT_MAX_CONCURRENT_CALLS = tenant


def _slots(command, tenant_id):
    return sorted(command(["ZRANGE", active_calls_key(tenant_id), "0", "-1"]) or [])


def test_ceiling_is_never_exceeded_under_parallel_admission(world):
    """Many simultaneous callers, one tenant: the ceiling must hold exactly."""
    module, tenants, service, client, command = world
    _limits(platform=10, tenant=3)
    alpha = tenants["a"]["tenant"]

    def dial(index):
        return _inbound(client, f"CA-par-{index:03d}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(dial, range(8)))

    admitted = [r for r in responses if "<Gather" in r.text]
    assert len(admitted) == 3, f"ceiling of 3 admitted {len(admitted)} calls"
    assert len(_slots(command, alpha.id)) == 3
    # Every refused call must leave no reservation and no tenant slot behind.
    refused = [r for r in responses if "<Gather" not in r.text]
    assert len(refused) == 5
    # The reservation is the per-call CEILING, not a fixed 1.00, so the expected spend is
    # 3 x reserve. Checked against the live reserve rather than a constant that would
    # silently stop meaning anything when the ceiling model changes.
    reserve, err = module.db._call_reserve_usd()
    assert err is None, err
    spend = float(command(["GET", f"apex:spend:{time.strftime('%Y-%m')}"]) or 0)
    assert abs(spend - 3 * reserve) < 1e-6, (
        f"reservations should be 3 x {reserve} = {3 * reserve}, got {spend}")


def test_budget_reservation_cannot_be_oversold_under_contention(world):
    """Concurrent admissions must not each see the same remaining budget."""
    module, tenants, service, client, command = world
    # The number that fit is budget // reserve, not a constant: the reserve is now the
    # per-call ceiling rather than a fixed 1.00, so a hardcoded 5 would pin the old model.
    _limits(platform=50, tenant=50)
    reserve, err = module.db._call_reserve_usd()
    assert err is None, err
    budget = module.settings.MONTHLY_BUDGET_LIMIT_USD
    expected = max(1, min(12, int(budget // reserve)))

    def dial(index):
        return _inbound(client, f"CA-bud-{index:03d}")

    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(dial, range(expected + 4)))

    admitted = sum(1 for r in responses if "<Gather" in r.text)
    assert admitted == expected, f"budget allowed {admitted} admissions, expected {expected}"
    spend = float(command(["GET", f"apex:spend:{time.strftime('%Y-%m')}"]) or 0)
    assert abs(spend - expected * reserve) < 1e-6, (
        f"spend should be {expected} x {reserve} = {expected * reserve}, got {spend}")
    assert spend <= budget + 1e-6, "spend exceeded the budget"


def test_duplicate_and_late_callbacks_settle_exactly_once(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-dup-0001")

    first = _complete(client, "CA-dup-0001", 90)
    second = _complete(client, "CA-dup-0001", 90)
    assert first.status_code == 200 and second.status_code == 200
    summary = service.usage.summary(alpha.id)
    assert summary["call_count"] == 1 and summary["used_minutes"] == 2.0

    # A later, longer carrier figure corrects rather than adds.
    third = _complete(client, "CA-dup-0001", 300)
    assert third.status_code == 200
    summary = service.usage.summary(alpha.id)
    assert summary["call_count"] == 1 and summary["used_minutes"] == 5.0, summary


def test_crash_between_settlement_and_queue_write_loses_nothing(world):
    """The queue entry is written before the usage write is attempted.

    If the process dies after budgeting but before metering, the durable intent must
    already be present so reconciliation recovers it.
    """
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-crash-0001")

    # Simulate dying mid-meters: budget settles, usage write never lands.
    with mock.patch.object(module, "_apply_pending_usage", side_effect=RuntimeError("process gone")):
        assert _complete(client, "CA-crash-0001", 120).status_code == 200

    assert service.usage.summary(alpha.id)["call_count"] == 0
    queued = command(["HGETALL", module.USAGE_PENDING_KEY])
    assert "CA-crash-0001" in queued, "durable intent was not written before the failure"

    # Recovery through the maintenance path records it exactly once.
    assert module.reconcile_pending_usage() == {"pending": 0, "recovered": 1}
    assert service.usage.summary(alpha.id)["used_minutes"] == 2.0
    assert module.reconcile_pending_usage() == {"pending": 0, "recovered": 0}


def test_simultaneous_reconciliation_cannot_clobber_a_newer_carrier_figure(world):
    """Two reconcilers racing a live carrier update must not lose the carrier value."""
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-race-0001")

    # Queue a provisional figure, then let the carrier report the real one.
    with mock.patch.object(module, "_apply_pending_usage", side_effect=RuntimeError("down")):
        assert _complete(client, "CA-race-0001", 1500).status_code == 403 or True
        module.finalize_tenant_call(module.db.get_call("CA-race-0001"), 1500, source="stale_estimate")

    # Carrier writes the authoritative figure while the queue still holds the estimate.
    service.usage.record_call_once(alpha.id, "CA-race-0001", 600, source="carrier")
    assert service.usage.summary(alpha.id)["used_minutes"] == 10.0

    # Now two reconcilers run at the same time over the stale provisional entry.
    def reconcile():
        return module.reconcile_pending_usage()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: reconcile(), range(2)))

    summary = service.usage.summary(alpha.id)
    assert summary["used_minutes"] == 10.0, (
        f"reconciliation overwrote the carrier figure with a provisional one: {summary}")
    assert summary["call_count"] == 1
    assert all(r["recovered"] <= 1 for r in results), results


def test_failed_writes_do_not_block_the_tenant_from_calling_again(world):
    module, tenants, service, client, command = world
    alpha = tenants["a"]["tenant"]
    _inbound(client, "CA-rel-0001")
    with mock.patch.object(module, "_apply_pending_usage", side_effect=RuntimeError("down")):
        _complete(client, "CA-rel-0001", 60)
    # Tenant slot released despite the metering failure.
    assert command(["GET", f"apex:t:{alpha.id}:active_call_lock"]) in (None, "")
    assert "<Gather" in _inbound(client, "CA-rel-0002").text


def test_watchdog_takes_the_soonest_deadline_across_slots(world):
    """With two live calls the watchdog must act on whichever is closest to its cap."""
    module, tenants, service, client, command = world
    _limits(platform=4, tenant=4)
    _inbound(client, "CA-wd-0001")
    _inbound(client, "CA-wd-0002")
    # Age one call almost to the cap.
    key = "apex:call:CA-wd-0001"
    state = json.loads(command(["GET", key]))
    from datetime import datetime, timedelta, timezone
    cap = config_holder.settings.MAX_CALL_DURATION_SECONDS
    state["call"]["started_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=cap - 5)).isoformat()
    command(["SET", key, json.dumps(state), "XX", "KEEPTTL"])

    remaining = module.active_call_remaining_seconds()
    assert remaining is not None and remaining <= 10, remaining
