"""Telephony tenant routing and per-tenant Redis keys.

Tenant resolution for an inbound call comes from exactly one place: the
dialed number (the SignalWire To field) looked up in the phone mapping
table. Unknown numbers and numbers belonging to suspended or deleted
tenants are rejected before any business logic runs.

Redis key builders follow the contract pattern apex:t:{tenant_id}:...
exactly, replacing the legacy global keys apex:active_call_lock and
apex:acct for customer traffic.
"""

import time

from .errors import PlanLimitReached, TenantNotActive, UnknownNumber
from .ids import normalize_phone


def config_key(tenant_id):
    return f"apex:t:{tenant_id}:config"


def active_call_lock_key(tenant_id):
    return f"apex:t:{tenant_id}:active_call_lock"


def account_key(tenant_id, period):
    """Monthly account (budget) key. period is yyyymm, for example 202611."""
    return f"apex:t:{tenant_id}:acct:{period}"


def clip_key(tenant_id, clip_id):
    return f"apex:t:{tenant_id}:clip:{clip_id}"


def clip_text_key(tenant_id, clip_id):
    """Where the spoken text for an opaque clip is stored."""
    return f"apex:t:{tenant_id}:clip_text:{clip_id}"


def clip_audio_key(tenant_id, clip_id):
    """Where the synthesized audio for a clip is cached for carrier retries."""
    return f"apex:t:{tenant_id}:clip_audio:{clip_id}"


def clip_lock_key(tenant_id, clip_id):
    """Short-lived synthesis lock so one clip is never paid for twice."""
    return f"apex:t:{tenant_id}:clip_gen:{clip_id}"


def message_index_key(tenant_id):
    """Sorted index of calls that captured a receptionist message."""
    return f"apex:t:{tenant_id}:messages"


def recent_calls_key(tenant_id):
    return f"apex:t:{tenant_id}:recent_calls"


def ops_errors_key(tenant_id=None):
    """Operator-facing error list. Global, or per tenant when one is supplied."""
    return f"apex:t:{tenant_id}:ops:errors" if tenant_id else "apex:ops:errors"


def call_key(tenant_id, call_id):
    return f"apex:t:{tenant_id}:call:{call_id}"


def session_key(session_id):
    return f"apex:session:{session_id}"


class TenantKeySpace:
    """Every Redis key for one tenant, so a purge can enumerate them.

    Calls that operate inside a tenant take one of these instead of building
    key strings, which keeps a tenant id from being forgotten at a call site.
    """

    def __init__(self, tenant_id):
        if not tenant_id:
            raise ValueError("tenant id is required for a key space")
        self.tenant_id = tenant_id

    def config(self):
        return config_key(self.tenant_id)

    def active_call_lock(self):
        return active_call_lock_key(self.tenant_id)

    def account(self, period):
        return account_key(self.tenant_id, period)

    def clip(self, clip_id):
        return clip_key(self.tenant_id, clip_id)

    def call(self, call_id):
        return call_key(self.tenant_id, call_id)

    def prefix(self):
        """Prefix shared by every key this tenant owns."""
        return f"apex:t:{self.tenant_id}:"


def purge_tenant_keys(client, tenant_id, scan_count=200, max_keys=50000):
    """Delete every Redis key owned by one tenant.

    Uses SCAN rather than KEYS so a large keyspace is not blocked. Only keys
    under the tenant's own prefix are removed, so a purge cannot reach another
    tenant. Returns the number of keys deleted.

    client needs a redis-like surface: scan(cursor, match=..., count=...),
    delete(*keys). Both redis-py and the Upstash adapter used here provide it.
    """
    if not tenant_id:
        raise ValueError("tenant id is required to purge keys")
    pattern = f"apex:t:{tenant_id}:*"
    deleted = 0
    cursor = 0
    seen = 0
    while True:
        cursor, keys = client.scan(cursor=cursor, match=pattern, count=scan_count)
        if keys:
            # Refuse to delete anything outside this tenant, even if a client
            # returned a broader match than asked for.
            owned = [key for key in keys if _key_belongs_to(key, tenant_id)]
            if owned:
                client.delete(*owned)
                deleted += len(owned)
            seen += len(keys)
        if seen >= max_keys:
            break
        if cursor in (0, b"0", "0"):
            break
    return deleted


def _key_belongs_to(key, tenant_id):
    text = key.decode("utf-8", "ignore") if isinstance(key, bytes) else str(key)
    return text.startswith(f"apex:t:{tenant_id}:")


