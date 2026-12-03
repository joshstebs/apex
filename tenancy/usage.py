"""Per-tenant usage metering, plan limits, and spend estimates.

Usage is recorded as tenant-owned usage records in the store, so one
tenant's usage is structurally incapable of appearing in another tenant's
totals. Monthly periods use yyyymm keys matching the Redis account key
pattern apex:t:{tenant_id}:acct:{yyyymm}.

Billable minutes follow the contract assumption: each call's minutes are
rounded up to the next whole minute.
"""

import hashlib
import math
import time
from datetime import datetime, timezone

from .errors import PlanLimitReached


def settings_for_usage():
    """Application settings, imported lazily to avoid an import cycle."""
    from config import settings
    return settings
from .ids import generate_prefixed_id
from .models import UsageRecord

PLAN_LIMITS_MINUTES = {
    "starter": 120,
    "professional": 350,
    "business": 800,
    "enterprise": None,
}

# Default estimated rates in CAD cents. These are planning estimates from
# the commercial pricing model, not invoice-verified charges. Callers can
# pass their own rates dict.
DEFAULT_RATES_CAD_CENTS = {
    "per_minute": 13.5,
    "per_tts_1000_characters": 10.4,
    "per_stt_minute": 0.0,
    "per_call": 0.0,
}


def current_period(at=None):
    moment = at or datetime.now(timezone.utc)
    return moment.strftime("%Y%m")


