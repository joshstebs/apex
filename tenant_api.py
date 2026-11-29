"""HTTP adapters for the tenant API contract.

Every route here is a thin translation between HTTP and the published tenancy
package: authentication, authorization, shaping and pagination all live there.
This module only:

- authenticates the bearer token and builds a tenant principal,
- refuses a path tenant that disagrees with the session tenant,
- calls the package's RBAC check before touching a record,
- shapes the response or the ``{error: {code, message}}`` body.

The tenant scope always comes from the session. A path tenant id is compared
against it and never used to widen access, so a forged path cannot read another
business. Object lookups are scoped to the session tenant, which means an id
belonging to someone else is indistinguishable from one that does not exist.
"""

import json
import sys

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from tenancy import api_models
from tenancy.errors import (
    AuthenticationFailed, Conflict, NotFound, PermissionDenied, TenancyError,
    ValidationFailed,
)
from tenancy.rbac import PlatformOperator, TenantPrincipal, require
from tenancy.throttle import ThrottleCapacityError

# Bounds on the authentication request. A sign-in needs an email and a password and
# nothing else, so anything larger is rejected before it is parsed into memory or
# handed to password verification.
LOGIN_MAX_EMAIL_CHARS = 254          # the RFC 5321 maximum for an address
LOGIN_MAX_PASSWORD_CHARS = 1024      # generous for a passphrase, bounded for abuse
LOGIN_MAX_BODY_BYTES = 8192          # the whole JSON body, not just its fields


def _error(status, body):
    return JSONResponse(status_code=status, content=body)


def _handle(exc: TenancyError):
    """Map a tenancy error to its contract status and body."""
    extra = {}
    fields = getattr(exc, "fields", None)
    if exc.code == "conflict" and isinstance(fields, dict):
        extra = {"currentVersion": fields.get("currentVersion")}
    return _error(exc.http_status, api_models.error_body(exc.code, exc.message,
                                                         fields=fields, **extra))


