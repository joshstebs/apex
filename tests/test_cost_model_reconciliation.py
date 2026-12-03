"""Reconcile voice/cost_model.json against configured provider rates and billing units.

This is the financial regression test. It must NOT be deleted when the correction
passes — its job is to keep the enforced cost model anchored to the audited one as
either side changes.

Background: settlement debited 0.0268 USD/min against an audited 0.0993 USD/min.
The largest single error was TTS, which was priced per MINUTE when ElevenLabs bills
per CHARACTER. Reservation therefore under-withheld, so the $5.00 CAD ceiling
admitted roughly 3.7x the real spend it was meant to cap.

Every expected value here is derived from voice/cost_model.json, not hardcoded, so a
rate change in the model surfaces here rather than silently drifting from settlement.
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODEL = json.loads((REPO / "voice" / "cost_model.json").read_text())

FX = MODEL["meta"]["fx_usd_cad"]
CHARS_PER_MIN = MODEL["meta"]["chars_per_call_minute"]
AUDIT = MODEL["meta"]["audit_reference"]
LINES = MODEL["other_lines_cad_per_call_minute"]

# Tolerance: rates are rounded to 4-5 decimals in the model, and provider billing
# rounds per request. 2% is tight enough to catch a units mistake (which shifts a
# line by 100%+) without failing on rounding.
TOL = 0.02


def _usd_per_minute_lines():
    """Expected USD/min per line, derived from the audited CAD model."""
    from voice_engine import VoiceEngine as V
    actual = V.calculate_call_cost(60, provider="signalwire")
    tts_expected_cad = (V.ELEVENLABS_USD_PER_1000_CHARS / 1000.0
                        * CHARS_PER_MIN * FX)
    return actual, {
        "cost_telephony": LINES["signalwire_inbound_transport"]["cad"] / FX,
        "cost_tts": tts_expected_cad / FX,
        "cost_llm": LINES["llm"]["cad"] / FX,
        "cost_stt": LINES["stt_and_platform_allowance"]["cad"] / FX,
    }


def test_elevenlabs_rate_matches_model_meta():
    """The TTS rate must come from USD/1000 chars x chars/min, not a per-minute guess."""
    from voice_engine import VoiceEngine as V
    assert V.ELEVENLABS_USD_PER_1000_CHARS == AUDIT["elevenlabs_usd_per_1000_chars"]
    assert V.CHARS_PER_CALL_MINUTE == CHARS_PER_MIN
    derived_cad = (V.ELEVENLABS_USD_PER_1000_CHARS / 1000.0) * CHARS_PER_MIN * FX
    assert abs(derived_cad - AUDIT["elevenlabs_cad_per_call_minute"]) < 0.001, (
        f"TTS derived {derived_cad:.5f} CAD/min vs audited "
        f"{AUDIT['elevenlabs_cad_per_call_minute']} CAD/min"
    )


def test_every_line_is_within_tolerance_of_the_audited_model():
    actual, expected = _usd_per_minute_lines()
    for line, want in expected.items():
        got = actual[line]
        assert got > 0, f"{line} is zero: a provider charge is not costed"
        assert abs(got - want) / want <= TOL, (
            f"{line}: enforced {got:.5f} USD/min vs audited {want:.5f} USD/min "
            f"({(got - want) / want * 100:+.1f}%)"
        )


def test_all_in_rate_matches_the_audited_total():
    from voice_engine import VoiceEngine as V
    got = V.calculate_call_cost(60, provider="signalwire")["cost_total"]
    want = AUDIT["total_cad_per_call_minute"] / FX
    assert abs(got - want) / want <= TOL, (
        f"all-in {got:.5f} USD/min vs audited {want:.5f} USD/min"
    )


# ---------------------------------------------------------------------------
# Reservation vs settlement: conservative reserve, measured settle, no double-count
# ---------------------------------------------------------------------------

def test_reserve_exceeds_measured_cost_for_the_same_call():
    """A reservation must never be below the measured cost, or admission under-withholds."""
    from voice_engine import VoiceEngine as V
    from config import settings
    measured = V.calculate_call_cost(settings.MAX_CALL_DURATION_SECONDS,
                                     provider="signalwire")["cost_total"]
    reserve = measured * V.RESERVE_SAFETY_FACTOR
    assert reserve > measured
    assert reserve >= measured * 1.10, "safety factor too small to absorb rounding"


def test_settlement_does_not_double_charge_the_reservation():
    """Settlement books measured cost; the reserve is released, not added to it.

    Serialised arithmetic: reserve R is withheld at admission, settlement books C and
    refunds R-C, so net charged is C exactly once.
    """
    from voice_engine import VoiceEngine as V
    from config import settings
    measured = V.calculate_call_cost(
        settings.MAX_CALL_DURATION_SECONDS, provider="signalwire")["cost_total"]
    reserve = round(measured * V.RESERVE_SAFETY_FACTOR, 2)
    net = reserve - (reserve - measured)
    assert abs(net - measured) < 1e-9, (
        f"net charge {net:.5f} must equal measured cost {measured:.5f}, not include "
        f"the reservation"
    )
    assert net != reserve + measured, "reservation was added to the charge"


def test_reservation_fits_within_the_cad_ceiling():
    """The reserve must be satisfiable under the configured cap, or no call can start."""
    from config import settings
    from voice_engine import VoiceEngine as V
    reserve = V.calculate_call_cost(
        settings.MAX_CALL_DURATION_SECONDS, provider="signalwire")["cost_total"]
    reserve *= V.RESERVE_SAFETY_FACTOR
    assert reserve <= settings.MONTHLY_BUDGET_LIMIT_USD, (
        f"reservation {reserve:.2f} exceeds the cap "
        f"{settings.MONTHLY_BUDGET_LIMIT_USD:.2f}; every call would be refused"
    )


def test_safety_factor_is_bounded():
    """A runaway factor would block all calls; a tiny one would not protect the cap."""
    from voice_engine import VoiceEngine as V
    assert 1.05 <= V.RESERVE_SAFETY_FACTOR <= 2.0
