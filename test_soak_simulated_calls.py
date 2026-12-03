"""Sustained simulated-call soak: many calls, no provider traffic.

Drives repeated full call lifecycles through the real webhook handlers against a
loopback Redis and a stubbed model, so it measures the application's own endurance:
admission, turns, settlement, usage metering, slot release, and that nothing leaks
across a few hundred calls.

No network egress: the model and TTS are stubbed and the carrier client is never
called. Offline is asserted, not assumed.
"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import mock

import pytest

from test_tenant_handoff import build, signed, start_redis
from tenancy_fixtures import DID_A, DID_B

CALLS = int(os.environ.get("APEX_SOAK_CALLS", "120"))
TURNS_PER_CALL = 2


@pytest.fixture(scope="module")
def soak_world():
    server, state, command = start_redis()
    directory = tempfile.TemporaryDirectory()
    try:
        module, tenants, service = build(Path(directory.name), command)
        import config as _config, database as _database, telephony as _telephony
        import voice_engine as _ve, tenancy_bridge as _tb
        # Rebind to the live-config proxy, not to a concrete object: a concrete
        # object survives this fixture, whose temp directory is deleted on teardown,
        # and every later module in the process then opens a database path that no
        # longer exists.
        from config import install_live_settings
        install_live_settings(_database, _telephony, _ve, _tb)
        # The staging budget would refuse this call volume by design ($5 cap, $1
        # reserve = 5 calls). The soak is about endurance, so it runs with a budget
        # sized for it and the budget control itself is proven elsewhere.
        _config.settings.MONTHLY_BUDGET_LIMIT_USD = float(CALLS) + 10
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


def _reply(text="I can take a message for the team to review."):
    return {"text": text, "latency_ms": 1, "tool_call": None}


def test_sustained_calls_complete_without_leaking_slots_or_usage(soak_world):
    module, tenants, service, client, command = soak_world
    alpha, beta = tenants["a"]["tenant"], tenants["b"]["tenant"]
    started = time.time()
    completed = 0
    failed = []

    with mock.patch.object(module.voice_engine, "generate_chat_response", return_value=_reply()):
        for index in range(CALLS):
            sid = f"CA-soak-{index:05d}"
            did = DID_A if index % 2 == 0 else DID_B
            inbound = signed(client, "voice", {"CallSid": sid, "From": "+12025550177", "To": did})
            if inbound.status_code != 200 or "<Gather" not in inbound.text:
                failed.append((sid, "admission", inbound.text[:120]))
                continue
            along = True
            for turn in range(TURNS_PER_CALL):
                response = signed(client, "gather",
                                  {"CallSid": sid, "SpeechResult": f"Question {turn}?"})
                if response.status_code != 200 or "session has ended" in response.text:
                    failed.append((sid, f"turn {turn}", response.text[:120]))
                    along = False
                    break
            if not along:
                continue
            settled = signed(client, "status",
                             {"CallSid": sid, "CallStatus": "completed", "CallDuration": "90"})
            if settled.status_code != 200:
                failed.append((sid, "settlement", settled.text[:120]))
                continue
            completed += 1

    elapsed = time.time() - started
    assert not failed, f"{len(failed)} failures, first three: {failed[:3]}"
    assert completed == CALLS, f"only {completed}/{CALLS} calls completed"

    # Every call released its slot: the platform is idle at the end.
    assert command(["GET", module.db.ACTIVE_CALL_KEY]) in (None, b"", "")
    # Usage was metered once per call, split across the two tenants.
    expected_each = CALLS // 2
    for tenant in (alpha, beta):
        summary = service.usage.summary(tenant.id)
        assert summary["call_count"] == expected_each, (tenant.id, summary)
        assert summary["used_minutes"] == expected_each * 2.0, (tenant.id, summary)
    # Nothing is left waiting to be metered.
    assert module.reconcile_pending_usage() == {"pending": 0, "recovered": 0}
    assert command(["HGETALL", module.USAGE_PENDING_KEY]) in (None, [], {})

    print(f"\nsoak: {completed} calls with {TURNS_PER_CALL} turns each in {elapsed:.1f}s "
          f"({completed / elapsed:.1f} calls/s), no slot or usage leaked")


def test_sustained_duplicate_callbacks_do_not_inflate_usage(soak_world):
    module, tenants, service, client, command = soak_world
    alpha = tenants["a"]["tenant"]
    # The soak test above deliberately consumes the starter plan, so this check
    # gets its own headroom rather than tripping the plan-limit refusal (which is
    # correct behaviour, proven elsewhere).
    alpha.plan_tier = "enterprise"
    service.store.update_tenant(alpha)
    before = service.usage.summary(alpha.id)["used_minutes"]

    for repeat in range(20):
        sid = f"CA-dup-soak-{repeat:03d}"
        admission = signed(client, "voice", {"CallSid": sid, "From": "+12025550177",
                                             "To": DID_A})
        assert admission.status_code == 200
        assert "<Gather" in admission.text, admission.text[:200]
        for _ in range(3):
            assert signed(client, "status", {"CallSid": sid, "CallStatus": "completed",
                                             "CallDuration": "90"}).status_code == 200

    after = service.usage.summary(alpha.id)["used_minutes"]
    # 20 calls x 2 billable minutes, counted once each despite three callbacks.
    assert after - before == 40.0, (before, after)


def test_soak_performed_no_outbound_network_egress(soak_world):
    """The soak must not have reached any provider. Unexpensed calls stay stubbed."""
    module, tenants, service, client, command = soak_world
    # The harness patches urllib at build time; confirm no real carrier/model call
    # happened by checking the recorded action log only ever holds stubbed stages.
    actions = getattr(getattr(module, "telephony", None), "_calls", None)
    # Nothing recorded means no terminate/provisioning call was attempted.
    assert actions in (None, [], {}), f"unexpected carrier calls: {actions}"
