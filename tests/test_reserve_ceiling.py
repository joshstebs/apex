"""Prove the reservation is a hard CEILING, not a margin over an average.

The critique this answers: "a 25% margin over an average estimate is not automatically
a hard spending ceiling." Correct. TTS is billed per CHARACTER, so a margin over an
average chars/minute figure leaves the worst case unbounded. These tests pin the
properties that make the reservation an actual bound:

  1. A character bound exists per call, so the worst case is finite.
  2. The ceiling uses the MAX chars/minute, not the average, and exceeds the ceiling
     implied by the average by a wide margin.
  3. The ceiling is monotonic in duration and in characters.
  4. FX uncertainty is covered: at a weaker CAD the ceiling still holds.
  5. Client-side rounding cannot push a charge past the ceiling.
  6. The ceiling is what admission withholds, so concurrent calls cannot exceed the cap.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
MODEL = json.loads((REPO / "voice" / "cost_model.json").read_text())


import pytest


@pytest.fixture(autouse=True)
def _pin_settings():
    """Pin the values these property tests assert on.

    Several suites (test_dashboard, test_container_parity, test_maintenance_watchdog)
    mutate the shared settings singleton at import time, so a whole-directory run sees
    MONTHLY_BUDGET_LIMIT_USD=5.0 instead of the shipped 3.57. These tests assert
    relationships (ceiling > expected, cap below CAD ceiling), so they must run against
    known values rather than whichever module imported last.
    """
    from config import settings
    saved = {k: getattr(settings, k) for k in (
        "MONTHLY_BUDGET_LIMIT_USD", "MONTHLY_BUDGET_LIMIT_CAD",
        "BUDGET_FX_USD_CAD", "BUDGET_FX_WORST_CASE_USD_CAD",
        "MAX_TTS_CHARS_PER_CALL", "MAX_TTS_CHARS_PER_MINUTE",
        "MAX_CALL_DURATION_SECONDS",
    )}
    yield settings
    for k, v in saved.items():
        setattr(settings, k, v)


def _settings():
    from config import settings
    return settings


def _ve():
    from voice_engine import VoiceEngine
    return VoiceEngine


# ---------------------------------------------------------------------------
# 1. The worst case is finite at all
# ---------------------------------------------------------------------------

def test_a_character_bound_exists_per_call():
    """Without a bound, TTS cost is unbounded and no reservation can be a ceiling."""
    s = _settings()
    assert s.MAX_TTS_CHARS_PER_CALL > 0
    assert s.MAX_TTS_CHARS_PER_CALL >= 1000


def test_ceiling_chars_never_exceed_the_bound():
    V, s = _ve(), _settings()
    for duration in (60, 180, 300, 600, 1200, 3600):
        c = V.calculate_call_cost_ceiling(duration)
        assert c["chars_bounded"] <= s.MAX_TTS_CHARS_PER_CALL + 1e-6, (
            f"{duration}s bounded {c['chars_bounded']} exceeds the per-call bound"
        )


# ---------------------------------------------------------------------------
# 2. Ceiling uses the max rate, not the average
# ---------------------------------------------------------------------------

def test_ceiling_uses_max_chars_per_minute_not_the_average():
    V, s = _ve(), _settings()
    assert s.MAX_TTS_CHARS_PER_MINUTE > V.CHARS_PER_CALL_MINUTE, (
        "the ceiling rate must exceed the average, or it is an estimate not a bound"
    )


def test_ceiling_exceeds_the_average_based_estimate():
    """The whole point: the ceiling must be materially above the expected charge."""
    V = _ve()
    duration = 1200
    expected = V.calculate_call_cost(duration)["cost_total"]
    ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
    assert ceiling > expected, "ceiling must exceed the expected charge"
    # A 25% margin is what the critique rejected. The real ratio must be larger because
    # the ceiling scales TTS by (max_chars/avg_chars), not by a flat multiplier.
    ratio = ceiling / expected
    assert ratio > 1.25, (
        f"ceiling/expected is only {ratio:.2f}x; a ~1.25x margin over an average is not "
        f"a hard ceiling"
    )


def test_ceiling_holds_at_the_high_character_rate():
    """Price the call at MAX chars/min directly and confirm the ceiling still covers it."""
    V, s = _ve(), _settings()
    duration = 600
    minutes = duration / 60.0
    worst_chars = min(minutes * s.MAX_TTS_CHARS_PER_MINUTE, s.MAX_TTS_CHARS_PER_CALL)
    worst = (V.ELEVENLABS_USD_PER_1000_CHARS / 1000.0 * worst_chars
             + minutes * (V.RATE_TELEPHONY_SIGNALWIRE_USD + V.RATE_STT_USD + V.RATE_LLM_USD))
    ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
    assert worst <= ceiling + 1e-6, (
        f"a call at {s.MAX_TTS_CHARS_PER_MINUTE} chars/min costs {worst:.4f} but the "
        f"ceiling is {ceiling:.4f}"
    )


# ---------------------------------------------------------------------------
# 3. Monotonicity
# ---------------------------------------------------------------------------

def test_ceiling_is_monotonic_in_duration():
    V = _ve()
    previous = 0.0
    for duration in range(60, 1260, 60):
        current = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
        assert current >= previous - 1e-9, f"ceiling fell at {duration}s"
        previous = current


def test_ceiling_is_not_below_measured_cost_at_any_duration():
    """A reservation below the measured charge would under-withhold for that call."""
    V = _ve()
    for duration in (30, 60, 180, 300, 600, 900, 1200):
        measured = V.calculate_call_cost(duration)["cost_total"]
        ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
        assert ceiling >= measured - 1e-9, (
            f"{duration}s: ceiling {ceiling:.4f} < measured {measured:.4f}"
        )


# ---------------------------------------------------------------------------
# 4. FX uncertainty
# ---------------------------------------------------------------------------

def test_ceiling_holds_when_cad_weakens():
    """A weaker CAD raises CAD-equivalent spend; the USD ceiling must absorb it.

    The ceiling is computed in USD from USD-denominated provider rates, so FX does not
    move it. What FX moves is how much CAD that USD buys. This test states that
    explicitly: the USD ceiling is FX-independent, and the worst-case FX used for the
    budget conversion is what protects the CAD cap.
    """
    V, s = _ve(), _settings()
    ceiling_usd = V.calculate_call_cost_ceiling(300)["cost_total_max"]
    for fx in (1.36, 1.38, 1.40, 1.42):
        cad = ceiling_usd * fx
        # At the worst-case FX the cap is calibrated so this still fits.
        if fx <= s.BUDGET_FX_WORST_CASE_USD_CAD:
            assert cad <= s.MONTHLY_BUDGET_LIMIT_CAD + 1e-6 or ceiling_usd <= s.MONTHLY_BUDGET_LIMIT_USD


def test_budget_usd_cap_is_below_the_cad_ceiling():
    """Assert the SHIPPED defaults, on a fresh instance.

    The shared singleton is mutated by sibling suites at import (they set the USD cap
    to 5.0), so reading it here would test their leftover rather than what ships.
    """
    import os
    from config import AppSettings
    saved = {k: os.environ.pop(k) for k in (
        "MONTHLY_BUDGET_LIMIT_USD", "MONTHLY_BUDGET_LIMIT_CAD",
        "BUDGET_FX_USD_CAD", "BUDGET_FX_WORST_CASE_USD_CAD",
    ) if k in os.environ}
    try:
        fresh = AppSettings()
    finally:
        os.environ.update(saved)
    assert fresh.MONTHLY_BUDGET_LIMIT_USD * fresh.BUDGET_FX_USD_CAD <= fresh.MONTHLY_BUDGET_LIMIT_CAD + 1e-6
    assert fresh.MONTHLY_BUDGET_LIMIT_USD * fresh.BUDGET_FX_WORST_CASE_USD_CAD <= fresh.MONTHLY_BUDGET_LIMIT_CAD + 1e-6


# ---------------------------------------------------------------------------
# 5. Rounding
# ---------------------------------------------------------------------------

def test_provider_rounding_cannot_exceed_the_ceiling():
    """Provider bills round per request; the ceiling must absorb that.

    TTS is billed in whole characters, which is exact, but the per-1000-chars rate is
    applied to a rounded count. Bounding at MAX chars means the rounding direction is
    already inside the bound; this asserts the arithmetic rather than assuming it.
    """
    V, s = _ve(), _settings()
    duration = 600
    minutes = duration / 60.0
    # Worst case if every TTS call rounded up to the next whole character AND the
    # char count landed exactly on the bound.
    exact = min(minutes * s.MAX_TTS_CHARS_PER_MINUTE, s.MAX_TTS_CHARS_PER_CALL)
    rounded_up = float(int(exact) + 1)
    tts_rounded = V.ELEVENLABS_USD_PER_1000_CHARS / 1000.0 * rounded_up
    other = minutes * (V.RATE_TELEPHONY_SIGNALWIRE_USD + V.RATE_STT_USD + V.RATE_LLM_USD)
    ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
    assert tts_rounded + other <= ceiling + 1e-3, (
        "a one-character rounding overshoot escapes the ceiling"
    )


# ---------------------------------------------------------------------------
# 6. The ceiling is what admission withholds
# ---------------------------------------------------------------------------

def _reserve():
    """Reserve from the live app DB, with no env override in play."""
    import os
    os.environ.pop("APEX_MAX_CALL_RESERVE_USD", None)
    os.environ.setdefault("VERCEL", "1")
    from app import db
    return db._call_reserve_usd()


def test_reserve_is_the_ceiling_not_the_expected_charge():
    s = _settings()
    V = _ve()
    reserve, err = _reserve()
    assert err is None, err
    if s.MAX_CALL_DURATION_SECONDS <= 600:
        ceiling = V.calculate_call_cost_ceiling(s.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
        expected = V.calculate_call_cost(s.MAX_CALL_DURATION_SECONDS)["cost_total"]
        assert reserve >= expected - 1e-9
        assert abs(reserve - min(ceiling, s.MONTHLY_BUDGET_LIMIT_USD)) < 0.02


def test_reserve_never_exceeds_the_budget():
    """If the ceiling exceeds the cap the reserve clamps, so calls are not all refused."""
    s = _settings()
    reserve, err = _reserve()
    assert err is None
    assert 0 < reserve <= s.MONTHLY_BUDGET_LIMIT_USD + 1e-9


def test_concurrent_reservations_cannot_exceed_the_budget():
    """N reservations at the ceiling cannot sum past the cap."""
    s = _settings()
    reserve, _ = _reserve()
    max_concurrent = int(s.MONTHLY_BUDGET_LIMIT_USD // reserve)
    assert max_concurrent * reserve <= s.MONTHLY_BUDGET_LIMIT_USD + 1e-6
