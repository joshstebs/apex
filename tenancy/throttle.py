"""Login throttling that reserves an attempt atomically, before the password check.

Three properties matter, and each one has a specific failure it prevents.

1. **Atomic reservation.** Checking admission and recording a failure as separate
   steps let N concurrent requests all pass the check before any counted a failure,
   and the expensive password verification ran outside any lock. Measured with 40
   simultaneous requests against a limit of 5: 40 verifications instead of 5.
   `reserve()` therefore claims the attempt in one operation, before verification.

2. **Refunds bound to their own reservation, and idempotent.** A counter key lives for
   one window. If a slow successful login refunded whatever counter happened to exist
   at refund time, and the window had rolled in between, it would decrement a *newer*
   window's count and quietly hand an attacker a fresh allowance. Counters are
   therefore window-scoped and a refund names the exact keys its reservation
   incremented, so it can only touch its own window. A reservation id makes the
   refund idempotent, so a retried or duplicated release cannot decrement twice.

3. **Bounded memory that fails loudly.** The in-memory store is capped. Expired
   entries are pruned first; if it is still full of *active* protections it raises
   instead of evicting them, because evicting an active lockout would silently
   re-admit an attacker. The login path turns that into a fail-closed response.

Two backends share one interface. Memory is per process (correct for a single
container). Redis is shared across containers and survives restarts; every operation
is one Lua script, so nothing interleaves.
"""

import hashlib
import secrets
import threading
import time


def _digest(value):
    return hashlib.sha256((value or "").strip().lower().encode("utf-8")).hexdigest()[:24]


class ThrottleCapacityError(RuntimeError):
    """The throttle store is full of active entries and refuses to evict them.

    Callers must treat this as fail-closed: refusing a login is safe, silently
    forgetting an active lockout is not.
    """


class Reservation:
    """The outcome of an attempt reservation.

    wait is seconds the caller must wait, or 0 to proceed. keys holds the exact,
    window-scoped counters this attempt incremented; reservation_id makes the refund
    idempotent.
    """

    __slots__ = ("wait", "email_key", "ip_key", "keys", "reservation_id")

    def __init__(self, wait=0, email_key=None, ip_key=None, keys=(), reservation_id=None):
        self.wait = wait
        self.email_key = email_key
        self.ip_key = ip_key
        self.keys = tuple(k for k in (keys or ()) if k)
        self.reservation_id = reservation_id

    @property
    def allowed(self):
        return self.wait == 0

    def __bool__(self):
        return self.wait == 0


class MemoryBackend:
    """Per-process counters with a strict, non-silent memory bound."""

    def __init__(self, clock=time.time, max_entries=20000):
        self._clock = clock
        self._lock = threading.Lock()
        self._max_entries = max(1, int(max_entries))
        self._counts = {}
        self._refund_marks = {}
        self.capacity_rejections = 0

    def _prune(self, now):
        for key in [k for k, (_, expires) in self._counts.items() if expires <= now]:
            self._counts.pop(key, None)
        for key in [k for k, expires in self._refund_marks.items() if expires <= now]:
            self._refund_marks.pop(key, None)

    def _make_room(self, now, replacing=False):
        """Keep the store bounded without evicting an active protection.

        Both maps are bounded. Refund markers are the riskier of the two: a marker is
        written on every successful login, so without a cap an ordinary busy service
        would grow them without limit. Markers are only there to make a refund
        idempotent for the life of its window, so when the marker map is full the
        oldest-expiring markers are dropped first. Dropping one costs at most a
        repeated refund being applied twice for that reservation, which can only
        reduce a counter by one extra — never an active lockout being forgotten.
        Counters are never dropped while live; that raises instead.
        """
        if replacing:
            return
        if len(self._counts) >= self._max_entries or len(self._refund_marks) >= self._max_entries:
            self._prune(now)
        if len(self._refund_marks) >= self._max_entries:
            # Evict the markers closest to expiry; they protect the least remaining time.
            for key, _expires in sorted(self._refund_marks.items(), key=lambda item: item[1])[
                    : len(self._refund_marks) - self._max_entries + 1]:
                del self._refund_marks[key]
        if len(self._counts) >= self._max_entries:
            self.capacity_rejections += 1
            raise ThrottleCapacityError("throttle store is full of active entries")

    def _bump(self, key, window, now=None):
        """Increment under the lock. Returns (count, ttl)."""
        now = self._clock() if now is None else now
        count, expires = self._counts.get(key, (0, 0))
        if expires <= now:
            count, expires = 0, now + window
        count += 1
        self._counts[key] = (count, expires)
        return count, max(1, int(expires - now))

    def _peek(self, key, now=None):
        now = self._clock() if now is None else now
        count, expires = self._counts.get(key, (0, 0))
        if expires <= now:
            return 0, 0
        return count, max(1, int(expires - now))

    def reserve(self, email_key, ip_key, max_email, max_ip, window):
        """Check both limits and increment both as one critical section.

        Returns (wait, incremented_keys). When either limit is already reached nothing
        is incremented, so a locked-out caller cannot extend its own lockout by
        hammering the endpoint.
        """
        with self._lock:
            now = self._clock()
            wait = 0
            email_count, email_ttl = self._peek(email_key, now)
            if email_count >= max_email:
                wait = max(wait, email_ttl)
            if ip_key:
                ip_count, ip_ttl = self._peek(ip_key, now)
                if ip_count >= max_ip:
                    wait = max(wait, ip_ttl)
            if wait:
                return wait, ()
            for key in (email_key, ip_key):
                if key and key not in self._counts:
                    self._make_room(now)
            keys = [email_key]
            self._bump(email_key, window, now)
            if ip_key:
                keys.append(ip_key)
                self._bump(ip_key, window, now)
            return 0, tuple(keys)

    def refund(self, keys, reservation_id, window):
        """Refund exactly the keys a reservation took, at most once per reservation."""
        with self._lock:
            now = self._clock()
            marker = f"refund:{reservation_id}" if reservation_id else None
            if marker is not None:
                if self._refund_marks.get(marker, 0) > now:
                    return 0
                self._make_room(now)
                self._refund_marks[marker] = now + max(1, window)
            refunded = 0
            for key in keys or ():
                count, expires = self._counts.get(key, (0, 0))
                if expires <= now or count <= 0:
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
            now = self._clock()
            if key not in self._counts:
                self._make_room(now)
            return self._bump(key, window, now)

    def peek(self, key):
        with self._lock:
            return self._peek(key)

    def clear(self, key):
        with self._lock:
            self._counts.pop(key, None)

    def size(self):
        with self._lock:
            return len(self._counts), len(self._refund_marks)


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

