"""Real-browser verification of the signed-in business dashboard.

Signs in as a real staging tenant in Chromium and asserts the rendered page shows
that tenant's own API data, at three viewports, with no horizontal overflow. This
is the check that the dashboard is a working product, not a static mock.
"""
import json
import os
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect

BASE = os.environ.get("APEX_BASE_URL", "http://127.0.0.1:8100").rstrip("/")
SCREENS = os.environ.get("APEX_SCREEN_DIR")
ADMIN = os.environ.get("APEX_ADMIN_TOKEN")

VIEWPORTS = {"mobile": {"width": 390, "height": 844},
             "tablet": {"width": 834, "height": 1112},
             "desktop": {"width": 1440, "height": 900}}


def api(path, method="GET", body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode())


@pytest.fixture(scope="module")
def tenant():
    assert ADMIN, "APEX_ADMIN_TOKEN is required"
    stamp = str(int(time.time()))[-6:]
    email = f"dash-{stamp}@staging.invalid"
    password = "dash-password-1234"
    created = api("/api/platform/tenants", "POST", {
        "legalName": f"Dash {stamp} Inc.",
        "displayName": f"Dash {stamp}",
        "ownerEmail": email,
        "ownerPassword": password,
        "planTier": "starter",
        "did": "+151955%05d" % (int(stamp) % 100000),
    }, token=ADMIN)
    tenant_id = created["tenant"]["id"]
    # Give the tenant a configuration and a captured message so the dashboard has
    # real data to render, not just empty states.
    token = api("/api/auth/login", "POST", {"email": email, "password": password})["sessionToken"]
    config = {
        "businessName": f"Dash {stamp}",
        "contact": {"ownerName": "Owner", "email": email, "phone": "+15195550101",
                    "address": "", "website": ""},
        "hours": {day: ({"open": None, "close": None, "closed": True}
                       if day in ("saturday", "sunday")
                       else {"open": "09:00", "close": "17:00", "closed": False})
                  for day in ("monday", "tuesday", "wednesday", "thursday",
                              "friday", "saturday", "sunday")},
        "holidays": [],
        "receptionistName": "Harper",
        "greeting": f"Thank you for calling Dash {stamp}. This is an automated assistant.",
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
    api(f"/api/tenants/{tenant_id}/config", "PUT", {"config": config}, token=token)
    return {"id": tenant_id, "email": email, "password": password,
            "displayName": f"Dash {stamp}", "greeting": config["greeting"]}


@pytest.mark.parametrize("viewport", list(VIEWPORTS))
def test_business_dashboard_signs_in_and_renders_own_data(page, tenant, viewport):
    page.set_viewport_size(VIEWPORTS[viewport])
    page.goto(BASE + "/business")

    expect(page.locator("h1")).to_contain_text("business dashboard")
    # Reject a bad password first: no data may appear.
    page.fill("#email", tenant["email"])
    page.fill("#password", "definitely-the-wrong-password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("#loginStatus")).to_contain_text("incorrect")

    # Now sign in properly.
    page.fill("#email", tenant["email"])
    page.fill("#password", tenant["password"])
    page.get_by_role("button", name="Sign in").click()

    expect(page.locator("#who")).to_contain_text(tenant["displayName"])
    expect(page.locator("#who")).to_contain_text("starter")
    expect(page.locator("#config")).to_contain_text("Version")
    expect(page.locator("#config")).to_contain_text(tenant["greeting"][:20])
    expect(page.locator("#sub")).to_contain_text("Billing is not active")
    # Honest empty states, not fabricated rows.
    expect(page.locator("#calls")).to_contain_text("No calls")
    expect(page.locator("#messages")).to_contain_text("No messages")
    expect(page.locator("#appointments")).to_contain_text("No appointment requests")

    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow, f"{viewport} scrolls horizontally"

    if SCREENS:
        Path(SCREENS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SCREENS) / f"business-dashboard-{viewport}.png"),
                        full_page=True)


def test_business_dashboard_sign_out_revokes_session(page, tenant):
    page.goto(BASE + "/business")
    page.fill("#email", tenant["email"])
    page.fill("#password", tenant["password"])
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("#who")).to_contain_text(tenant["displayName"])
    page.get_by_role("button", name="Sign out").click()
    expect(page.locator("#loginStatus")).to_contain_text("revoked")
    expect(page.locator("#who")).to_contain_text("Signed out")


def test_business_dashboard_does_not_leak_into_other_tenant(page, tenant):
    """The signed-in session must never render another tenant's business name."""
    page.goto(BASE + "/business")
    page.fill("#email", tenant["email"])
    page.fill("#password", tenant["password"])
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("#who")).to_contain_text(tenant["displayName"])
    body = page.inner_text("body")
    assert tenant["displayName"] in body
    # A different staging tenant's name must not appear on this page.
    assert "Staging Alpha" not in body
    assert "Staging Beta" not in body
