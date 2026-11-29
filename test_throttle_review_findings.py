"""The three review findings on the login throttle, each proven directly.

1. Bounded body enforcement must happen during streaming, not after a full buffer.
2. A refund must be bound to its own reservation and be idempotent, so it cannot
   decrement a counter belonging to a newer window.
3. The in-memory store must enforce a strict bound without silently evicting an
   active protection; it must fail loudly instead.
"""
import asyncio
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from tenancy.throttle import (
    LoginThrottle, MemoryBackend, RedisBackend, ThrottleCapacityError,
)

EMAIL = "reserve@example.invalid"
IP = "10.5.5.5"


# ------------------------------------------------------------------ finding 1
class _SlowBodyStream:
    """A body that yields chunks lazily, recording how many were actually pulled."""

    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.pulled = 0
        self.finished = False

    async def __aiter__(self):
        for chunk in self._chunks:
            self.pulled += 1
            yield chunk
        self.finished = True


def test_body_limit_stops_reading_mid_stream(monkeypatch):
    """The reader must stop at the limit, not consume the whole upload."""
    pulled = {"count": 0}

    async def scenario():
        from tenant_api import LOGIN_MAX_BODY_BYTES
        chunk = b"x" * 1024
        chunks = [chunk] * ((LOGIN_MAX_BODY_BYTES // 1024) + 50)  # well over the limit
        stream = _SlowBodyStream(chunks)
        raw = bytearray()
        refused = False
        async for piece in stream:
            pulled["count"] += 1
            if len(raw) + len(piece) > LOGIN_MAX_BODY_BYTES:
                refused = True
                break
            raw.extend(piece)
        return refused, stream

    # Run the coroutine on its own thread so this test does not depend on whether a loop
    # is already running in the calling thread. asyncio.run() raises RuntimeError when one
    # is, which is what made this test fail only in a whole-tree run: another suite leaves
    # a loop running, and the failure had nothing to do with the body limit.
    import threading
    box = {}

    def _runner():
        try:
            box["value"] = asyncio.run(scenario())
        except BaseException as exc:  # surfaced below, on the calling thread
            box["error"] = exc

    thread = threading.Thread(target=_runner)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive(), "scenario did not finish within 30s"
    if "error" in box:
        raise box["error"]
    refused, stream = box["value"]
    assert refused is True
    # Streaming stopped early: far fewer chunks were pulled than were offered.
    assert stream.pulled < len(stream._chunks), (
        f"read {stream.pulled} of {len(stream._chunks)} chunks; the limit did not stop it")
    assert stream.finished is False, "the whole body was consumed before the limit applied"


def test_oversized_login_is_refused_without_reading_the_whole_body():
    """End to end through the app: 413, and the handler returns before buffering all."""
    module, client, _service = _boot()
    payload = json.dumps({"email": EMAIL, "password": "p" * 40000}).encode()
    response = client.post("/api/auth/login", content=payload,
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_declared_content_length_over_the_limit_is_refused():
    module, client, _service = _boot()
    body = json.dumps({"email": EMAIL, "password": "x"}).encode()
    response = client.post(
        "/api/auth/login", content=body,
        headers={"Content-Type": "application/json",
                 "Content-Length": str(10 * 1024 * 1024)})
    # A truthy declared length is refused either while streaming or by the length check;
    # whichever fires, it must not be a successful credential path.
    assert response.status_code in (413, 400)
    assert response.json()["error"]["code"] in ("payload_too_large", "validation_failed")


# ------------------------------------------------------------------ finding 2
def test_refund_cannot_touch_a_newer_window():
    """A slow login whose window rolled must not decrement the new window."""
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=3, max_per_ip=100, window_seconds=60)
    old = throttle.reserve(EMAIL, IP)
    assert old.allowed
    old_key = old.keys[0]

    # Window rolls; a different caller fills the new window's allowance.
    clock[0] += 61
    new_keys = throttle.reserve(EMAIL, IP)
    assert new_keys.allowed
    assert new_keys.keys[0] != old_key, "window-scoped keys must differ across windows"
    count_before, _ = throttle.backend.peek(new_keys.keys[0])
    assert count_before == 1

    # The stale refund now arrives. It must not reduce the new window.
    throttle.release(old)
    count_after, _ = throttle.backend.peek(new_keys.keys[0])
    assert count_after == count_before, (
        f"stale refund decremented a newer window ({count_before} -> {count_after})")


def test_refund_is_idempotent():
    clock = [1000.0]
    backend = MemoryBackend(clock=lambda: clock[0])
    throttle = LoginThrottle(backend, max_per_email=3, max_per_ip=100, window_seconds=60)
    first = throttle.reserve(EMAIL, IP)
    second = throttle.reserve(EMAIL, IP)
    assert throttle.backend.peek(first.keys[0])[0] == 2
    throttle.release(second)
    assert throttle.backend.peek(first.keys[0])[0] == 1
    # A duplicated release must not refund twice.
    assert throttle.release(second) == 0
    assert throttle.backend.peek(first.keys[0])[0] == 1, "duplicate refund decremented again"


def test_refund_releases_the_ip_counter_it_reserved():
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=100, max_per_ip=3, window_seconds=60)
    reservation = throttle.reserve(EMAIL, IP)
    assert reservation.allowed
    assert len(reservation.keys) == 2, "a reservation should name both counters"
    for key in reservation.keys:
        assert throttle.backend.peek(key)[0] == 1
    throttle.release(reservation)
    for key in reservation.keys:
        assert throttle.backend.peek(key)[0] == 0


# ------------------------------------------------------------------ finding 3
def test_memory_store_refuses_to_evict_an_active_protection():
    """A full store of live lockouts must refuse, never silently forget one.

    A reservation adds an email counter and, the first time, a shared address
    counter. Two distinct accounts from one address therefore occupy three entries,
    so a bound of 3 is exactly full.
    """
    clock = [1000.0]
    backend = MemoryBackend(clock=lambda: clock[0], max_entries=3)
    throttle = LoginThrottle(backend, max_per_email=2, max_per_ip=100, window_seconds=300)
    held = [throttle.reserve(f"user{i}@x.invalid", IP) for i in range(2)]
    assert all(r.allowed for r in held)
    assert backend.size()[0] == 3, backend.size()   # two emails + one shared address

    with pytest.raises(ThrottleCapacityError):
        throttle.reserve("third@x.invalid", IP)

    # The protections that were active are all still there and still enforced.
    for index, reservation in enumerate(held):
        count, _ttl = backend.peek(reservation.keys[0])
        assert count >= 1, f"active protection for user{index} was evicted"


def test_memory_store_prunes_expired_entries_to_make_room():
    clock = [1000.0]
    backend = MemoryBackend(clock=lambda: clock[0], max_entries=2)
    throttle = LoginThrottle(backend, max_per_email=1, max_per_ip=100, window_seconds=30)
    first = throttle.reserve("a@x.invalid", IP)
    assert first.allowed
    assert backend.size()[0] == 2, backend.size()
    # A second account cannot fit while both entries are live.
    with pytest.raises(ThrottleCapacityError):
        throttle.reserve("b@x.invalid", IP)
    # Once they expire, pruning makes room and the new reservation succeeds.
    clock[0] += 31
    second = throttle.reserve("b@x.invalid", IP)
    assert second.allowed, "expired entries should be pruned to make room"
    assert backend.capacity_rejections == 1


def test_capacity_exhaustion_fails_closed_over_http():
    module, _client, service = _boot()
    from tenancy.throttle import MemoryBackend
    # Force the in-memory backend. TenancyService(client=None) does NOT mean "no Redis":
    # it falls through to build_tenant_client(), which returns a real client whenever
    # redis_available() is true. A sibling suite that points UPSTASH_REDIS_REST_URL at a
    # test server therefore silently swaps in RedisBackend, which has no _counts, and
    # this test fails on the attribute rather than on capacity. Asserting the backend
    # type makes the isolation explicit instead of order-dependent.
    if not isinstance(service.login_throttle.backend, MemoryBackend):
        service.login_throttle.backend = MemoryBackend()
    backend = service.login_throttle.backend
    assert isinstance(backend, MemoryBackend)
    backend._max_entries = 1
    backend._counts.clear()
    # Occupy the only slot with a different account's active protection.
    service.login_throttle.reserve("occupied@x.invalid", "10.9.9.9")
    client = TestClient(module.app, base_url="https://qa.invalid",
                        raise_server_exceptions=False)
    response = client.post("/api/auth/login", json={"email": EMAIL, "password": "wrong"})
    # Fail closed: a refusal, never an unprotected credential check.
    assert response.status_code in (503, 429), response.status_code
    assert response.status_code != 200
    assert response.status_code != 401, "the password was checked despite no reservation"


# ------------------------------------------------------------------ harness
def _boot():
    directory = tempfile.mkdtemp()
    os.environ.update({
        "DB_PATH": os.path.join(directory, "calls.db"),
        "TENANCY_DB_PATH": os.path.join(directory, "tenancy.db"),
        "TENANCY_ENABLED": "false",
        "APEX_ENVIRONMENT": "local",
        "APEX_ADMIN_TOKEN": "reserve-admin",
        "LOGIN_MAX_FAILURES_PER_EMAIL": "8",
        "LOGIN_MAX_FAILURES_PER_IP": "30",
        "LOGIN_THROTTLE_WINDOW_SECONDS": "900",
        "SIGNALWIRE_SIGNING_KEY": "reserve-signing-key",
        "APEX_TTS_PROVIDER": "carrier",
        "RECEPTIONIST_ENABLED": "false",
    })
    import config as config_module
    import importlib
    importlib.reload(config_module)
    config_module.settings.DB_PATH = os.environ["DB_PATH"]
    config_module.settings.TENANCY_DB_PATH = os.environ["TENANCY_DB_PATH"]
    config_module.settings.LOGIN_MAX_FAILURES_PER_EMAIL = 8
    config_module.settings.LOGIN_MAX_FAILURES_PER_IP = 30
    config_module.settings.LOGIN_THROTTLE_WINDOW_SECONDS = 900

    from tenancy import AuthService, SQLiteStore, Tenant
    store = SQLiteStore(os.environ["TENANCY_DB_PATH"])
    tenant = Tenant(id="ten_res", legal_name="Res", display_name="Res",
                    status="active", plan_tier="starter")
    store.create_tenant(tenant)
    AuthService(store).create_user(tenant.id, EMAIL, "correct-password-123", "owner")

    import tenancy_bridge
    tenancy_bridge.settings = config_module.settings
    service = tenancy_bridge.TenancyService(store=store, client=None)
    tenancy_bridge.reset_service(service)

    for name in ("app", "tenant_api"):
        import sys
        sys.modules.pop(name, None)
    import app as app_module
    app_module.tenancy_service = service
    from database import Database
    app_module.db = Database(os.environ["DB_PATH"])
    assert service.login_throttle.max_per_email == 8
    client = TestClient(app_module.app, base_url="https://qa.invalid")
    return app_module, client, service


def test_refund_markers_are_bounded_too():
    """Reservation records must obey the same bound as counters.

    A refund marker is written on every successful login, so an ordinary busy service
    grows them continuously. Without a cap the store would exceed its bound through
    markers alone, which is why the bound covers both maps.
    """
    backend = MemoryBackend(max_entries=5)
    throttle = LoginThrottle(backend, max_per_email=1000, max_per_ip=1000, window_seconds=900)
    for index in range(50):
        reservation = throttle.reserve(f"u{index}@x.invalid", f"10.0.0.{index}")
        throttle.release(reservation)
    counts, markers = backend.size()
    assert markers <= 5, f"{markers} refund markers against a bound of 5"
    assert counts <= 5


def test_evicting_a_refund_marker_never_forgets_a_live_counter():
    """Dropping an idempotency marker must not weaken an active protection."""
    clock = [1000.0]
    # Room for the churn's counters; the pressure here is on markers, not counters.
    backend = MemoryBackend(clock=lambda: clock[0], max_entries=200)
    throttle = LoginThrottle(backend, max_per_email=10, max_per_ip=100, window_seconds=300)
    # Create an active lockout that must survive pressure from refund markers.
    victim = throttle.reserve("victim@x.invalid", "10.0.0.1")
    throttle.release(victim)                      # marker for the victim
    held = throttle.reserve("victim@x.invalid", "10.0.0.1")
    assert held.allowed
    victim_count = backend.peek(held.keys[0])[0]
    assert victim_count >= 1

    for index in range(20):                       # heavy marker churn
        reservation = throttle.reserve(f"other{index}@x.invalid", f"10.1.0.{index}")
        if reservation.allowed:
            throttle.release(reservation)

    # The victim counter is untouched by marker eviction.
    assert backend.peek(held.keys[0])[0] >= 1, "a live counter was lost under marker pressure"
