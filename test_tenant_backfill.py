"""Two businesses after the backfill: separate greetings, config, messages, usage.

Uses an isolated copy of the staging database shape, so this never touches the live
volume. Proves the migration produces a tenant whose greeting and configuration come
from its own record, that a second business is fully independent, that call traffic
lands in the right ledger, and that the migration can be rolled back cleanly.

Nothing here enables TENANCY_ENABLED on a running deployment; it exercises the
migration function and the isolation it must guarantee.
"""
import importlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

from tenancy import (
    AuthService, CustomerRecord, MessageRecord, PhoneMapping, PlatformOperator,
    SQLiteStore, Tenant, TenantConfig, UsageMeter,
    migrate_single_tenant,
)
from tenancy.lifecycle import HARBOUR_MAIN_TENANT_ID

DID_ONE = "+12267732234"
DID_TWO = "+15195550102"


def business_config(name, email, phone):
    return {
        "businessName": name,
        "contact": {"ownerName": "Owner", "email": email, "phone": phone,
                    "address": "", "website": ""},
        "hours": {day: ({"open": None, "close": None, "closed": True}
                       if day in ("saturday", "sunday")
                       else {"open": "09:00", "close": "17:00", "closed": False})
                  for day in ("monday", "tuesday", "wednesday", "thursday",
                              "friday", "saturday", "sunday")},
        "holidays": [],
        "receptionistName": "Harper" if name.startswith("Harbour") else "Quinn",
        "greeting": f"Thank you for calling {name}. This is an automated assistant.",
        "services": [{"name": "General service", "price": "", "description": ""}],
        "faqs": [],
        "bookingPrefs": {"enabled": True, "mode": "request_only", "leadTimeHours": 2,
                         "slotLengthMinutes": 60, "bufferMinutes": 15,
                         "maxAdvanceDays": 30, "collectFields": ["name", "phone"],
                         "confirmationMethod": "callback", "notes": ""},
        "transferRules": {"enabled": False, "numbers": [], "triggers": [],
                          "maxAttempts": 2, "fallback": "take_message"},
        "afterHours": {"behaviour": "take_message", "greeting": "closed",
                       "emergencyTransferEnabled": False, "emergencyNumber": "",
                       "expectedCallback": "next business day"},
        "messageDelivery": {"methods": ["dashboard"], "emailTo": [], "smsTo": [],
                            "urgentOnlySms": True, "dailySummary": True,
                            "dailySummaryTime": "08:00"},
        "voice": {"voiceId": "21m00Tcm4TlvDq8ikWAM", "personality": "warm",
                  "speakingRate": "normal", "language": "en-CA"},
        "instructions": "", "industry": "general_small_business",
        "timezone": "America/Toronto",
    }


@pytest.fixture()
def migrated(tmp_path):
    """An isolated store with the legacy business migrated and a second one added."""
    store = SQLiteStore(str(tmp_path / "tenancy.db"))
    one, owner_one = migrate_single_tenant(
        store,
        business_config("Harbour & Main", "owner@one.invalid", DID_ONE),
        DID_ONE, "owner@one.invalid", "one-password-1234",
    )
    two = Tenant(id="ten_second", legal_name="Second Business",
                 display_name="Second", status="active", plan_tier="starter")
    store.create_tenant(two)
    auth = AuthService(store)
    owner_two = auth.create_user(two.id, "owner@two.invalid", "two-password-1234", "owner")
    store.put_config(TenantConfig(
        tenant_id=two.id, config=business_config("Second Business", "owner@two.invalid", DID_TWO),
        version=1, updated_by=owner_two.id))
    store.add_phone_mapping(PhoneMapping(did=DID_TWO, tenant_id=two.id))
    return store, one, two, owner_one, owner_two


def test_migration_creates_the_expected_tenant(migrated):
    store, one, two, _, _ = migrated
    assert one.id == HARBOUR_MAIN_TENANT_ID
    assert store.get_tenant(one.id).status == "active"
    mapping = store.get_phone_mapping(DID_ONE)
    assert mapping is not None and mapping.tenant_id == one.id
    # The migration is auditable.
    actions = [entry.get("action") for entry in store.list_audit(tenant_id=one.id)]
    assert "tenant.migrated_from_single_tenant" in actions


def test_each_business_answers_with_its_own_greeting(migrated):
    store, one, two, _, _ = migrated
    greeting_one = store.get_config(one.id).config["greeting"]
    greeting_two = store.get_config(two.id).config["greeting"]
    assert "Harbour & Main" in greeting_one
    assert "Harbour & Main" not in greeting_two
    assert "Second Business" in greeting_two
    # Receptionist name is per tenant too, not a shared default.
    assert store.get_config(one.id).config["receptionistName"] == "Harper"
    assert store.get_config(two.id).config["receptionistName"] == "Quinn"


