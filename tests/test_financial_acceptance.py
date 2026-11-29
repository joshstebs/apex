"""Synthetic proofs for the financial acceptance criteria.

Offline equivalents of the three live proofs that need a carrier: duration
enforcement, reserve exhaustion, and settlement reconciliation including duplicate
callbacks and crash recovery.

These drive the REAL application through the same isolated-redis fixture the audit
and concurrency suites use (test_tenant_handoff.build + install_live_settings), so the
atomic Lua admission, the settlement path and the refund arithmetic are exercised
rather than reimplemented.

Still NOT covered, and still open acceptance items: an actual carrier call, a real
duration cut-off on a live line, and a SignalWire invoice line to reconcile against.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from test_audit_tenant_settlement import world, _inbound, _complete  # noqa: F401
from test_tenant_handoff import signed
from tenancy_fixtures import DID_A


def _expected_cost_usd(minutes):
    """Expected all-in cost computed from cost_model.json, NOT from calculate_call_cost.

    Deriving the expectation from the function under test would make these tests
    self-referential: a bug that scales cost_total in calculate_call_cost would move
    the expectation with it and the test would still pass. This helper recomputes the
    rate from the audited model so the two are independent.
    """
    import json
    from pathlib import Path
    model = json.loads((Path(__file__).resolve().parent.parent
                        / "voice" / "cost_model.json").read_text())
    fx = model["meta"]["fx_usd_cad"]
    lines = model["other_lines_cad_per_call_minute"]
    tts_cad = model["meta"]["audit_reference"]["elevenlabs_cad_per_call_minute"]
    cad_per_min = (lines["signalwire_inbound_transport"]["cad"]
                   + lines["llm"]["cad"]
                   + lines["stt_and_platform_allowance"]["cad"]
                   + tts_cad)
    return minutes * (cad_per_min / fx)


def _month_key():
    return f"apex:spend:{time.strftime('%Y-%m')}"


def _spent(command):
    return float(command(["GET", _month_key()]) or 0)


def _admit_direct(module, call_id, age=0):
    """Admit through the real DB path, without needing a signed webhook."""
    return module.db.try_acquire_call_slot({
        "id": call_id, "status": "in-progress", "assistant_id": "tpl_hm_receptionist",
        "phone_number": "+15195550101", "direction": "inbound", "provider": "signalwire",
        "started_at": (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(),
    })


def test_concurrent_tts_dispatches_share_one_character_cap(world):
    """Four racing billable attempts cannot each consume the same remaining cap."""
    module, tenants, service, client, command = world
    module.settings.MAX_CALL_DURATION_SECONDS = 120
    cap = min(module.settings.MAX_TTS_CHARS_PER_CALL,
              int(module.settings.MAX_TTS_CHARS_PER_MINUTE * 2))
    attempt = cap // 3
    with ThreadPoolExecutor(max_workers=4) as pool:
        accepted = list(pool.map(
            lambda _: module.usage_ledger.record_tts_dispatch("CA-tts-race", attempt),
            range(4),
        ))
    assert accepted.count(True) == 3
    assert accepted.count(False) == 1
    assert module.usage_ledger.get("CA-tts-race")["tts_chars"] == 3 * attempt


def test_settlement_keeps_cumulative_provider_usage(world):
    """Recorded dispatches survive settlement and duplicate callbacks."""
    module, tenants, service, client, command = world
    module.settings.MAX_CALL_DURATION_SECONDS = 120
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    assert _admit_direct(module, "CA-usage-settle")[0]
    assert module.usage_ledger.record_tts_dispatch("CA-usage-settle", 600)
    assert module.usage_ledger.record_tts_dispatch("CA-usage-settle", 400)
    # 1,000 characters at $0.18/1,000 exceed the one-second duration estimate.
    assert module.usage_ledger.cost_usd("CA-usage-settle") == pytest.approx(0.18)
    assert module.apply_call_settlement("CA-usage-settle", 1, "carrier") == "released"
    assert _spent(command) == pytest.approx(0.18)
    assert module.apply_call_settlement("CA-usage-settle", 1, "carrier") == "already_released"
    assert _spent(command) == pytest.approx(0.18)


# ---------------------------------------------------------------------------
# 1. Reserve exhaustion
# ---------------------------------------------------------------------------

def test_reserve_exhaustion_refuses_rather_than_overspending(world):
    """floor(cap/reserve) calls are admitted; the next is refused, never overspent."""
    module, tenants, service, client, command = world
    module.settings.MAX_CONCURRENT_CALLS = 20
    module.settings.MAX_CALL_DURATION_SECONDS = 120
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    budget = module.settings.MONTHLY_BUDGET_LIMIT_USD
    reserve = module.db._call_reserve_usd()[0]
    # Admission is bounded by BOTH the budget and the concurrency ceiling.
    expected = min(int(budget // reserve), module.settings.MAX_CONCURRENT_CALLS)

    admitted = 0
    for i in range(expected + 5):
        ok, err, _ = _admit_direct(module, f"call-exh-{i:02d}")
        if ok:
            admitted += 1
        else:
            assert err, "a refusal must carry a reason"
            break
    assert admitted == expected, f"admitted {admitted}, expected {expected} (budget {budget}, reserve {reserve})"
    assert _spent(command) <= budget + 1e-6, "spend exceeded the ceiling"


def test_exhausted_budget_never_goes_negative(world):
    module, tenants, service, client, command = world
    module.settings.MAX_CONCURRENT_CALLS = 50
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    for i in range(40):
        _admit_direct(module, f"call-neg-{i:02d}")
    assert _spent(command) >= 0
    assert _spent(command) <= module.settings.MONTHLY_BUDGET_LIMIT_USD + 1e-6


def test_concurrent_admissions_cannot_oversell_the_budget(world):
    """Parallel callers must not each see the same remaining budget."""
    module, tenants, service, client, command = world
    module.settings.MAX_CONCURRENT_CALLS = 50
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])

    def dial(i):
        return _inbound(client, f"CA-fin-{i:03d}")

    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(dial, range(12)))
    admitted = sum(1 for r in responses if "<Gather" in r.text)
    budget = module.settings.MONTHLY_BUDGET_LIMIT_USD
    reserve = module.db._call_reserve_usd()[0]
    assert admitted <= int(budget // reserve) + 1
    assert _spent(command) <= budget + 1e-6


# ---------------------------------------------------------------------------
# 2. Settlement reconciliation and duplicate callbacks
# ---------------------------------------------------------------------------

def test_settlement_books_measured_cost_once(world):
    """Settlement charges the measured cost, and refunds the surplus reservation."""
    module, tenants, service, client, command = world
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])

    _inbound(client, "CA-set-0001")
    reserved = _spent(command)
    assert reserved > 0
    _complete(client, "CA-set-0001", seconds=60)

    measured = _expected_cost_usd(1.0)
    final = _spent(command)
    assert abs(final - measured) < 1e-3, (
        f"booked {final:.5f} but measured cost is {measured:.5f} (reserved {reserved:.5f})"
    )


def test_duplicate_callback_does_not_double_charge(world):
    module, tenants, service, client, command = world
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    _inbound(client, "CA-dup-0001")
    _complete(client, "CA-dup-0001", seconds=60)
    after_first = _spent(command)
    _complete(client, "CA-dup-0001", seconds=60)      # replay
    assert abs(_spent(command) - after_first) < 1e-6, (
        f"duplicate callback changed spend {after_first:.5f} -> {_spent(command):.5f}"
    )


def test_reservation_is_released_not_double_counted(world):
    module, tenants, service, client, command = world
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    _inbound(client, "CA-ref-0001")
    reserved = _spent(command)
    _complete(client, "CA-ref-0001", seconds=30)
    final = _spent(command)
    measured = _expected_cost_usd(0.5)
    assert final < reserved, "a short call must refund part of its reservation"
    assert abs(final - measured) < 1e-3
    assert final < reserved + measured, "reservation was added to the charge"


# ---------------------------------------------------------------------------
# 3. Duration enforcement
# ---------------------------------------------------------------------------

def test_watchdog_terminates_an_overdue_call(world):
    """An overdue call is terminated; a fresh one is not touched."""
    module, tenants, service, client, command = world
    module.settings.MAX_CALL_DURATION_SECONDS = 120
    # The fixture pins MAX_CONCURRENT_CALLS=1 and a small budget; this scenario needs two
    # live calls at once. The subject under test is termination, not admission policy.
    module.settings.MAX_CONCURRENT_CALLS = 5
    module.settings.MONTHLY_BUDGET_LIMIT_USD = 50.0
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    overdue, fresh = "call-dur-overdue", "call-dur-fresh"
    assert _admit_direct(module, overdue, age=125)[0]
    assert _admit_direct(module, fresh, age=1)[0]
    with patch.object(module.telephony, "terminate_signalwire_call", return_value=True) as term:
        module.run_maintenance_cycle()
    terminated = [c.args[0] for c in term.call_args_list]
    assert overdue in terminated, f"overdue call not terminated; got {terminated}"
    assert fresh not in terminated, "a fresh call must not be cut off"


def test_duration_ceiling_is_enforced_at_settlement(world):
    """A duration beyond cap+grace is rejected rather than booked."""
    module, tenants, service, client, command = world
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    from app import apply_call_settlement
    ceiling = module.settings.MAX_CALL_DURATION_SECONDS + module.settings.STALE_SETTLEMENT_GRACE_SECONDS
    # Admit directly so the internal call id is known without a call-listing API.
    call_id = "call-cap-0001"
    assert _admit_direct(module, call_id)[0]
    with pytest.raises(ValueError):
        apply_call_settlement(call_id, ceiling + 1, "manual")


# ---------------------------------------------------------------------------
# 4. Crash recovery
# ---------------------------------------------------------------------------

def test_crash_after_reservation_is_recovered_once(world):
    """A reservation whose callback was lost is settled by the sweep exactly once."""
    module, tenants, service, client, command = world
    module.settings.MAX_CALL_DURATION_SECONDS = 120
    module.settings.STALE_SETTLEMENT_GRACE_SECONDS = 60
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    _admit_direct(module, "call-crash-01", age=200)
    reserved = _spent(command)

    with patch.object(module.telephony, "terminate_signalwire_call", return_value=True):
        module.sweep_stale_reservations()
    after = _spent(command)
    assert after <= reserved + 1e-6, "sweep charged more than was reserved"
    assert after >= 0

    with patch.object(module.telephony, "terminate_signalwire_call", return_value=True):
        module.sweep_stale_reservations()
    assert abs(_spent(command) - after) < 1e-6, "second sweep double-charged"


def test_concurrent_settlement_books_exactly_once(world):
    """Four racing settlement attempts must still produce exactly one charge."""
    module, tenants, service, client, command = world
    command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "300"])
    _inbound(client, "CA-race-0001")
    reserved = _spent(command)
    assert reserved > 0, "admission should have reserved budget"

    def settle(_):
        return _complete(client, "CA-race-0001", seconds=60)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(settle, range(4)))

    measured = _expected_cost_usd(1.0)
    final = _spent(command)
    # One charge, not four: the settled figure is the measured cost, far below the
    # 4x a double-charge or four independent settlements would produce.
    assert abs(final - measured) < 1e-3, (
        f"after 4 racing callbacks spend is {final:.5f}; expected one charge of "
        f"{measured:.5f} (reserved {reserved:.5f})"
    )
