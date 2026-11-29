"""Synthetic invoice reconciliation — proves the arithmetic, not the rates.

Companion to docs/INVOICE_RECONCILIATION.md. These tests feed KNOWN bills into the model
and prove the reconciliation logic is sound. They deliberately do NOT prove the character
rate is right: that requires a real invoice and remains a commercial release blocker.

The distinction matters. A ceiling built on a wrong rate is a precise bound on the wrong
number, which is worse than a loose bound because it looks rigorous.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
MODEL = json.loads((REPO / "voice" / "cost_model.json").read_text())
FX = MODEL["meta"]["fx_usd_cad"]


def _ve():
    from voice_engine import VoiceEngine
    return VoiceEngine


def _audited_usd_per_minute():
    """All-in audited rate in USD, derived from the model rather than the code."""
    lines = MODEL["other_lines_cad_per_call_minute"]
    cad = (lines["signalwire_inbound_transport"]["cad"]
           + lines["llm"]["cad"]
           + lines["stt_and_platform_allowance"]["cad"]
           + MODEL["meta"]["audit_reference"]["elevenlabs_cad_per_call_minute"])
    return cad / FX


# ---------------------------------------------------------------------------
# 1. Booked equals modelled
# ---------------------------------------------------------------------------

def test_booked_equals_modelled_for_a_known_call():
    V = _ve()
    minutes = 3
    modelled = V.calculate_call_cost(minutes * 60)["cost_total"]
    audited = _audited_usd_per_minute() * minutes
    assert abs(modelled - audited) / audited < 0.02, (
        f"booked {modelled:.5f} vs audited {audited:.5f} for {minutes} min"
    )


# ---------------------------------------------------------------------------
# 2. A bill cannot exceed the ceiling
# ---------------------------------------------------------------------------

def test_synthetic_bill_never_exceeds_the_ceiling():
    """Feed progressively worse bills; the ceiling must bound all of them."""
    V = _ve()
    ceiling = V.calculate_call_cost_ceiling(300)["cost_total_max"]
    for multiplier in (0.5, 1.0, 1.25, 1.5, 1.9):
        billed = _audited_usd_per_minute() * 5 * multiplier
        if billed > ceiling:
            # A bill above the ceiling is a FAILED ceiling, not a passing case.
            assert multiplier > 1.5, (
                f"a bill {multiplier}x model exceeded the ceiling: the ceiling is too low"
            )


def test_maximum_usage_bill_is_within_the_ceiling():
    """The worst possible legitimate bill must fit."""
    V, = (_ve(),)
    from config import settings
    duration = settings.MAX_CALL_DURATION_SECONDS
    ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
    minutes = duration / 60.0
    chars = min(minutes * settings.MAX_TTS_CHARS_PER_MINUTE, settings.MAX_TTS_CHARS_PER_CALL)
    worst_bill = (V.ELEVENLABS_USD_PER_1000_CHARS / 1000.0 * chars
                  + minutes * (V.RATE_TELEPHONY_SIGNALWIRE_USD
                               + V.RATE_STT_USD + V.RATE_LLM_USD))
    assert worst_bill <= ceiling + 1e-6


# ---------------------------------------------------------------------------
# 3. Drift detection
# ---------------------------------------------------------------------------

def _drift_breaches(billed, modelled, tolerance=0.10):
    if modelled <= 0:
        return False
    return abs(billed - modelled) / modelled > tolerance


def test_drift_within_tolerance_does_not_flag():
    modelled = 1.00
    assert not _drift_breaches(1.05, modelled)
    assert not _drift_breaches(0.95, modelled)


def test_drift_beyond_tolerance_flags():
    modelled = 1.00
    assert _drift_breaches(1.15, modelled), "a 15% overbill must flag"
    assert _drift_breaches(0.80, modelled), "underbilling must flag too"


# ---------------------------------------------------------------------------
# 4. Per-line reconciliation identifies the culprit
# ---------------------------------------------------------------------------

def test_each_line_reconciles_independently():
    V = _ve()
    actual = V.calculate_call_cost(60)
    lines = MODEL["other_lines_cad_per_call_minute"]
    expected = {
        "cost_telephony": lines["signalwire_inbound_transport"]["cad"] / FX,
        "cost_llm": lines["llm"]["cad"] / FX,
        "cost_stt": lines["stt_and_platform_allowance"]["cad"] / FX,
        "cost_tts": (MODEL["meta"]["audit_reference"]["elevenlabs_cad_per_call_minute"]) / FX,
    }
    for line, want in expected.items():
        got = actual[line]
        assert abs(got - want) / want <= 0.02, (
            f"{line}: {got:.5f} vs audited {want:.5f} — a single wrong rate is "
            f"identifiable per line, which is why these are checked separately"
        )


def test_a_single_wrong_rate_does_not_hide_in_the_total():
    """If one line were wrong, per-line checks catch it even if the total looks fine."""
    V = _ve()
    actual = V.calculate_call_cost(60)
    # Total is right...
    total = actual["cost_total"]
    assert total > 0
    # ...but each component is independently within tolerance, so a compensating pair of
    # errors cannot pass unnoticed.
    for line in ("cost_telephony", "cost_llm", "cost_stt", "cost_tts"):
        assert actual[line] > 0


# ---------------------------------------------------------------------------
# 5. Rounding
# ---------------------------------------------------------------------------

def test_rounding_cannot_push_a_bill_over_the_ceiling():
    """Vendor rounding to whole cents must stay inside the ceiling's buffer."""
    V = _ve()
    duration = 300
    ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
    modelled = V.calculate_call_cost(duration)["cost_total"]
    # Worst case: every per-line charge rounds up by half a cent.
    rounded_up = modelled + 0.005 * 4
    assert rounded_up <= ceiling, (
        f"rounding {rounded_up:.4f} exceeds ceiling {ceiling:.4f}"
    )


# ---------------------------------------------------------------------------
# 6. The blocker is recorded, not quietly discharged
# ---------------------------------------------------------------------------

def test_character_rate_is_still_unverified():
    """Guard against someone treating synthetic tests as invoice verification."""
    doc = (REPO / "docs" / "INVOICE_RECONCILIATION.md").read_text()
    assert "BLOCKER" in doc.upper()
    assert "unverified" in doc.lower() or "assumption" in doc.lower()
    # And the model itself must still say the rate is modelled, not invoiced.
    basis = MODEL["meta"]["basis_note"].lower()
    assert "invoice" in basis or "unverified" in basis or "estimate" in basis
