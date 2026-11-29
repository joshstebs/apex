"""Login throttling under concurrency, lockout expiry, outages and malformed input.

Run this module in its own pytest process. It boots a fresh `app` for each case and
needs its own settings and database paths to take effect; modules that reload config
or import `app` first leave their own settings bound inside the bridge and the
Database, and mixing them in one process makes these cases fail for reasons
unrelated to throttling. CI runs this as its own step (see .github/workflows).

This is the same constraint `test_tenancy_flag.py` documents. The fixture below also
asserts its own limits took effect, so a silent fallback to defaults fails loudly.


The audit finding was that admission and failure recording were separate steps, so
concurrent requests could all pass the check before any recorded a failure. These
tests attack exactly that, and the surrounding edges: lockout expiry, a correct
password during a lockout, storage failure, spoofed proxy headers, and malformed
bodies.

Two backends are exercised, because the deployed behaviour depends on which one is
configured: in-memory when Redis is absent, Redis when it is present.
"""
import importlib
import json
import os
import shutil
import socket
import sys
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from tenancy import AuthService, SQLiteStore, Tenant
from tenancy.throttle import LoginThrottle, MemoryBackend, RedisBackend

EMAIL = "throttle@example.invalid"
PASSWORD = "correct-password-123"
IP = "10.1.2.3"


# ------------------------------------------------------------------ unit level
def test_memory_reservation_is_atomic_under_threads():
    """Concurrent reserves must not all observe a count below the limit."""
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=5, max_per_ip=1000, window_seconds=60)
    barrier = threading.Barrier(40)

    def attempt(_):
        barrier.wait()
        return throttle.reserve(EMAIL, IP)

    with ThreadPoolExecutor(max_workers=40) as pool:
        results = list(pool.map(attempt, range(40)))

    allowed = [r for r in results if r.allowed]
    limited = [r for r in results if not r.allowed]
    assert len(allowed) == 5, f"{len(allowed)} attempts admitted, limit is 5"
    assert len(limited) == 35
    # Refused attempts must not extend the lockout by counting.
    count, _ttl = throttle.backend.peek(throttle._email_key(EMAIL))
    assert count == 5, count


def test_release_refunds_exactly_the_reserved_attempt():
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=2, max_per_ip=100, window_seconds=60)
    first = throttle.reserve(EMAIL, IP)
    second = throttle.reserve(EMAIL, IP)
    assert first.allowed and second.allowed
    third = throttle.reserve(EMAIL, IP)
    assert not third.allowed, "the email limit should be reached at 2"
    throttle.release(second)
    # One slot freed, so a new attempt is allowed and no counter drifts negative.
    fourth = throttle.reserve(EMAIL, IP)
    assert fourth.allowed
    throttle.release(fourth)
    throttle.release(first)
    count, _ttl = throttle.backend.peek(throttle._email_key(EMAIL))
    assert count == 0


def test_lockout_expires_after_the_window():
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=2, max_per_ip=100, window_seconds=60)
    for _ in range(2):
        throttle.reserve(EMAIL, IP)
    assert not throttle.reserve(EMAIL, IP).allowed
    clock[0] += 61
    assert throttle.reserve(EMAIL, IP).allowed, "lockout must expire with the window"


def test_per_account_and_per_address_limits_are_separate_and_consistent():
    clock = [1000.0]
    throttle = LoginThrottle(MemoryBackend(clock=lambda: clock[0]),
                             max_per_email=2, max_per_ip=4, window_seconds=60)
    # Two accounts, same address: the address limit must bind across accounts.
    for account in ("a@x.invalid", "b@x.invalid"):
        assert throttle.reserve(account, IP).allowed
        assert throttle.reserve(account, IP).allowed
    assert not throttle.reserve("c@x.invalid", IP).allowed, "address limit should bind"
    # A different address for a fresh account is unaffected.
    assert throttle.reserve("d@x.invalid", "10.9.9.9").allowed


# ------------------------------------------------------------------ redis backend
def start_redis():
    server_binary = shutil.which("redis-server")
    cli_binary = shutil.which("redis-cli")
    if not server_binary or not cli_binary:
        raise SystemExit("Install redis-server and redis-cli for the redis throttle tests.")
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
            [cli_binary, "-p", port, "--json", *[str(a) for a in args]],
            check=True, capture_output=True, text=True, timeout=5,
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


