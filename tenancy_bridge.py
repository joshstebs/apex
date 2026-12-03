"""Bridge between the tenancy package and the ApexVoice backend.

The tenancy package is deliberately framework- and backend-free. This module is
the single place that connects it to the running application, so the wiring is
reviewable in one file:

- ``RedisTenantClient`` adapts the backend's Upstash REST helper to the small
  redis-like surface the tenancy package expects (set/get/delete/scan).
- ``build_store`` opens the tenant store next to the call database.
- ``TenantContext`` resolves a dialed number to a tenant and exposes the only
  key namespace that call may touch.
- ``purge_tenant`` removes tenant records and every Redis key under the tenant
  prefix, so deleting a tenant cannot leave behind TTS clips or call state.

Nothing here decides policy: routing, RBAC, plans and shaping live in the
tenancy package and are used as published.
"""

import json
import os
from datetime import datetime, timezone

import config as config_module
from tenancy.throttle import LoginThrottle, MemoryBackend, RedisBackend
from tenancy import (
    AuthService, PhoneMapping, SQLiteStore, TenantConfig, TenantKeySpace,
    TenantLifecycle, TenantRouter, UsageMeter, purge_tenant_keys,
    routing as tenancy_routing,
)
from tenancy.errors import ValidationFailed

from config import install_live_settings as _install_live_settings

settings = _install_live_settings()


class RedisTenantClient:
    """Expose the backend Redis helper as the small API tenancy expects.

    The backend talks to Upstash over REST through ``Database._upstash_cmd``,
    which returns the RESP result already decoded. This adapter maps the
    keyword-style calls the tenancy package makes onto that helper so a single
    client and a single connection policy serve both layers.
    """

    def __init__(self, command):
        if not callable(command):
            raise TypeError("a redis command callable is required")
        self._command = command

    # --- commands the tenancy package uses -------------------------------
    def set(self, key, value, nx=False, ex=None, px=None):
        args = ["SET", key, value]
        if nx:
            args.append("NX")
        if ex is not None:
            args.extend(["EX", int(ex)])
        if px is not None:
            args.extend(["PX", int(px)])
        result = self._command(args)
        # Upstash returns None when NX did not set the key.
        return result == "OK"

    def get(self, key):
        value = self._command(["GET", key])
        if isinstance(value, bytes):
            return value.decode("utf-8", "ignore")
        return value

    def delete(self, *keys):
        if not keys:
            return 0
        flat = [key for key in keys if key]
        if not flat:
            return 0
        return int(self._command(["DEL", *flat]) or 0)

    def exists(self, key):
        return int(self._command(["EXISTS", key]) or 0)

    def incrbyfloat(self, key, amount):
        return float(self._command(["INCRBYFLOAT", key, str(amount)]) or 0.0)

    def scan(self, cursor=0, match=None, count=200):
        """Incremental scan. Returns (next_cursor, keys)."""
        args = ["SCAN", str(cursor)]
        if match:
            args.extend(["MATCH", match])
        args.extend(["COUNT", str(count)])
        result = self._command(args)
        if not isinstance(result, list) or len(result) != 2:
            raise RuntimeError("Redis SCAN returned an unexpected shape")
        next_cursor, keys = result
        try:
            next_cursor = int(next_cursor)
        except (TypeError, ValueError):
            next_cursor = 0
        return next_cursor, list(keys or [])

    def zadd(self, key, mapping):
        args = ["ZADD", key]
        for member, score in mapping.items():
            args.extend([str(score), member])
        return self._command(args)

    def zrevrange(self, key, start, stop):
        result = self._command(["ZREVRANGE", key, str(start), str(stop)])
        return list(result or [])

    def zremrangebyscore(self, key, low, high):
        return self._command(["ZREMRANGEBYSCORE", key, str(low), str(high)])

    def expire(self, key, seconds):
        return self._command(["EXPIRE", key, str(int(seconds))])

    def hset(self, key, field, value):
        return self._command(["HSET", key, field, value])

    def hget(self, key, field):
        return self._command(["HGET", key, field])

    def hdel(self, key, field):
        return self._command(["HDEL", key, field])

    def hgetall(self, key):
        """Return a dict. The REST helper yields a flat [field, value, ...] list."""
        raw = self._command(["HGETALL", key])
        if isinstance(raw, dict):
            return dict(raw)
        raw = list(raw or [])
        return {raw[i]: raw[i + 1] for i in range(0, len(raw) - 1, 2)}

    def ttl(self, key):
        return int(self._command(["TTL", key]) or 0)

    def eval(self, script, keys=(), args=()):
        """Run one Lua script atomically. The tenancy layer uses it for multi-slot admission."""
        return self._command(["EVAL", script, str(len(keys)), *map(str, keys), *map(str, args)])