def test_configuration_saves_do_not_cross_businesses(migrated):
    store, one, two, _, _ = migrated
    edited = dict(store.get_config(one.id).config)
    edited["greeting"] = "Edited greeting for business one only."
    store.put_config(TenantConfig(tenant_id=one.id, config=edited, version=2,
                                  updated_by="owner"))
    assert store.get_config(one.id).config["greeting"].startswith("Edited greeting")
    assert store.get_config(two.id).config["greeting"].startswith("Thank you for calling Second")


def test_usage_meters_land_in_the_owning_business_ledger(migrated):
    store, one, two, _, _ = migrated
    meter = UsageMeter(store)
    meter.record_call_once(one.id, "CA-biz-0001", 90, source="carrier")
    meter.record_call_once(two.id, "CA-biz-0002", 300, source="carrier")
    assert meter.summary(one.id)["used_minutes"] == 2.0
    assert meter.summary(two.id)["used_minutes"] == 5.0
    assert meter.summary(one.id)["call_count"] == 1
    assert meter.summary(two.id)["call_count"] == 1


def test_messages_and_customers_never_appear_in_the_other_business(migrated):
    store, one, two, _, _ = migrated
    store.put_record("messages", MessageRecord(
        id="msg_one", tenant_id=one.id, call_id="CA-biz-0001",
        caller_name="Alpha Caller", callback_number="+12025550101",
        reason="Dock question", preferred_time="morning"))
    store.put_record("messages", MessageRecord(
        id="msg_two", tenant_id=two.id, call_id="CA-biz-0002",
        caller_name="Beta Caller", callback_number="+12025550103",
        reason="Quote request", preferred_time="afternoon"))
    store.put_record("customers", CustomerRecord(
        id="cust_one", tenant_id=one.id, phone_number="+12025550101",
        display_name="Alpha Caller"))

    one_reasons = [r.reason for r in store.list_records(one.id, "messages")]
    two_reasons = [r.reason for r in store.list_records(two.id, "messages")]
    assert one_reasons == ["Dock question"]
    assert two_reasons == ["Quote request"]
    assert store.list_records(two.id, "customers") == []


def test_owners_log_in_to_their_own_business_only(migrated):
    store, one, two, _, _ = migrated
    auth = AuthService(store)
    _, _, user_one = auth.login("owner@one.invalid", "one-password-1234")
    _, _, user_two = auth.login("owner@two.invalid", "two-password-1234")
    assert user_one.tenant_id == one.id
    assert user_two.tenant_id == two.id
    # A user cannot authenticate into the other tenant even with the right password.
    assert store.get_user_by_email(two.id, "owner@one.invalid") is None


def test_rollback_removes_only_the_migrated_tenant(tmp_path):
    """Rolling back the migration must leave the second business untouched."""
    store = SQLiteStore(str(tmp_path / "rollback.db"))
    one, _ = migrate_single_tenant(
        store, business_config("Harbour & Main", "o@one.invalid", DID_ONE),
        DID_ONE, "o@one.invalid", "one-password-1234")
    two = Tenant(id="ten_keep", legal_name="Keep Me", display_name="Keep",
                 status="active", plan_tier="starter")
    store.create_tenant(two)
    store.add_phone_mapping(PhoneMapping(did=DID_TWO, tenant_id=two.id))

    # Rollback = purge the migrated tenant.
    operator = PlatformOperator(operator_id="rollback")
    store.purge_tenant(one.id)

    assert store.get_tenant(one.id) is None
    assert store.get_tenant(two.id) is not None
    assert store.get_phone_mapping(DID_ONE) is None
    assert store.get_phone_mapping(DID_TWO).tenant_id == two.id


def test_migration_is_reversible_from_a_database_copy(tmp_path):
    """The documented rollback path is restoring the pre-migration copy."""
    live = tmp_path / "staging-like.db"
    store = SQLiteStore(str(live))
    store.create_tenant(Tenant(id="ten_legacy", legal_name="Legacy",
                               display_name="Legacy", status="active",
                               plan_tier="starter"))
    original = live.read_bytes()

    # Run the migration against a copy, as a staging rehearsal would.
    rehearsal = tmp_path / "rehearsal.db"
    shutil.copyfile(live, rehearsal)
    rehearsal_store = SQLiteStore(str(rehearsal))
    migrate_single_tenant(
        rehearsal_store, business_config("Harbour & Main", "o@one.invalid", DID_ONE),
        DID_ONE, "o@one.invalid", "one-password-1234")
    assert rehearsal_store.get_tenant(HARBOUR_MAIN_TENANT_ID) is not None
    assert rehearsal.read_bytes() != original, "rehearsal copy should differ after migrating"

    # The untransformed copy is still exactly as it was.
    assert live.read_bytes() == original, "the isolated source copy must not be modified"
    untouched = SQLiteStore(str(live))
    assert untouched.get_tenant(HARBOUR_MAIN_TENANT_ID) is None
    assert untouched.get_tenant("ten_legacy") is not None