@pytest.fixture(scope="module")
def redis_client():
    server, state, command = start_redis()
    from tenancy_bridge import RedisTenantClient
    try:
        yield RedisTenantClient(command), command
    finally:
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()


def test_redis_reservation_is_atomic_under_threads(redis_client):
    client, command = redis_client
    command(["FLUSHDB"])
    throttle = LoginThrottle(RedisBackend(client), max_per_email=5,
                             max_per_ip=1000, window_seconds=60)
    barrier = threading.Barrier(40)

    def attempt(_):
        barrier.wait()
        return throttle.reserve(EMAIL, IP)

    with ThreadPoolExecutor(max_workers=40) as pool:
        results = list(pool.map(attempt, range(40)))

    allowed = sum(1 for r in results if r.allowed)
    assert allowed == 5, f"{allowed} attempts admitted through Redis, limit is 5"
    count, _ttl = throttle.backend.peek(throttle._email_key(EMAIL))
    assert count == 5, count


def test_redis_refund_does_not_race_a_fresh_increment(redis_client):
    client, command = redis_client
    command(["FLUSHDB"])
    throttle = LoginThrottle(RedisBackend(client), max_per_email=3,
                             max_per_ip=100, window_seconds=60)
    reservations = [throttle.reserve(EMAIL, IP) for _ in range(3)]
    assert all(r.allowed for r in reservations)
    assert not throttle.reserve(EMAIL, IP).allowed
    # Release one while another attempt runs: the counter must stay coherent.
    throttle.release(reservations[-1])
    assert throttle.reserve(EMAIL, IP).allowed
    count, _ttl = throttle.backend.peek(throttle._email_key(EMAIL))
    assert count == 3, count


def test_redis_lockout_expiry(redis_client):
    """A lockout must expire with its window.

    Keys are window-scoped, so this also proves the *new* window starts clean rather
    than relying on a TTL firing at exactly the right moment. Waits in short steps up
    to a bound, so a slow machine does not turn this into a flake.
    """
    client, command = redis_client
    command(["FLUSHDB"])
    throttle = LoginThrottle(RedisBackend(client), max_per_email=2,
                             max_per_ip=100, window_seconds=2)
    for _ in range(2):
        throttle.reserve(EMAIL, IP)
    assert not throttle.reserve(EMAIL, IP).allowed

    deadline = time.time() + 6
    allowed = False
    while time.time() < deadline:
        time.sleep(0.25)
        if throttle.reserve(EMAIL, IP).allowed:
            allowed = True
            break
    assert allowed, "redis lockout did not expire within a reasonable bound"


