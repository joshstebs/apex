"""Failed-login throttling for the customer API.

Counts failed sign-ins per email and per client address inside a fixed window and
refuses further attempts, with the same response for a real and an unknown email, so
the limit does not reveal which accounts exist.

Two backends share one interface. Memory is per process (correct for a single
container). Redis is shared across containers and survives restarts; it uses one
atomic INCR plus EXPIRE script so two simultaneous failures cannot both slip under the
limit.
"""

import hashlib
import threading
import time


def _digest(value):
    return hashlib.sha256((value or "").strip().lower().encode("utf-8")).hexdigest()[:24]


class MemoryBackend:
    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._counts = {}

    def incr(self, key, window):
        now = self._clock()
        with self._lock:
            count, expires = self._counts.get(key, (0, 0))
            if expires <= now:
                count, expires = 0, now + window
            count += 1
            self._counts[key] = (count, expires)
            if len(self._counts) > 20000:
                for stale in [k for k, (_, e) in self._counts.items() if e <= now]:
                    self._counts.pop(stale, None)
            return count, max(1, int(expires - now))

    def peek(self, key):
        now = self._clock()
        with self._lock:
            count, expires = self._counts.get(key, (0, 0))
            if expires <= now:
                return 0, 0
            return count, max(1, int(expires - now))

    def clear(self, key):
        with self._lock:
            self._counts.pop(key, None)


_INCR_SCRIPT = (
    "local c = redis.call('INCR', KEYS[1]); "
    "if c == 1 then redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1])) end; "
    "return {c, redis.call('TTL', KEYS[1])}"
)


class RedisBackend:
    def __init__(self, client):
        self.client = client

    def incr(self, key, window):
        count, ttl = self.client.eval(_INCR_SCRIPT, [key], [int(window)])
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

    def blocked_for(self, email, ip):
        """Seconds the caller must wait, or 0 when the attempt may proceed."""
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
        self.backend.incr(self._email_key(email), self.window)
        if ip:
            self.backend.incr(self._ip_key(ip), self.window)

    def record_success(self, email):
        self.backend.clear(self._email_key(email))