class TenantRouter:
    def __init__(self, store):
        self.store = store

    def resolve(self, to_number):
        """Resolve a dialed number to its active Tenant.

        Raises UnknownNumber for unassigned numbers and TenantNotActive
        for suspended or deleted tenants. The returned tenant is the only
        tenant scope the call may touch.
        """
        did = normalize_phone(to_number)
        mapping = self.store.get_phone_mapping(did)
        if mapping is None or mapping.status != "active":
            raise UnknownNumber("this number is not in service")
        tenant = self.store.get_tenant(mapping.tenant_id)
        if tenant is None or tenant.status == "deleted":
            raise UnknownNumber("this number is not in service")
        if tenant.status == "suspended":
            raise TenantNotActive("this business account is suspended")
        return tenant

    def resolve_tenant_id(self, to_number):
        return self.resolve(to_number).id


def active_calls_key(tenant_id):
    """Sorted set of a tenant's active calls, used only when its ceiling is above one."""
    return f"apex:t:{tenant_id}:active_calls"


_ADMIT_MULTI = (
    "redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[3]); "
    "if redis.call('ZSCORE', KEYS[1], ARGV[1]) then return 2 end; "
    "if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end; "
    "redis.call('ZADD', KEYS[1], tonumber(ARGV[3]) + tonumber(ARGV[4]), ARGV[1]); "
    "redis.call('SET', KEYS[2], 'active', 'EX', tonumber(ARGV[4])); "
    "return 1"
)


class CallAdmission:
    """Per-tenant call admission against a redis-like client.

    The client only needs the small surface used here: set(key, value,
    nx=True, ex=seconds), get(key), and delete(key), which matches both
    redis-py and the Upstash REST client shape used by the backend, and
    lets tests pass a fake.

    Admission takes the tenant's own lock key and checks the tenant's own
    remaining budget through a usage meter. One tenant holding its lock or
    exhausting its budget can never block another tenant.
    """

    def __init__(self, redis_client, usage_meter, lock_ttl_seconds=1260, max_concurrent=1,
                 clock=None):
        self.redis = redis_client
        self.usage = usage_meter
        self.lock_ttl_seconds = lock_ttl_seconds
        self.max_concurrent = max(1, int(max_concurrent))
        self._clock = clock or time.time

    def try_admit(self, tenant_id, call_id):
        if self.usage is not None and self.usage.is_hard_stopped(tenant_id):
            raise PlanLimitReached("this business has reached its plan limit")
        if self.max_concurrent > 1:
            result = self.redis.eval(
                _ADMIT_MULTI, [active_calls_key(tenant_id), call_key(tenant_id, call_id)],
                [call_id, self.max_concurrent, int(self._clock()), self.lock_ttl_seconds])
            return int(result or 0) == 1
        lock = active_call_lock_key(tenant_id)
        acquired = self.redis.set(lock, call_id, nx=True, ex=self.lock_ttl_seconds)
        if not acquired:
            return False
        self.redis.set(call_key(tenant_id, call_id), "active", ex=self.lock_ttl_seconds)
        return True

    def active_calls(self, tenant_id):
        """Call ids currently holding one of this tenant's slots.

        Used to reserve plan minutes for calls already in progress, so several
        simultaneous calls cannot jointly overspend the tenant's plan.
        """
        if self.max_concurrent > 1:
            members = self.redis.eval(
                "return redis.call('ZRANGE', KEYS[1], 0, -1)",
                [active_calls_key(tenant_id)], [])
            return [m for m in (members or []) if isinstance(m, str) and m]
        holder = self.redis.get(active_call_lock_key(tenant_id))
        return [holder] if isinstance(holder, str) and holder else []

    def holds(self, tenant_id, call_id):
        """True when this call already owns one of the tenant's slots (a carrier retry)."""
        if self.max_concurrent > 1:
            result = self.redis.eval(
                "return redis.call('ZSCORE', KEYS[1], ARGV[1]) and 1 or 0",
                [active_calls_key(tenant_id)], [call_id])
            return int(result or 0) == 1
        return self.redis.get(active_call_lock_key(tenant_id)) == call_id

    def release(self, tenant_id, call_id):
        if self.max_concurrent > 1:
            self.redis.eval(
                "redis.call('ZREM', KEYS[1], ARGV[1]); redis.call('DEL', KEYS[2]); return 1",
                [active_calls_key(tenant_id), call_key(tenant_id, call_id)], [call_id])
            return
        lock = active_call_lock_key(tenant_id)
        if self.redis.get(lock) == call_id:
            self.redis.delete(lock)
        self.redis.delete(call_key(tenant_id, call_id))
