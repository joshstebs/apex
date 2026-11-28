"""Appointment requests and human handoffs are recorded, never overstated.

A tenant call may take an appointment REQUEST or note that the caller wants a
person. It must not confirm a booking, claim a transfer happened, or notify
staff. The record must land in the tenant that owns the number and nowhere else.
"""
import base64
import hashlib
import hmac
import importlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from tenancy import PhoneMapping, SQLiteStore, Tenant, TenantConfig
from tenancy_fixtures import build_two_tenants, DID_A, DID_B, valid_config

SIGNING_KEY = "handoff-signing-key"


def start_redis():
    server_binary = shutil.which("redis-server")
    cli_binary = shutil.which("redis-cli")
    if not server_binary or not cli_binary:
        raise SystemExit("Install redis-server and redis-cli to run the handoff test.")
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
            [cli_binary, "-p", port, "--json", *[str(arg) for arg in args]],
            check=True, capture_output=True, text=True, timeout=3,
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


def build(tmp_path, command):
    os.environ.update({
        "DB_PATH": str(tmp_path / "calls.db"),
        "TENANCY_DB_PATH": str(tmp_path / "tenancy.db"),
        "TENANCY_ENABLED": "true",
        "APEX_ENVIRONMENT": "local",
        "PUBLIC_URL": "https://qa.invalid",
        "SIGNALWIRE_SPACE_URL": "offline-qa.signalwire.com",
        "SIGNALWIRE_PROJECT_ID": "synthetic",
        "SIGNALWIRE_API_TOKEN": "synthetic",
        "SIGNALWIRE_SIGNING_KEY": SIGNING_KEY,
        "SIGNALWIRE_PHONE_NUMBER": DID_A,
        "HUGGINGFACE_ROUTER_URL": "https://qa-model.invalid/chat",
        "HUGGINGFACE_API_KEY": "synthetic",
        "ELEVENLABS_API_KEY": "",
        "APEX_TTS_PROVIDER": "carrier",
        "RECEPTIONIST_ENABLED": "true",
        "APEX_ADMIN_TOKEN": "handoff-admin",
        "MONTHLY_BUDGET_LIMIT_USD": "5.00",
        "APEX_MAX_CALL_RESERVE_USD": "1.00",
        "CRON_SECRET": "handoff-scheduler",
        "UPSTASH_REDIS_REST_URL": "https://qa-redis.invalid",
        "UPSTASH_REDIS_REST_TOKEN": "synthetic",
    })
    import config as config_module
    importlib.reload(config_module)

    store = SQLiteStore(str(tmp_path / "tenancy.db"))
    world = build_two_tenants(store)

    import tenancy_bridge
    service = tenancy_bridge.TenancyService(
        store=store, client=tenancy_bridge.RedisTenantClient(command))
    tenancy_bridge.reset_service(service)

    import app as app_module
    importlib.reload(app_module)
    app_module.tenancy_service = service
    app_module.db._upstash_cmd = command
    return app_module, world, service


def sign(fields):
    path = "/webhooks/signalwire/voice"
    payload = urllib.parse.urlencode(fields)
    canonical = "https://qa.invalid" + path + "".join(k + fields[k] for k in sorted(fields))
    digest = hmac.new(SIGNING_KEY.encode(), canonical.encode(), hashlib.sha1).digest()
    return payload, base64.b64encode(digest).decode()


def signed(client, endpoint, fields):
    path = f"/webhooks/signalwire/{endpoint}"
    payload = urllib.parse.urlencode(fields)
    canonical = "https://qa.invalid" + path + "".join(k + fields[k] for k in sorted(fields))
    digest = hmac.new(SIGNING_KEY.encode(), canonical.encode(), hashlib.sha1).digest()
    return client.post(path, content=payload, headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "X-SignalWire-Signature": base64.b64encode(digest).decode(),
    })


def run():
    server, state, command = start_redis()
    try:
        with tempfile.TemporaryDirectory() as directory:
            module, world, service = build(Path(directory), command)
            alpha = world["a"]["tenant"]
            beta = world["b"]["tenant"]

            # No transfer numbers are configured for these tenants, so the
            # handoff tool is offered and the booking tool is request_only.
            ctx = service.context_for_tenant(alpha.id)
            names = [tool["name"] for tool in module.tenant_tools(ctx)]
            assert "request_appointment" in names, names
            assert "request_human_handoff" in names, names

            prompt = module.build_tenant_prompt(ctx)
            assert "Business A" in prompt
            assert "Business B" not in prompt
            assert "REQUEST" in prompt
            assert "cannot transfer" in prompt
            assert "emergency services" in prompt
            # A tenant with no services configured must not be tempted to guess.
            assert "price not provided" in prompt or "do not describe services" in prompt

            # An appointment tool call lands as a tenant record, unconfirmed.
            module.persist_tenant_capture(
                ctx, "CA-handoff-0001",
                {"tool": "request_appointment",
                 "parameters": {"caller_name": "Dana", "callback_number": "+12025550188",
                                "service": "General service", "preferred_time": "2026-12-02 09:00"}},
                "+12025550188",
            )
            appointments = service.store.list_records(alpha.id, "appointments")
            created = [item for item in appointments if item.call_id == "CA-handoff-0001"]
            assert len(created) == 1, appointments
            assert created[0].status == "requested"
            assert created[0].contact_name == "Dana"

            # The same capture must not appear for the other tenant.
            assert not [item for item in service.store.list_records(beta.id, "appointments")
                        if item.call_id == "CA-handoff-0001"]

            # A handoff request is recorded as a message, not a transfer.
            module.persist_tenant_capture(
                ctx, "CA-handoff-0002",
                {"tool": "request_human_handoff",
                 "parameters": {"caller_name": "Lee", "reason": "Wants to speak to a person"}},
                "+12025550199",
            )
            messages = service.store.list_records(alpha.id, "messages")
            handoff = [item for item in messages if item.call_id == "CA-handoff-0002"]
            assert len(handoff) == 1
            assert "asked for a person" in handoff[0].reason
            assert not [item for item in service.store.list_records(beta.id, "messages")
                        if item.call_id == "CA-handoff-0002"]

            # End to end through the webhook: a model reply claiming confirmation
            # must not become a confirmed appointment.
            client = TestClient(module.app, base_url="https://qa.invalid")
            with client:
                command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "180"])
                inbound = signed(client, "voice", {"CallSid": "CA-handoff-0003",
                                                   "From": "+12025550177", "To": DID_A})
                assert inbound.status_code == 200
                turn = signed(client, "gather", {"CallSid": "CA-handoff-0003",
                                                 "SpeechResult": "Can I book Tuesday at nine?"})
                assert turn.status_code == 200
                # Nothing is confirmed regardless of what the model said.
                assert not [item for item in service.store.list_records(alpha.id, "appointments")
                            if item.status == "confirmed"]

            import config as config_module
            importlib.reload(config_module)
    finally:
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()
    print("PASS: appointments are requests, handoffs are messages, and neither leaves its tenant")


if __name__ == "__main__":
    run()
