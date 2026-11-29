"""Login throttling that reserves an attempt atomically, before the password check.

The previous design checked admission and recorded failures as two separate steps:
`blocked_for()` peeked at the counters, the password was verified, and only then was
`record_failure()` called. N concurrent requests could therefore all pass the check
before any of them recorded a failure, exceeding the limit by however many requests
arrived at once. Because password verification (PBKDF2, 210k iterations) is the
expensive part, that also made it a CPU amplification lever.

The fix is to reserve before verifying:

    reservation = throttle.reserve(email, ip)   # one atomic check-and-increment
    if reservation.wait: -> 429, no password work, nothing incremented
    verify password
    throttle.release(reservation)               # success: give the attempt back

An attempt counts against the limit from the moment it is reserved, so concurrent
requests cannot all slip in. A successful sign-in refunds its own attempt, so a
correct password never counts toward the limit.

Two backends share one interface. Memory is per process (correct for a single
container). Redis is shared across containers and survives restarts, and both its
reservation and its refund are single Lua scripts, so check-and-increment cannot
interleave and a refund cannot race a fresh increment.
"""

import hashlib
import threading
import time


def _digest(value):
    return hashlib.sha256((value or "").strip().lower().encode("utf-8")).hexdigest()[:24]


class Reservation:
    """The outcome of an attempt reservation.

    wait is seconds the caller must wait, or 0 to proceed. keys holds the counters
    this attempt incremented, so a successful sign-in can refund exactly those.
    """

    __slots__ = ("wait", "email_key", "ip_key", "keys")

    def __init__(self, wait=0, email_key=None, ip_key=None, keys=()):
        self.wait = wait
        self.email_key = email_key
        self.ip_key = ip_key
        self.keys = tuple(k for k in (keys or ()) if k)

    @property
    def allowed(self):
        return self.wait == 0

    def __bool__(self):
        return self.wait == 0


class MemoryBackend:
    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._counts = {}

    def _bump(self, key, window):
        """Increment under the lock. Returns (count, ttl)."""
        now = self._clock()
        count, expires = self._counts.get(key, (0, 0))
        if expires <= now:
            count, expires = 0, now + window
        count += 1
        self._counts[key] = (count, expires)
        if len(self._counts) > 20000:
            for stale in [k for k, (_, e) in self._counts.items() if e <= now]:
                self._counts.pop(stale, None)
        return count, max(1, int(expires - now))

    def _peek(self, key):
        now = self._clock()
        count, expires = self._counts.get(key, (0, 0))
        if expires <= now:
            return 0, 0
        return count, max(1, int(expires - now))

    def reserve(self, email_key, ip_key, max_email, max_ip, window):
        """Check both limits and increment both as one critical section.

        Returns (wait, incremented_keys). When either limit is already reached
        nothing is incremented, so a locked-out caller cannot extend its own lockout
        by hammering the endpoint.
        """
        with self._lock:
            wait = 0
            email_count, email_ttl = self._peek(email_key)
            if email_count >= max_email:
                wait = max(wait, email_ttl)
            if ip_key:
                ip_count, ip_ttl = self._peek(ip_key)
                if ip_count >= max_ip:
                    wait = max(wait, ip_ttl)
            if wait:
                return wait, ()
            keys = [email_key]
            self._bump(email_key, window)
            if ip_key:
                keys.append(ip_key)
                self._bump(ip_key, window)
            return 0, tuple(keys)

    def refund(self, keys):
        """Give back exactly the attempts a reservation took, never below zero."""
        with self._lock:
            refunded = 0
            for key in keys or ():
                count, expires = self._counts.get(key, (0, 0))
                if expires <= self._clock() or count <= 0:
                    continue
                if count <= 1:
                    self._counts.pop(key, None)
                else:
                    self._counts[key] = (count - 1, expires)
                refunded += 1
            return refunded

    # Direct helpers, kept for parity with the redis backend and for unit tests.
    def incr(self, key, window):
        with self._lock:
            return self._bump(key, window)

    def peek(self, key):
        with self._lock:
            return self._peek(key)

    def clear(self, key):
        with self._lock:
            self._counts.pop(key, None)