class UsageMeter:
    def __init__(self, store, rates=None):
        self.store = store
        self.rates = dict(DEFAULT_RATES_CAD_CENTS)
        if rates:
            self.rates.update(rates)

    def record(self, tenant_id, minutes=0.0, calls=0, tts_characters=0,
               stt_seconds=0.0, call_id=None, period=None, billable=False):
        """Record one usage event for a tenant.

        minutes is the raw call duration in minutes. When billable is
        true, minutes are first rounded up per call to whole minutes.
        """
        raw_minutes = float(minutes)
        stored_minutes = float(math.ceil(raw_minutes)) if billable and raw_minutes > 0 else raw_minutes
        record = UsageRecord(
            id=generate_prefixed_id("use_"), tenant_id=tenant_id,
            call_id=call_id, period=period or current_period(),
            minutes=stored_minutes, calls=int(calls),
            tts_characters=int(tts_characters), stt_seconds=float(stt_seconds))
        return self.store.put_record("usage", record)

    def record_call(self, tenant_id, duration_seconds, tts_characters=0,
                    stt_seconds=0.0, call_id=None, period=None):
        return self.record(
            tenant_id, minutes=duration_seconds / 60.0, calls=1,
            tts_characters=tts_characters, stt_seconds=stt_seconds,
            call_id=call_id, period=period, billable=True)

    @staticmethod
    def call_usage_id(call_id):
        """One deterministic usage row per call, so a retry can never bill it twice."""
        return "use_c_" + hashlib.sha256(str(call_id).encode("utf-8")).hexdigest()[:24]

    def record_call_once(self, tenant_id, call_id, duration_seconds, source="carrier",
                         period=None, tts_characters=0, stt_seconds=0.0, recorded_at=None):
        """Record a finished call exactly once, correcting a provisional duration.

        Returns "recorded", "corrected", "unchanged" or "stale".

        Ordering matters as much as idempotency. Three writers can touch one call's usage:
        the live carrier callback, a provisional stale sweep, and a retry of a queued entry
        that was written earlier. Two rules keep the newest correct value:

        - a provisional figure never replaces a carrier figure; and
        - a write stamped older than the stored record never replaces it, so a retried queue
          entry cannot undo a newer carrier callback.

        `recorded_at` defaults to now. Callers replaying a queued entry must pass the queue
        entry's own timestamp so the ordering rule can take effect.
        """
        if source not in ("carrier", "provisional"):
            raise ValueError("source must be carrier or provisional")
        stamp = float(recorded_at) if recorded_at is not None else time.time()
        minutes = float(math.ceil(max(0.0, duration_seconds) / 60.0))
        record_id = self.call_usage_id(call_id)
        existing = self.store.get_record(tenant_id, "usage", record_id)
        if existing is None:
            record = UsageRecord(
                id=record_id, tenant_id=tenant_id, call_id=call_id,
                period=period or current_period(), minutes=minutes, calls=1,
                tts_characters=int(tts_characters), stt_seconds=float(stt_seconds),
                source=source, recorded_at=stamp)
            self.store.put_record("usage", record)
            return "recorded"
        if existing.source == "carrier" and source != "carrier":
            return "unchanged"
        # A stale replay must not roll back a newer record.
        if float(getattr(existing, "recorded_at", 0) or 0) > stamp:
            return "stale"
        if existing.minutes == minutes and existing.source == source:
            return "unchanged"
        existing.minutes = minutes
        existing.source = source
        existing.recorded_at = stamp
        self.store.update_record(tenant_id, "usage", existing)
        return "corrected"

    def summary(self, tenant_id, period=None):
        period = period or current_period()
        records = [r for r in self.store.list_records(tenant_id, "usage")
                   if r.period == period]
        minutes = sum(r.minutes for r in records)
        calls = sum(r.calls for r in records)
        tts = sum(r.tts_characters for r in records)
        stt = sum(r.stt_seconds for r in records)
        return {
            "tenant_id": tenant_id,
            "period": period,
            "used_minutes": minutes,
            "call_count": calls,
            "tts_characters": tts,
            "stt_seconds": stt,
            "estimated_cost_cents": self.estimate_cost_cents(
                minutes=minutes, calls=calls, tts_characters=tts, stt_seconds=stt),
            "currency": "CAD",
        }

    def estimate_cost_cents(self, minutes=0.0, calls=0, tts_characters=0, stt_seconds=0.0):
        cents = (
            minutes * self.rates["per_minute"]
            + calls * self.rates["per_call"]
            + (tts_characters / 1000.0) * self.rates["per_tts_1000_characters"]
            + (stt_seconds / 60.0) * self.rates["per_stt_minute"]
        )
        return int(round(cents))

    def plan_limit_minutes(self, tenant_id):
        tenant = self.store.get_tenant(tenant_id)
        if tenant is None:
            return None
        return PLAN_LIMITS_MINUTES.get(tenant.plan_tier)

    def in_flight_minutes(self, tenant_id, calls=None):
        """Minutes already committed to calls that have not been metered yet.

        Plan minutes are metered when a call ends, so without this a tenant with a
        ceiling of N could start N calls that each run to the cap and overspend its
        plan by (N - 1) x cap. Each active call is reserved at the full per-call cap,
        which is the worst case it can consume.
        """
        if not calls:
            return 0.0
        cap_minutes = max(1.0, float(getattr(settings_for_usage(), "MAX_CALL_DURATION_SECONDS", 1200)) / 60.0)
        return float(len(calls)) * cap_minutes

    def remaining_minutes(self, tenant_id, period=None, calls=None):
        """Minutes left on the plan, counting calls already in progress.

        Pass the tenant's active call ids (from CallAdmission or the router) so a
        concurrent call is reserved before it is admitted. Omit it for a pure report.
        """
        limit = self.plan_limit_minutes(tenant_id)
        if limit is None:
            return None
        used = self.summary(tenant_id, period)["used_minutes"]
        return max(0.0, limit - used - self.in_flight_minutes(tenant_id, calls))

    def overage_minutes(self, tenant_id, period=None):
        limit = self.plan_limit_minutes(tenant_id)
        if limit is None:
            return 0.0
        used = self.summary(tenant_id, period)["used_minutes"]
        return max(0.0, used - limit)

    def cap_exceeded(self, tenant_id, period=None):
        """Return the operator spending-cap breach for a tenant, or None.

        A cap is checked with the same usage figure the plan check uses, so the two
        cannot disagree. Caps are tenant records, so this works on either store.
        """
        from .spending import SpendingCapStore
        summary = self.summary(tenant_id, period)
        used = float(summary.get("used_minutes") or 0)
        return SpendingCapStore(self.store).exceeded(tenant_id, used)

    def is_hard_stopped(self, tenant_id, period=None):
        remaining = self.remaining_minutes(tenant_id, period)
        return remaining is not None and remaining <= 0

    def check_hard_stop(self, tenant_id, period=None):
        if self.is_hard_stopped(tenant_id, period):
            raise PlanLimitReached("this business has reached its included minutes")
        return True