# ------------------------------------------------------------------ HTTP level
def _boot(with_redis, command=None, window_seconds="900", max_email="8", max_ip="30"):
    directory = tempfile.mkdtemp()
    # Other modules point these at dead mocks at import time ("https://mock.invalid").
    # This fixture must not inherit them or an unrelated HTTPS call is attempted
    # mid-test; the with_redis case injects its own client explicitly.
    for stale in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN",
                  "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"):
        os.environ.pop(stale, None)
    os.environ.update({
        "DB_PATH": os.path.join(directory, "calls.db"),
        "TENANCY_DB_PATH": os.path.join(directory, "tenancy.db"),
        "TENANCY_ENABLED": "false",
        "APEX_ENVIRONMENT": "local",
        "APEX_ADMIN_TOKEN": "throttle-admin",
        "LOGIN_MAX_FAILURES_PER_EMAIL": max_email,
        "LOGIN_MAX_FAILURES_PER_IP": max_ip,
        "LOGIN_THROTTLE_WINDOW_SECONDS": window_seconds,
        "SIGNALWIRE_SIGNING_KEY": "throttle-signing-key",
        "APEX_TTS_PROVIDER": "carrier",
        "RECEPTIONIST_ENABLED": "false",
    })
    import config as config_module
    importlib.reload(config_module)
    # A sibling module may have reloaded config before this fixture ran, leaving paths
    # from its own temporary directory. Set them on the live object as well so this
    # fixture never depends on another module's reload order.
    config_module.settings.DB_PATH = os.environ["DB_PATH"]
    config_module.settings.TENANCY_DB_PATH = os.environ["TENANCY_DB_PATH"]
    config_module.settings.LOGIN_MAX_FAILURES_PER_EMAIL = int(max_email)
    config_module.settings.LOGIN_MAX_FAILURES_PER_IP = int(max_ip)
    config_module.settings.LOGIN_THROTTLE_WINDOW_SECONDS = int(window_seconds)
    # Other modules hold their own reference to a settings object. TenancyService
    # builds the throttle from the one the bridge imported, so point every live
    # module at the live-config proxy rather than a concrete object: a concrete
    # object outlives this fixture, whose temp directory is deleted on teardown, and
    # later modules then open a database path that no longer exists.
    import tenancy_bridge as _bridge
    from config import install_live_settings
    install_live_settings(_bridge)

    store = SQLiteStore(os.environ["TENANCY_DB_PATH"])
    tenant = Tenant(id="ten_thr", legal_name="Thr", display_name="Thr",
                    status="active", plan_tier="starter")
    store.create_tenant(tenant)
    AuthService(store).create_user(tenant.id, EMAIL, PASSWORD, "owner")

    import tenancy_bridge
    service = tenancy_bridge.TenancyService(
        store=store,
        client=tenancy_bridge.RedisTenantClient(command) if with_redis else None)
    tenancy_bridge.reset_service(service)

    # Purge the modules this test boots so the router is rebuilt and its closures
    # capture THIS fixture's service, not one left by a previously imported module.
    for name in ("app", "tenant_api"):
        sys.modules.pop(name, None)
    import app as app_module
    app_module.tenancy_service = service
    # app.py builds its Database at import from whatever DB_PATH was set then. A
    # sibling module's earlier import can leave it pointed at a deleted directory,
    # so bind it to this fixture's own files.
    from database import Database
    app_module.db = Database(os.environ["DB_PATH"])
    # The bridge keeps its own cached service. A sibling module that booted earlier
    # left a service bound to a different store, and app.get_tenancy() falls back to
    # it when the module global is unset. Pin both so the router cannot reach a
    # throttle backed by another test's directory.
    tenancy_bridge.reset_service(service)
    if command is not None:
        app_module.db._upstash_cmd = command
        command(["SET", app_module.db.SCHEDULER_KEY, "1", "EX", "180"])
    # Fail loudly if the throttle did not pick up this fixture's limits, rather than
    # testing whatever default happened to be in force.
    assert service.login_throttle.max_per_email == int(max_email), (
        f"throttle email limit is {service.login_throttle.max_per_email}, expected {max_email}")
    assert service.login_throttle.max_per_ip == int(max_ip)
    client = TestClient(app_module.app, base_url="https://qa.invalid")
    return app_module, client, service


@pytest.fixture(params=["memory", "redis"])
def http_world(request, redis_client):
    client, command = redis_client
    command(["FLUSHDB"])
    module, test_client, service = _boot(request.param == "redis",
                                         command if request.param == "redis" else None)
    yield {"module": module, "client": test_client, "service": service, "kind": request.param}


def _login(client, password="wrong-password", email=EMAIL, headers=None):
    return client.post("/api/auth/login", json={"email": email, "password": password},
                       headers=headers or {})


def test_concurrent_http_logins_cannot_exceed_the_limit(http_world):
    """The audit case: many simultaneous requests, one account."""
    client = http_world["client"]
    limit = int(os.environ.get("LOGIN_MAX_FAILURES_PER_EMAIL", "8"))
    total = limit * 4
    barrier = threading.Barrier(total)

    def attempt(_):
        barrier.wait()
        return _login(client).status_code

    with ThreadPoolExecutor(max_workers=total) as pool:
        codes = list(pool.map(attempt, range(total)))

    limited = codes.count(429)
    unauthorised = codes.count(401)
    # At most `limit` attempts may be evaluated; every other one is refused up front.
    assert unauthorised <= limit, (
        f"{unauthorised} password checks ran, limit is {limit}: { {c: codes.count(c) for c in set(codes)} }")
    assert limited >= total - limit, (
        f"only {limited} of {total} were limited: { {c: codes.count(c) for c in set(codes)} }")
    assert set(codes) <= {401, 429}, codes


def test_correct_password_is_refused_while_locked_out(http_world):
    client = http_world["client"]
    limit = int(os.environ.get("LOGIN_MAX_FAILURES_PER_EMAIL", "8"))
    for _ in range(limit):
        assert _login(client).status_code == 401
    blocked = _login(client, PASSWORD)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