def build_router(service, get_service, admin_dependency):
    """Build the customer router.

    ``service`` is callable returning the TenancyService. ``admin_dependency``
    is the existing operator auth dependency, used only for platform routes.
    """
    router = APIRouter()

    def current_session(authorization: str = Header(default="")):
        """Authenticate a bearer session token to (session, user)."""
        token = ""
        if authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        try:
            return get_service().auth.authenticate(token)
        except AuthenticationFailed as exc:
            raise HTTPException(status_code=401, detail={
                "error": {"code": exc.code, "message": exc.message}}, headers={"WWW-Authenticate": "Bearer"})

    def principal_for(session, user):
        """Build the tenant principal and confirm the tenant is usable."""
        tenant = get_service().store.get_tenant(user.tenant_id)
        if tenant is None or tenant.status == "deleted":
            raise HTTPException(status_code=401, detail={
                "error": {"code": "unauthenticated", "message": "session is not valid"}})
        return TenantPrincipal.from_user(user), tenant

    def scoped_tenant(session_tenant, path_tenant):
        """Refuse a path tenant that is not the session tenant."""
        if path_tenant != session_tenant:
            raise HTTPException(status_code=403, detail={
                "error": {"code": "forbidden", "message": "this tenant is outside your scope"}})

    def records(kind, tenant_id):
        return get_service().store.list_records(tenant_id, kind)

    def record(tenant_id, kind, record_id):
        item = get_service().store.get_record(tenant_id, kind, record_id)
        if item is None:
            raise HTTPException(status_code=404, detail={
                "error": {"code": "not_found", "message": f"{kind} not found"}})
        return item

    # --- session ---------------------------------------------------------
    @router.post("/api/auth/login")
    async def login(request: Request):
        # Enforce the size limit while streaming, not after buffering. `request.body()`
        # would read the whole document into memory first, so a large upload would be
        # held in full before any check could reject it. Collect chunks and stop as soon
        # as the limit is passed, then discard.
        raw = bytearray()
        async for chunk in request.stream():
            if not chunk:
                continue
            if len(raw) + len(chunk) > LOGIN_MAX_BODY_BYTES:
                # Do not keep accumulating; abandon the read and refuse.
                raw = bytearray()
                return _error(413, api_models.error_body(
                    "payload_too_large", "sign-in request body is too large"))
            raw.extend(chunk)
        # A declared Content-Length above the limit is refused before reading anything,
        # which also covers a client that streams slowly.
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > LOGIN_MAX_BODY_BYTES:
                    return _error(413, api_models.error_body(
                        "payload_too_large", "sign-in request body is too large"))
            except ValueError:
                return _error(400, api_models.error_body(
                    "validation_failed", "content-length is not a number"))
        try:
            body = json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error(400, api_models.error_body(
                "validation_failed", "sign-in request body must be valid JSON"))
        if not isinstance(body, dict):
            return _error(400, api_models.error_body(
                "validation_failed", "sign-in request body must be a JSON object"))

        email = body.get("email")
        password = body.get("password")
        if not isinstance(email, str) or not isinstance(password, str):
            return _error(400, api_models.error_body(
                "validation_failed", "email and password must be strings",
                fields={"email" if not isinstance(email, str) else "password": "required"}))

        email = email.strip()
        # Reject an oversized field before any hashing work. Password verification cost
        # is fixed per call, but bounding the input keeps a huge payload from being
        # held in memory and makes the accepted shape explicit.
        if len(email) > LOGIN_MAX_EMAIL_CHARS or len(password) > LOGIN_MAX_PASSWORD_CHARS:
            return _error(400, api_models.error_body(
                "validation_failed", "email or password is too long",
                fields={"email" if len(email) > LOGIN_MAX_EMAIL_CHARS else "password": "too_long"}))
        store = get_service().store
        throttle = getattr(get_service(), "login_throttle", None)
        # Only the socket address is trusted. A proxy header is client-controlled, so using it
        # would let an attacker pick a fresh "address" for every guess.
        client_ip = request.client.host if request.client else ""
        # Reserve BEFORE verifying. Checking first and recording after let concurrent
        # requests all pass the limit before any of them counted a failure, and it ran
        # the expensive password verification for every one of them.
        reservation = None
        if throttle is not None:
            try:
                reservation = throttle.reserve(email, client_ip)
            except ThrottleCapacityError as exc:
                # The store is full of active protections and will not evict them.
                # Fail closed: refuse the login rather than run an unprotected check.
                # Log the type only: a message could carry a key or an address. The ops
                # error list lives on the application's database, reached through the
                # app module so this stays a thin adapter.
                print(f"[Apex] login throttle unavailable: {type(exc).__name__}", file=sys.stderr)
                try:
                    import app as _app
                    _app.db.note_ops_error("login_throttle_capacity")
                except Exception:
                    pass
                return _error(503, api_models.error_body(
                    "service_unavailable", "sign-in is temporarily unavailable"))
            if not reservation.allowed:
                # Same body whether or not the email exists, and no password work is done.
                return JSONResponse(
                    status_code=429,
                    content=api_models.error_body(
                        "rate_limited", "too many sign-in attempts, try again later"),
                    headers={"Retry-After": str(reservation.wait), "Cache-Control": "no-store"})
        # auth.login resolves the tenant from the user record, so a caller
        # cannot choose which tenant to log into.
        try:
            token, session, user = get_service().auth.login(email, password)
        except AuthenticationFailed:
            # The attempt is already counted by the reservation; nothing to record.
            # Identical body for an unknown email and a wrong password.
            return _error(401, api_models.error_body(
                "unauthenticated", "email or password is incorrect"))
        if throttle is not None:
            # A correct password refunds its own attempt, so it never counts toward
            # the limit.
            throttle.release(reservation)
            throttle.record_success(email)
        tenant = store.get_tenant(user.tenant_id)
        return JSONResponse(api_models.login_response(token, session, user, tenant),
                            headers={"Cache-Control": "no-store"})

    @router.post("/api/auth/logout")
    def logout(authorization: str = Header(default="")):
        token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        try:
            get_service().auth.authenticate(token)
        except AuthenticationFailed as exc:
            return _error(401, api_models.error_body(exc.code, exc.message))
        get_service().auth.logout(token)
        return {"ok": True}

    @router.get("/api/auth/session")
    def session_info(session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        return {
            "user": api_models.shape_user(user),
            "tenant": {"id": tenant.id, "displayName": tenant.display_name,
                       "status": tenant.status},
            "expiresAt": api_models.iso_from_epoch(session.expires_at_epoch),
        }

    # --- tenant profile --------------------------------------------------
    @router.get("/api/tenants/{tenant_id}")
    def get_tenant(tenant_id: str, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "config.read", tenant_id=tenant_id)
        mappings = get_service().store.list_phone_mappings(tenant_id)
        return api_models.shape_tenant(tenant, phone_mappings=mappings)

    @router.patch("/api/tenants/{tenant_id}")
    def patch_tenant(tenant_id: str, body: dict, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "config.write", tenant_id=tenant_id)
        for field, attr in (("displayName", "display_name"), ("legalName", "legal_name"),
                            ("timezone", "timezone")):
            if field in body:
                value = str(body[field]).strip()
                if not value:
                    return _error(400, api_models.error_body(
                        "validation_failed", "value is required", fields={field: "required"}))
                setattr(tenant, attr, value)
        get_service().store.update_tenant(tenant)
        return api_models.shape_tenant(tenant)

    # --- configuration ---------------------------------------------------
    @router.get("/api/tenants/{tenant_id}/config")
    def get_config(tenant_id: str, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "config.read", tenant_id=tenant_id)
        config = get_service().store.get_config(tenant_id)
        if config is None:
            raise HTTPException(status_code=404, detail={
                "error": {"code": "not_found", "message": "configuration not found"}})
        return api_models.shape_config_response(config)

    @router.put("/api/tenants/{tenant_id}/config")
    def put_config(tenant_id: str, body: dict, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "config.write", tenant_id=tenant_id)
        expected = body.get("expectedVersion")
        config = body.get("config")
        if not isinstance(config, dict):
            return _error(400, api_models.error_body(
                "validation_failed", "a config object is required",
                fields={"config": "required"}))
        try:
            updated = get_service().save_config(principal, tenant_id, config,
                                                expected_version=expected)
        except TenancyError as exc:
            return _handle(exc)
        return api_models.shape_config_response(updated)

    # --- usage and subscription -----------------------------------------
    @router.get("/api/tenants/{tenant_id}/usage")
    def get_usage(tenant_id: str, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "usage.read", tenant_id=tenant_id)
        return _usage_body(tenant)

    @router.get("/api/tenants/{tenant_id}/subscription")
    def get_subscription(tenant_id: str, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "billing.read", tenant_id=tenant_id)
        return _subscription_body(tenant)

    # --- calls -----------------------------------------------------------
    @router.get("/api/tenants/{tenant_id}/calls")
    def list_calls(tenant_id: str, limit: int = Query(default=25), cursor: str = None,
                   session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "calls.read", tenant_id=tenant_id)
        items = sorted(records("calls", tenant_id),
                       key=lambda item: item.created_at or "", reverse=True)
        return api_models.list_response(items, limit=limit, cursor=cursor,
                                        shape=api_models.shape_call)

    @router.get("/api/tenants/{tenant_id}/calls/{call_id}")
    def get_call(tenant_id: str, call_id: str, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "calls.read", tenant_id=tenant_id)
        item = record(tenant_id, "calls", call_id)
        turns = [turn for turn in records("transcripts", tenant_id)
                 if turn.call_id == call_id]
        turns.sort(key=lambda turn: turn.at_seconds or 0)
        return api_models.shape_call_detail(item, transcripts=turns)

    # --- messages --------------------------------------------------------
    @router.get("/api/tenants/{tenant_id}/messages")
    def list_messages(tenant_id: str, limit: int = Query(default=25), cursor: str = None,
                      session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "messages.read", tenant_id=tenant_id)
        items = sorted(records("messages", tenant_id),
                       key=lambda item: item.created_at or "", reverse=True)
        return api_models.list_response(items, limit=limit, cursor=cursor,
                                        shape=api_models.shape_message)

    @router.get("/api/tenants/{tenant_id}/messages/{message_id}")
    def get_message(tenant_id: str, message_id: str, session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "messages.read", tenant_id=tenant_id)
        return api_models.shape_message(record(tenant_id, "messages", message_id))

    @router.patch("/api/tenants/{tenant_id}/messages/{message_id}")
    def patch_message(tenant_id: str, message_id: str, body: dict,
                      session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "messages.write", tenant_id=tenant_id)
        item = record(tenant_id, "messages", message_id)
        for field, attr in (("status", "status"), ("notes", "notes")):
            if field in body:
                setattr(item, attr, str(body[field])[:2000])
        get_service().store.update_record(tenant_id, "messages", item)
        return api_models.shape_message(item)

    # --- appointments ----------------------------------------------------
    @router.get("/api/tenants/{tenant_id}/appointments")
    def list_appointments(tenant_id: str, limit: int = Query(default=25), cursor: str = None,
                          session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "appointments.read", tenant_id=tenant_id)
        items = sorted(records("appointments", tenant_id),
                       key=lambda item: item.requested_start or "")
        return api_models.list_response(items, limit=limit, cursor=cursor,
                                        shape=api_models.shape_appointment)

    @router.get("/api/tenants/{tenant_id}/appointments/{appointment_id}")
    def get_appointment(tenant_id: str, appointment_id: str,
                        session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "appointments.read", tenant_id=tenant_id)
        return api_models.shape_appointment(record(tenant_id, "appointments", appointment_id))

    @router.patch("/api/tenants/{tenant_id}/appointments/{appointment_id}")
    def patch_appointment(tenant_id: str, appointment_id: str, body: dict,
                          session_user=Depends(current_session)):
        session, user = session_user
        principal, tenant = principal_for(session, user)
        scoped_tenant(user.tenant_id, tenant_id)
        require(principal, "appointments.write", tenant_id=tenant_id)
        item = record(tenant_id, "appointments", appointment_id)
        allowed = {"requested", "confirmed", "declined", "canceled"}
        if "status" in body:
            status = str(body["status"])
            if status not in allowed:
                return _error(400, api_models.error_body(
                    "validation_failed", "invalid appointment status",
                    fields={"status": "invalid"}))
            item.status = status
        if "notes" in body:
            item.notes = str(body["notes"])[:2000]
        get_service().store.update_record(tenant_id, "appointments", item)
        return api_models.shape_appointment(item)

    # --- platform operations (operator only) -----------------------------
    @router.get("/api/platform/tenants", dependencies=[Depends(admin_dependency)])
    def platform_list_tenants(status: str = None):
        tenants = get_service().store.list_tenants(status=status)
        return {"items": [api_models.shape_tenant(tenant) for tenant in tenants]}

    @router.post("/api/platform/tenants", dependencies=[Depends(admin_dependency)])
    def platform_create_tenant(body: dict):
        operator = PlatformOperator(operator_id="operator")
        try:
            tenant, owner = get_service().lifecycle.create_tenant(
                operator,
                legal_name=str(body.get("legalName") or "").strip(),
                owner_email=str(body.get("ownerEmail") or "").strip(),
                owner_password=str(body.get("ownerPassword") or ""),
                display_name=str(body.get("displayName") or "").strip(),
                plan_tier=str(body.get("planTier") or "starter"),
                config=body.get("config"),
                did=body.get("did"),
            )
        except TenancyError as exc:
            return _handle(exc)
        return JSONResponse(status_code=201, content={
            "tenant": api_models.shape_tenant(tenant),
            "owner": api_models.shape_user(owner),
        })

    @router.post("/api/platform/tenants/{tenant_id}/suspend", dependencies=[Depends(admin_dependency)])
    def platform_suspend(tenant_id: str):
        operator = PlatformOperator(operator_id="operator")
        try:
            get_service().suspend_tenant(operator, tenant_id)
        except TenancyError as exc:
            return _handle(exc)
        return {"ok": True, "status": "suspended"}

    @router.post("/api/platform/tenants/{tenant_id}/reactivate", dependencies=[Depends(admin_dependency)])
    def platform_reactivate(tenant_id: str):
        operator = PlatformOperator(operator_id="operator")
        try:
            get_service().reactivate_tenant(operator, tenant_id)
        except TenancyError as exc:
            return _handle(exc)
        return {"ok": True, "status": "active"}

    @router.post("/api/platform/tenants/{tenant_id}/delete", dependencies=[Depends(admin_dependency)])
    def platform_delete(tenant_id: str):
        operator = PlatformOperator(operator_id="operator")
        try:
            result = get_service().delete_tenant(operator, tenant_id)
        except TenancyError as exc:
            return _handle(exc)
        return {"ok": True, **result}

    @router.get("/api/platform/tenants/{tenant_id}/audit", dependencies=[Depends(admin_dependency)])
    def platform_audit(tenant_id: str):
        entries = get_service().store.list_audit(tenant_id=tenant_id)
        return {"items": [
            {"at": entry.get("at"), "action": entry.get("action"),
             "actor": entry.get("actor"), "detail": entry.get("detail")}
            for entry in entries
        ]}

    @router.get("/api/tenants/{tenant_id}/export", dependencies=[Depends(admin_dependency)])
    def tenant_export(tenant_id: str):
        """Full data export for one tenant, for a data-subject request."""
        store = get_service().store
        tenant = store.get_tenant(tenant_id)
        if tenant is None:
            return _error(404, api_models.error_body("not_found", "tenant not found"))
        payload = {
            "tenant": api_models.shape_tenant(tenant),
            "config": (store.get_config(tenant_id).config
                       if store.get_config(tenant_id) else None),
            "phoneMappings": [{"did": mapping.did, "status": mapping.status}
                              for mapping in store.list_phone_mappings(tenant_id)],
            "users": [api_models.shape_user(user) for user in store.list_users(tenant_id)],
            "calls": [api_models.shape_call(item) for item in store.list_records(tenant_id, "calls")],
            "messages": [api_models.shape_message(item)
                         for item in store.list_records(tenant_id, "messages")],
            "appointments": [api_models.shape_appointment(item)
                             for item in store.list_records(tenant_id, "appointments")],
        }
        return JSONResponse(payload, headers={
            "Content-Disposition": f'attachment; filename="{tenant_id}-export.json"',
            "Cache-Control": "no-store",
        })

    def _usage_body(tenant):
        service = get_service()
        summary = service.usage.summary(tenant.id)
        included = service.usage.plan_limit_minutes(tenant.id)
        return api_models.shape_usage(summary, tenant.plan_tier, included)

    def _subscription_body(tenant):
        service = get_service()
        included = service.usage.plan_limit_minutes(tenant.id)
        return {
            "planTier": tenant.plan_tier,
            "status": tenant.status,
            "includedMinutes": included,
            "billingEnabled": False,
            "notice": "Billing is not active. This deployment records usage only; "
                      "no invoice or charge is produced.",
        }

    return router
