"""Release gates for the ApexVoice pilot.

Two invariants that must hold before any live call is approved:

1. Production hostname validation cannot be weakened by test-only configuration.
   Test scaffolding sets env vars; nothing in the test setup may widen the
   production allowlist or introduce a wildcard.

2. The spend ceiling is a CAD figure. The pilot was approved as $5.00 CAD. The
   admission path debits USD model costs, so the USD cap must be the CAD ceiling
   converted at the audited rate, less a conservative allowance for FX drift and
   fees -- never the raw CAD number relabelled as USD.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
import trusted_proxy  # noqa: E402  (root is on sys.path under pytest's rootdir)


# ---------------------------------------------------------------------------
# 1. Production host validation cannot be weakened by tests
# ---------------------------------------------------------------------------

def test_wildcard_host_is_never_trusted():
    """No spelling of a wildcard may pass the allowlist."""
    for wildcard in ("*", "*.harbourandmain.com", "*harbourandmain.com", "*:*"):
        assert trusted_proxy.host_is_trusted(wildcard) is False, wildcard


def test_production_allowlist_is_fixed_regardless_of_test_env():
    """Test-only env must not be able to remove the production hosts."""
    original = {k: os.environ.get(k) for k in ("APEX_ALLOWED_HOSTS", "PUBLIC_URL")}
    try:
        os.environ["APEX_ALLOWED_HOSTS"] = "testonly.example,127.0.0.1"
        os.environ["PUBLIC_URL"] = "http://testserver"
        hosts = trusted_proxy.allowed_hosts()
        # The production names are compiled into the module, not read from env.
        assert "apex.harbourandmain.com" in hosts
        assert "apex-staging.harbourandmain.com" in hosts
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_env_cannot_widen_alignment_to_a_spoofed_host():
    """APEX_ALLOWED_HOSTS can add operator hosts but cannot be used with a wildcard."""
    original = os.environ.get("APEX_ALLOWED_HOSTS")
    try:
        os.environ["APEX_ALLOWED_HOSTS"] = "*"
        assert trusted_proxy.host_is_trusted("attacker.example") is False
    finally:
        if original is None:
            os.environ.pop("APEX_ALLOWED_HOSTS", None)
        else:
            os.environ["APEX_ALLOWED_HOSTS"] = original


def test_no_forwarded_allow_ips_wildcard_in_image_or_docs():
    """The image must not trust forwarded headers from everywhere."""
    dockerfile = (REPO / "Dockerfile").read_text()
    assert '--forwarded-allow-ips "*"' not in dockerfile
    assert "APEX_FORWARDED_ALLOW_IPS" in dockerfile


def test_all_three_routes_use_the_validated_helper():
    """A new route must not reintroduce the unvalidated reconstruction."""
    app = (REPO / "app.py").read_text()
    assert app.count("safe_public_webhook_url(str(request.url)") >= 3
    assert "pub_url = reconstruct_public_webhook_url(" not in app
    for route in ("/webhooks/signalwire/voice",
                  "/webhooks/signalwire/gather",
                  "/webhooks/signalwire/status"):
        assert route in app, route


def test_signature_verification_fails_closed_without_a_key():
    """No signing key configured must mean reject, never accept."""
    from telephony import TelephonyGateway
    gateway = TelephonyGateway(public_url="https://apex.harbourandmain.com")
    assert gateway.verify_signalwire_webhook(
        "https://apex.harbourandmain.com/webhooks/signalwire/voice",
        {"CallSid": "CA1"},
        "CallSid=CA1",
        {"x-signalwire-sha256-signature": "deadbeef"},
    ) is False


# ---------------------------------------------------------------------------
# 2. Budget currency
# ---------------------------------------------------------------------------

def _clean_settings():
    """Build settings with no inherited budget env.

    Other suites in this repo mutate MONTHLY_BUDGET_LIMIT_USD in os.environ
    (test_soak_simulated_calls.py raises it) and never restore it. A release
    gate must measure the shipped default, not a sibling test's leftover, so
    the budget keys are scrubbed before constructing settings.
    """
    from config import AppSettings
    saved = {}
    for key in ("MONTHLY_BUDGET_LIMIT_USD", "MONTHLY_BUDGET_LIMIT_CAD",
                "BUDGET_FX_USD_CAD", "BUDGET_FX_WORST_CASE_USD_CAD"):
        saved[key] = os.environ.pop(key, None)
    try:
        return AppSettings()
    finally:
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value


def test_budget_usd_is_the_cad_ceiling_converted_not_relabelled():
    """$5.00 CAD must not be enforced as $5.00 USD."""
    fresh = _clean_settings()
    # 5.00 CAD / 1.36 = 3.6765 USD; with the allowance the default sits below that.
    assert fresh.MONTHLY_BUDGET_LIMIT_USD < 5.00, (
        "USD cap must be strictly below the CAD ceiling, or CAD spend can exceed "
        f"the approved pilot cap (got {fresh.MONTHLY_BUDGET_LIMIT_USD})"
    )
    assert fresh.MONTHLY_BUDGET_LIMIT_USD <= 5.00 / 1.36
    # And it must not be so tight that the approved 10-call pilot cannot run.
    # 10 calls x 180 s = 30 min at 0.135 CAD/min = 4.05 CAD = 2.98 USD.
    assert fresh.MONTHLY_BUDGET_LIMIT_USD > 2.98, (
        "cap must still admit the approved 10-call pilot"
    )


def test_budget_conversion_stays_under_the_cad_ceiling_across_fx_drift():
    """A weaker CAD must not silently breach the approved ceiling."""
    fresh = _clean_settings()
    for fx in (1.36, 1.37, 1.38, 1.39, fresh.BUDGET_FX_WORST_CASE_USD_CAD):
        cad_spend = fresh.MONTHLY_BUDGET_LIMIT_USD * fx
        assert cad_spend <= 5.00 + 1e-9, f"at FX {fx} the cap is {cad_spend:.2f} CAD"


def test_cad_ceiling_is_recorded_and_matches_the_pilot_plan():
    assert _clean_settings().MONTHLY_BUDGET_LIMIT_CAD == 5.00
    plan = (REPO / "docs" / "LIVE_PILOT_PROPOSAL.md").read_text()
    assert "10" in plan
    assert "CAD" in plan


# ---------------------------------------------------------------------------
# 3. The ceiling must cover ALL provider charges
# ---------------------------------------------------------------------------

# Audited all-in rate from voice/cost_model.json meta.audit_reference.
AUDITED_CAD_PER_MINUTE = 0.135


def _debited_usd_per_minute():
    """What the budget actually debits per minute (what settlement books)."""
    from voice_engine import VoiceEngine
    one_minute = VoiceEngine.calculate_call_cost(60, provider="signalwire")
    return one_minute["cost_total"]


def test_debited_cost_covers_every_provider_line():
    """Settlement must book telephony, STT, LLM and TTS -- not just some."""
    from voice_engine import VoiceEngine
    one = VoiceEngine.calculate_call_cost(60, provider="signalwire")
    for line in ("cost_telephony", "cost_stt", "cost_llm", "cost_tts"):
        assert one[line] > 0, f"{line} is zero, so a provider charge is not costed"
    component_sum = (one["cost_telephony"] + one["cost_stt"]
                     + one["cost_llm"] + one["cost_tts"])
    assert abs(component_sum - one["cost_total"]) < 1e-6


def test_debited_rate_is_not_below_the_audited_rate():
    """The enforced charge must not understate audited cost.

    This is a REAL, UNRESOLVED GAP, pinned here so it cannot be forgotten.

    calculate_call_cost books 0.0268 USD/min (0.0364 CAD at 1.36). The audited
    all-in model is 0.135 CAD/min = 0.0993 USD at 1.36. The budget therefore
    under-debits by about 3.7x, which means the $5.00 CAD ceiling admits roughly
    133 minutes rather than the 36 minutes it is supposed to cap at.

    When the cost model is corrected to the audited rate, this test flips to
    passing and should be deleted (its purpose is served). Until then it is a
    deliberate failure marker for release approval.
    """
    debited = _debited_usd_per_minute()
    audited_usd = AUDITED_CAD_PER_MINUTE / 1.36
    assert debited >= audited_usd * 0.999, (
        f"settlement books {debited:.4f} USD/min but the audited all-in cost is "
        f"{audited_usd:.4f} USD/min ({AUDITED_CAD_PER_MINUTE} CAD/min). The CAD "
        f"ceiling is expressed in the wrong unit basis, so real spend can reach "
        f"~{audited_usd/debited:.1f}x the approved cap before admission stops."
    )
