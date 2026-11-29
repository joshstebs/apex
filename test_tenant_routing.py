"""An inbound call is answered as the tenant that owns the dialed number.

Exercises the real webhook handler with tenancy enabled against a loopback Redis:
the greeting, voice, admission and rejection behaviour all come from the tenant
that owns the number, and a number nobody owns is refused without disclosing
anything about any business.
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

from tenancy import PlatformOperator, SQLiteStore
from tenancy_fixtures import build_two_tenants, DID_A, DID_B

SIGNING_KEY = "routing-signing-key"


def start_redis():
    server_binary = shutil.which("redis-server")
    cli_binary = shutil.which("redis-cli")
    if not server_binary or not cli_binary:
        raise SystemExit("Install redis-server and redis-cli to run the routing test.")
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


def configure(tmp_path):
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
        "APEX_ADMIN_TOKEN": "routing-admin",
        # The fixture admits two sequential calls. The CAD cap is authoritative;
        # a USD environment override no longer raises the budget.
        "MONTHLY_BUDGET_LIMIT_CAD": "10.00",
        "APEX_MAX_CALL_RESERVE_USD": "1.00",
        "CRON_SECRET": "routing-scheduler",
        "REQUIRE_MATCHING_INBOUND_NUMBER": "true",
        "UPSTASH_REDIS_REST_URL": "https://qa-redis.invalid",
        "UPSTASH_REDIS_REST_TOKEN": "synthetic",
    })


def build(tmp_path, command):
    configure(tmp_path)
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


def signed_post(client, fields, endpoint="voice"):
    path = f"/webhooks/signalwire/{endpoint}"
    payload = urllib.parse.urlencode(fields)
    canonical = "https://qa.invalid" + path + "".join(k + fields[k] for k in sorted(fields))
    digest = hmac.new(SIGNING_KEY.encode(), canonical.encode(), hashlib.sha1).digest()
    signature = base64.b64encode(digest).decode()
    return client.post(path, content=payload, headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "X-SignalWire-Signature": signature,
    })


def run():
    server, state, command = start_redis()
    try:
        with tempfile.TemporaryDirectory() as directory:
            module, world, service = build(Path(directory), command)
            client = TestClient(module.app, base_url="https://qa.invalid")
            with client:
                command(["SET", module.db.SCHEDULER_KEY, "1", "EX", "180"])

                a = signed_post(client, {"CallSid": "CA-routing-0001",
                                         "From": "+12025550177", "To": DID_A})
                assert a.status_code == 200, a.text
                said = ElementTree.fromstring(a.text).findtext("Gather/Say")
                assert said and "Business A" in said, said
                assert "Business B" not in said
                assert module.db.get_call("CA-routing-0001")["tenant_id"] == world["a"]["tenant"].id

                # The platform admits one live call at a time, so end A first.
                ended = signed_post(client, {"CallSid": "CA-routing-0001", "CallStatus": "completed",
                                             "CallDuration": "20"}, endpoint="status")
                assert ended.status_code == 200, ended.text

                b = signed_post(client, {"CallSid": "CA-routing-0002",
                                         "From": "+12025550177", "To": DID_B})
                assert b.status_code == 200, b.text
                said_b = ElementTree.fromstring(b.text).findtext("Gather/Say")
                assert said_b and "Business B" in said_b, said_b
                assert "Business A" not in said_b
                assert module.db.get_call("CA-routing-0002")["tenant_id"] == world["b"]["tenant"].id

                unknown = signed_post(client, {"CallSid": "CA-routing-0003",
                                               "From": "+12025550177",
                                               "To": "+15195559999"})
                assert unknown.status_code == 200
                assert "not in service" in unknown.text
                assert "Business" not in unknown.text
                assert module.db.get_call("CA-routing-0003") is None

                operator = PlatformOperator(operator_id="ops")
                service.suspend_tenant(operator, world["a"]["tenant"].id)
                suspended = signed_post(client, {"CallSid": "CA-routing-0004",
                                                 "From": "+12025550177", "To": DID_A})
                assert suspended.status_code == 200
                assert "not in service" in suspended.text
                assert module.db.get_call("CA-routing-0004") is None

            import config as config_module
            importlib.reload(config_module)
    finally:
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()
    print("PASS: calls are answered as the tenant that owns the dialed number")


if __name__ == "__main__":
    run()