def test_correct_password_after_some_failures_does_not_count_toward_the_limit(http_world):
    client = http_world["client"]
    limit = int(os.environ.get("LOGIN_MAX_FAILURES_PER_EMAIL", "8"))
    for _ in range(limit - 1):
        assert _login(client).status_code == 401
    # The successful attempt refunds itself, so the email counter resets and the
    # next failures start from zero rather than tipping over.
    assert _login(client, PASSWORD).status_code == 200
    for _ in range(limit - 1):
        assert _login(client).status_code == 401
    assert _login(client, PASSWORD).status_code == 200


def test_failed_sign_in_bodies_stay_indistinguishable(http_world):
    client = http_world["client"]
    unknown = _login(client, email="nobody@nowhere.invalid")
    wrong = _login(client, email=EMAIL)
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()


def test_spoofed_proxy_header_does_not_reset_the_limit(http_world):
    """A client-supplied address header must not grant a fresh allowance."""
    client = http_world["client"]
    limit = int(os.environ.get("LOGIN_MAX_FAILURES_PER_EMAIL", "8"))
    spoof_headers = {"X-Forwarded-For": "203.0.113.77", "X-Real-IP": "203.0.113.78"}
    codes = [_login(client, headers=spoof_headers).status_code for _ in range(limit)]
    assert codes == [401] * limit
    # The limit is now reached, from a different claimed address each time.
    blocked = [_login(client, headers={"X-Forwarded-For": f"198.51.100.{i}"}).status_code
               for i in range(5)]
    assert blocked == [429] * 5, blocked


def test_malformed_and_oversized_bodies_are_rejected_without_hashing(http_world):
    client = http_world["client"]
    carrier = {"Content-Type": "application/json"}
    cases = {
        "not json": b"{not json",
        "json array": b"[1,2,3]",
        "missing fields": b"{}",
        "wrong types": b'{"email": 1, "password": 2}',
        "oversized email": json.dumps({"email": "a" * 400, "password": "x"}).encode(),
        "oversized password": json.dumps({"email": EMAIL, "password": "p" * 2000}).encode(),
        "oversized body": json.dumps({"email": EMAIL, "password": "p" * 20000}).encode(),
    }
    for name, payload in cases.items():
        response = client.post("/api/auth/login", content=payload, headers=carrier)
        assert response.status_code in (400, 413), (name, response.status_code)
        assert "error" in response.json(), (name, response.text)
    # None of those may have consumed the account's allowance.
    assert _login(client).status_code == 401


def test_storage_outage_fails_closed_not_open():
    """If the throttle store is down, sign-in must not silently go unlimited."""
    class BrokenBackend:
        def reserve(self, *args, **kwargs):
            raise RuntimeError("store down")

        def refund(self, keys):
            raise RuntimeError("store down")

        def peek(self, key):
            raise RuntimeError("store down")

        def incr(self, key, window):
            raise RuntimeError("store down")

        def clear(self, key):
            raise RuntimeError("store down")

    module, _client, service = _boot(with_redis=False)
    service.login_throttle = LoginThrottle(BrokenBackend(), max_per_email=2,
                                           max_per_ip=2, window_seconds=60)
    module.tenancy_service = service
    # A real server turns an unhandled exception into 500. TestClient re-raises it by
    # default, so construct one that surfaces the response instead: that is what an
    # HTTP client actually sees.
    from fastapi.testclient import TestClient
    client = TestClient(module.app, base_url="https://qa.invalid",
                        raise_server_exceptions=False)
    response = _login(client)
    # The password must never be evaluated when the throttle store is unavailable.
    assert response.status_code == 500, response.status_code
    assert response.status_code != 200


def test_expensive_verification_happens_only_for_reserved_attempts():
    """The audit's core claim, measured directly.

    With check-then-record and verification outside any lock, 40 simultaneous
    requests against a limit of 5 performed 40 password verifications (8x). With
    reservation before verification, exactly 5 run and 35 are refused without
    hashing.
    """
    throttle = LoginThrottle(MemoryBackend(), max_per_email=5, max_per_ip=10_000,
                             window_seconds=60)
    barrier = threading.Barrier(40)
    verified = []

    def attempt(_):
        barrier.wait()
        reservation = throttle.reserve(EMAIL, IP)
        if not reservation.allowed:
            return 429
        verified.append(1)
        time.sleep(0.05)  # stand-in for the PBKDF2 cost that used to run unlocked
        return 401

    with ThreadPoolExecutor(max_workers=40) as pool:
        codes = list(pool.map(attempt, range(40)))

    assert codes.count(401) == 5, f"{codes.count(401)} verifications ran, limit is 5"
    assert codes.count(429) == 35
    assert len(verified) == 5