def redis_available() -> bool:
    return bool(settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN)


def build_tenant_client(command=None):
    """Return a tenancy client backed by the configured Redis, or None."""
    if command is not None:
        return RedisTenantClient(command)
    if not redis_available():
        return None
    from database import Database  # imported lazily to avoid a cycle
    return RedisTenantClient(Database()._upstash_cmd)


def build_store(path=None):
    """Open the tenant store. Defaults to TENANCY_DB_PATH."""
    return SQLiteStore(path or settings.TENANCY_DB_PATH)


class TenantContext:
    """Tenant scope for one inbound call.

    A call creates exactly one context and uses it for every record and Redis
    key. The tenant id is resolved from the dialed number, never from a
    callback parameter, so a later gather or status callback cannot move a
    call into a different tenant.
    """

    def __init__(self, tenant, config, keyspace):
        self.tenant = tenant
        self.config = config
        self.keys = keyspace

    @property
    def id(self):
        return self.tenant.id

    # Configuration accessors the call path needs ---------------------------
    def business_name(self):
        return (self.config or {}).get("businessName") or self.tenant.display_name

    def receptionist_name(self):
        return (self.config or {}).get("receptionistName") or "Receptionist"

    def greeting(self):
        return (self.config or {}).get("greeting") or ""

    def voice_id(self):
        voice = (self.config or {}).get("voice") or {}
        return voice.get("voiceId") or settings.ELEVENLABS_DEFAULT_VOICE_ID

    def transfer_rules(self):
        return (self.config or {}).get("transferRules") or {}

    def booking_prefs(self):
        return (self.config or {}).get("bookingPrefs") or {}


