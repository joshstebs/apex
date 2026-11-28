"""Operator-set tenant spending caps, persisted and enforceable.

A cap is a hard ceiling an operator places on one tenant's billable minutes (and
optionally estimated spend). It is per tenant, it cannot be raised by the tenant,
and it is consulted at call admission so it stops calls rather than only reporting
them afterwards.

The cap lives in the tenant's own record store, so it survives a restart and is
purged with the tenant. Admission reads it together with current usage, so a
tenant that has reached its cap is refused exactly like a plan-limit refusal.

This replaces the in-memory `ops.actions.SpendingCaps` registry, which nothing on
the call path consulted and which lost every cap on restart.
"""

from datetime import datetime, timezone

from tenancy.errors import ValidationFailed

CAP_KIND = "spending_caps"


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SpendingCapStore:
    """Persisted per-tenant caps on a TenantStore.

    A cap row is looked up by tenant id, so there is exactly one cap per tenant and
    `get` never has to scan. Values are validated so a bad operator input cannot
    silently disable enforcement.
    """

    def __init__(self, store):
        self.store = store

    @staticmethod
    def _validate(cap_minutes, cap_cad_cents):
        fields = {}
        if cap_minutes is not None:
            try:
                cap_minutes = int(cap_minutes)
            except (TypeError, ValueError):
                fields["capMinutes"] = "invalid"
            else:
                if cap_minutes < 1:
                    fields["capMinutes"] = "must be at least 1"
        if cap_cad_cents is not None:
            try:
                cap_cad_cents = int(cap_cad_cents)
            except (TypeError, ValueError):
                fields["capCadCents"] = "invalid"
            else:
                if cap_cad_cents < 1:
                    fields["capCadCents"] = "must be at least 1"
        if fields:
            raise ValidationFailed("spending cap is invalid", fields=fields)
        if cap_minutes is None and cap_cad_cents is None:
            raise ValidationFailed(
                "a cap needs at least one limit", fields={"capMinutes": "required"})
        return cap_minutes, cap_cad_cents

    def set(self, tenant_id, cap_minutes=None, cap_cad_cents=None, actor="operator"):
        cap_minutes, cap_cad_cents = self._validate(cap_minutes, cap_cad_cents)
        # A cap is a tenant-owned record, so it is durable, purged with the tenant and
        # readable at admission without a schema migration.
        from tenancy.models import SpendingCapRecord
        record = SpendingCapRecord(
            id=f"cap_{tenant_id}", tenant_id=tenant_id,
            cap_minutes=cap_minutes, cap_cad_cents=cap_cad_cents,
            set_by=actor, set_at=_now())
        self.store.put_record(CAP_KIND, record)
        return self.get(tenant_id)

    def get(self, tenant_id):
        try:
            record = self.store.get_record(tenant_id, CAP_KIND, f"cap_{tenant_id}")
        except Exception:
            record = None
        if record is None:
            return None
        return {
            "cap_minutes": getattr(record, "cap_minutes", None),
            "cap_cad_cents": getattr(record, "cap_cad_cents", None),
            "set_by": getattr(record, "set_by", None),
            "set_at": getattr(record, "set_at", None),
        }

    def clear(self, tenant_id):
        try:
            self.store.delete_record(tenant_id, CAP_KIND, f"cap_{tenant_id}")
            return True
        except Exception:
            return False

    def exceeded(self, tenant_id, used_minutes, estimated_cad_cents=None):
        """Return None when the tenant is inside its cap, else the reason.

        Called with the values already read for the admission decision so the
        check does not re-read usage and cannot disagree with the plan check.
        """
        cap = self.get(tenant_id)
        if not cap:
            return None
        limit_minutes = cap.get("cap_minutes")
        if limit_minutes is not None and float(used_minutes or 0) >= float(limit_minutes):
            return {"reason": "cap_minutes", "capMinutes": limit_minutes,
                    "usedMinutes": float(used_minutes or 0)}
        limit_cents = cap.get("cap_cad_cents")
        if limit_cents is not None and estimated_cad_cents is not None:
            if float(estimated_cad_cents) >= float(limit_cents):
                return {"reason": "cap_cad_cents", "capCadCents": limit_cents,
                        "estimatedCadCents": float(estimated_cad_cents)}
        return None