# Refund the reservation's own keys, once. The trailing key is the idempotency
# marker, so a duplicated release cannot decrement a counter twice.
_REFUND_SCRIPT = """
local marker = KEYS[#KEYS]
if ARGV[1] ~= '' and redis.call('EXISTS', marker) == 1 then return 0 end
local refunded = 0
for i = 1, #KEYS - 1 do
  local current = tonumber(redis.call('GET', KEYS[i]) or '0')
  if current > 0 then
    local next_value = redis.call('DECR', KEYS[i])
    if next_value <= 0 then redis.call('DEL', KEYS[i]) end
    refunded = refunded + 1
  end
end
if ARGV[1] ~= '' then
  redis.call('SET', marker, '1', 'EX', tonumber(ARGV[2]))
end
return refunded
"""


class RedisBackend:
    def __init__(self, client, max_entries=20000):
        self.client = client
        self._max_entries = max(1, int(max_entries))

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

    def refund(self, keys, reservation_id, window):
        ordered = [key for key in (keys or ()) if key]
        if not ordered:
            return 0
        marker = f"apex:login_refund:{reservation_id}" if reservation_id else ""
        return int(self.client.eval(
            _REFUND_SCRIPT, ordered + ([marker] if marker else []),
            [marker or "", int(max(1, window))]) or 0)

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
    def __init__(self, backend, max_per_email=8, max_per_ip=30, window_seconds=900, clock=None):
        self.backend = backend
        self.max_per_email = max_per_email
        self.max_per_ip = max_per_ip
        self.window = window_seconds
        # Follow the backend's clock when it has one, so a test that advances time
        # moves the window too. A window index from a different clock would put a
        # reservation and its refund in different windows.
        self._clock = clock or getattr(backend, "_clock", time.time)

    def _window_index(self):
        return int(self._clock() // max(1, self.window))

    def _email_key(self, email):
        return f"apex:login_fail:email:{_digest(email)}:{self._window_index()}"

    def _ip_key(self, ip):
        return f"apex:login_fail:ip:{_digest(ip)}:{self._window_index()}"

    def reserve(self, email, ip):
        """Atomically claim one attempt against both limits.

        Call this BEFORE verifying the password. A non-zero wait means the caller is
        limited: do no password work and increment nothing. A zero wait means one
        attempt has been counted for this email and address; call release() if
        authentication then succeeds.

        Raises ThrottleCapacityError when the store cannot take another entry; callers
        must treat that as fail-closed.
        """
        reservation_id = secrets.token_hex(8)
        email_key = self._email_key(email)
        ip_key = self._ip_key(ip) if ip else None
        wait, keys = self.backend.reserve(
            email_key, ip_key, self.max_per_email, self.max_per_ip, self.window)
        return Reservation(wait=wait, email_key=email_key, ip_key=ip_key,
                           keys=keys, reservation_id=reservation_id)

    def release(self, reservation):
        """Refund a reserved attempt after a successful sign-in.

        Bound to the reservation's own window-scoped keys and idempotent, so a slow
        login whose window rolled cannot decrement a newer window, and a repeated
        release cannot refund twice.
        """
        if reservation is None or not reservation.allowed:
            return 0
        return self.backend.refund(
            reservation.keys, reservation.reservation_id, self.window)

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
