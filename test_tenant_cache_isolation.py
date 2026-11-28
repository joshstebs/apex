"""Tenant isolation for cache and clip namespaces, including purge on delete.

Deterministic TTS clip ids are derived from spoken text, so two tenants saying
the same sentence would otherwise share one cached clip and one audio object.
Every clip, call-state and budget key must therefore be tenant scoped, and
deleting a tenant must remove all of them.

Runs against a real redis-server through the same REST-shaped adapter the
backend uses.
"""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time

from tenancy import SQLiteStore, Tenant, TenantConfig, PhoneMapping
from tenancy.routing import (
    TenantKeySpace, clip_audio_key, clip_key, clip_text_key, message_index_key,
    purge_tenant_keys, recent_calls_key,
)
from tenancy.errors import NotFound
from tenancy_fixtures import build_two_tenants, DID_A, DID_B
import tenancy_bridge as bridge


def start_redis():
    server_binary = shutil.which("redis-server")
    cli_binary = shutil.which("redis-cli")
    if not server_binary or not cli_binary:
        raise SystemExit("Install redis-server and redis-cli to run the tenant cache test.")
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
        if not result.stdout.strip():
            return None
        return json.loads(result.stdout)

    for _ in range(60):
        try:
            if command(["PING"]) == "PONG":
                break
        except subprocess.CalledProcessError:
            time.sleep(0.05)
    else:
        raise RuntimeError("Isolated Redis failed to start")
    return server, state, command


def run():
    server, state, command = start_redis()
    try:
        store = SQLiteStore(":memory:")
        world = build_two_tenants(store)
        alpha = world["a"]["tenant"]
        beta = world["b"]["tenant"]

        # Clip ids are deterministic from the spoken text, so the same sentence
        # in two tenants must not collide.
        same_text = "Thank you for calling. How can I help?"
        import hashlib
        clip_id = "clip_" + hashlib.sha256(f"voice\n{same_text}".encode()).hexdigest()[:32]
        assert clip_key(alpha.id, clip_id) != clip_key(beta.id, clip_id)
        assert clip_audio_key(alpha.id, clip_id) != clip_audio_key(beta.id, clip_id)
        assert clip_text_key(alpha.id, clip_id) != clip_text_key(beta.id, clip_id)
        assert message_index_key(alpha.id) != message_index_key(beta.id)
        assert recent_calls_key(alpha.id) != recent_calls_key(beta.id)

        client = bridge.RedisTenantClient(command)
        svc = bridge.TenancyService(store=store, client=client)

        # Store the same clip under both tenants with different audio.
        for tenant, audio in ((alpha, "ALPHA-AUDIO"), (beta, "BETA-AUDIO")):
            command(["SET", clip_key(tenant.id, clip_id), json.dumps({"text": same_text})])
            command(["SET", clip_text_key(tenant.id, clip_id), same_text])
            command(["SET", clip_audio_key(tenant.id, clip_id), audio])

        assert command(["GET", clip_audio_key(alpha.id, clip_id)]) == "ALPHA-AUDIO"
        assert command(["GET", clip_audio_key(beta.id, clip_id)]) == "BETA-AUDIO"

        # Config cache is per tenant.
        svc._load_config(alpha.id)
        assert command(["EXISTS", f"apex:t:{alpha.id}:config"]) == 1
        assert command(["EXISTS", f"apex:t:{beta.id}:config"]) == 0

        # Add call state, a budget entry and a message index for alpha only.
        for key, value in (
            (f"apex:t:{alpha.id}:call:call_a1", "active"),
            (f"apex:t:{alpha.id}:acct:202611", "1.25"),
            (f"apex:t:{alpha.id}:active_call_lock", "call_a1"),
        ):
            command(["SET", key, value])
        command(["ZADD", message_index_key(alpha.id), "1700000000", "call_a1"])

        # Deleting beta must not touch alpha.
        from tenancy import PlatformOperator
        operator = PlatformOperator(operator_id="ops-test")
        svc.delete_tenant(operator, beta.id)
        assert store.get_tenant(beta.id) is None
        assert command(["GET", clip_audio_key(beta.id, clip_id)]) is None
        assert command(["GET", clip_audio_key(alpha.id, clip_id)]) == "ALPHA-AUDIO"
        assert command(["GET", f"apex:t:{alpha.id}:acct:202611"]) == "1.25"
        assert store.get_tenant(alpha.id) is not None

        # Deleting alpha purges every key it owned and leaves nothing behind.
        result = svc.delete_tenant(operator, alpha.id)
        assert result["redis_keys_purged"] >= 6, result
        leftovers = command(["KEYS", f"apex:t:{alpha.id}:*"])
        assert not leftovers, leftovers
        assert command(["GET", clip_audio_key(alpha.id, clip_id)]) is None
        # A deleted tenant can no longer resolve its number.
        try:
            svc.resolve_call(DID_A)
        except NotFound:
            pass
        except Exception as exc:
            assert exc.code == "number_not_in_service", exc
        else:
            raise AssertionError("a deleted tenant must not resolve")

        # purge_tenant_keys refuses to reach another tenant's keys.
        command(["SET", "apex:t:ten_gamma:x", "1"])
        command(["SET", f"apex:t:{alpha.id}:acct:202611", "9"])
        purge_tenant_keys(client, alpha.id)
        assert command(["GET", "apex:t:ten_gamma:x"]) == "1"
        assert command(["GET", f"apex:t:{alpha.id}:acct:202611"]) is None
    finally:
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()
    print("PASS: clip, cache and call keys are tenant scoped and a delete purges them all")


if __name__ == "__main__":
    run()