# Read both counters, decide, and only then increment, in one atomic step. Two
# simultaneous requests therefore cannot both observe a count below the limit.
_RESERVE_SCRIPT = """
local max_email = tonumber(ARGV[1])
local max_ip = tonumber(ARGV[2])
local window = tonumber(ARGV[3])
local ip_key = ARGV[4]

local email_count = tonumber(redis.call('GET', KEYS[1]) or '0')
local email_ttl = redis.call('TTL', KEYS[1])
local ip_count = 0
local ip_ttl = 0
if ip_key ~= '' then
  ip_count = tonumber(redis.call('GET', KEYS[2]) or '0')
  ip_ttl = redis.call('TTL', KEYS[2])
end

local wait = 0
if email_count >= max_email and email_ttl > wait then wait = email_ttl end
if ip_key ~= '' and ip_count >= max_ip and ip_ttl > wait then wait = ip_ttl end
if wait > 0 then
  if wait < 1 then wait = 1 end
  return {0, 0, wait}
end

local function bump(key)
  local c = redis.call('INCR', key)
  if c == 1 then redis.call('EXPIRE', key, window) end
  return c
end
bump(KEYS[1])
if ip_key ~= '' then bump(KEYS[2]) end
return {1, 1, 0}
"""

_REFUND_SCRIPT = """
local refunded = 0
for i = 1, #KEYS do
  local current = tonumber(redis.call('GET', KEYS[i]) or '0')
  if current > 0 then
    local next_value = redis.call('DECR', KEYS[i])
    if next_value <= 0 then redis.call('DEL', KEYS[i]) end
    refunded = refunded + 1
  end
end
return refunded
"""


class RedisBackend:
    def __init__(self, client):
        self.client = client

    def reserve(self, email_key, ip_key, max_email, max_ip, window):
        keys = [email_key, ip_key] if ip_key else [email_key]
        result = self.client.eval(
            _RESERVE_SCRIPT, keys, [int(max_email), int(max_ip), int(window), ip_key or ""])
        values = list(result or [0, 0, 1])
        while len(values) < 3:
            values.append(0)
        allowed, _ip_marked, wait = values[0], values[1], values[2]
        if int(allowed or 0) != 1:
            return max(1, int(wait or 1)), ()
        return 0, tuple(keys)

    def refund(self, keys):
        ordered = [key for key in (keys or ()) if key]
        if not ordered:
            return 0
        return int(self.client.eval(_REFUND_SCRIPT, ordered, []) or 0)

    def incr(self, key, window):
        count, ttl = self.client.eval(
            "local c = redis.call('INCR', KEYS[1]); "
            "if c == 1 then redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1])) end; "
            "return {c, redis.call('TTL', KEYS[1])}",
            [key], [int(window)])
        return int(count), max(1, int(ttl))

    def peek(self, key):
        raw = self.client.get(key)
        if not raw:
            return 0, 0
        ttl = self.client.ttl(key)
        return int(raw), max(1, int(ttl or 1))

    def clear(self, key):
        self.client.delete(key)


class LoginThrottle:
    def __init__(self, backend, max_per_email=8, max_per_ip=30, window_seconds=900):
        self.backend = backend
        self.max_per_email = max_per_email
        self.max_per_ip = max_per_ip
        self.window = window_seconds

    @staticmethod
    def _email_key(email):
        return "apex:login_fail:email:" + _digest(email)

    @staticmethod
    def _ip_key(ip):
        return "apex:login_fail:ip:" + _digest(ip)

    def reserve(self, email, ip):
        """Atomically claim one attempt against both limits.

        Call this BEFORE verifying the password. A non-zero wait means the caller is
        limited: do no password work and increment nothing. A zero wait means one
        attempt has been counted for this email and address; call release() if
        authentication then succeeds.
        """
        email_key = self._email_key(email)
        ip_key = self._ip_key(ip) if ip else None
        wait, keys = self.backend.reserve(
            email_key, ip_key, self.max_per_email, self.max_per_ip, self.window)
        return Reservation(wait=wait, email_key=email_key, ip_key=ip_key, keys=keys)

    def release(self, reservation):
        """Refund a reserved attempt after a successful sign-in."""
        if reservation is not None and reservation.allowed:
            self.backend.refund(reservation.keys)

    def blocked_for(self, email, ip):
        """Seconds the caller must wait, or 0. Read-only; does not reserve."""
        wait = 0
        count, ttl = self.backend.peek(self._email_key(email))
        if count >= self.max_per_email:
            wait = max(wait, ttl)
        if ip:
            count, ttl = self.backend.peek(self._ip_key(ip))
            if count >= self.max_per_ip:
                wait = max(wait, ttl)
        return wait

    def record_failure(self, email, ip):
        """Record a failure without reserving. Prefer reserve() before the check."""
        self.backend.incr(self._email_key(email), self.window)
        if ip:
            self.backend.incr(self._ip_key(ip), self.window)

    def record_success(self, email):
        self.backend.clear(self._email_key(email))