class TenancyService:
    """Resolve tenants and manage their lifecycle for the backend.

    Constructed once per process. When tenancy is disabled every accessor
    reports that so the legacy single-business path keeps running unchanged.
    """

    def __init__(self, store=None, client=None):
        self.store = store or build_store()
        self.client = client if client is not None else build_tenant_client()
        self.auth = AuthService(self.store, session_ttl=settings.SESSION_TTL_SECONDS)
        self.router = TenantRouter(self.store)
        self.usage = UsageMeter(self.store)
        backend = RedisBackend(self.client) if self.client is not None else MemoryBackend()
        self.login_throttle = LoginThrottle(
            backend,
            max_per_email=settings.LOGIN_MAX_FAILURES_PER_EMAIL,
            max_per_ip=settings.LOGIN_MAX_FAILURES_PER_IP,
            window_seconds=settings.LOGIN_THROTTLE_WINDOW_SECONDS)
        self.lifecycle = TenantLifecycle(self.store, self.auth)

    @property
    def enabled(self):
        """Read the flag from the live config module, not an import-time copy.

        The settings object is bound at import, so a process that reloads config
        (tests, or an operator flipping the flag with a restart) would otherwise
        keep serving the value it started with. Reading through the module keeps
        one source of truth.
        """
        import config as config_module
        return bool(config_module.settings.TENANCY_ENABLED)

    # --- resolution -------------------------------------------------------
    def resolve_call(self, to_number):
        """Resolve a dialed number to a TenantContext, or raise a TenancyError."""
        tenant = self.router.resolve(to_number)
        return self._context(tenant)

    def context_for_tenant(self, tenant_id):
        tenant = self.store.get_tenant(tenant_id)
        if tenant is None:
            from tenancy.errors import NotFound
            raise NotFound("tenant not found")
        return self._context(tenant)

    def _context(self, tenant):
        config = self._load_config(tenant.id)
        return TenantContext(tenant, config, TenantKeySpace(tenant.id))

    def _load_config(self, tenant_id):
        """Config through the shared cache key, falling back to the store."""
        if self.client is not None:
            try:
                raw = self.client.get(tenancy_routing.config_key(tenant_id))
            except Exception:
                raw = None
            if raw:
                try:
                    cached = json.loads(raw)
                    if isinstance(cached, dict):
                        return cached.get("config", cached)
                except (TypeError, json.JSONDecodeError):
                    pass
        stored = self.store.get_config(tenant_id)
        if stored is None:
            return None
        if self.client is not None:
            try:
                self.client.set(
                    tenancy_routing.config_key(tenant_id),
                    json.dumps({"version": stored.version, "config": stored.config}),
                    ex=3600,
                )
            except Exception:
                pass
        return stored.config

    def invalidate_config(self, tenant_id):
        if self.client is None:
            return False
        try:
            return bool(self.client.delete(tenancy_routing.config_key(tenant_id)))
        except Exception:
            return False

    # --- lifecycle --------------------------------------------------------
    def delete_tenant(self, principal, tenant_id):
        """Delete tenant records and purge every Redis key it owns.

        Call-state purge runs first: if it fails the tenant is left intact so
        an operator can retry, rather than deleting records while clips and
        call state remain addressable.
        """
        self.lifecycle._must_get(tenant_id)
        purged = 0
        if self.client is not None:
            purged = purge_tenant_keys(self.client, tenant_id)
        self.lifecycle.delete_tenant(principal, tenant_id)
        return {"tenant_id": tenant_id, "redis_keys_purged": purged}

    def suspend_tenant(self, principal, tenant_id):
        return self.lifecycle.suspend_tenant(principal, tenant_id)

    def reactivate_tenant(self, principal, tenant_id):
        return self.lifecycle.reactivate_tenant(principal, tenant_id)

    # --- configuration ----------------------------------------------------
    def save_config(self, principal, tenant_id, config, expected_version=None):
        """Persist a validated config with optimistic locking.

        Raises ValidationFailed on a bad document, Conflict on a version
        mismatch. On success the Redis cache entry is dropped so the next call
        cannot read the previous greeting.
        """
        from tenancy.errors import Conflict
        from tenancy.models import validate_business_config

        errors = validate_business_config(config)
        if errors:
            raise ValidationFailed("configuration is invalid", fields=errors)

        current = self.store.get_config(tenant_id)
        current_version = current.version if current else 0
        if expected_version is not None and int(expected_version) != current_version:
            raise Conflict(
                "configuration was changed by someone else",
                fields={"currentVersion": current_version},
            )
        updated = TenantConfig(
            tenant_id=tenant_id,
            config=config,
            version=current_version + 1,
            updated_by=getattr(principal, "user_id", None) or getattr(principal, "operator_id", "operator"),
            updated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        self.store.put_config(updated)
        self.invalidate_config(tenant_id)
        return updated

    # --- phone inventory --------------------------------------------------
    def attach_number(self, tenant_id, did):
        from tenancy.ids import normalize_phone
        mapping = PhoneMapping(did=normalize_phone(did), tenant_id=tenant_id)
        return self.store.add_phone_mapping(mapping)

    def release_number(self, tenant_id, did):
        from tenancy.ids import normalize_phone
        return self.store.remove_phone_mapping(tenant_id, normalize_phone(did))

    def number_owner(self, did):
        from tenancy.ids import normalize_phone
        mapping = self.store.get_phone_mapping(normalize_phone(did))
        return mapping.tenant_id if mapping else None


def single_service() -> TenancyService:
    """Process-wide service. Built lazily so tests can swap settings first."""
    global _SERVICE
    try:
        return _SERVICE
    except NameError:
        _SERVICE = TenancyService()
        return _SERVICE


def reset_service(service=None):
    global _SERVICE
    _SERVICE = service
    return _SERVICE
