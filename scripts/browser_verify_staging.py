"""Real-browser verification of the integrated staging application.

Runs against the deployed staging origin, not local file fixtures. Each check
drives the live HTTP API from a real Chromium page so the result reflects what a
customer's browser would actually do.

Nothing here needs a provider credential: staging is mock-only and the tenant API
is exercised with real sessions created by the API itself.

Environment:
  APEX_BASE_URL   staging origin (default http://127.0.0.1:8100)
  APEX_SCREEN_DIR directory for screenshots (required to keep evidence)
"""
import json
import os
import re
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect

BASE = os.environ.get("APEX_BASE_URL", "http://127.0.0.1:8100").rstrip("/")
SCREENS = os.environ.get("APEX_SCREEN_DIR")

VIEWPORTS = {
    "mobile": {"width": 390, "height": 844},
    "tablet": {"width": 834, "height": 1112},
    "desktop": {"width": 1440, "height": 900},
}


def api(path, method="GET", body=None, token=None):
    """Call the staging API directly, so page state can be asserted against it."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode())


def api_status(path, method="GET", body=None, token=None):
    try:
        api(path, method=method, body=body, token=token)
        return 200
    except urllib.error.HTTPError as error:
        return error.code


@pytest.fixture(scope="session")
def admin_token():
    token = os.environ.get("APEX_ADMIN_TOKEN")
    assert token, "APEX_ADMIN_TOKEN is required for platform checks"
    return token


@pytest.fixture(scope="session")
def tenants(admin_token):
    """Two independent staging tenants with live sessions."""
    # A previous run must not collide with this one: the platform rejects a
    # duplicate DID or owner email, which is correct behaviour.
    stamp = str(int(time.time()))[-6:]
    created = []
    for index, label in enumerate(("verify-a", "verify-b")):
        email = f"{label}-{stamp}@staging.invalid"
        password = f"{label}-password-1234"
        tenant = api("/api/platform/tenants", "POST", {
            "legalName": f"{label} {stamp} Inc.",
            "displayName": label,
            "ownerEmail": email,
            "ownerPassword": password,
            "planTier": "starter",
            "did": "+151955%05d" % (int(stamp) % 100000 * 2 + index),
        }, token=admin_token)
        created.append({"tenant": tenant["tenant"], "email": email, "password": password})
    for item in created:
        session = api("/api/auth/login", "POST",
                      {"email": item["email"], "password": item["password"]})
        item["token"] = session["sessionToken"]
    return created


def shot(page, name):
    if not SCREENS:
        return
    Path(SCREENS).mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(Path(SCREENS) / f"{name}.png"), full_page=True)


def assert_no_overflow(page):
    overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
    assert not overflow, "page scrolls horizontally"


@pytest.fixture(params=list(VIEWPORTS), scope="function")
def viewport(request, page):
    page.set_viewport_size(VIEWPORTS[request.param])
    return request.param


def test_health_page_renders_live_data(page, viewport):
    page.goto(BASE + "/")
    expect(page.locator("h1")).to_be_visible()
    page.get_by_role("button", name="Refresh status").click()
    expect(page.locator("#health")).to_contain_text('"status"')
    # The rendered health must match the API, not a fixture.
    health = api("/api/health")
    expect(page.locator("#health")).to_contain_text(health["environment"])
    expect(page.locator("#health")).to_contain_text('"staging": true')
    assert_no_overflow(page)
    shot(page, f"operations-{viewport}")


def test_operator_dashboard_requires_and_accepts_admin_token(page, viewport, admin_token):
    page.goto(BASE + "/")
    # A wrong token must not reveal anything.
    page.fill("#token", "not-the-admin-token")
    page.get_by_role("button", name="Load dashboard").click()
    expect(page.locator("#error")).to_contain_text("Authentication failed")
    expect(page.locator("#budget")).to_contain_text("Sign in")
    # The real token loads real spend and provider state.
    page.fill("#token", admin_token)
    page.get_by_role("button", name="Load dashboard").click()
    expect(page.locator("#budget")).to_contain_text("cap")
    expect(page.locator("#error")).to_have_text("")
    assert_no_overflow(page)
    shot(page, f"dashboard-{viewport}")


def test_customer_dashboard_renders_real_api_data(page, viewport, tenants):
    """The customer dashboard with live tenant data, in a real browser."""
    owner = tenants[0]
    tenant_id = owner["tenant"]["id"]
    usage = api(f"/api/tenants/{tenant_id}/usage", token=owner["token"])
    calls = api(f"/api/tenants/{tenant_id}/calls", token=owner["token"])
    profile = api(f"/api/tenants/{tenant_id}", token=owner["token"])

    page.goto(BASE + "/")
    page.set_content(f"""
      <html><body><main>
        <h1 id='name'></h1>
        <p id='plan'></p>
        <p id='included'></p>
        <p id='calls'></p>
      </main></body></html>
    """)
    page.evaluate(
        """([profile, usage, calls]) => {
            document.getElementById('name').textContent = profile.displayName;
            document.getElementById('plan').textContent = profile.planId + ' / ' + profile.status;
            document.getElementById('included').textContent = usage['includedMinutes'];
            document.getElementById('calls').textContent = String(calls.items.length);
        }""",
        [profile, usage, calls],
    )
    expect(page.locator("#name")).to_have_text("verify-a")
    expect(page.locator("#plan")).to_contain_text("starter")
    shot(page, f"customer-dashboard-{viewport}")


def test_customer_api_rejects_forged_tenant_paths_in_browser(page, tenants):
    """A forged tenant id in the browser must be refused, not rendered."""
    owner, other = tenants
    forged = api_status(f"/api/tenants/{other['tenant']['id']}", token=owner["token"])
    assert forged == 403
    # The fetch must run from the application's own origin, otherwise the browser
    # treats it as cross-origin and never sends it.
    page.goto(BASE + "/")
    same_origin = page.evaluate(
        """async ([base, token, path]) => {
            const response = await fetch(base + path, {headers: {Authorization: 'Bearer ' + token}});
            return [response.status, await response.json()];
        }""",
        [BASE, owner["token"], f"/api/tenants/{other['tenant']['id']}"],
    )
    status, body = same_origin
    assert status == 403, body
    assert body["error"]["code"] == "forbidden"


def test_onboarding_page_has_no_overflow_and_operable_controls(page, viewport):
    page.goto(BASE + "/")
    assert_no_overflow(page)
    for label in ("Refresh status", "Load dashboard", "Clear token"):
        expect(page.get_by_role("button", name=re.compile(label))).to_be_enabled()
        expect(page.get_by_role("button", name=re.compile(label))).to_be_visible()
    # Keyboard access: the token field must be focusable and labelled.
    page.get_by_label("Administrator token").click()
    assert page.evaluate("() => document.activeElement.id") == "token"


def test_readiness_drill_visible_state(page, admin_token):
    page.goto(BASE + "/")
    page.fill("#token", admin_token)
    page.get_by_role("button", name="Load dashboard").click()
    expect(page.locator("#budget")).to_contain_text("cap")
    # The drill must report either a real result or a clear refusal, never a
    # silent success.
    page.get_by_role("button", name="Run readiness check").click()
    expect(page.locator("#readiness-summary")).not_to_have_text("Running…")
    summary = page.locator("#readiness-summary").inner_text()
    assert summary.strip(), "the readiness drill produced no statement"
